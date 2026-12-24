"""Nep-Xtream-server voor tests (poort 8780): zenders, EPG, films, series, terugkijken."""
import http.server, socketserver, json, urllib.parse, time, os, re, datetime as dt, random
WERK = os.environ.get("ZOOMTV_TESTWERK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "werk"))
random.seed(5)
B='http://127.0.0.1:8780'
now=int(time.time())
LIVE_CATS=[('1','NL | Algemeen'),('2','NL | Sport'),('3','UK | Entertainment')]
LIVE=[]
names=['NPO 1','NPO 2','NPO 3','RTL 4','RTL 5','SBS 6','Veronica','Net5','Ziggo Sport','ESPN 1','Eurosport 1','BBC One','ITV1','Sky Atlantic']
for i,n in enumerate(names):
    LIVE.append(dict(tv_archive=1 if i in (0,1,8) else 0, tv_archive_duration=3 if i in (0,1,8) else 0, num=i+1,name=f'NL: {n}' if i<11 else f'UK: {n}',stream_id=100+i,stream_icon=f'{B}/img/l{i%8}.png',epg_channel_id=f'ch{i}',category_id='1' if i<8 else ('2' if i<11 else '3')))
if os.environ.get('ZOOMTV_BIG'):
    # grote provider nabootsen: ~10.000 zenders in 150 groepen, EPG voor 1.500 zenders
    landen=['NL','BE','UK','DE','FR','ES','IT','PL','TR','US']
    LIVE_CATS=[(str(1000+k), f'{landen[k%10]} | Groep {k}') for k in range(150)]
    LIVE=[]
    for i in range(10000):
        k=i%150
        LIVE.append(dict(tv_archive=1 if i%17==0 else 0, tv_archive_duration=3 if i%17==0 else 0, num=i+1,
                         name=f'{landen[k%10]}: Zender {i} HD', stream_id=100+i, stream_icon=f'{B}/img/l{i%8}.png',
                         epg_channel_id=f'ch{i}' if i<1500 else '', category_id=str(1000+k)))
VOD_CATS=[('10','Actie'),('11','Komedie'),('12','Nederlands'),('13','Documentaire')]
VOD=[dict(num=i,name=f'Film nummer {i} – De Grote Avontuur' if i%3==0 else f'Film {i}',stream_id=500+i,stream_icon=f'{B}/img/p{i%60}.jpg',rating_5based=round(random.uniform(2,5),1),added=str(now-i*3600),category_id=str(10+i%4),container_extension='mp4',year=str(1995+i%30)) for i in range(48)]
SER_CATS=[('20','Drama'),('21','Misdaad'),('22','Kinderen')]
SER=[dict(num=i,name=f'Serie {i}',series_id=900+i,cover=f'{B}/img/p{(i*7)%60}.jpg',plot='Een spannende serie over van alles en nog wat.',genre='Drama, Misdaad',rating_5based=round(random.uniform(2,5),1),last_modified=str(now-i*7200),category_id=str(20+i%3),releaseDate=f'{2005+i%18}-01-01') for i in range(20)]
def series_info(sid):
    eps={}
    for s in (1,2):
        eps[str(s)]=[dict(id=str(sid*100+s*10+e),episode_num=e,title=f'Aflevering {e}: Het begin' if e==1 else f'Aflevering {e}',container_extension='mkv',season=s,info=dict(plot=f'Plot van S{s}E{e}.',duration='00:42:00')) for e in range(1,6)]
    return dict(info=dict(name=f'Serie {sid-900}',cover=f'{B}/img/p{((sid-900)*7)%60}.jpg',plot='Een spannende serie over van alles en nog wat. De hoofdpersoon ontdekt een geheim.',cast='Jan Jansen, Piet Pietersen',director='Regisseur X',genre='Drama, Misdaad',releaseDate='2019-03-01',rating='7.8'),episodes=eps)
def xmltv():
    f=lambda t:t.strftime('%Y%m%d%H%M%S +0000'); n=dt.datetime.now(dt.timezone.utc)
    titles=['Journaal','Voetbal: Eredivisie','Het Weer','Talkshow','Documentaire: De Noordzee','Film: De Aanslag','Nieuwsuur','Darts WK']
    x=['<?xml version="1.0"?><tv>']
    for i,c in enumerate(LIVE):
        if not c['epg_channel_id']: continue
        x.append(f'<channel id="ch{i}"><display-name>{c["name"]}</display-name></channel>')
        t=n-dt.timedelta(hours=30, minutes=(i%20)*3)
        while t<n+dt.timedelta(hours=(10 if not os.environ.get('ZOOMTV_BIG') else 4)):
            d=dt.timedelta(minutes=random.choice([25,30,45,60,90]))
            x.append(f'<programme start="{f(t)}" stop="{f(t+d)}" channel="ch{i}"><title>{random.choice(titles)}</title><desc>Uitgebreide omschrijving van dit programma, met wat achtergrond en gasten.</desc></programme>'); t+=d
    x.append('</tv>'); return '\n'.join(x).encode()
LIVETS=open(os.path.join(WERK,'media','live.ts'),'rb').read()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s,*a): pass
    def j(s,o):
        b=json.dumps(o).encode(); s.send_response(200); s.send_header('Content-Type','application/json'); s.send_header('Content-Length',str(len(b))); s.end_headers(); s.wfile.write(b)
    def file(s,path,ctype):
        size=os.path.getsize(path); rng=s.headers.get('Range'); start,end=0,size-1
        if rng:
            m=re.match(r'bytes=(\d*)-(\d*)',rng); start=int(m.group(1) or 0); end=int(m.group(2)) if m.group(2) else size-1
            s.send_response(206); s.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        else: s.send_response(200)
        s.send_header('Content-Type',ctype); s.send_header('Accept-Ranges','bytes'); s.send_header('Content-Length',str(end-start+1)); s.end_headers()
        with open(path,'rb') as f:
            f.seek(start); left=end-start+1
            try:
                while left>0:
                    b=f.read(min(1<<20,left));
                    if not b: break
                    s.wfile.write(b); left-=len(b)
            except Exception: pass
    def do_GET(s):
        u=urllib.parse.urlparse(s.path); q=dict(urllib.parse.parse_qsl(u.query)); p=u.path
        if p=='/player_api.php':
            a=q.get('action')
            if not a: return s.j({'user_info':{'auth':1,'status':'Active','exp_date':str(now+86400*300),'max_connections':'1','active_cons':'0','allowed_output_formats':['ts','m3u8']},'server_info':{'timezone':'Europe/London'}})
            return s.j({'get_live_categories':[{'category_id':a_,'category_name':b} for a_,b in LIVE_CATS],'get_live_streams':LIVE,
                 'get_vod_categories':[{'category_id':a_,'category_name':b} for a_,b in VOD_CATS],'get_vod_streams':VOD,
                 'get_series_categories':[{'category_id':a_,'category_name':b} for a_,b in SER_CATS],'get_series':SER}.get(a) if a!='get_vod_info' and a!='get_series_info' and a!='get_short_epg' else
                 ({'info':{'plot':'Een film vol actie en avontuur. Twee vrienden gaan op reis en ontdekken onderweg meer dan ze hadden verwacht.','genre':'Actie, Avontuur','cast':'Acteur A, Actrice B','director':'Regisseur Y','duration':'01:52:00','releasedate':'2021-05-01','rating':'7.1','movie_image':f'{B}/img/p{int(q.get("vod_id",0))%60}.jpg'},'movie_data':{'container_extension':'mp4'}} if a=='get_vod_info' else series_info(int(q.get('series_id',900))) if a=='get_series_info' else {'epg_listings':[]}))
        if p=='/xmltv.php':
            b=xmltv(); s.send_response(200); s.send_header('Content-Length',str(len(b))); s.end_headers(); s.wfile.write(b); return
        if p.startswith('/img/'): return s.file(WERK+p,'image/jpeg' if p.endswith('jpg') else 'image/png')
        if p.startswith('/movie/'): return s.file(os.path.join(WERK,'media','movie.mp4'),'video/mp4')
        if p.startswith('/series/'): return s.file(os.path.join(WERK,'media','ep.mkv'),'video/x-matroska')
        if p.startswith('/timeshift/'):
            open(os.path.join(WERK,'timeshift.log'),'a').write(p+'\n'); return s.file(os.path.join(WERK,'media','movie.mp4'),'video/mp4')
        if p.startswith('/live/'):
            s.send_response(200); s.send_header('Content-Type','video/mp2t'); s.end_headers()
            try:
                while True:
                    for i in range(0,len(LIVETS),188*100):
                        while os.path.exists(os.path.join(WERK,'stall.flag')): time.sleep(0.2)   # test: provider valt stil
                        s.wfile.write(LIVETS[i:i+188*100]); time.sleep(0.04)
            except Exception: return
        s.send_response(404); s.end_headers()
class T(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads=True
T(('127.0.0.1',8780),H).serve_forever()
