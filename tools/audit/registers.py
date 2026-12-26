"""National registers against the map: Japan's N02 railway data (every licensed line and station) and the Swiss register of
public transport stops.

    python3 tools/audit/registers.py full.json REFDIR        (REFDIR/N02/UTF-8/*.geojson, REFDIR/ch/*.csv)
"""
import csv, glob, json, math, os, re, sys
from collections import Counter, defaultdict
F = json.load(open(sys.argv[1])); REF = sys.argv[2]
S = [s for s in F['stations'] if s[5]]
g = defaultdict(list)
for i, s in enumerate(S): g[(round(s[2], 2), round(s[3], 2))].append(i)
def near(lon, lat, r):
    out = []
    for a in (-1, 0, 1):
        for b in (-1, 0, 1):
            for i in g.get((round(lon + a / 100, 2), round(lat + b / 100, 2)), ()):
                d = math.hypot((S[i][2] - lon) * math.cos(math.radians(lat)), S[i][3] - lat) * 111195
                if d <= r: out.append((d, S[i][0]))
    return sorted(out)
p = glob.glob(os.path.join(REF, 'N02/UTF-8/*Station.geojson'))
if p:
    fold = lambda n: re.sub(r'[（(].*?[)）]|駅$', '', n).replace('ヶ', 'ケ')
    L = defaultdict(list)
    for f in json.load(open(p[0]))['features']:
        a = f['properties']; c = f['geometry']['coordinates']; c = c[len(c) // 2]
        L[(a['N02_004'], a['N02_003'], a['N02_001'])].append((a['N02_005'], c[0], c[1]))
    miss = []
    for k, st in L.items():
        m = [x for x in st if not near(x[1], x[2], 350)]
        if m: miss.append((len(m), len(st), k, m))
    print('N02 lines', len(L), 'stations', sum(map(len, L.values())), '| lines with a station off the map', len(miss), 'stations', sum(m[0] for m in miss))
    for n, t, k, m in sorted(miss, key=lambda x: (-(x[0] / x[1]), -x[0])): print(f'  {n}/{t}', k, [f'{x[0]} {x[1]:.4f},{x[2]:.4f}' for x in m][:8])
p = os.path.join(REF, 'ch/Betriebspunkt.csv')
if os.path.exists(p):
    def wgs(E, N):       # LV95 -> WGS84 (swisstopo's approximate formulas, ~1 m)
        y, x = (E - 2600000) / 1e6, (N - 1200000) / 1e6
        lon = 2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3
        lat = 16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3
        return lon * 100 / 36, lat * 100 / 36
    n, miss = Counter(), defaultdict(list)
    for r in csv.DictReader(open(p, encoding='utf-8-sig')):
        k = r['Verkehrsmittel_Bezeichnung']
        if r['Betriebspunkttyp_Code'] not in ('VP', 'VPG') or not re.search('Zug|Tram|Standseil|Zahnrad|Metro', k): continue
        lon, lat = wgs(float(r['E']), float(r['N'])); n[k] += 1
        if not near(lon, lat, 200 if 'Tram' in k else 350): miss[(k, r['Transportunternehmen_Abkuerzung'])].append(f"{r['Name']} {lon:.4f},{lat:.4f}")
    print('Swiss stops', dict(n), '| off the map', sum(map(len, miss.values())))
    for k, v in sorted(miss.items()): print('  ', k, len(v), v[:14])
