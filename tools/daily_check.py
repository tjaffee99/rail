"""Daily look for rail openings and closures: what changed in OpenStreetMap since the last check that could change the map.

    python3 tools/daily_check.py index WORK          after a build: state/osm_index.json.gz, the rail route relations of the
                                                     planet the site was built from and their stops (monthly.sh --deploy runs it)
    python3 tools/daily_check.py check WORK [LAST]   reads OpenStreetMap's day diffs since LAST (last.json of the run before:
                                                     branch daily-check; without it, since the build), writes WORK/daily.md
                                                     and WORK/last.json and prints the number of candidates

Most of the thousand or so rail relations edited on a day change nothing on the map. A candidate is
  new        a route that is not in the index and serves a place without a station on the map, or joins stations that no
             one line on the map joins
  stops      a route on the map that now calls at a place without a station on the map (an infill station, an extension)
  gone       a route the map draws that was deleted, closed or taken out of service, and no other route of the index (as it
             is now) calls at some of its stops
  lost       a stop that left a route the map draws, with no other route calling there
  closed     a station node that now says so (disused:railway=station, railway=abandoned ...) where the map has a station
  track      track whose start_date or opening_date lies within the last or next weeks
  dated      an entry of tools/world/ref/*.json whose "from" or "until" date has come since the last check
Each has a key. What turned out to be nothing goes into last.json "seen" ({key: reason}) and is not listed again; the rest
("open") is listed again by the next check, until a build is newer. "news" ({opening: what was done}) is for the reader's
own notes on openings in the news.
"""
import collections, datetime, glob, gzip, json, math, multiprocessing as mp, os, re, sys, time, urllib.request
import numpy as np
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DIFFS = os.environ.get('OSM_DIFFS', 'https://osm-planet-eu-central-1.s3.amazonaws.com/planet/replication/day')
API = 'https://api.openstreetmap.org/api/0.6'
MODES = {'train', 'railway', 'subway', 'light_rail', 'tram', 'monorail', 'funicular'}
TRACK = {'rail', 'light_rail', 'subway', 'tram', 'monorail', 'narrow_gauge', 'funicular'}
STATION = {'station', 'halt', 'stop', 'tram_stop'}
OFF = re.compile(r'(?i)^(?:disused|abandoned|razed|demolished|removed|closed|was|proposed|construction|planned|dismantled):')
NOT = re.compile(r'(?i)freight|güter|cargo|museum|heritage|historic|tourist|excursion|miniature|children|park railway|depot|replacement|ersatz|detour|umleitung|temporary')
NEARBY = 400       # m: a stop this close to a station of the map is that station

def get(url, tries=4):
    for n in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'rail-map-check/1.0'}), timeout=300).read()
        except OSError as e:
            if getattr(e, 'code', 0) in (404, 410): return None
            if n == tries - 1: raise
            time.sleep(5 * 2 ** n)
def sequence():
    t = get(DIFFS + '/state.txt').decode()
    return int(re.search(r'sequenceNumber=(\d+)', t)[1]), re.search(r'timestamp=(\d{4}-\d\d-\d\d)', t)[1]
def day(s, last): return (datetime.date.fromisoformat(last[1]) + datetime.timedelta(days=s - last[0])).isoformat()

def index(W):
    sys.path.insert(0, os.path.join(ROOT, 'tools', 'world'))
    import rawio
    raw = rawio.load(os.path.join(W, 'raw_world.pickle')); used = set()
    for d in ('world', 'tourist'):
        p = os.path.join(ROOT, 'build', d, 'sources.json')
        if os.path.exists(p): used |= {r for l in json.load(open(p)) for r in l}
    rel = {}
    for i, r in raw['relations'].items():
        if r['tags'].get('type') == 'route' or 'route' in r['tags']:
            rel[i] = [int(i in used), sorted({m[1] for m in r['members'] if m[0] == 'n'})]
    name = next((open(os.path.join(ROOT, 'build', 'DATE')).read().strip() for _ in [0] if os.path.exists(os.path.join(ROOT, 'build', 'DATE'))), '')
    applied = os.path.join(W, 'APPLIED')                 # the last day diff monthly.sh put on top of the planet
    last = sequence()
    seq = int(open(applied).read()) if os.path.exists(applied) else last[0] - (datetime.date.fromisoformat(last[1]) - datetime.date.fromisoformat(name)).days
    with gzip.open(os.path.join(ROOT, 'state', 'osm_index.json.gz'), 'wt', compresslevel=9) as f:
        f.write(json.dumps({'seq': seq, 'date': day(seq, last), 'relations': {i: [u, [b - a for a, b in zip([0] + s, s)]] for i, (u, s) in sorted(rel.items())}}, separators=(',', ':')))
    print(f'index: {len(rel)} routes, {sum(u for u, _ in rel.values())} of them drawn, up to {day(seq, last)}')

def one_day(job):
    """The rail relations, station nodes and dated track of one day's diff."""
    import osmium
    s, W, known = job; p = os.path.join(W, 'diffs', f'{s}.osc.gz'); os.makedirs(os.path.dirname(p), exist_ok=True)
    if not os.path.exists(p):
        b = get(f'{DIFFS}/{s // 10**6:03}/{s // 1000 % 1000:03}/{s % 1000:03}.osc.gz')
        open(p + '.tmp', 'wb').write(b); os.replace(p + '.tmp', p)
    R, N, T = {}, {}, {}
    for o in osmium.FileProcessor(p, osmium.osm.RELATION):
        t = dict(o.tags)
        if o.deleted or not o.visible:
            if o.id in known: R[o.id] = None
        elif t.get('route') in MODES or o.id in known: R[o.id] = (t, [m.ref for m in o.members if m.type == 'n'], sum(m.type == 'w' for m in o.members))
    keys = ['railway'] + [x + ':railway' for x in ('disused', 'abandoned', 'razed', 'demolished', 'removed', 'was')]
    for o in osmium.FileProcessor(p, osmium.osm.NODE | osmium.osm.WAY).with_filter(osmium.filter.KeyFilter(*keys)):
        if o.deleted: continue
        t = dict(o.tags)
        if o.is_node():
            if {t.get(k) for k in keys} & STATION or t.get('railway') in ('abandoned', 'disused', 'razed'): N[o.id] = (o.location.lon, o.location.lat, t)
        elif t.get('railway') in TRACK and (t.get('start_date') or t.get('opening_date')) and t.get('usage') not in ('industrial', 'military') and not t.get('service'):
            T[o.id] = (t, [n.ref for n in o.nodes][:1])
    return s, R, N, T

class Map:
    """The stations and lines of the site's data."""
    def __init__(self):
        from scipy.spatial import cKDTree
        ix = json.load(open(os.path.join(ROOT, 'data', 'index.json'))); self.L, self.S = {}, {}
        for f in glob.glob(os.path.join(ROOT, 'data', 'net', '*.json')):
            d = json.load(open(f))
            for i, l in enumerate(d['lines']): self.L[d['l0'] + i] = l
            for i, s in enumerate(d['stations']): self.S[d['s0'] + i] = s
        self.ids = [i for i, s in self.S.items() if s and s[5]]
        self.tree = cKDTree(self.xyz([self.S[i][2:4] for i in self.ids]))
    def xyz(self, p):
        p = np.radians(np.array(p, np.float64).reshape(-1, 2)); c = np.cos(p[:, 1])
        return 6371000 * np.column_stack([c * np.cos(p[:, 0]), c * np.sin(p[:, 0]), np.sin(p[:, 1])])
    def near(self, p): return [self.ids[j] for j in self.tree.query_ball_point(self.xyz([p])[0], NEARBY)]

def check(W, last):
    os.makedirs(W, exist_ok=True)
    ix = json.load(gzip.open(os.path.join(ROOT, 'state', 'osm_index.json.gz')))
    L = json.load(open(last)) if last and os.path.exists(last) else {}
    # (a build newer than the last check starts anew from the build)
    since = max(ix['seq'], L.get('seq', 0)); seen = L.get('seen', {}); now = sequence()
    rel = {int(i): (u, set(np.cumsum(s).tolist())) for i, (u, s) in ix['relations'].items()}
    changes = L.get('relations', {}) if L.get('seq', 0) >= ix['seq'] else {}        # what the checks since the build saw
    for i, s in changes.items(): rel[int(i)] = (rel.get(int(i), (0,))[0], set(s))
    was = {i: s for i, (_, s) in rel.items()}
    days = list(range(since + 1, now[0] + 1))
    print(f'map built from {ix["date"]}; checked up to {day(since, now)}; {len(days)} days to read, up to {now[1]}', flush=True)
    R, N, T = {}, {}, {}
    with mp.get_context('fork').Pool(min(4, mp.cpu_count(), max(1, len(days)))) as pool:
        for s, r, n, t in pool.imap(one_day, [(s, W, set(rel)) for s in days]):
            R.update(r); N.update(n); T.update(t); print(f'  {day(s, now)}: {len(r)} rail routes, {len(n)} stations, {len(t)} dated tracks', flush=True)
    # every route as it is now
    def shut(t): return t.get('route') not in MODES or any(OFF.match(k) for k in t if k.endswith(('route', 'type'))) or t.get('state') in ('proposed', 'construction', 'disused', 'abandoned', 'closed') or t.get('disused') == 'yes'
    is_now = dict(was)
    for i, r in R.items(): is_now[i] = set() if r is None or shut(r[0]) else set(r[1])
    calls = collections.Counter(x for s in is_now.values() for x in s)
    old = {x for s in was.values() for x in s}
    # where the stops in question are
    want = {x for i, r in R.items() for x in is_now[i] - old} | {x for i in R if rel.get(i, (0,))[0] for x in was[i] if not calls[x]}
    pos = {x: N[x] for x in want if x in N}; miss = sorted(want - set(pos))
    for a in range(0, len(miss), 400):
        ids = miss[a:a + 400]; b = get(f'{API}/nodes.json?nodes=' + ','.join(map(str, ids)))
        if b is None:                                    # (one id unknown fails the lot)
            for x in ids:
                b1 = get(f'{API}/nodes.json?nodes={x}')
                if b1: pos.update({e['id']: (e.get('lon'), e.get('lat'), e.get('tags', {})) for e in json.loads(b1)['elements']})
            continue
        pos.update({e['id']: (e.get('lon'), e.get('lat'), e.get('tags', {})) for e in json.loads(b)['elements']})
    gone_pos = [x for x in want if x not in pos or pos[x][0] is None]
    for x in gone_pos:                                   # a deleted node: where it was
        b = get(f'{API}/node/{x}/history.json')
        v = [e for e in json.loads(b)['elements'] if 'lon' in e] if b else []
        if v: pos[x] = (v[-1]['lon'], v[-1]['lat'], v[-1].get('tags', {}))
        else: pos.pop(x, None)
    M = Map(); out = collections.OrderedDict()
    nm = lambda x: (pos[x][2].get('name:en') or pos[x][2].get('name') or '?') if x in pos else '?'
    at = lambda x: f'{pos[x][1]:.4f},{pos[x][0]:.4f}' if x in pos else '?'
    url = lambda k, i: f'https://www.openstreetmap.org/{k}/{i}'
    title = lambda t: ' · '.join(str(t[k]) for k in ('route', 'ref', 'name:en', 'name', 'network', 'operator') if t.get(k))
    def put(key, text, size): out[key] = (text, size)
    for i, r in sorted(R.items()):
        drawn = rel.get(i, (0,))[0]
        if r is not None and not shut(r[0]):
            t, _, ways = r; new = [x for x in is_now[i] - old if x in pos and not M.near(pos[x][:2])]
            if NOT.search(title(t)) or t.get('service') == 'tourism': continue
            if drawn or i in was:
                if new: put(f'stops:{i}:{len(new)}', f'{title(t)} ({url("relation", i)}): {len(new)} stops where the map has no station: ' + ', '.join(f'{nm(x)} ({at(x)})' for x in new[:12]), len(new) + 3 * drawn)
            elif len(is_now[i]) >= 2:
                here = {x: {l for s in M.near(pos[x][:2]) for l in M.S[s][5]} for x in is_now[i] if x in pos}
                top = collections.Counter(l for v in here.values() for l in v).most_common(1); share = top[0][1] / max(1, len(here)) if top else 0
                if new or here and share < 0.6: put(f'new:{i}:{len(is_now[i])}', f'{title(t)} ({url("relation", i)}): {len(is_now[i])} stops, {ways} ways; ' + (f'{len(new)} where the map has no station: ' + ', '.join(f'{nm(x)} ({at(x)})' for x in new[:12]) if new else f'at most {share:.0%} of them on one line of the map'), len(new) + 1)
        elif drawn:
            left = [x for x in was[i] if not calls[x]]; left = [x for x in left if x in pos]
            if left: put(f'gone:{i}', f'{"deleted" if r is None else title(r[0]) + ": closed"} ({url("relation", i)}): {len(left)} of its {len(was[i])} stops have no other route: ' + ', '.join(f'{nm(x)} ({at(x)})' for x in left[:12]), len(left))
        if r is not None and drawn and not shut(r[0]):
            left = [x for x in was[i] - is_now[i] if not calls[x] and x in pos]
            # (a stop mapped anew: another node that is called at lies beside it)
            left = [x for x in left if not any(y in pos and math.hypot((pos[y][0] - pos[x][0]) * math.cos(math.radians(pos[x][1])), pos[y][1] - pos[x][1]) < 0.004 for y in is_now[i] - was[i])]
            if left: put(f'lost:{i}:{len(left)}', f'{title(r[0])} ({url("relation", i)}): no longer calls at ' + ', '.join(f'{nm(x)} ({at(x)})' for x in left[:12]) + ', and no other route does', len(left))
    for i, (x, y, t) in N.items():
        if t.get('railway') not in STATION and M.near((x, y)) and not any(t.get(k) for k in ('station',)) and (i in old):
            put(f'closed:{i}', f'{t.get("name:en") or t.get("name", "?")} ({y:.4f},{x:.4f}, {url("node", i)}): ' + ', '.join(f'{k}={v}' for k, v in t.items() if 'railway' in k or 'date' in k), 3)
    lo, hi = (datetime.date.fromisoformat(now[1]) + datetime.timedelta(days=d) for d in (-75, 30)); tr = collections.defaultdict(list)
    for i, (t, _) in T.items():
        d = t.get('opening_date') or t.get('start_date')
        if re.fullmatch(r'\d{4}-\d\d(-\d\d)?', d) and lo.isoformat()[:len(d)] <= d <= hi.isoformat()[:len(d)]: tr[(t['railway'], t.get('name:en') or t.get('name', '?'), d)].append(i)
    for (k, n, d), ws in tr.items(): put(f'track:{min(ws)}', f'{k} "{n}", dated {d}: {len(ws)} ways edited, e.g. {url("way", min(ws))}', len(ws))
    a, b = day(since, now), datetime.date.today().isoformat()
    for f in sorted(glob.glob(os.path.join(ROOT, 'tools', 'world', 'ref', '*.json'))):
        def walk(o, path):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in ('from', 'until', 'since', 'opens', 'closes') and isinstance(v, str) and re.fullmatch(r'\d{4}-\d\d-\d\d', v) and a < v <= b: put(f'dated:{os.path.basename(f)}:{path}:{k}', f'{os.path.basename(f)} {path}: {k} {v} ({o.get("name") or o.get("why") or o.get("reason") or ""})', 100)
                    walk(v, f'{path}/{k}' if path else str(k))
            elif isinstance(o, list):
                for j, v in enumerate(o): walk(v, f'{path}/{j}')
        walk(json.load(open(f)), '')
    # what the last check listed and nobody dismissed stays on the list until a build has it
    if L.get('seq', 0) >= ix['seq']:
        for k, v in L.get('open', {}).items(): out.setdefault(k, tuple(v))
    todo = {k: v for k, v in out.items() if k not in seen}
    heads = {'dated': 'Dated entries whose day has come', 'new': 'New routes', 'stops': 'New stops on known routes', 'gone': 'Routes gone', 'lost': 'Stops no route calls at any more', 'closed': 'Stations closed', 'track': 'Track opened lately, by its date'}
    with open(os.path.join(W, 'daily.md'), 'w') as f:
        f.write(f'# Rail changes in OpenStreetMap, {day(since + 1, now)} to {now[1]}\n\nMap built from {ix["date"]}. {len(todo)} candidates, {len(out) - len(todo)} seen before.\n')
        for k, h in heads.items():
            v = sorted(((x, t) for x, t in todo.items() if x.split(':')[0] == k), key=lambda x: -x[1][1])
            if v: f.write(f'\n## {h} ({len(v)})\n\n' + ''.join(f'- `{x}` {t[0]}\n' for x, t in v))
    changes.update({str(i): sorted(is_now[i]) for i in R})
    json.dump({'seq': now[0], 'date': now[1], 'relations': changes, 'seen': seen, 'news': L.get('news', {}), 'open': todo}, open(os.path.join(W, 'last.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    print('candidates', len(todo), dict(collections.Counter(k.split(':')[0] for k in todo)))

if __name__ == '__main__':
    if len(sys.argv) < 3 or sys.argv[1] not in ('index', 'check'): sys.exit(__doc__)
    index(sys.argv[2]) if sys.argv[1] == 'index' else check(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
