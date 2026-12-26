"""EVIDENCE.tsv for confirm.py: every stop the timetables (tools/audit/gtfs.py) and registers (Japan's N02, the Swiss register) serve
by rail.   python3 tools/audit/evidence.py GTFSDIR REFDIR OUT.tsv [today YYYYMMDD]"""
import csv, glob, json, os, re, sys, time
from collections import Counter
D, REF, OUT = sys.argv[1:4]; TODAY = sys.argv[4] if len(sys.argv) > 4 else time.strftime('%Y%m%d')
from evidence_rules import FAM, BUS, OLD, NOT_RAIL
out = {}
for fn in sorted(os.listdir(os.path.join(D, 'routes'))):
    if not fn.endswith('.json'): continue
    f = json.load(open(os.path.join(D, 'routes', fn)))
    for rid, sh, lg, ty, ag, trips, end, ss in f['routes']:
        if end and end < str(int(TODAY[:4]) - 1) + TODAY[4:] or BUS.search(f'{sh} {lg} {ag}') or OLD.search(f'{sh} {lg} {ag}') or len(ss) < 2 or NOT_RAIL(f['feed'], ty): continue
        med = sorted(n for _, n in ss)[len(ss) // 2] or 1
        for s, n in ss:
            nm, lon, lat = f['stops'].get(s, ['', None, None])
            if lon is None or abs(lon) + abs(lat) < 1 or n < 0.25 * med: continue
            k = (FAM(ty), round(lon, 4), round(lat, 4)); e = out.setdefault(k, ['gtfs ' + f['feed'], lon, lat, nm, Counter()]); e[4][f'{ag or f["provider"]}: {sh or lg}'] += n
# lines N02 still lists whose trains have stopped running (floods; replaced by buses, or by BRT): (line, all but these stations)
CLOSED = {'美祢線': {'厚狭', '長門市'}}
SHUT = {'肥薩線': '段 坂本 葉木 鎌瀬 瀬戸石 海路 吉尾 白石 球泉洞 一勝地 那良口 渡 西人吉 大畑 矢岳 真幸', '津軽線': '中小国 大平 津軽二股 大川平 今別 津軽浜名 三厩',
        '日田彦山線': '歓遊舎ひこさん 豊前桝田 彦山 筑前岩屋 大行司 宝珠山 大鶴 今山'}
def shut(line, name): return name in SHUT[line].split() if line in SHUT else line in CLOSED and name not in CLOSED[line]
n = Counter()
with open(OUT, 'w') as h:
    for (fam, _, _), (src, lon, lat, nm, r) in out.items():
        n[fam] += 1; h.write('\t'.join((src, fam, f'{lon:.5f}', f'{lat:.5f}', nm.replace('\t', ' '), ', '.join(k for k, _ in r.most_common(3)).replace('\t', ' '), str(sum(r.values())))) + '\n')
    for p in glob.glob(os.path.join(REF, 'N02/UTF-8/*Station.geojson')):
        for g in json.load(open(p))['features']:
            a = g['properties']; c = g['geometry']['coordinates']; c = c[len(c) // 2]; k = a['N02_001']      # 13 cable, 14 / 15 monorail, 16 guided bus / AGT, 21 tram, 24 trolley / guideway bus
            fam = 'funicular' if k == '13' else 'tram' if k == '21' else 'metro' if k in ('14', '15', '16', '22', '23') else 'rail'
            if k == '21' and re.search('大阪市高速|近畿日本|北大阪急行|大阪港', a['N02_004']): fam = 'metro'       # metros built under the tramway act
            if k in ('17', '24', '25') or shut(a['N02_003'], a['N02_005']): continue
            n['N02'] += 1; h.write('\t'.join(('N02', fam, f'{c[0]:.5f}', f'{c[1]:.5f}', a['N02_005'], f"{a['N02_004']}: {a['N02_003']}")) + '\n')
    p = os.path.join(REF, 'ch/Betriebspunkt.csv')
    if os.path.exists(p):
        for r in csv.DictReader(open(p, encoding='utf-8-sig')):
            k = r['Verkehrsmittel_Bezeichnung']
            if r['Betriebspunkttyp_Code'] not in ('VP', 'VPG') or not re.search('Zug|Tram|Standseil|Zahnrad|Metro', k): continue
            y, x = (float(r['E']) - 2600000) / 1e6, (float(r['N']) - 1200000) / 1e6
            lon = (2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * x * x - 0.0436 * y ** 3) * 100 / 36
            lat = (16.9023892 + 3.238272 * x - 0.270978 * y * y - 0.002528 * x * x - 0.0447 * y * y * x - 0.0140 * x ** 3) * 100 / 36
            fam = 'tram' if 'Tram' in k else 'funicular' if 'Standseil' in k else 'metro' if 'Metro' in k else 'rail'
            n['CH'] += 1; h.write('\t'.join(('CH', fam, f'{lon:.5f}', f'{lat:.5f}', r['Name'].split(', ')[-1] if fam == 'tram' else r['Name'], r['Transportunternehmen_Abkuerzung'] + ': ' + k)) + '\n')
print(dict(n))
