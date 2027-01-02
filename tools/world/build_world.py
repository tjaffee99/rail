"""Build the rail network of the rest of the world (everything but mainland China, Hong Kong and Macau, which
come from tools/build_network.py + curate.py) from the raw pickle of tools/world/extract_world.py.

    python3 tools/world/build_world.py build/world/raw.pickle build/world [-v] [--cache DIR]
    python3 tools/world/build_world.py build/world/raw.pickle build/tourist --tourist      (the lines run for tourists alone)
                                            (-v: list what is dropped and why; DBG=<relation ids> traces relations;
                                             --cache: reuse each route's processing from the last run, see R = {} below)

Writes <outdir>/network.json ({lines, stations, cities}: the records of tools/world/FORMAT.md, local ids, ISO
country codes), <outdir>/sources.json ([OSM relation ids] per line, for audits) and <outdir>/geometry.pickle
({'geometry': [way ids per line], 'ways': {way id: (coords, tags, refs)}}: every railway=rail/narrow_gauge way, for
routing gaps in the tile step, plus every way a line uses), and <outdir>/lines.pickle (the way lists alone, what
identifies the ways, and a digest of network.json: assemble.py --lean reads it instead of geometry.pickle; copy it
along). Reads the Wikidata caches of tools/world/wikidata.py.

Routes    passenger route relations (route=train/subway/light_rail/tram/monorail/funicular) that are open (no lifecycle
          tags, no future opening date, their own track mostly open rail) and not junk (freight, museum / heritage /
          park / children's railways, theme parks, airside people movers, chairlifts, depot and event runs: words in
          the route's own name, operator, network or brand, not in its stops' names) nor in the audited drop list
          (tools/world/ref/drops.json: relation ids). A junk route_master drops routes that name no operator of their own.
          Stops: stop / platform members (any role spelling) and PTv1 role-less stop nodes, snapped to their station
          (same or similar name within 400 m, else the nearest station of the mode; "Voie B" by distance). With its
          track (the longest path through its ways) a route's stops are put in track order (a forking route: the stops
          off that path become branches along their own stretch of track), stations are added from the track when the
          relation lists few of them (all of them for local services, only the ones other long-distance trains stop at
          for expresses), the stations at the ends of the track become termini, and ways past the end stops are cut.
Lines     one line per service: a route_master (unless its name is only an operator's) or lone routes, clustered
          around a representative by ref and network (sharing a quarter of its stations; a category given as a ref,
          "R" of Polregio, is no ref), or by shared stations (containment >= 0.8, Jaccard >= 0.6); never transitively.
          Train-number relations (THSR, TRA, elektrichki, TGV missions ...) group into corridors the same way. The
          longest route is the main stop list; other routes add branches (their divergent part, 2+ stations) or single
          one-direction stops. Shinkansen / HSR infrastructure relations anchor their services.
Fallback  route=railway relations (and timetable / infrastructure relations tagged route=train) where passenger
          services are not mapped: not freight, abandoned or listed, 3+ stations with passenger evidence on their own
          track (more than a public_transport tag where a country's services are mapped), and most of their stations
          not already served by a service line; a long line whose services cover half of it (200+ stations or 1500+ km:
          the Trans-Siberian) or 80% (100+ stations: St Petersburg - Warsaw) is left out, never shipped in pieces; its
          unserved stations go into the services that call on either side of them. One on a service's track (80% of it)
          gives that service its missing stations instead; one whose track has a 100+ km hole is a line per piece.
Kinds     h only for high-speed services (service / highspeed tags, HSR brands, or long-distance products on 250 km/h
          track); s for S-Bahn / RER / commuter / elektrichka (also route=light_rail S-Bahns); m l t f by mode.
Names     native names cleaned of route descriptions, platform numbers, codes; English (tools/world/english.py): a Latin
          native name as is, else the node's Wikidata label, a nearby Wikidata station's, name:en / int_name /
          name:<lang>-Latn, the place it is named after, a transliteration. Line names that are train numbers, categories
          or operators become "A – B" from the ends the relation names or the termini; stop lists read in the name's
          direction. Operators in English, their logo key the Wikidata item that has a logo (english_operator()).
Then duplicates (also night lines whose stops day lines serve) are dropped, stations merged by name, transfers and
complexes found, and urban lines get a city (city_of()). Lines mostly in mainland China, Hong Kong or Macau are left out.
"""
import datetime, gc, heapq, itertools, json, math, os, pickle, re, sys, time, unicodedata, zlib
from collections import Counter, defaultdict
import numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from countries import country_code
from translit import latin, plain, ja_word, KANA, HAN, HANGUL, CYR, ABJAD, TIFINAGH
from english import english_station, english_line, english_operator, line_operator, line_values, infra_network, latinize, NOT_OPERATOR
import wikidata as wd

T0 = time.time()
def log(*a): print(f'{time.time() - T0:7.1f}s', *a, flush=True)
VERBOSE = '-v' in sys.argv or bool(os.environ.get('BW_VERBOSE'))
DBG = {int(x) for x in os.environ.get('DBG', '').split(',') if x}      # relation ids to trace
DROPLOG = {}         # relation id -> why it is no line (rejected.tsv)
def drop_log(why, *a):
    r = next((x for x in a if isinstance(x, int)), None)
    if r is not None: DROPLOG[r] = why
    if VERBOSE: print('  drop', why + ':', *a)

import rawio
raw = rawio.load(sys.argv[1]); OUT = sys.argv[2]
RELS, WAYS, NODES, PLACES = raw['relations'], raw['ways'], raw['stations'], raw['places']
# plain slips in English words of names (Khurja Juction, Angadipuram Raiway Station, Keihan Electoric Railway)
_SLIPS = [(re.compile(a), b) for a, b in ((r'\bJ(?:uction|uncion|uncton|untion|unctionl|uncation|unctoin)\b', 'Junction'), (r'\bRa(?:iway|liway|ilwy|ilawy)\b', 'Railway'),
                                          (r'\bSta(?:ttion|tio|iton|toin)\b', 'Station'), (r'\bElectoric\b', 'Electric'), (r'\bcout$', 'Court'), (r'\bAiport\b', 'Airport'))]
_ZW = re.compile('[\u200b\u200e\u200f\u2060\ufeff]')           # invisible characters (not the joiners Persian and Indic names need)
_SLIP = re.compile('|'.join([a.pattern for a, _ in _SLIPS] + [_ZW.pattern]))
def unslip(t):
    q = {k: v for k, v in t.items() if (k == 'name' or k == 'name:en' or k == 'official_name') and _SLIP.search(v)}
    for k, v in q.items():
        v = _ZW.sub('', v)
        for a, b in _SLIPS: v = a.sub(b, v)
        q[k] = v
    return t | q if q else t
# a station named in one language only (Khemis Miliana, Kasur Bypass, Hakone's Gōra): that name is its name
_NAME_IN = ('name:fr', 'name:en', 'int_name', 'name:es', 'name:ru', 'name:uk', 'name:fa', 'name:ar', 'name:ja', 'official_name')
def name_in(t):
    if t.get('name') or t.get('railway') not in ('station', 'halt', 'tram_stop'): return t
    x = next((t[k] for k in _NAME_IN if t.get(k)), None)
    return t | {'name': x} if x and not re.search(r'\bHSR\b', x) else t
for n, v in NODES.items():
    if (t := name_in(unslip(v[2]))) is not v[2]: NODES[n] = (*v[:2], t, *v[3:])
for r in RELS.values(): r['tags'] = unslip(r['tags'])
del raw
log('loaded', len(RELS), 'relations', len(WAYS), 'ways', len(NODES), 'nodes', len(PLACES), 'places')
_date = os.path.join(os.path.dirname(__file__), '..', '..', 'build', 'DATE')
DATE = open(_date).read().strip() if os.path.exists(_date) else datetime.date.today().isoformat()
MODES = {'train', 'subway', 'light_rail', 'tram', 'monorail', 'funicular'}
URBAN = {'subway': 'm', 'light_rail': 'l', 'monorail': 'l', 'tram': 't', 'funicular': 'f'}
RANK = {'h': 0, 'r': 1, 's': 2, 'm': 3, 'l': 4, 'f': 5, 't': 6}
EXCLUDE = {'CN', 'HK', 'MO'}          # the China pipeline covers these
# relations an audit found are not passenger lines (heritage, freight, duplicates, closed ...): {relation id: why}
# ("w<way id>": a synthetic relation made from unmapped track that has this way; "n<node id>": no line is made from a
# timetable that calls at this station: museum railways)
_drops = json.load(open(os.path.join(os.path.dirname(__file__), 'ref', 'drops.json')))
# lines run for tourists (ref/tourist.json, FORMAT.md): left out here like the drops; a second run with --tourist builds them
# with everything else and writes them alone, for assemble.py --tourist
_tour = json.load(open(os.path.join(os.path.dirname(__file__), 'ref', 'tourist.json')))
TOURIST = '--tourist' in sys.argv
if not TOURIST: _drops.update(_tour['lines'])
TOUR = {int(k[1:]) * -1 if k[0] == 'w' else int(k) for k in [*_tour['lines'], *_tour['add']] if k[0] != 'n'} if TOURIST else set()
TOUR_NODES = {int(k[1:]) for k in _tour['lines'] if k[0] == 'n'} if TOURIST else set()
# ("... (until 2027-01-01)": a line that opens that day, dropped before it)
_now = max(DATE, time.strftime('%Y-%m-%d'))
_drops = {k: v for k, v in _drops.items() if not (_u := re.search(r'\(until (\d{4}-\d\d-\d\d)\)', v)) or _u[1] > _now}
DROP = {int(k[1:]) * -1 if k.startswith('w') else int(k): v for k, v in _drops.items() if k[0] != 'n'}
NOLINE = {int(k[1:]) for k in _drops if k[0] == 'n'}
DROP_WAYS = {-k: v for k, v in DROP.items() if k < 0}
# lines an audit found missing: {relation id: why} (a railway relation the fallback takes without the passenger-evidence,
# freight-name and served-stretch tests) and {"w<way id>": why} (the unmapped track round this way becomes a synthetic
# railway relation in any country, taken the same way)
_force = os.path.join(os.path.dirname(__file__), 'ref', 'force.json')
_force = (json.load(open(_force)) if os.path.exists(_force) else {}) | (_tour['force'] if TOURIST else {})
FORCE_FB = {int(k[1:]) * -1 if k.startswith('w') else int(k): v for k, v in _force.items()}
FORCE_WAYS = {-k for k in FORCE_FB if k < 0}
_add = os.path.join(os.path.dirname(__file__), 'ref', 'add.json')
_ADD = (json.load(open(_add)) if os.path.exists(_add) else {}) | (_tour['add'] if TOURIST else {})
# railway=preserved track is extracted for the lines named here only: licensed scenic railways (the audit's choice), never by itself
_pres = {w for a in _ADD.values() for w in a['ways']} | {x for rid in FORCE_FB if rid in RELS for typ, x, role in RELS[rid]['members'] if typ == 'w'} | FORCE_WAYS
for w in [w for w, v in WAYS.items() if v[0].get('railway') == 'preserved']:
    if w in _pres: WAYS[w] = (dict(WAYS[w][0], railway='rail'), *WAYS[w][1:])
    else: del WAYS[w]

# station nodes that timetables and national registers say are served (tools/audit/served.py: GTFS feeds, Japan's N02, the Swiss
# register), by family: passenger evidence for the railway lines, and stations the services must not miss
import gzip
_sv = os.environ.get('SERVED') or os.path.join(os.path.dirname(__file__), '..', '..', 'state', 'served.json.gz')
_svd = json.load(gzip.open(_sv, 'rt') if _sv.endswith('.gz') else open(_sv)) if os.path.exists(_sv) else {}
TIMETABLE = _svd.pop('routes', [])     # [family, short name, long name, agency, trips, [station nodes]]
CONF = {k: {n for n in v if n in NODES} for k, v in _svd.items()}
CONF_T = CONF.get('rail', set())
log('stations confirmed by timetables and registers', {k: len(v) for k, v in CONF.items()})

# ---------------------------------------------------------------- geometry helpers
def metres(lon1, lat1, lon2, lat2):
    return math.hypot((lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2)), lat2 - lat1) * 111195
def dist_to_ways(ways, lon, lat):
    k = math.cos(math.radians(lat)); best = 1e18
    for w in ways:
        c = WAYS[w][1]
        P = np.column_stack([(c[:, 0] - lon) * k, c[:, 1] - lat]) * 111195
        A, B = P[:-1], P[1:]; AB = B - A
        t = np.clip(-(A * AB).sum(1) / np.maximum((AB * AB).sum(1), 1e-9), 0, 1)
        best = min(best, float(np.hypot(*(A + AB * t[:, None]).T).min()))
    return best
_len = {}
def way_len(w):
    if w not in _len:
        c = WAYS[w][1]; _len[w] = float(np.hypot(np.diff(c[:, 0]) * math.cos(math.radians(c[0, 1])), np.diff(c[:, 1])).sum() * 111195)
    return _len[w]

class Grid:
    """Keyed points in cells of `size` degrees; near(lon, lat, r) -> [(metres, key)] within r, nearest first."""
    def __init__(self, items, size):
        self.s, self.c = size, defaultdict(list)
        for k, lon, lat in items: self.c[(math.floor(lon / size), math.floor(lat / size))].append((k, lon, lat))
    def near(self, lon, lat, r):
        cx, cy = math.floor(lon / self.s), math.floor(lat / self.s)
        ny = int(r / (self.s * 111195)) + 1; nx = int(r / (self.s * 111195 * max(math.cos(math.radians(lat)), 0.05))) + 1
        out = []
        for i in range(-nx, nx + 1):
            for j in range(-ny, ny + 1):
                for k, x, y in self.c.get((cx + i, cy + j), ()):
                    d = metres(lon, lat, x, y)
                    if d <= r: out.append((d, k))
        out.sort(key=lambda a: a[0])
        return out

# rail track as cells of 0.0025° (~250 m): which cells any open track passes through (stops of lines still being
# built are dropped), and which main-line ways pass near passenger stations (the fallback lines' stations)
CELL = 0.0025
def cells(lon, lat): return (np.floor(lon / CELL).astype(np.int64) + 80000) * 100000 + np.floor(lat / CELL).astype(np.int64) + 40000
def samples(wids, step=0.001):
    """Points at most `step` degrees apart along the ways -> (coords, index into wids)."""
    cs = [WAYS[w][1] for w in wids]
    n = np.fromiter((len(c) for c in cs), np.int64, len(cs))
    C = np.concatenate(cs); wi = np.repeat(np.arange(len(cs)), n)
    ok = wi[:-1] == wi[1:]; A, B, wa = C[:-1][ok], C[1:][ok], wi[:-1][ok]
    k = np.ceil(np.abs(B - A).max(1) / step).astype(np.int64)
    m = k > 1; A, B, wa, k = A[m], B[m], wa[m], k[m] - 1
    seg = np.repeat(np.arange(len(k)), k)
    t = (np.arange(len(seg)) - np.repeat(np.cumsum(k) - k, k) + 1) / np.repeat(k + 1, k)
    return np.concatenate([C, A[seg] + (B[seg] - A[seg]) * t[:, None]]), np.concatenate([wi, wa[seg]])
def is_main(t): return t.get('railway') in ('rail', 'narrow_gauge') and not t.get('service')
ALL_W = list(WAYS); MAIN_W = [w for w in ALL_W if is_main(WAYS[w][0])]
rc = []
for i in range(0, len(ALL_W), 200000):
    P, _ = samples(ALL_W[i:i + 200000]); rc.append(np.unique(cells(P[:, 0], P[:, 1])))
RAIL_CELLS = np.unique(np.concatenate(rc)) if rc else np.zeros(0, np.int64)
del rc
OFFS = np.array([dx * 100000 + dy for dx in range(-2, 3) for dy in range(-2, 3)], np.int64)
def near_track(nids):
    """nids within ~500 m of open track (vectorised)."""
    if not nids or not len(RAIL_CELLS): return set()
    X = np.array([NODES[n][:2] for n in nids]); K = cells(X[:, 0], X[:, 1])[:, None] + OFFS[None, :]
    hit = (RAIL_CELLS[np.minimum(np.searchsorted(RAIL_CELLS, K), len(RAIL_CELLS) - 1)] == K).any(1)
    return {n for n, h in zip(nids, hit) if h}
log('rail cells', len(RAIL_CELLS))

class NearIdx:
    """Nearest of many points P (lon, lat) for query points: looked up in the 3 x 3 cells of `size` degrees around each
    query point (exact within `size`), brute force for the few with none there. near(X) -> (index into P, metres)."""
    def __init__(self, P, size):
        self.P, self.s = P, size
        key = np.floor(P[:, 0] / size).astype(np.int64) * 4000003 + np.floor(P[:, 1] / size).astype(np.int64)
        o = np.argsort(key, kind='stable'); u, st, cnt = np.unique(key[o], return_index=True, return_counts=True)
        self.o, self.at = o, {k: (a, a + c) for k, a, c in zip(u.tolist(), st.tolist(), cnt.tolist())}
    def near(self, X):
        X = np.asarray(X, float).reshape(-1, 2); j = np.zeros(len(X), np.int64); d = np.full(len(X), 1e18)
        for i, (x, y) in enumerate(X.tolist()):
            cx, cy = math.floor(x / self.s), math.floor(y / self.s)
            idx = [self.o[a:b] for k in ((cx + a) * 4000003 + cy + b for a in (-1, 0, 1) for b in (-1, 0, 1)) if k in self.at
                   for a, b in [self.at[k]]]
            idx = np.concatenate(idx) if idx else np.arange(len(self.P))
            Q = self.P[idx]; dd = np.hypot((Q[:, 0] - x) * math.cos(math.radians(y)), Q[:, 1] - y)
            m = int(dd.argmin()); j[i] = idx[m]; d[i] = dd[m] * 111195
        return j, d

class Track:
    """The main path through a set of ways (build_network.py chain(): longest path per connected piece, gaps under 300 m
    bridged, pieces beside a longer one dropped, the others joined nearest end first), sampled every ~25 m:
    locate(points) -> (distance along, distance off) per point."""
    def __init__(self, way_ids, dbg=False):
        refs = [WAYS[w][2] for w in way_ids]
        allr = np.concatenate(refs); u, cnt = np.unique(allr, return_counts=True)
        junc = set(u[cnt > 1].tolist())
        adj, seg = defaultdict(list), []          # vertices: way ends and shared nodes; edges: way pieces between them
        for w, r in zip(way_ids, refs):
            c = WAYS[w][1]; rl = r.tolist()
            cut = [0] + [i for i in range(1, len(rl) - 1) if rl[i] in junc] + [len(rl) - 1]
            for a, b in zip(cut, cut[1:]):
                P = c[a:b + 1]; L = float(np.hypot(np.diff(P[:, 0]) * math.cos(math.radians(P[0, 1])), np.diff(P[:, 1])).sum() * 111195)
                e = len(seg); seg.append((rl[a], rl[b], P, L)); adj[rl[a]].append((rl[b], L, e)); adj[rl[b]].append((rl[a], L, e))
        # gaps (ways that end near each other without sharing a node): bridge each dead end to the nearest vertex of
        # another piece within 300 m
        pos = {}
        for a, b, P, L in seg: pos[a] = P[0]; pos[b] = P[-1]
        comp, cid = {}, 0
        for v0 in adj:
            if v0 in comp: continue
            stack = [v0]; comp[v0] = cid
            while stack:
                for y, _, _ in adj[stack.pop()]:
                    if y not in comp: comp[y] = cid; stack.append(y)
            cid += 1
        if cid > 1:
            vg = Grid(((v, float(x), float(y)) for v, (x, y) in pos.items()), 0.003)
            for v in [v for v in adj if len(adj[v]) == 1]:
                u = next((u for d, u in vg.near(float(pos[v][0]), float(pos[v][1]), 300) if comp[u] != comp[v]), None)
                if u is not None:
                    P = np.array([pos[v], pos[u]]); L = metres(*P[0], *P[1]) + 1
                    e = len(seg); seg.append((v, u, P, L)); adj[v].append((u, L, e)); adj[u].append((v, L, e))
        def sweep(src):
            dist, prev, h = {src: 0.0}, {}, [(0.0, src)]
            while h:
                du, x = heapq.heappop(h)
                if du > dist[x]: continue
                for y, L, e in adj[x]:
                    if du + L < dist.get(y, 1e18): dist[y] = du + L; prev[y] = (x, e); heapq.heappush(h, (du + L, y))
            return max(dist, key=dist.get), prev, dist
        def path(b, prev):
            parts, x = [], b
            while x in prev:
                y, e = prev[x]; P = seg[e][2]
                parts.append(P if seg[e][0] == y else P[::-1]); x = y
            return np.concatenate([p[:-1] for p in reversed(parts)] + [parts[0][-1:]])
        def folds(Q):       # out on one track and back on the other (a double track joined at one end only): a quarter
            k = math.cos(math.radians(float(Q[0, 1])))      # of the path lies in ~300 m cells it passes 3+ km apart
            c = np.concatenate([[0], np.cumsum(np.hypot(np.diff(Q[:, 0]) * k, np.diff(Q[:, 1])) * 111195)])
            if c[-1] < 6000: return False
            t = np.arange(0, c[-1], 100.0)
            key = np.floor(np.interp(t, c, Q[:, 0]) * k / 0.003).astype(np.int64) * 1000003 + np.floor(np.interp(t, c, Q[:, 1]) / 0.003).astype(np.int64)
            u, inv = np.unique(key, return_inverse=True)
            lo = np.full(len(u), np.inf); hi = np.full(len(u), -np.inf); np.minimum.at(lo, inv, t); np.maximum.at(hi, inv, t)
            return ((hi - lo)[inv] > 3000).mean() >= 0.25
        seen, pieces = set(), []
        least = min(300, 0.4 * sum(L for _, _, _, L in seg))      # (a whole funicular can be 100 m long)
        for n0 in list(adj):
            if n0 in seen: continue
            a, _, dist = sweep(n0); seen |= set(dist)
            b, prev, dist = sweep(a)
            if dist[b] < least: continue
            Q = path(b, prev)
            if folds(Q):     # then the line runs between the two points farthest apart
                V = list(dist); X = np.array([pos[v] for v in V]); X[:, 0] *= math.cos(math.radians(float(X[0, 1])))
                i = int(((X - X[0]) ** 2).sum(1).argmax()); j = int(((X - X[i]) ** 2).sum(1).argmax())
                _, prev, dist2 = sweep(V[i])
                if V[j] in prev: Q = path(V[j], prev); b = V[j]; dist = dist2
            pieces.append((dist[b], Q))
        self.ok = bool(pieces)
        if dbg: print('  DBG track', len(way_ids), 'ways', cid, 'components', [(round(L), tuple(np.round(Q[0], 3)), tuple(np.round(Q[-1], 3))) for L, Q in sorted(pieces, key=lambda p: -p[0])[:8]])
        if not pieces: return
        pieces.sort(key=lambda p: -p[0]); out = pieces[0][1]; rest = []
        for _, Q in pieces[1:]:            # a piece alongside a longer one (the other track of a double line) adds nothing
            idx = NearIdx(np.concatenate([out] + rest), 0.002)
            if (idx.near(Q[::max(1, len(Q) // 50)])[1] < 150).mean() < 0.6: rest.append(Q)
        jn = []              # the path's segments that join two pieces
        while rest:
            d, j, end, rev = min((metres(*(out[0] if end == 0 else out[-1]), *(Q[-1] if end == 0 else Q[0])), j, end, rev)
                                 for j, P in enumerate(rest) for end in (0, 1) for rev, Q in ((0, P), (1, P[::-1])))
            Q = rest.pop(j); Q = Q[::-1] if rev else Q
            jn = [i + len(Q) for i in jn] + [len(Q) - 1] if end == 0 else jn + [len(out) - 1]
            out = np.concatenate([Q, out]) if end == 0 else np.concatenate([out, Q])
        k = math.cos(math.radians(float(out[:, 1].mean())))
        seglen = np.hypot(np.diff(out[:, 0]) * k, np.diff(out[:, 1])) * 111195
        n = np.maximum(np.ceil(seglen / 25).astype(np.int64), 1)
        idx = np.repeat(np.arange(len(seglen)), n); f = (np.arange(len(idx)) - np.repeat(np.cumsum(n) - n, n)) / np.repeat(n, n)
        self.P = np.concatenate([out[:-1][idx] + (out[1:][idx] - out[:-1][idx]) * f[:, None], out[-1:]])
        cum = np.concatenate([[0], np.cumsum(seglen)])
        self.T = np.concatenate([cum[:-1][idx] + seglen[idx] * f, cum[-1:]]); self.L = float(cum[-1])
        self.gaps = [(float(cum[i]), float(cum[i + 1])) for i in jn if seglen[i] > 1000]      # stretches no mapped track covers
        self.idx = NearIdx(self.P, 0.005)
    def locate(self, X):
        j, d = self.idx.near(X)
        return self.T[j], d
def track(ways):
    tr = Track(ways) if ways else None
    return tr if tr is not None and tr.ok else None
PASS2 = {}           # tracks of expresses without stops, kept for pass 2 (the others are not kept: they would take GBs)

# ---------------------------------------------------------------- names
def first(v): return (v or '').split(';')[0].strip()
ARROW = r'(?:<=>|<->|<>|=+\.?>|-+>|= >|–>|<=|<-|\s--\s|→|←|⟶|⇒|⇐|↔|⇔|⟷|⇄|⇆|⇋|⇌|↑|↓|⇅|↺|↻|＝＞|⇨|➔|\|\||>)'
DIRWORD = (r'(?:上り|下り|外回り|内回り|北向|南向|東向|西向|南下|北上|上行|下行|逆行|順行|往\S+|opposite|oppsite|reverse|inbound|outbound|outbond|northbound|southbound|eastbound|westbound|clockwise|'
           r'(?:north|south|east|west)[\s-]?bound|anti-?clockwise|counter-?clockwise|outer|inner|fast|slow|stopping|semi-?fast|express|local|rapid|return|Hinfahrt|Rückfahrt|'
           r'Richtung|aller|retour|ida|vuelta|прямое|обратное|прямий|зворотний|туда|обратно|[A-Z]{4}\b|[^()（）]*\s행)')
SERVICE_JA = r'(?:各駅停車|各停|各駅|普通|快速急行|快速特急|通勤特急|通勤急行|通勤快速|通勤準急|区間急行|区間準急|区間快速|準急|急行|快特|特急|快速)'
# words that make a whole name generic: a category, a product or "train" (the line is then named after its termini)
CATEGORY = (r'(?:(?:пригородн\w*|городск\w*|туристическ\w*|(?:высоко)?скоростн\w*|'
            r'грузопассажирск\w*)\s+)?(?:электропоезд|дизель-?(?:электро)?поезд|поезд|рельсобус|автомотриса|'
            r'электричка)(?:[\s-]+экспресс)?|электропоезд-экспресс|скор\w+ поезд|пассажирск\w+ поезд|'
            r'фирменн\w+ поезд|приміськ\w+ поїзд|поїзд|потяг|електричка|прыгарадн\w* (?:электра)?цягнік|'
            r'электрацягнік|цягнік|пригородный|пассажирский|скорый|train|trains|tren|treno|trem|trein|zug|tog|tåg|'
            r'juna|vlak|voz|влак|pociąg|vonat|vlaky|tren regional|regionale?|regional train|regionalzug|intercity|'
            r'inter-city|interregio|express|expreso|rapid|local|passenger|passenger train|mail|superfast|'
            r'superfast express|express train|mail express|memu|demu|emu|dmu|media distancia|larga distancia|'
            r'cercanías|rodalies|subway|metro|tram|tramway|light rail|monorail|funicular|service|stopping service|'
            r'regional express|regionalexpress|unknown|unbekannt|train service|railway|railroad|line|linie|linia|navette|shuttle|lanzadera|'
            r'ligne|linea|línea|línia|route|系統|号系統|号線|jr local train|列車|普通|快速|急行|特急|普通列車|火车|火車|列车|기차|열차|قطار|רכבת|'
            r'მატარებელი|գնացք|qatar|qatar\w*|خط|трамвай|трамвайн\w* маршрут|маршрут(?: трамвая)?|троллейбус|'
            r'монорельс|фуникул[её]р|фунікулер|tramvaj|tramvay|tranvía|tranvia|tramvia|straßenbahn|strassenbahn|'
            r'tramwaj|villamos|hatt[ıi]|yüksek hızlı (?:tren|demiryolu)|hızlı tren|bölgesel tren|yht|banliyö treni|'
            r'treni|track|track [ivx]+|relief line|branch line|chord line|loop line|bypass|nattåg|nachtzug|'
            r'night train|nightjet|sleeper|through coach|kurswagen|беспересадочный вагон')
_NO = r'\d{1,5}(?:[A-ZА-ЯЁa-zа-яё]{0,2}(?:\([\dA-ZА-ЯЁa-zа-яё]{1,2}\))?[A-ZА-ЯЁa-zа-яё]?)'        # 747А, 099А(С), 013(4)Ж
TRAIN_NO = r'(?:№\s*)?' + _NO + r'(?:\s*[/,-]\s*' + _NO + r')*(?:\s*(?:UP|DN|Up|Dn|up|dn|次|號|号|列車|호|열차))?'
def desc(n):
    """The route description of a name, arrows as dashes: "DLR: Bank → Lewisham" -> "Bank – Lewisham"."""
    parts = re.split(r'\s*[:：]\s*', n or '', 1)
    n = parts[1] if len(parts) > 1 else parts[0] if re.search(ARROW + r'|\s-\s|_', parts[0]) else ''
    n = re.sub(r'\s*\((?:[^()]*(?:via|über|par|per|por|через)[^()]*|[^()]*' + DIRWORD + r'[^()]*)\)', '', n, flags=re.I)
    return re.sub(r'\s+', ' ', re.sub(r'\s*' + ARROW + r'\s*|\s+[-–—]\s+|_', ' – ', n)).strip(' –')
def clean_name(n):
    """Line name without the route description: "東京メトロ銀座線 : 浅草→渋谷" -> "東京メトロ銀座線",
    "Western Line (fast): Churchgate => Virar" -> "Western Line", "Train 11021 Chalukya Express: …" -> "Chalukya Express",
    "London Liverpool Street => Clacton-on-Sea" -> '' (only a description), "Transilien N (DAPO)" -> "Transilien N"."""
    n = re.sub(r'\s+', ' ', first(n) if ';' in (n or '') and not re.search(ARROW, n or '') else (n or '')).strip()
    n = re.sub(r'\s*_\s*', ': ', n.replace('（', '(').replace('）', ')'))
    n = re.sub(r'\s*' + ARROW + r'\s*$', '', n)
    m = re.match(r'FUN \S+ \((.+)\)$', n) or re.match(r'((?:' + CATEGORY + r')\s*(?:№|No\.?|Nr\.?|#)?\s*\w{1,4})(?:\s+[-–]\s+\S.*\s[-–]\s|\.\s+\S|\s+[^-–\s][^-–]*\s[-–]\s)', n, re.I) or \
        re.match(r'((?:' + CATEGORY + r'))\.\s+\S', n, re.I)
    if m: return m.group(1)
    parts = re.split(r'\s*[:：]\s*', n, 1)
    if re.fullmatch(r'(?:Train|Zug|Treno|Tren|Поезд)?\s*' + TRAIN_NO, parts[0]) and len(parts) > 1 and not re.search(ARROW, parts[1]):
        return parts[1]      # "Train 20991: Ajmer Daund Superfast Special"
    if len(parts[0]) >= 1 and (len(parts[0]) >= 2 or len(parts) == 1 or re.match(r'\w', parts[0])): n = parts[0]
    n = re.sub(r'(?i)\s*\((?:[^()]*\b(?:am|pm|rush|daytime|weekdays?|weekends?|nights?|evenings?|peak|off-peak|only|except|'
               r'mon|tue|wed|thu|fri|sat|sun|sundays?|holidays?)\b[^()]*)\)', '', n)
    n = re.sub(r'^[A-Z]{2,6}\s+[-–]\s+(?=[^-–]{1,14}$)', '', n)      # "NYCS - G Train"
    n = re.sub(r'\s*\((?:[^()]|\([^()]*\))*' + ARROW + r'(?:[^()]|\([^()]*\))*\)', '', n)
    n = re.sub(r'\s*\(\s*' + DIRWORD + r'[^()]*\)', '', n, flags=re.I)
    n = re.sub(r'\s*\((?:[A-Z]{4}|rapide|semi-direct|direct|omnibus|кольцев\w*|circular|loop|Mon-\w+[^()]*|daytime|weekdays?|weekends?|early am|late pm)\)', '', n, flags=re.I)
    n = re.sub(r'\s*\(?(?:上り|下り|外回り|内回り|北向|南向|南下|北上|上行|下行|逆行|順行)\)?$', '', n)
    n = re.sub(r'\s+(?:North|South|East|West)(?:bound)?(?=\s*\(|$)(?:\s*\([^()]*\))?$|\s+(?:Northbound|Southbound|Eastbound|Westbound)\b', '', n)
    if re.search(ARROW, n): return ''
    n = re.sub(r'^(?:Train|Zug|Treno|Tren|Trein|Comboio|Pociąg|Vlak|Vonat|Поезд)\s+(?=' + TRAIN_NO + r'(?:\s|$)|[A-Z]{1,4} ?\d)|^Train\s+(?=[A-Z])', '', n)
    n = re.sub(r'^\d{5}(?:/\d+)?\s+(?=\D)', '', n); n = re.sub(r'(?<=\D)\s+\d{5}(?:/\d+)?$', '', n)
    n = n.split(';')[0]
    m = re.fullmatch(r'(.*?)\s*[«"„“]([^»"“”]{3,})[»"“”]\s*(?:' + TRAIN_NO + r')?\s*', n)
    if m and generic(m.group(1)): n = m.group(2)                   # a named train: 'Скорый поезд 001Э/002Э «Россия»' -> 'Россия'
    n = re.sub(r'^(?:KBS|Kursbuchstrecke)\s*\d+\s*', '', n)
    n = re.sub(r'\s+and$|\s*/\d+$', '', n)
    m = re.match(r'(.{2,}?)\s*' + SERVICE_JA + r'$', n)
    if m and not re.search(r'[(（]', n): n = m.group(1)
    return n.strip(' -–_;')
PRODUCT_NAME = re.compile(r'(?:TGV(?: InOui| Lyria)?|InOui|Ouigo(?: España)?|Lyria|ICE|ICE Sprinter|IC|ICN|EC|EN|RJX?|railjet|Nightjet|'
                          r'Frecciarossa|Frecciargento|Frecciabianca|Italo|AVE|Avlo|Alvia|Avant|Iryo|Euromed|Intercity(?: direct)?|InterCity|'
                          r'EuroCity|EuroNight|Eurostar|Thalys|Sprinter|KTX(?:-산천|-이음)?|SRT|ITX(?:-새마을|-청춘|-마음)?|무궁화호|새마을호|'
                          r'Mugunghwa(?:-ho)?|Saemaeul(?:-ho)?|Intercités|TER|Regio|REX|Alfa Pendular|Pendolino|Sapsan|Сапсан|Ласточка|'
                          r'Lastochka|YHT|Allegro|Snabbtåg|X2000|Flytoget|Aeroexpress|Аэроэкспресс|Vande Bharat(?: Express)?|Rajdhani(?: Express)?|'
                          r'Shatabdi(?: Express)?|Duronto(?: Express)?|自強號?|莒光號?|區間車|區間快車?|普悠瑪號?|太魯閣號?|Tzu-chiang|Chu-kuang)', re.I)
def strip_no(n): return re.sub(r'\s*(?:No\.?|Nr\.?|№|#)?\s*' + TRAIN_NO + r'$', '', n).strip(' -–:')
OPKEYS = ('operator', 'operator:en', 'network', 'network:en', 'brand', 'operator:short', 'network:short')
_broad, OPLIKE = [], set()
def broad():
    """Operator / network / brand values that several lines carry (an operator's name, not a line's)."""
    if not _broad:
        acc = defaultdict(set)
        for r in RELS.values():
            t = r['tags']
            if t.get('type') not in ('route', 'route_master'): continue
            b = re.sub(r'\W', '', (t.get('ref') or t.get('name') or '').lower())[:10]
            for k in OPKEYS:
                for v in (t.get(k) or '').split(';'): acc[v.strip().lower()].add(b)
        _broad.append({v for v, x in acc.items() if len(x) >= 3 and v})
    return _broad[0]
def generic(n, ts=()):
    """A name that does not name a line: a category word, a train number, only codes, a product or an operator."""
    s = re.sub(r'\s+', ' ', (n or '').lower()).strip(' -–:')
    if not s: return True
    s = re.sub(r'\b(?:no\.?|nr\.?|n°|№|#)\s*', '', s)
    s = re.sub(r'(?<![a-zа-я])' + TRAIN_NO.replace('A-ZА-ЯЁ', 'a-zа-яё') + r'(?![a-zа-я])', ' ', s).strip()
    s = re.sub(r'\s+', ' ', s).strip(' -–:/,#')
    if not s or re.fullmatch(r'(?:' + CATEGORY + r')(?:\s+(?:' + CATEGORY + r'))*', s): return True
    if re.fullmatch(r'[a-z]{0,3}', s): return True                  # "R", "RE", "IC" + number
    toks = [x for x in re.split(r'[\s/,;+]+', (n or '').strip()) if x]
    code = [x for x in toks if not re.fullmatch(CATEGORY, x, re.I)]
    if toks and all(re.fullmatch(r'(?:[A-Za-z]{1,5}[-\s]?)?\d{0,5}[A-Za-z]?\+?', x) for x in code) and \
            (re.search(r'\d', n or '') or all(len(x) <= 3 and x.isupper() for x in code)): return True    # "RE / TER K59", "GR E", "G Train"
    if PRODUCT_NAME.fullmatch(strip_no(n or '')): return True     # a product: "TGV InOui 801A", "Intercity", "Sprinter"
    ops = {first(t.get(k)).lower() for t in ts for k in OPKEYS if t.get(k)} & (OPLIKE or broad())
    if re.match(r'(?:rete ferroviaria|réseau ferré|red ferroviaria|rail network)\b', s): return True     # a network ("Rete ferroviaria AV d'Italia")
    parts = re.split(r'\s*[-/&+]\s*', strip_no(n or '').lower())
    if len(parts) >= 2 and all(p in (OPLIKE or broad()) for p in parts): return True     # operators only: "Renfe-SNCF"
    return (n or '').lower() in ops or s in ops or strip_no(n or '').lower() in ops
def base_key(n):
    """Name for grouping; a bare route ("Waterloo - Guildford via Epsom") as its unordered ends."""
    n = clean_name(n); parts = re.split(r'\s*[-–]\s*', re.sub(r'\s+via\s+.*$', '', n)) if not re.search(r'\w-\w', n) else re.split(r'\s+[-–]\s+', n)
    if len(parts) > 1: n = '-'.join(sorted(re.sub(r'(?i)(?:\s+(?:' + CATEGORY + r'))+$', '', p) for p in parts))    # "Konya - Ankara YHT Hattı"
    return re.sub(r'[\s\-–·・•()（）\[\]"\'.,]', '', n).lower()
def good_ref(r, name=''):
    """A short line code; not a long or descriptive ref, nor a copy of a non-Latin name ("JR水戸線"), nor a train number."""
    r = first(r)
    m = re.match(r'(\d\w{0,2}|[A-Z]\d{0,2})\s+\S', r)
    if len(r) > 12 and m: r = m.group(1)      # "1 Холодногірсько-Заводська" -> "1"
    if len(r) > 12 and not (len(r) <= 20 and r.isascii() and r.lower() in clean_name(name).lower()): return ''    # "Waterloo & City",
                                                                                            # "Empire Service" of "Amtrak Empire Service"
    if not r or '(' in r or re.search(r'[\u3100-\u312f]', r) or re.search(ARROW + r'|\w\s*[–—]\s*\w', r) or (r == clean_name(name) and not r.isascii()): return ''
    if re.fullmatch(r'(?:[A-Za-zА-Яа-я]{1,5}\s*)?\d{3,6}[A-Za-zА-Яа-я]?(?:\s*[/,]\s*\d{1,6}[A-Za-zА-Яа-я]?)*', r): return ''   # train numbers
    if re.fullmatch(r'\d[Xx]{2}', r) or re.fullmatch(CATEGORY, r, re.I) or PRODUCT_NAME.fullmatch(r): return ''     # Caltrain 1XX, "MEMU", "AVE"
    return r
STN_WORDS = r'(?i)(?:\s*[,(-]\s*|\s+)(?:railway|railroad|train|rail|metro|mrt|lrt|subway|monorail|tram|light rail)\s+station\)?$|\s+Sta\.?$|-eki$'
PLATFORM = (r'(?i)\s*[-–,(.\[]?\s*\b(?:v[íi]a|and[ée]n|track|platform|plataforma|gleis|gl\.|voie|quai|binario|bin\.|peron|tor|kolej|'
            r'spoor|bahnsteig|perron|plattform|spår)\s*\d+[a-z]?(?:\s*(?:[-–/+&,]|and|und|et|y|i)\s*\d+[a-z]?)*\b\)?.*$|'
            r'\s*[-–,(]?\s*\b(?:voie|quai|track|platform|gleis|binario)\s+[A-Z]\d{0,2}\b\)?.*$|\s*\d+番線.*$|\s*站台$')      # "Tours - Voie A1"
# a platform or side named with its station ("草津駅3番のりば", "修学院駅出町柳方面のりば", "Theodor-Heuss-Platz (Steig B)", Galați's
# "Flora stop (=> Stadionul Oțelul)"), a station word after the name in Urdu and Bengali
BERTH = re.compile(r'(?<=.)駅[^駅]*(?:のりば|乗り場|乗場|番ホーム|番線|\d号線)$|(?<=.)駅[\s　]*[\d０-９]{1,2}$|[\s　]*[\d０-９A-ZＡ-Ｚ]+\s*(?:番のりば|番乗り場|番ホーム|のりば)$|'
                   r'(?i:\s*[,(]?\s*\b(?:steig|bstg\.?|bussteig|bahnsteig|gleis)\s+[a-z0-9]{1,2}(?:\s*[/+-]\s*[a-z0-9]{1,2})?\)?$)|'
                   r'\s+stop\s*\(=>.*$|\s*(?:ریلوے|ریلوئے)\s*اسٹیشن$|\s*(?:রেলওয়ে|রেল)\s*স্টেশন$|(?i:\s*[-–,]?\s*(?:north|south|east|west|main)\s+(?:entry|entrance)$)')
NO_NAME = re.compile(r'[\W\d_]+|[A-Za-zＡ-Ｚａ-ｚ]|(?i:railway station|station|stop|halt|tram stop|platform|bus stop)|[^駅]*(?:のりば|乗り場|乗場)|\d{1,2}[A-Za-z]')     # a number ("2a"), a sign, a
                                                    # letter or a word for a stop: no name ("２１" on a stop of Sakuranamiki)
PLATFORM_ONLY = re.compile(r'(?i)(?:v[íi]a|and[ée]n|track|platform|plataforma|gleis|voie|quai|binario|peron|tor|spoor|bahnsteig|perron|spår)'
                           r'(?:(?:\s*\d{1,3}[A-Z]?|\s+[\dA-Z]{1,3})(?:\s*(?:bis|ter))?)?')     # (not Torgau, Andenne, Viana, Tornio) a stop named only after its platform ("Voie B", "Voie 2 bis"): snapped by distance
def stn_name(t):
    """Station name without platform / track / pole numbers, codes and station words: "Central, Platform 9" -> "Central",
    "Atocha - Vía 3" -> "Atocha", "Stop 3: Lincoln Square" -> "Lincoln Square", "ایستگاه راه آهن تهران" -> "تهران"."""
    n = re.sub(r'\s+', ' ', first(t.get('name')) or '').strip()
    if not n: return ''
    if ABJAD.search(n) or TIFINAGH.search(n):     # "Alger ⴷⵣⴰⵢⴻⵔ الجزائر": the Latin part if there is one
        lat = re.findall(r"[A-Za-zÀ-ɏ][A-Za-zÀ-ɏ0-9' .\-]*[A-Za-zÀ-ɏ0-9]", n)
        if lat and len(max(lat, key=len)) >= 3: n = max(lat, key=len)
        else: n = re.sub(r'[ⴰ-⵿]+', '', n).strip(' -/')
    n = re.sub(r'^(?:ایستگاه(?:\s*(?:راه\s*آهن|مترو|قطار))?|محطة(?:\s*(?:قطار|القطار|مترو|سكة الحديد))?|توقفگاه|ریلوے اسٹیشن|'
               r'ស្ថានីយ៍(?:រថភ្លើង)?|гара|станция|станція|залізнична станція|ж\.?\s?д\.? станция|Estaci[óo]n(?= (?!de\b|del\b|Central$)[A-Z]))\s+', '', n)
    n = re.sub(r'^(?:قطار [^-–]+?|[^-–]*High[ -]Speed Rail\w*)\s*[-–]\s*', '', n)      # "Haramain High Speed Railway - Makkah"
    n = re.sub(r'^(?:Stop|Halt|Arrêt|Haltestelle)\s+[A-Z]?\d+[A-Za-z]?\s*[:.-]\s*|^Tranvía\s*-\s*Nº\s*\d+\s*-\s*|^[A-Z]{1,3}\d{1,3}[A-Z]?\s+(?=\S{3})', '', n)
    n = re.sub(BERTH, '', n) or n
    n = re.sub(PLATFORM, '', re.sub(r'(?i)^(?:platform|plataforma|gleis|voie|binario|peron|quai)\s*\d+[a-z]?\s*[,:-]\s*', '', n))
    n = re.sub(r'(?i)\s*\((?:KTM|ERL|LRT|MRT|BRT|Monorail|KG|KA\d+|north|south|east|west)(?:bound)?\)|\s+(?:Arrival|Departure|Arrivals|Departures)$|'
               r'\s*\((?:Arrival|Departure|(?:north|south|east|west)bound)\)|\s*[-–]\s*[^-–]*(?:Clockwise|Loop)[^-–]*$|\s*\((?:unfinished|closed)\)|\s*\([^()]*\blines?\)$|\s*\[[^\]]*\]|'
               r'\s*\((?:tief\w*|Tiefgleise|oben|unten|S-Bahn|U-Bahn|Fernbahn|RER|Métro|Metro|Cercanías|Rodalies|Terminal \d+)\)', '', n)
    if len(n) >= 3 and (n.endswith('駅') and not n.endswith('の駅') or n.endswith('역') or (n.endswith('站') and not n.endswith('車站') and not n.endswith('车站'))): n = n[:-1]
    n = re.sub(STN_WORDS, '', n).strip(' ,-–')
    return n or first(t.get('name'))
def skey(n): return re.sub(r'[\W_]+', '', plain(n.lower()).replace('&', 'and').replace('ʼ', "'").replace('’', "'"))   # "Hayes & Harlington" = "Hayes and Harlington"
GENERIC_STN = {'station', 'stn', 'sta', 'railway', 'rail', 'train', 'gare', 'bahnhof', 'bf', 'bhf', 'estacion', 'estación', 'estação',
               'estacao', 'stazione', 'stacja', 'dworzec', 'pkp', 'sncf', 'international', 'intl', 'de', 'la', 'le', 'del', 'di', 'do', 'da',
               'cercanías', 'cercanias', 'rodalies', 'sbahn', 's-bahn', 'ubahn', 'u-bahn', 'metro', 'subway', 'tram', 'tramway', 'mrt', 'lrt',
               'ktm', 'erl', 'dlr', 'rer', 'tube', 'underground', 'overground', 'vokzal', 'вокзал', 'станция', 'ст', 'жд', 'гара'}
CENTRAL = {'c', 'h', 's', 'central', 'centraal', 'centrale', 'centralstation', 'centralen', 'sentralstasjon', 'sentral', 'hovedbanegård',
           'hovedbanegaard', 'hovedstasjon', 'hbf', 'hauptbahnhof', 'hb', 'hlavní', 'glavny', 'glavnyi', 'главный', 'central station'}
PNAME = defaultdict(set)          # 1° cell -> skeys of place names (for city prefixes of station names)
for lon, lat, kind, name, en, pop in PLACES.values():
    for x in (name, en):
        if x: PNAME[(math.floor(lon), math.floor(lat))].add(skey(re.sub(r'(?:市|区|區|町|村)$', '', x)))
STREETW = re.compile(r'avenue|ave|av|street|road|rd|boulevard|blvd|drive|lane|parade|terrace|crescent|highway|parkway|pike|turnpike')
def mkey(name, lon, lat):
    """Name for matching stations: no city prefix, generic words, dots; central-station words as one:
    "London St. Pancras International" = "St Pancras", "Uppsala C" = "Uppsala central", "Praha hlavní nádraží" = "Hlavní nádraží"."""
    ws = [w for w in re.split(r'[\s\-–/,()]+', plain(name.lower()).replace('.', ' ').replace("'", '')) if w]
    near = set().union(*(PNAME.get((math.floor(lon) + i, math.floor(lat) + j), ()) for i in (-1, 0, 1) for j in (-1, 0, 1)))
    for k in (3, 2, 1):
        # (a street named after a town is no city prefix: Philadelphia's Baltimore Avenue & 42nd Street and Chester Avenue & 42nd Street)
        if len(ws) > k and not STREETW.fullmatch(ws[k]) and (skey(''.join(ws[:k])) in near or k == 1 and ws[0].endswith('s') and skey(ws[0][:-1]) in near): ws = ws[k:]; break
    ws = ['central' if w in CENTRAL else w for w in ws if w not in GENERIC_STN] or ws
    return ' '.join(ws)
def related(a, b):
    """Two match keys name the same place: equal, or one is the other plus words ("st pancras" / "london st pancras")."""
    if a == b: return 2
    if min(len(a), len(b)) < 4: return 0
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return 1 if re.search(r'(?<![\w])' + re.escape(s) + r'(?![\w])', l) else 0

CSS = dict(zip(('black silver gray grey white maroon red purple fuchsia magenta green lime olive yellow navy blue teal aqua cyan orange '
                'darkgreen darkblue darkred darkorange darkviolet lightblue lightgreen skyblue gold pink brown violet indigo turquoise '
                'crimson salmon coral tomato orchid khaki beige tan chocolate firebrick forestgreen seagreen royalblue steelblue '
                'dodgerblue deepskyblue midnightblue slateblue slategray darkgray lightgray deeppink hotpink plum limegreen '
                'yellowgreen olivedrab chartreuse springgreen mediumseagreen darkcyan cadetblue powderblue mediumpurple '
                'rebeccapurple darkmagenta mediumvioletred orangered goldenrod darkgoldenrod sienna peru saddlebrown lavender').split(),
               ('000000 C0C0C0 808080 808080 FFFFFF 800000 FF0000 800080 FF00FF FF00FF 008000 00FF00 808000 FFFF00 000080 0000FF 008080 '
                '00FFFF 00FFFF FFA500 006400 00008B 8B0000 FF8C00 9400D3 ADD8E6 90EE90 87CEEB FFD700 FFC0CB A52A2A EE82EE 4B0082 40E0D0 '
                'DC143C FA8072 FF7F50 FF6347 DA70D6 F0E68C F5F5DC D2B48C D2691E B22222 228B22 2E8B57 4169E1 4682B4 1E90FF 00BFFF 191970 '
                '6A5ACD 708090 A9A9A9 D3D3D3 FF1493 FF69B4 DDA0DD 32CD32 9ACD32 6B8E23 7FFF00 00FF7F 3CB371 008B8B 5F9EA0 B0E0E6 9370DB '
                '663399 8B008B C71585 FF4500 DAA520 B8860B A0522D CD853F 8B4513 E6E6FA').split()))
def colour(c):
    c = first(c).lower().replace(' ', '')
    c = CSS.get(c, c).lower()
    m = re.fullmatch(r'#?([0-9a-f]{6}|[0-9a-f]{3})', c)
    if not m: return ''
    h = m.group(1) if len(m.group(1)) == 6 else ''.join(x * 2 for x in m.group(1))
    return '' if min(int(h[i:i + 2], 16) for i in (0, 2, 4)) >= 0xF0 else '#' + h.upper()   # white would not show

# ---------------------------------------------------------------- operators
# not operators: fare associations and zones, national / generic networks, infrastructure managers, service groupings
NOT_OP = re.compile(r'verbund|tarif|\b(?:VOR|VBB|VRR|VRS|VRN|KVV|RMV|HVV|MVV|VVS|VGN|VMS|VVO|MDV|ZVV|OÖVV|VVT|SVV|NVV|AVV|VBN|GVH|NAH\.SH|'
                    r'VMT|VPE|VRT|VGF|VBL|TNW|OVV|Libero|Mobilis|Onde Verte|A-Welle|Ostwind|Passepartout|TransReno|Tarifverbund|Unireso|'
                    r'Frimobil|Arcobaleno|Engadin Mobil|ch-integral|CH-VS|Z-Pass|Takst|NRW-Tarif)\b|^national|^regional|'
                    r'network rail|trafikverket|bane nor|infrabel|prorail|sncf réseau|rfi\b|adif\b|db netz|infraestruturas|'
                    r'unknown|unbekannt|hoofdrailnet|national rail|area$|エリア|地区|ネットワーク|系統|線系|作戦|近郊区間|'
                    r'^[A-Z]{2}[:\-_]|rail network|railway network|nahverkehr|verkehrsgemeinschaft|^\w{1,2}$|^(?:'
                    r'national rail|regional|express|superfast|superfast express|long_distance|commuter|local|high_speed|international|'
                    r'ir|jr|passenger|memu|demu|emu|dmu|mail|rajdhani express|duronto express|shatabdi express|vande bharat express|'
                    r'double decker express|daily express|garib rath|jan shatabdi|humsafar express|sampark kranti|antyodaya express|'
                    r'train|tren|trains)$', re.I)
OPNAME = defaultdict(Counter)    # operator / network wikidata id -> names seen (one display name per company)
NAME2Q = defaultdict(Counter)    # and the other way round, for relations that give only the name
for r in RELS.values():
    t = r['tags']
    for k in ('operator', 'network', 'brand'):
        q = first(t.get(k + ':wikidata'))
        if re.fullmatch(r'Q\d+', q) and t.get(k):
            for v in {first(t.get(k)), first(t.get(k + ':en'))} - {''}:
                OPNAME[q][v] += 1; NAME2Q[v][q] += 1
def op_display(v, q):
    q = q or (NAME2Q[v].most_common(1)[0][0] if v in NAME2Q else '')
    if q in OPNAME:
        names = OPNAME[q].most_common()
        return next((n for n, c in names if latin(n) and not NOT_OP.search(n)), names[0][0]), q
    return v, q
def operator_of(ts, urban):
    """Display name and logo key: for trains the operator (operator:en, else operator; else brand, else network),
    for urban lines the network brand, else the operator; fare associations and service groupings skipped; the logo
    from the same tag set's wikidata id; one name per company (its most common Latin spelling)."""
    keys = ('network', 'brand', 'operator') if urban else ('operator', 'brand', 'network')
    for key in keys:
        cnt = Counter()
        for t in ts:
            v = first(t.get(key + ':en')) if latin(first(t.get(key + ':en'))) else first(t.get(key))
            if v and not NOT_OP.search(v) and not (LINE_REL.search(v) and key != 'operator') and \
                    v.lower() not in {first(t.get('name')).lower(), clean_name(t.get('name')).lower()}:      # "Great Western Railway" operates
                cnt[(v, first(t.get(key + ':wikidata')) if re.fullmatch(r'Q\d+', first(t.get(key + ':wikidata'))) else '')] += 1
        if cnt:
            (v, q), _ = max(cnt.items(), key=lambda kv: (kv[1], bool(kv[0][1])))
            if not q: q = next((q for (v2, q) in cnt if v2 == v and q), '')
            v, q = op_display(v, q)
            return v, ('wd:' + q if q else '')
    return '', ''
def families(ts):
    """Normalised network / operator / brand values and their wikidata ids (also the id a value carries elsewhere) of the
    tag sets, fare associations and zones left out: two lines are of one operator when these intersect."""
    out = set()
    for t in ts:
        for k in ('network', 'operator', 'brand', 'network:en', 'operator:en', 'operator:short', 'network:short'):
            base = k.split(':')[0]
            for v in (t.get(k) or '').split(';'):
                v = v.strip()
                if len(v) < 2 or NOT_OP.search(v): continue
                out.add(re.sub(r'\W+', '', plain(v.lower())))
                if v in NAME2Q: out.add(NAME2Q[v].most_common(1)[0][0])
            if k == base and not NOT_OP.search(t.get(base) or ''):
                out.update(q.strip() for q in (t.get(base + ':wikidata') or '').split(';') if re.fullmatch(r'Q\d+', q.strip()))
    return out

# ---------------------------------------------------------------- stations and stops
DEAD_NAME = re.compile(r'(?i)\((?:former|old|ex-?|historical?) (?:railway )?station\)|폐지|폐역|廃止|廃駅|建設中|工事中|under construction|unfinished|\(closed\)|\bdisused\b|abandoned|\bproposed\b|'
                       r'planned|projected|en construcción|en construction|proyectado|\(u/?c\)|строящ|\bпроект\b|\bпроектир')
YARD = re.compile(r'(?i)rack point|triaj|\bdepou?\b|d[ée]p[ôo]t\b|^مخزن|депо|разпредел|razpr|\bРП\b|\bPost \d|teretna|товарн|сортировоч|Tovarn|Sortirov|Werkstatt|'
                  r'\byard\b|goods|marchandise|triage|rangierbahnhof|güterbahnhof|gbf\b|freight|marshalling|\bloop\b|siding|'
                  r'Betriebshof|Autoverladung|Autozug|motorail|car terminal|khadan|colliery|貨物|货运|화물|信号場|信号所|定点|'
                  r'Signal(?:ling)? Station|Signal box|Teiten|Blockstelle|Abzweigstelle|Überleitstelle|Betriebsbahnhof')
SIGNAL = re.compile(r'信号|定点|(?i:signal|teiten|blockstelle|abzweigstelle|überleitstelle|autoverladung|autozug|motorail)')
def yard(t): return bool(YARD.search(t.get('name') or '')) and not t.get('_served')
def dead(t):
    return t.get('railway') in ('proposed', 'construction', 'abandoned', 'disused', 'razed') or bool(DEAD_NAME.search(t.get('name') or ''))
def stationish(t):
    return (t.get('railway') in ('station', 'halt', 'tram_stop') or t.get('public_transport') == 'station') and not dead(t)
def stoplike(t):
    return t.get('railway') in ('station', 'halt', 'stop', 'tram_stop', 'platform') or t.get('public_transport') in ('station', 'stop_position', 'platform')
def mode_ok(t, mode):
    st = t.get('station')
    if mode == 'train': return t.get('railway') in ('station', 'halt') and st in (None, 'train') and not is_urban_station(t) or t.get('train') == 'yes'
    if mode == 'tram': return t.get('railway') == 'tram_stop' or t.get('tram') == 'yes' or st == 'tram'
    if mode in ('funicular', 'light_rail', 'monorail', 'subway') and (st in ('funicular', 'light_rail', 'monorail', 'subway') or t.get(mode) == 'yes'):
        return st == mode or t.get(mode) == 'yes' or mode in ('funicular', 'monorail') or st in ('funicular', 'monorail')
    return st == mode or t.get(mode) == 'yes'
def is_urban_station(t):
    return t.get('station') in ('subway', 'light_rail', 'monorail', 'tram', 'funicular') or t.get('railway') == 'tram_stop' or \
        (any(t.get(k) == 'yes' for k in ('subway', 'light_rail', 'monorail', 'tram', 'funicular')) and t.get('train') != 'yes')
def active(t):
    """A passenger station still in use (for stations taken from the track, where nothing else says trains stop there)."""
    return not (t.get('disused') or t.get('abandoned') or t.get('historic') or t.get('railway:historic') or dead(t) or
                t.get('station') in ('freight', 'yard') or t.get('usage') in ('freight', 'industrial') or yard(t) or
                t.get('railway:traffic_mode') == 'freight' or t.get('passenger') == 'no' or t.get('train') == 'no')
# stations an audit checked (ref/nodes.json, tools/audit/closed.py): "drop" {node: why}: no train stops there (closed halts, yards,
# stations not open yet), back by itself once a timetable serves it; "set" {node: tags}: names mapped wrong, two spellings of one station
_nj = os.path.join(os.path.dirname(__file__), 'ref', 'nodes.json')
_nj = json.load(open(_nj)) if os.path.exists(_nj) else {}
for n, tags in _nj.get('set', {}).items():
    if (n := int(n)) in NODES: NODES[n] = (NODES[n][0], NODES[n][1], {k: v for k, v in (NODES[n][2] | tags).items() if v})
GONE, _back = {}, []
for n, why in _nj.get('drop', {}).items():
    if TOURIST and n in _tour['nodes'] or (n := int(n)) not in NODES: continue
    if not why.startswith('!') and any(n in v for v in CONF.values()): _back.append((n, why)); continue      # '!': the node is wrong, whoever stops nearby
    GONE[n] = NODES.pop(n)
    for v in CONF.values(): v.discard(n)
log('stations an audit took off', len(GONE), '| served again, so kept:', _back[:40])
for n in set().union(*CONF.values()) if CONF else ():      # a depot or yard with a halt that timetables serve (Betriebsbahnhof Rummelsburg)
    if n in NODES and YARD.search(NODES[n][2].get('name') or ''): NODES[n] = (*NODES[n][:2], NODES[n][2] | {'_served': '1'})
SGRID = Grid(((n, lon, lat) for n, (lon, lat, t) in NODES.items() if stationish(t) and t.get('name')), 0.003)
STOPGRID = Grid(((n, lon, lat) for n, (lon, lat, t) in NODES.items() if stoplike(t) and not stationish(t) and t.get('name') and
                 t.get('railway') in ('stop', 'halt') and not dead(t) and not PLATFORM_ONLY.fullmatch(stn_name(t))), 0.003)   # named stop
                                                                                            # positions (Tren Maya has no stations), not "Voie 1"
_sn, _mk = {}, {}
def sname(n):
    if n not in _sn: _sn[n] = stn_name(NODES[n][2])
    return _sn[n]
def smkey(n):
    if n not in _mk: _mk[n] = mkey(sname(n), *NODES[n][:2]) if sname(n) else ''
    return _mk[n]
def prio(t): return 3 if t.get('railway') == 'station' else 2 if t.get('railway') in ('halt', 'tram_stop') or t.get('public_transport') == 'station' else 1
BERTH_NAME = re.compile(r'[A-ZА-Я]\d{1,2}|(?i:(?:track|platform|gleis|voie|quai|platforms|tracks)\b.*|(?:direction|towards?|richtung) .+|платформа\s*№?\s*\d+|[\w ]+ line)')
def named(n): x = sname(n); return bool(x) and not NO_NAME.fullmatch(x) and not PLATFORM_ONLY.fullmatch(x) and not (BERTH_NAME.fullmatch(x) and prio(NODES[n][2]) < 2)
_snap = {}
def snap(nid, mode):
    """Stop member (stop_position / platform / station node) -> its station node: a station whose name matches (same,
    then same without city and station words, then one containing the other) within 400 m, same mode first; else a
    station of this mode within 100 m; else the stop itself if it is a named stop; an unnamed stop -> the nearest
    station of the mode within 300 m."""
    key = (nid, mode)
    if key in _snap: return _snap[key]
    out = None
    if nid in NODES and not dead(NODES[nid][2]):
        lon, lat, t = NODES[nid]; name = sname(nid) if not PLATFORM_ONLY.fullmatch(sname(nid)) else ''
        if name and (NO_NAME.fullmatch(name) or BERTH_NAME.fullmatch(name) and t.get('railway') not in ('station', 'halt')):
            if any(n != nid and named(n) and mode_ok(NODES[n][2], mode) and (d <= 100 or prio(NODES[n][2]) >= 2)
                   for d, n in SGRID.near(lon, lat, 300 if mode == 'train' and prio(t) < 2 else 100)): name = ''
            else:      # Sanpada: only its stop positions carry its name, its platform says "Harbour Line"
                out = next((n for d, n in STOPGRID.near(lon, lat, 150) if n != nid and named(n) and mode_ok(NODES[n][2], mode)), None)
        if out is not None: pass
        elif stationish(t) and name and mode_ok(t, mode): out = nid
        elif name:
            near = SGRID.near(lon, lat, 500); k, mk = skey(name), smkey(nid)
            for test in (lambda n: skey(sname(n)) == k, lambda n: smkey(n) == mk,     # a longer name only of this mode ("Central Grand Concourse")
                         lambda n: related(smkey(n), mk) and mode_ok(NODES[n][2], mode)):
                same = [(not mode_ok(NODES[n][2], mode), d, n) for d, n in near if test(n)]
                if same: out = min(same)[2]; break
            if out is not None and yard(NODES[out][2]) and (skey(sname(out)) != k or SIGNAL.search(name)): out = None      # (a stop so named is one: Potomac Yard, Union Depot)
            elif out is None:
                close = [n for d, n in near if d <= 100 and mode_ok(NODES[n][2], mode)]
                out = nid if stoplike(t) else (close[0] if close else None)
                if out == nid and close and not t.get('name'): out = close[0]
        else:
            near = [(d, n) for d, n in SGRID.near(lon, lat, 300) if n != nid and (named(n) or not sname(n))]
            close = [n for d, n in near if mode_ok(NODES[n][2], mode)] or [n for d, n in near if d <= 150]
            out = close[0] if close else None
    _snap[key] = out
    return out

# ---------------------------------------------------------------- which relations are passenger services
FREIGHT = re.compile(r'freight|güter|fret\b|goods|merci\b|mercanc|cargo|carga\b|industri|\bmines?\b|mining|colliery|coal|kohle|phosphate|'
                     r'\bore\b|iron ore|bauxite|manganese|export line|marchandise|\bport\b|harbou?r|hafen|quarry|steelworks|dienstbahn|'
                     r'werk?sbahn|industriebahn|anschlussbahn|raccordo|binario industriale|貨物|货运|専用線|탄광|광산|화물|товарн|грузов|'
                     r'Hudut|тарифна дільниця|дільниця \d|tronson|contruction|construction|u/c\b|project|Projesi|\(proje|Subdivision|'
                     r'intermodal train|\btupik|тупик', re.I)
FREIGHT_SVC = re.compile(r'freight|güter|\bfret\b|\bgoods\b|cargo|intermodal train|container train|貨物|货运|товарн|грузов', re.I)
FREIGHT_OP = re.compile(r'Ferromex|Ferrosur|KCSM|Kansas City Southern|CPKC|Canadian Pacific|Canadian National|\bCN\b|Union Pacific|\bUP\b|'
                        r'BNSF|CSX|Norfolk Southern|Genesee|Trenes Argentinos Cargas|Belgrano Cargas|Nuevo Central Argentino|\bNCA\b|'
                        r'Ferroexpreso|FEPASA|FCAB|Antofagasta|Rumo\b|\bVLI\b|MRS Log|Transnet Freight|Aurizon|Pacific National|'
                        r'Arc Infrastructure|Fortescue|Rio Tinto|BHP|COMILOG|\bCBG\b|Vale\b|Transnordestina|Freight', re.I)
LIFECYCLE = ('construction', 'proposed', 'disused', 'abandoned', 'razed', 'demolished', 'removed', 'planned')
def lifecycle(t):
    """Not open: a lifecycle tag or key prefix, a lifecycle word in the name, or an opening date still to come."""
    if t.get('state') in LIFECYCLE or t.get('railway') in LIFECYCLE or any(k.split(':')[0] in LIFECYCLE and k.split(':')[1:2] in ([], ['route'], ['type'],
            ['railway'], ['route_master']) for k in t) or \
            t.get('disused') == 'yes' or t.get('abandoned') == 'yes' or t.get('historic') or t.get('railway:historic'): return True
    # (a prefix on other keys is metadata, not the route's state: Zürich's S10 "disused:gtfs:route_id", Rome's Metromare "planned:name")
    if DEAD_NAME.search(' '.join(t.get(k, '') for k in ('name', 'name:en'))): return True
    for k in ('opening_date', 'start_date', 'planned:opening_date'):
        v = t.get(k) or ''
        m = re.fullmatch(r'(\d{1,2})[/.](\d{1,2})[/.](\d{4})', v)
        iso = f'{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}' if m else v[:10]
        if re.match(r'\d{4}', iso) and iso > DATE: return True
    m = re.search(r'\((?:18|19|20)\d\d\s*[-–]\s*((?:18|19|20)\d\d)\)', t.get('name') or '')      # "Trem Azul (1975-1997)"
    # closed: an end date before this year (Sangritana, 1973; this year's can be a diversion's, on Karlsruhe's tram 1)
    return bool(m and m.group(1) < DATE[:4] or re.match(r'\d{4}', t.get('end_date') or '') and t['end_date'][:4] < DATE[:4])
HERITAGE = re.compile(r'museum|musée|museo|muzeum|muzeal|muzeální|museu|музей|museibana|museispårväg|museumslinjen|heritage|vintage|veteran(?!s\b)|'
                      r'histori\w* (?:railway|tram\w*|trolley|train|line|bahn)|histórico|historique|historische|preservation|preserved|nostalg|носталг|'
                      r'parkeisenbahn|park ?railway|kolejka parkowa|parkowa|kleinbahn im|freizeitpark|walt disney world|disneyland railroad|disney parks|'
                      r'europa-park|legoland|linnanmäki|rasti-land|'
                      r'phantasialand|heide park|efteling|hansa-park|pairi daiza|tiergartenbahn|zoobahn|zoo railway|liliput|feldbahn|'
                      r'grubenbahn|mine railway|schaubergwerk|theme ?park|six flags|busch gardens|cedar point|seaworld|universal studios|'
                      r"dollywood|knott'?s|kings island|amusement|eisenbahnfreunde|förderverein|\be\.\s?v\.|stichting|preservation society|"
                      r'railway society|miłośników|amigos del|ferroclub|stoomtrein|stoomtram|museumstoom|dampfbahn|dampfzug|steam train|steam railway|'
                      r'à vapeur|tren de vapor|tourist train|tourist tram|rail tour|touristique|tren turístico|turystyczn|туристическ|туристичн|'
                      r'trenino verde|treno natura|trenoblu|scenic rail\w*|scenic valley|wine train|dinner train|draisine|детск\w* ж|\w?ДЖД\b|'
                      r'малая \w+ железная|ММЖД|дзіцяч|дитяч\w* залізн|gyermekvasút|dziecięc|dětská|kindereisenbahn|pioniereisenbahn|'
                      r"pioneer railway|children'?s railway|пещер|cave railway|aeromovel|agrowisata|taman mini|遊園|動物園(?!線)|五分車|skanzen|"
                      r'vasútmúzeum|forest railway|erdei vasút|ferrocarril minero|jungle jim|mandalay bay|aria express|'
                      r"fort edmonton|motat|capitol subway|architect of the capitol|alton towers|thorpe park|chessington world|gardaland|"
                      r"portaventura (?:world|park)|tivoli (?:gardens|friheden)|parc d.attractions?|attraktionspark|vergnügungspark|amusement park|luna ?park|"
                      r'dirksen|senate subway|disney resort line|ディズニーリゾートライン|(?<!アーバン)パークライン|トロッコ|財団|\ba\.?s\.?b\.?l\b|\bvzw\b|minièr', re.I)
AERIAL = re.compile(r'chairlift|chair lift|sesselbahn|sessellift|(?<!stand)seilbahn|gondola|gondel|téléphérique|teleférico|'
                    r'telecabina|ropeway|aerial tram|リフト|ロープウェイ|ゴンドラ|索道|케이블카|канатн', re.I)
AIRSIDE = re.compile(r'airside|skymetro|airport skytrain|concourse|plane train|gate ?link|track transit system|aerotrain|stansted airport transit|'
                     r'terminal \d+ apm|\bt\d apm|apm t\d|satellite|skyway|\bAGTS\b|underground (?:yellow|blue|green)|sea underground', re.I)   # known ones
TOURIST_OK = re.compile(r'glacier express|bernina|cremallera|zahnradbahn|zugspitz|wendelstein|schafberg|schneeberg|brocken|pilatus|rigi|'
                        r'嵯峨野観光|門司港レトロ|阿里山林業鐵路|kuranda|pikes peak|cog railway|'          # scenic, but real public railways
                        r'gornergrat|jungfrau|achensee|wengernalp|montenvers|núria|nuria|montserrat|sóller|soller|inselbahn|flåm|flam|'
                        r'ghan|indian pacific|overland|spirit of|tren a las nubes|expreso del sur|white pass|'
                        r'funicul|funicolare|standseilbahn|incline|harzer|brockenbahn|molli|fichtelberg|lößnitz|weißeritz|rhb', re.I)
PUBLIC_OK = re.compile(r'Walt Disney World Monorail|Epcot Monorail|Resort Monorail|Express Monorail|disney resort line|'
                       r'ディズニーリゾートライン|舞浜リゾートライン|'
                       # attractions people ride to get somewhere (not loop rides): New Athos cave railway, Disneyland's
                       # monorail to Downtown Disney, the Chimelong maglev, the Primm casino monorail
                       r'New Athos Cave Railway|Афон.*метро|Disneyland Monorail|长隆磁浮|Chimelong Maglev|Primm Valley Monorail', re.I)
def own_name(n):
    """A route's name without its route description, which names stops ("Метро Салтівська лінія: Історичний музей => …")."""
    parts = re.split(r'\s*[:：]\s*', n or '', 1)
    return (parts[0] if len(parts) > 1 or not re.search(ARROW, parts[0]) else '') + ' ' + clean_name(n)
def junk(t):
    """Not a public passenger line: freight, museum / heritage / park / children's railways, theme parks, airside people
    movers, aerial lifts, depot and event runs, through coaches. Freight, heritage and tourist words are matched in the
    route's own name, operator, network and brand (and its description when it is of no network: Karlsruhe's tram E
    notes "Einrücker abends"), not in the names of its stops; depot and airside words in the whole name."""
    txt = ' '.join([own_name(t.get('name')), own_name(t.get('name:en'))] + [t.get(k, '') for k in ('operator', 'network', 'brand', 'official_name')] +
                   ([t.get('description', '')] if not t.get('network') else []) + ([t['ref']] if len(t.get('ref', '')) > 12 else []))   # ref
                   # as a name: "Детская Восточно-Сибирская железная дорога"
    full = txt + ' ' + t.get('name', '') + ' ' + t.get('name:en', '')
    svc = {s.strip() for s in (t.get('service') or '').split(';')}
    if t.get('usage') == 'tourism' or t.get('tourism') == 'attraction': svc.add('tourism')
    if t.get('service') == 'car_shuttle' or t.get('passenger') == 'no' or t.get('railway:traffic_mode') == 'freight' or \
            t.get('usage') in ('freight', 'industrial', 'military') or FREIGHT_SVC.search(txt): return 'freight'
    if re.match(r'(?i)maintenance line', t.get('name', '')): return 'event / depot run'
    if PUBLIC_OK.search(full): return ''        # public transit run by a resort: free or fare-paying, no park admission
    if t.get('attraction') or t.get('leisure') == 'amusement_park' or 'admission' in (t.get('fee') or '').lower() or \
            t.get('access') in ('private', 'customers', 'no', 'permit') and not t.get('network'):
        return 'private'           # a ride, or a private line of no public network (Charleroi's métro is access=no, of TEC)
    if t.get('route') != 'funicular' and AERIAL.search(txt) and not re.search(r'funicul|standseil|incline', txt, re.I): return 'aerial lift'
    if AIRSIDE.search(full) or t.get('airside') == 'yes': return 'airside'
    if re.search(r'Betriebshof|Einsetz|Einrück|Aussetz|turnaround|uniquement.*match|Pre-Game|Post-Game|\bevents?\b|Sonderverkehr|'
                 r'Stammstrecke|Беспересадочн|Бесперасадачн|through coach|Kurswagen|depot run|excursion', full, re.I) or 'events' in svc: return 'event / depot run'
    if TOURIST_OK.search(txt): return ''
    if HERITAGE.search(txt) and not SUBURBAN.search(' '.join(t.get(k, '') for k in ('network', 'operator'))): return 'heritage'   # Metra Heritage Corridor
    if svc & {'tourism', 'touristic', 'tourist', 'heritage', 'museum', 'excursion'} and t.get('route') != 'funicular' and not (
            t.get('network') and first(t.get('network')) != first(t.get('operator')) or good_ref(t.get('ref'))): return 'tourist only'
    return ''
INFRA_NAME = re.compile(r'^KBS\b|^Kursbuchstrecke|^Ligne d[e\']|Bahnstrecke|^Linea .+ ?[-–] ?|^Línea .+ ?[-–] ?|železniční trať|trať \d|'
                        r'^Railway line|^Železniška proga|^Pruga|^Linia kolejowa|^Secția|^Magistrala|^Main line$|railway line$|'
                        r'Железопътна линия|Залізнична лінія|железнодорожная линия', re.I)
def is_infra(r):
    """A route=train relation that maps a railway line rather than a service (timetable route, line number)."""
    t = r['tags']
    return bool(INFRA_NAME.search(t.get('name', ''))) or not any(t.get(k) for k in ('network', 'ref', 'service', 'operator', 'from', 'to', 'brand')) \
        and not any(typ == 'n' for typ, _, _ in r['members'])
def route_ways(r): return [ref for typ, ref, role in r['members'] if typ == 'w' and ref in WAYS and not re.search(r'platform|stop|inactive', role)]
def open_share(r):
    """Share of the relation's track members that are open rail (construction / disused ways are not extracted)."""
    ws = [(ref in WAYS) for typ, ref, role in r['members'] if typ == 'w' and not re.search(r'platform|stop|inactive', role)]
    return (sum(ws) / len(ws)) if len(ws) >= 3 else 1.0
DEAD_ROLE = re.compile(r'(?:inactive|disused|closed|abandoned|proposed|planned|construction)', re.I)      # (Mashhad line 3's unopened half)
STOP_ROLE = re.compile(r'(?:^|[:_])(?:stop|platform)|^station$')
END_ROLE = re.compile(r'(?:station_)?(?:halt|start|end|finish|terminal|terminus|via|from|to|origin|destination|forward|backward)')     # other roles of stations
GUESSED = set()      # (route, station) snapped from an unnamed stop member: checked against the route's track
# operators of museum and excursion trains that publish timetables
MUSEUM_OP = re.compile(r'Brohltalbahn|\bDRF\b|DBK Historische|Wieslauf|BayernBahn|Kandertalbahn|Pre(?:ß|ss)nitztal|Öchsle|Härtsfeld|Kasbachtal|Museumseisenbahn|'
                       r'Museumsbahn|Museumsjernb|museij[aä]rnv|Muzeum|Museum|Heritage|Preservation|Lennakatten|Blonay|Vapeur|Dampf|Steam|(?i:historisch|nostalgi|touristique)')
def route_stops(rid, r, mode):
    out = []
    for typ, ref, role in r['members']:
        if typ != 'n' or ref not in NODES or DEAD_ROLE.match(role): continue
        t = NODES[ref][2]
        if STOP_ROLE.search(role) or (role == '' or END_ROLE.fullmatch(role)) and (stationish(t) or t.get('public_transport') == 'stop_position' or
                                                      t.get('railway') in ('stop', 'station', 'halt', 'tram_stop')):
            s = snap(ref, mode)
            if s is not None and (not t.get('name') or PLATFORM_ONLY.fullmatch(sname(ref))) and s != ref: GUESSED.add((rid, s))
            if s is not None and (not out or out[-1] != s): out.append(s)
    return out
def passenger(t): return t.get('type') == 'route' and t.get('route') in MODES and '直通' not in t.get('name', '')

SUBURBAN = re.compile(r'S-Bahn|\bRER\b|Transilien|Cercan[ií]as|Rodalies|Suburban|Suburbano|suburbain|Proastiakos|Προαστιακός|'
                      r'Commuter|Regional Rail|Pendelt[åa]g|Pendeltog|pendeln\b|S-tog|Overground|Elizabeth line|Merseyrail|\bMetra\b|Metro-North|'
                      r'Long Island Rail Road|\bLIRR\b|NJ ?Transit|\bMARC\b|Caltrain|Metrolink|Sounder|Tri-Rail|SunRail|GO Transit|'
                      r'\bexo\b|Trem Metropolitano|Metrotr[eé]n|Tren Urbano|CPTM|SuperVia|Commuterline|\bKRL\b|Metrorail|Sydney Trains|'
                      r'Metro Trains|Transperth|Citytrain|Adelaide Metro|Léman Express|Servizio ferroviario (?:suburbano|metropolitano)|'
                      r'Szybka Kolej Miejska|\bSKM\b|МЦД|Центральн\w+ диаметр|МЦК|Пригородн|электричк|Городск\w* (?:электро|дизель)поезд|'
                      r'Приміськ|Прыгарадн|Электрацягнік|РЭКС|\w*ППК\b|пригород|SEPTA|\bVRE\b|Virginia Railway Express|Trinity Railway Express|'
                      r'\bTRE\b|COASTER|FrontRunner|\bRTD\b|\bSMART\b|CTrail|Shore Line East|West Coast Express|UP Express|Rail Runner|'
                      r'TEXRail|A-train|WeGo Star|MBTA|Keolis Commuter|RRTS|RapidX|Namo Bharat|Komuter|KTM Komuter|\bFGC\b|'
                      r'Ferrocarrils de la Generalitat|Koleje Mazowieckie|Elron|Ferrovie Laziali|\bSKA\d|\bPKM\b|IZBAN|Marmaray|Banliyö|'
                      r'Gaziray|Başkentray|Circular Railway|SRT (?:Dark |Light )?Red|Métro Léger|Kolkata Suburban|Mumbai Suburban|'
                      r'Chennai Suburban|MMTS|Lähijuna|HSL\b|Esko|Lokaltog|Nærtrafik|Réseau Express|Aeroexpress|Аэроэкспресс|'
                      r'Airport Express|Arlanda Express|Flytoget|Heathrow Express|Gatwick Express|Light Rail Transit|\bLRT\b', re.I)
HSR = re.compile(r'InOui|Ouigo(?!\s*(?:Train )?Classique)|\bAvlo\b|\bIryo\b|Frecciarossa|Frecciargento|\bItalo\b|\.italo|Eurostar|Thalys|\bLyria\b|'
                 r'Shinkansen|新幹線|THSR|高鐵|高速鐵路|\bAcela\b|Yüksek Hızlı|Sapsan|Сапсан|\bAllegro\b|Haramain|Al Boraq|Al-Boraq|البراق|'
                 r'Fuxing|复兴号|復興號|和谐号|Hexie|Afrosiyob|Whoosh|고속철도', re.I)
HSR_CS = re.compile(r'(?<![a-zà-ÿ] )\bTGV\b|\bICE\b|\bAVE\b|\bKTX|\bYHT\b|\bAvant\b')

# ---------------------------------------------------------------- routes
EXPRESS = re.compile(r'express|expreso|exprés|expresso|ekspres|экспресс|експрес|特急|急行|快速|快特|ライナー|limited|tokkyu|\brapid\b|'
                     r'semi-?fast|TGV|InOui|Ouigo|Intercit|InterCit|Interregio|Sapsan|Сапсан|Ласточка|Frecci|\bItalo\b|\bAvlo\b|Alvia|Euromed|'
                     r'Talgo|\bIryo\b|railjet|EuroCity|EuroNight|Nightjet|Eurostar|Thalys|Lyria|Superfast|Rajdhani|Shatabdi|Duronto|'
                     r'Vande Bharat|Garib Rath|Humsafar|Tejas|скор\w+ поезд|фирменн|пассажирск\w+ поезд|Rapide|Schnellzug|Shinkansen|'
                     r'新幹線|無窮花|무궁화|새마을|누리로|自強|莒光|普悠瑪|太魯閣|高鐵|THSR|Acela|Allegro|Pendolino|Snabbtåg|Flytoget|'
                     r'成田エクスプレス|Aeroexpress|Аэроэкспресс|night train|nattåg|nachtzug|Intercités|YHT|Yüksek Hızlı|Hızlı Tren|Ekspresi|Mavi Tren', re.I)
EXPRESS_CS = re.compile(r"\b(?:KTX|ITX|SRT|ICE|IC|ICN|EC|EN|NJ|RE|IRE|IR|RJX?|AVE|Avant|YHT|Mail|SJ|Rx)\b ?\d*")
LINE_REL = re.compile(r'(?:선|線|本線|ライン|\bLine|\bline|Linie|Linia|Linea|Línea|Ligne|Railway|Railroad|лінія|линия|Hattı|Đường sắt [\w ]+|HSL)$')
def expressish(t):
    """A service that stops only at some stations: its missing stops are not taken from the track."""
    n, raw = clean_name(t.get('name')) or '', t.get('name', '')
    if LINE_REL.search(n) and not EXPRESS.search(raw) and not EXPRESS_CS.search(raw): return False          # a line relation ("경부선", "Haramain High Speed Line")
    if re.fullmatch(r'(?:JR)?[\u3040-\u30ffー・]{2,10}(?:列車|号)?', n): return True                     # a named train ("しおさい", "つばさ")
    svc = {s.strip() for s in (t.get('service') or '').split(';')}
    if svc & {'long_distance', 'high_speed', 'night', 'international', 'express', 'national', 'intercity', 'highspeed'}: return True
    txt = ' '.join(t.get(k, '') for k in ('name', 'name:en', 'ref', 'brand', 'network'))
    if svc & {'regional', 'commuter', 'suburban', 'local', 'urban'} and not EXPRESS_CS.search(t.get('ref') or '') and \
            not EXPRESS.search(t.get('name', '')): return False        # but "Электропоезд-экспресс «Ласточка»" skips stations
    return bool(EXPRESS.search(txt) or EXPRESS_CS.search(txt))
ROUTES = {}
nrej = Counter()
DENY = {13035324, 5928466, 7826308, 7826309, 8530208, 15342820}   # dead systems still tagged as running (reviewers checked)
BAD_MASTER = set()          # routes of closed / listed route masters, and of junk ones when they name no operator of their own
for rid, m in RELS.items():   # (an airside mover's: unless they say they run landside, as Changi's Skytrain between terminals)
    if m['tags'].get('type') != 'route_master': continue
    # (a master's end_date can be its timetable's: Toulouse metro)
    bad, why = lifecycle({k: v for k, v in m['tags'].items() if k != 'end_date'}) or rid in DENY or rid in DROP, junk(m['tags'])
    if bad or why:
        BAD_MASTER.update(x for typ, x, role in m['members'] if typ == 'r' and x in RELS and (bad or not any(RELS[x]['tags'].get(k) for k in (
            'operator', 'network')) or why == 'airside' and not re.search(r'(?i)landside', RELS[x]['tags'].get('name', ''))))
# running services that OSM maps only as an outdated relation: tags that make them the current line (checked by hand)
FORCE = {2752701: {'name': 'ירושלים – תל אביב', 'name:he': 'ירושלים – תל אביב', 'name:en': 'Jerusalem – Tel Aviv',
                   'service': 'high_speed', 'network': 'Israel Railways', 'operator': 'Israel Railways'},   # the A1, Navon – airport
         # Béchar – Tindouf (passenger trains since Feb 2026), mapped only as the Gara Djebilet mining line with no stops
         # Disneyland's monorail, Tomorrowland - Downtown Disney (a way into the park), tagged historic=railway for its history
         1721168: {'historic': '', 'fee': ''},
         # running services mapped only as railway relations whose stations the fallback cannot count (missing-lines audit):
         # Tsukuba Cable Car, the Getty Center Tram (the cable-hauled way up to the museum), JR's Mino-Akasaka branch
         14679071: {'route': 'funicular'}, 19758296: {'route': 'funicular', 'operator': 'J. Paul Getty Trust'},
         20055959: {'route': 'train', 'service': 'regional'},
         # cable railways mapped as trains: Heimwehfluhbahn (Interlaken), the Tappi Shakō Line
         2446254: {'route': 'funicular'}, 2446255: {'route': 'funicular'}, 5458275: {'route': 'funicular'},
         20052232: {'route': 'train', 'name': 'بشار – تندوف', 'name:en': 'Béchar – Tindouf', 'name:fr': 'Béchar – Tindouf',
                    'to': 'Tindouf', 'service': 'long_distance', 'network': 'SNTF', 'operator': 'SNTF'}}
FORCE_STOPS = {2752701: [7144868421, 3982712778, 3978658308, 2930618402, 2930618401], 1721168: [],
               20052232: [2785628270, 13565642705, 13565642790, 13565643066, 13565643345, 13565643339, 13565516390]}   # Navon (deep underground, off the
# track's snapping range), Ben Gurion Airport, Tel Aviv HaHagana, Savidor Center, University: the A1's Jerusalem – Tel Aviv run
for rid, tags in FORCE.items():
    if rid in RELS:
        RELS[rid]['tags'] = {k: v for k, v in RELS[rid]['tags'].items() if k != 'fixme'} | tags
        if rid in FORCE_STOPS: RELS[rid]['members'] = [m for m in RELS[rid]['members'] if m[0] != 'n'] + [('n', n, 'stop') for n in FORCE_STOPS[rid]]
# stations whose tags hide them from their line: Disneyland's monorail stations (Tomorrowland tagged historic=monument
# for its history, Downtown Disney without the monorail mode)
FORCE_NODE = {247141462: {'monorail': 'yes'}, 2118852163: {'monorail': 'yes', 'historic': ''},
              # Valparaíso ascensores whose two stations carry one name (merged into one): the plan (bayward) end and the hill end
              1937775773: {'name': 'San Agustín Lower'}, 1937775775: {'name': 'San Agustín Upper'},
              2118702244: {'name': 'Cordillera Lower'}, 2118702237: {'name': 'Cordillera Upper'},
              1766513276: {'name': 'Espíritu Santo Lower'}, 1766513275: {'name': 'Espíritu Santo Upper'}}
# ways a relation still lists that its trains no longer use (ref/nodes.json "ways_off" {relation: [way, ...]}: Alexandria's
# tram 7 west and north of El Amari, where the track between is disused)
for rid, ws in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ref', 'nodes.json'))).get('ways_off', {}).items():
    if int(rid) in RELS: RELS[int(rid)]['members'] = [m for m in RELS[int(rid)]['members'] if m[0] != 'w' or m[1] not in ws]
for n, tags in FORCE_NODE.items():
    if n in NODES: NODES[n] = (NODES[n][0], NODES[n][1], {k: v for k, v in (NODES[n][2] | tags).items() if v})
# running services OSM has no route relation for (ref/add.json, checked by hand or by an audit): made here from their
# stations in running order and their track; ids are negative (-9000000001...), outside the synthetic ones (minus a way id)
# (a stop OSM does not map is given as {"name", "name:en", "lon", "lat"}: the two ends of many a cable car)
_made = 3 * 10 ** 12
EXACT = {int(k) for k, a in _ADD.items() if a.get('exact')}      # their stops are all their stops: none is added from the track
for rid, a in _ADD.items():
    if a.get('until', '9999') < DATE or a.get('from', '') > max(DATE, time.strftime('%Y-%m-%d')): continue    # not open yet, or a line shut
                                                             # for works, its track mapped as under construction meanwhile
    for r in a.get('replaces', ()): RELS.pop(r, None)        # (Sonceboz - Moutier, to Sept 2027): drawn here until it reopens
    for j, c in enumerate(a.get('track', ())):
        _made += 1; WAYS[_made] = ({'railway': a.get('rails', 'rail'), 'usage': 'branch'}, np.array(c, dtype=float), np.array([-_made * 1000 - k for k in range(len(c))], dtype=np.int64)); a['ways'].append(_made)
    for i, n in enumerate(a['stops']):
        if isinstance(n, dict):
            _made += 1; NODES[_made] = (n['lon'], n['lat'], {'railway': 'station', 'public_transport': 'station', a['tags']['route']: 'yes'} | {k: v for k, v in n.items() if k not in ('lon', 'lat')})
            a['stops'][i] = _made
    for n in a['stops']:      # a named stop the audit picked counts as a station of the line's mode (Valparaíso's ascensores)
        if n in NODES and NODES[n][2].get('name') and NODES[n][2].get('railway') not in ('station', 'halt'):
            NODES[n] = (NODES[n][0], NODES[n][1], NODES[n][2] | {'railway': 'station', 'public_transport': 'station', a['tags']['route']: 'yes'})
    RELS[int(rid)] = {'tags': dict(a['tags'], type='route'), 'members': [('n', n, 'stop') for n in a['stops'] if n in NODES] +
                      [('w', w, '') for w in a['ways'] if w in WAYS]}
if _made > 3 * 10 ** 12:                                     # (their track is open track too)
    P, _ = samples([w for w in range(3 * 10 ** 12 + 1, _made + 1) if w in WAYS]); RAIL_CELLS = np.unique(np.concatenate([RAIL_CELLS, cells(P[:, 0], P[:, 1])]))
# stations a shown stopping service runs past without them in its relation (ref/add_stops.json, from the missing-lines
# audit: NJ Transit's Orange, SEPTA's Villanova...): each goes into the relation's stops where it adds the least distance
_adds = os.path.join(os.path.dirname(__file__), 'ref', 'add_stops.json')
ADD_NEW = {}           # rid -> the stations added here: not counted when a relation is judged under-mapped (below)
ADD_ALL = {int(k): v for k, v in (json.load(open(_adds)).items() if os.path.exists(_adds) else ())}      # (a railway relation taken as it is: the fallback)
ADD_KEEP = {}          # (a train without any stops of its own: kept among those found along its track, pass 2)
for rid, ns in (json.load(open(_adds)).items() if os.path.exists(_adds) else ()):
    r = RELS.get(int(rid))
    if not r: continue
    st = [m for m in r['members'] if m[0] == 'n' and m[1] in NODES and not re.search(r'platform', m[2])]
    role = 'stop'
    if not st and (st := [m for m in r['members'] if m[0] == 'n' and m[1] in NODES]): role = 'platform'       # Outer Harbor line: platforms only
    if not st: ADD_KEEP[int(rid)] = set(ns)
    for n in ns:
        if n not in NODES or any(m[1] == n for m in st) or not st: continue
        q = NODES[n][:2]; P = [NODES[m[1]][:2] for m in st]
        k = min([(metres(*q, *P[0]), 0), (metres(*q, *P[-1]), len(st))] +
                [(metres(*P[i], *q) + metres(*q, *P[i + 1]) - metres(*P[i], *P[i + 1]), i + 1) for i in range(len(P) - 1)])[1]
        st.insert(k, ('n', n, role)); ADD_NEW.setdefault(int(rid), set()).add(n)
    r['members'] = st + [m for m in r['members'] if not (m[0] == 'n' and m in st)]
# forced urban track ("w<id>" in force.json on a funicular, tram, metro or monorail way no relation maps): the connected ways
# of its kind and name become a route relation of their own, its stations those along it
_ub = defaultdict(list)
_uf = sorted(w for w in FORCE_WAYS if w in WAYS and WAYS[w][0].get('railway') in ('funicular', 'monorail', 'light_rail', 'tram', 'subway'))
if _uf:
    for w, v in WAYS.items():
        if v[0].get('railway') in ('funicular', 'monorail', 'light_rail', 'tram', 'subway') and not v[0].get('service'):
            for n in v[2].tolist(): _ub[n].append(w)
_utaken = set()
def nearest_rail(n):
    lon, lat = NODES[n][:2]; k = int(cells(np.array([lon]), np.array([lat]))[0])
    return min((dist_to_ways([w], lon, lat) for w in _mrw.get(k, ())), default=1e9)
_mrw = defaultdict(set)
if _uf:           # main-line track in the cells round the forced track (a train station beside a cable car's is not its)
    _cz = {int(c) for w in _uf for c in cells(WAYS[w][1][:, 0], WAYS[w][1][:, 1]).tolist()}
    _cz |= {c + int(o) for c in _cz for o in OFFS}
    _czv = np.array(sorted(_cz), np.int64)
    for w in MAIN_W:
        cs = np.unique(cells(WAYS[w][1][:, 0], WAYS[w][1][:, 1]))
        for c in cs[np.isin(cs, _czv)].tolist():
            for o in OFFS.tolist(): _mrw[c + o].add(w)
for w0 in _uf:
    if w0 in _utaken: continue
    k, nm = WAYS[w0][0]['railway'], WAYS[w0][0].get('name'); got, todo = {w0}, [w0]
    while todo:
        for n in WAYS[todo.pop()][2].tolist():
            for x in _ub.get(n, ()):
                if x not in got and WAYS[x][0]['railway'] == k and (k == 'funicular' or not WAYS[x][0].get('name') or WAYS[x][0].get('name') == nm): got.add(x); todo.append(x)
    _utaken |= got
    for x in got:           # its stations, however they are tagged (a cable car's as plain railway=station), but no train's
        for lon, lat in WAYS[x][1][::max(1, len(WAYS[x][1]) // 40)].tolist() + [WAYS[x][1][-1].tolist()]:
            for d, n in SGRID.near(lon, lat, 150 if k == 'funicular' else 60):
                t = NODES[n][2]
                if active(t) and not t.get('uic_ref') and t.get('train') != 'yes' and not is_urban_station(t) and (k == 'funicular' or t.get(k) == 'yes'):
                    if nearest_rail(n) > d: NODES[n] = (NODES[n][0], NODES[n][1], t | {'station': k, k: 'yes'})
    RELS[-min(got)] = {'tags': {'type': 'route', 'route': k, 'name': nm or '', '_synthetic': '1'} | {t: WAYS[w0][0][t] for t in ('operator', 'ref', 'name:en') if t in WAYS[w0][0]},
                       'members': [('w', x, '') for x in sorted(got)]}
    FORCE_FB[-min(got)] = FORCE_FB[-w0]
INFRA_T = []          # route=train relations that map a railway line (handled with the fallback)
for rid, r in RELS.items():
    t = r['tags']
    if t.get('type') == 'route_master' and t.get('route_master') in MODES and not any(typ == 'r' for typ, _, _ in r['members']) and \
            any(typ == 'n' for typ, _, _ in r['members']):
        t = r['tags'] = dict(t, type='route', route=t['route_master'])     # a route_master with its own members (Tren Maya)
    if not passenger(t): continue
    why = 'lifecycle' if lifecycle(t) else junk(t) or ('listed as dead' if rid in DENY else '') or ('audit' if rid in DROP else '') or \
        ('master' if rid in BAD_MASTER else '')
    if rid in FORCE_FB and rid not in DROP: why = ''         # an audit found it running
    if not why and t['route'] == 'train' and is_infra(r): INFRA_T.append(rid); why = 'infrastructure'
    if why:
        nrej[why] += 1
        if CONF and why not in ('infrastructure', 'lifecycle', 'master'):       # rejected by its words or an audit, but on timetables
            ns_ = [ref for typ, ref, role in r['members'] if typ == 'n' and ref in NODES]
            k_ = sum(any(n in v for v in CONF.values()) or any(x in v for d, x in SGRID.near(*NODES[n][:2], 250) if sname(x) == sname(n) for v in CONF.values()) for n in ns_)
            if k_ >= 2 and k_ >= 0.5 * len(ns_): print('  rejected but timetabled:', why, rid, t.get('route'), t.get('name'), '|', t.get('operator'), k_, len(ns_), '|', DROP.get(rid, '')[:100])
        if why != 'infrastructure': drop_log(why, rid, t.get('name'), t.get('operator'), DROP.get(rid, ''))
        continue
    ROUTES[rid] = r
log('routes', len(ROUTES), 'rejected', dict(nrej))
LISTED = {rid: route_stops(rid, r, r['tags']['route']) for rid, r in ROUTES.items()}
OPEN = near_track(sorted({s for v in LISTED.values() for s in v}))
for rid, st in LISTED.items():      # drop stops away from any open track (extensions still being built)
    st = [s for s in st if s in OPEN]
    LISTED[rid] = [s for i, s in enumerate(st) if i == 0 or s != st[i - 1]]
# an Indian train OSM lists with less than 60% of its stops (its number in the name or ref; ref/nodes.json "number" where neither has
# it): the timetable's, in track order. (A Rajdhani Express without any took the 280 stations it passes.)
_tno = {}
for fam, sh, lg, ag, trips, ns in TIMETABLE:
    if fam == 'rail' and ag == 'Indian Railways' and re.fullmatch(r'\d{5}', sh) and len(ns) > len(_tno.get(sh, ())): _tno[sh] = ns
nno = 0
for rid, r in ROUTES.items() if _tno else ():
    t = r['tags']
    if t['route'] != 'train': continue
    no = [x for x in [_nj.get('number', {}).get(str(rid), '')] + re.findall(r'(?<!\d)\d{5}(?!\d)', f"{t.get('ref', '')} {t.get('name', '')}") if x in _tno]
    ns = [n for n in _tno[no[0]] if n in NODES and active(NODES[n][2])] if no else []
    if len(ns) < 3 or len(LISTED[rid]) >= 0.6 * len(ns) or not (ws := route_ways(r)) or not (tr := track(ws)): continue
    tt_, dd_ = tr.locate([NODES[n][:2] for n in ns]); q = [n for _, n, d in sorted(zip(tt_.tolist(), ns, dd_.tolist())) if d < 1500]
    if len(q) >= 0.6 * len(ns) and len(q) > len(LISTED[rid]): LISTED[rid] = q; nno += 1
log('stops of numbered trains from the timetable', nno)
for rid in [rid for rid, r in ROUTES.items() if open_share(r) < 0.3 and rid not in FORCE_FB]:
    # most of its track is not open rail (under construction, disused): a line still being built, unless its stops lie on
    # the open part (a relation cut at the edge of a regional extract)
    ws, st = route_ways(ROUTES[rid]), LISTED[rid]
    if not ws or not st or sum(dist_to_ways(ws, *NODES[s][:2]) < 300 for s in st) < 0.5 * len(st):
        nrej['track not open'] += 1; drop_log('track not open', rid, ROUTES[rid]['tags'].get('name')); del ROUTES[rid], LISTED[rid]
log('snapped stops', len(_snap))

# nearest main-line way of every passenger station (a station is on a line's track when its nearest main way is the line's)
PAXN = [n for n, (lon, lat, t) in NODES.items() if t.get('name') and (t.get('railway') in ('station', 'halt') or
        t.get('public_transport') == 'station' or t.get('railway') == 'stop' and t.get('train') == 'yes') and not is_urban_station(t)]
MAIN_NEAR = defaultdict(set)
if PAXN and MAIN_W:
    X = np.array([NODES[n][:2] for n in PAXN]); sc = np.unique((cells(X[:, 0], X[:, 1])[:, None] + OFFS[None, :]).ravel())
    for i in range(0, len(MAIN_W), 200000):
        P, wi = samples(MAIN_W[i:i + 200000]); cl = cells(P[:, 0], P[:, 1]); m = np.isin(cl, sc)
        for kw in np.unique(cl[m] * 262144 + wi[m]).tolist(): MAIN_NEAR[kw // 262144].add(MAIN_W[i + kw % 262144])
_nm = {}
def nearest_main(n):
    if n not in _nm:
        lon, lat = NODES[n][:2]; k = int(cells(np.array([lon]), np.array([lat]))[0])
        ws = {w for o in OFFS.tolist() for w in MAIN_NEAR.get(k + o, ())}
        _nm[n] = min(((dist_to_ways([w], lon, lat), w) for w in ws), default=(1e18, None))
    return _nm[n]
def fast_way(t):      # high-speed track: 250 km/h, or highspeed=yes without a lower speed
    return t.get('highspeed') == 'yes' and speed(t) == 0 or speed(t) >= 250
def speed(t):
    m = re.match(r'\d+', t.get('maxspeed') or '')
    return 0 if not m else int(m.group()) * (1.609 if 'mph' in t.get('maxspeed', '') else 1)
def node_ops(t): return {plain(first(t.get(k)).lower()) for k in ('operator', 'operator:en', 'network') if first(t.get(k))} - {''}
def ops_match(A, B): return any(x in y or y in x for x in A for y in B)
def along(ways, mode, tr, evidence=None, strict=False, lim_urban=60):
    """Stations of this mode on the ways, in track order: within 300 m (station nodes of trains, often on the building),
    80 m (halts, stops) or 60 m (urban; 150 m funiculars); a train station only when no other main line is nearer.
    -> [(node, distance along the track)]."""
    P, _ = samples(ways, 0.0005)
    C = np.unique(np.floor(P / SGRID.s).astype(np.int64), axis=0)
    C = np.unique((C[:, None, :] + np.array([(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)])[None]).reshape(-1, 2), axis=0)
    ks = list(map(tuple, C.tolist()))
    grids = (SGRID, STOPGRID) if mode == 'train' else (SGRID,)
    cand = sorted({n for g in grids for k in ks for n, x, y in g.c.get(k, ()) if (mode_ok(NODES[n][2], mode) or mode == 'light_rail' and
                   NODES[n][2].get('railway') == 'tram_stop') and active(NODES[n][2]) and (evidence is None or evidence(n))})     # Utsunomiya LRT
    if not cand: return []
    _, d = NearIdx(P, SGRID.s).near([NODES[n][:2] for n in cand])
    wset, out, side = set(ways), [], []
    ours = Counter(); [ours.update({x: 1}) for w in ways for x in node_ops(WAYS[w][0])]
    ours = {x for x, k in ours.items() if k >= 0.2 * len(ways)}
    for n, dn in zip(cand, d.tolist()):
        t = NODES[n][2]
        lim = (300 if t.get('railway') == 'station' or t.get('public_transport') == 'station' else 80) if mode == 'train' else 150 if mode == 'funicular' else lim_urban
        if dn > lim: continue
        if mode == 'train':
            dm, w = nearest_main(n)
            if w is not None and w not in wset and dn > dm + (5 if strict else 30): continue
            if w is not None and WAYS[w][0].get('tunnel') and dm > 50: continue        # above a tunnel, not on the line
            if w is not None and w not in wset and dn > dm + 5:       # nearer another track: another railway's station beside the
                if ours and node_ops(t) and not ops_match(ours, node_ops(t)) and ops_match(node_ops(WAYS[w][0]), node_ops(t)): continue   # line (Keihan's Ishiyama by JR's), by
                side.append(n); continue                                                    # its operator, or where the line has its own
        if t.get('railway') == 'stop' and SGRID.near(*NODES[n][:2], 300): continue       # a stop position of a mapped station
        out.append(n)
    if side:
        g = Grid(((n, *NODES[n][:2]) for n in out), 0.004)
        out += [n for n in side if not g.near(*NODES[n][:2], 350)]
    if not out: return []
    tt, _ = tr.locate([NODES[n][:2] for n in out])
    return sorted(zip(out, tt.tolist()), key=lambda a: a[1])
def by_track(nodes, tr):
    """Stops in track order, in the direction the relation lists them; None when the track does not explain them."""
    tt, dd = tr.locate([NODES[n][:2] for n in nodes])
    if dd.max() > 1500: return None
    o = np.argsort(tt, kind='stable')
    if (np.diff(o) > 0).all(): return nodes
    rank = np.empty(len(o), int); rank[o] = np.arange(len(o))
    if np.corrcoef(np.arange(len(o)), rank)[0, 1] < 0: o = o[::-1]
    return [nodes[i] for i in o]
def pieces(ways):
    """Connected groups of ways (sharing a node), longest first."""
    parent, first_at = list(range(len(ways))), {}
    def find(i):
        while parent[i] != i: parent[i] = parent[parent[i]]; i = parent[i]
        return i
    for i, w in enumerate(ways):
        for n in WAYS[w][2].tolist():
            j = first_at.setdefault(n, i)
            if j != i: parent[find(i)] = find(j)
    g = defaultdict(list)
    for i, w in enumerate(ways): g[find(i)].append(w)
    return sorted(g.values(), key=lambda ws: -sum(map(way_len, ws)))
def off_main(main, n, D):
    """The main stop a stop off the main path hangs on: the nearest; an end stop only when the other lies beyond it
    (Hoboken is nearer to New York Penn than to Secaucus, but not past it)."""
    j = min(main, key=lambda x: D(x, n))
    for e, f in ((0, 1), (-1, -2)):
        if j == main[e] and D(main[f], n) < D(main[f], j): return main[f]
    return j
def branch_split(stops, ways, tr):
    """Stops of a route whose track forks (a train that divides, one relation for a line's services): the ones on its
    main path in track order, the others in branches along the stretches of track they lie on, each from the main stop
    nearest its near end -> (main, [branch]) of nodes; None when the ways do not explain 80% of the stops."""
    _, dd = tr.locate([NODES[n][:2] for n in stops])
    on, off = [n for n, d in zip(stops, dd.tolist()) if d <= 1500], [n for n, d in zip(stops, dd.tolist()) if d > 1500]
    main, out = by_track(on, tr) if len(on) >= 2 else None, []
    if main is None: return None
    far = [w for w, d in zip(ways, tr.locate([WAYS[w][1][len(WAYS[w][1]) // 2] for w in ways])[1].tolist()) if d > 1000]
    for ws in pieces(far)[:8]:
        tb = track(ws) if len(off) >= 2 else None
        if tb is None: continue
        pb, db = tb.locate([NODES[n][:2] for n in off])
        o = [off[i] for i in np.argsort(pb, kind='stable') if db[i] <= 1500]
        if len(o) < 2: continue
        off = [n for n, d in zip(off, db.tolist()) if d > 1500]
        a, b = NODES[o[0]][:2], NODES[o[-1]][:2]
        ja = min(main, key=lambda n: metres(*NODES[n][:2], *a)); jb = min(main, key=lambda n: metres(*NODES[n][:2], *b))
        out.append([ja] + o if metres(*NODES[ja][:2], *a) <= metres(*NODES[jb][:2], *b) else [jb] + o[::-1])
    if len(off) > 0.2 * len(stops): return None
    # a stop that lies alone off the main path (Ely, where Liverpool - Norwich trains turn round; Thurso; Hoboken): between its listed
    # neighbours, past the end of the line, or a branch of its own from the nearest main stop
    main = list(main); have = set(main) | {n for b in out for n in b}
    D = lambda a, b: metres(*NODES[a][:2], *NODES[b][:2])
    gap = max((D(a, b) for a, b in zip(main, main[1:])), default=0)
    for n in dict.fromkeys(off):
        if n in have or len(main) < 2: continue
        j = off_main(main, n, D); i = stops.index(n)
        if D(j, n) > max(60000, 2 * gap) or min(np.hypot((WAYS[w][1][:, 0] - NODES[n][0]) * math.cos(math.radians(NODES[n][1])), WAYS[w][1][:, 1] - NODES[n][1]).min() for w in ways) * 111195 > 10000: continue      # (nowhere near its track)
        p, q = next((x for x in stops[:i][::-1] if x in main), None), next((x for x in stops[i + 1:] if x in main), None)
        if p is None and q == main[0] == j: main.insert(0, n)
        elif q is None and p == main[-1] == j: main.append(n)
        elif p is not None and q is not None and abs(main.index(p) - main.index(q)) == 1 and D(p, n) + D(n, q) <= 2 * D(p, q): main.insert(max(main.index(p), main.index(q)), n)
        else: out.append([j, n])
        have.add(n)
    return main, out
def trim(ways, tr, t0, t1):
    """Ways of the route between its first and last stop (a route drawn past its end stops is cut there)."""
    if t0 > 1000 or tr.L - t1 > 1000:
        mid, _ = tr.locate([WAYS[w][1][len(WAYS[w][1]) // 2] for w in ways])
        return [w for w, m in zip(ways, mid.tolist()) if t0 - 300 <= m <= t1 + 300]
    return ways

# --cache DIR: the loop's result for a route is kept (DIR/routes.pickle) under a digest of what the loop reads for it (its
# tags, members, listed and guessed stops), valid while the raw pickle and the code the loop reaches are the same: the
# top-level statements that bind the names it uses, transitively (not the route filters, which only choose ROUTES). A
# change to the filters or to later stages reruns only the routes it lets in.
CACHE = sys.argv[sys.argv.index('--cache') + 1] if '--cache' in sys.argv else None
def loop_version(after):
    import ast, hashlib, builtins
    src = open(__file__).read(); body = ast.parse(src).body
    loop = next(st for st in body if st.lineno > after and isinstance(st, ast.For))
    MUT = {'update', 'add', 'append', 'extend', 'setdefault', 'pop', 'discard', 'remove', 'clear', 'insert', 'popitem'}
    def base(n):
        while isinstance(n, (ast.Subscript, ast.Attribute)): n = n.value
        return n.id if isinstance(n, ast.Name) else None
    def scan(st):     # the module-level names a statement reads and binds (or mutates); function / comprehension locals aside
        loads, binds, own = set(), set(), set()
        def visit(n, loc):
            if isinstance(n, (ast.FunctionDef, ast.Lambda)):
                g = {x for y in ast.walk(n) if isinstance(y, ast.Global) for x in y.names}
                inner = {a.arg for a in ast.walk(n.args) if isinstance(a, ast.arg)} | \
                    {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)} - g
                binds.update(g)
                for c in (n.body if isinstance(n.body, list) else [n.body]): visit(c, (loc or set()) | inner)
                return
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                inner = (loc or set()) | {x.id for g in n.generators for x in ast.walk(g.target) if isinstance(x, ast.Name)}
                for c in ast.iter_child_nodes(n): visit(c, inner)
                return
            if isinstance(n, ast.Name):
                if isinstance(n.ctx, ast.Load): loads.add(n.id) if loc is None or n.id not in loc else None
                elif loc is None: binds.add(n.id); own.add(n.id)
            elif isinstance(n, (ast.Subscript, ast.Attribute)) and isinstance(n.ctx, (ast.Store, ast.Del)) or \
                    isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in MUT:
                x = base(n.func.value if isinstance(n, ast.Call) else n)
                if x and (loc is None or x not in loc): binds.add(x)
            for c in ast.iter_child_nodes(n): visit(c, loc)
        if isinstance(st, (ast.FunctionDef, ast.ClassDef)): binds.add(st.name); visit(st, None) if isinstance(st, ast.FunctionDef) else [visit(c, set()) for c in st.body]
        elif isinstance(st, (ast.Import, ast.ImportFrom)): binds.update((a.asname or a.name).split('.')[0] for a in st.names)
        else:
            visit(st, None)
            if not isinstance(st, (ast.Assign, ast.AugAssign, ast.AnnAssign)): loads -= own     # a loop's own variables
        return loads, binds
    binds, uses = defaultdict(list), {}
    for st in body:
        uses[id(st)], b = scan(st)
        for x in b: binds[x].append(st)
    data = {'ROUTES', 'LISTED', 'GUESSED', 'ADD_NEW', 'R', 'PASS2', 'nfill', 'DBG', 'CACHE'}     # in the key, or the loop's output
    seen, todo, keep = set(), list(uses[id(loop)]), {id(loop): loop}
    while todo:
        x = todo.pop()
        if x in seen or x in data or hasattr(builtins, x) and x not in binds: continue
        seen.add(x)
        for st in binds.get(x, ()):
            if st.lineno < loop.lineno and id(st) not in keep: keep[id(st)] = st; todo += uses[id(st)]
    h = hashlib.blake2b(f'{os.path.getsize(sys.argv[1])}:{os.stat(sys.argv[1]).st_mtime_ns}'.encode(), digest_size=16)
    for st in sorted(keep.values(), key=lambda st: st.lineno): h.update(ast.get_source_segment(src, st).encode())
    for m in ('translit', 'english', 'countries'): h.update(open(os.path.join(os.path.dirname(__file__), m + '.py'), 'rb').read())
    if VERBOSE: print('route cache: the loop reaches the code at lines', sorted(st.lineno for st in keep.values()))
    return h.hexdigest()
def rkey(rid, r):
    import hashlib
    st = LISTED[rid]
    return hashlib.blake2b(repr((rid, sorted(r['tags'].items()), r['members'], st, [x for x in st if (rid, x) in GUESSED])).encode(),
                           digest_size=16).digest()
RMEMO, RNEW = {}, {}
if CACHE:
    RVER = loop_version(sys._getframe().f_lineno)
    try: RMEMO = (lambda c: c['routes'] if c['version'] == RVER else {})(pickle.load(open(os.path.join(CACHE, 'routes.pickle'), 'rb')))
    except OSError: pass
R = {}               # rid -> route: mode, tags, stops (nodes), ways, exp, loop, cand (stations on the track, for pass 2)
nfill = Counter()
for rid, r in ROUTES.items():
    rk = rkey(rid, r) if CACHE and rid not in DBG else None
    if rk in RMEMO:
        R[rid] = {k: r['tags'] if k == 't' else v for k, v in RMEMO[rk][0].items()}; nfill.update(RMEMO[rk][1]); RNEW[rk] = RMEMO[rk]
        if RMEMO[rk][2]: PASS2[rid] = track(route_ways(r))
        continue
    n0 = nfill.copy()
    t = r['tags']; mode = t['route']; stops = LISTED[rid]; ways = route_ways(r)
    if mode == 'train' and ways and any((rid, x) in GUESSED for x in stops):     # a station guessed for an unnamed stop must be on the track
        stops = [x for i, x in enumerate(stops) if (rid, x) not in GUESSED or dist_to_ways(ways, *NODES[x][:2]) <= (
            300 if i in (0, len(stops) - 1) else min(max(nearest_main(x)[0] + 30, 110), 300))]      # a terminus: the track may end short of it; Köln and
                                                                                                    # Düsseldorf Hbf: the far platforms of a wide station
    exp = mode == 'train' and expressish(t)
    if mode != 'train' and len(stops) >= 4:      # an urban route that lists the stations of a railway far away too (Teresina's
        g = [metres(*NODES[a][:2], *NODES[b][:2]) for a, b in zip(stops, stops[1:])]       # light rail, to Parnaíba): its
        cut = [k + 1 for k, d in enumerate(g) if d > max(20000, 8 * float(np.percentile(g, 25)))]  # densest run of 3+ stops
        runs = [(x, y) for x, y in zip([0] + cut, cut + [len(stops)]) if y - x >= 3]
        if cut and runs: x, y = min(runs, key=lambda r: float(np.median(g[r[0]:r[1] - 1]))); stops = stops[x:y]; nfill['urban far stops'] += 1
    added = ADD_NEW.get(rid, set()); added = added | {snap(n, mode) for n in added}; nown = lambda: sum(x not in added for x in stops)      # its own stops
    loop = t.get('roundtrip') == 'yes' or len(stops) > 3 and (stops[0] == stops[-1] or metres(*NODES[stops[0]][:2], *NODES[stops[-1]][:2]) < 300)
    tr = (track(ways) if rid not in DBG else Track(ways, True)) if ways and (len(stops) != 2 or mode in ('train', 'tram', 'light_rail')) else None
    cand, bst = [], []
    if tr and not loop and rid not in EXACT:
        if len(stops) >= 3:
            o = by_track(stops, tr)
            if o is None and mode == 'train' and (sp := branch_split(stops, ways, tr)): (o, bst), nfill['split'] = sp, nfill['split'] + 1
            if o is not None: nfill['reordered'] += o != stops; stops = o
        ends, _ = tr.locate([NODES[stops[0]][:2], NODES[stops[-1]][:2]]) if len(stops) >= 2 else (np.zeros(2), 0)
        sparse = nown() <= 3 or tr.L / max(nown() - 1, 1) > 6000        # few stops for its length: maybe under-mapped
        few_tram = mode in ('tram', 'light_rail') and len(stops) >= 2 and tr.L / (len(stops) - 1) > 900      # an under-mapped tram route:
        if len(stops) < 2 or few_tram or mode == 'train' and (not exp and sparse or min(ends) > 1500 or tr.L - max(ends) > 1500):
            cand = along(ways, mode, tr, lim_urban=30 if few_tram else 60)                              # the stops beside its track
            cn = [n for n, _ in cand]
            local = {x.strip() for x in (t.get('service') or '').split(';')} & {'commuter', 'suburban', 'local', 'urban'} or \
                t.get('passenger') in ('suburban', 'urban', 'local') or re.fullmatch(r'S ?\d{1,2}', t.get('ref') or '') or \
                SUBURBAN.search(' '.join(t.get(k, '') for k in ('name', 'network', 'operator'))) or few_tram
            long = tr.L > 150000 and len(cn) > 30 and not local and not LINE_REL.search(clean_name(t.get('name')) or '')   # a long-distance train
            if long and nown() <= 3: exp = True
            if not exp and (len(stops) < 2 or nown() <= 3 and len(cn) >= len(stops) + 2 or local and nown() < 0.5 * len(cn)):
                keep = [s for s in stops if s not in set(cn)]
                if len(stops) >= 2:          # an urban line: not far past its listed end stops (Teresina's light rail,
                    nfill['filled'] += 1       # whose relation runs on along the railway to Parnaíba)
                    (lo, hi), ed = tr.locate([NODES[stops[0]][:2], NODES[stops[-1]][:2]]); lo, hi = min(lo, hi), max(lo, hi); mg = max(5000, 0.5 * (hi - lo))
                    if mode != 'train' and tr.L > 60000: cn = [n for n, x in cand if lo - mg <= x <= hi + mg]
                merged = cn + keep
                tt, dd = tr.locate([NODES[n][:2] for n in merged])
                stops = [n for n, _, d in sorted(zip(merged, tt.tolist(), dd.tolist()), key=lambda a: a[1]) if d <= 500 or n in cn]
                if len(stops) >= 2 and len(LISTED[rid]) >= 2 and (LISTED[rid][0] in stops and LISTED[rid][-1] in stops) and \
                        stops.index(LISTED[rid][0]) > stops.index(LISTED[rid][-1]): stops = stops[::-1]
            elif len(stops) >= 2 and cand:        # termini at the ends of the track
                (a, b), _ = tr.locate([NODES[stops[0]][:2], NODES[stops[-1]][:2]])
                have, up = set(stops), a <= b
                A, B = NODES[stops[0]][:2], NODES[stops[-1]][:2]; AB = metres(*A, *B)
                pre = [(n, x) for n, x in cand if (x < a - 300 if up else x > a + 300) and n not in have and metres(*NODES[n][:2], *B) > AB]
                post = [(n, x) for n, x in cand if (x > b + 300 if up else x < b - 300) and n not in have and metres(*NODES[n][:2], *A) > AB]
                if mode != 'train' and tr.L > 60000:     # an urban relation running on far past its end stops (Teresina): not past half its length
                    mg = max(5000, 0.5 * abs(b - a)); pre = [p for p in pre if abs(p[1] - a) <= mg]; post = [p for p in post if abs(p[1] - b) <= mg]
                pre.sort(key=lambda p: p[1], reverse=not up); post.sort(key=lambda p: p[1], reverse=not up)
                if exp:          # an express: only a station at the very end of its track
                    pre = pre[:1] if pre and min(pre[0][1], tr.L - pre[0][1]) < 2000 else []
                    post = post[-1:] if post and min(post[-1][1], tr.L - post[-1][1]) < 2000 else []
                if pre or post: nfill['termini'] += 1; stops = [n for n, _ in pre] + stops + [n for n, _ in post]
        if len(stops) >= 2:
            ts_, _ = tr.locate([NODES[stops[0]][:2], NODES[stops[-1]][:2]])
            ways = trim(ways, tr, *sorted(ts_.tolist()))
    few = exp and cand and nown() <= 3         # an express with (nearly) no stops: pass 2 adds the major stations on its track
    if few: PASS2[rid] = tr
    R[rid] = {'mode': mode, 't': t, 'stops': stops, 'bstops': bst, 'ways': ways, 'exp': exp, 'loop': loop, 'cand': cand if few else [], 'n0': len(LISTED[rid])}
    if rid in DBG: print('  DBG route', rid, t.get('name'), 'exp', exp, 'loop', loop, 'listed', [sname(n) for n in LISTED[rid]], '->', [sname(n) for n in stops])
    if rk is not None: RNEW[rk] = ({k: None if k == 't' else v for k, v in R[rid].items()}, nfill - n0, bool(few))
if CACHE:
    os.makedirs(CACHE, exist_ok=True)
    pickle.dump({'version': RVER, 'routes': RNEW}, open(os.path.join(CACHE, 'routes.pickle'), 'wb'), protocol=5)
    log('routes reused', sum(k in RMEMO for k in RNEW), 'of', len(ROUTES))
del RMEMO, RNEW
log('routes processed', dict(nfill))

# infill audit: a station on an urban route's track that no route stops at (a new station its relation has not been
# given yet: Sacramento's 7th & Railyards on the Green Line, Oct 2026; no route stops within 150 m, whatever the name),
# beside an urban route of its mode within 35 m, between the two stops where it adds the least distance, 250 m+ from
# both and not past either end. Listed in infill.tsv for review (the monthly audit), not added: many are stations
# closed or not yet open, or skipped by that service. A confirmed one goes into ref/add_stops.json.
NOT_OPEN_ZH = re.compile(r'[（(]\s*(?:在建|预留|預留|待建|未开通|未開通|规划|規劃)\s*[）)]')
SERVED = Grid(((n, *NODES[n][:2]) for r in R.values() for n in set(r['stops'])), 0.003)   # where any route stops
MEMBER = {ref for r in RELS.values() for typ, ref, role in r['members'] if typ == 'n'}
URB_R = [rid for rid, r in R.items() if r['mode'] in ('subway', 'light_rail', 'tram', 'monorail') and len(r['stops']) >= 2 and r['ways']]
RGRID = defaultdict(set)                    # cell of 0.003 deg -> urban routes with track there
for rid in URB_R:
    P, _ = samples(R[rid]['ways'], 0.001)
    for cx, cy in set(map(tuple, np.floor(P / 0.003).astype(np.int64).tolist())):
        for i in (-1, 0, 1):
            for j in (-1, 0, 1): RGRID[(cx + i, cy + j)].add(rid)
INFILL = []
for c, rids in list(RGRID.items()):
    for n, lon, lat in SGRID.c.get(c, ()):
        t = NODES[n][2]
        if n in MEMBER or not is_urban_station(t) or not active(t) or lifecycle(t) or NOT_OPEN_ZH.search(t.get('name', '')): continue
        if SERVED.near(lon, lat, 150) or re.match(r'.+?\D\s+0?\d{1,2}[A-Za-z]?$', sname(n)): continue     # a served station by another name; a pole
        for rid in rids:
            r = R[rid]
            if r['exp'] or EXPRESS.search(r['t'].get('name', '')) or re.search(r'快速|快车|快線|急行|特急|快速', r['t'].get('name', '')): continue
            if not (mode_ok(t, r['mode']) or r['mode'] == 'light_rail' and t.get('railway') == 'tram_stop'): continue
            if dist_to_ways(r['ways'], lon, lat) > 35: continue
            P = [NODES[x][:2] for x in r['stops']]
            if min(metres(lon, lat, *p) for p in P) < 250: continue
            gain, k = min((metres(*P[i], lon, lat) + metres(lon, lat, *P[i + 1]) - metres(*P[i], *P[i + 1]), i + 1) for i in range(len(P) - 1))
            if gain > max(150, 0.25 * metres(*P[k - 1], *P[k])): continue
            INFILL.append((rid, k, n))
os.makedirs(OUT, exist_ok=True)
with open(os.path.join(OUT, 'infill.tsv'), 'w') as f:       # for the audit report
    for rid, k, n in sorted(set(INFILL)):
        if country_code(*NODES[n][:2]) in EXCLUDE: continue
        f.write(f"{rid}\t{R[rid]['t'].get('name')}\t{sname(n)}\t{n}\t{country_code(*NODES[n][:2])}\n")
log('infill candidates (infill.tsv)', len({n for _, _, n in INFILL}), 'on', len({rid for rid, _, _ in INFILL}), 'routes')

# ---------------------------------------------------------------- station records: one per place name
for n, (lon, lat, t) in NODES.items():      # readings for Japanese names (translit.ja_latn)
    if KANA.search(t.get('name') or '') or HAN.search(t.get('name') or ''):
        for k in ('name:ja-Latn', 'name:ja_rm', 'name:en'):
            if latin(t.get(k)): ja_word(stn_name(t), stn_name({'name': t[k]})); break
for lon, lat, kind, name, en, pop in PLACES.values():
    if name and latin(en) and (KANA.search(name) or HAN.search(name)): ja_word(re.sub(r'(?:市|区|町|村)$', '', name), en)
NUMS = defaultdict(list)       # pole / platform numbered names ("Banacha 05", "Richmond 1"): base name -> nodes
_POLE = re.compile(r'(.+?\D)\s+0?\d{1,2}[A-Za-z]?$')
for n, (lon, lat, t) in NODES.items():
    if stoplike(t) and t.get('name'):
        m = _POLE.match(sname(n))
        if m and not re.search(r'(?i)(?:terminal|gate|pier|level|halle|ebene|sektor|linie|line|\bt|zone|exit|ausgang|parking|p)$', m.group(1)):
            NUMS[m.group(1)].append(n)
for n, (lon, lat, t) in NODES.items():
    if stoplike(t) and t.get('name') and sname(n) in NUMS: NUMS[sname(n)].append(n)
def pole_free(n, name):
    m = _POLE.match(name) or re.match(r'(.+\d)\s+0\d$', name); t = NODES[n][2]      # also "Bitwy Warszawskiej 1920 03"
    if m and not (t.get('railway') in ('station', 'halt') or t.get('public_transport') == 'station') and (
            re.search(r'\s0\d$', name) or t.get('public_transport') in ('platform', 'stop_position') or t.get('railway') in ('platform', 'stop')) and \
            not re.search(r'(?i)(?:terminal|gate|pier|level|halle|ebene|sektor|linie|line|\bt|zone|exit|ausgang|parking|p|nr|no)$', m.group(1)) and \
            not any(o != n and sname(o) == name and prio(NODES[o][2]) >= 2 and metres(*NODES[n][:2], *NODES[o][:2]) < 300 for o in NUMS.get(m.group(1), ())):
        return m.group(1)       # "Banacha 05", "Richmond 1": a pole or platform of a stop (not of a station so named: Lagos "Mile 2")
    if m and m.group(1) in NUMS and len(NUMS[m.group(1)]) < 5000:
        lon, lat = NODES[n][:2]
        if any(o != n and (sname(o) != name or re.search(r',\s*\d+$|\s0\d$', name)) and metres(lon, lat, *NODES[o][:2]) < 300 for o in NUMS[m.group(1)]):
            return m.group(1).rstrip(' ,')   # another number nearby; a house number or "02" pole even if only its own ("Mile 2", "Dwarka Sector 21" stay)
    return name
_cc = {}
def cc_of(n):
    if n not in _cc: _cc[n] = country_code(*NODES[n][:2])
    return _cc[n]
stations, st_index, rec_mk, rec_pri, rec_ops, rec_at = [], {}, [], [], [], []
def apart(d, pa, A, qa, pb, B, qb):
    """Two station nodes of one name that are two stations: over 250 m apart and of two operators (JR's Uji and Keihan's,
    770 m; Sumiyoshi, Jūjō), or over 400 m and nothing says they are one."""
    if d <= 250 or pa < 2 or pb < 2 or qa & qb: return False
    return not ops_match(A, B) if A and B else d > 400
# stops named after a cross street alone, on parallel lines: 23rd Street (five stations of five subway lines), Bathurst Street on
# Toronto's Queen and King cars, Alexandra Parade on Melbourne's 96 and 86 - one stop only when a line calls at both
NLINES, rec_lines, rec_urb, rec_qid = defaultdict(set), [], [], []
for x_ in R.values():
    for n_ in x_['stops'] + [n for b in x_['bstops'] for n in b]:
        NLINES[n_].add((x_['t'].get('ref') or x_['t'].get('name') or '').lower())
STREET = re.compile(r'(?i)^(?:(?:north|south|east|west|upper|lower|old|new)\s)?[\w\'’.-]+(?:\s[\w\'’.-]+)?\s(?:st|street|ave?|avenue|road|rd|boulevard|blvd|parade|drive|dr|lane|crescent|terrace|parkway|highway)\.?$')
def street_apart(d, name, cc, A, B): return d > 160 and cc in ('US', 'CA', 'AU', 'NZ', 'GB', 'IE') and bool(A) and bool(B) and not A & B and bool(STREET.match(name or ''))
def mode_apart(d, ua, ub, pa, pb, qa, qb):
    """A metro, tram or light rail station and a railway station of one name over 300 m apart (Villanova and Radnor on the
    Paoli and Norristown lines, Rio Tinto of Porto's metro and CP) are two stations unless their tags say one."""
    return d > 300 and ua != ub and not qa & qb and (pa >= 2 and pb >= 2 or bool(qa) and bool(qb))
def node_ids(t): return {t[k] for k in ('wikidata', 'uic_ref') if t.get(k)}
rec_ids = []
RGRID = Grid([], 0.005)
def station_for(nid):
    """Station record of a stop node: the record of the same place name within 400 m (city prefixes, station words and
    platform numbers ignored: "London St Pancras" = "St Pancras International"; 800 m for train stops); else a new record."""
    if nid in st_index: return st_index[nid]
    lon, lat, t = NODES[nid]
    name = pole_free(nid, sname(nid)) if sname(nid) else stn_name({'name': t.get('name:en')})
    mk = mkey(name, lon, lat) if name else ''
    best = None
    if mk:
        best = next((j for d, j in RGRID.near(lon, lat, 400 if is_urban_station(t) else 800) if rec_mk[j] == mk and      # Tokyo's platforms
                     not apart(metres(lon, lat, *rec_at[j]), prio(t), node_ops(t), node_ids(t), rec_pri[j], rec_ops[j], rec_ids[j]) and
                     not street_apart(metres(lon, lat, *rec_at[j]), name, cc_of(nid), NLINES.get(nid), rec_lines[j]) and
                     not mode_apart(metres(lon, lat, *rec_at[j]), is_urban_station(t), rec_urb[j], prio(t), rec_pri[j], node_ids(t), rec_qid[j])), None)
    if best is not None:
        st_index[nid] = best; rec_lines[best] |= NLINES.get(nid, set()); rec_qid[best] |= node_ids(t)
        if prio(t) > rec_pri[best]: rec_urb[best] = is_urban_station(t)
        if prio(t) > rec_pri[best] and name:       # a station node names the record better than a stop position
            s = stations[best]; s[0] = name; s[1] = english_station(name, t, lon, lat, s[8]); rec_pri[best] = prio(t)
            s[2], s[3] = round(lon, 5), round(lat, 5); rec_at[best] = (lon, lat)       # and is where it is
        rec_ops[best] |= node_ops(t) if prio(t) >= 2 else set(); rec_ids[best] |= node_ids(t) if prio(t) >= 2 else set()
        return best
    cc = cc_of(nid)
    j = st_index[nid] = len(stations); rec_lines.append(set(NLINES.get(nid, ()))); rec_urb.append(is_urban_station(t)); rec_qid.append(node_ids(t))
    stations.append([name, english_station(name, t, lon, lat, cc) if name else '', round(lon, 5), round(lat, 5), '', [], [], -1, cc])
    rec_ops.append(node_ops(t) if prio(t) >= 2 else set()); rec_ids.append(node_ids(t) if prio(t) >= 2 else set()); rec_at.append((lon, lat))
    rec_mk.append(mk); rec_pri.append(prio(t)); RGRID.c[(math.floor(lon / RGRID.s), math.floor(lat / RGRID.s))].append((j, lon, lat))
    return j
def conv(seq):
    out = [s for s in map(station_for, seq) if stations[s][0] or stations[s][1]]
    return [s for i, s in enumerate(out) if i == 0 or s != out[i - 1]]
for x in R.values(): x['sids'] = conv(x['stops']); x['branches'] = [b for b in map(conv, x.pop('bstops')) if len(b) >= 2]
for rid in DBG & set(R): print('  DBG sids', rid, [(s, stations[s][0]) for s in R[rid]['sids']], R[rid]['branches'])
def rsids(x): return x['sids'] + [s for b in x.get('branches', []) for s in b]
SERVED = {s for x in R.values() if len(set(x['sids'])) >= 2 for s in rsids(x)}
MAJOR = {s for x in R.values() if x['exp'] and len(set(x['sids'])) >= 2 for s in x['sids']}
# long-distance trains (ends 300+ km apart) in countries where they are most of the mapped services (India, Pakistan, ...):
# a railway line whose stations only they call at is not already a line of the map (Rajdhanis on the Lucknow - Varanasi line)
def _span(x): return metres(*stations[x['sids'][0]][2:4], *stations[x['sids'][-1]][2:4]) if len(x['sids']) >= 2 else 0
SERVED_LOCAL = {s for x in R.values() if len(set(x['sids'])) >= 2 and _span(x) < 300000 for s in rsids(x)}
_ex = defaultdict(lambda: [0, 0])
for x in R.values():
    if x['mode'] == 'train' and len(x['sids']) >= 2: e = _ex[stations[x['sids'][0]][8]]; e[0] += 1; e[1] += _span(x) >= 300000
EXPRESSY = {cc for cc, (n, k) in _ex.items() if n >= 20 and k > 0.5 * n}
def covered(s): return s in SERVED_LOCAL or s in SERVED and stations[s][8] not in EXPRESSY
# pass 2: expresses and long-distance trains with 0-3 stop members -> their stops plus the stations on their track other
# long-distance trains stop at (or on high-speed track), and the stations at its ends; failing that, served stations,
# then all stations (track no other service uses: El Chepe; also on 80+ km stretches without a picked station)
n2 = Counter()
TRAIN_SERVED = {s for x in R.values() if x['mode'] == 'train' and len(set(x['sids'])) >= 2 for s in x['sids']}
for rid, x in R.items():
    if not x['cand']: continue
    tr = PASS2.pop(rid); cand = x['cand']; have = set(x['stops'])
    def keep(n, major):
        w = nearest_main(n)[1]
        return n in have or station_for(n) in major or NODES[n][2].get('railway') == 'station' and w is not None and fast_way(WAYS[w][0])
    pick = [(n, p) for n, p in cand if keep(n, MAJOR)]
    if len(pick) < 3: pick = [(n, p) for n, p in cand if keep(n, TRAIN_SERVED)]
    if len(pick) < 3: pick = [(n, p) for n, p in cand if NODES[n][2].get('railway') == 'station' and active(NODES[n][2])]    # no other service there
    edges = sorted([0.0, tr.L] + [p for n, p in pick if NODES[n][2].get('railway') == 'station' or n not in have]); gaps = [(a, b) for a, b in zip(edges, edges[1:]) if b - a > 80000]
    pick += [(n, p) for n, p in cand if any(a < p < b for a, b in gaps) and NODES[n][2].get('railway') == 'station' and
             active(NODES[n][2]) and (n, p) not in pick]      # nor on a long stretch of it (Sousse - Sfax - Gabès)
    pick += [(n, p) for n, p in cand if n in ADD_KEEP.get(rid, ()) and (n, p) not in pick]
    if rid in DBG: print('  DBG pass 2', rid, 'gaps', gaps, 'picked', [(sname(n), round(p / 1000)) for n, p in sorted(pick, key=lambda a: a[1])])
    for n, p in (cand[0], cand[-1]):
        if min(p, tr.L - p) < 2000 and (n, p) not in pick: pick.append((n, p))
    for p, (lon, lat) in ((0.0, tr.P[0]), (tr.L, tr.P[-1])):      # a served terminus beside the track's end (Madrid Atocha)
        if not any(abs(q - p) < 2000 for _, q in pick):
            e = next((n for d, n in SGRID.near(lon, lat, 1000) if mode_ok(NODES[n][2], 'train') and station_for(n) in TRAIN_SERVED), None)
            if e is not None: pick.append((e, p))
    got = {n for n, _ in pick}
    if x['stops']:
        tt, dd = tr.locate([NODES[n][:2] for n in x['stops']])
        pick += [(n, p) for n, p, d in zip(x['stops'], tt.tolist(), dd.tolist()) if n not in got and d <= 1000]
    pick.sort(key=lambda a: a[1])
    s0 = x['stops'][0] if x['stops'] else None
    x['stops'] = [n for n, _ in pick]
    if s0 is not None and s0 in x['stops'][len(x['stops']) // 2 + 1:]: x['stops'] = x['stops'][::-1]
    x['sids'] = conv(x['stops'])
    if len(set(x['sids'])) >= 2:
        x['ways'] = trim(x['ways'], tr, pick[0][1], pick[-1][1]); n2['filled'] += 1
    else: n2['under 2 stops'] += 1; drop_log('express without stops', rid, x['t'].get('name'))
for rid, ns in ADD_KEEP.items():     # ref/add_stops.json on a line without stops of its own: put in where they add the least distance
    x = R.get(rid)
    if not x or len(x['stops']) < 2: continue        # (a railway relation: the fallback adds them)
    for n in ns:
        if n not in NODES or station_for(n) in x['sids']: continue
        q = NODES[n][:2]; P = [NODES[s][:2] for s in x['stops']]
        k = min([(metres(*q, *P[0]), 0), (metres(*q, *P[-1]), len(P))] +
                [(metres(*P[i], *q) + metres(*q, *P[i + 1]) - metres(*P[i], *P[i + 1]), i + 1) for i in range(len(P) - 1)])[1]
        x['stops'] = x['stops'][:k] + [n] + x['stops'][k:]
        x['sids'] = conv(x['stops']); print('  add_stops: put in', rid, NODES[n][2].get('name'), k, len(x['stops']))
for rid in [rid for rid, x in R.items() if len(set(x['sids'])) < 2]:
    if R[rid]['n0'] >= 2 or R[rid]['ways']: drop_log('under 2 stations', rid, R[rid]['t'].get('name'))
    del R[rid]
log('pass 2', dict(n2), 'routes with 2+ stations', len(R), 'station records', len(stations))
LST = {rid: {st_index[n] for n in LISTED.get(rid, ()) if (rid, n) not in GUESSED and n in st_index} for rid in R}   # its own stops, not guessed
del LISTED, PASS2
for x in R.values(): x['cand'] = None

# ---------------------------------------------------------------- FALLBACK: railway lines where services are not mapped
# route=railway relations (and route=train relations that map a railway line: timetable numbers, "Ligne de … à …") become
# lines when they are not freight / closed, 3+ stations with passenger evidence lie on their own track (a station counts
# when its nearest main line is the relation's), and service lines miss a stretch of them (under 50% served, or under
# 80% with 3 unserved stations in a row); where a country's services are mapped, half its stations need more than a
# public_transport tag (the rest are freight lines). A partly served trunk line (200+ stations or 1500+ km) gives only its
# unserved stretches (3+ stations, with the served stations at their ends). High-speed infrastructure relations
# (Shinkansen, THSR) are anchors: always a line, and their services join them.
ANCHOR = re.compile(r'新幹線|Shinkansen|高速鐵路|高速铁路|고속철도|高鐵', re.I)
def infra_freight(t, ways):
    if t.get('usage') in ('freight', 'industrial', 'military', 'tourism') or t.get('railway:traffic_mode') == 'freight' or t.get('passenger') == 'no': return True
    if FREIGHT.search(' '.join(t.get(k, '') for k in ('name', 'name:en', 'alt_name', 'official_name', 'description'))) or FREIGHT_OP.search(t.get('operator', '')): return True
    L = [(way_len(w), WAYS[w][0]) for w in ways]; tot = sum(l for l, _ in L) or 1
    return sum(l for l, wt in L if wt.get('usage') in ('freight', 'industrial') or wt.get('railway:traffic_mode') == 'freight') > 0.5 * tot
def evidence(n):
    """Signs that passengers use a station: a service stops there, or it is tagged as a public transport station."""
    t = NODES[n][2]
    return n in CONF_T or station_for(n) in SERVED or t.get('public_transport') in ('station', 'stop_position') or t.get('train') == 'yes' or \
        bool(t.get('uic_ref')) or t.get('railway') == 'station' and bool(t.get('wikidata'))
def strong(s, n):
    """More than a bulk-tagged public_transport=station: a service stops there, or train=yes, codes, wikidata, an operator."""
    t = NODES[n][2]
    return n in CONF_T or s in SERVED or t.get('train') == 'yes' or any(t.get(k) for k in ('uic_ref', 'railway:ref', 'wikidata', 'operator', 'network'))
MAPPED = Counter(stations[s][8] for s in TRAIN_SERVED)      # countries whose train services are mapped (30+ stations)
KEY_WAYS = defaultdict(set)
for w, (t, c, refs) in WAYS.items():
    if is_main(t) and t.get('name'): KEY_WAYS[re.sub(r'\s|\(.*?\)', '', t['name']).lower()].add(w)
def grow(ways, name):
    """Extend along connected main-line ways carrying the line's name (relations often miss stretches of their line)."""
    same = KEY_WAYS.get(re.sub(r'\s|\(.*?\)', '', name or '').lower())
    if not same or len(same) > 20000: return ways
    node_ways = defaultdict(list)
    for w in same:
        for n in WAYS[w][2].tolist(): node_ways[n].append(w)
    have = set(ways); frontier = [n for w in ways for n in WAYS[w][2].tolist()]
    while frontier:
        for w in node_ways.get(frontier.pop(), ()):
            if w not in have: have.add(w); frontier.extend(WAYS[w][2].tolist())
    return sorted(have)
USED = {w for x in R.values() for w in x['ways']}
_cg = Grid(((n, *NODES[n][:2]) for n in CONF_T), 0.003)
def conf_on(ways):
    """How many confirmed train stations no service stops at yet lie on these ways (within ~120 m)."""
    if not CONF_T or not ways: return 0
    P, _ = samples(ways, 0.0015); cs = {(math.floor(x / 0.003) + i, math.floor(y / 0.003) + j) for x, y in P.tolist() for i in (-1, 0, 1) for j in (-1, 0, 1)}
    ns = sorted({n for c in cs for n, _, _ in _cg.c.get(c, ())})
    if not ns: return 0
    d = NearIdx(P, 0.003).near([NODES[n][:2] for n in ns])[1]
    return len({station_for(n) for n, x in zip(ns, d.tolist()) if x <= 150} - SERVED)
# ---------------------------------------------------------------- track that no relation maps
# Where train services are mostly unmapped (India, Pakistan, much of Africa and Asia: under 60% of the country's main-line
# track is used by passenger service relations), railway lines that no route relation covers become synthetic railway
# relations - connected main-line ways of one name ("Varanasi–Sultanpur–Lucknow line"), and connected unnamed stretches away
# from mapped track - and the fallback below judges them like the mapped ones (stations with passenger evidence, freight
# names, lines services already cover).
_inrel = {w for r in RELS.values() if r['tags'].get('type') == 'route' for typ, w, role in r['members'] if typ == 'w'}
_ccg = {}
def _wcc(w):
    c = WAYS[w][1][len(WAYS[w][1]) // 2]; k = (round(float(c[0]), 1), round(float(c[1]), 1))
    if k not in _ccg: _ccg[k] = country_code(*k)
    return _ccg[k]
_tot, _cov = Counter(), Counter()
for w in MAIN_W:
    cc = _wcc(w); _tot[cc] += way_len(w)
    if w in USED: _cov[cc] += way_len(w)
# (not in the Americas: unmapped track there is freight, named after the railway company that runs it - "FC Roca",
# "Ferrovia Centro-Atlântica" - an audit found every synthetic line there wrong)
AMERICAS = {'AR', 'BO', 'BR', 'BZ', 'CA', 'CL', 'CO', 'CR', 'CU', 'DO', 'EC', 'GF', 'GT', 'GY', 'HN', 'HT', 'JM', 'MX', 'NI', 'PA', 'PE', 'PR',
            'PY', 'SR', 'SV', 'TT', 'US', 'UY', 'VE'}
SPARSE = {cc for cc in _tot if cc not in EXCLUDE and cc not in AMERICAS and _cov[cc] < 0.6 * _tot[cc]}
# (also Italy, whose regional services OSM mostly leaves unmapped: the Adriatic line, Cagliari - Golfo Aranci, the Pontremolese;
# elsewhere in Europe and Russia unmapped track with stations is closed to passengers, freight (Bovanenkovo, the Magistrala
# Węglowa) or heritage, as an audit of every country's unused main-line track found)
SYN_CC = SPARSE | {'IT'}
_free = [w for w in MAIN_W if w not in _inrel and (_wcc(w) in SYN_CC or (FORCE_WAYS or CONF_T) and _wcc(w) not in EXCLUDE) and
         WAYS[w][0].get('usage') not in ('industrial', 'military', 'test', 'tourism')]
_mapped = [w for w in MAIN_W if w in _inrel]
_mc = np.unique(cells(*samples(_mapped, 0.0005)[0].T)) if _mapped else np.zeros(0, np.int64)
def _key(w): return re.sub(r'\s|\(.*?\)', '', WAYS[w][0].get('name') or '').lower()
_un = [w for w in _free if not _key(w)]      # unnamed: the second track of a mapped line when most of it lies in mapped cells
_near = set()
if _un:
    pts, wi = samples(_un, 0.0005)
    hit = np.isin(cells(*pts.T), _mc)
    share = np.bincount(wi, weights=hit, minlength=len(_un)) / np.maximum(np.bincount(wi, minlength=len(_un)), 1)
    _near = {w for w, f in zip(_un, share.tolist()) if f > 0.6 and w not in FORCE_WAYS}
_par = {}
def _f(x):
    while _par.get(x, x) != x: _par[x] = _par.get(_par[x], _par[x]); x = _par[x]
    return x
_by_node = defaultdict(list)
_free = [w for w in _free if w not in _near]
_ff = set(_free)
if FORCE_WAYS: log('forced ways', len(FORCE_WAYS), 'not free (in a route relation, not main line):', sorted(w for w in FORCE_WAYS if w in WAYS and w not in _ff)[:80])
_fw = {w for w in FORCE_WAYS if w in WAYS and w not in _ff}      # forced track in a railway relation: that relation (a line's,
for rid, r in RELS.items():                                       # not a whole network's: under 400 ways)
    t = r['tags']
    if rid in DROP or t.get('type') != 'route' or not (t.get('route') == 'railway' or rid in INFRA_T): continue
    ws = [x for typ, x, role in r['members'] if typ == 'w']
    hit = next((x for x in ws if x in _fw), None)
    if hit and len(ws) < 400 and open_share(r) >= 0.9 and not re.search(r'(?i)construct|proposed|planned|projet|projekt', t.get('name', '')):
        FORCE_FB.setdefault(rid, FORCE_FB[-hit])
log('forced relations', len(FORCE_FB))
for w in _free:
    for n in (WAYS[w][2][0], WAYS[w][2][-1]): _by_node[(int(n), _key(w))].append(w)
for ws in _by_node.values():
    for w in ws[1:]: _par[_f(w)] = _f(ws[0])
def _wild(w):       # a stretch whose name is not its line's: unnamed, or a bridge / tunnel ("Galleria Monte Totila")
    t = WAYS[w][0]
    return not _key(w) or t.get('bridge', 'no') not in ('no', '') or t.get('tunnel', 'no') not in ('no', '')
_wp = {}
def _g(x):
    while _wp.get(x, x) != x: _wp[x] = _wp.get(_wp[x], _wp[x]); x = _wp[x]
    return x
_wl = [w for w in _free if _wild(w)]
_wn = defaultdict(list)
for w in _wl:
    for n in (int(WAYS[w][2][0]), int(WAYS[w][2][-1])): _wn[n].append(w)
for ws in _wn.values():
    for w in ws[1:]: _wp[_g(w)] = _g(ws[0])
_runs = defaultdict(list)
for w in _wl: _runs[_g(w)].append(w)
_named_at = defaultdict(set)      # node -> names of the named free ways ending there
for w in _free:
    if not _wild(w):
        for n in (int(WAYS[w][2][0]), int(WAYS[w][2][-1])): _named_at[n].add(_key(w))
njoin = 0
for run in _runs.values():        # a run between two stretches of one name (or a short one at its end) joins that line
    touch = defaultdict(set)
    for w in run:
        for n in (int(WAYS[w][2][0]), int(WAYS[w][2][-1])):
            for k in _named_at.get(n, ()): touch[k].add(n)
    if len(touch) != 1: continue
    k, nodes = next(iter(touch.items()))
    if len(nodes) < 2 and sum(map(way_len, run)) > 2000: continue
    a = next(x for n in nodes for x in _by_node[(n, k)])
    for w in run: _par[_f(w)] = _f(a)
    njoin += 1
_comp = defaultdict(list)
for w in _free: _comp[_f(w)].append(w)
def _ends(ws):
    """Dead ends of connected ways: 2 on a line, many on a network ("FC Roca": a railway company's whole network)."""
    ep = Counter(int(n) for w in ws for n in (WAYS[w][2][0], WAYS[w][2][-1]))
    inner = set(np.concatenate([WAYS[w][2][1:-1] for w in ws]).tolist())
    return sum(1 for n, k in ep.items() if k == 1 and n not in inner)
nsyn, nnet = 0, 0
for ws in _comp.values():         # id: minus its lowest way id (stable across builds; drops.json names one of its ways)
    forced = any(w in FORCE_WAYS for w in ws)
    if sum(map(way_len, ws)) < (2000 if forced else 3000 if CONF_T else 8000): continue
    timed = not forced and conf_on(ws) >= 2            # trains stop at two stations or more of it that no service on the map serves
    if not forced and not timed and (sum(map(way_len, ws)) < 8000 or Counter(_wcc(w) for w in ws).most_common(1)[0][0] not in SYN_CC): continue
    if not forced and (sum(map(way_len, ws)) > 1.2e6 or _ends(ws) > (20 if timed else 6)): nnet += 1; continue
    if forced: FORCE_FB[-min(ws)] = next(FORCE_FB[-w] for w in ws if w in FORCE_WAYS)
    name = Counter()
    for w in ws:
        if WAYS[w][0].get('name') and not _wild(w): name[WAYS[w][0]['name']] += way_len(w)
    name = name.most_common(1)
    why = next((DROP_WAYS[w] for w in ws if w in DROP_WAYS), None)
    if why: DROP[-min(ws)] = why
    if any(-w in TOUR for w in ws): TOUR.add(-min(ws))
    nsyn += 1; RELS[-min(ws)] = {'tags': {'type': 'route', 'route': 'railway', 'name': name[0][0] if name else '', '_synthetic': '1'},
                                 'members': [('w', w, '') for w in ws]}
log('synthetic railway relations from unmapped track', nsyn, '(', len(SPARSE), 'sparse countries;', nnet, 'networks left out;', njoin, 'bridge / tunnel / unnamed runs joined )')
# track of services an audit dropped as not running (closed, suspended, freight, tourist): a railway relation along it is no
# passenger line either (Cape Town - De Aar under the suspended Shosholoza Meyl, the Main South Line under Dunedin's excursions)
_DW = set()
for rid, why in DROP.items():
    r = RELS.get(rid)
    if rid > 0 and r and r['tags'].get('type') == 'route' and r['tags'].get('route') == 'train' and \
            not re.search(r'(?i)dup|artefact|artifact|fragment|stub|historic|partial|corridor', why):
        _DW.update(x for typ, x, role in r['members'] if typ == 'w')
TT_COMPLETE = set('NO SE DK FI EE LV LT PL DE FR BE NL LU CH AT CZ SK HU SI HR RO BG PT ES GB IE JP'.split())       # countries whose timetables are whole
_rt = None
def runs_past(A, B):
    """A timetabled train calls at a station of A and at one of B (so it runs between them, past the closed ones)."""
    global _rt
    if _rt is None:
        _rt = defaultdict(set)
        for i, (fam, sh, lg, ag, trips, ns) in enumerate(TIMETABLE):
            if fam != 'rail': continue
            for n in ns:
                if n in NODES: _rt[station_for(n)].add(i)
    a, b = (set().union(*(_rt[s] for s in q)) for q in (A, B))
    return not a or not b or bool(a & b)         # (no timetable knows one side: nothing can be said)
FB, nfb = [], Counter()        # fallback lines: dict(rid, t, stops (records), branches, ways, anchor)
ORPHAN = []                    # (served station, station no service stops at, served station) along a railway line
for rid in [rid for rid, r in RELS.items() if r['tags'].get('type') == 'route' and r['tags'].get('route') == 'railway'] + INFRA_T:
    r = RELS[rid]; t = r['tags']
    ways = [w for typ, w, role in r['members'] if typ == 'w' and w in WAYS and is_main(WAYS[w][0])]
    anchor = bool(ANCHOR.search(t.get('name', '') + t.get('name:en', ''))) or t.get('service') == 'high_speed'
    if not ways or sum(map(way_len, ways)) < 2000: continue
    if rid in DROP:
        nfb['audit'] += 1; drop_log('fallback audit ' + DROP[rid], rid)
        if conf_on(ways) >= 3: print('  dropped by an audit, but timetables serve its stations:', rid, t.get('name'), conf_on(ways), '|', DROP[rid][:120])
        continue
    forced = rid in FORCE_FB
    if not forced and (lifecycle(t) or open_share(r) < 0.5 or rid in DENY): nfb['closed'] += 1; continue
    if not forced and (infra_freight(t, ways) or junk(t)) and conf_on(ways) < 3: nfb['freight / junk'] += 1; drop_log('fallback freight / junk', rid, t.get('name'), infra_freight(t, ways), junk(t)); continue
    if not forced and not anchor and sum(way_len(w) for w in ways if w in _DW) > 0.5 * sum(map(way_len, ways)):
        nfb['dropped service track'] += 1; drop_log('fallback on a dropped service track', rid, t.get('name')); continue
    c = WAYS[ways[len(ways) // 2]][1]; rcc = country_code(*c[len(c) // 2])
    if rcc in EXCLUDE: continue
    if rid > 0: ways = grow(ways, t.get('name'))    # (a synthetic relation already has all its unmapped track of that name: growing
    tr = track(ways) if rid not in DBG else Track(ways, True)       # it over mapped track makes "FC Roca" a 1,700 km line)
    if tr is None: continue
    own = [snap(ref, 'train') for typ, ref, role in r['members'] if typ == 'n']
    own = [s for s in own if s is not None and active(NODES[s][2]) and (evidence(s) or forced) and not is_urban_station(NODES[s][2])]
    # (a relation that lists its stops by name has them all, light rail stations and halts without tags of use too: Kotoden's Hara,
    # Keihan's Otani)
    nm = [(ref, snap(ref, 'train')) for typ, ref, role in r['members'] if typ == 'n' and ref in NODES and NODES[ref][2].get('name') and
          (STOP_ROLE.search(role) or role == 'halt') and not DEAD_ROLE.match(role)]
    nm = [s for ref, s in nm if s is not None and s not in own and active(NODES[s][2]) and skey(sname(s)) == skey(sname(ref))]
    if len(nm) + len(own) >= 3: own += nm
    listed = set(own) if len(own) >= 5 else set()
    own += [n for n in ADD_ALL.get(rid, ()) if n in NODES and n not in own]      # ref/add_stops.json
    ev = evidence if not forced else (lambda n: evidence(n) or bool(NODES[n][2].get('name')) and NODES[n][2].get('railway') in ('station', 'halt'))
    got = {n: p for n, p in along(ways, 'train', tr, ev, strict=anchor)} if not (anchor and len(own) >= 2) else {}
    for s in own:          # its own station members (all a high-speed line has, when it lists them), stations at its ends
        if s not in got:
            p, d = tr.locate([NODES[s][:2]])
            if d[0] < 500: got[s] = float(p[0])
    for end, p in ((tr.P[0], 0.0), (tr.P[-1], tr.L)):
        n = next((n for d, n in SGRID.near(float(end[0]), float(end[1]), 500) if mode_ok(NODES[n][2], 'train') and active(NODES[n][2]) and ev(n)), None)
        if n is not None and n not in got: got[n] = p
    if len(listed) >= 0.7 * len(got):         # it lists its stops: another station beside one of them is another railway's (JR's Shido by
        for n in [n for n in got if n not in listed and skey(sname(n)) not in {skey(sname(x)) for x in listed}]:      # Kotoden's)
            if any(metres(*NODES[n][:2], *NODES[x][:2]) < 400 for x in listed): del got[n]
    jn_add = []                 # (added to the line's stops once it is taken: they count for none of the tests below)
    # (railway relations where services are sparsely mapped: in Europe a railway relation ends where its line does)
    if not anchor and (rid < 0 or forced or rcc in SPARSE):   # track that ends where it meets another line, away from any
        k = max(1, len(tr.P) // 4)  # station (a branch mapped up to the junction's points): that line's station at the junction (within 6 km, a station a
                                    # service stops at, beyond the end, not back along the track) ends it. Unmapped track
                                    # that runs into mapped track ends there, often a station short of the junction: when its
                                    # end station has no service, the served station beyond it (within 12 km) ends it
        for end, p, inner in ((tr.P[0], 0.0, tr.P[k]), (tr.P[-1], tr.L, tr.P[-1 - k])):
            at = [n for n, q in got.items() if abs(q - p) < 600]
            if any(covered(station_for(n)) for n, q in got.items() if abs(q - p) < 1500): continue     # it ends at a served
            e, i_ = (float(end[0]), float(end[1])), (float(inner[0]), float(inner[1]))              # station (a big one's node
                                                                                                   # can be 1 km from the track)
            ck = int(cells(np.array([e[0]]), np.array([e[1]]))[0]); j = int(np.searchsorted(_mc, ck))     # (binary search)
            if rid < 0 and j < len(_mc) and int(_mc[j]) == ck and not any(covered(station_for(n)) for n in at): reach = 12000
            elif at: continue
            else: reach = 6000
            for d, n in SGRID.near(*e, reach):
                if n in got or not (mode_ok(NODES[n][2], 'train') and active(NODES[n][2]) and NODES[n][2].get('name')): continue
                if metres(*NODES[n][:2], *i_) <= metres(*e, *i_): continue
                if not covered(station_for(n)): continue
                jn_add.append((n, p)); break
    rec = {}
    for n, p in sorted(got.items(), key=lambda a: a[1]):
        s = station_for(n)
        if stations[s][0] and s not in rec: rec[s] = (p, n)
    if rid in DBG: print('  DBG fallback', rid, t.get('name'), len(ways), 'ways', len(got), 'stations', len(rec), 'records', [stations[s][1] for s in rec][:20])
    # a two-station line (Hakata-Minami, Seibuen, Nissei): both stations in use, one of them on no service, a line's own relation
    two = len(rec) == 2 and rid > 0 and not anchor and sum(covered(s) for s in rec) == 1 and all(strong(s, n) for s, (p, n) in rec.items()) and \
        bool(t.get('operator') or t.get('network') or t.get('wikidata')) and t.get('service') not in ('siding', 'spur', 'yard') and tr.L < 40000
    if len(rec) < (2 if forced or two else 3): nfb['under 3 stations'] += 1; drop_log('fallback under 3 stations', rid, t.get('name')); continue
    if two: nfb['two stations'] += 1; print('  two-station line:', rid, t.get('name'), '|', ' – '.join(stations[s][0] for s in rec), stations[next(iter(rec))][8])
    served, prev = sum(covered(s) for s in rec) / len(rec), None
    run = best = 0
    for s in rec: run = 0 if covered(s) else run + 1; best = max(best, run)
    if rid in DBG: print('  DBG fallback served', round(served, 2), 'unserved run', best, [stations[s][0] for s in rec if not covered(s)][:12])
    if not anchor and not forced and not (served < 0.5 or served < 0.8 and best >= 3):
        nfb['duplicates services'] += 1; run = []         # its few stations no service stops at, and the served ones around them
        for s in rec:
            if not covered(s): run.append(s); continue
            if run and prev is not None: ORPHAN.append((prev, [x for x in run if strong(x, rec[x][1])], s))
            prev, run = s, []
        continue
    if not anchor and not forced and MAPPED[stations[next(iter(rec))][8]] >= 30 and sum(strong(s, n) for s, (p, n) in rec.items()) < 0.5 * len(rec):
        nfb['no passenger evidence'] += 1; drop_log('fallback without passenger evidence', rid, t.get('name')); continue
    # stations off the main path (a second branch of the relation) -> a branch from the nearest main station
    pts = [NODES[n][:2] for p, n in rec.values()]; _, dd = tr.locate(pts)
    main = [s for (s, (p, n)), d in zip(rec.items(), dd.tolist()) if d <= 1000]
    off = [(s, n) for (s, (p, n)), d in zip(rec.items(), dd.tolist()) if d > 1000]
    branches = []
    if len(off) >= 2 and len(main) >= 2:
        far = [w for w, m in zip(ways, tr.locate([WAYS[w][1][len(WAYS[w][1]) // 2] for w in ways])[1].tolist()) if m > 1000]
        tb = Track(far) if far else None
        if tb is not None and tb.ok:
            pb, _ = tb.locate([NODES[n][:2] for s, n in off]); o = [off[i][0] for i in np.argsort(pb)]
            a, b = stations[o[0]][2:4], stations[o[-1]][2:4]
            ja = min(main, key=lambda s: metres(*stations[s][2:4], *a)); jb = min(main, key=lambda s: metres(*stations[s][2:4], *b))
            branches = [[ja] + o] if metres(*stations[ja][2:4], *a) <= metres(*stations[jb][2:4], *b) else [[jb] + o[::-1]]
    # one listed station off the main path (Numanohata, 2 km past the end of the Chitose Line's own track): past the end, or a branch
    if len(main) >= 2:
        for x, n in off:
            if n not in own or any(x in b for b in branches): continue
            D = lambda a, b: metres(*stations[a][2:4], *stations[b][2:4]); j = off_main(main, x, D)
            if D(j, x) > 30000: continue
            if j == main[-1]: main.append(x)
            elif j == main[0]: main.insert(0, x)
            else: branches.append([j, x])
    if len(main) < (2 if forced or two else 3): continue
    g = [metres(*stations[x][2:4], *stations[y][2:4]) for x, y in zip(main, main[1:])]
    if not anchor and not branches and len(g) >= 5 and np.median(g) < 5000:      # an end station far out past a dense line (DL&W
        while len(main) > 3 and g[-1] > max(50000, 20 * np.median(g)): main, g = main[:-1], g[:-1]    # Mainline: Hackettstown, then
        while len(main) > 3 and g[0] > max(50000, 20 * np.median(g)): main, g = main[1:], g[1:]       # Scranton's trolley museum)
    # a long line its services mostly cover (Trans-Siberian; St Petersburg - Warsaw, services at 80%+ of its 100+ stations): whole or
    # not at all (the Czech corridors, services at 3/4 of their stations, stay: their local stops are on no other line); its stations
    # no service stops at go into the services that call at the served stations on either side of them
    if not anchor and ((len(main) > 200 or tr.L > 1.5e6) and served >= 0.5 or len(main) > 100 and served >= 0.8):
        for q in [main] + branches:
            cur, prev = [], None
            for s in q:
                if not covered(s): cur.append(s); continue
                if cur and prev is not None: ORPHAN.append((prev, [x for x in cur if strong(x, rec[x][1])], s))
                prev, cur = s, []
        nfb['long line served'] += 1; drop_log('fallback long line served', rid, t.get('name'), len(main), round(served, 2)); continue
    # stations taken off between two that stay, and no timetabled train that calls on both sides: the track between has no trains
    shut_ = [k + 1 for k, (x, y) in enumerate(zip(main, main[1:])) if [stations[x][0], stations[y][0]] in _cut or [stations[y][0], stations[x][0]] in _cut] \
        if (_cut := _nj.get('cut', {}).get(str(rid))) else []       # (checked by hand: ref/nodes.json "cut" {relation: [[stop, next stop], ...]})
    if GONE and rid > 0 and not anchor and not forced and stations[main[0]][8] in TT_COMPLETE:
        lo, hi = tr.P.min(0) - 0.004, tr.P.max(0) + 0.004; gone = [k for k, v in GONE.items() if lo[0] <= v[0] <= hi[0] and lo[1] <= v[1] <= hi[1]]
        if gone:
            gp, gd = tr.locate([GONE[k][:2] for k in gone]); gp = [p for p, d in zip(gp.tolist(), gd.tolist()) if d < 250]
            for k, (x, y) in enumerate(zip(main, main[1:])):
                if any(min(rec[x][0], rec[y][0]) < p < max(rec[x][0], rec[y][0]) for p in gp) and k + 1 not in shut_ and not runs_past(main[max(0, k - 7):k + 1], main[k + 1:k + 9]): shut_.append(k + 1)
            shut_.sort()
            if shut_: nfb['cut where no train runs'] += len(shut_); print('  cut:', rid, t.get('name'), [f'{stations[main[k - 1]][0]} | {stations[main[k]][0]}' for k in shut_])
    cuts = [k + 1 for k, (x, y) in enumerate(zip(main, main[1:])) if not anchor and any(b - a > 100000 and min(rec[x][0], rec[y][0]) <= a and
                                                                                     b <= max(rec[x][0], rec[y][0]) for a, b in tr.gaps)]
    cuts = sorted(set(cuts) | set(shut_))
    if cuts:        # a relation whose pieces lie far apart (Howrah-Nagpur-Mumbai line): a line per piece of 3+ stations, the
        runs = [(0, q) for q in (main[x:y] for x, y in zip([0] + cuts, cuts + [len(main)])) if len(q) >= 3 or shut_ and len(q) == 2 and not all(covered(s) for s in q)] + \
               [(1, q) for q in branches if len(q) >= 3]
        if shut_: runs = [r for r in runs if not all(covered(s) for s in r[1])]
        if not runs: continue
        far = [w for w, m in zip(ways, tr.locate([WAYS[w][1][len(WAYS[w][1]) // 2] for w in ways])[1].tolist()) if m > 1000]
        big = max(runs, key=lambda r: len(r[1]), default=None)         # longest named as the relation (Inlandsbanan)
        for k, q in runs:
            (a, b), _ = tr.locate([stations[q[0]][2:4], stations[q[-1]][2:4]])
            FB.append({'rid': rid, 't': t if q is big[1] else dict(t, **{'name': '', 'name:en': '', 'ref': ''}), 'stops': q, 'branches': [],
                       'ways': trim(ways, tr, min(a, b), max(a, b)) if k == 0 else far, 'anchor': False})
        nfb['split at a gap'] += len(runs); continue
    (a, b), _ = tr.locate([stations[main[0]][2:4], stations[main[-1]][2:4]])
    for n, p in jn_add:         # the junction stations beyond its ends
        s = station_for(n)
        if s in main or not stations[s][0]: continue
        e = main[0] if p < 0.5 * tr.L else main[-1]
        if min(main, key=lambda x: metres(*stations[x][2:4], *stations[s][2:4])) != e: continue      # a spur halfway (Samarkand - Bukhara: Kattaqo'rg'on)
        main = [s] + main if p < 0.5 * tr.L else main + [s]; nfb['junction end'] += 1
    FB.append({'rid': rid, 't': t, 'stops': main, 'branches': branches, 'ways': trim(ways, tr, min(a, b), max(a, b)) if not branches else ways,
               'anchor': anchor})
    nfb['anchor' if anchor else 'added'] += 1
log('fallback railway relations', dict(nfb))
_fg = {x['rid'] for x in FB if x['rid'] in FORCE_FB}
log('forced lines', len(_fg), 'of', len(FORCE_FB), 'forced relations and ways; not made:', sorted(k for k in FORCE_FB if k not in _fg and k > 0)[:60])

# ---------------------------------------------------------------- RAILWAY LINES THAT STOP SHORT OF THE NEXT
# Where services are little mapped a trunk line comes in pieces (Yangon - Mandalay in eight, the Transgabonais in four): a name that
# changes, a stretch of three stations nobody tagged. From an end of such a line whose station no other line has, open track that no
# line draws is followed (45 km at most, onwards, in the same country) to the next station on the map, and the line runs on to it;
# two pieces of unmapped track that then meet end to end, one straight on from the other, are one line.
def bridge_ends():
    CC = SPARSE | set('IN CZ SK PL RO HU MD SI HR'.split()); FC = 0.0008; nb, nm_ = 0, 0
    F = [f for f in FB if not f['anchor'] and f['rid'] not in EXACT and str(f['rid']) not in _nj.get('cut', {}) and len(f['stops']) >= 2 and any(w in WAYS for w in f['ways']) and stations[f['stops'][0]][8] in CC]
    if not F: return
    cc_ = {stations[f['stops'][0]][8] for f in F}
    fc = lambda P: np.floor(P[:, 0] / FC).astype(np.int64) * 1000000 + np.floor(P[:, 1] / FC).astype(np.int64)
    N9 = np.array([a * 1000000 + b for a in (-1, 0, 1) for b in (-1, 0, 1)], np.int64)
    bad = {x for rid, why in DROP.items() if rid in RELS and not re.search(r'(?i)dup|artefact|artifact|fragment|stub|partial|corridor', why)
           for typ, x, role in RELS[rid]['members'] if typ == 'w' and rid > 0} | set(DROP_WAYS)
    bad -= {w for f in FB for w in f['ways']}
    E = [w for w in MAIN_W if w not in bad and _wcc(w) in cc_ and WAYS[w][0].get('usage') not in ('industrial', 'military', 'test', 'tourism', 'freight')
         and WAYS[w][0].get('railway:traffic_mode') != 'freight']
    if not E: return
    ref = np.concatenate([WAYS[w][2] for w in E]); u, c = np.unique(ref, return_counts=True)
    key = set(u[c > 1].tolist()) | {int(n) for w in E for n in (WAYS[w][2][0], WAYS[w][2][-1])}; del ref, u, c
    at_ = {}        # (two way ends at one point that share no node: one node)
    same = {int(WAYS[w][2][z]): at_.setdefault((round(float(WAYS[w][1][z][0]), 6), round(float(WAYS[w][1][z][1]), 6)), int(WAYS[w][2][z])) for w in E for z in (0, -1)}
    ed, adj, pos = [], defaultdict(list), {}
    for w in E:
        n, c = [same.get(x, x) for x in WAYS[w][2].tolist()], WAYS[w][1]
        d = np.r_[0, np.cumsum(np.hypot(np.diff(c[:, 0]) * np.cos(np.radians(c[:-1, 1])), np.diff(c[:, 1])) * 111195)]
        k = [i for i, x in enumerate(n) if x in key]
        for i in k: pos[n[i]] = (float(c[i][0]), float(c[i][1]))
        for i, j in zip(k, k[1:]):
            adj[n[i]].append((n[j], len(ed))); adj[n[j]].append((n[i], len(ed))); ed.append((float(d[j] - d[i]), w, i, j, c[(i + j) // 2] if j - i > 1 else (c[i] + c[j]) / 2))
    mid = np.array([x[4] for x in ed]); EC = fc(mid)[:, None] + N9[None, :]
    dw = {w for x in R.values() for w in x['ways']} | {w for f in FB for w in f['ways']}
    dw = [w for w in dw if w in WAYS and _wcc(w) in cc_]
    DR = np.unique(fc(samples(dw, 0.0006)[0]))
    drawn = np.isin(EC, DR).any(1)
    rails = {s for x in R.values() if x['mode'] == 'train' for s in rsids(x)}      # (not the metro's stop outside)
    goal = {s for s in SERVED & rails if covered(s)} | {s for f in FB for s in f['stops'] + [x for b in f['branches'] for x in b]}
    GG = Grid(((s, stations[s][2], stations[s][3]) for s in goal), 0.01)
    at = Counter(s for f in FB for s in set(f['stops'] + [x for b in f['branches'] for x in b]))
    PP = lambda s: stations[s][2:4]
    for f in F:
        own_w = set(f['ways']); own_c = None
        for end in (0, -1):
            e = f['stops'][end]; nxt = f['stops'][1 if end == 0 else -2]; mine = set(f['stops']) | {x for b in f['branches'] for x in b}
            if covered(e) or at[e] > 1 or any(g not in mine for d, g in GG.near(*PP(e), 700)): continue
            if own_c is None:
                own_c = set((fc(samples([w for w in f['ways'] if w in WAYS], 0.0006)[0])[:, None] + N9[None, :]).ravel().tolist())
            dist, prev, h = {}, {}, []
            for w in own_w:
                if w not in WAYS or metres(*WAYS[w][1][0], *PP(e)) > 40000: continue
                for n in (same.get(x, x) for x in WAYS[w][2].tolist()):
                    if n in pos and (d := metres(*pos[n], *PP(e))) < 1500 and d < dist.get(n, 1e18): dist[n] = d; heapq.heappush(h, (d, n))
            if not h:       # (its track is cut at the station: from the end of its last long way)
                q = min(((metres(*pos[n], *PP(e)), n) for w in own_w if w in WAYS and metres(*WAYS[w][1][0], *PP(e)) < 40000 for n in (same.get(x, x) for x in WAYS[w][2].tolist()) if n in pos), default=None)
                if q and q[0] < 15000: dist[q[1]] = q[0]; h.append(q)
            hit = None
            while h:
                d, n = heapq.heappop(h)
                if d > dist[n]: continue
                g = next((g for q, g in GG.near(*pos[n], 500) if g not in mine), None)
                if g is not None: hit = (n, g); break
                for m, i in adj[n]:
                    L, w, _, _, c = ed[i]
                    if w in own_w or d + L > 45000 or d + L >= dist.get(m, 1e18): continue
                    if metres(*c, *PP(e)) > 1000 and int(fc(np.array([c]))[0]) in own_c: continue
                    dist[m] = d + L; prev[m] = (n, i); heapq.heappush(h, (d + L, m))
            if hit is None or stations[hit[1]][8] != stations[e][8]: continue
            n, g = hit; path = []
            while n in prev: path.append((n, prev[n][1])); n = prev[n][0]
            path.reverse(); un = sum(ed[i][0] for _, i in path if not drawn[i]); al = sum(ed[i][0] for _, i in path)
            if un < 400 or un < 0.5 * al or metres(*PP(g), *PP(nxt)) < 0.8 * metres(*PP(e), *PP(nxt)): continue
            via, far_ = [], None
            for z, (n, i) in enumerate(path):
                L, w, a, b, _ = ed[i]; C = WAYS[w][1][a:b + 1]
                if n != same.get(int(WAYS[w][2][b]), int(WAYS[w][2][b])): C = C[::-1]
                for x, y in C[::max(1, len(C) // 200)].tolist():
                    for q, k in SGRID.near(x, y, 250):
                        if mode_ok(NODES[k][2], 'train') and active(NODES[k][2]) and NODES[k][2].get('name') and evidence(k):
                            s_ = station_for(k)
                            if s_ not in mine and s_ != g and s_ not in via and stations[s_][0]: via.append(s_)
                if (far_ := next((y_ for y_, s_ in enumerate(via) if s_ in goal), None)) is not None:       # a station on the map on the way
                    g = via[far_]; via, path = via[:far_], path[:z + 1]; break
            add = via + [g]; f['stops'] = f['stops'] + add if end == -1 else add[::-1] + f['stops']
            nw = list(dict.fromkeys(ed[i][1] for _, i in path)); f['ways'] = list(f['ways']) + [w for w in nw if w not in own_w]; own_w |= set(nw); own_c = None
            q = fc(samples(nw, 0.0006)[0]); qs = set(q.tolist()); hitc = [i for _, i in path]
            for i in {i for n, _ in path for _, i in adj[n]} | set(hitc): drawn[i] = drawn[i] or bool(set(EC[i].tolist()) & qs)
            for s_ in add: at[s_] += 1
            nb += 1
            if VERBOSE: print('  runs on:', stations[e][8], f['rid'], f['t'].get('name'), '|', stations[e][1] or stations[e][0], '->', [stations[s_][1] or stations[s_][0] for s_ in add], round(al / 1000, 1), 'km')
    # end to end: at a station where two pieces of unmapped track end and none goes through, the two that run straightest on
    S_ = [f for f in F if f['rid'] < 0 and RELS.get(f['rid'], {'tags': {}})['tags'].get('_synthetic') and stations[f['stops'][0]][8] in SPARSE and not f['branches']]
    gone = set()
    while True:
        E_ = defaultdict(list)
        for f in S_:
            if id(f) not in gone and f['stops'][0] != f['stops'][-1]:
                for end in (0, -1): E_[f['stops'][end]].append((f, end))
        best = None
        for s_, q in E_.items():
            for (f, a), (g, b) in itertools.combinations(q, 2):
                if f is g or set(f['stops']) & set(g['stops']) != {s_}: continue
                P, X, Y = PP(s_), PP(f['stops'][1 if a == 0 else -2]), PP(g['stops'][1 if b == 0 else -2]); k = math.cos(math.radians(P[1]))
                v, w = ((X[0] - P[0]) * k, X[1] - P[1]), ((Y[0] - P[0]) * k, Y[1] - P[1])
                cs = (v[0] * w[0] + v[1] * w[1]) / max(math.hypot(*v) * math.hypot(*w), 1e-12)
                if cs < -0.5 and (best is None or cs < best[0]): best = (cs, f, a, g, b)
        if best is None: break
        _, f, a, g, b = best
        A = f['stops'] if a == -1 else f['stops'][::-1]; B = g['stops'] if b == 0 else g['stops'][::-1]
        x, y = re.sub(r'\s', '', f['t'].get('name') or ''), re.sub(r'\s', '', g['t'].get('name') or '')
        if VERBOSE: print('  one line:', stations[A[0]][8], f['rid'], g['rid'], '|', *(stations[z][1] or stations[z][0] for z in (A[0], A[-1], B[-1])), '|', f['t'].get('name'), '|', g['t'].get('name'))
        if x != y: f['t'] = dict(f['t'], **{'name': '', 'name:en': ''})
        f['stops'] = A + B[1:]; f['ways'] = list(dict.fromkeys(list(f['ways']) + list(g['ways']))); gone.add(id(g)); nm_ += 1
    FB[:] = [f for f in FB if id(f) not in gone]
    log('railway lines run on to the next station', nb, ', pieces made one line', nm_)
bridge_ends()

# ---------------------------------------------------------------- one record per station
# OSM names one station differently on its station node, stop positions, platforms and in its two directions ("수유" /
# "수유(강북구청)", "улица Кутузова" / "Кутузова ул.", "Tessonnières" / "Tessonières"): records of one place become one.
_VAR = str.maketrans({'ヶ': 'ケ', 'ｹ': 'ケ', 'ノ': 'の', '之': 'の', '﨑': '崎', '髙': '高', 'ё': 'е', 'ß': 's', 'ł': 'l', 'ø': 'o', 'đ': 'd', 'ı': 'i'})
_ABBR = {'ул': 'улица', 'вул': 'вулиця', 'пр': 'проспект', 'просп': 'проспект', 'пр-т': 'проспект', 'пл': 'площадь', 'бул': 'бульвар', 'бульв': 'бульвар',
         'пер': 'переулок', 'ш': 'шоссе', 'наб': 'набережная', 'мкр': 'микрорайон', 'мкрн': 'микрорайон', 'м-н': 'микрорайон', 'з-д': 'завод', 'st': 'street',
         'str': 'strasse', 'strase': 'strasse', 'ave': 'avenue', 'av': 'avenue', 'blvd': 'boulevard', 'bd': 'boulevard', 'bvd': 'boulevard', 'rd': 'road', 'dr': 'drive',
         'sq': 'square', 'pl': 'place', 'ul': 'ulica', 'os': 'osiedle', 'al': 'aleja', 'nam': 'namesti', 'hbf': 'hauptbahnhof', 'saint': 'st', 'sainte': 'ste'}
_IDLE = GENERIC_STN | {'stop', 'halt', 'halte', 'fermata', 'parada', 'остановка', 'имени', 'им', 'and', 'und', 'et', 'y', 'i', 'и', 'at', 'of', 'the', 'd', 'l', 'der',
                       'das', 'die', 'in', 'an', 'am', 'bei', 'ob', 'terminal', 'junction', 'grama', 'station', 'halta', 'hc', 'hm', 'gar', 'garı', 'gari',
                       'اسٹیشن', 'محطة', 'ایستگاه', 'راه', 'آهن', 'راهآهن'}
_ASIAN = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]')
_tk = {}
def ntok(name):
    """Words of a station name that tell it from others, in no order: no brackets, accents, abbreviations, station words."""
    if name not in _tk:
        n = re.sub(r'^jr(?=[^a-z\s])', '', unicodedata.normalize('NFKC', name).lower()); m = re.sub(r'\([^()]*\)|\[[^\]]*\]|「[^」]*」', ' ', n)
        n = (m if re.search(r'\w', m) else n).translate(_VAR).replace('\u200c', '')
        n = re.sub(r'\bhl\. ?n(?:ádr)?\.?(?!\w)', 'hlavní nádraží', re.sub(r'\bhl\. ?st\.?(?!\w)', 'hlavná stanica', n))
        n = re.sub(r'(?<=[\w)])[- ](ii|iii|іі|ііі)$', lambda x: ' ' + str(len(x.group(1))), re.sub(r'(?<=[^\W\d_a-z]{3})-1$', ' i', n))     # Саратов II = Саратов-2
        n = ''.join(ch for ch in unicodedata.normalize('NFKD', n) if not unicodedata.combining(ch)) if not _ASIAN.search(n) else n
        n = re.sub(r'(?<=\w)[-–](?=т\b|н\b|д\b)', '-', n)
        ws = [_ABBR.get(w, w) for w in re.findall(r'\w+(?:-[тнд]\b)?', n)]
        _tk[name] = tuple(sorted([w for w in ws if w not in _IDLE] or ws))
    return _tk[name]
def lev(a, b, k):
    """Edit distance of a and b, k + 1 when over k."""
    if abs(len(a) - len(b)) > k: return k + 1
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1): prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
        if min(row) > k: return k + 1
    return row[-1]
def same_name(a, b):
    """3: the same words; 2: a spelling apart; 1: one is the other and more words; 0: other names."""
    ta, tb = ntok(a), ntok(b)
    if not ta or not tb: return 0
    if ta == tb: return 3
    ja, jb = ''.join(ta), ''.join(tb)
    if ja == jb: return 3
    if re.findall(r'\d+', ja) != re.findall(r'\d+', jb): return 0
    if _ASIAN.search(ja + jb): return 0          # (名鉄名古屋 / 近鉄名古屋, 宮島口 / 広電宮島口 are two stations)
    n = min(len(ja), len(jb))
    if n >= 5 and lev(ja, jb, 1 if n < 9 else 2) <= (1 if n < 9 else 2): return 2
    return 1 if set(ta) <= set(tb) or set(tb) <= set(ta) else 0
REC_N = defaultdict(list)       # record -> its nodes
for n, j in st_index.items(): REC_N[j].append(n)
_up = {}
def rec(j):
    while j in _up: j = _up[j]
    return j
def merge_records(pairs):
    """Union of record pairs [(a, b)] -> {old: kept}, the nearest first; a group does not grow over 700 m across (a chain,
    not a place)."""
    par, grp, box = {}, {}, {}
    def f(x):
        while par.get(x, x) != x: x = par[x]
        return x
    for d, a, b in sorted((float(metres(*stations[a][2:4], *stations[b][2:4])), a, b) for a, b in set(pairs)):
        x, y = f(a), f(b)
        if x == y: continue
        (x0, y0, x1, y1), (u0, v0, u1, v1) = (box.get(z) or tuple(stations[z][2:4]) * 2 for z in (x, y))
        bb = (min(x0, u0), min(y0, v0), max(x1, u1), max(y1, v1))
        if metres(*bb) > 700: continue
        par[x] = y; box[y] = bb; grp[y] = grp.pop(x, {x}) | grp.get(y, {y})
    out = {}
    for g in grp.values():
        # kept: the best mapped (a station node), the one most routes stop at, the longer list of nodes; never a numbered pole
        best = max(sorted(g), key=lambda j: (not NO_NAME.fullmatch(stations[j][0] or '0'), rec_pri[j], _nr[j], not re.search(r'[()\[（]', stations[j][0]), -len(stations[j][0])))
        for j in g - {best}: out[j] = best; _up[j] = best; REC_N[best] += REC_N.pop(j, [])
    return out
def remap(M):
    if not M: return
    def q(seq):
        o = [M.get(s, s) for s in seq]; return [s for i, s in enumerate(o) if i == 0 or s != o[i - 1]]
    for x in R.values(): x['sids'] = q(x['sids']); x['branches'] = [b for b in map(q, x.get('branches', [])) if len(set(b)) >= 2]
    for f_ in FB: f_['stops'] = q(f_['stops']); f_['branches'] = [b for b in map(q, f_['branches']) if len(set(b)) >= 2]
    ORPHAN[:] = [(M.get(a, a), [M.get(x, x) for x in xs], M.get(b, b)) for a, xs, b in ORPHAN]
    for rid in LST: LST[rid] = {M.get(s, s) for s in LST[rid]}
    for n, j in list(st_index.items()):
        if j in M: st_index[n] = M[j]
_nr = Counter(s for x in R.values() for s in set(rsids(x))) + Counter(s for f_ in FB for s in set(f_['stops'])) + \
    Counter({s: 0 for _, xs, _ in ORPHAN for s in xs})
for _, xs, _ in ORPHAN:
    for s_ in xs: _nr.setdefault(s_, 0)
def near_pairs(ids, r):
    g = Grid(((j, stations[j][2], stations[j][3]) for j in ids), 0.004)
    for a in ids:
        for d, b in g.near(stations[a][2], stations[a][3], r):
            if a < b: yield d, a, b
_urec = {j: all(is_urban_station(NODES[n][2]) for n in REC_N[j]) if REC_N[j] else False for j in _nr}
_enk = {j: {skey(NODES[n][2]['name:en']) for n in REC_N[j] if latin(NODES[n][2].get('name:en')) and len(NODES[n][2]['name:en']) >= 4} for j in _nr}
_rail = lambda j: any(NODES[n][2].get('railway') in ('station', 'halt', 'stop') or NODES[n][2].get('train') == 'yes' for n in REC_N[j])      # (Samara's trams: stops with no railway tag)
_prs = []
for d, a, b in near_pairs(sorted(_nr), 600):
    na, nb = stations[a][0], stations[b][0]
    if not na or not nb: continue
    if apart(d, rec_pri[a], rec_ops[a], rec_ids[a], rec_pri[b], rec_ops[b], rec_ids[b]): continue
    if street_apart(d, na, stations[a][8], rec_lines[a], rec_lines[b]) or mode_apart(d, rec_urb[a], rec_urb[b], rec_pri[a], rec_pri[b], rec_qid[a], rec_qid[b]): continue
    u = _urec[a] or _urec[b]; k = same_name(na, nb)
    if not k and _enk[a] & _enk[b] and d <= 150 and (not rec_ops[a] or not rec_ops[b] or ops_match(rec_ops[a], rec_ops[b])): k = 3 if not (_ASIAN.search(na) and _ASIAN.search(nb)) or d <= 40 or NO_NAME.fullmatch(na) or NO_NAME.fullmatch(nb) else 0
    if not k and d <= 25 and min(len(na), len(nb)) >= 2 and (na.startswith(nb) or nb.startswith(na)): k = 1      # 茶山 / 茶山・京都芸術大学
    # two railway stations nearer than any two are, whatever their names (old and new name, Kazakh and Russian, a typing error);
    # Japan's private railways do have stations of their own names beside each other
    if not k and not u and d <= 80 and _rail(a) and _rail(b) and stations[a][8] not in ('JP', 'KR', 'TW') and (not rec_ops[a] or not rec_ops[b] or ops_match(rec_ops[a], rec_ops[b])) and \
            (d <= 40 or bool(re.search(r'[A-Za-z]', na)) != bool(re.search(r'[A-Za-z]', nb))):
        k = 3
        if VERBOSE: print('  two names, one place:', na, '|', nb, stations[a][8], round(d))
    tram = u and any('tram' in (NODES[n][2].get('railway') or '') or NODES[n][2].get('tram') == 'yes' for n in REC_N[a] + REC_N[b])
    if k and d <= {3: 300 if u else 600, 2: 120 if u else 400, 1: 40 if tram else 60 if u else 300}[k]: _prs.append((a, b))
_M = merge_records(_prs); remap(_M)
if VERBOSE:
    for a, b in sorted(_M.items()): print('  one station:', stations[a][0], '->', stations[b][0], stations[b][8], round(metres(*stations[a][2:4], *stations[b][2:4])))
SERVED = {_M.get(s, s) for s in SERVED}
log('station records merged by name', len(_M))
FED = defaultdict(set)              # record -> relations that stop there (lost.tsv: those on no line in the end)
for rid, x in R.items():
    for s in rsids(x): FED[s].add(rid)
for f_ in FB:
    for s in f_['stops'] + [s for b in f_['branches'] for s in b]: FED[s].add(f_['rid'])

# ---------------------------------------------------------------- lines: routes clustered around representatives
NIGHT = re.compile(r'\bnight|nacht|nuit|noct|nocn|ночн|нічн|夜行|심야|nattåg|\bNL? ?\d', re.I)
def canon(ref):     # a line code for comparing: "SN6.4" = "SN6", "BRCA" = "CABR" (codes of the two directions)
    k = re.sub(r'\W', '', re.sub(r'\.\d+$', '', ref)).upper()
    return min(k, k[2:] + k[:2]) if re.fullmatch(r'[A-Z]{4}', k) else k
# train categories given as a ref ("RE" without a number, "Os"), and a ref that 3+ route masters of one operator share
# (Polregio's "R"): not line codes, never a key for grouping
CATREF = {'R', 'RE', 'RB', 'RS', 'RX', 'REX', 'IR', 'IRE', 'IC', 'ICE', 'ICN', 'EC', 'EN', 'NJ', 'RJ', 'RJX', 'OS', 'PASS', 'REGIO', 'SP', 'TER', 'TLK'}
_rm = defaultdict(set)
for rid, r in RELS.items():
    if r['tags'].get('type') == 'route_master' and r['tags'].get('ref'): _rm[(first(r['tags']['ref']).upper(), first(r['tags'].get('operator') or r['tags'].get('network')))].add(rid)
CATREF |= {k for k, v in _rm.items() if len(v) >= 3 and not re.search(r'\d', k[0])}
def catref(t):
    r = first(t.get('ref')).upper()
    return 'train' in (t.get('route'), t.get('route_master')) and (r in CATREF or (r, first(t.get('operator') or t.get('network'))) in CATREF)
def refkey(ts):
    c = Counter(canon(good_ref(t.get('ref'), t.get('name', ''))) for t in ts if not catref(t))
    c.pop('', None)
    return c.most_common(1)[0][0] if c else ''
def unit(kind, uid, routes, mt):
    ts = ([mt] if mt else []) + [R[x]['t'] for x in routes]
    main = max(routes, key=lambda x: (len(set(R[x]['sids'])), -routes.index(x)))
    name = next((clean_name(t.get('name')) for t in ts if clean_name(t.get('name'))), '')
    return {'kind': kind, 'id': uid, 'routes': routes, 'mt': mt, 'sids': {s for x in routes for s in rsids(R[x])}, 'main': main,
            'ends': frozenset((R[main]['sids'][0], R[main]['sids'][-1])),
            'fam': families(ts), 'ref': refkey([mt]) if mt and refkey([mt]) else refkey(ts), 'base': '' if generic(name, ts) else base_key(name),
            'hs': max(2 if HSR.search(t.get('name', '') + ' ' + t.get('brand', '')) or HSR_CS.search(t.get('name', '') + ' ' + t.get('brand', '') + ' ' +
                              t.get('ref', '')) else int(t.get('service') == 'high_speed' or t.get('highspeed') == 'yes') for t in ts[:3]),
            'mode': Counter(R[x]['mode'] for x in routes).most_common(1)[0][0],
            'span': metres(*stations[R[main]['sids'][0]][2:4], *stations[R[main]['sids'][-1]][2:4]) if len(R[main]['sids']) >= 2 else 0,
            'night': any(t.get('service') == 'night' or t.get('by_night') == 'only' or NIGHT.search(' '.join((t.get('ref') or '', t.get('name') or '')))
                         for t in ts[:2])}
def overlap(a, b):
    """(containment of the smaller in the other, Jaccard)"""
    com = len(a & b)
    return com / (min(len(a), len(b)) or 1), com / (len(a | b) or 1)
SPLIT_MASTERS = {4585872}    # masters whose routes are separate lines (Walt Disney World Monorail: Express, Resort, Epcot)
units, in_master = [], set()
for mid, m in RELS.items():
    t = m['tags']
    if t.get('type') != 'route_master': continue
    rs = [x for typ, x, role in m['members'] if typ == 'r' and x in R and x not in in_master]
    if not rs or '直通' in t.get('name', '') or mid in SPLIT_MASTERS: continue
    groups = []           # a master of unrelated routes (disjoint stations) -> one unit per group
    for x in sorted(rs, key=lambda x: -len(set(R[x]['sids']))):
        g = next((g for g in groups if overlap(set(R[x]['sids']), set(R[g[0]]['sids']))[0] >= 0.3), None)
        if g is None: groups.append([x])
        else: g.append(x)
    if generic(clean_name(t.get('name')), [t]) and not refkey([t]):
        # a master that only names the operator or a category: its routes stand alone; unless it is one line named
        # after its network ("Caltrain", not its service pattern "Local Weekend")
        if len(groups) > 1 or not first(t.get('name')) or first(t.get('name')) not in {first(t.get(k)) for k in ('network', 'operator', 'brand')}: continue
        t = m['tags'] = dict(t, _system='1')
        if VERBOSE: print('  one-line master named after its network:', mid, t.get('name'))
    in_master.update(rs)
    for g in groups: units.append(unit('m', mid, g, t))
for rid in R:
    if rid not in in_master: units.append(unit('r', rid, [rid], None))
for i, f in enumerate(FB):
    if f['anchor']:
        key = ('a', f['rid']); R[key] = {'mode': 'train', 't': f['t'], 'stops': [], 'sids': f['stops'], 'ways': f['ways'], 'exp': False,
                                         'loop': False, 'cand': [], 'n0': 0, 'branches': f['branches']}
        units.append(unit('a', key, [key], None))
FB = [f for f in FB if not f['anchor']]
URB = set(URBAN)
def compat(u, v):
    if v['kind'] == 'a': return u['mode'] == 'train'
    if u['ref'] and v['ref'] and u['ref'] != v['ref'] or u['hs'] != v['hs']: return False
    if u['fam'] and v['fam'] and not u['fam'] & v['fam']: return False
    return u['mode'] == v['mode'] or u['mode'] in URB and v['mode'] in URB and u['ref'] and u['ref'] == v['ref']
units.sort(key=lambda u: (u['kind'] != 'a', u['kind'] != 'm', u['night'], not u['ref'], -len(u['sids'])))
clusters, at = [], defaultdict(list)
for u in units:
    best, bs = None, None
    for ci in {ci for s in u['sids'] for ci in at[s]}:
        rep = clusters[ci][0]
        if not compat(u, rep): continue
        cont, jac = len(u['sids'] & rep['sids']) / len(u['sids']), overlap(u['sids'], rep['sids'])[1]
        # one line: its ref (sharing a quarter of its stations: TER 01 Lyon - Paris is not TER 01 Grenoble - Lyon), its name, its ends
        same = bool(u['ref'] and u['ref'] == rep['ref'] and (u['fam'] & rep['fam'] or not u['fam'] or not rep['fam']) and cont >= 0.25 or
                    u['base'] and u['base'] == rep['base'] and cont >= 0.5 or
                    not u['base'] and not u['ref'] and u['ends'] == rep['ends'] and cont >= 0.5)     # one corridor's train numbers
        # a line within a long-distance train's run is not that train (Varanasi - Sultanpur - Lucknow in a Dibrugarh Rajdhani)
        if not same and rep['span'] >= 300000 and u['span'] < 0.5 * rep['span']: continue
        if same or cont >= 0.8 or jac >= 0.6:
            if bs is None or (same, cont) > bs: best, bs = ci, (same, cont)
    if best is None:
        for s in u['sids']: at[s].append(len(clusters))
        clusters.append([u])
    else: clusters[best].append(u)
log('units', len(units), '-> lines', len(clusters))
for ci, cl in enumerate(clusters):
    for u in cl:
        if set(u['routes']) & DBG: print('  DBG cluster', ci, 'rep', cl[0]['kind'], cl[0]['id'], cl[0]['ref'], 'members', [(v['kind'], v['id'], v['ref']) for v in cl])

def branches_of(main, others, urban=False):
    """Main stop list plus branches from the other routes: a run of 2+ new stations becomes a branch from the station it
    leaves the main route at (or rejoins it), one station beyond an end lengthens it; new stations between neighbouring main stops (one direction's stops, a
    one-way loop) go into the main list."""
    main, out, cover = list(main), [], set(main)
    for seq in others:
        new = [i for i, s in enumerate(seq) if s not in cover]
        runs = [[i] for i in new[:1]]
        for i in new[1:]:
            if i == runs[-1][-1] + 1: runs[-1].append(i)
            else: runs.append([i])
        for run in runs:
            seg = [seq[i] for i in run]; a, b = run[0], run[-1]
            before = seq[a - 1] if a > 0 else None; after = seq[b + 1] if b + 1 < len(seq) else None
            pos = {s: i for i, s in enumerate(main)}
            if before in pos and after in pos and abs(pos[before] - pos[after]) <= 2 and len(seg) <= 3:
                i, j = pos[before], pos[after]
                main[min(i, j) + 1:min(i, j) + 1] = seg if i < j else seg[::-1]; cover |= set(seg); continue
            if before is None and after is None: continue
            if len(seg) == 1:       # one station: past an end of the line (Wakayamakō), a branch of its own (Nissei-chūō), or missing between
                x = seg[0]; far = min(metres(*stations[x][2:4], *stations[y][2:4]) for y in main)       # two; a terminus's other stop is none
                if far < (400 if urban else 450): continue
                if before in pos and after in pos:
                    k, g = min(((metres(*stations[main[k]][2:4], *stations[x][2:4]) + metres(*stations[x][2:4], *stations[main[k + 1]][2:4]) -
                                 metres(*stations[main[k]][2:4], *stations[main[k + 1]][2:4])), k) for k in range(len(main) - 1))[::-1]
                    if g <= max(500, 0.3 * metres(*stations[main[k]][2:4], *stations[main[k + 1]][2:4])): main.insert(k + 1, x); cover.add(x); continue
                else:
                    e = before if after is None else after
                    if e == main[-1]: main.append(x); cover.add(x); continue
                    if e == main[0]: main.insert(0, x); cover.add(x); continue
            out.append([after] + seg[::-1] if before is None else [before] + seg + ([after] if after is not None else []))
            cover |= set(seg)
    return main, out

# ---------------------------------------------------------------- kinds
REGIONAL = re.compile(r'^(?:RE|RB|S|TER|R|IRE|REX|RS|Os|MEX|RX|SE|Sp|L|RL|RG|RT|C|FL|A|Π)\s?-?\d|Sprinter|\bTER\b|Regionalbahn|'
                      r'Regional-?Express|RegionalExpress|Regionale|Regional\b|Media Distancia|Proximité|Stoptrein|Sprinter|Pågatåg|'
                      r'Krösatåg|Västtrafik|Upptåget|Norrtåg|Östgöta|Tåg i Bergslagen|Mälartåg|elektrichka', re.I)
PRODUCT = re.compile(r'^(?:ICE?|ICN|IR|IRE|EC|ECE|EN|NJ|RJX?|REX?|RB|D|EXT?|TGV|TER|OUIGO|MEX|FLX|IC\d|AVE|Alvia|Frecci\w+)\s?\d*\b', re.I)
def popn(p):
    p = re.sub(r'[\s,.]', '', p or '')
    return int(p) if p.isdigit() else 0
BIG = Grid(((popn(pop), lon, lat) for lon, lat, kind, name, en, pop in PLACES.values() if popn(pop) >= 500000), 1.0)
def near_big(lon, lat):      # within the metropolitan area of a city of 500k+ (10 km + 15 km per sqrt(million))
    return any(d < 1000 * (10 + 15 * math.sqrt(p / 1e6)) for d, p in BIG.near(lon, lat, 80000))
def commuterish(stops):
    """Dense stops mostly within a big city's metropolitan area (a commuter line mapped without saying so)."""
    if len(stops) < 5: return False
    gaps = [metres(*stations[a][2:4], *stations[b][2:4]) for a, b in zip(stops, stops[1:])]
    if np.median(gaps) > 3000 or sum(gaps) > 150000: return False
    return sum(near_big(*stations[s][2:4]) for s in stops) >= 0.7 * len(stops)
def fast_share(ways):
    L = [(way_len(w), WAYS[w][0]) for w in ways]
    tot = sum(l for l, t in L)
    return sum(l for l, t in L if fast_way(t)) / tot if tot else 0
def km_of(stops): return sum(metres(*stations[a][2:4], *stations[b][2:4]) for a, b in zip(stops, stops[1:])) / 1000
# the CIS legal category of every local train, whatever its length ("Пригородный электропоезд", "электричка", "Приміський")
CATEGORY_SUB = re.compile(r'(?i)пригородн\w*|приміськ\w*|прыгарадн\w*|электричк\w*|электрацягнік\w*|\w*ППК\b')
def train_kind(ts, main_t, ways, stops, ref):
    """route=train: 'h' for high-speed services (service / highspeed tags, HSR brands, or a long-distance product with
    most of its track at 250 km/h); never for regional or commuter products. 's' for S-Bahn / RER / commuter networks,
    elektrichki, service=commuter / passenger=suburban on a short route, or dense stops around a big city; else 'r'."""
    svc = {s.strip() for s in (main_t.get('service') or ts[0].get('service') or '').split(';')} - {''}
    pas = main_t.get('passenger') or ts[0].get('passenger') or ''
    txt = ' '.join(t.get(k, '') for t in ts[:3] for k in ('network', 'network:en', 'name', 'name:en', 'operator', 'brand', 'ref'))
    sub = bool(SUBURBAN.search(txt)) or pas in ('suburban', 'urban') or bool(svc & {'commuter', 'suburban'}) or \
        bool(re.fullmatch(r'S ?[1-9]\d?[A-Z]?', ref)) and not re.match(r'TER', main_t.get('network', ''))
    own = CATEGORY_SUB.sub('', ' '.join(t.get(k, '') for t in ts[:3] for k in ('network', 'network:en', 'name', 'name:en', 'brand', 'ref')))
    if sub and svc & {'long_distance', 'international'} and not svc & {'commuter', 'suburban'}: return 'r'   # (Kuznetsky Express)
    if sub and not (SUBURBAN.search(own) or pas in ('suburban', 'urban') or svc & {'commuter', 'suburban'} or
                    re.fullmatch(r'S ?[1-9]\d?[A-Z]?', ref)):
        # suburban only by its operator's name or the legal category in its name (Russia's "suburban passenger companies"
        # run every elektrichka, "Пригородный электропоезд" 400 km ones too): commuter only when short and mostly in a big
        # city's metropolitan area
        return 's' if km_of(stops) <= 150 and sum(near_big(*stations[x][2:4]) for x in stops) >= 0.5 * len(stops) else 'r'
    night = 'night' in svc or bool(NIGHT.search(txt)) or any(t.get('sleeping') == 'yes' or t.get('by_night') in ('yes', 'only') for t in ts[:3])
    if HSR.search(' '.join(t.get(k, '') for t in ts[:3] for k in ('name', 'name:en', 'brand'))) and not night: return 'h'     # Haramain
    regional = sub or bool(REGIONAL.search(ref) or REGIONAL.search(txt)) or bool(svc & {'regional', 'local'}) or pas in ('regional', 'local')
    km = km_of(stops)
    if not regional:
        tagged = 'high_speed' in svc or 'highspeed' in svc or main_t.get('highspeed') == 'yes' or ts[0].get('highspeed') == 'yes'
        L = sum(map(way_len, ways)) or 1
        known = sum(way_len(w) for w in ways if speed(WAYS[w][0]) or WAYS[w][0].get('highspeed')) / L
        if not night and (HSR.search(txt) or HSR_CS.search(txt) or tagged and (fast_share(ways) >= 0.2 or known < 0.1)): return 'h'
        if km > 100 and fast_share(ways) >= 0.5 and not night: return 'h'
    if sub and (SUBURBAN.search(txt) or km < 200 and (len(stops) < 3 or np.median([metres(*stations[a][2:4], *stations[b][2:4])
                                                                                  for a, b in zip(stops, stops[1:])]) < 10000)):
        return 's'
    if svc & {'long_distance', 'night', 'international', 'tourism', 'touristic', 'regional_express'} or PRODUCT.match(ref): return 'r'
    return 's' if commuterish(stops) else 'r'
FUNI = re.compile(r'funicul|\bfunic?\b|standseilbahn|funiculaire|funicolare|füniküler|фуникул|фунікул|ケーブル|incline\b|케이블', re.I)
def kind_of(mode, ts, main_t, ways, stops, ref):
    txt = ' '.join(t.get(k, '') for t in ts[:3] for k in ('network', 'network:en', 'name', 'name:en', 'operator', 'brand', 'network:metro'))
    if FUNI.search(txt) and mode != 'subway': return 'f'
    if mode in ('light_rail', 'subway') and re.search(r'S-Bahn|s-bahn|S-tog|\bRER\b|RRTS|RapidX|Namo Bharat|Circular Railway|SRT (?:Dark |Light )?Red', txt): return 's'
    return URBAN.get(mode) or train_kind(ts, main_t, ways, stops, ref)

# two stops of a line within 300 m of each other: a train line's stop that came from the track, not from its relations, is
# another railway's station beside it (Kintetsu Nagoya on the Meitetsu line, Sanyo Tarumi on JR's) and goes; two tram stops
# within 60 m that no route calls at both are one stop named after its two cross streets, one per direction
_ro = lambda ts: {plain(first(t.get(k)).lower()) for t in ts for k in ('operator', 'network', 'brand', 'operator:en', 'network:en') if t.get(k)} - {''}
_opm = lambda A, B: any(x in y or y in x for x in A for y in B)
_byrec = defaultdict(set)
for rid, x in R.items():
    for s in rsids(x): _byrec[s].add(rid)
ndropn, _twins = 0, []
for cl in clusters:
    rids = [x for u in cl for x in u['routes']]; al = sorted({s for x in rids for s in rsids(R[x])})
    if len(al) < 3: continue
    train = R[cl[0]['main']]['mode'] == 'train'; own = set().union(*(LST.get(x, set()) for x in rids))
    bad = set()
    for d, a, b in near_pairs(al, 300 if train else 60):
        if a in bad or b in bad: continue
        if train:
            ops = _ro([R[x]['t'] for x in rids]); oa, ob = (_ro([NODES[n][2] for n in REC_N[j]]) for j in (a, b))
            if own and (a in own) != (b in own): bad.add(b if a in own else a)
            elif ops and oa and ob and _opm(ops, oa) != _opm(ops, ob) and not _opm(oa, ob): bad.add(b if _opm(ops, oa) else a)
            if VERBOSE and (a in bad or b in bad):
                j, o = (a, b) if a in bad else (b, a); print('  not its station:', stations[j][0], 'beside', stations[o][0], round(d), '|', R[cl[0]['main']]['t'].get('name'), stations[o][8])
        elif d <= 20 or not _byrec[a] & _byrec[b]: _twins.append((a, b))
    if bad:
        for x in rids:
            q = [s for s in R[x]['sids'] if s not in bad]
            if len(set(q)) >= 2: R[x]['sids'] = [s for i, s in enumerate(q) if i == 0 or s != q[i - 1]]
        ndropn += len(bad)
_T = merge_records(_twins); remap(_T)
if VERBOSE:
    for a, b in sorted(_T.items()): print('  one stop:', stations[a][0], '->', stations[b][0], stations[b][8], round(metres(*stations[a][2:4], *stations[b][2:4])))
for a, b in _T.items(): FED[b] |= FED.pop(a, set())
log('stations of neighbouring railways dropped', ndropn, 'stops of two directions merged', len(_T))

cand = []     # dict(kind, name, en, ref, colour, stops, branches, loop, ways, ts, net, fallback, master)
for cl in clusters:
    rep = cl[0]; routes = [x for u in cl for x in u['routes']]
    mt = rep['mt']; ts = ([mt] if mt else []) + [R[x]['t'] for x in routes] + [u['mt'] for u in cl[1:] if u['mt'] and u['mt'] is not mt]
    main_rid = rep['main']
    if mt:         # the master's own route when its name gives the line's ends
        ends = [skey(e) for e in re.split(r' – ', desc(mt.get('name', ''))) if e] if desc(mt.get('name', '')) else []
        if len(ends) >= 2:
            big = len(set(R[main_rid]['sids']))
            fit = [x for x in rep['routes'] if len(set(R[x]['sids'])) >= 0.6 * big and
                   {skey(stations[R[x]['sids'][0]][0]), skey(stations[R[x]['sids'][-1]][0])} & {ends[0], ends[-1]} == {ends[0], ends[-1]}]
            if fit: main_rid = max(fit, key=lambda x: len(set(R[x]['sids'])))
    main_t = R[main_rid]['t']
    others = sorted((x for x in routes if x != main_rid), key=lambda x: -len(set(R[x]['sids'])))
    main = R[main_rid]['sids']
    h = len(main) // 2
    if len(main) > 4 and main[0] == main[-1] and len(set(main[1:h]) & set(main[h:-1])) >= 0.8 * (h - 1):
        main = main[:h + 1]      # out and back, not a loop
    loop = len(main) > 3 and (main[0] == main[-1] or R[main_rid]['loop'] and metres(*stations[main[0]][2:4], *stations[main[-1]][2:4]) < 3000)
    if main[0] == main[-1]: main = main[:-1]
    main = list(dict.fromkeys(main))
    main, branches = branches_of(main, [list(dict.fromkeys(R[x]['sids'])) for x in others] + [b for x in routes for b in R[x].get('branches', [])],
                                 R[main_rid]['mode'] in URB)
    ref = rep['ref'] and next((good_ref(t.get('ref'), t.get('name', '')) for t in ts if canon(good_ref(t.get('ref'), t.get('name', ''))) == rep['ref']), '')
    ways = sorted({w for x in routes for w in R[x]['ways']})
    kind = kind_of(rep['mode'], ts, main_t, ways, main, ref)
    op, logo = operator_of(ts, kind in 'mltf')
    cand.append({'kind': kind, 'ref': ref, 'ts': ts, 'mt': mt, 'main_t': main_t, 'mode': rep['mode'], 'stops': main, 'branches': branches,
                 'masters': [u['mt'] for u in cl[1:] if u['mt'] and u['mt'] is not mt], 'rids': set(routes) | {u['id'] for u in cl},
                 'loop': int(loop), 'ways': ways, 'op': op, 'logo': logo, 'master': bool(mt) or rep['kind'] == 'a', 'anchor': rep['kind'] == 'a',
                 'fallback': False, 'night': rep['night'], 'fam': set().union(*(u['fam'] for u in cl)), 'exp': all(R[x]['exp'] for x in routes),
                 'colour': next((colour(t.get('colour')) for t in ts if colour(t.get('colour'))), ''),
                 'net': first(next((t.get('network') or t.get('operator') for t in ts if t.get('network') or t.get('operator')), ''))})
for f in FB:
    t = f['t']; ways = f['ways']; ref = good_ref(t.get('ref'), t.get('name', ''))
    kind = 'h' if fast_share(ways) >= 0.5 else 's' if commuterish(f['stops']) else 'r'
    op, logo = operator_of([t], False)
    cand.append({'kind': kind, 'ref': ref, 'ts': [t], 'mt': None, 'main_t': t, 'mode': 'train', 'stops': f['stops'], 'branches': f['branches'], 'masters': [], 'rids': {f['rid']}, 'exp': False,
                 'loop': 0, 'ways': ways, 'op': op, 'logo': logo, 'master': False, 'anchor': False, 'fallback': True, 'night': False,
                 'fam': families([t]), 'colour': colour(t.get('colour')), 'net': first(t.get('network') or t.get('operator'))})
log('candidate lines', len(cand), Counter(c['kind'] for c in cand))

# ---------------------------------------------------------------- countries
def allst(c): return set(c['stops']) | {s for b in c['branches'] for s in b}
def line_cc(c):
    cnt = Counter(stations[s][8] for s in c['stops'] + [x for b in c['branches'] for x in b]).most_common()
    if len(cnt) > 1 and cnt[0][1] == cnt[1][1]:       # a tie: the country of the middle station
        mid = stations[c['stops'][len(c['stops']) // 2]][8]
        if mid in (cnt[0][0], cnt[1][0]): return mid
    return cnt[0][0] if cnt else ''
for c in cand: c['cc'] = line_cc(c)
for c in cand:
    if c['rids'] & DBG: print('  DBG candidate', c['kind'], c['cc'], c['ts'][0].get('name'), len(c['stops']), [stations[s][0] for s in c['stops']][:12])
cand = [c for c in cand if c['cc'] not in EXCLUDE and len(c['stops']) >= 2]
# one kind per commuter network: most of a network's trains suburban -> its other regional trains too (SEPTA, RTD, FGC)
votes = defaultdict(list)
for i, c in enumerate(cand):
    if c['mode'] == 'train' and c['kind'] in 'rs' and not c['fallback'] and c['net'] and not NOT_OP.search(c['net']): votes[(c['cc'], c['net'])].append(i)
for ids in votes.values():
    if len(ids) >= 3 and sum(cand[i]['kind'] == 's' for i in ids) >= 0.6 * len(ids):
        for i in ids:
            c = cand[i]
            if c['kind'] == 'r' and km_of(c['stops']) <= 150 and not PRODUCT.match(c['ref']) and not any(EXPRESS_CS.search(t.get('ref') or '') for t in c['ts'][:2]) \
                    and 'regional' not in (c['main_t'].get('service') or ''):      # (not a route its mappers call regional)
                c['kind'] = 's'
log('outside China', len(cand), 'countries', len({c['cc'] for c in cand}))
# operators in English and their logos (tools/world/english.py line_operator()): the first of the operator build chose,
# the other operator / network / brand tags of the line and its route masters, the operator its stations' nodes name,
# whose Wikidata item (tagged, curated in ref/operators.json, or of that name in the line's country) has a logo (Commons,
# its parent company's, its English or native Wikipedia infobox's); a domestic train naming none: the national operator.
# Then a line still without one takes the logo 75%+ of the others of its network (or city and kind, below) show.
nlogo = Counter()
STN_OPS, MASTER_OF = defaultdict(set), {}          # station record -> operators its nodes name; route -> its master's tags
for nid, j in st_index.items():
    if first(NODES[nid][2].get('operator')): STN_OPS[j].add(first(NODES[nid][2].get('operator')))
for mid, m in RELS.items():
    if m['tags'].get('type') == 'route_master': MASTER_OF.update({x: m['tags'] for typ, x, role in m['members'] if typ == 'r'})
def fill_logos(groups, why):
    """Lines of a group without a logo take the one 75%+ (2+) of the group's lines with a logo show."""
    for ids in groups.values():
        cnt = Counter((cand[i]['op'], cand[i]['logo']) for i in ids if cand[i]['logo'])
        if cnt and cnt.most_common(1)[0][1] >= max(2, 0.75 * sum(cnt.values())):
            for i in ids:
                if not cand[i]['logo']: cand[i]['op'], cand[i]['logo'] = cnt.most_common(1)[0][0]; nlogo[why] += 1
for c in cand:
    dom = c['kind'] in 'hrs' and c['mode'] == 'train' and len({stations[s][8] for s in allst(c)}) == 1
    stn = Counter(v for s in allst(c) for v in STN_OPS.get(s, ()))
    ts = c['ts'] + [MASTER_OF[x] for x in sorted(x for x in c['rids'] if x in MASTER_OF)]
    name, url, q, wiki = line_operator(c['op'], c['logo'][3:], ts, c['cc'], c['kind'], dom, stn)
    c['op'], c['logo'] = name, 'wd:' + q if q and (url or wiki) else ''
    nlogo['url' if url else 'wiki' if wiki and c['logo'] else 'item without logo' if q else 'no item'] += 1
_g = defaultdict(list)
for i, c in enumerate(cand):
    if c['net'] and not NOT_OPERATOR.search(c['net']): _g[(c['cc'], c['net'], c['kind'] in 'mltf')].append(i)
fill_logos(_g, 'network')
# a train that names no operator at all: the logo of the trains of its country at its stations (intercity for intercity,
# suburban or regional for suburban) when lines with it stop at 40%+ (2+) of its stations and it is 75%+ of what they
# show; a "JR…" line: the JR company of the JR lines at its stations
JR_OP = re.compile(r'Japan Railway|Hokkaido Railway|Shikoku Railway|Kyushu Railway|^JR ')
_at = defaultdict(set)
for i, c in enumerate(cand):
    for s in allst(c): _at[s].add(i)
for i, c in enumerate(cand):
    if c['logo'] or c['kind'] not in 'hrs' or line_values(c['ts'], False): continue
    stn = Counter(v for s in allst(c) for v in STN_OPS.get(s, ()))
    net = infra_network(c['cc'], c['kind'], stn, c['ts'])     # a regional train on the national network (RFI's, Adif's stations)
    jr, sts, cov = c['cc'] == 'JP' and first(c['ts'][0].get('name')).startswith('JR') or bool(net), allst(c), defaultdict(set)
    for s in sts:
        for j in _at[s] - {i}:
            o = cand[j]
            if o['logo'] and o['kind'] in ('sr' if c['kind'] == 's' else 'hr') and o['cc'] == c['cc'] and (not jr or JR_OP.search(o['op'])):
                cov[(o['op'], o['logo'])].add(s)
    if cov:
        k, best = max(cov.items(), key=lambda kv: len(kv[1]))
        if len(best) >= 0.75 * sum(map(len, cov.values())) and (jr or len(best) >= max(2, 0.4 * len(sts))):
            c['op'], c['logo'] = k; nlogo['stations'] += 1; continue
    if net and c['mode'] == 'train':
        name, url, q, wiki = english_operator('', net, c['cc'])
        if url: c['op'], c['logo'] = name, 'wd:' + q; nlogo['national network'] += 1
log('operator logos', dict(nlogo))

# ---------------------------------------------------------------- duplicates
# A line whose stations (nearly) all lie on another line of the same group (intercity + suburban, or one urban kind) is
# dropped: the same stop set; 90% of it within a line of the same operator and ref; a night or event variant of a day
# line; a fallback line on service lines (80%); a fragment of 2-3 stops without master or ref along a stretch of a line.
def code(ref): return canon(ref)
def group(k): return 'i' if k in 'hrs' else k
# a fallback line on a service line's track (80% of its length) that stops at 60% of its stations there: the stations the
# service misses go into its stop list (between two of its stops, not past its ends; not into an express where services
# are well mapped), and it is dropped unless 3+ of its stations are still on no line (Sitarail without Agboville)
by_way, gone, nmerge = defaultdict(set), set(), Counter()
for j, m in enumerate(cand):
    if not m['fallback'] and m['kind'] in 'hrs':
        for w in m['ways']: by_way[w].add(j)
for i, c in enumerate(cand):
    if not c['fallback']: continue
    share, tot = Counter(), sum(map(way_len, c['ways'])) or 1
    for w in c['ways']:
        for j in by_way.get(w, ()): share[j] += way_len(w)
    ok = sorted((j for j, l in share.items() if l >= 0.8 * tot), key=lambda j: (cand[j]['exp'], -share[j]))
    if not ok or (cand[ok[0]]['exp'] or any(EXPRESS.search(t.get('name', '')) for t in cand[ok[0]]['ts'][:3])) and MAPPED[cand[ok[0]]['cc']] >= 30: continue
    m = cand[ok[0]]; st = m['stops']; have = allst(m); left = 0
    d = dict(zip(c['stops'], NearIdx(samples(sorted(set(m['ways']) & set(c['ways'])))[0], 0.005).near([stations[s][2:4] for s in c['stops']])[1].tolist()))
    on = [s for s in c['stops'] if d[s] <= 300]
    if sum(s in have for s in on) < 0.6 * len(on): continue       # the service stops at few of them: a fast train, not their service
    extra = [s for s in c['stops'] if s not in have]
    for s in extra:
        P = stations[s][2:4]
        if d[s] > 300 or len(st) < 2: left += 1; continue
        k = min(range(len(st) - 1), key=lambda k: metres(*stations[st[k]][2:4], *P) + metres(*P, *stations[st[k + 1]][2:4]) - metres(*stations[st[k]][2:4], *stations[st[k + 1]][2:4]))
        a, b = stations[st[k]][2:4], stations[st[k + 1]][2:4]
        if metres(*a, *P) + metres(*P, *b) - metres(*a, *b) <= max(2000, 0.3 * metres(*a, *b)): st.insert(k + 1, s); nmerge['stations'] += 1
        else: left += 1
    if left < 3: gone.add(i); nmerge['lines'] += 1
    if VERBOSE: print('  fallback merged:', len(extra) - left, 'stations of', c['ts'][0].get('name'), 'into', m['ts'][0].get('name'), m['cc'], '| left', left)
cand = [c for i, c in enumerate(cand) if i not in gone]
# a station of a railway line that no service stops at (Arboga, Skövde) goes into the stopping services that call at the
# served stations on either side of it one after the other
nxt = defaultdict(list)
for c in cand:
    if c['mode'] == 'train' and c['kind'] in 'rs' and not c['exp'] and not c['fallback']:
        for q in [c['stops']] + c['branches']:
            for k in range(len(q) - 1): nxt[frozenset(q[k:k + 2])].append(q)
for a, xs, b in ORPHAN:
    for q in nxt.get(frozenset((a, b)), ()):
        k = next((k for k in range(len(q) - 1) if {q[k], q[k + 1]} == {a, b}), None)
        if k is not None and xs and not set(xs) & set(q):
            q[k + 1:k + 1] = xs if q[k] == a else xs[::-1]; nmerge['stations between'] += len(xs)
log('fallback lines merged into services', dict(nmerge))
for c in cand: c['all'] = allst(c)
order = sorted(range(len(cand)), key=lambda i: (cand[i]['fallback'], cand[i]['night'], -cand[i]['master'], -bool(cand[i]['ref']),
                                                  -bool(cand[i]['colour']), -len(cand[i]['all']), i))
kept, at, ndup, DUPS = [], defaultdict(list), Counter(), []
for i in order:
    c = cand[i]; si = c['all']; dup = None
    for j in {j for s in si for j in at[s]}:
        m = cand[j]
        if group(m['kind']) != group(c['kind']): continue
        sj = m['all']; cont = len(si & sj) / len(si)
        fam = not c['fam'] or not m['fam'] or bool(c['fam'] & m['fam'])
        refs = not (code(c['ref']) and code(m['ref']) and code(c['ref']) != code(m['ref']))
        if c['fallback'] and cont >= 0.8: dup = 'fallback on a service line'
        elif c['night'] and not m['night'] and fam and cont >= 0.9: dup = 'night variant'
        elif len(si) <= 3 and cont == 1 and not c['master'] and not c['ref'] and any(
                max(q.index(x) for x in si) - min(q.index(x) for x in si) <= len(si) for q in [m['stops']] + m['branches'] if si <= set(q)):
            dup = 'fragment'
        elif refs and fam and (c['kind'] == 'h') == (m['kind'] == 'h') and (si == sj or cont >= 0.9 and not (c['master'] and m['master'] and c['ref'] and m['ref'])): dup = 'duplicate'
        elif si == sj and code(c['ref']) and code(c['ref']) == code(m['ref']): dup = 'duplicate'
        if dup: break
    if not dup and c['night'] and c['kind'] in 'mltf' and si <= {x for j in {j for s in si for j in at[s]} if not cand[j]['night'] and
                                                                 group(cand[j]['kind']) == group(c['kind']) for x in cand[j]['all']}:
        dup, m = 'night line on day lines', c
    if c['rids'] & DBG: print('  DBG dedupe', c['kind'], c['cc'], c['ts'][0].get('name'), len(si), dup, m['ts'][0].get('name') if dup else '')
    if dup:
        ndup[dup] += 1; DUPS.append((c, m, dup))
        if VERBOSE: print('  duplicate (%s):' % dup, c['kind'], c['ts'][0].get('name'), c['ref'], '| of', m['ts'][0].get('name'), m['ref'])
        continue
    kept.append(i)
    for s in si: at[s].append(i)
cand = [cand[i] for i in sorted(kept)]
# the stations only a dropped line has: between two of its stops the line that stays has one after the other -> into that
# line; else the stretch from the last shared station is a line of its own (Kumamoto's Fujisaki Line, whose trains share
# the Kikuchi Line's track beyond Kita-Kumamoto) or, of the same line, a branch
_on = {s for c in cand for s in allst(c)}; nres = Counter()
def _real(s): return any(active(NODES[n][2]) and (NODES[n][2].get('railway') in ('station', 'halt', 'tram_stop', 'stop') or
                         NODES[n][2].get('public_transport') in ('station', 'stop_position')) for n in REC_N[s])
for c, m, why in sorted(DUPS, key=lambda a: -len(a[0]['all'])):
    if why.startswith('night'): continue
    for q in [c['stops']] + c['branches']:
        i = 0
        while i < len(q):
            if q[i] in _on or not _real(q[i]): i += 1; continue
            j = i
            while j + 1 < len(q) and q[j + 1] not in _on: j += 1
            run, a, b = [s for s in q[i:j + 1] if _real(s)], q[i - 1] if i else None, q[j + 1] if j + 1 < len(q) else None
            i = j + 1
            home = next((l for l in [m] + [x for x in cand if x is not m and group(x['kind']) == group(c['kind'])] if a is not None and b is not None and
                         any({x, y} == {a, b} for x, y in zip(l['stops'], l['stops'][1:])) and not (l['exp'] and l is not m)), None) if a is not None and b is not None else None
            if home:
                k = next(k for k in range(len(home['stops']) - 1) if {home['stops'][k], home['stops'][k + 1]} == {a, b})
                home['stops'][k + 1:k + 1] = run if home['stops'][k] == a else run[::-1]; nres['stations between'] += len(run)
            else:
                st = ([a] if a is not None else []) + run + ([b] if b is not None else [])
                if len(st) < 2: continue
                if not c['fallback'] and m in cand and st[0] != run[0] and a in allst(m) or not c['fallback'] and b is not None and b in allst(m) and m in cand:
                    m['branches'].append(st if a is not None else st[::-1]); m['ways'] = sorted(set(m['ways']) | set(c['ways'])); nres['branches'] += 1
                else:
                    n = dict(c, stops=st, branches=[], loop=0); n['all'] = set(st); cand.append(n); nres['lines'] += 1
                    n['kind'] = c['kind'] if c['kind'] not in 'rs' else 's' if m['kind'] == 's' else c['kind']
            _on.update(run)
            if VERBOSE: print('  only on a dropped line:', [stations[s][0] for s in run], c['ts'][0].get('name'), '| of', m['ts'][0].get('name'), stations[run[0]][8])
for c in cand: c['all'] = allst(c)
log('stations kept from dropped lines', dict(nres))
log('after duplicates', len(cand), dict(ndup), Counter(c['kind'] for c in cand))

# ---- confirmed stations still on no line: into the stopping lines on whose track they lie
FAMK = {'rail': 'hrslm', 'metro': 'mlsrt', 'tram': 'tlsm', 'funicular': 'flr'}      # (kinds overlap: a light rail typed as rail)
# (never the own stations of a tourist line an audit took off, "n<node>" in ref/drops.json: they would go to the next line that runs past)
def conf_recs(): return {(station_for(n), fam): n for fam, ns in CONF.items() for n in ns if n not in NOLINE and NODES[n][2].get('name') and active(NODES[n][2])}
if CONF:
    onk = defaultdict(set)
    for c in cand:
        for s in allst(c): onk[s].add(c['kind'])
    recs = conf_recs(); cc_ok = lambda n: country_code(*NODES[n][:2]) not in EXCLUDE
    miss = {k: n for k, n in recs.items() if not onk[k[0]] & set(FAMK[k[1]])}
    pt = sorted({(k[1], n) for k, n in recs.items()}); pg = Grid((((fam, n), *NODES[n][:2]) for fam, n in pt), 0.003)
    ms = {(k[1], n) for k, n in miss.items()}; mc = {(math.floor(NODES[n][0] / 0.003) + i, math.floor(NODES[n][1] / 0.003) + j) for f_, n in ms for i in (-1, 0, 1) for j in (-1, 0, 1)}
    offer = defaultdict(list)            # missing (family, node) -> [(line, its share of the confirmed stations on its track)]
    for ci, c in enumerate(cand):
        if not c['ways'] or len(c['stops']) < 2 or c['rids'] & EXACT: continue
        P, _ = samples(c['ways'], 0.001); cs = set(map(tuple, np.unique(np.floor(P / 0.003).astype(np.int64), axis=0).tolist()))
        if not cs & mc: continue
        cs = {(x + i, y + j) for x, y in cs for i in (-1, 0, 1) for j in (-1, 0, 1)}
        near = [k for q in cs for k, _, _ in pg.c.get(q, ()) if c['kind'] in FAMK[k[0]] and not (k[0] == 'tram' and c['kind'] == 'm')]
        if not near: continue
        d = NearIdx(P, 0.003).near([NODES[n][:2] for _, n in near])[1].tolist(); lim = 45 if c['kind'] == 't' else 140
        near = [k for k, x in zip(near, d) if x <= (70 if c['kind'] == 't' else 150)]
        if c['kind'] in 'hrs': near = [k for k in near if k[0] not in ('tram', 'metro') or sum((x, k[0]) in recs and (x, 'rail') not in recs for x in allst(c)) >= 3]      # (stops
        mine = [k for k in near if k in ms]                                                    # beside a railway's track: only a tram-train's)
        if not mine: continue
        have = allst(c); stg = Grid(((s, *stations[s][2:4]) for s in have), 0.005); r = 120 if c['kind'] == 't' else 450
        rs = {station_for(n) for _, n in near}; hit = sum(s in have or bool(stg.near(*stations[s][2:4], r)) for s in rs)
        share = hit / len(rs); km = sum(metres(*stations[a][2:4], *stations[b][2:4]) for a, b in zip(c['stops'], c['stops'][1:])) / 1000
        if c['kind'] in 'hrs' and (c['kind'] == 'h' or c['exp'] and share < 0.8 or share < 0.6 and not (len(rs) <= 12 and km < 150)): continue
        if c['kind'] not in 'hrs' and share < 0.5: continue
        ops = _ro(c['ts'])
        for k in mine:
            o = node_ops(NODES[k[1]][2])
            if not (ops and o and not ops_match(ops, o)): offer[k].append((share, ci))
    ncf = Counter()
    def seat(c, s, n):
        """Where the station goes in the line: (list, index), between two stops it lies between or past an end."""
        P = stations[s][2:4]; best = None; t = c['kind'] in 'tl'
        for q in [c['stops']] + c['branches']:
            for i, (a, b) in enumerate(zip(q, q[1:])):
                A, B = stations[a][2:4], stations[b][2:4]; g = metres(*A, *P) + metres(*P, *B) - metres(*A, *B)
                if best is None or g < best[0]: best = (g, metres(*A, *B), min(metres(*A, *P), metres(*P, *B)), q, i + 1)
        if best and best[0] <= max(200 if t else 500, 0.4 * best[1]) and best[2] > (90 if t else 250): return best[3], best[4]
        q = c['stops']; gs = sorted(metres(*stations[a][2:4], *stations[b][2:4]) for a, b in zip(q, q[1:])); med = gs[len(gs) // 2]
        for e, f_, i in ((q[0], q[1], 0), (q[-1], q[-2], len(q))):
            a = metres(*stations[e][2:4], *P)
            if (90 if t else 250) < a <= max(3 * med, 1000 if t else 4000) and metres(*stations[f_][2:4], *P) > max(a, metres(*stations[f_][2:4], *stations[e][2:4])): return q, i
        return None
    for k, os_ in sorted(offer.items(), key=lambda a: a[0]):
        s = station_for(k[1]); os_.sort(key=lambda a: (-round(a[0], 1), len(cand[a[1]]['stops']) < 3, -len(cand[a[1]]['stops']))); done = 0
        for share, ci in os_:
            if done and k[0] == 'rail': break                # a railway station: into the line that stops at the most of its stations
            c = cand[ci]; w = seat(c, s, k[1])
            if w and s not in allst(c): w[0].insert(w[1], s); done += 1; c['all'] = allst(c)
        ncf[k[0] if done else k[0] + ' not placed'] += 1
        if VERBOSE and done: print('  confirmed station added:', stations[s][0], stations[s][8], k[0], '| to', [cand[ci]['ts'][0].get('name') for _, ci in os_[:3]])
    log('confirmed stations on no line', len(miss), 'placed', dict(ncf))

# ---------------------------------------------------------------- stop order and direction
def untangle(seq, k=1.3):
    """A stop list that zigzags (listed out of order: no track to order it by, or one the track did not explain; its path
    over k times its extent) -> the shortest path through its stops."""
    if len(seq) < 4 or len(seq) > 300: return seq
    X = np.array([stations[s][2:4] for s in seq]); D = dmatrix(X)
    plen = D[np.arange(len(seq) - 1), np.arange(1, len(seq))].sum()
    if plen <= k * D.max(): return seq
    o = path_order(X)
    if D[o[:-1], o[1:]].sum() > 0.85 * plen: return seq
    return [seq[i] for i in (o if D[o[0], 0] <= D[o[-1], 0] else o[::-1])]
def dmatrix(X):
    P = np.column_stack([X[:, 0] * math.cos(math.radians(float(X[:, 1].mean()))), X[:, 1]]) * 111195
    return np.hypot(*(P[:, None, :] - P[None, :, :]).transpose(2, 0, 1))
def path_order(X):
    """Order points (lon, lat) along a corridor: start at the one farthest from the centre, walk to the nearest
    unvisited one, then untangle with 2-opt (a shortest open path). Returns indices."""
    if len(X) < 3: return list(range(len(X)))
    D = dmatrix(X)
    start = int(np.argmax(np.hypot(*(X - X.mean(0)).T)))
    order, left = [start], set(range(len(X))) - {start}
    while left:
        u = order[-1]; v = min(left, key=lambda j: D[u, j]); order.append(v); left.discard(v)
    n = len(X); D = np.pad(D, (0, 1)); o = np.array(order + [n])    # a free end: node n, 0 m from everything
    for _ in range(50):
        improved = False
        for a in range(n - 2):
            b = np.arange(a + 2, n)
            gain = D[o[a], o[a + 1]] + D[o[b], o[b + 1]] - D[o[a], o[b]] - D[o[a + 1], o[b + 1]]
            k = int(np.argmax(gain))
            if gain[k] > 1: o[a + 1:b[k] + 1] = o[a + 1:b[k] + 1][::-1].copy(); improved = True
        if not improved: break
    return o[:n].tolist()
# ---- stations that only services OSM does not map call at (the regional trains Bologna - Rimini, Helsinki's new tram):
# their timetabled route. A line whose stops are (nearly) all on that route is the route: it gets the stations it misses, on
# its track or past it; else the route's stretch round the missing stations is a line of its own, on the shortest track
if TIMETABLE and CONF:
    T0_ = time.time(); recs = conf_recs(); onk = defaultdict(set)
    for c in cand:
        for s in allst(c): onk[s].add(c['kind'])
    U = {k: n for k, n in recs.items() if not onk[k[0]] & set(FAMK[k[1]] + 't' if len(REC_N[k[0]]) > 1 else FAMK[k[1]]) and cc_of(n) not in EXCLUDE}
    # (a second record of a station that is on a line: "S Frankfurter Allee", "Nikolassee (Wannseebahn)")
    _og = Grid(((s, *stations[s][2:4]) for s in list(onk)), 0.005); _nr = {'rail': 350, 'metro': 200, 'tram': 90, 'funicular': 150}
    for k in list(U):
        if any(x != k[0] and onk[x] & set(FAMK[k[1]]) and (d <= _nr[k[1]] or same_name(stations[x][0], stations[k[0]][0])) for d, x in _og.near(*stations[k[0]][2:4], 2 * _nr[k[1]])): del U[k]
    LAYER = {'rail': ('rail', 'narrow_gauge'), 'metro': ('subway', 'light_rail', 'monorail'), 'tram': ('tram', 'light_rail'), 'funicular': ('funicular',)}
    # (a tram route's "Matsuyama" matched to the railway station of that name, a TGV's airport stop to the shuttle's)
    def fam_node(n, fam): return any(mode_ok(NODES[n][2], m) for m in {'rail': ('train',), 'tram': ('tram', 'light_rail'), 'funicular': ('funicular',),
                                                                       'metro': ('subway', 'light_rail', 'monorail', 'tram')}[fam]) or fam == 'rail' and not is_urban_station(NODES[n][2])
    byr = defaultdict(list); TR = []
    un = {n for k, n in U.items()}; ur = {k for k in U}
    for fam, sh, lg, ag, trips, ns in TIMETABLE:
        ns = [n for n in ns if n in NODES and active(NODES[n][2]) and cc_of(n) not in EXCLUDE]
        rs = {station_for(n): n for n in ns if fam_node(n, fam)}
        if len(rs) < 2 or not any((s, fam) in ur for s in rs) or HSR.search(f'{sh} {lg} {ag}') or MUSEUM_OP.search(f'{lg} {ag}' if fam == 'rail' else ag): continue
        for s in rs:
            if (s, fam) in ur: byr[(s, fam)].append(len(TR))
        TR.append((fam, sh, lg, ag, trips, rs))
    # track cells round those routes' stations, and the ways of each layer there
    CZ = 0.05; need = set()
    for fam, sh, lg, ag, trips, rs in TR:
        X = np.array([NODES[n][:2] for n in rs.values()])
        if np.ptp(X[:, 0]) > 25 or np.ptp(X[:, 1]) > 15: continue
        o = path_order(X) if len(X) < 400 else range(len(X)); X = X[o]
        for a, b in zip(X[:-1], X[1:]):
            m = int(np.abs(b - a).max() / CZ) + 1; e = 1 if fam != 'rail' else 1 + int(np.abs(b - a).max() / 0.4)
            for i in range(m + 1):
                x, y = a + (b - a) * i / m; cx, cy = math.floor(x / CZ), math.floor(y / CZ)
                need.update((cx + i_, cy + j_) for i_ in range(-e, e + 1) for j_ in range(-e, e + 1))
    CW = defaultdict(set)
    for w, v in WAYS.items():
        t = v[0]
        if t.get('service') or t.get('usage') in ('industrial', 'military', 'test', 'tourism') or t.get('railway:preserved') == 'yes' or t.get('railway') == 'preserved': continue
        P = v[1][::max(1, len(v[1]) // 4)]
        for x, y in {(math.floor(x / CZ), math.floor(y / CZ)) for x, y in (*P.tolist(), v[1][-1].tolist())}:
            if (x, y) in need: CW[(x, y)].add(w)
    log('timetabled routes with stations on no line', len(TR), 'stations', len(U), 'cells', len(need))
    def route_track(fam, ns):
        """The ways of the shortest path along the family's track through the nodes ns, in order; None when there is none."""
        X = [NODES[n][:2] for n in ns]; ws = set()
        for a, b in zip(X[:-1], X[1:]):
            m = int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / CZ) + 1; e = 1 if fam != 'rail' else 1 + int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / 0.4)
            for i in range(m + 1):
                cx, cy = math.floor((a[0] + (b[0] - a[0]) * i / m) / CZ), math.floor((a[1] + (b[1] - a[1]) * i / m) / CZ)
                for i_ in range(-e, e + 1):
                    for j_ in range(-e, e + 1): ws |= CW.get((cx + i_, cy + j_), set())
        ws = [w for w in ws if WAYS[w][0].get('railway') in LAYER[fam]]
        if not ws: return None
        ws.sort(); C = np.concatenate([WAYS[w][1] for w in ws]); RF = np.concatenate([WAYS[w][2] for w in ws]).tolist()
        d_ = NearIdx(C, 0.005).near(X); lim = 600 if fam == 'rail' else 200
        if (d_[1] > lim).any(): return None
        near_ = [{RF[int(j)]} for j in d_[0]]         # every track at the station, not only the nearest
        for i, (x, y) in enumerate(X):
            dd = np.hypot((C[:, 0] - x) * math.cos(math.radians(y)), C[:, 1] - y) * 111195
            near_[i] |= {RF[j] for j in np.nonzero(dd < min(d_[1][i] + 60, lim))[0].tolist()}
        u_, k_ = np.unique(np.array(RF), return_counts=True); cutn = set(u_[k_ > 1].tolist()).union(*near_); adj = defaultdict(list)
        for w in ws:
            c_, r_ = WAYS[w][1], WAYS[w][2].tolist(); cum = np.concatenate([[0], np.cumsum(np.hypot(np.diff(c_[:, 0]) * math.cos(math.radians(c_[0, 1])), np.diff(c_[:, 1])))]) * 111195
            ix = [i for i in range(len(r_)) if i in (0, len(r_) - 1) or r_[i] in cutn]
            for a, b in zip(ix, ix[1:]): L = float(cum[b] - cum[a]); adj[r_[a]].append((r_[b], L, w)); adj[r_[b]].append((r_[a], L, w))
        out, tot, straight, src = set(), 0.0, 0.0, near_[0]
        for i in range(1, len(ns)):
            goal = near_[i]; dist = {v: 0.0 for v in src}; prev = {}; h = [(0.0, v) for v in src]; heapq.heapify(h); st_ = metres(*X[i - 1], *X[i]); got = None
            while h:
                du, x = heapq.heappop(h)
                if du > dist[x]: continue
                if x in goal: got = x; break
                if du > 3 * st_ + 3000: break
                for y, L, w in adj[x]:
                    if du + L < dist.get(y, 1e18): dist[y] = du + L; prev[y] = (x, w); heapq.heappush(h, (du + L, y))
            if got is None: return None
            tot += dist[got]; straight += st_; x = got
            while x in prev: x, w = prev[x]; out.add(w)
            src = near_[i]
        return sorted(out) if tot <= 1.7 * straight + 2000 else None
    at = defaultdict(set)
    for ci, c in enumerate(cand):
        for s in allst(c): at[s].add(ci)
    ntt = Counter()
    def still(rs, fam): return [s for s in rs if (s, fam) in U]
    def served_now(s, fam): U.pop((s, fam), None)
    def hits_(ci, rs): return sum(s in rs for s in allst(cand[ci]))
    order_ = sorted(byr, key=lambda k: (k[1], -max(len(still(TR[i][5], k[1])) for i in byr[k]), k[0]))
    for key in order_:
        if key not in U: continue
        s0, fam = key; cs = []
        for i in byr[key]:
            _, sh, lg, ag, trips, rs = TR[i]; ms = still(rs, fam); hits = Counter(ci for s in rs for ci in at[s])
            fit = [(len(allst(cand[ci])), ci) for ci, h in hits.items() if cand[ci]['kind'] in FAMK[fam] and cand[ci]['kind'] != 'h' and not cand[ci]['rids'] & EXACT and h >= 0.6 * len(allst(cand[ci]))]
            fit = [(k_, ci, hits[ci] >= 0.85 * k_) for k_, ci in fit]
            cs.append((len(ms), trips, -len(rs), i, sorted(fit, key=lambda a: (-a[2], -a[0], a[1]))[:8]))
        done = ''
        for nm, trips, _, i, fit in sorted(cs, key=lambda a: a[:4], reverse=True):       # its routes with a line on the map
            rs = TR[i][5]
            for k_, ci, whole in fit:
                full = k_ >= 8 and hits_(ci, rs) >= 0.85 * len(allst(cand[ci]))
                c = cand[ci]; ms = still(rs, fam)
                same = bool(c['ref'] and canon(good_ref(TR[i][1], '')) == canon(c['ref']))
                X = [stations[s][2:4] for s in ms]; dd = NearIdx(samples(c['ways'])[0], 0.005).near(X)[1].tolist() if c['ways'] else [1e9] * len(ms)
                lim = 60 if c['kind'] == 't' else 300; put = []
                for s, x in zip(ms, dd):
                    w = seat(c, s, rs[s]) if x <= lim else None
                    if w: w[0].insert(w[1], s); put.append(s)
                off = [s for s in ms if s not in put]
                if off and whole and (same or len(off) <= 2 or full and len(off) <= 0.4 * k_) and (fam != 'rail' or len(off) <= 0.5 * k_):                 # past the line's track: a run from its nearest stop
                    o = path_order(np.array([stations[s][2:4] for s in off])); run = [off[j] for j in o]; have = [s for s in allst(c) if s not in put]
                    d0, d1 = (min((metres(*stations[s][2:4], *stations[e][2:4]), s) for s in have) for e in (run[0], run[-1]))
                    if d1 < d0: run = run[::-1]; d0 = d1
                    nd = lambda s: rs.get(s) or next((n for n in REC_N[s] if n in NODES), None)
                    seq = [nd(d0[1])] + [rs[s] for s in run]
                    tw = route_track(fam, seq) if None not in seq else None
                    if tw:
                        q = c['stops']; c['ways'] = sorted(set(c['ways']) | set(tw)); put += run
                        if d0[1] == q[-1]: q.extend(run)
                        elif d0[1] == q[0]: q[0:0] = run[::-1]
                        else: c['branches'].append([d0[1]] + run)
                if put:
                    c['all'] = allst(c); done = 'into'
                    for s in put: at[s].add(ci); served_now(s, fam)
                    if VERBOSE: print('  timetable: into', c['ts'][0].get('name'), c['cc'], '|', [stations[s][1] or stations[s][0] for s in put][:12], '| route', TR[i][1:4])
                if key not in U: break
            if key not in U: break
        if key in U and fam == 'rail':       # a long-distance train's stop on a railway line that has its stops before and after it (Surat Thani)
            for i in sorted(byr[key], key=lambda i: (-TR[i][4], i))[:12]:
                rs = TR[i][5]; q = list(rs)
                if len(q) < 3 or len(q) > 400: continue
                q = [q[j] for j in path_order(np.array([stations[s][2:4] for s in q]))]; j = q.index(s0); nb = q[max(0, j - 1):j] + q[j + 1:j + 2]
                cs_ = [ci for ci in set.intersection(*(at[s] for s in nb)) if cand[ci]['kind'] in FAMK[fam] and cand[ci].get('fallback') and cand[ci]['ways'] and not cand[ci]['rids'] & EXACT]
                for ci in sorted(cs_, key=lambda ci: (-len(allst(cand[ci])), ci)):
                    c = cand[ci]
                    if NearIdx(samples(c['ways'])[0], 0.005).near([stations[s0][2:4]])[1][0] > 300: continue
                    w = seat(c, s0, rs[s0])
                    if w:
                        w[0].insert(w[1], s0); c['all'] = allst(c); at[s0].add(ci); served_now(s0, fam); done = 'on its line'
                        if VERBOSE: print('  timetable: on its line', c['ts'][0].get('name'), c['cc'], stations[s0][1] or stations[s0][0], '| route', TR[i][1:4])
                        break
                if key not in U: break
        if key in U and fam == 'rail' and (big := [TR[i][5] for i in byr[key] if len(TR[i][5]) > 150]):      # a feed that gives a whole operator one
            rs = big[0]; P0 = stations[s0][2:4]; best = None      # route (PolRegio's 1,563 stops): the local line that runs past it, where its stops are closest
            for ci in sorted({ci for q in big for s in q if metres(*stations[s][2:4], *P0) < 30000 for ci in at[s]}):
                c = cand[ci]
                if c['kind'] not in 'rs' or c['exp'] or not c['ways'] or c['rids'] & EXACT: continue
                if NearIdx(samples(c['ways'])[0], 0.005).near([P0])[1][0] > 250: continue
                w = seat(c, s0, rs.get(s0, next(q[s0] for q in big if s0 in q)))
                if not w or not 0 < w[1] < len(w[0]): continue
                g_ = metres(*stations[w[0][w[1] - 1]][2:4], *stations[w[0][w[1]]][2:4])
                if g_ < 40000 and (best is None or g_ < best[0]): best = (g_, ci, w)
            if best:
                g_, ci, w = best; c = cand[ci]; w[0].insert(w[1], s0); c['all'] = allst(c); at[s0].add(ci); served_now(s0, fam); done = 'on a line past it'
                if VERBOSE: print('  timetable: on a line past it', c['ts'][0].get('name'), c['cc'], stations[s0][1] or stations[s0][0], f'{g_ / 1000:.0f} km')
        if key in U:             # none: the route itself, its stretch round the missing stations
            for nm, trips, _, i, fit in sorted(cs, key=lambda a: a[:4], reverse=True)[:6]:
                _, sh, lg, ag, trips, rs = TR[i]; sh = re.sub(r':\w+:|[\U0001F000-\U0001FAFF\u2B00-\u2BFF\uFE0F]', '', sh).strip()      # ":blue_square:6"
                if len(rs) > 400: continue
                if fam in ('tram', 'metro') and trips and nm < 3 and nm < 0.25 * len(rs): continue       # (one stop of a diversion: not a second line over the whole route)
                q = list(rs); q = [q[j] for j in path_order(np.array([stations[s][2:4] for s in q]))]; ms = [j for j, s in enumerate(q) if (s, fam) in U]
                if not trips:           # a line of a register (N02: a whole network's stops, or 500 km of main line): the missing stretch
                    q = [q[j] for j in ms]; g = [(metres(*stations[s][2:4], *stations[e][2:4]), s) for e in (q[0], q[-1]) for s in rs if (s, fam) not in U]
                    if g: d0, a = min(g); q = q + [a] if metres(*stations[a][2:4], *stations[q[-1]][2:4]) == d0 else [a] + q
                elif fam == 'rail' and km_of(q) > 150: q = q[max(0, ms[0] - 1):ms[-1] + 2]
                tw = route_track(fam, [rs[s] for s in q])
                if tw is None and len(q) > 3: q = q[max(0, ms[0] - 1):ms[-1] + 2] if len(q) != ms[-1] + 2 - max(0, ms[0] - 1) else q; tw = route_track(fam, [rs[s] for s in q])
                if not tw or len(q) < 2 or any(rs[s] in NOLINE for s in q): continue
                mode = {'rail': 'train', 'metro': 'subway', 'tram': 'tram', 'funicular': 'funicular'}[fam]
                t = {'type': 'route', 'route': mode, 'operator': ag, '_synthetic': '1'}
                if fam != 'rail': t.update({'ref': sh, 'name': sh if not lg or re.fullmatch(r'(?i)(?:tram|metro|m|t|line|linie|ligne|bus|funiculaire)?\s*[a-z]?', lg.strip()) else lg})
                elif re.fullmatch(r'(?:S|RE|RB|R|L|TER|IC) ?\d{1,3}[A-Z]?', sh): t['ref'] = sh
                ref = good_ref(t.get('ref'), t.get('name', '')); kind = kind_of(mode, [t], t, tw, q, ref); op, logo = operator_of([t], kind in 'mltf')
                rid = -(8 * 10 ** 9 + zlib.crc32(' '.join(map(str, sorted((rs[q[0]], rs[q[-1]], len(q))))).encode()) % 10 ** 9)
                c = {'kind': kind, 'ref': ref, 'ts': [t], 'mt': None, 'main_t': t, 'mode': mode, 'stops': q, 'branches': [], 'masters': [], 'rids': {rid}, 'exp': False, 'loop': 0,
                     'ways': tw, 'op': op, 'logo': logo, 'master': False, 'anchor': False, 'fallback': fam == 'rail', 'night': False, 'fam': families([t]), 'colour': '', 'net': ag, 'all': set(q)}
                if any(rs[s] in TOUR_NODES for s in q): TOUR.add(rid)
                c['cc'] = line_cc(c); cand.append(c); done = 'line'; ci = len(cand) - 1
                for s in q: at[s].add(ci); served_now(s, fam)
                print('  timetable: new line', c['cc'], kind, [stations[s][1] or stations[s][0] for s in q][:30], '| route', sh, lg, ag, trips)
                break
        ntt[f'{fam} {done or "not placed"}'] += 1
        if not done and VERBOSE: print('  timetable: not placed', cc_of(U[key]), fam, stations[s0][1] or stations[s0][0], '| routes', [TR[i][1:5] for i in byr[key]][:3])
    log('stations from timetabled routes', dict(ntt), f'{time.time() - T0_:.0f}s')
# a stop of another railway beside the line, checked by hand (ref/nodes.json "not" {relation: [name, ...]}: the cable car's Toriimae on
# the Kintetsu Nara Line, Hiroshima's trams on the San'yō Line, the Osaka Metro's Sekime-Seiiku on the Keihan Line)
# ({name: node}: the line's own station there, Himeji for the San'yō Railway's San'yō-Himeji)
_not = {int(k): v if isinstance(v, dict) else dict.fromkeys(v) for k, v in _nj.get('not', {}).items()}
for c in cand:
    if not (_x := {n: v for r in c['rids'] for n, v in _not.get(r, {}).items()}): continue
    _own = {n: station_for(v) for n, v in _x.items() if v in NODES}
    _k = lambda q: list(dict.fromkeys(_own.get(stations[s][0], s) for s in q if stations[s][0] not in _x or stations[s][0] in _own)) if not c['loop'] else q
    if len(_k(c['stops'])) < 2: continue
    n0 = len(allst(c)); c['stops'] = _k(c['stops']); c['branches'] = [q for q in map(_k, c['branches']) if len(q) >= 2]; c['all'] = allst(c)
    if VERBOSE: print('  not on this line:', c['ts'][0].get('name'), n0 - len(c['all']), sorted(_x))
# one station twice in a row on a line: two records of a name up to 700 m apart that are not one station on the map (the Keiyō Line's
# platforms at Tōkyō beside the Shinkansen's): the one on the line's track, or else with more lines, stays. Not on trams (a stop on either side of a junction)
_nl = Counter(s for c in cand for s in set(c['all'])); _tw = Counter()
for c in cand:
    if c['kind'] in 'tlf' or c['loop']: continue
    _bad = set()
    for q in [c['stops']] + c['branches']:
        for a, b in zip(q, q[1:]):
            if a != b and stations[a][0] == stations[b][0] and stations[a][8] == stations[b][8] and metres(*stations[a][2:4], *stations[b][2:4]) < 700:
                da, db = (dist_to_ways(c['ways'], *stations[x][2:4]) for x in (a, b)) if c['ways'] else (0, 0)
                _bad.add(max((da, a), (db, b))[1] if min(da, db) < 100 and max(da, db) > 2 * min(da, db) + 15 else min((a, b), key=lambda s: (_nl[s], -s)))
    if not _bad or len(set(c['all']) - _bad) < 2: continue
    c['stops'] = [s for s in c['stops'] if s not in _bad]
    c['branches'] = [q for q in ([s for s in q if s not in _bad] for q in c['branches']) if len(q) >= 2]; c['all'] = allst(c)
    for s in _bad: _tw[stations[s][0]] += 1
    if VERBOSE: print('  station twice in a row:', c['ts'][0].get('name'), [stations[s][:4] for s in _bad])
log('stations twice in a row taken off', sum(_tw.values()), dict(_tw.most_common(12)))
def reseat(seq, lim):
    """One stop listed at the wrong place (Newark Airport after New Brunswick; Chemnitz's "Gablenz" before the other end of the
    line): put where the line passes it, or at the end it lies next to. Not a stop the train really goes out of its way for (a
    spur's end, a reversal): it lies on the line's path nowhere else."""
    n = 0
    for _ in range(6):
        if len(seq) < 5: return seq, n
        X = np.array([stations[s][2:4] for s in seq]); D = dmatrix(X); L = len(seq); i = np.arange(1, L - 1); best = None
        gaps = D[np.arange(L - 1), np.arange(1, L)]; med = float(np.median(gaps))
        det = np.concatenate(([D[0, 1]], D[i - 1, i] + D[i, i + 1] - D[i - 1, i + 1], [D[-1, -2]]))
        for k in np.argsort(-det)[:5].tolist():
            if det[k] < lim: break
            end = k in (0, L - 1)
            if end and det[k] < 5 * med: continue
            r = [x for x in range(L) if x != k]; a, b = np.array(r[:-1]), np.array(r[1:])
            g = D[a, k] + D[k, b] - D[a, b]; m = int(np.argmin(g))
            if g[m] < 0.12 * det[k] and g[m] <= max(150, 0.25 * D[a[m], b[m]]): best = (k, r[:m + 1] + [k] + r[m + 1:], r[m]); break
            e, o = min((D[r[0], k], [k] + r), (D[r[-1], k], r + [k]), key=lambda q: q[0])
            if e < 0.3 * det[k] and e <= max(2.5 * med, 400) and (not end or e < 0.3 * D[r[0], r[-1]]): best = (k, o, r[0] if o[0] == k else r[-1]); break
        if best is None: return seq, n
        k, o, at = best
        if VERBOSE: print('  stop moved:', stations[seq[k]][0], stations[seq[k]][8], '| from beside', stations[seq[k - 1 if k else 1]][0], '| to beside', stations[seq[at]][0])
        seq = [seq[x] for x in o]; n += 1
    return seq, n
for c in cand:
    if c['loop'] and len(c['stops']) >= 4:      # a loop's stops go round once (~pi x its diameter), not back and forth
        D = dmatrix(np.array([stations[s][2:4] for s in c['stops']])); L = len(D); g = D[np.arange(L), np.roll(np.arange(L), -1)]; k = int(np.argmax(g))
        c['loop'] = int(g.sum() <= 4 * D.max() and g[k] < 0.6 * D.max())
        if g[k] >= 0.6 * D.max(): c['stops'] = c['stops'][k + 1:] + c['stops'][:k + 1]       # a line listed from its second stop round to its first ("Gablenz", Chemnitz 5)
    if not c['loop']: c['stops'] = untangle(c['stops'], 1.3 if not c['ways'] else 2)
nrs = 0
for c in cand:
    if not c['loop'] and c['kind'] in 'hrstlm':
        c['stops'], n = reseat(c['stops'], 3000 if c['kind'] in 'hrs' else 900); nrs += n
log('stops moved to where the line passes them', nrs)
def fit(s, x):
    """How well station record s matches a place name x from a line name or from= / to= tag."""
    kx = skey(stn_name({'name': x})) if x else ''
    if len(kx) < 2: return 0
    ks = {skey(stations[s][0]), skey(stations[s][1]), skey(rec_mk[s])} - {''}
    if kx in ks: return 3
    if any(len(k) >= 4 and len(kx) >= 4 and (kx in k or k in kx) for k in ks): return 2
    return 1 if any(k[:4] == kx[:4] for k in ks if len(kx) >= 4) else 0
def ends_of(c):
    """(start, end) name pairs the line's name and tags give: "A – B" descriptions (native and English), from= / to=; the
    tag set the line's name comes from, else the main route's (the stop list reads in the name's direction)."""
    for t in (c['nt'], c['main_t']):
        out = []
        for k in ('name', 'name:en'):
            p = desc(t.get(k)).split(' – ') if desc(t.get(k)) else []
            if len(p) >= 2: out += [(p[0], p[-1])] * 2
        for sfx in ('', ':en'):
            if t.get('from' + sfx) and t.get('to' + sfx): out.append((t['from' + sfx], t['to' + sfx]))
        if out: return out
    return []
_ol = defaultdict(set)         # operator / network values that several lines carry: an operator's, not a line's name
for i, c in enumerate(cand):
    for t in c['ts']:
        for k in OPKEYS:
            if t.get(k): _ol[first(t.get(k)).lower()].add(i)
OPLIKE.update(v for v, x in _ol.items() if len(x) >= 3 and not LINE_REL.search(v))
for c in cand:      # the tag set that names the line: the first with a name that is not only a category, number or operator
    tss = ([c['mt']] if c['mt'] else []) + ([c['main_t']] if c['anchor'] else []) + c['masters'] + [c['main_t']] + c['ts']
    c['nt'] = c['mt'] if c['mt'] and c['mt'].get('_system') else \
        next((t for t in tss if clean_name(t.get('name')) and not generic(strip_no(clean_name(t.get('name'))), c['ts'])), c['main_t'])
nrev = 0
for c in cand:
    st = c['stops']; fw = rv = 0
    for a, b in ends_of(c):
        fw += fit(st[0], a) + fit(st[-1], b); rv += fit(st[0], b) + fit(st[-1], a)
    if rv > fw: c['stops'] = st[::-1]; nrev += 1
log('reversed to their names', nrev)

# ---------------------------------------------------------------- a station trains share with a metro or trams: the trains' name
# ("Zuid" -> Amsterdam Zuid, "Hlavní nádraží" -> Praha hlavní nádraží, "Raków - Dworzec PKP" -> Częstochowa Raków), when it says
# more, or the local stop is only named after the station; not a name of its own (Atlantic Avenue-Barclays Center, Белорусская)
_STNWORD = re.compile(r'(?i)bahnhof|\bbf\b|\bhbf\b|\bgare?\b|\bgara\b|\bstation\b|\bstn\b|станция|вокзал|nádraží|dworzec|\bpkp\b|centraal|estaci[óo]n?\b|stazione|estação')
_nren = 0
for j, ns in REC_N.items():
    cur = stations[j][0]; ns = [n for n in ns if n in NODES]
    if len(ns) < 2 or not cur or not any(sname(n) == cur and is_urban_station(NODES[n][2]) or NODES[n][2].get('railway') == 'tram_stop' for n in ns): continue
    tr = [n for n in ns if mode_ok(NODES[n][2], 'train') and NODES[n][2].get('railway') in ('station', 'halt') and not is_urban_station(NODES[n][2]) and named(n)]
    if not tr or any(sname(n) == cur for n in tr): continue
    n = max(tr, key=lambda n: (same_name(sname(n), cur) > 0, NODES[n][2].get('train') == 'yes', bool(NODES[n][2].get('uic_ref')), -n)); new = sname(n)
    a, b = set(ntok(cur)), set(ntok(new))
    if re.match(r'[A-Z]{1,3}\d', new) or not (a < b or _STNWORD.search(cur)): continue
    if a == b and _STNWORD.search(new): continue
    if VERBOSE: print('  trains\' name:', stations[j][8], cur, '->', new)
    lon, lat, t = NODES[n]; stations[j][0] = new; stations[j][1] = english_station(new, t, lon, lat, stations[j][8]); _nren += 1
log('stations named as trains name them, not the metro or tram stop', _nren)
# ---------------------------------------------------------------- stations: "Canberra Station", "Azim Nagar Railway Station, Gopalpur, Natore"
_PLAIN = re.compile(r'(.{3,}?),?\s+(?:(?:[Rr]ailway|[Tt]rain|[Rr]ail)\s+)?(?:[Ss]tation|[Rr]ailstation|Rel Shteshan)(?:,.*)?'); _npl = 0
_KEEPS = re.compile(r'(?i)(?:.*\b)?(?:union|central|centraal|main|bus|police|power|fire|penn|metro|airport|street|johannesburg park|phase \d+)|(?:the |lower |upper |middle |old |new |east |west |north |south |town |city |summit |railway |park )+')
for s in stations:
    if s[8] in ('US', 'CA') or not s[1] or s[4] and s[4] not in 'hrs': continue
    for i in (0, 1):
        m = _PLAIN.fullmatch(s[i] or '') or i and re.fullmatch(r'(.{3,}) Railway(?= Junction)( Junction)', s[i])
        if m and not re.search(r' (?:old|new)$', m[1]) and not _KEEPS.fullmatch(m[1] + (' ' if re.fullmatch(r'\w+', m[1]) else '')) and not _KEEPS.fullmatch(m[1]): s[i] = ''.join(m.groups()).strip(' ,'); _npl += i
        elif re.match(r'Railway Station(?:,)? \w', s[i] or ''): s[i] = re.sub(r'^Railway Station,? ', '', s[i]); _npl += i
log('station names without the word station', _npl)
# clumsy English names (mostly Wikidata's labels), corrected by hand: ref/nodes.json "en" {name shown: right name}
_en = _nj.get('en', {}); _nen = [s for s in stations if s[1] in _en]
for s in _nen: s[1] = _en[s[1]]
log('English names corrected by hand', len(_nen), 'of', len(_en))
# ---------------------------------------------------------------- stations: one English spelling per name within 3 km ("Tōkyō" / "Tokyo")
by_name = defaultdict(list)
for i, s in enumerate(stations): by_name[skey(s[0])].append(i)
for name, ids in by_name.items():
    if len(ids) < 2 or not name: continue
    for i in ids:
        grp = [j for j in ids if abs(stations[j][2] - stations[i][2]) < 0.03 and abs(stations[j][3] - stations[i][3]) < 0.03]
        ens = [stations[j][1] for j in grp if stations[j][1] and stations[j][1] != stations[j][0] or latin(stations[j][0])]
        if len(set(ens)) > 1:
            best = max(set(ens), key=lambda e: (ens.count(e), e.isascii(), -len(e)))
            for j in grp: stations[j][1] = best

# ---------------------------------------------------------------- names
MODE_WORD = {'t': 'Tram', 'f': 'Funicular', 'm': 'Line', 'l': 'Line'}
SEN = defaultdict(Counter)          # native station name -> its English names (for line names built from place names)
for st in stations:
    if st[0] and latin(st[1]) and not latin(st[0]): SEN[st[0]][st[1]] += 1
CAT_WORDS = {'трамвай': 'Tram', 'тролейбус': 'Trolleybus', 'троллейбус': 'Trolleybus', 'метро': 'Metro', 'лінія': 'Line', 'линия': 'Line',
             'фунікулер': 'Funicular', 'фуникулёр': 'Funicular', 'фуникулер': 'Funicular', 'маршрут': 'Route', 'електричка': 'Commuter train',
             'электричка': 'Commuter train', 'поїзд': 'Train', 'поезд': 'Train', 'tramvaj': 'Tram', 'tramvay': 'Tram', 'τρένο': 'Train'}
CAT_EN = re.compile(r'(?i)(?<![\w-])(?:' + '|'.join(sorted(map(re.escape, CAT_WORDS), key=len, reverse=True)) + r')(?![\w-])')
def en_name(c, n):
    """English form of a non-Latin line name: its stations' English names ("בית שמש - נתניה" -> "Beit Shemesh – Netanya",
    not for Chinese / Japanese, whose line names reuse place names read differently), the rest transliterated."""
    if latin(n): return n
    if not (HAN.search(n) or KANA.search(n)):
        for a, b in sorted({(stations[s][0], stations[s][1]) for s in c['all'] if latin(stations[s][1]) and not latin(stations[s][0])},
                           key=lambda p: -len(p[0])):
            n = re.sub(r'(?<![\w-])' + re.escape(a) + r'(?![\w-])', ' ' + b + ' ', n)
    n = re.sub(r'\s+', ' ', CAT_EN.sub(lambda m: ' ' + CAT_WORDS[m.group(0).lower()] + ' ', n).replace('№', ' ')).strip()     # "Tram 26"
    n = ' – '.join(SEN[p].most_common(1)[0][0] if p in SEN else p for p in re.split(r'\s+[-–]\s+', n))
    out = english_line(desc(n) if ' - ' in n else n, {}, c['cc'])
    return re.sub(r'\s+', ' ', out).strip() if out and latin(out) else ''
KMPOST = re.compile(r'(?i)^(?:\w{1,4}\.\s*)?\d+\s*(?:км|km)\b')        # "340 км", "Пл. 59 км": a halt named by its distance
def termini(c):
    st = c['stops']       # the line's end stations, a km-post end as the first named station inside it
    i = next((i for i in range(len(st)) if not KMPOST.match(stations[st[i]][0])), 0)
    j = next((j for j in range(len(st) - 1, -1, -1) if not KMPOST.match(stations[st[j]][0])), len(st) - 1)
    a, b = (stations[st[i]], stations[st[j]]) if i < j else (stations[st[0]], stations[st[-1]])
    if c['loop']:
        b = stations[max(c['stops'], key=lambda s: metres(*a[2:4], *stations[s][2:4]))]
        return f'{a[0]} – {b[0]} – {a[0]}', f'{a[1] or a[0]} – {b[1] or b[0]} – {a[1] or a[0]}'
    for x, y in ends_of(c)[:1]:      # the ends its relation names when the line has them (Lyria "Nice - Genève", not "Nice - Tenay")
        pos = {s: i for i, s in enumerate(st)}; mid = len(st) / 2       # ties: the station nearest that end of the list
        sx = max(sorted(c['all']), key=lambda s: (fit(s, x), -pos.get(s, mid)))
        sy = max(sorted(c['all']), key=lambda s: (fit(s, y), pos.get(s, mid)))
        if sx != sy and fit(sx, x) >= 2 and fit(sy, y) >= 2: a, b = stations[sx], stations[sy]
    return f'{a[0]} – {b[0]}', f'{a[1] or a[0]} – {b[1] or b[0]}'
# a branch named after the junction it leaves ("Ratangarh – Sardarshahr railway") whose own track stops short of it: the
# junction's station sits on the main line's track, so no stop was taken from it. The named station within 25 km of the
# nearer end becomes that end (the tile step routes the gap along the rail network).
_SK = defaultdict(list)
for i, st in enumerate(stations):
    for k in {skey(st[0]), skey(st[1])} - {''}: _SK[k].append(i)
END_WORDS = r'(?i)\s*(?:\(.*?\)|railway line|rail line|railway|railroad|section|branch line|branch|line|new line|rail route|रेल मार्ग.*)\s*$'
_HUB = Counter(s for c in cand for s in allst(c))       # lines at each station
def reach_named_ends(c):
    if c['kind'] not in 'hrs' or c['loop'] or len(c['stops']) < 2: return 0
    names = ' '.join(t.get(k, '') for t in (c['nt'], c['main_t']) for k in ('name', 'name:en'))
    # a railway line; or a service ("Napoli – Cassino") whose end stations are small (a named train ends at its city's
    # main station, which need not carry the city's name: Howrah – Mumbai Mail at CSMT)
    line = c['fallback'] or re.search(r'(?i)railway|rail line|\bline\b|branch|section|lijn|linie|ligne|línea|linea|linia', names)
    added = 0
    ends = []
    for t in (c['nt'], c['main_t']):
        for k in ('name:en', 'name'):
            n = re.sub(END_WORDS, '', t.get(k) or '').strip(' -–')
            p = [q.strip() for q in re.split(r'\s*[–—]\s*|\s+-\s+|(?<=[a-z])-(?=[A-Z])', n) if q.strip()]
            if len(p) >= 2: ends += [p[0], p[-1]]
    for x0 in dict.fromkeys(ends):
        for x in [x0] + [a.strip() for a in x0.split('/') if a.strip() and '/' in x0]:
            if any(fit(s, x) >= 2 for s in c['all']): break
        else:
          for x in [x0] + [a.strip() for a in x0.split('/') if a.strip() and '/' in x0]:
            k = skey(stn_name({'name': x}))
            if len(k) < 3: continue
            cands = {s for sfx in ('', 'junction', 'jn', 'jct', 'jnc', 'city', 'cantt') for s in _SK.get(k + sfx, ())}
            tips = (c['stops'][0], c['stops'][-1])
            best = min(((min(metres(*stations[e][2:4], *stations[s][2:4]) for e in tips), s) for s in cands), default=None)
            if not best or best[0] > (25000 if line else 12000): continue
            if not line:
                tip = min(tips, key=lambda e: metres(*stations[e][2:4], *stations[best[1]][2:4]))
                if _HUB[tip] > 3 or c['mode'] != 'train': continue
            s = best[1]
            if s in c['all']: continue
            if metres(*stations[tips[0]][2:4], *stations[s][2:4]) < metres(*stations[tips[1]][2:4], *stations[s][2:4]): c['stops'] = [s] + c['stops']
            else: c['stops'] = c['stops'] + [s]
            c['all'] = allst(c); added += 1
            break
    return added
log('named junction ends added', sum(reach_named_ends(c) for c in cand))
def name_ends(c):
    """(start, end) of a railway line's name without spaces round its dashes ("Delhi–Shamli–Saharanpur line"), which
    ends_of() does not split."""
    out = []
    for t in (c['nt'], c['main_t']):
        for k in ('name:en', 'name'):
            n = re.sub(END_WORDS, '', t.get(k) or '').strip(' -–')
            p = [q.strip() for q in re.split(r'\s*[–—]\s*|\s+-\s+|(?<=[a-z])-(?=[A-Z])', n) if q.strip()]
            if len(p) >= 2: out.append((p[0], p[-1]))
        if out: return out
    return []
nrev = 0
for c in cand:          # the stop list in its name's direction again (junction ends added; names ends_of() missed)
    if c['loop'] or c['kind'] not in 'hrs' or len(c['stops']) < 2: continue
    st = c['stops']; fw = rv = 0
    for a, b in ends_of(c) or name_ends(c):
        fw += fit(st[0], a) + fit(st[-1], b); rv += fit(st[0], b) + fit(st[-1], a)
    if rv > fw: c['stops'] = st[::-1]; nrev += 1
log('reversed to their names after junction ends', nrev)
NETN, OPB = Counter((c['cc'], c['net']) for c in cand), OPLIKE | broad()
PATTERN = re.compile(r'(?i)(?:local|limited|express|baby bullet|bullet|rapid|skip[- ]stop|all[- ]stops|weekend|weekday|peak|off-peak|regular)'
                     r'(?:[ /-](?:local|limited|express|weekend|weekday|service|train))*')
for c in cand:
    ts = c['ts']; tss = ([c['mt']] if c['mt'] else []) + c['masters'] + [c['main_t']] + ts; nt = c['nt']
    raw = nt.get('name') or next((t.get('name') for t in tss if clean_name(t.get('name'))), '') or ''
    name = clean_name(raw); w = name.split(' ')
    k = next((k for k in (3, 2, 1) if len(w) > k + 1 and ' '.join(w[:k]).lower() in OPB), 0)
    if k and c['mode'] == 'train' and (PRODUCT.match(' '.join(w[k:])) or REGIONAL.match(' '.join(w[k:]))):
        name = ' '.join(w[k:])        # an operator before a product and number: "SNCF Voyageurs TER 26 Ussel - Limoges"
    ens = [clean_name(t.get(k)) for t in [nt] + tss[:3] for k in ('name:en', 'int_name') if latin(t.get(k))]
    en = next((e for e in ens if e and not generic(strip_no(e), ts)), '')
    if c['ref'] and name.startswith(c['ref'] + ' ') and re.search(r' [-–] |\w[–—]\w', name): name = c['ref']      # "IC-16 Bruxelles - Namur - Luxembourg"
    if re.fullmatch(r'[^:()]+?(?:\s[-–]\s[^:()]+?)+', name) and not re.search(r'\d', name): name = desc(name)     # "Paddington - Greenford"
    stem = strip_no(name)
    c['desc'], c['desc_en'] = termini(c)
    rest = re.sub(r'(?<![\w])' + re.escape(c['ref']) + r'(?![\w])', '', name).strip(' -–:№#') if c['ref'] else name
    if c['kind'] in 'mltf' and c['ref'] and (not rest or re.fullmatch(r'(?:' + CATEGORY + r')(?:\s+(?:' + CATEGORY + r'))*', rest, re.I)):
        # an urban line named by its number: "Tram 9", "Linie 2", "U2", "F Train" stay; a bare number becomes "Line 3"
        if not rest and not re.search(r'[^\W\d]', c['ref']): name = f"{MODE_WORD[c['kind']]} {c['ref']}"
        elif not rest: name = c['ref']
        ref = c['ref'] if latin(c['ref']) else latinize(c['ref'], c['cc']).upper()
        if not en or generic(strip_no(en), ts) and not latin(name): en = name if latin(name) else f"{MODE_WORD[c['kind']]} {ref}"
    elif (generic(stem, ts) or not name) and not nt.get('_system'):
        brand = next((first(t.get('brand')) for t in [nt, c['main_t']] + tss[:1] if PRODUCT_NAME.fullmatch(first(t.get('brand')))), '')
        prod = stem if PRODUCT_NAME.fullmatch(stem) else brand
        if re.fullmatch(r'(?i)IC|ICN|EC|EN|TER|Regio|REX|Intercity|InterCity', prod): prod = ''
        if prod: name, en = f"{prod}: {c['desc']}", f"{latinize(prod, c['cc'])}: {c['desc_en']}"
        else: name, en = c['desc'], c['desc_en']
    elif stem != name and stem:        # "Bolan Mail 4DN" -> "Bolan Mail"
        name = stem; en = strip_no(en) if en else en
    if not en: en = name if latin(name) else en_name(c, name) or (c['desc_en'] if latin(c['desc_en']) else name)
    if c['kind'] == 's' and PATTERN.fullmatch(name) and SUBURBAN.fullmatch(c['net']) and NETN[(c['cc'], c['net'])] <= 3:
        name = en = c['net']            # a commuter network of one line, named after a service pattern: "Local Weekend" -> "Caltrain"
    c['name'], c['en'] = name, en
# the same name for different lines in one country / city ("DLR", "Southern", "London Trams") -> add the termini
def operatorish(c):       # "GWR", "Southern", "c2c": the name is only the operator's
    n = c['name']
    return bool(re.fullmatch(r'[A-Za-z0-9]{2,5}', n) and not re.search(r'\d', n) and n.upper() == n) or n.lower() in OPLIKE

# ---------------------------------------------------------------- cities for urban lines
PL = [(nid, lon, lat, name or en, en, popn(pop)) for nid, (lon, lat, kind, name, en, pop) in PLACES.items() if name or en]
PLX = np.array([(p[1], p[2]) for p in PL]) if PL else np.zeros((0, 2))
PLP = np.array([max(p[5], 20000) for p in PL], float)
PGRID = Grid(((i, p[1], p[2]) for i, p in enumerate(PL)), 0.5)
_pcc, _mpop = {}, {}
def pcc(i):
    if i not in _pcc: _pcc[i] = country_code(PL[i][1], PL[i][2])
    return _pcc[i]
def mpop(i):          # metropolitan population: the place and the places within 20 km
    if i not in _mpop: _mpop[i] = PLP[i] + sum(PLP[j] for d, j in PGRID.near(PL[i][1], PL[i][2], 20000) if j != i and PLP[j] < PLP[i])
    return _mpop[i]
def radius(i): return 1000 * min(10 + 15 * math.sqrt(mpop(i) / 1e6), 60)       # metropolitan area
# a place near a much bigger one is part of it (Tokyo's wards, Kawasaki and Yokohama; London's boroughs)
owner = list(range(len(PL)))
for j in np.argsort(-PLP):
    if PLP[j] < 300000: break
    d = np.hypot((PLX[:, 0] - PLX[j, 0]) * math.cos(math.radians(PLX[j, 1])), PLX[:, 1] - PLX[j, 1]) * 111.195
    for i in np.nonzero((d < 8 * math.sqrt(mpop(int(j)) / 1e6)) & (PLP * 3 <= PLP[j]))[0]:
        if owner[i] == i and pcc(int(i)) == pcc(int(j)): owner[i] = owner[int(j)]
ALIAS = {'都営': '東京', 'Toei': 'Tokyo', 'MTA': 'New York', 'MBTA': 'Boston', 'SEPTA': 'Philadelphia', 'WMATA': 'Washington',
         'CTA': 'Chicago', 'BART': 'San Francisco', 'MARTA': 'Atlanta', 'TTC': 'Toronto', 'STM': 'Montréal', 'RATP': 'Paris',
         'BVG': 'Berlin', 'MVG': 'München', 'HVV': 'Hamburg', 'Hochbahn': 'Hamburg', 'Wiener Linien': 'Wien', 'ZVV': 'Zürich',
         'GVB': 'Amsterdam', 'RET': 'Rotterdam', 'HTM': 'Den Haag', 'STIB': 'Bruxelles', 'MIVB': 'Bruxelles', 'TMB': 'Barcelona',
         'FGC': 'Barcelona', 'ATAC': 'Roma', 'SMRT': 'Singapore', 'SBS Transit': 'Singapore', 'BTS': 'Bangkok', 'MRTA': 'Bangkok',
         'TfL': 'London', 'Transport for London': 'London', 'DLR': 'London', 'PATH': 'New York', 'LIRR': 'New York',
         'Metro-North': 'New York', 'NJ Transit': 'New York', 'Metra': 'Chicago', 'Caltrain': 'San Francisco', 'Metrolink': 'Los Angeles',
         'TNW': 'Basel', 'BVB': 'Basel', 'BLT': 'Basel', 'TPG': 'Genève', 'Unireso': 'Genève', 'VBZ': 'Zürich', 'Bernmobil': 'Bern',
         'Rapid KL': 'Kuala Lumpur', 'RapidKL': 'Kuala Lumpur', 'Prasarana': 'Kuala Lumpur', 'Klang Valley': 'Kuala Lumpur',
         'HRT': 'Norfolk', 'Hampton Roads Transit': 'Norfolk', 'DART': 'Dallas', 'Trinity Railway Express': 'Dallas',
         'McKinney Avenue Transit Authority': 'Dallas', 'Tri-Rail': 'Miami', 'MARC': 'Washington', 'VRE': 'Washington',
         'Virginia Railway Express': 'Washington', 'Tren Urbano': 'San Juan', 'SITEUR': 'Guadalajara', 'Mi Tren': 'Guadalajara',
         'GZM': 'Katowice', 'Koleje Śląskie': 'Katowice', 'IDS JMK': 'Brno', 'Jihomoravsk': 'Brno', 'ODIS': 'Ostrava',
         'Metro Manila': 'Manila', 'LRTA': 'Manila', 'Jabodetabek': 'Jakarta', 'Jabodebek': 'Jakarta', 'Movia': 'København',
         'DSB S-tog': 'København', 'S-tog': 'København', 'Hovedstadens Letbane': 'København', 'Ruter': 'Oslo', 'HSL': 'Helsinki',
         'Skyss': 'Bergen', 'Västtrafik': 'Göteborg', 'Skånetrafiken': 'Malmö', 'SL': 'Stockholm', 'Sound Transit': 'Seattle',
         'TriMet': 'Portland', 'RTD': 'Denver', 'UTA': 'Salt Lake City', 'VTA': 'San Jose', 'SacRT': 'Sacramento', 'MTS': 'San Diego',
         'NCTD': 'San Diego', 'Metro Transit': 'Minneapolis', 'Valley Metro': 'Phoenix', 'CATS': 'Charlotte', 'METRORail': 'Houston',
         'GO Transit': 'Toronto', 'Metrolinx': 'Toronto', 'exo': 'Montréal', 'TransLink': 'Vancouver', 'CPTM': 'São Paulo',
         'SuperVia': 'Rio de Janeiro', 'Trenes Argentinos': 'Buenos Aires', 'EFE': 'Santiago', 'Metrorrey': 'Monterrey',
         'KAI Commuter': 'Jakarta', 'KRL': 'Jakarta', 'Keretapi Tanah Melayu': 'Kuala Lumpur', 'ЦППК': 'Москва', 'МЦД': 'Москва',
         'Московский метрополитен': 'Москва', 'СЗППК': 'Санкт-Петербург', 'IZBAN': 'İzmir', 'Metro Istanbul': 'İstanbul',
         'Marmaray': 'İstanbul', 'Başkentray': 'Ankara', 'Gaziray': 'Gaziantep', 'Metrovalencia': 'València', 'FGV': 'València',
         'Cercanías Madrid': 'Madrid', 'Rodalies': 'Barcelona', 'Metro de Madrid': 'Madrid', 'Transilien': 'Paris', 'RER': 'Paris',
         'S-Bahn Berlin': 'Berlin', 'S-Bahn Hamburg': 'Hamburg', 'S-Bahn München': 'München', 'Rhein-Main': 'Frankfurt am Main',
         'Mumbai Suburban': 'Mumbai', 'Kolkata Suburban': 'Kolkata', 'Chennai Suburban': 'Chennai', 'MMTS': 'Hyderabad'}
CJK_CITY = r'(?:特別市|特别市|廣域市|광역시|특별시|특별자치시|都|府|市|区|區|시|县|縣)$'
def place_names(p):
    n = p[3] or ''
    out = {n, p[4] or ''}
    if (HAN.search(n) or HANGUL.search(n) or KANA.search(n)) and len(n) >= 3: out.add(re.sub(CJK_CITY, '', n))
    return {x for x in out if len(x) >= 2}
def city_of(c):
    """Urban and suburban lines: the place its network / operator names (whole words, aliases for acronyms: "BVG" ->
    Berlin; fare associations and national networks ignored; the line's own name only when nothing else names a place)
    when the line reaches that place's metropolitan area; else the big place near the line: least (distance from the
    line's nearest station, at least 2 km) / sqrt(population) among the places of its country whose metropolitan area it
    reaches; a place near a bigger one stands for the bigger one."""
    P = np.array([(stations[s][2], stations[s][3]) for s in c['stops']]); lon, lat = P.mean(0); k = math.cos(math.radians(lat))
    near = [i for d, i in PGRID.near(lon, lat, 150000 if c['kind'] == 's' else 80000)]
    if not near: return None
    Q = PLX[near]; dmin = np.hypot((Q[:, None, 0] - P[None, :, 0]) * k, Q[:, None, 1] - P[None, :, 1]).min(1) * 111195
    reach_any = {i: d for i, d in zip(near, dmin.tolist()) if d <= radius(i)}
    reach = {i: d for i, d in reach_any.items() if pcc(i) == c['cc']}       # the distance rule stays in the line's country
    vals = [first(t.get(key)) for t in c['ts'][:3] for key in ('network', 'network:en', 'operator', 'operator:en', 'brand')]
    txt = ' '.join(v for v in vals if v and not NOT_OP.search(v))
    if not txt.strip(): txt = ' '.join(clean_name(t.get(key)) for t in c['ts'][:2] for key in ('name', 'name:en'))
    full = txt + ' ' + ' '.join(t.get(k) or '' for t in c['ts'][:2] for k in ('name', 'ref'))      # "Tren Urbano" -> San Juan
    for a, b in ALIAS.items():
        if re.search(r'(?<![\w])' + re.escape(a) + r'(?![\w])', full): txt += ' ' + b
    best = None
    for i in reach_any:
        if PLP[i] < 50000 and owner[i] == i: continue
        for n in place_names(PL[i]):
            hit = HAN.search(n) or KANA.search(n) or HANGUL.search(n) or CYR.search(n)
            if n in txt and (hit or re.search(r'(?<![\w])' + re.escape(n) + r'(?![\w])(?!\s+(?:Valley|Avenue|Street|Roads|County|Region))', txt)):
                if best is None or PLP[owner[i]] > PLP[owner[best]]: best = i
    if best is not None: return owner[best] if owner[best] in reach_any or PLP[best] < 1e6 else best
    if not reach: return None
    return owner[min(reach, key=lambda i: max(reach[i], 2000) / math.sqrt(PLP[owner[i]]))]
place = {i: city_of(c) for i, c in enumerate(cand) if c['kind'] not in 'hr'}
# the suburban, metro and light rail lines of one network go to its main city (LIRR's Montauk Branch to New York, S-Bahn
# Bern's S1 from Thun to Bern) when they reach its metropolitan area; not national networks, not away from big cities
by_net = defaultdict(list)
for i, j in place.items():
    if j is not None and cand[i]['net'] and cand[i]['kind'] in 'sml' and not NOT_OP.search(cand[i]['net']):
        by_net[(cand[i]['cc'], cand[i]['net'])].append(i)
for ids in by_net.values():
    top, n = Counter(place[i] for i in ids).most_common(1)[0]
    if len(ids) < 3 or n < 0.5 * len(ids): continue
    X = np.array([stations[s][2:4] for i in ids for s in cand[i]['stops']])
    if metres(X[:, 0].min(), X[:, 1].min(), X[:, 0].max(), X[:, 1].max()) > 400000: continue       # a national network
    for i in ids:
        if place[i] == top or PLP[place[i]] >= 300000: continue
        if sum(metres(*stations[s][2:4], PL[top][1], PL[top][2]) <= radius(top) for s in cand[i]['stops']) >= 0.3 * len(cand[i]['stops']):
            place[i] = top
cities, city_idx, city_nets = [], {}, defaultdict(Counter)
for i, c in enumerate(cand):
    c['city'] = -1; j = place.get(i)
    if j is None: continue
    if j not in city_idx:
        p = PL[j]; cc = pcc(j)
        native = p[3]
        if (HAN.search(native) or HANGUL.search(native)) and len(native) >= 3: native = re.sub(CJK_CITY, '', native)
        en = p[4] if latin(p[4]) else latinize(native, cc)
        city_idx[j] = len(cities); cities.append([native, en, round(p[1], 5), round(p[2], 5), p[5], 0, cc, ''])
    c['city'] = city_idx[j]; cities[c['city']][5] += 1
    if c['logo']: city_nets[c['city']][c['logo']] += {'m': 10, 'l': 3, 't': 3}.get(c['kind'], 1)   # the metro's logo first
for ci, cnt in city_nets.items(): cities[ci][7] = cnt.most_common(1)[0][0]
_g = defaultdict(list)
for i, c in enumerate(cand):
    if c['kind'] in 'mltf' and c['city'] >= 0: _g[(c['cc'], c['city'], c['kind'])].append(i)
fill_logos(_g, 'city'); log('operator logos by city', nlogo['city'])
log('cities', len(cities))
same = defaultdict(list)
for i, c in enumerate(cand): same[(c['cc'], c['city'], c['name'])].append(i)
for (cc, city, name), ids in same.items():
    one = cand[ids[0]]
    if len(ids) < 2 and not (one['kind'] not in 'mlt' and operatorish(one)): continue
    if len({cand[i]['desc'] for i in ids}) < len(ids) and all(cand[i]['ref'] for i in ids) and len({cand[i]['ref'] for i in ids}) == len(ids):
        for i in ids:
            c = cand[i]
            if c['ref'] not in name: c['name'] = f"{name} ({c['ref']})"; c['en'] = f"{c['en']} ({c['ref']})"
        continue
    for i in ids:
        c = cand[i]
        if c['desc'] and c['desc'] != name and c['desc'] not in name:
            c['name'] = f"{name}: {c['desc']}"; c['en'] = f"{c['en']}: {c['desc_en']}" if c['desc_en'] not in c['en'] else c['en']

# ---------------------------------------------------------------- line records, station kinds, transfers, complexes
if TOURIST: cand = [c for c in cand if TOUR & {x[1] if isinstance(x, tuple) else x for x in c['rids']}]
lines, geometry = [], []
for c in cand:
    km = round(km_of(c['stops']) * 1.06) if c['kind'] in 'hr' else 0
    lines.append([c['kind'], c['name'], c['en'], c['ref'], c['colour'], c['city'], c['stops'], c['branches'], c['loop'], km, 0, '',
                  c['cc'], c['op'], c['logo']])
    geometry.append(c['ways'])
for li, l in enumerate(lines):
    for s in {x for q in [l[6]] + l[7] for x in q}: stations[s][5].append(li)
for s in stations:
    ks = sorted({lines[li][0] for li in s[5]}, key=lambda k: RANK[k])
    s[4] = ks[0] if ks else 'm'
# transfers: other stations within 300 m, or the same name within 800 m
used = [i for i, s in enumerate(stations) if s[5]]
U = np.array(used, dtype=np.int64); UX = np.array([stations[i][2:4] for i in used]).reshape(-1, 2)
cell = defaultdict(list)
for k, (x, y) in enumerate(np.floor(UX / 0.01).astype(int).tolist()): cell[(x, y)].append(k)
for (cx, cy), ks in cell.items():
    nx = int(0.8 / (1.1 * max(math.cos(math.radians(cy * 0.01)), 0.05))) + 1
    nb = np.array([k for i in range(-nx, nx + 1) for j in (-1, 0, 1) for k in cell.get((cx + i, cy + j), ())])
    A, B = UX[ks], UX[nb]
    d = np.hypot((A[:, None, 0] - B[None, :, 0]) * math.cos(math.radians(cy * 0.01)), A[:, None, 1] - B[None, :, 1]) * 111195
    for a, b in zip(*np.nonzero(d <= 800)):
        i, j = int(U[ks[a]]), int(U[nb[b]])
        if i != j and (d[a, b] <= 300 or (stations[i][0] and skey(stations[i][0]) == skey(stations[j][0]))): stations[i][6].append(j)
# complexes: rail stations (h r s) whose names are related (one contains the other: Shinjuku / Seibu-Shinjuku) within
# 600 m; each urban station with the rail station its name matches within 500 m (Hlavní nádraží, Киевская / Киевский
# вокзал), else the nearest within 250 m; urban stations with each other within 150 m or by name; never two rail
# stations through an urban one; a group more than 1.2 km across is a chain through a dense centre, not one place
parent = list(range(len(stations)))
def find(x):
    while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
    return x
rails = defaultdict(set)          # component -> its rail stations
for a in used:
    if stations[a][4] in 'hrs': rails[a].add(a)
def union(a, b, rail_ok=False):
    ra, rb = find(a), find(b)
    if ra == rb: return
    if rails[ra] and rails[rb] and not rail_ok: return
    parent[ra] = rb; rails[rb] |= rails.pop(ra, set())
def stem(n): return {w[:5] for w in re.split(r'[\W_]+', plain(n.lower())) if len(w) >= 5}
for a in used:
    s = stations[a]
    if s[4] not in 'hrs': continue
    for j in s[6]:
        t = stations[j]
        if t[4] in 'hrs' and related(rec_mk[a], rec_mk[j]) and metres(s[2], s[3], t[2], t[3]) <= 600: union(a, j, True)
near_rail = {}
for a in used:
    s = stations[a]
    if s[4] in 'hrs': continue
    best = None
    for d, j in sorted((metres(s[2], s[3], stations[j][2], stations[j][3]), j) for j in s[6] if stations[j][4] in 'hrs'):
        named = related(rec_mk[a], rec_mk[j]) or stem(s[0]) & stem(stations[j][0])
        if named and d <= 500 or d <= 250:
            if best is None or named and not best[0]: best = (bool(named), j)
    if best: near_rail[a] = best[1]
for a, j in near_rail.items(): union(a, j)
for a in used:
    s = stations[a]
    if s[4] in 'hrs': continue
    for j in s[6]:
        t = stations[j]
        if t[4] in 'hrs': continue
        if metres(s[2], s[3], t[2], t[3]) <= 150 or (s[0] and skey(s[0]) == skey(t[0])): union(a, j)
comp = defaultdict(list)
for a in used: comp[find(a)].append(a)
ncx = 0
for members in comp.values():
    if len(members) < 2: continue
    X = np.array([(stations[m][2], stations[m][3]) for m in members])
    if metres(X[:, 0].min(), X[:, 1].min(), X[:, 0].max(), X[:, 1].max()) > 1200: continue
    rep = max(members, key=lambda i: (stations[i][4] in 'hrs', stations[i][4] == 'h', stations[i][4] == 'r', len(stations[i][5])))
    for m in members: stations[m][7] = rep
    ncx += 1
log('transfers', sum(len(s[6]) for s in stations) // 2, 'complexes', ncx)

# ---------------------------------------------------------------- audit files: what the map leaves out
# lost.tsv: stations an accepted route stops at that ended on no line; rejected.tsv: route relations that are no line, by
# their track no line uses
_fin = {s for l in lines for q in [l[6]] + l[7] for s in q}
_fg2 = Grid(((s, *stations[s][2:4]) for s in _fin), 0.005)
with open(os.path.join(OUT, 'lost.tsv'), 'w') as f:
    for s, rs in sorted(FED.items()):
        if s in _fin or any(same_name(stations[s][0], stations[j][0]) >= 2 for d, j in _fg2.near(*stations[s][2:4], 500)): continue
        r0 = [RELS[r[1] if isinstance(r, tuple) else r]['tags'] for r in list(rs)[:3]]
        f.write('\t'.join(map(str, (stations[s][8], stations[s][0], stations[s][1], *stations[s][2:4], round(min((d for d, j in _fg2.near(*stations[s][2:4], 3000)), default=9999)),
                                    ','.join(str(r) for r in list(rs)[:4]), r0[0].get('route'), r0[0].get('name')))) + '\n')
_drawn = {w for g in geometry for w in g}
with open(os.path.join(OUT, 'unserved.tsv'), 'w') as f:         # stations timetables serve that are on no line: cc, family, node, name, place, railway line there
    kn = defaultdict(set)
    for l in lines:
        for q in [l[6]] + l[7]:
            for s in q: kn[s].add(l[0])
    for (s, fam), n in sorted(conf_recs().items(), key=lambda a: (stations[a[0][0]][8], a[1])) if CONF else ():
        if kn[s] & set(FAMK[fam]) or stations[s][8] in EXCLUDE or any(kn[j] & set(FAMK[fam]) for d, j in _fg2.near(*stations[s][2:4], 150 if fam == 'tram' else 400)): continue
        w = nearest_main(n)[1] if fam == 'rail' else None
        f.write('\t'.join(map(str, (stations[s][8], fam, n, NODES[n][2].get('name'), stations[s][1], *stations[s][2:4], WAYS[w][0].get('name', '') if w else '', 'drawn' if w in _drawn else '', w or ''))) + '\n')
with open(os.path.join(OUT, 'rejected.tsv'), 'w') as f:
    for rid, r in RELS.items():
        t = r['tags']
        if t.get('type') != 'route' or t.get('route') not in MODES | {'railway'} or rid in R: continue
        ws = route_ways(r); km = sum(map(way_len, ws)) / 1000; free = sum(way_len(w) for w in ws if w not in _drawn) / 1000
        st = [n for typ, n, role in r['members'] if typ == 'n' and n in NODES and NODES[n][2].get('name')]
        un = [n for n in st if not _fg2.near(*NODES[n][:2], 250)]
        if free < 0.15 and not un: continue
        c = WAYS[ws[len(ws) // 2]][1][0] if ws else NODES[st[0]][:2]; cc = country_code(float(c[0]), float(c[1]))
        if cc in EXCLUDE: continue
        f.write('\t'.join(map(str, (cc, rid, t.get('route'), DROPLOG.get(rid) or DROP.get(rid) or '', round(km, 1), round(free, 1), len(un), t.get('name', ''), t.get('operator', ''),
                                    round(float(c[0]), 4), round(float(c[1]), 4), DROP.get(rid, '')))) + '\n')

# ---------------------------------------------------------------- output (only stations some line uses)
del _snap, SGRID, STOPGRID, MAIN_NEAR, KEY_WAYS, _len, ROUTES, R, units, clusters, NODES, _nm
for r in RELS.values(): r['members'] = None
gc.collect()
# trams do not run where their rails are up (Bucharest, Turin and Osijek rebuild whole lines; mappers take the track off or tag
# it as construction, the route keeps its stops): a stop with no rail of its line's kind within BARE m (a tram's: none
# that hangs together with the line's own track) is off the line until there is track again. Lines left with under two stops, or with no track at all, stay as they are.
BARE = 400
BACK_ON = {'Aplerbeck', 'Dortmund-Aplerbeck'}          # trains call again (checked January 2027), OSM still has the track as being rebuilt
def no_rails(stations):
    LIKE = {'t': ('tram', 'light_rail'), 'l': ('light_rail', 'tram', 'subway', 'monorail')}        # (or its own track, whatever that is)
    cell = lambda x, y: (math.floor(x * 100), math.floor(y * 100)); want, grid = defaultdict(set), defaultdict(list)
    todo = [li for li, l in enumerate(lines) if l[0] in LIKE and geometry[li] and not l[10] and sum(WAYS[w][0].get('railway') in LIKE['l'] for w in geometry[li]) > len(geometry[li]) / 2]
    for li in todo:
        for q in [lines[li][6]] + lines[li][7]:
            for x in q:
                i, j = cell(*stations[x][2:4])
                for a in (-1, 0, 1):
                    for b in (-1, 0, 1): want[i + a, j + b].add(x)
    own = {w for li in todo for w in geometry[li]}
    for w, (t, xy, _) in WAYS.items():
        k = t.get('railway')
        if k not in LIKE['l'] and w not in own or len(xy) < 2: continue
        xy = np.asarray(xy, np.float64)
        if (cell(*xy[0]) not in want and cell(*xy[-1]) not in want) and np.ptp(xy, 0).max() < 0.01: continue
        n = np.maximum(np.ceil(np.abs(np.diff(xy, axis=0)).max(1) / 0.0008).astype(int), 1)             # (a point every 80 m or so)
        r = np.repeat(np.arange(len(n)), n); f = np.concatenate([np.arange(k_) / k_ for k_ in n.tolist()])[:, None]
        for x, y in np.r_[xy[r] + (xy[r + 1] - xy[r]) * f, xy[-1:]].tolist():
            if cell(x, y) in want: grid[cell(x, y)].append((x, y, k, w))
    near = {}
    def rails(x):
        if x not in near:
            lon, lat = stations[x][2:4]; c = math.cos(math.radians(lat)); i, j = cell(lon, lat)
            near[x] = [(k, w) for a in (-1, 0, 1) for b in (-1, 0, 1) for u, v, k, w in grid.get((i + a, j + b), ()) if math.hypot((u - lon) * 111320 * c, (v - lat) * 110540) < BARE]
        return near[x]
    up = {}
    def top(x):
        while up.setdefault(x, x) != x: up[x] = up[up[x]]; x = up[x]
        return x
    for w, (t, _, r) in WAYS.items():
        if t.get('railway') in LIKE['t'] or w in own:
            a = top(int(r[0])) if len(r) else 0
            for x in r[1:].tolist(): up[top(x)] = a
    net = lambda w: top(int(WAYS[w][2][0]))
    cut = gone = 0
    for li in todo:
        l = lines[li]; mine = set(geometry[li]); nets = {net(w) for w in mine}; st = {x for q in [l[6]] + l[7] for x in q}
        off = {x for x in st if stations[x][0] not in BACK_ON and not any(w in mine or k in LIKE[l[0]] and (l[0] != 't' or net(w) in nets) for k, w in rails(x))}
        main = [x for x in l[6] if x not in off]
        if not off or len(set(main)) < 2: continue
        log('   no rails there now:', l[0], l[2], f'({country_of(l)})', f'{len(off)} of {len(st)} stops:', ', '.join(stations[x][1] or stations[x][0] for x in l[6] if x in off)[:150])
        l[6] = [x for i, x in enumerate(main) if not i or main[i - 1] != x]; l[7] = [b for b in ([x for x in q if x not in off] for q in l[7]) if len(b) > 1]
        for x in off:
            if li in stations[x][5]: stations[x][5].remove(li)
        cut += 1; gone += len(off)
    log(f'tram and light rail stops without rails now: {gone} off {cut} lines')
country_of = lambda l: l[5]
no_rails(stations)
keep = [i for i, s in enumerate(stations) if s[5]]
new = {o: n for n, o in enumerate(keep)}
S = []
for o in keep:
    s = stations[o]
    S.append([s[0], s[1], s[2], s[3], s[4], s[5], [new[t] for t in s[6] if t in new], new.get(s[7], -1), s[8]])
for l in lines:
    l[6] = [new[s] for s in l[6]]; l[7] = [[new[s] for s in b] for b in l[7]]
os.makedirs(OUT, exist_ok=True)
json.dump({'lines': lines, 'stations': S, 'cities': cities}, open(os.path.join(OUT, 'network.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
json.dump([sorted({x[1] if isinstance(x, tuple) else x for x in c['rids']}) for c in cand],       # the OSM relations of each line (audits)
          open(os.path.join(OUT, 'sources.json'), 'w'), separators=(',', ':'))
# metro, light rail and tram lines whose relation leaves out part of their track (London's Circle line has the ways of half
# its stops, Delhi's Pink Line of a third) or has lost pieces of it that mappers drew anew (Alexandria's trams): between two
# stops, one of them over 500 m from the line's own track, or that no one piece of it joins (both within 300 m of it), the
# shortest way along the track of its kind, its own first (trains: make_tiles.py "gaps")
ON = {'m': ('subway', 'light_rail', 'monorail'), 'l': ('light_rail', 'tram', 'subway', 'monorail'), 't': ('tram', 'light_rail')}
def fill_urban():
    cell = lambda x, y: (math.floor(x * 50), math.floor(y * 50))
    far = []
    for li, l in enumerate(lines):
        if l[0] not in ON or l[10]: continue
        st = sorted({x for q in [l[6]] + l[7] for x in q})
        if not st: continue
        k = np.array([111320 * math.cos(math.radians(S[st[0]][3])), 110540]); P = np.array([S[x][2:4] for x in st], np.float64) * k
        d = np.full(len(st), 1e9)
        for w in geometry[li]:
            c = np.asarray(WAYS[w][1], np.float64) * k; a, v = c[:-1], c[1:] - c[:-1]; n = np.maximum((v ** 2).sum(1), 1e-6)
            for i, p in enumerate(P):
                if d[i] > 50: t = np.clip(((p - a) * v).sum(1) / n, 0, 1); d[i] = min(d[i], np.hypot(*(a + v * t[:, None] - p).T).min())
        off = {x for x, y in zip(st, d) if y > 500}
        # the pieces of its track, and the pairs of stops that none of them joins
        up = {}
        def top(x):
            while up.setdefault(x, x) != x: up[x] = up[up[x]]; x = up[x]
            return x
        for w in geometry[li]:
            r = WAYS[w][2].tolist(); t0 = top(r[0])
            for x in r[1:]: up[top(x)] = t0; t0 = top(t0)
        part = defaultdict(list)
        for w in geometry[li]: part[top(int(WAYS[w][2][0]))].append(w)
        hit = defaultdict(set)
        for t, ws in part.items() if len(part) > 1 else ():
            xy = [np.asarray(WAYS[w][1], np.float64) * k for w in ws]; a = np.concatenate([c[:-1] for c in xy]); v = np.concatenate([c[1:] - c[:-1] for c in xy]); n = np.maximum((v ** 2).sum(1), 1e-6)
            for x, p in zip(st, P):
                u = np.clip(((p - a) * v).sum(1) / n, 0, 1)
                if len(a) and np.hypot(*(a + v * u[:, None] - p).T).min() < 300: hit[x].add(t)
        cut = {(a, b) for q in [l[6]] + l[7] for a, b in zip(q, q[1:]) if not hit[a] & hit[b]} if len(part) > 1 else set()
        if off or cut: far.append((li, off, cut))
    want = set()
    for li, off, cut in far:
        for q in [lines[li][6]] + lines[li][7]:
            for a, b in zip(q, q[1:]):
                if a in off or b in off or (a, b) in cut:
                    (x0, y0), (x1, y1) = S[a][2:4], S[b][2:4]; i0, j0 = cell(min(x0, x1) - .03, min(y0, y1) - .02); i1, j1 = cell(max(x0, x1) + .03, max(y0, y1) + .02)
                    if (i1 - i0) * (j1 - j0) < 2500: want |= {(i, j) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)}
    grid = defaultdict(set)
    for w, v in WAYS.items():
        if v[0].get('railway') in ('subway', 'light_rail', 'tram', 'monorail') and len(v[2]) > 1 and v[0].get('service') not in ('yard', 'spur', 'siding'):
            for x, y in v[1].tolist() if want else ():
                if cell(x, y) in want: grid[cell(x, y)].add(w)
    n = legs = 0; bridge = {}
    for li, off, cut in far:
        add = set(); own = set(geometry[li])
        for q in [lines[li][6]] + lines[li][7]:
            for a, b in zip(q, q[1:] ):
                if a not in off and b not in off and (a, b) not in cut: continue
                (x0, y0), (x1, y1) = S[a][2:4], S[b][2:4]; c = math.cos(math.radians(y0)); m = lambda p, r: math.hypot((p[0] - r[0]) * 111320 * c, (p[1] - r[1]) * 110540)
                i0, j0 = cell(min(x0, x1) - .03, min(y0, y1) - .02); i1, j1 = cell(max(x0, x1) + .03, max(y0, y1) + .02)
                G, pos = defaultdict(list), {}
                for w in {w for i in range(i0, i1 + 1) for j in range(j0, j1 + 1) for w in grid.get((i, j), ())}:
                    t, xy, rf = WAYS[w]
                    if t['railway'] not in ON[lines[li][0]]: continue
                    xy, rf = xy.tolist(), rf.tolist(); pos.update(zip(rf, xy))
                    for u, v, g, h in zip(rf, rf[1:], xy, xy[1:]): z = m(g, h) * (1 if w in own else 1.15); G[u].append((v, z, w)); G[v].append((u, z, w))
                A = {u: m(p, (x0, y0)) for u, p in pos.items()}; B = {u: m(p, (x1, y1)) for u, p in pos.items()}
                if not pos or min(A.values()) > (800 if lines[li][0] == 'm' else 300) or min(B.values()) > (800 if lines[li][0] == 'm' else 300): continue
                lim = (2 * m((x0, y0), (x1, y1)) + 1500) if a in off or b in off else 1.7 * m((x0, y0), (x1, y1)) + 700
                # (where it finds none: also over breaks of up to 150 m in the mapped track, which make_tiles.py closes; a metro's
                # of up to 900 m, drawn straight, by the stop: Madrid's line 10 at Santiago Bernabéu)
                # First from the track nearest to the stop, then from any by it (at an interchange the nearest is another line's).
                loose = [u for u, v in G.items() if len({x for x, *_ in v}) == 1]
                for jump, by in ((0, 60), (0, 300), (150, 300), (900, 300)) if lines[li][0] == 'm' else ((0, 60), (0, 300), (150, 300)):
                    goal = {u for u, z in B.items() if z < min(B.values()) + by}
                    if jump:
                        if jump > 150:
                            for k_, (z, q_) in enumerate(((A, a), (B, b))):
                                if min(z.values()) > 150: u = -10 ** 12 - q_; pos[u] = list(S[q_][2:4]); G[u]; z[u] = 0; loose.append(u)
                            goal = {u for u, z in B.items() if z < min(B.values()) + by}
                        for i, u in enumerate(loose):
                            for v in loose[i + 1:]:
                                z = m(pos[u], pos[v])
                                if z < jump: G[u].append((v, 3 * z, None)); G[v].append((u, 3 * z, None))
                    dist = {u: 2 * z for u, z in A.items() if z < min(A.values()) + by}; h = [(z, u) for u, z in dist.items()]; heapq.heapify(h); prev = {}; got = False
                    while h:
                        z, u = heapq.heappop(h)
                        if z > dist[u]: continue
                        if z > lim: break
                        if u in goal:
                            while u in prev:
                                v, w = prev[u]
                                if w is None and m(pos[u], pos[v]) > 140:
                                    w = ('new', *sorted((u, v)))
                                    if w not in bridge: bridge[w] = -(7 * 10 ** 14 + len(bridge)); WAYS[bridge[w]] = ({'railway': 'subway'}, np.array([pos[u], pos[v]], float), np.array([u, v], np.int64))
                                    w = bridge[w]
                                if w is not None: add.add(w)
                                u = v
                            legs += 1; got = True; break
                        for v, e, w in G[u]:
                            if z + e < dist.get(v, 1e18): dist[v] = z + e; prev[v] = (u, w); heapq.heappush(h, (z + e, v))
                    if got: break
        add -= set(geometry[li])
        if add: geometry[li] = list(geometry[li]) + sorted(add); n += 1; log('   track filled in:', lines[li][2], f'({len(off)} stops off its own, {len(cut)} gaps, {len(add)} ways)')
    log(f'urban lines with track filled in between stops: {n} of {len(far)}, {legs} legs')
fill_urban()
ways = {w: (v[1], v[0], v[2]) for w, v in WAYS.items() if v[0].get('railway') in ('rail', 'narrow_gauge')} if not TOURIST else {}
for g in geometry:
    for w in g: ways[w] = (WAYS[w][1], WAYS[w][0], WAYS[w][2])
with open(os.path.join(OUT, 'geometry.pickle'), 'wb') as f:
    pk = pickle.Pickler(f, protocol=5); pk.fast = True       # no memo: it would take GBs for millions of arrays
    pk.dump({'geometry': geometry, 'ways': ways})
# the way lists alone, for assemble.py --lean, with what identifies the ways (the raw pickle and the way ids): a build
# with other lines on the same ways keeps make_tiles.py's rail network store and routes
import hashlib
pickle.dump({'geometry': geometry, 'network': hashlib.blake2b(open(os.path.join(OUT, 'network.json'), 'rb').read(), digest_size=16).hexdigest(),
             'src': f'raw {os.path.getsize(sys.argv[1])}:{os.stat(sys.argv[1]).st_mtime_ns} ways ' +
                    hashlib.blake2b(np.sort(np.fromiter(ways, np.int64, len(ways))).tobytes(), digest_size=16).hexdigest()},
            open(os.path.join(OUT, 'lines.pickle'), 'wb'), protocol=5)
log('lines', len(lines), dict(Counter(l[0] for l in lines)), 'stations', len(S), 'cities', len(cities),
    'countries', dict(Counter(l[12] for l in lines).most_common(12)))
