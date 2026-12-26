"""Share of the stops that timetables and registers confirm (evidence.tsv) with a station of that kind on the map.
    python3 tools/audit/score.py full.json|network.json EVIDENCE.tsv [EXTRA network.json ...] [--by cc] """
import json, math, os, re, sys
from collections import Counter, defaultdict
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'world'))
from countries import country_code
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from evidence_rules import KEY, REACH, TECH, WIDE, same, within
A = [a for a in sys.argv[1:] if not a.startswith('--')]
KIND = {'tram': 'tl', 'metro': 'mlst', 'funicular': 'ftlr', 'rail': 'hrslm'}; LIM = {'tram': 150, 'metro': 250, 'funicular': 250, 'rail': 450}
P = []
for f in [A[0]] + A[2:]:
    F = json.load(open(f)); L = F['lines']
    P += [(s[2], s[3], {L[x][0] for x in s[5] if x < len(L)} | {s[4]}, s[0], s[1]) for s in F['stations'] if s[5]]
g = defaultdict(list)
for i, p in enumerate(P): g[(math.floor(p[0] * 100), math.floor(p[1] * 100))].append(i)
def hit(lon, lat, k, r, name=None, same=same):
    c = math.cos(math.radians(lat)); n = 1 + int(r / (1112 * max(c, .1)))
    for a in range(-n, n + 1):
        for b in range(-1 - int(r / 1112), 2 + int(r / 1112)):
            for i in g.get((math.floor(lon * 100) + a, math.floor(lat * 100) + b), ()):
                if P[i][2] & k and math.hypot((P[i][0] - lon) * c, P[i][1] - lat) * 111195 <= r and (not name or same(P[i][3], name) or same(P[i][4], name)): return True
    return False
def there(r, lon, lat):       # near enough, or (a railway station whose coordinates are a mile out: India's) one of its name further off
    k = set(KIND[r[1]]); return hit(lon, lat, k, LIM[r[1]]) or r[1] == 'rail' and hit(lon, lat, k, REACH(r[0]), r[4]) or hit(lon, lat, set('tlmshrf'), WIDE, r[4], lambda a, b: same(a, b) or within(a, b))
# entries looked at one by one and found not to be a gap in the map (a bus, a ferry, a closed line, a point where no train
# calls, coordinates miles out): not_stops.tsv, family, name, lon, lat, reason
_n = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'not_stops.tsv')
NOT = {}
for q in open(_n) if os.path.exists(_n) else ():
    q = q.rstrip('\n').split('\t'); NOT[(q[0], q[1], round(float(q[2]), 2), round(float(q[3]), 2))] = q[4]
rt, ro, rows = Counter(), Counter(), []
for r in open(A[1]):
    r = r.rstrip('\n').split('\t'); lon, lat = float(r[2]), float(r[3]); ok = there(r, lon, lat)
    key = KEY(r); rt[key] += 1; ro[key] += ok; rows.append((r, ok, key))
tot, bad, cc, why = Counter(), Counter(), Counter(), Counter(); seen = set()
for r, ok, key in rows:
    if r[0] not in ('N02', 'CH') and rt[key] >= 3 and ro[key] < 0.5 * rt[key]: tot['routes mostly off the map (buses, or whole lines)'] += 1; continue
    k = (r[1], round(float(r[2]), 3), round(float(r[3]), 3))
    if k in seen: continue
    seen.add(k)
    if not ok and TECH.search(r[4]): why['a border, a signal, a depot'] += 1; continue
    if not ok and (z := NOT.get((r[1], r[4], round(float(r[2]), 2), round(float(r[3]), 2)))): why[z] += 1; continue
    tot[r[1]] += 1; bad[r[1]] += not ok
    if not ok: cc[country_code(float(r[2]), float(r[3]))] += 1
n = sum(v for k, v in tot.items() if k in KIND); b = sum(bad.values())
print(f'{n} confirmed stops, {n - b} on the map ({100 * (n - b) / n:.2f}%), {b} missing', dict(bad), '| aside:', tot['routes mostly off the map (buses, or whole lines)'])
if why: print('looked at, not a gap:', sum(why.values()), why.most_common())
if (o := next((a[7:] for a in sys.argv if a.startswith('--rows=')), None)):
    with open(o, 'w') as f:
        for r, ok, key in rows:
            if not ok and not (rt[key] >= 3 and ro[key] < 0.5 * rt[key] and r[0] not in ('N02', 'CH')) and not TECH.search(r[4]) and (r[1], r[4], round(float(r[2]), 2), round(float(r[3]), 2)) not in NOT: f.write('\t'.join([country_code(float(r[2]), float(r[3])) or '?'] + r) + '\n')
print('missing by country', cc.most_common(40))
