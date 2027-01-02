"""The colour each network is known by, for track its differently coloured lines share (tools/shared.py), from its logo:

    python3 tools/world/netcolours.py build/full.json          writes ref/netcolours.json: network -> colour

assemble.py also gives it to the railway's own trains that OSM has no colour for (of a network that publishes no line colours). Colours
set by hand are in the file's "set" part, which a run keeps, like those found before; "<network>|h" in it: only for its high-speed
lines ("": they stay in the site's colour for high speed).
"""
import colorsys, json, os, sys
from collections import Counter, defaultdict
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__)); DATA = os.path.join(HERE, '..', '..', 'data'); OUT = os.path.join(HERE, 'ref', 'netcolours.json')

def main_colour(path):
    """The commonest strong colour of a picture, as it can be seen on a light map."""
    a = np.asarray(Image.open(path).convert('RGBA').resize((96, 96)), np.float64).reshape(-1, 4); a = a[a[:, 3] > 200][:, :3]
    if not len(a): return ''
    hi, lo = a.max(1), a.min(1); sat = (hi - lo) / np.maximum(hi, 1); ok = (sat > 0.35) & (hi > 50)
    if ok.sum() < 0.02 * len(a): return ''
    a = a[ok]; q = (a // 24).astype(int); n = Counter(map(tuple, q.tolist()))
    near = lambda c: sum(m for d, m in n.items() if max(abs(x - y) for x, y in zip(c, d)) <= 1)
    c = max(n, key=near); v = a[(np.abs(q - c) <= 1).all(1)]; r, g, b = np.median(v, 0) / 255
    h, l, s = colorsys.rgb_to_hls(r, g, b); y = .2126 * r + .7152 * g + .0722 * b
    while y > 0.72: l *= 0.95; r, g, b = colorsys.hls_to_rgb(h, l, s); y = .2126 * r + .7152 * g + .0722 * b      # (yellow on a light map)
    return '#%02X%02X%02X' % tuple(round(x * 255) for x in (r, g, b))

if __name__ == '__main__':
    d = json.load(open(sys.argv[1])); logos = json.load(open(os.path.join(DATA, 'logos.json'))); old = json.load(open(OUT)) if os.path.exists(OUT) else {}
    had, put = old.get('logo', {}), old.get('set', {}); hues = defaultdict(set); rail = {l[14] or 'n:' + l[13] + '|' + d['countries'][l[12]][0] for l in d['lines'] if l[0] in 'hrs'}        # (a railway none of whose lines has a colour: all in the railway's own)
    for l in d['lines']:
        if not l[10] and l[0] in 'hrst': k = l[14] or 'n:' + l[13] + '|' + d['countries'][l[12]][0]; hues[k].add((l[4] or '').upper() if (l[4] or '').upper() not in (had.get(k), put.get(k)) else '')
    got = dict(had)
    for k, v in sorted(hues.items()):
        f = logos.get(k, {}).get('file'); f = f and next((p for p in (os.path.join(DATA, f), os.path.join(DATA, 'logos', f), os.path.join(DATA, '..', f)) if os.path.exists(p)), None)
        c = k not in had and (len(v) > 1 or v == {''} and k in rail) and f and main_colour(f)
        if c: got[k] = c
    json.dump({'set': old.get('set', {}), 'logo': got}, open(OUT, 'w'), ensure_ascii=False, indent=0); print(len(got), 'networks with a colour from their logo, of', sum(len(v) > 1 for v in hues.values()))
