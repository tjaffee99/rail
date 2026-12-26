"""Openings (and closures) of urban rail that urbanrail.net lists, checked against a build: the two ends of every new stretch must
be stations of the map in that city.   python3 tools/audit/openings.py full.json|network.json [EXTRA network.json] [--page FILE]
    [--since 2025-06]
Prints the ones with an end missing, and what is about to open (a line on the map that is still to come is a mistake)."""
import datetime, difflib, html, json, math, os, re, subprocess, sys, unicodedata
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'world'))
A = [a for a in sys.argv[1:] if not a.startswith('--')]
def opt(k, d=None): return sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d
for k in ('--page', '--since'):
    if opt(k) in A: A.remove(opt(k))
def text(url, f=None):
    b = open(f, 'rb').read() if f else subprocess.run(['curl', '-sS', '-m', '60', '-A', 'Mozilla/5.0', url], capture_output=True).stdout
    t = b.decode('utf-8') if b.count(b'\xef\xbf\xbd') == 0 and not re.search(rb'[\x80-\xff](?![\x80-\xff])(?<![\x80-\xff]{2})', b) else b.decode('cp1252', 'replace')
    t = re.sub(r'(?s)<(script|style).*?</\1>', '', t); return html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', t)))
def fold(s):
    s = unicodedata.normalize('NFD', html.unescape(s or '').replace('ø', 'o').replace('ł', 'l').replace('ı', 'i').replace('ß', 'ss')).lower()
    s = re.sub(r'\([^)]*\)', ' ', ''.join(c for c in s if not unicodedata.combining(c)))
    s = re.sub(r'\b(?:station|railway station|metro|stop|gare|bahnhof|hbf|north|south|east|west|road|street|avenue|boulevard|ulitsa|lu|lujie|dajie|jie|nan|bei|dong|xi)\b', lambda m: {'dong': 'east', 'xi': 'west', 'nan': 'south', 'bei': 'north', 'lu': 'road', 'dajie': 'street', 'jie': 'street', 'ulitsa': 'street'}.get(m.group(), m.group() if m.group() in ('north', 'south', 'east', 'west') else ''), s)
    return re.sub(r'[^a-z0-9]+', '', s)
P = text('https://urbanrail.net/news.htm', opt('--page'))
MON = {m: i + 1 for i, m in enumerate('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split())}
ev = [(f'{m.group(3)}-{MON[m.group(2)[:3]]:02d}-{int(m.group(1)):02d}', m.group(4)) for m in
      re.finditer(r'(\d{1,2}) ([A-Z][a-z]{2,4}) (20\d\d) -- ?(.*?)(?=\d{1,2} [A-Z][a-z]{2,4} 20\d\d --|Next Openings|$)', P)]
since = opt('--since', '2025-06'); today = datetime.date.today().isoformat()
S = []; CITY = {}
for f in A:
    F = json.load(open(f)); L = F['lines']
    for s in F['stations']:
        ks = {L[x][0] for x in s[5] if x < len(L) and L[x][0] and not L[x][10]}
        if ks: S.append((s[2], s[3], fold(s[1]), s[1] or s[0], fold(s[0]), ks))
import geonamescache
best = {}
for c in geonamescache.GeonamesCache(min_city_population=15000).get_cities().values():
    for n in [c['name']] + c['alternatenames']:
        k = fold(n)
        if k and (k not in best or best[k][2] < c['population']): best[k] = (c['longitude'], c['latitude'], c['population'])
miss = 0
for d, t in ev:
    if d < since: continue
    p = [x.strip() for x in re.split(r'\s--\s?', t, maxsplit=1)]
    if len(p) < 2: continue
    city, rest = p; rest = re.split(r'> More info|NEW |\.\.\.', rest)[0]
    if 'closed' in rest: print('CLOSED ', d, city, '|', rest); continue
    c = next((best[fold(x)] for x in re.split(r'[/,]', city) if fold(x) in best), None)
    if c is None: print('?city  ', d, city, '|', rest); continue
    near = [s for s in S if abs(s[1] - c[1]) < 1 and abs(s[0] - c[0]) < 1.3 / max(.2, math.cos(math.radians(c[1])))]
    ends = [x for x in re.split(r'\s[—–�-]\s| & ', re.sub(r'\([^)]*(?:km|service|part)[^)]*\)?', '', re.sub(r'\[[^\]]*\]|\b(?:Line \d+|[A-Z]\w+ (?:Valley )?Line)\s+(?:Metro )?', '', rest))) if len(fold(x)) > 2]
    out = []
    for e in ends:
        alt = [fold(x) for x in re.split(r'/', e)] + [fold(e)]
        r = max(((difflib.SequenceMatcher(None, a, s[2]).ratio() if a not in s[2] or len(a) < 5 else 1, s[3]) for a in alt if len(a) > 2 for s in near), default=(0, ''))
        if r[0] < 0.8: out.append(f'{e.strip()} (closest: {r[1]} {r[0]:.2f})')
    if d > today:
        if not out: print('NOT OPEN YET, on the map?', d, city, '|', rest.strip())
        continue
    if out: miss += 1; print('MISSING', d, city, '|', rest.strip(), '| not found:', '; '.join(out))
print(sum(d >= since for d, _ in ev), 'openings since', since + ',', miss, 'with an end not on the map')
