import re,ast,glob
src=[]
for f in glob.glob('*.py'):
    for x in ast.walk(ast.parse(open(f,encoding='utf-8').read())):
        if isinstance(x,ast.Constant) and isinstance(x.value,str): src.append((x.value,f))
        elif isinstance(x,ast.JoinedStr): src.append((''.join(v.value if isinstance(v,ast.Constant) else '\0' for v in x.values),f))
rows=[];soort=''
for l in open('docs/teksten_voorstel.txt',encoding='utf-8').read().splitlines():
    if l.startswith('# '): soort=l[2:]; continue
    if not l.strip(): continue
    o,n=l.split(' => ',1); o=o.replace('\\n','\n'); n=n.replace('\\n','\n')
    rows.append((soort,o,n))
if __name__=='__main__':
    seen=set(); miss=0
    for s,o,n in rows:
        fr=[p.strip() for p in re.split(r'\{[^}]*\}',o) if p.strip()]
        if not any(all(p in t for p in fr) for t,_ in src): miss+=1; print('MIS',repr(o))
        if o in seen: print('DUBBEL',o)
        seen.add(o)
    print(len(rows),'rijen',miss,'niet gevonden')
