"""Stations on the map where, by the timetables, no train stops: closed halts, yards, stations not opened yet.

    python3 tools/audit/closed.py BUILD GTFSDIR EVIDENCE.tsv [WDQDIR] [CC,CC] > list       (also BUILD/audit/closed.json)

Only for countries whose timetables are complete (COMPLETE): there a railway station without one timetabled call within reach is
closed, seasonal, or served by an operator that publishes nothing. ref/nodes.json holds what was decided: "drop" the first, "keep" the rest.
A line most of whose stations are such is listed apart (WHOLE): the line, not its stations, is the question.
"""
import json, math, os, re, sys, time, unicodedata
from collections import Counter, defaultdict
from evidence_rules import BUS
COMPLETE = 'NO SE DK FI EE LV LT PL DE FR BE NL LU CH AT CZ SK HU SI HR RO BG PT ES IT GB IE ME JP US CA AU NZ TW IL'.split()
B, GT, EV = sys.argv[1:4]; WD = sys.argv[4] if len(sys.argv) > 4 else ''; CC = sys.argv[5].split(',') if len(sys.argv) > 5 else COMPLETE
b = json.load(open(os.path.join(B, 'network.json'))); ST = b['stations']; today = time.strftime('%Y%m%d')
P = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world/ref/nodes.json'); KEEP = [tuple(k) for k in json.load(open(P)).get('keep', [])] if os.path.exists(P) else []
def fold(n): return re.sub(r'[\W_]+', '', re.sub(r'\b(?:station|stasjon|bahnhof|bf|gare|zast|zastavka|hp|stop)\b\.?', lambda m: {'zast': 'z', 'zastavka': 'z'}.get(m[0].rstrip('.'), ''), ''.join(c for c in unicodedata.normalize('NFKD', (n or '').lower()) if not unicodedata.combining(c))))
def dice(a, b):
    a, b = fold(a), fold(b)
    if not a or not b: return 0
    if a == b: return 1
    x, y = Counter(a[i:i + 2] for i in range(len(a) - 1)), Counter(b[i:i + 2] for i in range(len(b) - 1)); s = sum(x.values()) + sum(y.values())
    return 2 * sum((x & y).values()) / s if s else 0
g = defaultdict(dict)
def put(x, y, nm, n, src):
    k = (round(x, 4), round(y, 4)); c = g[(math.floor(x * 50), math.floor(y * 50))]
    if k not in c or c[k][3] < n: c[k] = (x, y, nm, n, src)
for fn in sorted(os.listdir(os.path.join(GT, 'routes'))):
    if not fn.endswith('.json'): continue
    f = json.load(open(os.path.join(GT, 'routes', fn))); c = Counter()
    for rid, sh, lg, ty, ag, trips, end, ss in f['routes']:
        if end and end < today or BUS.search(f'{sh} {lg} {ag}'): continue
        for s, n in ss: c[s] += n
    for s, n in c.items():
        nm, x, y = f['stops'].get(s, ['', None, None])
        if x is not None and y is not None: put(x, y, nm, n, fn[:-5])
for r in open(EV):
    r = r.rstrip('\n').split('\t')
    if r[0] in ('N02', 'CH'): put(float(r[2]), float(r[3]), r[4], 99, r[0])
def call(s):
    nat, en, x, y = ST[s][:4]; c = math.cos(math.radians(y)); w = 1 + int(1500 / 2224 / max(c, .15))
    for i in range(-w, w + 1):
        for j in (-1, 0, 1):
            for a, b_, nm, n, src in g.get((math.floor(x * 50) + i, math.floor(y * 50) + j), {}).values():
                d = math.hypot((a - x) * c, b_ - y) * 111195
                if d < 200 or d < 1500 and max(dice(nm, nat), dice(nm, en)) >= .8: return nm, n, src
wd = defaultdict(list)
if WD:
    for fn in os.listdir(WD):
        if fn.startswith('st_') and fn.endswith('.json'):
            for r in json.load(open(os.path.join(WD, fn))):
                m = re.match(r'Point\(([-\d.]+) ([-\d.]+)\)', r.get('coord') or ''); q = (r.get('state') or '').rsplit('/', 1)[-1]
                if m and (r.get('closed') or q and q not in ('Q55654238', 'Q56651571', 'Q55570821', 'Q29415466')): x, y = float(m[1]), float(m[2]); wd[(math.floor(x * 100), math.floor(y * 100))].append((x, y, r, q))
STATE = {'Q11639308': 'decommissioned', 'Q55570340': 'closed', 'Q111802839': 'not in operation', 'Q12377751': 'being built', 'Q811683': 'proposed', 'Q110713763': 'never used', 'Q55653430': 'closed for now', 'Q30108381': 'cancelled', 'Q63065035': 'abandoned'}
def wiki(s):
    nat, en, x, y = ST[s][:4]
    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            for a, b_, r, q in wd.get((math.floor(x * 100) + i, math.floor(y * 100) + j), ()):
                if math.hypot((a - x) * math.cos(math.radians(y)), b_ - y) * 111195 < 600 and max(dice(r.get(k), n) for k in ('label', 'native') for n in (nat, en)) >= .7: return ' '.join(filter(None, (STATE.get(q, q), (r.get('closed') or '')[:4])))
on = defaultdict(list)
for l in b['lines']:
    if l[0] and l[0] in 'rsh':
        for s in {s for q in [l[6]] + l[7] for s in q}: on[s].append(l)
no = {s for s in on if ST[s][8] in CC and not call(s)}
def kept(s): return any(abs(ST[s][2] - k[0]) < .003 and abs(ST[s][3] - k[1]) < .003 for k in KEEP)
no = {s for s in no if not kept(s)}
whole = [l for l in b['lines'] if l[0] and l[0] in 'rsh' and l[6] and len({s for q in [l[6]] + l[7] for s in q} & no) >= .6 * len({s for q in [l[6]] + l[7] for s in q})]
# how trains leave it out: "mid 1" they stop on both sides of it (or of a run of that many), "end 4" the last 4 of the line, "all"
ws = {s for l in whole for q in [l[6]] + l[7] for s in q}; out = defaultdict(list); how = {}
for l in b['lines']:
    if not l[0] or l[0] not in 'rsh' or any(l is w for w in whole): continue
    for q in [l[6]] + l[7]:
        i = 0
        while i < len(q):
            j = i
            while j < len(q) and q[j] in no: j += 1
            for s in q[i:j]: k = (0 if i and j < len(q) else 1, j - i); how[s] = min(how.get(s, (9, 9)), k)
            i = max(j, i + 1)
def howto(s): return f"{('mid', 'end')[how[s][0]]} {how[s][1]}" if s in how else 'all'
for s in no: out[ST[s][8]].append([ST[s][0], ST[s][1], round(ST[s][2], 5), round(ST[s][3], 5), s, wiki(s) or '', sorted({(l[2] or l[1]) for l in on[s]})[:3], s in ws and all(any(l is w for w in whole) for l in on[s]), howto(s)])
os.makedirs(os.path.join(B, 'audit'), exist_ok=True)
json.dump(out, open(os.path.join(B, 'audit', 'closed.json'), 'w'), ensure_ascii=False)
for c in sorted(out):
    l = [r for r in out[c] if not r[7]]; print(f'\n## {c} {len(l)} on served lines (+{len(out[c]) - len(l)} on lines of the list below)'); print(' ; '.join(f"{r[1] or r[0]} [{r[8]}]{'{' + r[5] + '}' if r[5] else ''} <{(r[6] or [''])[0][:26]}>" for r in sorted(l, key=lambda r: ((r[6] or [''])[0], r[3]))))
print('\n## WHOLE lines')
for l in sorted(whole, key=lambda l: ST[l[6][0]][8]): q = {s for q in [l[6]] + l[7] for s in q}; print(ST[l[6][0]][8], l[0], l[2] or l[1], f'{len(q & no)}/{len(q)}', '|', ST[l[6][0]][1], '–', ST[l[6][-1]][1])
