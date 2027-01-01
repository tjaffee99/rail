"""Bring the filtered planet up to date with OpenStreetMap's day diffs, so that what opened this week is in the build.

    python3 tools/world/apply_days.py WORK      WORK/merged.pbf (of the planet of build/DATE or WORK/DATE) -> the same file,
                                                up to the last day diff; WORK/APPLIED: that diff's number

Takes from each diff what the planet filter would (tools/world/planet_filter.sh) and every change to an object the filtered
planet has. Nodes of new track that no diff holds (track under construction that is now open) come from the OSM API."""
import datetime, multiprocessing as mp, os, subprocess, sys, json
import numpy as np, osmium
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import daily_check as dc
W = sys.argv[1]; F = lambda *p: os.path.join(W, *p)
FILTER = [x for l in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'planet_filter.sh')) for x in l.replace('\\', ' ').split() if x[:2] in ('w/', 'r/', 'n/')]
def run(*a, ok=(0,)):
    r = subprocess.run(a, capture_output=True, text=True)
    if r.returncode not in ok: sys.exit(f'{" ".join(a)}: {r.stderr[-500:]}')
def fetch(s):
    p = F('diffs', f'{s}.osc.gz')
    if not os.path.exists(p):
        b = dc.get(f'{dc.DIFFS}/{s // 10**6:03}/{s // 1000 % 1000:03}/{s % 1000:03}.osc.gz'); open(p + '.tmp', 'wb').write(b); os.replace(p + '.tmp', p)
    run('osmium', 'tags-filter', '-R', '--overwrite', '-o', F('diffs', f'{s}.tag.osc.gz'), p, *FILTER)
    need = []
    for o in osmium.FileProcessor(F('diffs', f'{s}.tag.osc.gz'), osmium.osm.WAY | osmium.osm.RELATION):
        if o.is_way(): need += [n.ref for n in o.nodes]
        else: need += [m.ref for m in o.members if m.type == 'n']
    return need
def pick(s):
    run('osmium', 'getid', '--overwrite', '-i', F('diffs', 'ids.txt'), '-o', F('diffs', f'{s}.id.osc.gz'), F('diffs', f'{s}.osc.gz'), ok=(0, 1))
    run('osmium', 'merge-changes', '-s', '--overwrite', '-o', F('diffs', f'{s}.small.osc.gz'), F('diffs', f'{s}.tag.osc.gz'), F('diffs', f'{s}.id.osc.gz'))

last = dc.sequence(); date = open(F('DATE') if os.path.exists(F('DATE')) else os.path.join(dc.ROOT, 'build', 'DATE')).read().strip()
first = last[0] - (datetime.date.fromisoformat(last[1]) - datetime.date.fromisoformat(date)).days + 1
if os.path.exists(F('APPLIED')): first = int(open(F('APPLIED')).read()) + 1
days = list(range(first, last[0] + 1)); os.makedirs(F('diffs'), exist_ok=True)
print(f'planet of {date}: diffs {first} to {last[0]}, up to {last[1]}', flush=True)
if days:
    with mp.Pool(4) as pool: need = np.unique(np.concatenate([np.array(x, np.int64) for x in pool.imap(fetch, days)]))
    def write(f, k, v):
        for part in np.array_split(np.asarray(v, np.int64), 1 + len(v) // 1_000_000): f.write(''.join(f'{k}{x}\n' for x in part.tolist()))
    have = {'n': [], 'w': [], 'r': []}
    for o in osmium.FileProcessor(F('merged.pbf'), osmium.osm.WAY | osmium.osm.RELATION): have['w' if o.is_way() else 'r'].append(o.id)
    nodes = np.fromiter((int(l[1:]) for l in open(F('planet_ids.txt'))), np.int64)
    new = np.setdiff1d(need, nodes); every = np.union1d(nodes, need)
    with open(F('diffs', 'ids.txt'), 'w') as f:
        for k, v in (('n', every), ('w', have['w']), ('r', have['r'])): write(f, k, v)
    del nodes, have
    with mp.Pool(2) as pool: pool.map(pick, days, chunksize=1)          # (a set of ids takes osmium about 2 GB)
    got = set()
    for s in days: got |= {o.id for o in osmium.FileProcessor(F('diffs', f'{s}.small.osc.gz'), osmium.osm.NODE)}
    left = sorted(set(new.tolist()) - got); print(f'{len(new)} nodes new to the filtered planet, {len(left)} of them from the OSM API', flush=True)
    from concurrent.futures import ThreadPoolExecutor
    def ask(ids):
        b = dc.get(f'{dc.API}/nodes.json?nodes=' + ','.join(map(str, ids)))
        if b is None: return [e for i in (ids[:len(ids) // 2], ids[len(ids) // 2:]) if len(ids) > 1 for e in ask(i)]
        return [e for e in json.loads(b)['elements'] if 'lon' in e]
    with ThreadPoolExecutor(2) as ex: el = [e for r in ex.map(ask, [left[i:i + 600] for i in range(0, len(left), 600)]) for e in r]
    if os.path.exists(F('diffs', 'api.osm.pbf')): os.remove(F('diffs', 'api.osm.pbf'))
    w = osmium.SimpleWriter(F('diffs', 'api.osm.pbf'))
    for e in sorted(el, key=lambda e: e['id']): w.add_node(osmium.osm.mutable.Node(id=e['id'], version=e.get('version', 1), location=(e['lon'], e['lat']), tags=e.get('tags', {})))
    w.close()
    run('osmium', 'merge', '--overwrite', '-o', F('merged.tmp.pbf'), F('merged.pbf'), F('diffs', 'api.osm.pbf'))
    run('osmium', 'apply-changes', '--overwrite', '-o', F('merged.new.pbf'), F('merged.tmp.pbf'), *[F('diffs', f'{s}.small.osc.gz') for s in days])
    os.remove(F('merged.tmp.pbf')); os.replace(F('merged.new.pbf'), F('merged.pbf'))
    with open(F('planet_ids.txt'), 'w') as f: write(f, 'n', every)
    open(F('APPLIED'), 'w').write(str(last[0]))
print('up to date with', last[1])
