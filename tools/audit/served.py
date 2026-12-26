"""The OSM station nodes that timetables and national registers say are served: passenger evidence for build_world.py.

    python3 tools/audit/served.py raw_world.pickle EVIDENCE.tsv OUT.json[.gz] [GTFSDIR]

OUT: {"rail": [node ids], "metro": [...], "tram": [...], "funicular": [...]}. A stop is matched to the station node of its name
near it, else to one right there; a route most of whose stops match nothing is not a railway (buses typed as trams) and
confirms nothing. With GTFSDIR (tools/audit/gtfs.py) OUT also has "routes": [family, short name, long name, agency, trips,
[node ids]] for every timetabled route (and every line of N02), the most frequent first: build_world.py takes the stops of services OSM does not map from them.
"""
import os, sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world')); import rawio
import gzip, json, math, pickle, re, sys, unicodedata
from collections import Counter, defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from evidence_rules import KEY, REACH, fold, same
raw = rawio.load(sys.argv[1]); N = raw['stations']; del raw
for n, tags in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world/ref/nodes.json')))['set'].items():      # corrected by an audit
    if (n := int(n)) in N: N[n] = (*N[n][:2], {k: v for k, v in (N[n][2] | tags).items() if v})
DEAD = re.compile(r'(?i)\b(?:disused|abandoned)\b|廃駅|廃止|폐역')
def rank(t): return 0 if t.get('railway') in ('station', 'halt') else 1 if t.get('railway') == 'tram_stop' or t.get('public_transport') == 'station' else 2 if t.get('railway') == 'stop' or t.get('public_transport') == 'stop_position' else 9
URB = ('subway', 'light_rail', 'monorail', 'tram', 'funicular')
def urban(t): return t.get('station') in URB or t.get('railway') == 'tram_stop' or any(t.get(k) == 'yes' for k in URB)
def ok(t, fam):
    if fam == 'rail': return t.get('train') == 'yes' or not urban(t) or t.get('light_rail') == 'yes'
    if fam == 'funicular': return True
    if fam == 'tram': return t.get('railway') == 'tram_stop' or t.get('tram') == 'yes' or t.get('light_rail') == 'yes' or t.get('station') in URB or t.get('railway') in ('stop', 'station', 'halt') and t.get('train') != 'yes'
    return urban(t) or t.get('railway') in ('station', 'stop', 'halt')
def alike(a, b):
    a, b = fold(a), fold(b)
    if not a or not b: return False
    if a in b or b in a: return min(len(a), len(b)) >= 2
    x, y = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return len(x & y) >= 0.55 * min(len(x), len(y)) if x and y else False
g = defaultdict(list)
for n, (lon, lat, t) in N.items():
    if t.get('name') and rank(t) < 9 and not any(t.get(k, 'no') != 'no' for k in ('disused', 'abandoned')) and not DEAD.search(t['name']) and t.get('station') not in ('freight', 'miniature'):
        g[(math.floor(lon * 100), math.floor(lat * 100))].append(n)
def near(lon, lat, r):
    c = math.cos(math.radians(lat)); k = 1 + int(r / (1112 * max(c, .1)))
    for a in range(-k, k + 1):
        for b in range(-1 - int(r / 1112), 2 + int(r / 1112)):
            for n in g.get((math.floor(lon * 100) + a, math.floor(lat * 100) + b), ()):
                x, y, t = N[n]; d = math.hypot((x - lon) * c, y - lat) * 111195
                if d <= r: yield d, n, t
FAR = {'rail': 1000, 'metro': 500, 'tram': 250, 'funicular': 300}; BY = {'rail': 120, 'metro': 120, 'tram': 45, 'funicular': 80}
rows, tot, hit = [], Counter(), Counter(); near_key = {}
for r in open(sys.argv[2]):
    r = r.rstrip('\n').split('\t'); fam, lon, lat, nm = r[1], float(r[2]), float(r[3]), r[4]
    best = None
    for d, n, t in near(lon, lat, REACH(r[0]) if fam == 'rail' else FAR[fam]):      # (a railway's coordinates may be a mile out: India's)
        if not ok(t, fam) or d > FAR[fam] and not (same(t.get('name'), nm) or same(t.get('name:en'), nm)): continue
        a = alike(t.get('name'), nm) or alike(t.get('name:en'), nm)
        if not a and d > BY[fam]: continue
        k = (not a, rank(t), d)
        if best is None or k < best[0]: best = (k, n)
    key = KEY(r); w = int(r[6]) + 1 if len(r) > 6 else 1; tot[key] += w; hit[key] += w * (best is not None)     # (by trips: the bus stops of its replacement buses are many, their trips few)
    rows.append((key, fam, best[1] if best else None, r)); near_key[(fam, round(lon, 4), round(lat, 4))] = (r[2], r[3])
out = defaultdict(set); aside = Counter()
for key, fam, n, r in rows:
    if key[0] not in ('N02', 'CH') and hit[key] < 0.6 * tot[key]: aside[key] += 1; continue
    if n: out[fam].add(n)
O = {k: sorted(v) for k, v in out.items()}
if len(sys.argv) > 4:
    from evidence_rules import BUS, OLD, FAM, NOT_RAIL
    node = {(fam, r[2], r[3]): n for key, fam, n, r in rows if n and key not in aside}; seen, R = set(), []
    for fn in sorted(os.listdir(os.path.join(sys.argv[4], 'routes'))):
        if not fn.endswith('.json'): continue
        f = json.load(open(os.path.join(sys.argv[4], 'routes', fn)))
        for rid, sh, lg, ty, ag, trips, end, ss in f['routes']:
            if BUS.search(f'{sh} {lg} {ag}') or OLD.search(f'{sh} {lg} {ag}') or len(ss) < 2 or NOT_RAIL(f['feed'], ty): continue
            fam = FAM(ty); med = sorted(n for _, n in ss)[len(ss) // 2] or 1; ns = []; w = 0
            for x, n in ss:
                nm, lon, lat = f['stops'].get(x, ['', None, None])
                if lon is None or n < 0.25 * med: continue
                k = node.get((fam, f'{lon:.5f}', f'{lat:.5f}')) or node.get((fam, *near_key.get((fam, round(lon, 4), round(lat, 4)), ('', ''))))
                if k: w += n
                if k and k not in ns: ns.append(k)
            if len(ns) < 2 or len(ns) < 0.6 * len(ss) and w < 0.7 * sum(n for _, n in ss) or (fam, frozenset(ns)) in seen: continue
            seen.add((fam, frozenset(ns))); R.append([fam, sh, lg, ag or f['provider'], trips, sorted(ns)])
    g = defaultdict(set)
    for key, fam, n, r in rows:
        if n and r[0] == 'N02': g[(fam, r[5])].add(n)
    R += [[fam, '', nm.split(': ', 1)[1], nm.split(': ', 1)[0], 0, sorted(ns)] for (fam, nm), ns in sorted(g.items()) if len(ns) >= 2]
    R.sort(key=lambda r: -r[4]); O['routes'] = R; print('routes', len(R))
(gzip.open if sys.argv[3].endswith('.gz') else open)(sys.argv[3], 'wt').write(json.dumps(O, separators=(',', ':')))
print({k: len(v) for k, v in O.items() if k != 'routes'}, 'no node for', sum(1 for k, f, n, r in rows if n is None and k not in aside), '| routes set aside', len(aside), [f'{a} {b}' for (a, b), n in aside.most_common(12)])
