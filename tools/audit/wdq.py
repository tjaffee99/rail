"""Wikidata side of the coverage audit (query.wikidata.org): what exists, whatever OSM relations say.

    python3 tools/audit/wdq.py OUTDIR            stations, funiculars, lines and systems, per country, cached as OUTDIR/*.json

Rows: item, label (English, else native), native label, lon, lat, and the dates and states that tell a closed or planned one.
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
def ask(q, tries=6):
    for k in range(tries):
        try:
            req = urllib.request.Request('https://query.wikidata.org/sparql', data=urllib.parse.urlencode({'query': q}).encode(),
                                         headers={'Accept': 'application/sparql-results+json', 'User-Agent': 'rail-coverage-audit/1.0 (batch, 2 parallel)'})
            with urllib.request.urlopen(req, timeout=75) as r: b = r.read()
            return [{k: v['value'] for k, v in x.items()} for x in json.loads(b)['results']['bindings']]
        except Exception as e:
            code = getattr(e, 'code', 0); wait = int(getattr(e, 'headers', {}).get('Retry-After', 0) or 0) if code == 429 else 0
            if code in (400,): raise
            err = e; time.sleep(max(wait, 4 * (k + 1)))
    raise RuntimeError(str(err)[:200])
def job(name, q):
    p = os.path.join(OUT, name + '.json')
    if os.path.exists(p): return name, None
    try: r = ask(q)
    except Exception as e: return name, 'FAILED ' + str(e)[:120]
    json.dump(r, open(p, 'w'), ensure_ascii=False); return name, len(r)
def body(cls, cc, extra=''):
    return f'''SELECT ?i (SAMPLE(?c) AS ?coord) (SAMPLE(?en) AS ?label) (SAMPLE(?nat) AS ?native) (SAMPLE(?x) AS ?closed) (SAMPLE(?o) AS ?opened)
 (SAMPLE(?su) AS ?state) (GROUP_CONCAT(DISTINCT ?t; separator=" ") AS ?cls) (GROUP_CONCAT(DISTINCT ?ln; separator=" ") AS ?lines) (SAMPLE(?osm) AS ?rel) WHERE {{
 {cls} {cc} OPTIONAL {{ ?i wdt:P625 ?c }} OPTIONAL {{ ?i rdfs:label ?en FILTER(LANG(?en)="en") }}
 OPTIONAL {{ ?i wdt:P17/wdt:P37/wdt:P424 ?lc . ?i rdfs:label ?nat FILTER(LANG(?nat)=?lc) }}
 OPTIONAL {{ ?i wdt:P3999|wdt:P576|wdt:P582 ?x }} OPTIONAL {{ ?i wdt:P1619|wdt:P571 ?o }} OPTIONAL {{ ?i wdt:P5817 ?su }}
 OPTIONAL {{ ?i wdt:P31 ?t }} OPTIONAL {{ ?i wdt:P81 ?ln }} OPTIONAL {{ ?i wdt:P402 ?osm }} {extra} }} GROUP BY ?i'''
CC = 'AD AE AF AL AM AO AR AT AU AZ BA BD BE BF BG BJ BO BR BW BY CA CD CG CH CI CL CM CO CR CU CZ DE DJ DK DO DZ EC EE EG ER ES ET FI FR GA GB GE GH GN GR GT HK HN HR HU ID IE IL IM IN IQ IR IS IT JE JO JP KE KG KH KP KR KW KZ LA LB LI LK LT LU LV LY MA MC MD ME MG MK ML MM MN MO MR MU MW MX MY MZ NA NG NI NL NO NP NZ OM PA PE PH PK PL PR PS PT PY QA RO RS RU SA SD SE SG SI SK SN SV SY SZ TG TH TJ TM TN TR TW TZ UA UG US UY UZ VE VN XK YE ZA ZM ZW'.split()
if __name__ == '__main__':
    p = os.path.join(OUT, 'countries.json')
    if not os.path.exists(p):
        json.dump({r['iso']: r['c'].rsplit('/', 1)[1] for r in ask('SELECT ?c ?iso WHERE { ?c wdt:P297 ?iso }')}, open(p, 'w'))
    Q = json.load(open(p))
    jobs = [('funicular', body('?i wdt:P31/wdt:P279* wd:Q142031 .', 'OPTIONAL { ?i wdt:P17 ?cc }').replace('(SAMPLE(?osm) AS ?rel)', '(SAMPLE(?osm) AS ?rel) (SAMPLE(?cc) AS ?country)')),
            ('systems', body('VALUES ?k { wd:Q5503 wd:Q15640053 wd:Q1268865 wd:Q1412403 wd:Q95723 wd:Q3407658 wd:Q1311670 } ?i wdt:P31 ?k .', 'OPTIONAL { ?i wdt:P17 ?cc }').replace('(SAMPLE(?osm) AS ?rel)', '(SAMPLE(?osm) AS ?rel) (SAMPLE(?cc) AS ?country)'))]
    for c in CC:
        if c not in Q: continue
        jobs.append((f'st_{c}', body('?i wdt:P17 wd:%s . ?i wdt:P31 ?k0 . ?k0 wdt:P279* wd:Q55488 .' % Q[c], '')))
        jobs.append((f'ln_{c}', body('?i wdt:P17 wd:%s . ?i wdt:P31 ?k0 . ?k0 wdt:P279* wd:Q728937 .' % Q[c], '')))
    with ThreadPoolExecutor(4) as ex:
        for n, r in ex.map(lambda a: job(*a), jobs):
            if r is not None: print(n, r, flush=True)
    print('WDQDONE', flush=True)
