"""Lines of the map no timetable knows, where the timetables cover the other lines around: closed, suspended, not yet open or
wrong.   python3 tools/audit/reverse.py network.json EVIDENCE.tsv OUT.tsv [sources.json]"""
import json, math, sys
from collections import Counter, defaultdict
F = json.load(open(sys.argv[1])); L, S = F['lines'], F['stations']; SRC = json.load(open(sys.argv[4])) if len(sys.argv) > 4 else None
C = [c[0] for c in F['countries']] if 'countries' in F else None
g = defaultdict(list)
for r in open(sys.argv[2]):
    r = r.split('\t'); lon, lat = float(r[2]), float(r[3]); g[(math.floor(lon * 100), math.floor(lat * 100))].append((lon, lat, r[1]))
OK = {'t': {'tram', 'metro', 'rail'}, 'l': {'tram', 'metro', 'rail'}, 'm': {'metro', 'rail', 'tram'}, 'f': {'funicular', 'tram', 'rail', 'metro'}, 's': {'rail', 'metro', 'tram'}, 'r': {'rail'}, 'h': {'rail'}}
LIM = {'t': 200, 'l': 300, 'm': 350, 'f': 350, 's': 600, 'r': 900, 'h': 1200}
def seen(lon, lat, k):
    r = LIM[k]; c = math.cos(math.radians(lat)); n = 1 + int(r / (1112 * max(c, .1)))
    return any(f in OK[k] and math.hypot((x - lon) * c, y - lat) * 111195 <= r for a in range(-n, n + 1) for b in (-1, 0, 1) for x, y, f in g.get((math.floor(lon * 100) + a, math.floor(lat * 100) + b), ()))
memo = {}
def conf(s, k):
    if (s, k) not in memo: memo[(s, k)] = seen(S[s][2], S[s][3], k)
    return memo[(s, k)]
live = [i for i, l in enumerate(L) if l[0] and l[6] and not l[10]]
sh = {}; cell = defaultdict(list)
for i in live:
    l = L[i]; xs = {x for q in [l[6]] + l[7] for x in q}; sh[i] = sum(conf(x, l[0]) for x in xs) / len(xs)
    m = S[l[6][len(l[6]) // 2]]; cell[(round(m[2] * 2), round(m[3] * 2), 'u' if l[0] in 'tlmf' else 'r')].append(i)
rows = []
for i in live:
    l = L[i]
    if sh[i] >= 0.4: continue
    m = S[l[6][len(l[6]) // 2]]; k = (round(m[2] * 2), round(m[3] * 2)); u = 'u' if l[0] in 'tlmf' else 'r'
    oth = [sh[j] for a in (-1, 0, 1) for b in (-1, 0, 1) for j in cell.get((k[0] + a, k[1] + b, u), ()) if j != i]
    if len(oth) < 2: continue
    oth.sort(); med = oth[len(oth) // 2]
    if med < 0.85: continue
    rows.append((C[l[12]] if C else l[12], l[0], round(sh[i], 2), len(l[6]), len(oth), l[2] or l[1], l[1], S[l[6][0]][1] or S[l[6][0]][0], S[l[6][-1]][1] or S[l[6][-1]][0], round(m[2], 3), round(m[3], 3), ' '.join(map(str, SRC[i][:5])) if SRC else i))
with open(sys.argv[3], 'w') as f:
    for r in sorted(rows): f.write('\t'.join(map(str, r)) + '\n')
print('lines no timetable knows among covered neighbours:', len(rows), Counter(r[0] for r in rows).most_common(30))
