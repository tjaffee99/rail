"""The reduced timetables (tools/audit/gtfs.py) against a build's stations: rail routes with stops that have no station on the
map.   python3 tools/audit/gtfs_check.py full.json DIR OUT.tsv [today YYYYMMDD]

OUT.tsv, a row per route with a stop missing: cc, feed, provider, agency, type, route, trips, last day, missing / all, stops.
OUT.tsv.stops: a row per missing stop (merged within 150 m): cc, lon, lat, name, trips a feed runs there, share of the route's trips, last day, routes.
"""
import json, math, os, re, sys, time
from collections import Counter, defaultdict
F = json.load(open(sys.argv[1])); D, OUT = sys.argv[2:4]; TODAY = sys.argv[4] if len(sys.argv) > 4 else time.strftime('%Y%m%d')
S = [s for s in F['stations'] if s[5]]
g = defaultdict(list)
for i, s in enumerate(S): g[(math.floor(s[2] * 100), math.floor(s[3] * 100))].append(i)
def near(lon, lat, r):
    b = (1e9, None)
    k = 1 + int(r / (1112 * max(math.cos(math.radians(lat)), .1)))
    for a in range(-k, k + 1):
        for c in (-1, 0, 1):
            for i in g.get((math.floor(lon * 100) + a, math.floor(lat * 100) + c), ()):
                d = math.hypot((S[i][2] - lon) * math.cos(math.radians(lat)), S[i][3] - lat) * 111195
                if d < b[0]: b = (d, i)
    return b if b[0] <= r else None
FAM = lambda t: 'tram' if t in (0, 5) or 900 <= t <= 906 else 'metro' if t in (1, 12) or 400 <= t <= 405 else 'funicular' if t in (7, 1400) else 'rail'
LIM = {'tram': 200, 'metro': 350, 'funicular': 300, 'rail': 600}
rows, stops, nr, ns = [], {}, 0, 0
for fn in sorted(os.listdir(os.path.join(D, 'routes'))):
    if not fn.endswith('.json'): continue
    f = json.load(open(os.path.join(D, 'routes', fn)))
    for rid, sh, lg, ty, ag, trips, end, ss in f['routes']:
        if end and end < str(int(TODAY[:4]) - 1) + TODAY[4:]: continue          # a timetable over a year old
        if re.search(r'(?i)\bbus\b|rail replacement|schienenersatz|\bSEV\b|autocar|coach|ferry', f'{sh} {lg}'): continue
        fam = FAM(ty); nr += 1; miss = []; med = sorted(n for _, n in ss)[len(ss) // 2] or 1
        for s, n in ss:
            nm, lon, lat = f['stops'].get(s, ['', None, None])
            if lon is None or abs(lon) + abs(lat) < 1: continue
            ns += 1
            if near(lon, lat, LIM[fam]): continue
            sh_ = n / med                            # share of the route's trips that call there: a depot run or diversion is small
            if sh_ >= 0.15: miss.append(nm)
            k = (round(lon, 3), round(lat, 3)); e = stops.setdefault(k, [f['cc'], lon, lat, nm, 0, Counter(), end, 0])
            e[7] = max(e[7], sh_); e[4] += n; e[5][f"{f['feed']}:{ag or f['provider']}:{sh or lg}:{fam}"] += n; e[6] = max(e[6], end)
        if miss: rows.append((f['cc'], f['feed'], f['provider'][:40], ag[:40], fam, f'{sh} | {lg}'[:80], trips, end, len(miss), len(ss), '; '.join(miss[:12])))
with open(OUT, 'w') as h:
    for r in sorted(rows, key=lambda r: (r[0], r[2], -r[8] / r[9], -r[8])): h.write('\t'.join(map(str, r)) + '\n')
with open(OUT + '.stops', 'w') as h:
    for k, e in sorted(stops.items(), key=lambda a: (a[1][0], -a[1][4])): h.write('\t'.join(map(str, (e[0], round(e[1], 5), round(e[2], 5), e[3], e[4], round(e[7], 2), e[6], ', '.join(k for k, _ in e[5].most_common(4))))) + '\n')
print('routes', nr, 'with a stop off the map', len(rows), 'wholly', sum(r[8] == r[9] for r in rows), '| stops', ns, 'places missing', len(stops), Counter(e[0] for e in stops.values()).most_common(30))
