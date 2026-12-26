"""Index of every rail route / route_master relation in the raw pickle, for wikidata.py and audits: tags, member counts,
centre.

    python3 tools/world/relindex.py <raw_world.pickle> <relations.json>
"""
import os, sys; sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '.')); import rawio
import json, pickle, sys
import numpy as np
raw = rawio.load(sys.argv[1])
R, W, N = raw['relations'], raw['ways'], raw['stations']
out = []
for rid, r in R.items():
    pts = [N[ref][:2] for t, ref, role in r['members'] if t == 'n' and ref in N]
    if not pts:
        for t, ref, role in r['members']:
            if t == 'w' and ref in W: pts.append(tuple(W[ref][1][0]))
    c = np.mean(pts, axis=0).round(3).tolist() if pts else None
    out.append({'id': rid, 'tags': r['tags'], 'nodes': sum(1 for m in r['members'] if m[0] == 'n'),
                'ways': sum(1 for m in r['members'] if m[0] == 'w'), 'rels': sum(1 for m in r['members'] if m[0] == 'r'), 'center': c})
json.dump(out, open(sys.argv[2], 'w'), ensure_ascii=False)
print('relations', len(out))
