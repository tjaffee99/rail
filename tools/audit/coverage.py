"""What exists and is on no line of the built map: urban, monorail and funicular track, stations in use, and what Wikidata
knows (tools/audit/wdq.py). Works on the raw extract and a finished world build, so it does not depend on which OSM
relations the builder took.

    python3 tools/audit/coverage.py raw_world.pickle build/world WDQDIR OUTDIR

  track.tsv     connected urban / funicular / monorail track no line uses: cc, km, mode, name, operator, usage, stations, way ids
  stations.tsv  named stations in use with no station of the map within 400 m: evidence score, name, tags, railway line name
  runs.tsv      the same stations grouped along connected track (a missing line shows as a run of them)
  wd_stations.tsv   Wikidata stations not closed with neither a map station nor an OSM one near; wd_funicular.tsv likewise
"""
import os, sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world')); import rawio
import json, math, os, pickle, re, sys
from collections import Counter, defaultdict
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'world'))
from countries import country_code
RAW, B, WDQ, OUT = sys.argv[1:5]; os.makedirs(OUT, exist_ok=True)
raw = rawio.load(RAW); W, N, RELS = raw['ways'], raw['stations'], raw['relations']; del raw
net = json.load(open(os.path.join(B, 'network.json'))); G = pickle.load(open(os.path.join(B, 'lines.pickle'), 'rb'))['geometry']
drawn = {w for g in G for w in g}
EXTRA = [s for f in sys.argv[5:] for s in json.load(open(f))['stations'] if s[5]]         # the China build's stations
MAP = [(s[2], s[3], s[0], s[4]) for s in net['stations']] + [(s[2], s[3], s[0], s[4]) for s in EXTRA]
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
GM = Grid(MAP)
def way_km(w): c = W[w][1]; return float(np.hypot(np.diff(c[:, 0]) * math.cos(math.radians(c[0, 1])), np.diff(c[:, 1])).sum() * 111.195)
relof = defaultdict(list)
for rid, r in RELS.items():
    if r['tags'].get('type') == 'route':
        for typ, x, role in r['members']:
            if typ == 'w': relof[x].append(rid)
DEAD = re.compile(r'(?i)\b(?:disused|abandoned|closed|proposed|former)\b|廃駅|廃止|休止|폐역|폐지|закрыт|недейств|законсерв|\(old\)')
YARD = re.compile(r'(?i)\byard\b|goods|triage|rangierbahnhof|güter|freight|siding|貨物|信号場|信号所|操車|Betriebsbahnhof|Blockstelle|Abzw|товарн|сортиров|'
                  r'\bпост\b|блок-?пост|разъезд|\bdepot?\b|депо|junction cabin|Abzweig|crossing loop|\bloop\b')
def in_use(t):
    if any(t.get(k) for k in ('disused', 'abandoned', 'historic', 'railway:historic')) or t.get('passenger') == 'no' or t.get('train') == 'no' or \
            t.get('station') in ('freight', 'yard', 'miniature') or t.get('usage') in ('freight', 'industrial', 'tourism') or t.get('railway:traffic_mode') == 'freight': return False
    return not DEAD.search(t.get('name', '')) and not YARD.search(t.get('name', ''))
def is_station(t): return t.get('railway') in ('station', 'halt', 'tram_stop') or t.get('public_transport') == 'station'
ST = [(lon, lat, n, t) for n, (lon, lat, t) in N.items() if t.get('name') and is_station(t)]
GS = Grid(ST)
# ---- urban track on no line
URB = ('subway', 'light_rail', 'monorail', 'tram', 'funicular', 'preserved')
free = [w for w, (t, c, r) in W.items() if t.get('railway') in URB and w not in drawn and not t.get('service')]
cells = defaultdict(set)
for w in drawn:
    if w in W and W[w][0].get('railway') in URB[:5]:
        for x, y in W[w][1]: cells[(round(x, 3), round(y, 3))].add(W[w][0]['railway'])
def beside(w):      # the other track of a line on the map (points within ~100 m of drawn track of the kind)
    c, k = W[w][1], W[w][0]['railway']
    pts = [c[int(i)] for i in np.linspace(0, len(c) - 1, min(len(c), 9))]
    return sum(any(k in cells.get((round(x + i / 1000, 3), round(y + j / 1000, 3)), ()) for i in (-1, 0, 1) for j in (-1, 0, 1)) for x, y in pts) >= 0.7 * len(pts)
free = [w for w in free if not beside(w)]
par = {}
def f(x):
    while par.get(x, x) != x: par[x] = par.get(par[x], par[x]); x = par[x]
    return x
at = defaultdict(list)
for w in free:
    for n in (int(W[w][2][0]), int(W[w][2][-1])): at[(n, W[w][0]['railway'])].append(w)
for ws in at.values():
    for w in ws[1:]: par[f(w)] = f(ws[0])
comp = defaultdict(list)
for w in free: comp[f(w)].append(w)
rows = []
for ws in comp.values():
    km = sum(map(way_km, ws)); k = W[ws[0]][0]['railway']
    if km < {'funicular': 0.08, 'monorail': 0.4, 'preserved': 2}.get(k, 0.8): continue
    P = np.concatenate([W[w][1] for w in ws]); mid = P[len(P) // 2]
    near = {}
    for x, y in P[::max(1, len(P) // 60)]:
        for d, i in GS.near(x, y, 150): near[ST[i][2]] = ST[i][3].get('name')
    nm = Counter(W[w][0].get('name', '') for w in ws).most_common(1)[0][0]; op = Counter(W[w][0].get('operator', '') for w in ws).most_common(1)[0][0]
    use = Counter(W[w][0].get('usage', '') or W[w][0].get('passenger', '') for w in ws).most_common(1)[0][0]
    rl = sorted({(r, RELS[r]['tags'].get('name', '')) for w in ws for r in relof.get(w, ())})[:3]
    dm = GM.near(float(mid[0]), float(mid[1]), 5000)
    rows.append((country_code(float(mid[0]), float(mid[1])), round(km, 2), k, nm, op, use, len(near), '; '.join(list(dict.fromkeys(near.values()))[:8]), round(float(mid[0]), 4), round(float(mid[1]), 4),
                 ' '.join(f'{a}:{b}' for a, b in rl), round(dm[0][0]) if dm else 9999, ' '.join(map(str, sorted(ws)[:4])), len(ws)))
with open(os.path.join(OUT, 'track.tsv'), 'w') as h:
    for r in sorted(rows, key=lambda r: (r[2], r[0], -r[1])): h.write('\t'.join(map(str, r)) + '\n')
print('track groups', len(rows), Counter(r[2] for r in rows))
# ---- stations on no line
state, wdst = {}, []
for fn in sorted(os.listdir(WDQ)):
    if fn.startswith('st_'):
        for r in json.load(open(os.path.join(WDQ, fn))): r['cc'] = fn[3:-5]; q = r['i'].rsplit('/', 1)[1]; state[q] = r; wdst.append(r)
OPEN_Q, SHUT_Q = {'Q55654238'}, {'Q11639308', 'Q63065035', 'Q811683', 'Q55653430', 'Q55570340', 'Q109551035', 'Q30108381', 'Q56556915', 'Q97317113', 'Q104664889', 'Q811979'}    # in use | closed, demolished, planned ...
def wstate(r):
    if r.get('closed'): return 'closed'
    s = (r.get('state') or '').rsplit('/', 1)[-1]
    return 'use' if s in OPEN_Q else 'closed' if s in SHUT_Q else 'other:' + s if s else ''
out = []
main_at = defaultdict(list)
for lon, lat, n, t in ST:
    if not in_use(t): continue
    if GM.near(lon, lat, 400): continue
    ws = wstate(state[t['wikidata']]) if t.get('wikidata') in state else ''
    if ws == 'closed': continue
    sc = (3 if ws == 'use' else 0) + 2 * bool(t.get('uic_ref')) + 2 * bool(t.get('network')) + bool(t.get('operator')) + bool(t.get('wikidata')) + bool(t.get('railway:ref') or t.get('ref')) + \
        2 * (t.get('train') == 'yes' or any(t.get(k) == 'yes' for k in URB)) + (t.get('public_transport') == 'station') + (t.get('railway') in ('station', 'tram_stop'))
    out.append((country_code(lon, lat), sc, t.get('name'), t.get('name:en', ''), n, round(lon, 5), round(lat, 5), t.get('railway', ''), t.get('station', ''), t.get('network', ''), t.get('operator', ''), t.get('wikidata', ''), ws))
# the track each lies on, and runs of them along it
RAIL = [w for w, (t, c, r) in W.items() if t.get('railway') in ('rail', 'narrow_gauge') + URB and t.get('service') not in ('yard', 'spur', 'siding', 'crossover')]
want = defaultdict(list)
for i, r in enumerate(out):
    for a in (-1, 0, 1):
        for b in (-1, 0, 1): want[(math.floor(r[5] / 0.005) + a, math.floor(r[6] / 0.005) + b)].append(i)
best = {}
for w in RAIL:
    c = W[w][1]
    ks = set(map(tuple, np.floor(c / 0.005).astype(int).tolist()))
    for i in {i for k in ks for i in want.get(k, ())}:
        p = out[i]; kx = math.cos(math.radians(p[6]))
        Q = np.column_stack([(c[:, 0] - p[5]) * kx, c[:, 1] - p[6]]) * 111195; A, D = Q[:-1], np.diff(Q, axis=0)
        t_ = np.clip(-(A * D).sum(1) / np.maximum((D * D).sum(1), 1e-9), 0, 1); d = float(np.hypot(*(A + D * t_[:, None]).T).min())
        if d < best.get(i, (300, 0))[0]: best[i] = (d, w)
lab = {}
def g(x):
    while lab.get(x, x) != x: lab[x] = lab.get(lab[x], lab[x]); x = lab[x]
    return x
nd = {}
und = [w for w in RAIL if w not in drawn]
for w in und:
    for n in (int(W[w][2][0]), int(W[w][2][-1])):
        if n in nd: lab[g(w)] = g(nd[n])
        else: nd[n] = w
with open(os.path.join(OUT, 'stations.tsv'), 'w') as h:
    for i, r in sorted(enumerate(out), key=lambda a: (a[1][0], -a[1][1])):
        d, w = best.get(i, (999, 0)); t = W[w][0] if w else {}
        h.write('\t'.join(map(str, r + (round(d), t.get('railway', ''), t.get('usage', ''), t.get('name', ''), 'on a drawn way' if w in drawn else '', w))) + '\n')
runs = defaultdict(list)
for i, (d, w) in best.items():
    if w not in drawn: runs[g(w)].append(i)
with open(os.path.join(OUT, 'runs.tsv'), 'w') as h:
    for k, v in sorted(runs.items(), key=lambda a: -sum(out[i][1] for i in a[1])):
        c = Counter(W[best[i][1]][0].get('name', '') for i in v).most_common(2); u = Counter(W[best[i][1]][0].get('usage', '') for i in v).most_common(2)
        rl = Counter((r, RELS[r]['tags'].get('name', '')) for i in v for r in relof.get(best[i][1], ())).most_common(3)
        h.write('\t'.join(map(str, (out[v[0]][0], len(v), round(sum(out[i][1] for i in v) / len(v), 1), sum(out[i][12] == 'use' for i in v), c, u, [a for a, _ in rl], '; '.join(out[i][2] for i in sorted(v, key=lambda i: (out[i][5], out[i][6]))[:12]), out[v[0]][5], out[v[0]][6]))) + '\n')
print('stations on no line', len(out), Counter(r[0] for r in out).most_common(25))
# ---- Wikidata
def coord(r):
    m = re.match(r'Point\(([-\d.eE]+) ([-\d.eE]+)\)', r.get('coord', '')); return (float(m.group(1)), float(m.group(2))) if m else None
nw = Counter()
with open(os.path.join(OUT, 'wd_stations.tsv'), 'w') as h:
    for r in wdst:
        p = coord(r); s = wstate(r)
        if not p or s == 'closed' or s.startswith('other') or GM.near(*p, 600): continue
        o = GS.near(*p, 600)
        if o and not any(in_use(ST[i][3]) for d, i in o): continue
        nw[r['cc']] += 1
        h.write('\t'.join((r['cc'], s, r.get('label', ''), r.get('native', ''), r['i'].rsplit('/', 1)[1], f'{p[0]:.4f}', f'{p[1]:.4f}', r.get('opened', '')[:10],
                           ' '.join(x.rsplit('/', 1)[1] for x in r.get('cls', '').split()), ' '.join(x.rsplit('/', 1)[1] for x in r.get('lines', '').split()), ST[o[0][1]][3]['name'] if o else '')) + '\n')
print('Wikidata stations not on the map', sum(nw.values()), nw.most_common(25))
FT = [(float(W[w][1][len(W[w][1]) // 2][0]), float(W[w][1][len(W[w][1]) // 2][1]), w) for w, (t, c, r) in W.items() if t.get('railway') == 'funicular']; GF = Grid(FT)
k = 0
with open(os.path.join(OUT, 'wd_funicular.tsv'), 'w') as h:
    for r in json.load(open(os.path.join(WDQ, 'funicular.json'))):
        p = coord(r)
        if not p or wstate(r) == 'closed': continue
        a = GF.near(*p, 1500); on = any(FT[i][2] in drawn for d, i in a) or any(MAP[i][3] == 'f' for d, i in GM.near(*p, 1500))
        if on: continue
        k += 1; h.write('\t'.join((country_code(*p), wstate(r), r.get('label', ''), r['i'].rsplit('/', 1)[1], f'{p[0]:.4f}', f'{p[1]:.4f}', 'track mapped' if a else 'no track', ' '.join(str(FT[i][2]) for d, i in a[:3]))) + '\n')
print('Wikidata funiculars not on the map', k)
