"""klok.ts + DVB-ondertitels (2/4-bits) + teletekst. Coders los van de decoders geschreven."""
import sys,random,struct,zlib
import os
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R=[int(f"{i:08b}"[::-1],2) for i in range(256)]
def h84(d):
    b=[d>>i&1 for i in range(4)]; p1=1^b[0]^b[2]^b[3]; p2=1^b[0]^b[1]^b[3]; p3=1^b[0]^b[1]^b[2]
    p4=1^p1^b[0]^p2^b[1]^p3^b[2]^b[3]; return p1|b[0]<<1|p2<<2|b[1]<<3|p3<<4|b[2]<<5|p4<<6|b[3]<<7
def par(c): c&=127; return c|(0 if bin(c).count('1')&1 else 128)
def h2418(v):
    # v = 18 databits; plaatsen 3,5-7,9-15,17-23 (1-gebaseerd), pariteiten op 1,2,4,8,16,24
    pos=[3,5,6,7,9,10,11,12,13,14,15,17,18,19,20,21,22,23]; w=[0]*25
    for i,p in enumerate(pos): w[p]=v>>i&1
    for q in (1,2,4,8,16): w[q]=1^(sum(w[p] for p in range(1,24) if p&q and p!=q)&1)
    w[24]=1^(sum(w[1:24])&1); x=sum(w[i+1]<<i for i in range(24)); return bytes([x&255,x>>8&255,x>>16])
def unit(mag,row,data,typ=3):
    m=mag&7; pk=bytes([h84(m|(row&1)<<3),h84(row>>1)])+data; assert len(pk)==42
    return bytes([typ,44,0xE7,0xE4])+bytes(R[x] for x in pk)
def header(num,sub=0,c4=1,c6=0,nat=0,c11=0,txt=b''):
    s=[sub&15,(sub>>4&7)|c4<<3,sub>>8&15,(sub>>12&3)|c6<<3]
    nib=[num&15,num>>4&15,*s,0,c11|(nat>>2&1)<<1|(nat>>1&1)<<2|(nat&1)<<3]
    return unit(num>>8,0,bytes(h84(x) for x in nib)+bytes(par(c) for c in txt.ljust(32)[:32]))
def rowp(num,r,b): return unit(num>>8,r,bytes(par(c) for c in b.ljust(40)[:40]))
def x26(num,items):
    tr=[]; last=None
    for r,c,mode,data in sorted(items):
        if r!=last: tr.append((40+(0 if r==24 else r))|4<<6|0<<11); last=r
        tr.append(c|mode<<6|data<<11)
    tr+= [63|0x1F<<6|127<<11]*(13-len(tr)); return unit(num>>8,26,bytes([h84(0)])+b''.join(h2418(t) for t in tr[:13]))
def x27(num,links):
    o=bytes([h84(0)]); mag=num>>8&7
    for l in (links+[0x8ff]*6)[:6]:
        rel=(l>>8&7)^mag; o+=bytes(h84(x) for x in (l&15,l>>4&15,15,7|(rel&1)<<3,15,3|(rel>>1)<<2))
    return unit(num>>8,27,(o+bytes([h84(15),0,0])))
def ttxpes(units):
    d=bytes([0x10])+b''.join(units); 
    while (len(d)+45)%184: d+=bytes([0xFF,44])+b'\xff'*44 if (184-(len(d)+45)%184)>=46 else b'\xff'; 
    return d
# ---- dvb
class W:
    def __init__(s): s.b=[]
    def u(s,v,n): s.b+= [v>>(n-1-i)&1 for i in range(n)]
    def out(s):
        while len(s.b)%8: s.b.append(0)
        return bytes(int(''.join(map(str,s.b[i:i+8])),2) for i in range(0,len(s.b),8))
def enc(row,bits,rnd):
    w=W(); i=0
    while i<len(row):
        c=row[i]; j=i
        while j<len(row) and row[j]==c: j+=1
        n=j-i
        if bits==4:
            if c==0 and 3<=n: n=min(n,9); w.u(0,4);w.u(0,1);w.u(n-2,3)
            elif n>=25: n=min(n,280); w.u(0,4);w.u(3,2);w.u(3,2);w.u(n-25,8);w.u(c,4)
            elif n>=9: n=min(n,24); w.u(0,4);w.u(3,2);w.u(2,2);w.u(n-9,4);w.u(c,4)
            elif n>=4: n=min(n,7); w.u(0,4);w.u(2,2);w.u(n-4,2);w.u(c,4)
            elif c==0: n=min(n,2); w.u(0,4);w.u(3,2);w.u(n-1,2)
            else: n=1; w.u(c,4)
        else:
            if n>=29: n=min(n,284); w.u(0,2);w.u(0,2);w.u(3,2);w.u(n-29,8);w.u(c,2)
            elif n>=12: n=min(n,27); w.u(0,2);w.u(0,2);w.u(2,2);w.u(n-12,4);w.u(c,2)
            elif n>=3: n=min(n,10); w.u(0,2);w.u(1,1);w.u(n-3,3);w.u(c,2)
            elif c==0 and n==2: w.u(0,2);w.u(0,2);w.u(1,2)
            elif c==0: w.u(0,2);w.u(0,1);w.u(1,1)
            else: n=1; w.u(c,2)
        i+=n
    if bits==4: w.u(0,8)
    else: w.u(0,6)
    return w.out()
def seg(t,d,page=1): return bytes([15,t])+struct.pack('>HH',page,len(d))+d
def tekst(text):
    from PIL import Image,ImageDraw,ImageFont
    F=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',30)
    im=Image.new('L',(600,44),0); ImageDraw.Draw(im).text((300,22),text,font=F,fill=255,anchor='mm',stroke_width=3,stroke_fill=80)
    return [0 if q<20 else 1 if q<130 else 2 if q<220 else 3 for q in im.tobytes()],600,44
def dvb(beeld,ver,bits=4,clear=False):
    v=ver&15; dds=seg(0x14,bytes([v<<4])+struct.pack('>HH',719,575))
    if clear: return b'\x20\0'+dds+seg(0x10,bytes([10,v<<4|2<<2]))+seg(0x80,b'')+b'\xff'
    px,w,h=beeld
    f=[b''.join(bytes([0x11 if bits==4 else 0x10])+enc(px[y*w:(y+1)*w],bits,0)+b'\xf0' for y in range(k,h,2)) for k in (0,1)]
    ob=struct.pack('>HB',7,v<<4)+struct.pack('>HH',len(f[0]),len(f[1]))+f[0]+f[1]
    flag=0x40 if bits==4 else 0x80
    clut=bytes([0,v<<4])+b''.join(bytes([i,flag|0x1f if i!=9 else 0,*c]) for i,c in enumerate([(0,128,128,255),(16,128,128,0),(126,128,128,0),(235,128,128,0)]))
    d={4:2,2:1}[bits]
    reg=bytes([0,v<<4|1<<3])+struct.pack('>HH',w,h)+bytes([d<<5|d<<2,0,0,0])+struct.pack('>HHH',7,0,0)
    return b'\x20\0'+dds+seg(0x10,bytes([10,v<<4|2<<2,0,0])+struct.pack('>HH',60,500))+seg(0x12,clut)+seg(0x11,reg)+seg(0x13,ob)+seg(0x80,b'')+b'\xff'
# ---- ts
def crc(b):
    c=0xffffffff
    for x in b:
        c^=x<<24
        for _ in range(8): c=(c<<1^0x04C11DB7 if c&0x80000000 else c<<1)&0xffffffff
    return c
cc={}
def pk(pid,pay):
    out=b''; first=True
    while pay or first:
        n=cc[pid]=(cc.get(pid,-1)+1)&15; p=pay[:184]; pay=pay[184:]; h=bytes([0x47,(0x40 if first else 0)|pid>>8,pid&255]); first=False
        if len(p)<184:
            k=183-len(p); out+=h+bytes([0x30|n,k])+(b'\0'+b'\xff'*(k-1) if k else b'')+p
        else: out+=h+bytes([0x10|n])+p
    return out
def pes(pid,pts,d):
    t=int(pts)&0x1ffffffff; a=bytes([0x21|(t>>29&14),t>>22&255,t>>14&254|1,t>>7&255,t<<1&254|1]); b=bytes([0x84,0x80,5])+a+d
    return pk(pid,b'\0\0\1\xbd'+struct.pack('>H',len(b))+b)
def build(src,dst,events,desc=True):
    import tsrelay
    d=open(src,'rb').read(); st=tsrelay.TsStart(); st.feed(d[:200000]); s=st.pmt_sec; vp=st.vpid
    body=bytearray(s[1+0:]) if s[0]!=2 else bytearray(s); extra=b''
    e1=b'\x59'+bytes([8])+b'dut'+bytes([0x10])+struct.pack('>HH',1,1); e2=b'\x56'+bytes([10])+b'dut'+bytes([1<<3|1,0x00])+b'dut'+bytes([2<<3|0,0x88])
    for pid,e in ((0x200,e1),(0x201,e2)): extra+=bytes([6,0xE0|pid>>8,pid&255,0xF0,len(e)])+e
    sec=bytes(s)+extra; n=len(sec)-3+4; sec=bytes([sec[0],0xB0|n>>8,n&255])+sec[3:]; sec+=struct.pack('>I',crc(sec))
    out=bytearray(); ev=sorted(events,key=lambda x:x[0]); t0=None
    for i in range(0,len(d)-187,188):
        p=d[i:i+188]; pid=(p[1]&31)<<8|p[2]
        if pid==st.pmt_pid:
            if p[1]&64: out+=pk(pid,b'\0'+sec)
            continue
        if pid==vp and p[1]&64:
            q=p[5+p[4]:] if p[3]&32 else p[4:]; pts=(q[9]>>1&7)<<30|q[10]<<22|q[11]>>1<<15|q[12]<<7|q[13]>>1
            if t0 is None: t0=pts
            while ev and ev[0][0]<=(pts-t0)/90000+0.6: e=ev.pop(0); out+=pes(e[1],t0+e[0]*90000,e[2])
        out+=p
    open(dst,'wb').write(out)
def events(tekst=tekst):
    E=[]; v=0
    for k,(t,b) in enumerate(((2,4),(6,2),(10,4),(14,2),(20,4),(30,4))):
        v+=1; E.append((t,0x200,dvb(tekst(f'DVB-ondertitel nummer {k+1} ({b} bits)'),v,b))); v+=1; E.append((t+3,0x200,dvb(None,v,clear=True)))
    # 888: wit, geel, met trema's, en leeg
    def sub(t,rows,ex=()):
        u=[header(0x888,c6=1)]+([x26(0x888,ex)] if ex else [])+[rowp(0x888,r,b'\x0d'+c+b'\x0b\x0b'+x+b'\x0a\x0a') for r,c,x in rows]+[header(0x8FF)]
        E.append((t,0x201,ttxpes(u)))
    sub(3,[(20,b'\x07',b'Goedenavond dames en heren')]); sub(5.5,[])
    sub(7,[(18,b'\x03',b'Dit is een gele regel'),(20,b'\x06',b'en dit een blauwe, met cafe')],[(20,29,0x12,0x65)]) ; sub(9.5,[]); sub(12,[(2,b'\x07',b'Bovenin het beeld: geiser')]); sub(15,[])
    # gewone pagina's
    def page(num,rows,links=(),sub_=0,ex=()):
        return [header(num,sub_,txt=b'\x02NOS-TT %x \x03do 24 dec\x07 20:15:00'%num)]+[x27(num,list(links))]*bool(links)+([x26(num,ex)] if ex else [])+[rowp(num,r,x) for r,x in rows]
    mos=bytes([0x11])+bytes(range(0x20,0x40))[:20]; mos2=bytes([0x14,0x1e])+bytes(range(0x60,0x80))[:20]
    P100=page(0x100,[(1,mos),(2,mos2),(4,b'\x0d\x06  TESTTEKST DUBBEL HOOG'),(6,b'\x04\x1d\x07 Nieuwsoverzicht ........... 101 \x1c'),(8,b'\x03Sport kort .................. 601'),(10,b'\x01Rood\x02Groen\x03Geel\x04Blauw\x05Paars\x06Cyaan\x07Wit'),(12,b'\x07Koffie in cafe, reunie, ideeen'),(24,b'\x01nieuws \x02sport \x03weer \x06verkeer')],[0x101,0x601,0x702,0x730],ex=[(12,14,0x12,0x65),(12,18,0x18,0x65)][:2])
    P101=page(0x101,[(3,b'\x03Eerste nieuwspagina'),(5,b'Tekst van het bericht. Terug naar 100')]); A=page(0x601,[(3,b'\x02Sport deel 1/2')],sub_=1); B=page(0x601,[(3,b'\x02Sport deel 2/2')],sub_=2)
    for t in range(0,80,4): E.append((t+.2,0x201,ttxpes(P100+P101+(A if t%8 else B)+[header(0x1FF),header(0x6FF)])))
    return E
if __name__=='__main__':
    build(sys.argv[1],sys.argv[2],events())       # klok.ts tv.ts
