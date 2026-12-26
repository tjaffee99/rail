"""The extracted OSM data ({'relations', 'ways', 'stations', 'places'}) on disk and in memory, compactly.

dump(raw, path): every coordinate of every way in one array, every node id in another, equal tag strings and equal tag sets
stored once. load(path): the same dict as before ({way id: (tags, coords, refs)}), its arrays views into the two big ones.
The planet takes a third of the memory and of the time a plain pickle does; plain pickles still load. Tag dicts of ways are
shared between ways with equal tags: replace a way's tags, never change them in place."""
import gc, json, os, pickle
import numpy as np

def dump(raw, path):
    st = {}
    def share(x): return st.setdefault(x, x) if isinstance(x, str) else x
    def tags(t): return {share(k): share(v) for k, v in t.items()}
    ids = list(raw['ways']); sets, idx, which = [], {}, np.empty(len(ids), np.int32)
    n = np.empty(len(ids), np.int64)
    for i, w in enumerate(ids):
        t, c, refs = raw['ways'][w]; k = tuple(sorted(t.items())); n[i] = len(c)
        if k not in idx: idx[k] = len(sets); sets.append(tags(t))
        which[i] = idx[k]
    C = np.empty((int(n.sum()), 2), np.float64); F = np.empty(int(n.sum()), np.int64); a = 0
    for i, w in enumerate(ids):
        t, c, refs = raw['ways'][w]; b = a + int(n[i]); C[a:b] = c; F[a:b] = refs; a = b
    rel = {r: dict(v, tags=tags(v['tags']), members=[(share(x), y, share(z)) for x, y, z in v['members']]) for r, v in raw['relations'].items()}
    out = {k: v for k, v in raw.items() if k not in ('ways', 'relations', 'stations', 'places')}
    out.update(compact=1, relations=rel, stations={i: (*v[:2], tags(v[2]), *v[3:]) for i, v in raw['stations'].items()},
               places=raw['places'], way_ids=np.array(ids, np.int64), way_n=n, way_tags=sets, way_which=which, coords=C, refs=F)
    with open(path, 'wb') as f: pickle.dump(out, f, protocol=5)

def load(path):
    gc.disable()                                    # (millions of small objects, none of them garbage)
    try:
        with open(path, 'rb') as f: raw = pickle.load(f)
        if raw.pop('compact', None):
            ids, n, sets, which, C, F = (raw.pop(k) for k in ('way_ids', 'way_n', 'way_tags', 'way_which', 'coords', 'refs'))
            e = np.cumsum(n).tolist(); s = [0] + e[:-1]
            raw['ways'] = {w: (sets[k], C[a:b], F[a:b]) for w, k, a, b in zip(ids.tolist(), which.tolist(), s, e)}
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ref', 'extra_nodes.json')     # stations a timetable serves that OSM
        for n, (x, y, t) in (json.load(open(p)) if os.path.exists(p) else {}).items():              # lacks: {id: [lon, lat, tags]}
            raw['stations'][int(n)] = (x, y, t)
    finally: gc.enable()
    return raw

if __name__ == '__main__':                          # python3 rawio.py in.pickle out.pickle: convert
    import sys
    dump(load(sys.argv[1]), sys.argv[2])
