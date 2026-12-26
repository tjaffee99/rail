"""The Czech national timetable (CIS JŘ, one XML message per train) as a feed of tools/audit/gtfs.py's form.

    python3 tools/audit/cisjr.py JR2027.ZIP raw_world.pickle GTFSDIR

Its places have a name and a code but no position: the position is the OSM station's of that code (uic_ref) or name.
"""
import os, sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../world')); import rawio
import json, re, unicodedata, zipfile
from collections import Counter, defaultdict
def fold(n):
    n = ''.join(c for c in unicodedata.normalize('NFKD', n.lower()) if not unicodedata.combining(c))
    n = re.sub(r'\s*\([^)]*\)', '', n)
    for a, b in ((r'\bhl\.\s*n\.?|\bhlavni nadrazi\b', 'hln'), (r'\bzast(?:avka|\.)', 'zast'), (r'\bpredm(?:esti|\.)', 'predm'), (r'\bn\.\s*l\.|\bnad labem\b', 'nl'), (r'\bseverni\b|\bsev\.', 'sev'), (r'\bdolni n(?:adrazi|\.)', 'doln'), (r'\bhorni n(?:adrazi|\.)', 'horn')): n = re.sub(a, b, n)
    return re.sub(r'[\W_]+', '', n)
def words(n): return re.findall(r'\w+', ''.join(c for c in unicodedata.normalize('NFKD', n.lower()) if not unicodedata.combining(c)))
ALL = []        # (words, node) of every station: for the shortened names ("Rožnov p.R.", "Vikýřovice z")
def short(n):
    n = re.sub(r'\bú\.r\.', '', n); n = re.sub(r' z$', ' zastávka', re.sub(r' Hp$', '', n))
    a = [w for w in words(n)]
    if not a or len(a[0]) < 3 and len(a) < 2: return []
    def fits(b): return len(b) == len(a) and all(y.startswith(x) for x, y in zip(a, b))
    r = [v for b, v in ALL if fits(b)]
    return sorted(r) if len({(round(v[2], 2), round(v[3], 2)) for v in r}) == 1 else []
raw = rawio.load(sys.argv[2]); by, code = defaultdict(list), {}
for n, (x, y, t) in raw['stations'].items():
    if not (11.9 < x < 19.1 and 48.4 < y < 51.2) or t.get('railway') not in ('station', 'halt', 'stop') and t.get('public_transport') != 'station': continue
    if t.get('station') in ('subway', 'light_rail') or t.get('railway') == 'stop' and t.get('train') != 'yes': continue
    r = 0 if t.get('railway') in ('station', 'halt') else 1
    if t.get('name'): by[fold(t['name'])].append((r, n, x, y)); ALL.append((words(re.sub(r'\s*\([^)]*\)', '', t['name'])), (r, n, x, y)))
    u = re.sub(r'\D', '', t.get('uic_ref') or '')
    if len(u) >= 7 and u[:2] in ('54', '56') and (u[:2], u[2:7]) not in code: code[(u[:2], u[2:7])] = (x, y)
z = zipfile.ZipFile(sys.argv[1]); R, stops, miss, trains, memo = defaultdict(Counter), {}, Counter(), Counter(), {}
for f in z.namelist():
    b = z.read(f).decode('utf-8-sig', 'replace')
    if '<CommercialTrafficType>' not in b: continue
    line, seq = '', []
    for loc in b.split('<CZPTTLocation>')[1:]:
        nm = re.search(r'<PrimaryLocationName>([^<]*)', loc); cd = re.search(r'<LocationPrimaryCode>(\d+)', loc); cc = re.search(r'<CountryCodeISO>(\w+)', loc)
        ln = re.search(r'CZPassengerServiceNumber</Name>\s*<Value>([^<]*)', loc)
        if ln: line = ln.group(1)
        if nm and cd and '<TrainActivityType>0001<' in loc: seq.append((cc.group(1) if cc else 'CZ', cd.group(1).zfill(5), nm.group(1)))
    if len(seq) < 2: continue
    k = (line or 'x', *sorted((seq[0][2], seq[-1][2]))); trains[k] += 1
    for cc, cd, nm in seq:
        p = code.get(({'CZ': '54', 'SK': '56'}.get(cc), cd)); c = sorted(by.get(fold(nm), ()))
        if not c:
            if nm not in memo: memo[nm] = short(nm)
            c = memo[nm]
        if c: p = c[0][2:4]
        if not p: miss[(cc, nm)] += 1; continue
        sid = f'{cc}{cd}'; stops[sid] = [nm, round(p[0], 5), round(p[1], 5)]; R[k][sid] += 1
o = {'feed': 'x-cisjr', 'provider': 'CIS JŘ', 'cc': 'CZ', 'end': (re.findall(r'20\d\d', os.path.basename(sys.argv[1])) or [''])[0] + '1213',
     'routes': [[' '.join(k), '' if k[0] == 'x' else k[0], f'{k[1]} – {k[2]}', 2, 'CIS JŘ', trains[k], '', [[s, n] for s, n in c.most_common()]] for k, c in R.items() if len(c) > 1], 'stops': stops}
json.dump(o, open(os.path.join(sys.argv[3], 'routes', 'x-cisjr.json'), 'w'), ensure_ascii=False)
print('trains', sum(trains.values()), 'routes', len(o['routes']), 'stops', len(stops), 'not placed', len(miss), miss.most_common(40))
