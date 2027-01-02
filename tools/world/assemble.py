"""Merge the China network and the rest-of-world network into the files the site loads.

    python3 tools/world/assemble.py [--world build/world/network.json build/world/geometry.pickle]
                                    [--china build/china] [--out-data data] [--out-build build]
                                    [--overrides tools/world/ref/overrides.json] [--prev <previous build dir>] [--lean DIR [--ways]]
                                    [--tourist build/tourist/network.json build/tourist/geometry.pickle]

  --tourist  the lines run for tourists (build_world.py --tourist): added after everything else, on the stations the map has
           where they call at them, listed in index.json / full.json "tourist" so that the site can hide them

  --prev   keep the line and station ids of that build (its ids.json, below); without it (the first build, or to
           start over) ids are positional as they always were: by country, then build order
  --lean   read the way lists of the lines instead of loading the geometry pickles: the world's from the lines.pickle
           build_world.py writes next to its geometry.pickle, else (and China's) from DIR (world_lines.pickle,
           china_lines.pickle: made there on the first run from the geometry pickles, remade when they change); no
           build/geometry.pickle then, only build/lines.pickle (make_tiles.py takes the ways from its --store);
           with --ways the pickles are loaded all the same (to make DIR's caches and build/geometry.pickle again)

Overrides (tools/world/ref/overrides.json): hand-checked corrections applied before anything else
  {"lines": [{"note": "why",
              "match": <OSM relation id of a route in a world line>  |  "match_cn": "<native name>|<kind>" (China lines,
                        every line of that name and kind),
              "merge": [relation ids (world) / "<native>|<kind>" (China) of lines folded into it: their stops continue
                        its stop list where they meet it, else become a branch; their track and length are added],
              "stops": ["<station name>", ...]   (the main route, by English or native name among the stations the line
                        and the lines it merges have; branches are cleared; the entry is skipped if a name is not there),
              "loop":  1 or 0,
              "set":   {"<line field index>": value, ...}   (FORMAT.md line fields, e.g. "4": "#E31837" colour),
              "drop":  true   (hide the line: it leaves the site, its id becomes a tombstone)}],
   "logos": {key: {name, url}},      logos the "14" (logo key) of a "set" may name
   "apart": [{"note", "box": [west, south, east, north], "except": [[name, lon, lat, lon, lat]]}],
                                     where urban stations of one name over 150 m apart are different stations, no
                                     interchange (New York's 28th Streets); except: the pairs that are one
   "one_colour": {operator: colour}} intercity operators (first letters of field 13) drawn in one colour, whatever OSM gives each route

Stable ids (--prev): a line keeps its id when it has the most OSM route relations in common with a line of the
previous build (world), else the same native name, kind and terminal names, else the only line of that name and
kind (China, and world lines whose relations were remapped), else the only line of that kind between the same two
terminals (renamed or turned round), in the same country; a station keeps its id when
the previous build had one of that native name within 300 m (unnamed: 30 m) in the same country. Ids no line or
station takes stay as tombstones (a line hidden with no stations and country -1, a station with no lines and
country -1: the site never reaches them); new lines and stations get new ids in one more shard per country
(<iso><n>.json after the country's others). The shard table of the previous build is kept as it is.
  build/ids.json          {lines: [[iso, "native|kind|first|last", [relation ids]]], stations: [[iso, native, lon,
                          lat, kind]], shards} per id: what the next build matches against

Inputs
  build/china/network.json, build/china/geometry.pickle   China pipeline (tools/build_network.py + curate.py)
  build/world/network.json, build/world/geometry.pickle   tools/world/build_world.py (optional)

Outputs (see tools/world/FORMAT.md)
  data/index.json         countries, cities, shard table, totals        (loaded at start)
  data/net/<shard>.json   lines and stations of one country (or part)  (loaded on demand)
  data/search.json        names for search                             (loaded on first search)
  build/full.json         every line / station / city / country with global ids (for make_tiles.py)
  build/geometry.pickle   {'geometry': [way ids per global line id], 'ways': {way id: (coords, tags, refs)}, 'src': what
                          identifies the ways (build_world.py's lines.pickle, else the geometry pickles' sizes and dates)}
  build/lines.pickle      {'geometry': [way ids per global line id], 'src'} (with --lean)
  data/logos.json        the hand-checked logos (China) plus an entry for every "wd:Q…" logo key the lines use:
                          {name, url} with the 120 px Commons thumbnail or English Wikipedia infobox logo, else
                          {name, wiki} (tools/world/wikidata.py caches), so the site makes no Wikidata calls for them

Where the pipelines meet (Urumqi, Suifenhe), a world station at a China station (the same node, or the same
name within 150 m) becomes that China station. A world station the 1:10m borders put in China whose lines
all run in the neighbouring country a few km away is filed there (Hyesan on the Yalu). A city takes the
country most of its urban lines' stations are in, and so do its urban lines that have stations there (the
Jerusalem Light Rail is one system).
"""
import hashlib, json, math, os, pickle, re, sys, time, unicodedata
from collections import Counter, defaultdict
import numpy as np

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
def arg(name, default): return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default
B = arg('--out-build', os.path.join(ROOT, 'build'))
DATA = arg('--out-data', os.path.join(ROOT, 'data'))
CHINA = arg('--china', os.path.join(ROOT, 'build', 'china'))
LOGOS = os.path.join(ROOT, 'data', 'logos.json')
SHARD_BYTES = 1_200_000     # target size of one shard file (raw JSON)

sys.path.insert(0, os.path.dirname(__file__))
from countries import country_code, COUNTRIES as _COUNTRIES
from names import tidy, station as plain_jr

# ---------------------------------------------------------------- inputs
SYSTEM = [(r'地铁', 'Metro'), (r'(?:城市)?轨道交通', 'Rail Transit'), (r'市域(?:轨道交通|铁路)|市郊铁路', 'Suburban Railway'),
          (r'(?:现代)?有轨电车', 'Tram'), (r'云巴', 'SkyShuttle')]
def china_operator(l, C, logos):
    """Operator and logo key of a China line, from its OSM network / operator tags: the city system that a
    "<city>地铁…" tag names (its data/logos.json name and logo when it has one), else the tag as mapped, else ''."""
    net, opr = (l[12] if len(l) > 12 else '') or '', (l[13] if len(l) > 13 else '') or ''
    txt = ' '.join((net, opr, l[1]))
    if re.search(r'港鐵|輕鐵', net) or '香港鐵路' in opr: return 'MTR', 'Hong Kong'
    if '香港電車' in txt: return 'Hong Kong Tramways', 'hktram'
    if '澳門輕軌' in net: return 'Macau LRT', 'Macau'
    if re.search(r'珠三角城际|广东城际|粤港澳大湾区城际', txt): return 'Guangdong Intercity', 'prdir'
    if l[0] in 'hr' or '中国铁路' in txt: return 'China Railway', 'cr'
    for zh, en in sorted(((c[0], c[1]) for c in C if c[1]), key=lambda c: -len(c[0])):
        tag = next((t for t in (net, opr) if t.startswith(zh)), '')
        kind = next((k for p, k in SYSTEM if re.match(p, re.sub(r'^市', '', tag[len(zh):]))), None) if tag else None
        if not kind: continue
        logo = logos.get(en, {}).get('name', '')
        if kind in ('Metro', 'Rail Transit') and logo or kind == 'Tram' and 'Tram' in logo: return logo, en
        return f'{en} {kind}', ''
    city = C[l[5]] if 0 <= l[5] < len(C) else None
    logo = logos.get(city[1], {}).get('name', '') if city else ''
    if not (net or opr) and logo and (l[0] == 'm' or 'Tram' in logo): return logo, city[1]
    m = re.fullmatch(r'.*[一-鿿）)]\s+([A-Za-z][\x20-\x7e’]*)', net or opr)    # "山頂纜車有限公司 Peak Tramways Company Limited"
    op = m.group(1) if m else net or opr
    return op, next((k for k, v in logos.items() if v.get('name') == op), '')
def china_ref(names, logos):
    """The logo key tools/world/ref/operators.json "china" gives the first of these names (the operator, the network and
    operator tags, "City|kind") that it maps: a data/logos.json key, else the first of its Wikidata items with a known
    logo ("wd:Q…"); '' when none."""
    import wikidata as wd
    if 'china' not in _REF: _REF['china'] = json.load(open(wd.REF)).get('china', {}) if os.path.exists(wd.REF) else {}
    for n in names:
        v = _REF['china'].get(n) if n else None
        for x in ([v] if isinstance(v, str) else v or []):
            if has_logo(x, logos): return x
            if re.fullmatch(r'Q\d+', x) and wd.op(x)[1]: return 'wd:' + x
    return ''
_REF = {}
def has_logo(key, logos):
    """A hand-checked logo with a url, or whose English article's infobox logo is known."""
    import wikidata as wd
    v = logos.get(key) or {}
    return bool(v.get('url') or v.get('wiki') and wd.wiki_logo(v['wiki']))

def china():
    """China network (v1 records) -> v2 records, hidden lines None. Stations keep the country the pipeline
    gave them (CN, HK, MO: not the 1:10m borders). Every city is kept, those without shown lines too,
    so make_tiles.py can still rank the stations named after them."""
    d = json.load(open(os.path.join(CHINA, 'network.json')))
    L, S, C = d['lines'], d['stations'], d['cities']
    logos = json.load(open(LOGOS)) if os.path.exists(LOGOS) else {}
    lines = []
    for l in L:
        if l[10]: lines.append(None); continue
        op, key = china_operator(l, C, logos)
        if not has_logo(key, logos):   # no hand-checked logo: the curated one of its system, operator, tags or city and kind
            key = china_ref([key, op, l[12] if len(l) > 12 else '', l[13] if len(l) > 13 else '', f"{C[l[5]][1] if 0 <= l[5] < len(C) else ''}|{l[0]}"], logos) or key
            if key and not op: op = logos[key]['name'] if key in logos else wikidata_name(key)
        lines.append(list(l[:12]) + ['', op, key])
    stations = [list(s[:8]) + [s[8] if len(s) > 8 else ''] for s in S]
    cities = [list(c[:6]) + ['', c[1] if has_logo(c[1], logos) else china_ref([c[1]], logos) or (c[1] if c[1] in logos else '')] for c in C]
    return lines, stations, cities

def wikidata_name(key):
    import wikidata as wd
    return wd.op(key[3:])[0] if key.startswith('wd:') else ''

def world(path):
    d = json.load(open(path))
    return d['lines'], d['stations'], d['cities']

def metres(a, b):
    return math.hypot((a[2] - b[2]) * math.cos(math.radians((a[3] + b[3]) / 2)), a[3] - b[3]) * 111000

def main_cluster(pts, gap_km=500, share=0.05):
    """The points of the clusters (single linkage over 2° cells, gaps under ~gap_km) that hold at least
    `share` of them: drops overseas outliers such as Guadeloupe for France, Hawaii and Alaska for the US."""
    cell = defaultdict(list)
    for x, y in pts: cell[(int(x // 2), int(y // 2))].append((x, y))
    keys = list(cell); parent = {k: k for k in keys}
    def find(k):
        while parent[k] != k: parent[k] = parent[parent[k]]; k = parent[k]
        return k
    cen = {k: np.mean(cell[k], axis=0) for k in keys}
    for a in keys:
        for b in keys:
            (x1, y1), (x2, y2) = cen[a], cen[b]
            if a < b and math.hypot((x1 - x2) * math.cos(math.radians((y1 + y2) / 2)), y1 - y2) * 111 < gap_km + 250:
                parent[find(a)] = find(b)
    size = Counter()
    for k in keys: size[find(k)] += len(cell[k])
    big = {r for r, n in size.items() if n >= share * len(pts)} or {size.most_common(1)[0][0]}
    return [p for k in keys if find(k) in big for p in cell[k]]

# hand-checked corrections (tools/world/ref/overrides.json, schema above): world lines by OSM relation id, China lines by
# "native|kind"; merge lines into another (its extra stops continue the main list where they meet it), set fields, drop
OVERRIDES = json.load(open(arg('--overrides', os.path.join(os.path.dirname(__file__), 'ref', 'overrides.json'))))
def overrides(L, S, G, key, find, entries=None):
    """Apply the overrides matched by `key` ('match' or 'match_cn') to the lines L (stations S) of that pipeline in
    place; find: the line indices of each match value. An entry whose stops are not all on the line (or the lines it
    merges) is left out for that line."""
    for o in OVERRIDES['lines'] if entries is None else entries:
        if key not in o: continue
        if not find.get(o[key]): print('override:', o[key], 'not in the build'); continue
        for a in find[o[key]]:
            la = L[a]
            if la is None: continue
            if o.get('drop'): la[10] = 1; continue
            bs = list(dict.fromkeys(b for r in o.get('merge', []) for b in find.get(r, []) if b != a and L[b] is not None and not L[b][10]))
            if 'stops' in o:            # by English or native name (then ignoring case), among the stations of these lines
                have = {}
                for x in (x for i in [a] + bs for q in [L[i][6]] + L[i][7] for x in q):
                    for nm in S[x][:2]: have.setdefault(nm, x); have.setdefault(nm.casefold(), x)
                def away(n):        # a stop only other lines have: the station of that name nearest to this line, up to 30 km away ("away": degrees)
                    q = [(math.hypot((S[x][2] - S[y][2]) * math.cos(math.radians(S[x][3])), S[x][3] - S[y][3]), x) for x in range(len(S))
                         if n in S[x][:2] and S[x][5] for y in set(have.values())]
                    return min(q)[1] if q and min(q)[0] < o.get('away', 0.27) else None
                pick = lambda n: have[n] if n in have else have[n.casefold()] if n.casefold() in have else away(n)
                stops = [pick(n) for n in o['stops']]; brs = [[pick(n) for n in q] for q in o.get('branches', [])]
                if None not in stops: stops += [None for q in brs if None in q]
                if None in stops: print('override:', o[key], 'stops not on the line:', [n for n in dict.fromkeys(o['stops'] + [n for q in o.get('branches', []) for n in q]) if pick(n) is None]); continue
            for b in bs:
                lb, main = L[b], L[a][6]
                extra = [s for s in lb[6] if s not in main]
                if main and main[-1] in lb[6]: la[6] = main + [s for s in lb[6][lb[6].index(main[-1]) + 1:] if s not in main]
                elif main and main[0] in lb[6]: la[6] = [s for s in lb[6][:lb[6].index(main[0])] if s not in main] + main
                elif extra: la[7] = la[7] + [lb[6]]
                la[9] = (la[9] or 0) + (lb[9] or 0) * len(extra) // max(1, len(lb[6]))
                G['geometry'][a] = list(G['geometry'][a]) + [w for w in G['geometry'][b] if w not in set(G['geometry'][a])]
                lb[10] = 1
            if 'stops' in o: la[6], la[7] = stops, brs
            if 'loop' in o: la[8] = int(o['loop'])
            for k, v in o.get('set', {}).items(): la[int(k)] = v
# a pale grey or white line colour (a service colour chosen for a dark timetable, e.g. #DCDDDE) vanishes on the light map:
# drop it so the line takes its kind's colour
def pale(c):
    if not c or len(c) != 7: return False
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return min(r, g, b) > 0.78 and max(r, g, b) - min(r, g, b) < 0.12

# ---- stable ids (--prev)
PREV = arg('--prev', None)
TOMB_L = ['', '', '', '', '', -1, [], [], 0, 0, 1, '', -1, '', '']      # an id no line takes any more: hidden, nowhere
TOMB_S = ['', '', 0, 0, '', [], [], -1, -1]
def stable(lkey, skey):
    """New ids of the lines and stations (provisional index -> id) keeping the previous build's where they match (see
    the top), and the ids.json of this build (keys per id, tombstones keep theirs; shards: the previous ones and one
    more for each country with new ids)."""
    P = json.load(open(PREV if PREV.endswith('.json') else os.path.join(PREV, 'ids.json')))
    PL, PS = P['lines'], P['stations']
    lnew, taken = {}, set()
    # a line the previous build no longer showed (a tombstone, by its full.json) is not taken back while a line it
    # showed has the same kind and terminals: a line renamed and renamed back keeps the id it has now
    full = os.path.join(PREV if os.path.isdir(PREV) else os.path.dirname(PREV), 'full.json')
    dead = set()
    if os.path.exists(full):
        FL = json.load(open(full))['lines']
        def ends(k): n, kind, a, b = (k[1].split('|') + ['', '', '', ''])[:4]; return (k[0], kind, frozenset((a, b))) if a and b and a != b else None
        live = {ends(k) for i, k in enumerate(PL) if i < len(FL) and FL[i][0] and ends(k)}
        dead = {i for i, k in enumerate(PL) if (i >= len(FL) or not FL[i][0]) and ends(k) in live}
        taken |= dead
    def claim(new, cand):          # cand: (score, provisional, old id), best first
        for _, o, i in sorted(cand):
            if o not in new and i not in taken: new[o] = i; taken.add(i)
    by_rel = defaultdict(list)     # (a relation can be the source of two lines: a railway split at a gap)
    for i, k in enumerate(PL):
        for r in k[2]: by_rel[r].append(i)
    claim(lnew, [((-n, PL[i][1] != k[1]), o, i) for o, k in lkey.items()
                 for i, n in Counter(i for r in k[2] for i in by_rel.get(r, ())).items() if PL[i][0] == k[0]])
    for loose in (False, True):  # the same name, kind and terminals (in order); then the only line of a name and kind
        f = (lambda k: (k[0],) + tuple(k[1].split('|')[:2])) if loose else (lambda k: (k[0], k[1]))
        old, new = defaultdict(list), defaultdict(list)
        for i, k in enumerate(PL):
            if i not in taken: old[f(k)].append(i)
        for o, k in lkey.items():
            if o not in lnew: new[f(k)].append(o)
        for key, os_ in new.items():
            if not loose or len(os_) == len(old.get(key, ())) == 1: claim(lnew, [((0,), o, i) for o, i in zip(os_, old.get(key, ()))])
    # a line renamed ('汉丹铁路' -> '汉丹线', '合肥轨道交通6' -> '6号线') or turned round: the only line of its country and
    # kind between the same two terminals (China's lines have no relations to match by)
    def ends(k): n, kind, a, b = (k[1].split('|') + ['', '', '', ''])[:4]; return (k[0], kind, frozenset((a, b))) if a and b and a != b else None
    old, new = defaultdict(list), defaultdict(list)
    for i, k in enumerate(PL):
        if i not in taken and ends(k): old[ends(k)].append(i)
    for o, k in lkey.items():
        if o not in lnew and ends(k): new[ends(k)].append(o)
    claim(lnew, [((0,), os_[0], old[key][0]) for key, os_ in new.items() if len(os_) == len(old.get(key, ())) == 1])
    snew, taken = {}, set()
    grid = defaultdict(list)
    for i, k in enumerate(PS): grid[(k[0], k[1], math.floor(k[3] * 100))].append(i)
    cand = []
    for o, k in skey.items():
        c = math.cos(math.radians(k[3]))
        for dy in (-1, 0, 1):
            for i in grid.get((k[0], k[1], math.floor(k[3] * 100) + dy), ()):
                d = math.hypot((PS[i][2] - k[2]) * c, PS[i][3] - k[3]) * 111000
                if d < (300 if k[1] else 30): cand.append(((d + 50 * (PS[i][4] != k[4]),), o, i))
    claim(snew, cand)
    ids = {'lines': list(PL), 'stations': list(PS), 'shards': [list(x) for x in P['shards']]}
    fresh = defaultdict(lambda: ([], []))          # country -> its new lines, stations
    for o, k in lkey.items():
        if o in lnew: ids['lines'][lnew[o]] = k
        else: fresh[k[0]][0].append(o)
    for o, k in skey.items():
        if o in snew: ids['stations'][snew[o]] = k
        else: fresh[k[0]][1].append(o)
    for cc in sorted(fresh):
        ls, ss = fresh[cc]; n = cc.lower() or 'xx'
        num = [re.fullmatch(re.escape(n) + r'(\d*)\.json', s[0]) for s in ids['shards']]
        num = [int(m.group(1) or 0) for m in num if m]
        ids['shards'].append([f'{n}{max(num) + 1}.json' if num else f'{n}.json', len(ids['lines']), len(ls), len(ids['stations']), len(ss)])
        for o in ls: lnew[o] = len(ids['lines']); ids['lines'].append(lkey[o])
        for o in ss: snew[o] = len(ids['stations']); ids['stations'].append(skey[o])
    print('stable ids: lines kept', len(lkey) - sum(len(v[0]) for v in fresh.values()), 'new', sum(len(v[0]) for v in fresh.values()),
          'tombstones', len(ids['lines']) - len(lkey), '· stations kept', len(skey) - sum(len(v[1]) for v in fresh.values()),
          'new', sum(len(v[1]) for v in fresh.values()), 'tombstones', len(ids['stations']) - len(skey), '· new shards', len(fresh))
    return lnew, snew, ids

# ---- station names without the word for station: "Gare de Settat" -> Settat, "Şəki stansiyası" -> Şəki, "Mahattat Fanarah"
# -> Fanarah, "Cârcea Hc." (halta comercială) -> Cârcea; railway stations and halts only (a tram stop "Gare de Vaise" is named
# after the station beside it), and only a word at the very start or end with a place name left
FR = r'(?i)^gare(?! (?:centrale|routi|sntf|du nord|du sud|part-dieu|tgv\b))(?: voyageurs?| de voyageurs| de passagers)?(?: ferroviaire)?(?: de la(?= )| de l’| de l\'| du(?= )| des(?= )| d’| d\'| de(?= ))? ?|(?<=\S)(?<!(?i:menzel)) gare$'
STN_WORD = {cc: re.compile(rx) for ccs, rx in (
    (('BF', 'CI', 'CM', 'CG', 'CD', 'GA', 'DJ', 'DZ', 'TN', 'MR', 'MA', 'ML', 'SN', 'BJ', 'TG', 'GN', 'NE', 'MG', 'CA'), FR),
    (('AZ', 'IR', 'TM', 'UZ', 'GE'), r'(?i)(?: sərnişin)?(?: d[əe]mir ?yol[uı]?)? stansi[yý]as[ıiy]$| dayanacağı$|^stansiya |^istgah-e '),
    (('EG', 'SY', 'SD', 'IQ', 'JO', 'SA', 'LY'), r'^Mahattat '),
    (('RO', 'MD'), r'(?i) h[cm]?\.?$'),
    (('BR',), r'(?i)^estação (?:de metrô |ferroviária (?:d[eoa] )?)?(?!d[aeo] )'),
    (('PT',), r'(?i)^estação de '),
    (('CO',), r'(?i)^estación del? metro (?:de )?'),
    (('ES', 'CU', 'MX', 'AR', 'CL', 'PE', 'BO'), r'(?i)^estación de (?:ferrocarril(?:es)? (?:de )?)?(?!pasajeros|autobuses)'),
    (('IT',), r'(?i)^stazione (?:ferroviaria )?di '),
    (('RU', 'KZ', 'BY'), r'^Stantsiya (?!\d)'), (('UA',), r'^(?:Zaliznychna )?Stantsiia '),
    (('VN',), r'^Ga '), (('SE',), r'^Station '), (('HR', 'BA', 'RS'), r'(?i) stajalište$'),
    (('DE', 'AT', 'CH'), r'^(?:S\+U|S|U) (?=[A-ZÄÖÜ])|, Bahnhof$')) for cc in ccs}
ODD_NAME = {('DE', 'Am Brill (Bgm.-Smidt-Straße), Bussteig/'): 'Am Brill (Bgm.-Smidt-Straße)', ('PH', 'Southbound - LRT-1 Central Terminal'): 'Central Terminal',
            ('LK', 'meegoda'): 'Meegoda', ('UA', 'Platform 1117km'): 'Zatoka', ('AM', 'sp Solak'): 'Solak Halt', ('IN', 'Phase 3 Station'): 'Phase 3'}
def plain_station(n, cc, kind):
    rx = STN_WORD.get(cc)
    if not rx or not n or kind in 'tl' or cc == 'SE' and kind == 'f' or not rx.search(n): return n
    m = rx.sub('', n).strip(' ,-–')
    return m[0].upper() + m[1:] if len(m) >= 3 and re.search(r'[^\W\d]{2}|\d km', m) else n
NO_MACRON = str.maketrans('āīūēōĀĪŪĒŌ\u2010', 'aiueoAIUEO-')
def plain_names(stations, lines):
    """The names above in place, in the names of the lines from A to B too; the native name as well where it was the same."""
    new = {}
    for i, s in enumerate(stations):
        n = plain_station(s[1], s[8], s[4])
        if s[8] == 'CA' and s[4] == 'm': n = re.sub(r'^Station (?=\w)', '', n)      # Montréal: Station Lionel-Groulx
        if s[0].endswith(' спирка') and s[4] in 'rs' and 'alt' not in n and 'pirka' not in n: n += ' Halt'     # Bulgaria: Враца and Враца спирка, 1.6 km apart
        if s[8] == 'MY': n = re.sub(r'^[A-Z]{2}\d{2} (?=\w\w)', '', n)                                        # KJ37 Putra Heights
        if s[8] == 'JP': n = plain_jr(n).translate(NO_MACRON).replace('Kobe City Subway ', '')                 # JR East Nippori; long vowels are marked in few station names: in none
        n = ODD_NAME.get((s[8], n), n)
        if n != s[1]: new[i] = (s[0], s[1], n); s[0], s[1] = n if s[0] == s[1] else s[0], n
    for l in lines:
        ch = [new[x] for x in dict.fromkeys(l[6] + [x for b in l[7] for x in b]) if x in new]
        for k, mp in ((1, {a: n for a, b, n in ch if a == b}), (2, {b: n for a, b, n in ch})):
            if mp: l[k] = ''.join(mp.get(t, t) for t in re.split(r'( – |: )', l[k]))
    print('station names without the word for station:', len(new))
    return new

def apart(S, L):
    """Stations that share only their name (overrides.json "apart"): in such a box the metro, light rail and tram stations of
    one name that are over 150 m apart stop being connections, and the complexes they held together are made again."""
    touched, cut = set(), 0
    near = lambda s, x, y: metres(s, [0, 0, x, y]) < 60
    for a in OVERRIDES.get('apart', []):
        x0, y0, x1, y1 = a['box']
        for i, s in enumerate(S):
            if not (x0 <= s[2] <= x1 and y0 <= s[3] <= y1) or s[4] not in 'mlt': continue
            for t in list(s[6]):
                o = S[t]
                if o[1] != s[1] or o[4] not in 'mlt' or metres(s, o) <= 150: continue
                if any(n == s[1] and (near(s, ax, ay) and near(o, bx, by) or near(o, ax, ay) and near(s, bx, by))
                       for n, ax, ay, bx, by in a.get('except', [])): continue
                s[6].remove(t); cut += 1
                if i in S[t][6]: S[t][6].remove(i)
                touched |= {x for x in (s[7], o[7]) if x >= 0}
    group = defaultdict(list)
    for i, s in enumerate(S):
        if s[7] in touched: group[s[7]].append(i)
    rail = lambda s: s[4] in 'hrs'
    stem = lambda n: re.split(r'[\s–/-]', n or ' ')[0].casefold()
    for g in group.values():
        up = {i: i for i in g}
        def root(i):
            while up[i] != i: i = up[i]
            return i
        for i in g:
            for t in S[i][6]:
                if t not in up: continue
                d = metres(S[i], S[t])
                if d <= 150 or S[i][1] == S[t][1] or (rail(S[i]) or rail(S[t])) and (d <= 250 or d <= 500 and stem(S[i][1]) == stem(S[t][1])): up[root(i)] = root(t)
        for r in {root(i) for i in g}:
            m = [i for i in g if root(i) == r]
            rep = max(m, key=lambda i: (rail(S[i]), len(S[i][5]), -i)) if len(m) > 1 else -1
            for i in m: S[i][7] = rep
    print('stations of one name kept apart:', cut, 'pairs,', len(group), 'complexes made again')

# words that say what a place is, not which (a tram stop "Hauptbahnhof" is the station it stands at)
STN_GENERIC = re.compile(r"(?i)^(?:(?:the|main|central|centrale?|centraal|rail|railway|train|tram|metro|subway|underground|bus|station|stop|terminal|terminus|"
    r"hauptbahnhof|hbf|hb|bahnhof|bhf|bf|bahnhofplatz|bahnhofsplatz|bahnhofstra(?:ss|ß)e|bahnhofstr|gares?|sncf|centre|stazione|fs|centrum|estaci[oó]n?|estação|station|nord|s[uü]d|ost|west|"
    r"hlavn[ií]|n[aá]dra[zž][ií]|nadraz[ií]|[zž]elezni[cč]n[aá]|stanica|dworzec|pkp|g[lł][oó]wny|kolodvor|glavni|p[aá]lyaudvar|gar[aăi]i?|cfr|rautatientori|de|la|du|des|vokzal|vokzalna|zh|d|i|t|eki|ekimae|mae|stantsiya|ploshchad|platz|place|new|centralen|centralstation(?:en)?|kolejowy|ra?ah|ahan)[\W_]*)+$")
STN_AT = re.compile(r"(?i)(?<!\w)(?:hauptbahnhof|hbf|bahnhof|bhf|gare|gares|gar[aăi]i?|rautatientori|dworzec|dw|stazione|staz|n[aá]dra[zž][ií]|p[aá]lyaudvar|(?:railway|rail|train|penn|union|amtrak) station|"
    r"estaci[oó]n?|esta[cç][aã]o|vokzal|vakzal|kolodvor|(?:[zž]elezni[cč]ka |[zž]elezni[cč]n[aá] )?stanica|balti jaam|железнодорожный вокзал|ж[./]?д[. ]*вокзал|вокзал|火车站|高铁站|(?<!\w)[东西南北]站)(?!\w)")
STN_COMMON = set("""street avenue road square station central metro north south west east northeast northwest southeast southwest upper lower platz strasse straße
    allee university market bridge park place plaza boulevard ulitsa ulica vulytsia prospekt prospect ploshchad plaça place hospital school depot stadium city centre center
    airport terminal bahnhof hauptbahnhof grand great saint santa piazza viale corso calle avenida stop tram line railway college town hall hotel gare stazione estacion
    parada mesto nádraží nadrazi stanica dworzec rynek osiedle plac most museum theatre church cemetery zavod factory koen mae machi cho guchi ekimae main gate hill port fort lake dock pier quai porta ponte puerta ville pont cite halt linia linie line metro new nova novo nove stare stary alte neue brucke brücke
    gasse weg allee ring damm straat laan plein kirche church court house green garden gardens vale field fields mount saints rua praca largo via zone""".split())
def same_place(a, b):
    """Two stations of a complex are one place by name: the same name or one in the other (Shinjuku, Seibu-Shinjuku), a word in
    common (Milano Porta Venezia, Porta Venezia M1), or one of them only says "main station"."""
    fold = lambda n: ''.join(c for c in unicodedata.normalize('NFKD', (n or '').lower()) if not unicodedata.combining(c))
    words = lambda n: [w for w in re.split(r'[\W_]+', fold(n)) if w]
    for x, y in ((a[0], b[0]), (a[1], b[1])):
        p, q = ''.join(words(x)), ''.join(words(y))
        if p and q and (p == q or min(len(p), len(q)) >= (2 if ord(p[0]) > 0x2E7F else 4) and (p in q or q in p)): return True
    ra, rb = a[4] in 'hrs', b[4] in 'hrs'
    if ra != rb:
        u = b if ra else a                                                     # the tram or metro stop "Dom/Hbf", "Gare Saint-Roch"
        if STN_GENERIC.match(u[1] or '-') or STN_AT.search(u[1] or '') or STN_AT.search(u[0]): return True
    if ra and rb and any(STN_GENERIC.match(s[1] or '-') for s in (a, b)): return True                       # (light rail at the "Hauptbahnhof")
    if not ra and not rb: return False                                         # (two tram stops at one corner are two stops)
    big = lambda s: {w[:5] for n in s[:2] for w in words(n) if len(w) >= 4 and w not in STN_COMMON}
    return bool(big(a) & big(b))
def places(S, L):
    """Complexes hold what people call one station. Stations that only stand near each other (Ariake and Kokusai-Tenjijo) are
    stations of their own, each the other's connection."""
    group, n, cut = defaultdict(list), 0, 0
    for i, s in enumerate(S):
        if s[7] >= 0: group[s[7]].append(i)
    rail = lambda s: s[4] in 'hrs'
    for g in group.values():
        up = {i: i for i in g}
        def root(i):
            while up[i] != i: i = up[i]
            return i
        for k, i in enumerate(g):
            for t in g[k + 1:]:
                if same_place(S[i], S[t]): up[root(i)] = root(t)
        parts = defaultdict(list)
        for i in g: parts[root(i)].append(i)
        if len(parts) == 1: continue
        n += 1; cut += len(parts) - 1
        for m in parts.values():
            rep = max(m, key=lambda i: (rail(S[i]), S[i][4] == 'h', S[i][4] == 'r', len(S[i][5]), -i)) if len(m) > 1 else -1
            for i in m: S[i][7] = rep
        for i in g:
            for t in g:
                if t != i and root(i) != root(t) and t not in S[i][6] and metres(S[i], S[t]) <= 300: S[i][6].append(t)
    print('complexes:', len(group), '· of stations with different names:', n, '· stations of their own again:', cut)

LEAN = arg('--lean', None)
def geometry_of(name, path, network=None):
    """A geometry pickle; with --lean only its way lists ('ways' None): from the lines.pickle build_world.py writes next to
    it (when it came with this network.json), else from DIR/<name>_lines.pickle when that was made from this file (else
    made now). 'src' identifies the ways (make_tiles.py keeps its store and routes while it is the same)."""
    side = os.path.join(os.path.dirname(path), 'lines.pickle')
    side = pickle.load(open(side, 'rb')) if network and os.path.exists(side) else None
    if side and side['network'] != hashlib.blake2b(open(network, 'rb').read(), digest_size=16).hexdigest(): side = None
    src = side['src'] if side else f'{os.path.getsize(path)}:{os.stat(path).st_mtime_ns}'
    if LEAN and side and '--ways' not in sys.argv: return {'geometry': side['geometry'], 'ways': None, 'src': src}
    cache = os.path.join(LEAN, f'{name}_lines.pickle') if LEAN else None
    if cache and os.path.exists(cache) and '--ways' not in sys.argv:
        c = pickle.load(open(cache, 'rb'))
        if c['src'] == src: return {'geometry': c['geometry'], 'ways': None, 'src': src}
    G = pickle.load(open(path, 'rb')); G['src'] = src
    if cache:
        os.makedirs(LEAN, exist_ok=True)
        pickle.dump({'src': src, 'geometry': G['geometry']}, open(cache + '.tmp', 'wb'), protocol=5); os.replace(cache + '.tmp', cache)
    return G

def main():
    t0 = time.time()
    parts = [('china', china(), geometry_of('china', os.path.join(CHINA, 'geometry.pickle')))]
    find = defaultdict(list)
    for i, l in enumerate(parts[0][1][0]):
        if l is not None: find[f'{l[1]}|{l[0]}'].append(i)
    overrides(parts[0][1][0], parts[0][1][1], parts[0][2], 'match_cn', find)
    rels = {}                            # part -> line -> its OSM route relations (build_world.py sources.json)
    for name in ('world', 'tourist'):
        if '--' + name not in sys.argv: continue
        i = sys.argv.index('--' + name)
        parts.append((name, world(sys.argv[i + 1]), geometry_of(name, sys.argv[i + 2], sys.argv[i + 1])))
        sources = os.path.join(os.path.dirname(sys.argv[i + 1]), 'sources.json')
        if os.path.exists(sources):
            rels[name] = dict(enumerate(json.load(open(sources))))
            overrides(parts[-1][1][0], parts[-1][1][1], parts[-1][2], 'match', {r: [i] for i, rs in rels[name].items() for r in rs},
                      json.load(open(os.path.join(os.path.dirname(__file__), 'ref', 'tourist.json')))['overrides'] if name == 'tourist' else None)
            # a line OSM gives no colour: its Wikidata item's (P465, ref/wd_colours.json by relation id), e.g. RE4 Wupper-Express
            wdc = os.path.join(os.path.dirname(__file__), 'ref', 'wd_colours.json')
            wdc = json.load(open(wdc)) if os.path.exists(wdc) else {}
            for i, rs in rels[name].items():
                l = parts[-1][1][0][i]
                if not l[4]: l[4] = next((wdc[str(r)] for r in rs if str(r) in wdc), '')
            # an operator's published colour where OSM has a mapper's stand-in (pure red) or none: ref/colours.json by relation id
            off = json.load(open(os.path.join(os.path.dirname(__file__), 'ref', 'colours.json')))['lines']
            for i, rs in rels[name].items():
                l = parts[-1][1][0][i]; c = next((off[str(r)][0] for r in rs if str(r) in off), None)
                if c and l is not None: l[4] = c
            # English names set right by hand: ref/names.json by the line's first relation id
            nms = json.load(open(os.path.join(os.path.dirname(__file__), 'ref', 'names.json')))['lines']
            for i, rs in rels[name].items():
                l = parts[-1][1][0][i]
                if rs and l is not None and str(rs[0]) in nms: l[2] = nms[str(rs[0])]
            # an operator whose trains have no colours of their own (OSM's are each mapper's choice): its one colour
            one = json.load(open(os.path.join(os.path.dirname(__file__), 'ref', 'overrides.json'))).get('one_colour', {})
            for l in parts[-1][1][0]:
                if l is not None and l[0] in 'hr': l[4] = next((c for o, c in one.items() if (l[13] or '').startswith(o)), l[4])
        if name == 'tourist':            # a line the regular network has by one of its relations is no tourist line
            have = {r for rs in rels.get('world', {}).values() for r in rs}
            for i, rs in rels.get(name, {}).items():
                if have & set(rs): print('tourist line in the regular network:', parts[-1][1][0][i][2]); parts[-1][1][0][i][10] = 1
    # ---- concatenate with provisional ids
    lines, stations, cities, geometry, ways, lrels = [], [], [], [], {}, []
    tour_l = tour_s = None               # the first tourist line and station
    for name, (L, S, C), G in parts:
        lo, so, co = len(lines), len(stations), len(cities)
        cmap = {i: co + i for i in range(len(C))}
        if name == 'tourist':            # its cities are the world's
            tour_l, tour_s = lo, so
            at = {(c[0], c[1], round(c[2], 1), round(c[3], 1)): j for j, c in enumerate(cities)}
            new = [i for i, c in enumerate(C) if (c[0], c[1], round(c[2], 1), round(c[3], 1)) not in at]
            cmap = {i: at.get((c[0], c[1], round(c[2], 1), round(c[3], 1))) for i, c in enumerate(C)} | {i: co + j for j, i in enumerate(new)}
            C = [C[i] for i in new]
        keep = [i for i, l in enumerate(L) if l is not None and not l[10]]
        lmap = {i: lo + j for j, i in enumerate(keep)}
        for i in keep:
            l = list(L[i])
            if pale(l[4]): l[4] = ''
            l[5] = cmap[l[5]] if l[5] is not None and l[5] >= 0 else -1
            l[6] = [so + s for s in l[6]]; l[7] = [[so + s for s in b] for b in l[7]]
            lines.append(l); geometry.append(list(G['geometry'][i])); lrels.append(rels.get(name, {}).get(i, []))
        for s in S:
            s = list(s)
            s[5] = [lmap[x] for x in s[5] if x in lmap]
            s[6] = [so + t for t in s[6]]
            s[7] = so + s[7] if s[7] is not None and s[7] >= 0 and name != 'tourist' else -1
            stations.append(s)
        for c in C: cities.append(list(c))
        if G['ways'] is not None: ways.update(G['ways'])
        if name == 'china': china_s, china_c = len(stations), len(cities)
    # ---- one station where the pipelines meet: a world station at a China station becomes that station
    grid = defaultdict(list)
    for i in range(china_s):
        if stations[i][8] in ('CN', 'HK', 'MO'): grid[(round(stations[i][2] * 100), round(stations[i][3] * 100))].append(i)
    def zh(n): return re.sub(r'\s.*|站$', '', n or '')
    same = {}
    for w in range(china_s, len(stations)):
        s = stations[w]; gx, gy = round(s[2] * 100), round(s[3] * 100)
        near = [(metres(s, stations[c]), c) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for c in grid.get((gx + dx, gy + dy), ())]
        near = [(d, c) for d, c in near if d < 30 or d < 150 and zh(s[0]) and zh(s[0]) == zh(stations[c][0])]
        if near: same[w] = min(near)[1]
    # a tourist line's station that the map has is that station: the same name within 350 m, or the same place, of its own
    # mode first (the railway station, not the tram stop of that name); the others get the stations beside them as connections
    if tour_s is not None:
        grid, rail = defaultdict(list), lambda s: s[4] in 'hrs'
        for i in range(tour_s):
            if i not in same: grid[(math.floor(stations[i][2] * 50), math.floor(stations[i][3] * 50))].append(i)
        nt = 0
        for t in range(tour_s, len(stations)):
            s = stations[t]; gx, gy = math.floor(s[2] * 50), math.floor(s[3] * 50)
            near = [(metres(s, stations[c]), c) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for c in grid.get((gx + dx, gy + dy), ())]
            hit = [(rail(s) != rail(stations[c]), d, c) for d, c in near if d < 350 and (s[0] == stations[c][0] or s[1] and s[1] == stations[c][1])
                   or d < 30 and rail(s) == rail(stations[c])]
            if hit: same[t] = min(hit)[2]; continue
            nt += 1
            for d, c in near:
                if d < 300: s[6] = s[6] + [c]; stations[c][6] = stations[c][6] + [t]
        print('tourist lines', len(lines) - tour_l, '· stations of their own', nt)
    for l in lines:
        l[6] = [same.get(s, s) for s in l[6]]; l[7] = [[same.get(s, s) for s in b] for b in l[7]]
    for s in stations:
        s[6] = [same.get(t, t) for t in s[6]]
        s[7] = same.get(s[7], s[7])
    # a station's lines are the lines that list it (curate.py drops repeated stops without updating their stations)
    for s in stations: s[5] = []
    for i, l in enumerate(lines):
        for s in dict.fromkeys(l[6] + [x for b in l[7] for x in b]): stations[s][5].append(i)
    print('lines', len(lines), 'stations', len(stations), 'cities', len(cities), 'merged border stations', len(same),
          round(time.time() - t0), 's', flush=True)

    # ---- drop stations no visible line uses (keep complex / transfer partners of used ones)
    used = set()
    for l in lines:
        used.update(l[6]); [used.update(b) for b in l[7]]
    keep_s = set(used)
    for s in used:
        st = stations[s]
        keep_s.update(t for t in st[6] if stations[t][5])
        if st[7] >= 0: keep_s.add(st[7])
    # ---- countries
    for i in keep_s:
        s = stations[i]
        if not s[8]: s[8] = country_code(s[2], s[3])
    for l in lines:        # the country most of its stations are in; a tie goes to the middle station's
        if not l[12]:
            cc = Counter(stations[s][8] for s in l[6] if stations[s][8]).most_common()
            top = [c for c, n in cc if n == cc[0][1]] if cc else []
            mid = stations[l[6][len(l[6]) // 2]][8] if l[6] else ''
            l[12] = (mid if mid in top else top[0]) if top else (cities[l[5]][6] if l[5] >= 0 else '')
    ring = [(0.03 * math.cos(a), 0.03 * math.sin(a)) for a in np.arange(8) * math.pi / 4]
    for i in keep_s:       # a world station the 1:10m borders put in China (Hyesan on the Yalu): its lines' country
        s = stations[i]; ccs = {lines[x][12] for x in s[5]}
        if i >= china_s and s[8] in ('CN', 'HK', 'MO') and len(ccs) == 1 and s[8] not in ccs \
                and any(country_code(s[2] + dx, s[3] + dy) in ccs for dx, dy in ring):
            s[8] = next(iter(ccs))
    by_city = defaultdict(Counter)
    for l in lines:
        if l[5] >= 0 and l[0] not in 'hr': by_city[l[5]].update(stations[s][8] for s in l[6] if stations[s][8])
    for ci, c in enumerate(cities):
        if by_city[ci]: c[6] = by_city[ci].most_common(1)[0][0]
        elif not c[6]: c[6] = country_code(c[2], c[3])
    for l in lines:
        if l[5] >= 0 and l[0] not in 'hr' and l[12] != cities[l[5]][6]:
            if sum(stations[s][8] == cities[l[5]][6] for s in l[6]) >= 0.25 * len(l[6]): l[12] = cities[l[5]][6]
    ccs = sorted({l[12] for l in lines} | {c[6] for c in cities} | {stations[i][8] for i in keep_s})
    ccs = [c for c in ccs if c]
    cid = {c: i for i, c in enumerate(ccs)}

    # ---- global order: by country, stations and lines contiguous per shard
    s_order = sorted(keep_s, key=lambda i: (stations[i][8], i))
    l_order = sorted(range(len(lines)), key=lambda i: (lines[i][12], i))
    snew = {o: n for n, o in enumerate(s_order)}; lnew = {o: n for n, o in enumerate(l_order)}
    lkey = {o: [lines[o][12], '|'.join([lines[o][1], lines[o][0]] + [stations[x][0] for x in lines[o][6][:1] + lines[o][6][-1:]]), lrels[o]]
            for o in l_order}
    skey = {o: [stations[o][8], stations[o][0], stations[o][2], stations[o][3], stations[o][4]] for o in s_order}
    ids = {'lines': [lkey[o] for o in l_order], 'stations': [skey[o] for o in s_order], 'shards': None}
    if PREV: lnew, snew, ids = stable(lkey, skey)
    plain_names(stations, lines)          # (after the ids, whose keys are the names as mapped)
    c_used = sorted({lines[i][5] for i in range(len(lines)) if lines[i][5] >= 0} | set(range(china_c)))
    cnew = {o: n for n, o in enumerate(c_used)}
    L2, S2, G2 = [TOMB_L] * len(ids['lines']), [TOMB_S] * len(ids['stations']), [[]] * len(ids['lines'])
    for o in l_order:
        l = list(lines[o])
        l[5] = cnew.get(l[5], -1)
        l[6] = [snew[s] for s in l[6] if s in snew]; l[7] = [[snew[s] for s in b if s in snew] for b in l[7]]
        l[10] = 0; l[12] = cid.get(l[12], -1)
        L2[lnew[o]] = l; G2[lnew[o]] = geometry[o]
    for o in s_order:
        s = list(stations[o][:9])
        s[5] = [lnew[x] for x in s[5] if x in lnew]
        s[6] = [snew[t] for t in s[6] if t in snew]
        s[7] = snew.get(s[7], -1) if s[7] >= 0 else -1
        s[8] = cid.get(s[8], -1)
        S2[snew[o]] = s
    L2 = [list(l) for l in L2]; S2 = [list(s) for s in S2]
    apart(S2, L2); places(S2, L2)
    for l in L2:                         # the names as people would read them (names.py)
        if l[6] and l[12] >= 0: l[2] = tidy(l[2], l[3], l[0], ccs[l[12]], [S2[l[6][0]][1], S2[l[6][-1]][1]])
    members = defaultdict(list)          # station 9 on a complex's main station: all its members, itself included
    for i, s in enumerate(S2):
        if s[7] >= 0: members[s[7]].append(i)
    for rep, m in members.items():
        if S2[rep][7] == rep: S2[rep].append(m)
    C2 = []
    for o in c_used:
        c = list(cities[o]); c[6] = cid.get(c[6], -1); c[5] = 0; C2.append(c)
    for l in L2:
        if l[5] >= 0 and l[0] not in 'hr': C2[l[5]][5] += 1

    # ---- countries table; the view box covers the main clusters of stations, not overseas outliers
    countries = []
    for cc in ccs:
        info = _COUNTRIES.get(cc, {})
        countries.append([cc, info.get('name', cc), '', 0, 0, 0, [180, 90, -180, -90]])
    for l in L2:
        c = countries[l[12]] if l[12] >= 0 else None
        if not c: continue
        if l[0] in 'hr': c[3] += 1
        else: c[4] += 1
    for ci in C2:
        if ci[6] >= 0 and ci[5] > 0: countries[ci[6]][5] += 1
    pts = defaultdict(list)
    for s in S2:
        if s[8] >= 0 and s[5]: pts[s[8]].append((s[2], s[3]))
    for k, p in pts.items():
        x, y = zip(*main_cluster(p))
        countries[k][6] = [round(v, 3) for v in (min(x), min(y), max(x), max(y))]

    # ---- who runs a line where the map data has nobody, a defunct company, a parent or a spelling of its own (ref/opnames.json)
    opn = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ref', 'opnames.json'))); nop = 0
    for l in L2:
        if l[12] < 0: continue
        cc = '|' + countries[l[12]][0]
        k = next((k for k in ('l:' + l[1] + cc, l[13] + cc if l[13] else 'y:' + C2[l[5]][1] + cc if l[0] in 'mlt' and l[5] >= 0 else '') if k in opn), None)
        if k is None: continue
        nop += 1; n, key = opn[k]
        l[13] = n or l[13]
        if key.startswith('n:'): l[14] = ''                       # the site looks "n:<operator>|<country>" up itself
        elif key: l[14] = key
        if key.startswith('n:') and key != 'n:' + l[13] + cc: l[14] = key
    print('operators put right:', nop)
    # ---- last touches to the English names (fixnames.py), after the ids were matched by the old ones
    import fixnames
    nfix = {}
    for i, s in enumerate(S2):
        if s[8] < 0: continue
        old = s[1] or s[0]; n = fixnames.station(old, s[0], countries[s[8]][0], s[4])
        if n != old: nfix[i] = (old, n); s[0], s[1] = n if s[0] == old else s[0], n if s[1] else s[1]
    for l in L2:
        if l[12] < 0 or l[10]: continue
        mp = {nfix[x][0]: nfix[x][1] for q in [l[6]] + l[7] for x in q if x in nfix}; old = l[2] or l[1]
        n = ''.join(mp.get(t, t) for t in re.split(r'( – |: )', old)) if mp else old
        n = fixnames.line(n, l[1], l[3], l[0], countries[l[12]][0])
        if n != old: l[1], l[2] = n if l[1] == old else l[1], n if l[2] else l[2]
    print('names put right: stations', len(nfix))

    # ---- logos: the hand-checked ones and the Wikidata logos the lines and cities use, resolved from the caches
    logos = {k: v for k, v in (json.load(open(LOGOS)) if os.path.exists(LOGOS) else {}).items() if not k.startswith('wd:')}
    logos.update(OVERRIDES.get('logos', {}))
    names = defaultdict(Counter)
    for l in L2: names[l[14]][l[13]] += 1
    import wikidata as wd
    for v in logos.values():       # hand-checked {name, wiki}: the article's infobox logo when it was looked up
        if v.get('wiki') and not v.get('url') and wd.wiki_logo(v['wiki']): v['url'] = wd.wiki_logo(v['wiki'])
    keys = sorted(k for k in set(names) | {c[7] for c in C2} if k.startswith('wd:'))
    for k in keys:
        en, url = wd.op(k[3:]); wiki = '' if url else wd.wiki(k[3:])
        url = url or wd.wiki_logo(wiki) or ''    # the article's infobox logo, looked up once (wikidata.py wikilogos)
        name = next((n for n, _ in names[k].most_common() if n), en)
        if url or wiki and wd.wiki_logo(wiki) is None: logos[k] = {'name': name, 'url': url} if url else {'name': name, 'wiki': wiki}
    miss = {k for k in keys if k not in logos}          # no logo anywhere: no key, so the site does not look for one
    for l in L2:
        if l[14] in miss: l[14] = ''
    for c in C2:
        if c[7] in miss: c[7] = ''
    # ---- a railway's trains without a colour of their own: the railway's (ref/netcolours.json, see netcolours.py)
    nc = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ref', 'netcolours.json'))); nc = {**nc['logo'], **nc['set']}; nfill = 0
    trips = {lnew[o] for o in l_order if tour_l is not None and o >= tour_l}        # (not the tourist lines)
    for i, l in enumerate(L2):
        if l[12] < 0 or l[0] not in 'hrs' or i in trips: continue
        if l[4] and not (l[0] == 'r' and not l[3] and l[4].upper() == '#0000FF' and countries[l[12]][0] != 'GB'): continue        # (plain "blue" is the mapper's, no railway's)
        k = l[14] or 'n:' + l[13] + '|' + countries[l[12]][0]; c = nc.get(k + '|h', nc.get(k, '')) if l[0] == 'h' else nc.get(k, ''); nfill += bool(c); l[4] = c or l[4]
    print('lines in the colour of their railway:', nfill)
    # ---- the tourist layer: its lines [id, kind, city, country], the stations only they call at, how many of those the totals count
    tour = {lnew[o] for o in l_order if tour_l is not None and o >= tour_l}
    tstn = [i for i, s in enumerate(S2) if s[5] and set(s[5]) <= tour]; tset = set(tstn)
    os.makedirs(DATA, exist_ok=True)
    json.dump(logos, open(os.path.join(DATA, 'logos.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    print('logos', len(logos), 'wikidata', sum(k.startswith('wd:') for k in logos), '(wiki only', sum(1 for v in logos.values() if 'wiki' in v),
          ') keys without a logo, cleared', len(miss))

    # ---- shards: per country, split by size; lines of a country go with its stations (--prev: the previous
    # build's shards, and one more per country for its new ids)
    os.makedirs(os.path.join(DATA, 'net'), exist_ok=True)
    for f in os.listdir(os.path.join(DATA, 'net')): os.remove(os.path.join(DATA, 'net', f))
    by_c_l = defaultdict(list); by_c_s = defaultdict(list)
    for i, l in enumerate(L2): by_c_l[l[12]].append(i)
    for i, s in enumerate(S2): by_c_s[s[8]].append(i)
    shards = []
    def sz(x): return len(json.dumps(x, ensure_ascii=False, separators=(',', ':')).encode())
    for fn, l0, nl, s0, ns in ids['shards'] or []:
        json.dump({'l0': l0, 's0': s0, 'lines': L2[l0:l0 + nl], 'stations': S2[s0:s0 + ns]},
                  open(os.path.join(DATA, 'net', fn), 'w'), ensure_ascii=False, separators=(',', ':'))
        shards.append([fn, l0, nl, s0, ns])
    for c in sorted(set(by_c_l) | set(by_c_s)) if ids['shards'] is None else []:
        ls, ss = by_c_l.get(c, []), by_c_s.get(c, [])
        total = sum(sz(L2[i]) for i in ls) + sum(sz(S2[i]) for i in ss)
        n = max(1, math.ceil(total / SHARD_BYTES))
        cc = ccs[c].lower() if c >= 0 else 'xx'
        for k in range(n):
            lpart = ls[len(ls) * k // n: len(ls) * (k + 1) // n]
            spart = ss[len(ss) * k // n: len(ss) * (k + 1) // n]
            fn = f'{cc}{k}.json' if n > 1 else f'{cc}.json'
            l0 = lpart[0] if lpart else 0; s0 = spart[0] if spart else 0
            json.dump({'l0': l0, 's0': s0, 'lines': [L2[i] for i in lpart], 'stations': [S2[i] for i in spart]},
                      open(os.path.join(DATA, 'net', fn), 'w'), ensure_ascii=False, separators=(',', ':'))
            shards.append([fn, l0, len(lpart), s0, len(spart)])

    # ---- search index: visible lines, one station per complex / name cluster, and the complex members
    # with names of their own (Luohu and Lo Wu, Wan Chai); cities
    sl = [[i, l[2], l[1], l[3], l[5], l[0], l[12]] for i, l in enumerate(L2) if not l[10]]
    seen, seen_main, ss, nmain = set(), set(), [], 0
    for i, s in enumerate(S2):
        if not s[5]: continue
        main = s[7] < 0 or s[7] == i
        key = (s[0], s[4], round(s[2] * 20), round(s[3] * 20), i in tset) if main else (s[0], s[7])
        if key in seen or not main and s[0] == S2[s[7]][0]: continue
        seen.add(key); nmain += main
        if main: seen_main.add(i)
        ss.append([i, s[1] if s[1] != s[0] else '', s[0], s[4], len(s[5]), s[8]])
    json.dump({'l': sl, 's': ss}, open(os.path.join(DATA, 'search.json'), 'w'), ensure_ascii=False, separators=(',', ':'))

    stats = {'urban': sum(1 for l in L2 if l[0] not in 'hr' and not l[10]), 'intercity': sum(1 for l in L2 if l[0] in 'hr' and not l[10]),
             'stations': nmain, 'cities': sum(1 for c in C2 if c[5] > 0), 'countries': sum(1 for c in countries if c[3] or c[4])}
    date = os.path.join(ROOT, 'build', 'DATE')
    date = open(date).read().strip() if os.path.exists(date) else ''
    json.dump({'v': 2, 'date': date, 'stats': stats, 'countries': countries, 'cities': C2, 'shards': shards,
               'nLines': len(L2), 'nStations': len(S2), 'tourist': {'lines': [[i, L2[i][0], L2[i][5], L2[i][12]] for i in sorted(tour)], 'stations': tstn,
               'n': sum(i in seen_main for i in tstn)}},
              open(os.path.join(DATA, 'index.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    os.makedirs(B, exist_ok=True)
    json.dump({'lines': L2, 'stations': S2, 'cities': C2, 'countries': countries, 'tourist': sorted(tour)},
              open(os.path.join(B, 'full.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    ids['shards'] = shards
    json.dump(ids, open(os.path.join(B, 'ids.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    src = ' '.join(G['src'] for *_, G in parts)
    if all(G['ways'] is not None for *_, G in parts):
        with open(os.path.join(B, 'geometry.pickle'), 'wb') as f:
            pk = pickle.Pickler(f, protocol=5); pk.fast = True     # no memo: it would take GBs for the planet's ways
            pk.dump({'geometry': G2, 'ways': ways, 'src': src})
    elif os.path.exists(os.path.join(B, 'geometry.pickle')): os.remove(os.path.join(B, 'geometry.pickle'))
    if LEAN: pickle.dump({'geometry': G2, 'src': src}, open(os.path.join(B, 'lines.pickle'), 'wb'), protocol=5)
    print('assembled', stats, 'shards', len(shards), round(time.time() - t0), 's')

if __name__ == '__main__':
    main()
