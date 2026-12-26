"""Stops of another railway on a line: a station no timetabled service that calls at the line's other stations calls at.

    python3 tools/audit/foreign.py raw_world.pickle state/served.json.gz BUILD/network.json [BUILD/sources.json]

A railway relation without its own stops takes the stations along its track, and where two railways run side by side some are the
other's (Boston's Red Line stations on the Kingston Line, Keisei's beside JR's). For each stop of a railway line that some
timetabled route serves: the most of the line's other stops that one of those routes also calls at. None, where the stops round it
have services along the line, is listed, and so is one that only trams or metros call at, with no train within 350 m ("urban");
confirmed ones go into tools/world/ref/nodes.json "not"."""
import gzip, json, math, os, sys
from collections import defaultdict
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world')); import rawio
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); from evidence_rules import fold
raw, served, net = sys.argv[1:4]
b = json.load(open(net)); ST = b['stations']; SRC = json.load(open(sys.argv[4])) if len(sys.argv) > 4 else None
R = json.load(gzip.open(served))['routes']; use = {n for r in R for n in r[5]}
N = {n: v for n, v in rawio.load(raw)['stations'].items() if n in use}
g = defaultdict(list)
for i, s in enumerate(ST): g[(math.floor(s[2] * 100), math.floor(s[3] * 100))].append(i)
def m(lon, lat, s): return math.hypot((s[2] - lon) * math.cos(math.radians(lat)), s[3] - lat) * 111320
of = {}
for n, (lon, lat, t) in N.items():
    c = [(m(lon, lat, ST[i]), i) for a in (-1, 0, 1) for e in (-1, 0, 1) for i in g.get((math.floor(lon * 100) + a, math.floor(lat * 100) + e), ())]
    nm = fold(t.get('name')); same = [i for d, i in sorted(c) if d < 800 and nm and fold(ST[i][0]) == nm]
    of[n] = set(same) | {i for d, i in c if d < 60}
rail = {n for r in R if r[0] == 'rail' for n in r[5]}; rg = defaultdict(list)
for n in rail & set(N): rg[(math.floor(N[n][0] * 100), math.floor(N[n][1] * 100))].append((0, 0, *N[n][:2]))
def trains(s): x, y = ST[s][2:4]; return any(m(x, y, q) < 350 for a in (-1, 0, 1) for e in (-1, 0, 1) for q in rg.get((math.floor(x * 100) + a, math.floor(y * 100) + e), ()))
RT = [{i for n in r[5] for i in of.get(n, ())} for r in R]; at = defaultdict(list)
for k, q in enumerate(RT):
    for i in q: at[i].append(k)
out = []
for li, l in enumerate(b['lines']):
    if l[0] not in 'hrs' or len(l[6]) < 4: continue
    q = l[6] + [s for br in l[7] for s in br[1:]]; Q = set(q); best = []
    for s in q:
        far = {x for x in Q if m(*ST[s][2:4], ST[x]) > 500}; best.append(max((len(RT[k] & far) for k in at[s]), default=-1))
    for i, s in enumerate(q):
        near = [x for x in best[max(0, i - 4):i] + best[i + 1:i + 5] if x >= 0]
        fams = sorted({R[k][0] for k in at[s]}); urban = bool(fams) and 'rail' not in fams and not trains(s)
        if urban and sum(trains(x) for x in q) >= 0.6 * len(q) or not (fams and 'rail' not in fams) and best[i] == 0 and len(near) >= 3 and sum(x >= 2 for x in near) >= 0.6 * len(near):
            out.append((l[12] if isinstance(l[12], str) else '', l[0], l[2], SRC[li][:3] if SRC else '', ST[s][0], ST[s][1], ('urban ' if urban else '') + '/'.join(fams), R[at[s][0]][3][:30]))
for x in sorted(out, key=lambda x: (x[0], x[2])): print('\t'.join(map(str, x)))
print(len(out), 'stops no service of the line calls at')
