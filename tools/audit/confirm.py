"""Stations that a timetable or a national register says are served and the built map leaves out -> what to do about each.

    python3 tools/audit/confirm.py raw.pickle build/world EVIDENCE.tsv OUTDIR [--write tools/world/ref/add_stops.json]

EVIDENCE.tsv rows: source, family (tram | metro | funicular | rail), lon, lat, name, note. For each with no station of the map near:
  add_stops   OSM has the station, on the track of a line of the map: the relations of that line it goes into (--write adds
              them to ref/add_stops.json, for the lines that stop everywhere: the closest-spaced one, every tram line)
  no line     OSM has the station, but no line of the map runs there: a missing line (grouped in noline.tsv)
  no station  OSM has no station in use there: a stop to look up (nostation.tsv)
"""
import os, sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world')); import rawio
import json, math, os, pickle, re, sys
from collections import Counter, defaultdict
import numpy as np
RAW, B, EV, OUT = sys.argv[1:5]; os.makedirs(OUT, exist_ok=True)
WRITE = sys.argv[sys.argv.index('--write') + 1] if '--write' in sys.argv else ''
raw = rawio.load(RAW); W, N, RELS = raw['ways'], raw['stations'], raw['relations']; del raw
net = json.load(open(os.path.join(B, 'network.json'))); L, S = net['lines'], net['stations']
G = pickle.load(open(os.path.join(B, 'lines.pickle'), 'rb'))['geometry']; SRC = json.load(open(os.path.join(B, 'sources.json')))
def metres(a, b): return math.hypot((a[0] - b[0]) * math.cos(math.radians((a[1] + b[1]) / 2)), a[1] - b[1]) * 111195
class Grid:
    def __init__(s, pts, size=0.01):
        s.z, s.c, s.p = size, defaultdict(list), pts
        for i, p in enumerate(pts): s.c[(math.floor(p[0] / size), math.floor(p[1] / size))].append(i)
    def near(s, lon, lat, r):
        ny = int(r / (s.z * 111195)) + 1; nx = int(r / (s.z * 111195 * max(math.cos(math.radians(lat)), .05))) + 1
        cx, cy = math.floor(lon / s.z), math.floor(lat / s.z); out = []
        for i in range(-nx, nx + 1):
            for j in range(-ny, ny + 1):
                for k in s.c.get((cx + i, cy + j), ()):
                    d = metres((lon, lat), s.p[k])
                    if d <= r: out.append((d, k))
        return sorted(out)
KIND = {'tram': 'tl', 'metro': 'mlst', 'funicular': 'ftlr', 'rail': 'hrslm'}
LIM = {'tram': 150, 'metro': 250, 'funicular': 250, 'rail': 450}
GM = Grid([(s[2], s[3]) for s in S]); SK = [{L[x][0] for x in s[5]} | {s[4]} for s in S]
DEAD = re.compile(r'(?i)\b(?:disused|abandoned|closed|former)\b|廃駅|廃止|休止|폐역')
def is_station(t): return t.get('railway') in ('station', 'halt', 'tram_stop', 'stop') or t.get('public_transport') in ('station', 'stop_position')
def alive(t): return not any(t.get(k) for k in ('disused', 'abandoned', 'historic', 'railway:historic')) and t.get('station') not in ('freight', 'yard', 'miniature') and not DEAD.search(t.get('name', ''))
ST = [(lon, lat, n, t) for n, (lon, lat, t) in N.items() if t.get('name') and is_station(t) and alive(t)]; GS = Grid(ST)
def rank(t): return 0 if t.get('railway') in ('station', 'halt') else 1 if t.get('railway') == 'tram_stop' or t.get('public_transport') == 'station' else 2
fold = lambda n: re.sub(r'[\W_]+', '', re.sub(r'\([^)]*\)', '', (n or '').lower()))
def alike(a, b):
    a, b = fold(a), fold(b); return bool(a and b) and (a in b or b in a or len(set(re.findall('..', a)) & set(re.findall('..', b))) >= 0.6 * min(len(a), len(b)) - 1)
def fam_ok(t, fam):
    urb = t.get('station') in ('subway', 'light_rail', 'monorail', 'tram', 'funicular') or t.get('railway') == 'tram_stop' or any(t.get(k) == 'yes' for k in ('subway', 'tram', 'light_rail', 'monorail', 'funicular'))
    return t.get('train') == 'yes' or not urb if fam == 'rail' else urb or fam == 'funicular' or t.get('railway') == 'station'
ev = [r.rstrip('\n').split('\t') for r in open(EV)]
want = []         # (evidence row, node or None)
for r in ev:
    fam, lon, lat, nm = r[1], float(r[2]), float(r[3]), r[4]
    if any(SK[i] & set(KIND[fam]) and (d <= LIM[fam] or alike(S[i][0], nm) or alike(S[i][1], nm)) for d, i in GM.near(lon, lat, 2 * LIM[fam])): continue
    c = [(not alike(t.get('name'), nm) and not alike(t.get('name:en'), nm), rank(t), d, n) for d, k in GS.near(lon, lat, 200 if fam != 'rail' else 400) for _, _, n, t in [ST[k]] if fam_ok(t, fam)]
    c = [x for x in c if not x[0] or x[2] < 120]
    want.append((r, min(c)[3] if c else None))
# a route most of whose stops have no station on the map or in OSM is no rail route (buses a feed types as trams), or a
# whole line OSM does not have: those are listed by route (routes.tsv), not stop by stop
rk = lambda r: (r[0], r[5].split(', ')[0] if len(r) > 5 else '')
tot, off = Counter(rk(r) for r in ev), Counter(rk(r) for r, n in want if n is None)
bad = {k for k, c in off.items() if c >= 0.5 * tot[k] and tot[k] >= 3 and not k[0] in ('N02', 'CH')}
ex = defaultdict(list)
for r, n in want:
    if n is None and rk(r) in bad: ex[rk(r)].append(r)
with open(os.path.join(OUT, 'routes.tsv'), 'w') as h:
    for k, v in sorted(ex.items(), key=lambda a: -len(a[1])): h.write('\t'.join(map(str, (*k, v[0][1], len(v), tot[k], v[0][2], v[0][3], '; '.join(r[4] for r in v[:10])))) + '\n')
want = [(r, n) for r, n in want if not (n is None and rk(r) in bad)]
nodes = sorted({n for r, n in want if n})
# lines whose track passes each point (a missing node, any confirmed stop): distance to the drawn ways
PT = {n: N[n][:2] for n in nodes}
for k, r in enumerate(ev):
    if r[1] in ('rail', 'metro'): PT[('e', r[1], round(float(r[2]), 3), round(float(r[3]), 3))] = (float(r[2]), float(r[3]))
cell = defaultdict(list)
for n, (x, y) in PT.items():
    for a in (-1, 0, 1):
        for b in (-1, 0, 1): cell[(math.floor(x / 0.004) + a, math.floor(y / 0.004) + b)].append(n)
wl = defaultdict(list)
for li, g in enumerate(G):
    for w in g: wl[w].append(li)
def dist(w, n):
    c = W[w][1]; x, y = PT[n] if n in PT else N[n][:2]; kx = math.cos(math.radians(y)); Q = np.column_stack([(c[:, 0] - x) * kx, c[:, 1] - y]) * 111195
    A, D = Q[:-1], np.diff(Q, axis=0); t = np.clip(-(A * D).sum(1) / np.maximum((D * D).sum(1), 1e-9), 0, 1); return float(np.hypot(*(A + D * t[:, None]).T).min())
at = defaultdict(dict)       # point -> line -> metres
for w, ls in wl.items():
    c = W[w][1]; k0 = np.floor(c / 0.004).astype(int); ks = set(map(tuple, k0.tolist()))
    if len(c) > 1 and np.abs(np.diff(k0, axis=0)).max() > 1:
        for (a, b), (x, y) in zip(c[:-1], c[1:]):
            m = int(max(abs(x - a), abs(y - b)) / 0.004) + 1; ks |= {(math.floor((a + (x - a) * i / m) / 0.004), math.floor((b + (y - b) * i / m) / 0.004)) for i in range(m + 1)}
    for n in {n for k in ks for n in cell.get(k, ())}:
        d = dist(w, n)
        if d < 150:
            for li in ls: at[n][li] = min(d, at[n].get(li, 1e9))
# how many of the confirmed stops along its own track, between its ends, a line calls at: an express passes most of them
onl, hit = Counter(), Counter()
LS = [Grid([S[x][2:4] for q in [l[6]] + l[7] for x in q]) for l in L]
for n, ls in at.items():
    if not isinstance(n, tuple): continue
    for li, d in ls.items():
        if d <= 120 and L[li][0] in KIND[n[1]]: onl[li] += 1; hit[li] += bool(LS[li].near(*PT[n], 600))
def stopping(li): return onl[li] < 4 or hit[li] >= 0.6 * onl[li] or onl[li] <= 12 and med(li) < 15000
def gain(li, n):
    P = N[n][:2]; best = (1e9, 0, 0)
    for q in [L[li][6]] + L[li][7]:
        for a, b in zip(q, q[1:]):
            A, B_ = S[a][2:4], S[b][2:4]; g = metres(A, P) + metres(P, B_) - metres(A, B_)
            if g < best[0]: best = (g, metres(A, B_), min(metres(A, P), metres(P, B_)))
    return best
def beyond(li, n):          # a stop past one of the line's ends, on its track
    q = L[li][6]; P = N[n][:2]
    for e, f in ((q[0], q[1]), (q[-1], q[-2])):
        a = metres(S[e][2:4], P)
        if a <= max(3 * med(li), 3000) and metres(S[f][2:4], P) > max(a, metres(S[f][2:4], S[e][2:4])): return a
def med(li): q = L[li][6]; g = sorted(metres(S[a][2:4], S[b][2:4]) for a, b in zip(q, q[1:])); return g[len(g) // 2] if g else 1e9
add, acts, noline, nostn = defaultdict(set), [], [], []
done = {}
for r, n in want:
    fam = r[1]
    if n is None: nostn.append(r); continue
    if n in done: done[n].append(r[0]); continue
    done[n] = [r[0]]
    lim = 60 if fam != 'rail' else 120
    ok = []
    for li, d in at[n].items():
        if L[li][0] not in KIND[fam] or d > lim or not stopping(li): continue
        g, gap, close = gain(li, n)
        if g <= max(400 if fam == 'rail' else 200, 0.35 * gap) and close > (100 if fam == 'tram' else 250) or len(L[li][6]) > 1 and beyond(li, n): ok.append((med(li), d, li))
    if not ok: (noline if not any(L[li][0] in KIND[fam] and d <= lim and stopping(li) for li, d in at[n].items()) else acts).append((r, n, 'on the track of a line but not between two of its stops' if at[n] else '')); continue
    ok.sort(); pick = [x for x in ok if fam in ('tram', 'metro') and x[0] < 2.5 * ok[0][0] or x is ok[0] or fam == 'rail' and x[0] <= 1.15 * ok[0][0]]
    rel = set()
    for m, d, li in pick:
        for rid in SRC[li]:
            R = RELS.get(rid)
            if not R or R['tags'].get('type') != 'route': continue
            ws = [x for typ, x, role in R['members'] if typ == 'w' and x in W]
            if ws and min((dist(x, n) for x in ws if abs(W[x][1][0][0] - N[n][0]) < .3 and abs(W[x][1][0][1] - N[n][1]) < .3), default=1e9) < 200: rel.add(rid)
    for rid in rel: add[str(rid)].add(n)
    acts.append((r, n, f"into {'; '.join(sorted({(L[li][2] or L[li][1])[:40] for _, _, li in pick}))} | {sorted(rel)[:6]}"))
with open(os.path.join(OUT, 'actions.tsv'), 'w') as h:
    for r, n, what in acts: h.write('\t'.join(map(str, [*r[:5], N[n][2].get('name'), n, what] + r[5:6])) + '\n')
with open(os.path.join(OUT, 'noline.tsv'), 'w') as h:
    for r, n, what in noline: h.write('\t'.join(map(str, [*r[:5], N[n][2].get('name'), n] + r[5:6] + ['; '.join('passed by ' + (L[li][2] or L[li][1])[:30] + f' ({hit[li]}/{onl[li]})' for li in list(at[n])[:3])])) + '\n')
with open(os.path.join(OUT, 'nostation.tsv'), 'w') as h:
    for r in nostn: h.write('\t'.join(r) + '\n')
print('evidence', len(ev), 'missing on the map', len(want), '| into lines', sum('into ' in a[2] for a in acts), 'on track, unclear', sum('into ' not in a[2] for a in acts), '| no line there', len(noline), '| no OSM station', len(nostn))
if WRITE:
    D = json.load(open(WRITE)) if os.path.exists(WRITE) else {}; k = 0
    for rid, ns in add.items():
        have = D.setdefault(rid, []); new = [n for n in sorted(ns) if n not in have]; have += new; k += len(new)
    open(WRITE, 'w').write(json.dumps(D, indent=0) + '\n'); print('add_stops.json:', k, 'stops added to', len(add), 'relations')
