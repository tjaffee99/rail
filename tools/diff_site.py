"""What a rebuild changes on the site: lines added and removed (by id: ids are stable across builds), lines whose
terminals, kind or name changed, and per-country counts, for review before deploying.

    python3 tools/diff_site.py <old data dir> <new data dir> [report.md]
"""
import json, os, sys
from collections import Counter
def load(D):
    ix = json.load(open(os.path.join(D, 'index.json')))
    L, S = [None] * ix['nLines'], [None] * ix['nStations']
    for f, l0, lc, s0, sc in ix['shards']:
        d = json.load(open(os.path.join(D, 'net', f)))
        L[l0:l0 + lc] = d['lines']; S[s0:s0 + sc] = d['stations']
    return ix, L, S
(oi, OL, OS), (ni, NL, NS) = load(sys.argv[1]), load(sys.argv[2])
CC = [c[0] for c in ni['countries']]; OCC = [c[0] for c in oi['countries']]
live = lambda l: l is not None and l[12] >= 0
nm = lambda l: l[2] or l[1]
def ends(l, S): return (S[l[6][0]][1] or S[l[6][0]][0], S[l[6][-1]][1] or S[l[6][-1]][0]) if l[6] else ('', '')
def km(l): return l[9] or 0
new, gone, changed = [], [], []
for i in range(max(len(OL), len(NL))):
    o = OL[i] if i < len(OL) else None; n = NL[i] if i < len(NL) else None
    if live(n) and not live(o): new.append((CC[n[12]], n[0], nm(n), ends(n, NS), len(n[6]), i))
    elif live(o) and not live(n): gone.append((OCC[o[12]], o[0], nm(o), ends(o, OS), len(o[6]), i))
    elif live(o) and live(n):
        d = []
        if o[0] != n[0]: d.append(f'kind {o[0]}->{n[0]}')
        if nm(o) != nm(n): d.append(f'name "{nm(o)}" -> "{nm(n)}"')
        if ends(o, OS) != ends(n, NS): d.append(f'ends {ends(o, OS)} -> {ends(n, NS)}')
        if d: changed.append((CC[n[12]], nm(n), i, '; '.join(d)))
out = [f"# Rail Atlas rebuild: {oi.get('date')} -> {ni.get('date')}", '',
       f"lines {oi['stats']['urban'] + oi['stats']['intercity']} -> {ni['stats']['urban'] + ni['stats']['intercity']} · stations {oi['stats']['stations']} -> {ni['stats']['stations']}"
       f" · countries {oi['stats']['countries']} -> {ni['stats']['countries']}", '',
       f'## New lines ({len(new)})', 'by country: ' + ', '.join(f'{c} {k}' for c, k in Counter(x[0] for x in new).most_common()), '']
out += [f'- {c} [{k}] {n} — {a} – {b}, {s} stops (id {i})' for c, k, n, (a, b), s, i in sorted(new)]
out += ['', f'## Removed lines ({len(gone)})', 'by country: ' + ', '.join(f'{c} {k}' for c, k in Counter(x[0] for x in gone).most_common()), '']
out += [f'- {c} [{k}] {n} — {a} – {b}, {s} stops (id {i})' for c, k, n, (a, b), s, i in sorted(gone)]
out += ['', f'## Changed lines ({len(changed)})', 'by country: ' + ', '.join(f'{c} {k}' for c, k in Counter(x[0] for x in changed).most_common(25)), '']
out += [f'- {c} {n} (id {i}): {d}' for c, n, i, d in sorted(changed)]
rep = '\n'.join(out)
if len(sys.argv) > 3: open(sys.argv[3], 'w').write(rep)
print('\n'.join(out[:8])); print(f'new {len(new)} · removed {len(gone)} · changed {len(changed)}')
