"""The state of a published site, for the next full build when its build directory is gone.

    python3 tools/site_state.py <site data dir> <out dir>

Writes <out dir>/full.json (the lines, stations, cities and countries of all shards, as assemble.py writes it) and
<out dir>/ids.json for assemble.py --prev: per id its key (country ISO, "native|kind|first|last", relation ids: none
here, so lines keep their ids by name, kind and terminals) and the shard table, so a rebuild keeps the site's ids. A
saved state/ids.json.gz (written by tools/monthly.sh after each build) is better: it has the relation ids too.
"""
import json, os, sys
D, OUT = sys.argv[1], sys.argv[2]
ix = json.load(open(os.path.join(D, 'index.json')))
L, S = [None] * ix['nLines'], [None] * ix['nStations']
for f, l0, lc, s0, sc in ix['shards']:
    d = json.load(open(os.path.join(D, 'net', f)))
    L[l0:l0 + lc] = d['lines']; S[s0:s0 + sc] = d['stations']
iso = [c[0] for c in ix['countries']]
ids = {'lines': [[iso[l[12]], '|'.join([l[1], l[0]] + [S[x][0] for x in l[6][:1] + l[6][-1:]]), []] if l[12] >= 0 else ['', '', []] for l in L],
       'stations': [[iso[s[8]], s[0], s[2], s[3], s[4]] if s[8] >= 0 else ['', '', 0, 0, ''] for s in S], 'shards': ix['shards']}
os.makedirs(OUT, exist_ok=True)
json.dump({'lines': L, 'stations': S, 'cities': ix['cities'], 'countries': ix['countries']}, open(os.path.join(OUT, 'full.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
json.dump(ids, open(os.path.join(OUT, 'ids.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
print('lines', len(L), 'stations', len(S), 'live lines', sum(l[12] >= 0 for l in L))
