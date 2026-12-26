"""Timetables against the map: every public GTFS feed of the Mobility Database that has rail, metro, tram, monorail or
funicular routes, reduced to its rail routes and the stops they call at. Then the national feeds that catalogue lacks (EXTRA) and,
for the countries it covers thinly (THIN), the Transitous mirror's. Czechia's national timetable is not GTFS: cisjr.py.

    python3 tools/audit/gtfs.py fetch DIR        catalogue -> DIR/rail_feeds.json -> DIR/routes/<feed>.json (resumable)

routes/<feed>.json: {"feed", "provider", "cc", "end": last service day, "routes": [[id, short, long, type, agency, trips, [stop, ...]]],
"stops": {id: [name, lon, lat]}} with the stops merged to their parent stations.
"""
import csv, io, json, os, re, struct, sys, time, urllib.parse, urllib.request, zipfile, zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
UA = {'User-Agent': 'rail-coverage-audit/1.0'}
CAT = 'https://files.mobilitydatabase.org/feeds_v2.csv'
EXTRA = [('x-oebb', 'ÖBB', 'AT', 'https://static.web.oebb.at/open-data/soll-fahrplan-gtfs/GTFS_Fahrplan_{year}.zip'),
         ('x-renfe', 'Renfe', 'ES', 'https://ssl.renfe.com/gtransit/Fichero_AV_LD/google_transit.zip'),
         ('x-fi', 'Finland national rail', 'FI', 'https://rata.digitraffic.fi/api/v1/trains/gtfs-passenger.zip'),
         ('x-idfm', 'Île-de-France Mobilités', 'FR', 'https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip')]
TRANSITOUS = 'https://api.transitous.org/gtfs/'
THIN = set('at cz sk pl hu ro it es pt gr tr ru ua by rs br ar kr in id pk ve tn dz eg mx lu ae bo cl ma et hr bg lt lv pr md me mk ba xk am ge tw th my si ie cr gh'.split())
NOT_RAIL = re.compile(r'(?i)flex|gyermekvasut|detska|depot|ferries|linowe|railway-current')          # call-a-bus, children's railways, cable cars
def rail(t):
    try: t = int(t)
    except ValueError: return False
    return t in (0, 1, 2, 5, 7, 12) or 100 <= t <= 117 or 400 <= t <= 405 or 900 <= t <= 906 or t == 1400
def get(u, rng=None, timeout=60, tries=3):
    for k in range(tries):
        try:
            h = dict(UA); 
            if rng: h['Range'] = f'bytes={rng}'
            with urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=timeout) as r: return r.read(), r.headers, r.status
        except Exception as e:
            err = e
            if getattr(e, 'code', 0) in (403, 404, 410, 416): break
            time.sleep(1 + 2 * k)
    raise err
def remote_member(u, want):
    """One member of a zip on a server that takes ranges, without the rest of it."""
    tail, h, st = get(u, '-66000', 40)
    if st != 206: z = zipfile.ZipFile(io.BytesIO(tail)); n = next(x for x in z.namelist() if x.rsplit('/', 1)[-1] == want); return z.read(n)
    i = tail.rfind(b'PK\x05\x06'); n, size, off = struct.unpack('<HII', tail[i + 10:i + 20])
    total = int(h['Content-Range'].rsplit('/', 1)[1])
    cd = tail[len(tail) - (total - off):][:size] if total - off <= len(tail) else get(u, f'{off}-{off + size - 1}')[0]
    p = 0
    while cd[p:p + 4] == b'PK\x01\x02':
        m, cs, nl, xl, cl, lo = struct.unpack('<H', cd[p + 10:p + 12])[0], *struct.unpack('<I', cd[p + 20:p + 24]), *struct.unpack('<HHH', cd[p + 28:p + 34]), struct.unpack('<I', cd[p + 42:p + 46])[0]
        name = cd[p + 46:p + 46 + nl].decode('utf-8', 'replace')
        if name.rsplit('/', 1)[-1] == want:
            b = get(u, f'{lo}-{lo + 30 + nl + 400 + cs}')[0]; a = 30 + sum(struct.unpack('<HH', b[26:30]))
            return zlib.decompress(b[a:a + cs], -15) if m == 8 else b[a:a + cs]
        p += 46 + nl + xl + cl
    raise KeyError(want)
def probe(f):
    try: b = remote_member(f['url'], 'routes.txt')
    except Exception as e: return dict(f, err=f'{type(e).__name__} {str(e)[:80]}')
    try:
        c = Counter(r.get('route_type', '').strip() for r in csv.DictReader(io.StringIO(b.decode('utf-8-sig', 'replace')), skipinitialspace=True))
        return dict(f, types={k: v for k, v in c.items() if rail(k)})
    except Exception as e: return dict(f, err=repr(e)[:80])
def reduce(a):
    import polars as pl
    f, d = a; out = os.path.join(d, 'routes', f['id'] + '.json')
    if os.path.exists(out): return f['id'], None
    p = os.path.join(d, 'zip', f['id'] + '.zip')
    try:
        if not os.path.exists(p):
            with urllib.request.urlopen(urllib.request.Request(f['url'], headers=UA), timeout=120) as r, open(p + '.t', 'wb') as h:
                while b := r.read(1 << 20): h.write(b)
            os.replace(p + '.t', p)
        z = zipfile.ZipFile(p); names = {n.rsplit('/', 1)[-1]: n for n in z.namelist()}
        def tab(n, cols):
            src = os.path.join(d, 'zip', f['id'] + '.' + n)
            with z.open(names[n]) as i, open(src, 'wb') as o:
                while b := i.read(1 << 22): o.write(b)
            try:
                hd = open(src, encoding='utf-8-sig', errors='replace').readline().rstrip('\r\n').split(','); hd = [x.strip().strip('"') for x in hd]
                q = pl.read_csv(src, infer_schema_length=0, encoding='utf8-lossy', truncate_ragged_lines=True, ignore_errors=True, new_columns=hd if len(set(hd)) == len(hd) else None,
                                columns=[k for k, x in enumerate(hd) if x in cols])
                for c in cols:
                    if c not in q.columns: q = q.with_columns(pl.lit('').alias(c))
                return q.with_columns(pl.all().fill_null('').str.strip_chars(' "'))
            finally: os.remove(src)
        R = tab('routes.txt', ['route_id', 'route_short_name', 'route_long_name', 'route_type', 'agency_id']).filter(pl.col('route_type').is_in([str(x) for x in range(1500) if rail(x)]))
        T = tab('trips.txt', ['route_id', 'trip_id', 'service_id']).join(R.select('route_id'), on='route_id', how='inner')
        # service that has ended counts as gone; one still to start is kept (feeds are published ahead)
        end = {}
        if 'calendar.txt' in names:
            for s, e in tab('calendar.txt', ['service_id', 'end_date']).select('service_id', 'end_date').iter_rows(): end[s] = max(end.get(s, ''), e)
        if 'calendar_dates.txt' in names:
            q = tab('calendar_dates.txt', ['service_id', 'date', 'exception_type']).filter(pl.col('exception_type') == '1').group_by('service_id').agg(pl.col('date').max())
            for s, e in q.iter_rows(): end[s] = max(end.get(s, ''), e)
        T = T.with_columns(pl.col('service_id').replace_strict(end, default='').alias('end'))
        last = T['end'].max() or ''
        # (stop_times of a whole country: read in batches, only the rail trips kept)
        src = os.path.join(d, 'zip', f['id'] + '.stop_times.txt'); want = set(T['trip_id'].to_list()); tr = {t: (r, e) for t, r, e in T.select('trip_id', 'route_id', 'end').iter_rows()}
        rs, le = defaultdict(Counter), defaultdict(str)
        with z.open(names['stop_times.txt']) as raw:
            tx = io.TextIOWrapper(raw, encoding='utf-8-sig', errors='replace', newline='')
            hd = [x.strip().strip('"') for x in tx.readline().rstrip('\r\n').split(',')]; it, is_ = hd.index('trip_id'), hd.index('stop_id')
            pu, do = (hd.index(k) if k in hd else None for k in ('pickup_type', 'drop_off_type'))
            while True:
                buf = tx.read(1 << 26)
                if not buf: break
                buf += tx.readline()
                q = pl.read_csv(buf.encode(), has_header=False, infer_schema_length=0, truncate_ragged_lines=True, ignore_errors=True, new_columns=[f'c{k}' for k in range(len(hd))])
                q = q.select([pl.col(f'c{it}').alias('t'), pl.col(f'c{is_}').alias('s')] + [(pl.col(f'c{k}') if k is not None and f'c{k}' in q.columns else pl.lit('')).alias(n) for k, n in ((pu, 'p'), (do, 'd'))])
                q = q.with_columns(pl.all().fill_null('').str.strip_chars(' "')).filter(pl.col('t').is_in(want) & ~((pl.col('p') == '1') & (pl.col('d') == '1')))
                for t, s, n in q.group_by('t', 's').len().iter_rows():
                    r, e = tr[t]; rs[r][s] += n
                    if e > le[r]: le[r] = e
                del q, buf
        S = tab('stops.txt', ['stop_id', 'stop_name', 'stop_lat', 'stop_lon', 'parent_station'])
        st = {r[0]: r[1:] for r in S.select('stop_id', 'stop_name', 'stop_lon', 'stop_lat', 'parent_station').iter_rows()}
        up = lambda s: st[s][3] if s in st and st[s][3] in st else s
        used = set()
        for r, c in list(rs.items()):
            m = Counter()
            for s, n in c.items(): m[up(s)] += n
            rs[r] = m; used |= set(m)
        tn = dict(T.group_by('route_id').len().iter_rows())
        ag = {}
        if 'agency.txt' in names: ag = dict(tab('agency.txt', ['agency_id', 'agency_name']).select('agency_id', 'agency_name').iter_rows())
        def fl(x):
            try: return round(float(x), 5)
            except ValueError: return None
        o = {'feed': f['id'], 'provider': f['provider'], 'cc': f['cc'], 'end': last,
             'routes': [[r['route_id'], r['route_short_name'], r['route_long_name'], int(r['route_type']), ag.get(r['agency_id'], '') or (list(ag.values())[0] if len(ag) == 1 else ''),
                         tn.get(r['route_id'], 0), le[r['route_id']], [[s, n] for s, n in rs[r['route_id']].most_common()]] for r in R.iter_rows(named=True) if rs.get(r['route_id'])],
             'stops': {s: [st[s][0], fl(st[s][1]), fl(st[s][2])] for s in used if s in st}}
        json.dump(o, open(out + '.t', 'w'), ensure_ascii=False); os.replace(out + '.t', out)
        os.remove(p); return f['id'], len(o['routes'])
    except Exception as e:
        return f['id'], f'FAILED {type(e).__name__} {str(e)[:100]}'
if __name__ == '__main__':
    d = sys.argv[2]; os.makedirs(os.path.join(d, 'routes'), exist_ok=True); os.makedirs(os.path.join(d, 'zip'), exist_ok=True)
    p = os.path.join(d, 'rail_feeds.json')
    if not os.path.exists(p):
        rows = list(csv.DictReader(io.StringIO(get(CAT)[0].decode('utf-8-sig'))))
        fs = []
        for r in rows:
            u = r.get('urls.latest') or r.get('urls.direct_download')
            if r['data_type'] == 'gtfs' and r.get('status', '') not in ('deprecated', 'inactive') and u:
                fs.append({'id': r['id'], 'provider': r.get('provider', ''), 'name': r.get('name', ''), 'cc': r.get('location.country_code', ''), 'url': u, 'direct': r.get('urls.direct_download', ''), 'auth': r.get('urls.authentication_type', '')})
        print('feeds', len(fs), flush=True)
        with ThreadPoolExecutor(48) as ex: got = list(ex.map(probe, fs))
        json.dump(got, open(p, 'w'), ensure_ascii=False)
    got = json.load(open(p)); rl = [f for f in got if f.get('types')]
    print('with rail', len(rl), 'unreadable', sum('err' in f for f in got), Counter(f['cc'] for f in rl).most_common(60), flush=True)
    y = time.gmtime(time.time() + 20 * 86400).tm_year          # (the timetable year begins in mid-December)
    rl += [{'id': i, 'provider': p_, 'cc': c, 'url': u.format(year=y)} for i, p_, c, u in EXTRA]
    p = os.path.join(d, 'transitous.json')
    if not os.path.exists(p):
        names = [urllib.parse.unquote(x) for x in sorted(set(re.findall(r'href="(?:\./|/gtfs/)?([a-z]{2}_[^"/]+?\.gtfs\.zip)"', get(TRANSITOUS)[0].decode('utf-8', 'replace'))))]
        fs = [{'id': 't-' + x[:-9].replace('/', '-'), 'provider': x[:-9], 'cc': x[:2].upper(), 'url': TRANSITOUS + urllib.parse.quote(x)} for x in names if x[:2] in THIN and not NOT_RAIL.search(x)]
        with ThreadPoolExecutor(32) as ex: json.dump(list(ex.map(probe, fs)), open(p, 'w'), ensure_ascii=False)
    more = [f for f in json.load(open(p)) if f.get('types')]; print('Transitous feeds with rail', len(more), flush=True); rl += more
    if len(sys.argv) > 3: sys.exit()
    with ProcessPoolExecutor(int(os.environ.get("GTFS_JOBS", "2"))) as ex:
        for i, r in ex.map(reduce, [(f, d) for f in rl]):
            if r is not None: print(i, r, flush=True)
    print('GTFSDONE', flush=True)
