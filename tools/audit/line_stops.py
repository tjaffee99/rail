"""Stops missing from single lines: the station is on the map, its train calls there, but the line's OpenStreetMap relation does
not list it (Boston's Red Line without Savin Hill, the New Haven Line without Bridgeport).

    python3 tools/audit/line_stops.py BUILD_DIR RAW_PICKLE GTFS_DIR [-w]

Every timetable route is matched with our line of the same number or name and course; a stop at least half as busy as its
neighbours that lies on the line's own track but is not among its stops is reported. With -w the station nodes go into
tools/world/ref/add_stops.json (relations of the line whose track passes them); rebuild the world step afterwards. A branch
that runs past a station without a platform there has to be taken out by hand (Braintree trains at Savin Hill)."""
import json,pickle,math,sys,re,glob,os,unicodedata
import numpy as np
from collections import defaultdict,Counter
from scipy.spatial import cKDTree
B,RAW,GT=sys.argv[1:4]; REF=os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','world','ref')
sys.path.insert(0,os.path.join(REF,'..')); import rawio
N=json.load(open(B+'/network.json')); G=pickle.load(open(B+'/geometry.pickle','rb')); W=G['ways']; geo=G['geometry']; S=N['stations']; L=N['lines']; sn=json.load(open(B+'/sources.json'))
nz=lambda t: re.sub(r'[\W_]+','',(t or '').lower())
KM={0:'tl',1:'mls',2:'rshl',5:'tf',7:'f',12:'mlr'}
def fam(t):
    t=int(t)
    if t in KM: return KM[t]
    if 100<=t<=117: return 'rshl'
    if t==109: return 'slm'
    if 400<=t<=405: return 'mlsr'
    if 900<=t<=906: return 'tl'
    if t==1400: return 'f'
    return ''
g=defaultdict(set); sts={}
for i,l in enumerate(L):
    if l[10]: continue
    sts[i]={x for q in [l[6]]+l[7] for x in q}
    for x in sts[i]: g[(round(S[x][2]*100),round(S[x][3]*100))].add((i,x))
D=lambda a,b,c,d: math.hypot((a-c)*math.cos(math.radians(b)),b-d)*111195
def near(x,y,m): return {i for a in(-1,0,1) for b in(-1,0,1) for i,s in g.get((round(x*100)+a,round(y*100)+b),()) if D(x,y,S[s][2],S[s][3])<m}
def xyz(a):
    lo,la=np.radians(a[:,0]),np.radians(a[:,1]); return 6371000*np.c_[np.cos(la)*np.cos(lo),np.cos(la)*np.sin(lo),np.sin(la)]
TR={}
def tree(i):
    if i not in TR:
        P=[]
        for w in geo[i]:
            if w in W:
                p=xyz(np.asarray(W[w][0],float)[:,:2]); P.append(p); d=np.linalg.norm(np.diff(p,axis=0),axis=1)
                for j in np.nonzero(d>50)[0]:
                    n=int(d[j]//50)+1; P.append(p[j]+(p[j+1]-p[j])*np.linspace(0,1,n,endpoint=False)[1:,None])
        TR[i]=cKDTree(np.concatenate(P)) if P else None
    return TR[i]
res=defaultdict(dict)
for f in glob.glob(GT+'/routes/*.json'):
    d=json.load(open(f)); st=d['stops'] if isinstance(d.get('stops'),dict) else {}
    for r in d['routes']:
        F=fam(r[3]); 
        if not F or len(r[7])<4: continue
        P=[(k,n)+tuple(st[k][:3]) for k,n in r[7] if k in st]
        P=[(k,n,a,b,c) for k,n,a,b,c in P]
        if len(P)<4: continue
        if isinstance(P[0][2],str): P=[(k,n,float(b),float(c),a) for k,n,a,b,c in P]
        else: P=[(k,n,float(a),float(b),c) for k,n,a,b,c in P]
        C=Counter(); pres={}
        for q in P:
            pres[q[0]]=near(q[2],q[3],450); C.update(i for i in pres[q[0]] if L[i][0] in F)
        if not C: continue
        own=lambda i: bool({nz(r[1]),nz(r[2])}-{''} & {nz(L[i][3]),nz(L[i][2]),nz(L[i][1])}-{''}) or nz(r[1]) and nz(r[1])==nz(L[i][3])
        sub=lambda i: any(len(a)>=5 and len(b)>=5 and (a in b or b in a) for a in {nz(r[1]),nz(r[2])} for b in {nz(L[i][3]),nz(L[i][2]),nz(L[i][1])})
        cand=[i for i in C if (own(i) or sub(i)) and (C[i]>=.7*len(P) or C[i]>=.5*len(P) and C[i]>=.8*len(sts[i])) or C[i]>=.75*len(P) and C[i]>=.75*len(sts[i])]
        if not cand: continue
        best=max(cand,key=lambda i:(C[i]+(3 if own(i) else 1 if sub(i) else 0),-len(sts[i])))
        for q in P:
            if best in pres[q[0]]: continue
            t=tree(best)
            if t is None or t.query(xyz(np.array([[q[2],q[3]]])))[0][0]>100: continue
            nb=sorted(P,key=lambda z:D(q[2],q[3],z[2],z[3]))[1:6]
            m=np.median([z[1] for z in nb]); 
            if q[1]<.5*m: continue
            k=(round(q[2],2),round(q[3],2))
            o=res[best].get(k)
            if not o or q[1]>o[3]: res[best][k]=[q[4],q[2],q[3],q[1],r[5],d['feed'],r[1] or r[2],len(P),C[best]]
out=[]
for i,v in res.items(): out.append([L[i][12],L[i][0],L[i][3] or L[i][2],i,sn[i],len(sts[i]),list(v.values())])
out.sort(key=lambda t:(t[0],-len(t[6])))

# -------- the station node of each, for every relation of the line whose track runs past it
raw=rawio.load(RAW); rel=raw['relations']; st=raw['stations']; RW=raw['ways']
drop=set(map(int,json.load(open(REF+'/nodes.json'))['drop']))
p=REF+'/add_stops.json'; A=json.load(open(p))
SG=defaultdict(list)
for n,v in st.items():
    if v[2].get('name') and (v[2].get('railway') in('station','halt','tram_stop','stop') or v[2].get('public_transport') in('station','stop_position')) and n not in drop: SG[(round(v[0]*100),round(v[1]*100))].append(n)
fold=lambda t: re.sub(r'[\W_]+',' ',unicodedata.normalize('NFKD',t or '').encode('ascii','ignore').decode().lower()).split() or [re.sub(r'\W','',t or '')]
BAD=re.compile(r'(?i)\(Gr\)|not a stop|требован|CPZou|Repli\b|Place Morbach|autoverlad|\bdepot\b|Drumul Taberei')
def like(a,b):
    A_,B_=[{w for w in fold(x) if len(w)>=4 or not w.isascii()} for x in(a,b)]
    return bool(A_&B_) or ''.join(fold(a))[:6]==''.join(fold(b))[:6] or any(x in y or y in x for x in A_ for y in B_)
def dist_to(ws,x,y):
    k=math.cos(math.radians(y)); m=1e9
    for w in ws:
        v=RW.get(w)
        if v is None: continue
        a=np.asarray(v[1],float)[:,:2]
        if a[:,0].min()-.01>x or a[:,0].max()+.01<x or a[:,1].min()-.01>y or a[:,1].max()+.01<y: continue
        q=(a-[x,y])*[k*111195,111195]
        if len(q)<2: m=min(m,np.hypot(*q[0])); continue
        s=q[1:]-q[:-1]; L=(s**2).sum(1); L[L==0]=1; t=np.clip(-(q[:-1]*s).sum(1)/L,0,1); m=min(m,np.hypot(*(q[:-1]+s*t[:,None]).T).min())
    return m
na=0; no=[]; done=[]
LL,SS=L,S
nz=lambda t: re.sub(r'[\W_]+','',(t or '').lower())
def owns(r,i):
    a=nz(r); B=[nz(LL[i][3]),nz(LL[i][2]),nz(LL[i][1])]
    return a and (a in B or any(len(a)>=5 and len(b)>=5 and (a in b or b in a) for b in B))
skip=0; have=0
for cc,k,nm,i,src,ns,v in out:
    infra=all(r not in rel or rel[r]['tags'].get('route') in('railway','tracks') for r in src)
    for a in v:
        name,x,y,q,tr=a[:5]
        if BAD.search(name): continue
        if not (owns(a[6],i) and q>=.25*tr and q>=4 or infra and q>=.5*tr or q>=.8*tr and q>=5): skip+=1; continue
        c=[]
        for n in {n for da in(-1,0,1) for db in(-1,0,1) for n in SG.get((round(x*100)+da,round(y*100)+db),())}:
            s=st[n]; t=s[2]; dd=D(x,y,s[0],s[1])
            if dd>400: continue
            urb=t.get('station') in('subway','light_rail','monorail','tram','funicular') or t.get('railway')=='tram_stop' or (t.get('subway')=='yes' or t.get('light_rail')=='yes' or t.get('tram')=='yes') and t.get('train')!='yes'
            ok= t.get('railway')=='tram_stop' or t.get('tram')=='yes' or t.get('station') in('tram','light_rail') if k=='t' else urb or t.get('train')=='yes' if k in 'ml' else not urb or t.get('light_rail')=='yes' and k=='s'
            if not ok: continue
            l=like(name,t['name'])
            if not l and dd>100: continue
            c.append((not l,{'station':0,'halt':0,'tram_stop':0}.get(t.get('railway'),1),round(dd),n))
        if not c:     # a timetable point placed roughly: the station of exactly that name farther along
            f=' '.join(w for w in fold(re.sub(r'(?i)\b(gare de|halt|jn|junction|ph|h|hm|po|zast|zastávka|station|bahnhof|bhf|railway)\b\.?','',name)))
            r_=.03
            for n in {n for da in range(-3,4) for db in range(-3,4) for n in SG.get((round(x*100)+da,round(y*100)+db),())}:
                t=st[n][2]; e=' '.join(fold(re.sub(r'(?i)\b(gare de|halt|jn|junction|ph|h|hm|po|zast|zastávka|station|bahnhof|bhf|railway)\b\.?','',t.get('name:en') or t['name']))) ; e2=' '.join(fold(t['name']))
                if f and f in(e,e2) and k in 'rsh' and t.get('railway') in('station','halt') and t.get('station') not in('subway','light_rail','monorail'): c.append((False,0,round(D(x,y,*st[n][:2])),n))
        if not c: no.append((cc,nm,name,'no node')); continue
        c.sort(); used=0; z=st[c[0][3]]
        if any(D(z[0],z[1],SS[q][2],SS[q][3])<900 and (like(SS[q][0],z[2]['name']) or like(SS[q][1] or SS[q][0],name)) for q in {q for b in [LL[i][6]]+LL[i][7] for q in b}): have+=1; continue
        for r in src:
            if r<0 or r not in rel: continue
            M=rel[r]['members']; ws=[m[1] for m in M if m[0]=='w']
            if not ws: continue
            mem=[m[1] for m in M if m[0]=='n' and m[1] in st and 'platform' not in m[2]]
            if any(D(z[0],z[1],st[n][0],st[n][1])<((500 if k in 'rsh' else 250) if st[n][2].get('name') else 120) and like(st[n][2].get('name') or name,name) for n in mem): continue
            b=next((z for z in c if dist_to(ws,*st[z[3]][:2])<150),None)
            if b is None: continue
            L_=A.setdefault(str(r),[])
            if b[3] not in L_: L_.append(b[3]); na+=1
            used+=1
        if not used:
            z=st[c[0][3]]; mm=[]
            for r in src:
                if r in rel: mm+=[(r,m[1],m[2],st[m[1]][2].get('name'),st[m[1]][2].get('railway'),round(D(z[0],z[1],*st[m[1]][:2]))) for m in rel[r]['members'] if m[0]=='n' and m[1] in st and D(z[0],z[1],*st[m[1]][:2])<600]
            no.append((cc,nm,name,c[0][3],i,mm[:3])); continue
        done.append((cc,nm,name,st[c[0][3]][2]['name'],used))
if '-w' in sys.argv:
    json.dump(A,open(p,'w'),ensure_ascii=False,indent=0)
print('skipped',skip,'there already',have); print('added',na,'for',len(done),'stops; not placed',len(no))
print('NAMES',[x for x in done if not like(x[2],x[3])])
print('NO'); [print('  ',x) for x in no if x[3]!='no node']; print('NONODE',Counter(x[0] for x in no if x[3]=='no node')); print([x[:3] for x in no if x[3]=='no node' and x[0]!='IN'])
for x in sorted(done, key=str): print(*x, sep=' | ')
