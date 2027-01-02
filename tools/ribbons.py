"""Lines that share a track side by side (a step of tools/make_tiles.py).

one_track.py leaves the lines of a corridor on one track. Here that track becomes a ribbon: one strand for each look (kind
and colour) on it, in an order that holds as far as the lines stay together and crosses as few of them as can be where they
part. Lines that end at a station are led to its dot, and a station on a ribbon learns where across it its lines run.

    parts(track)              -> (geometries in Web Mercator 0-1, line sets): the track, merged where the lines are the same
    tidy(F, ls, ends)         -> the same, without the stubs that lead nowhere
    reach(F, ls, L, dot)      -> the same, every line's ends cut or led to the dot of the station it ends at
    ribbons(F, ls, strands, taper) -> [(part's geometry or a bit of it, strand key, lines, offset, width, strands on the part)]
      strands(ls)  -> {key: lines} of a part, the keys sortable: (order of the kind, colour, ...), key[0] in WIDTH
      offset and width are in strand widths, the offset to the right of the geometry's direction
"""
import heapq, math
from collections import Counter, defaultdict
import numpy as np
import shapely

EARTH = 40075016.7
WIDE = 5.0               # strands: a ribbon is at most this wide; the strands of a fuller one get thinner
THIN = {5: 0.65, 6: 0.65}        # the widths of trams and funiculars (key[0])
WAY = 130                 # m
GAP = 150                # m
YARD = 220               # m: ... for the trains of one rail system
TINY = 12                # m
EASE = 160               # m: a strand changes its place over twice this
RUNG = 150               # m
ALONG = 130              # m
STUB = 700               # m: the longest stub tidy() takes away
FAR = 600                # m: a line's end this close to its last station's dot is led there

def metre(y): return 1 / (EARTH * (1 / np.cosh(math.pi * (1 - 2 * np.asarray(y)))))      # one metre at a Mercator y, in map units

def again(track):
    """What one_track() gave, as it takes it."""
    n = [len(c) for _, c in track]; c = np.round(np.concatenate([c for _, c in track]) * 1e7).astype(np.int64)
    k = np.unique(c[:, 0] * 4_000_000_000 + c[:, 1], return_inverse=True)[1]; out, a = [], 0
    for (ls, xy), m in zip(track, n): out.append((np.asarray(xy), k[a:a + m], ls, ls)); a += m
    return out

def parts(track, merc):
    by = defaultdict(list)
    for ls, xy in track: by[ls].append(xy)
    ks = list(by); wl = [p for k in ks for p in by[k]]
    if not wl: return np.zeros(0, object), []
    pts = np.round(np.concatenate(wl), 7)
    g = shapely.linestrings(np.column_stack(merc(pts[:, 0], pts[:, 1])), indices=np.repeat(np.arange(len(wl)), [len(p) for p in wl]))
    return merged(g, np.repeat(np.arange(len(ks)), [len(by[k]) for k in ks]), ks)

def merged(g, of, ks, directed=False):
    """The lines g of each group of (ks[of]) joined end to end -> lines, their groups' keys."""
    ok = shapely.length(g) > 0; g, of = g[ok], np.asarray(of)[ok]
    g = weld(g); o = np.argsort(of, kind='stable'); g, of = g[o], of[o]; u, ix = np.unique(of, return_inverse=True)
    F, j = shapely.get_parts(shapely.line_merge(shapely.multilinestrings(g, indices=ix), directed=directed), return_index=True)
    return F, [ks[i] for i in u[j].tolist()]

# ---------------------------------------------------------------- line ends
def _points(p):
    """Numbers for points, the same for those within about 1 cm."""
    n = np.arange(len(p)); G = []
    for dx, dy in ((0, 0), (.5, 0), (0, .5), (.5, .5)):    # (four grids, so that no two near points fall apart at a cell's edge)
        G.append(np.unique(np.floor(p * 2 ** 32 + (dx, dy)).astype(np.int64), axis=0, return_inverse=True)[1].reshape(-1))
    while True:
        old = n
        for g in G: m = np.full(g.max(initial=0) + 1, len(p)); np.minimum.at(m, g, n); n = m[g]
        if (n == old).all(): return n
def _nodes(F):
    """The numbers of every line's first and last point."""
    i = np.unique(_points(np.concatenate([shapely.get_coordinates(shapely.get_point(F, 0)), shapely.get_coordinates(shapely.get_point(F, -1))])), return_inverse=True)[1].reshape(-1)
    return i[:len(F)], i[len(F):], int(i.max(initial=-1)) + 1
def weld(F):
    """Lines whose ends are the same point have it to the last digit."""
    c, ix = shapely.get_coordinates(F, return_index=True); a = np.flatnonzero(np.r_[True, ix[1:] != ix[:-1]]); b = np.r_[a[1:], len(ix)] - 1
    e = np.concatenate([a, b]); c[e] = c[e][_points(c[e])]; return shapely.linestrings(c, indices=ix)

def _ends(F, ls, only=None):
    """(node, line) -> the parts that end there, as (part, 1 at its last point); the nodes of the parts' two ends."""
    na, nb, _ = _nodes(F); at = defaultdict(list)
    for q, (a, b, s) in enumerate(zip(na.tolist(), nb.tolist(), ls)):
        for li in s:
            if only is None or li in only: at[(a, li)].append((q, 0)); at[(b, li)].append((q, 1))
    return at, na, nb

def node(F, ls, count=False):
    """The parts cut where a line comes onto them: joining parts end to end (merged) hides the places where another part of one
    of their lines ends, and the line would seem to end there."""
    at, na, nb = _ends(F, ls); pt = {}
    for (n, li), v in at.items():
        if len(v) == 1: pt.setdefault(n, (v[0], set()))[1].add(li)
    P = np.array([shapely.get_coordinates(F[q])[-1 if e else 0] for (q, e), _ in pt.values()]).reshape(-1, 2); who = list(pt.items())
    a, b = shapely.STRtree(F).query(shapely.points(P), predicate='dwithin', distance=1.5 * metre(P[:, 1])); split = defaultdict(list)
    for i, q in zip(a.tolist(), b.tolist()):
        n, (_, lines) = who[i]
        if na[q] != n and nb[q] != n and not lines.isdisjoint(ls[q]): split[q].append(tuple(P[i]))
    G, S = [], []
    for q, s in enumerate(ls):
        if q not in split: G.append(F[q]); S.append(s); continue
        c = shapely.get_coordinates(F[q]); w = np.r_[0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))]
        t = sorted({(float(shapely.line_locate_point(F[q], shapely.Point(p))), p) for p in set(split[q])}); old, oldp = 0.0, c[:1]
        for x, p in t + [(None, None)]:
            k = (w > old) & (w < x) if x is not None else (w > old)
            g = np.vstack([oldp, c[k], [p]]) if x is not None else np.vstack([oldp, c[k]])
            if len(g) > 1 and np.abs(np.diff(g, axis=0)).sum() > 0: G.append(shapely.linestrings(g)); S.append(s)
            if x is not None: old, oldp = x, np.array([p])
    F = np.empty(len(G), object); F[:] = G
    return (F, S, len(split)) if count else (F, S)

def tidy(F, ls, ends, log=print, calls={}):
    """Without the stubs one_track.py leaves where a line changes from one track to another: bits under STUB m that lead off a
    line's way and end nowhere. ends as in reach(); calls: line -> the dots of all its stations (where it turns back at one on a
    spur, that stays)."""
    F, ls, split = node(F, ls, True); M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; gone = 0
    for _ in range(3):
        at, na, nb = _ends(F, ls); loose = defaultdict(list); off = defaultdict(set)
        for (n, li), v in at.items():
            if len(v) == 1: loose[li].append(v[0])
        for li, v in loose.items():
            E = np.array([shapely.get_coordinates(F[q])[-1 if e else 0] for q, e in v]); keep = set()
            if li in ends:
                D = np.array(ends[li]); m = metre(D[:, 1]); d = np.hypot(E[:, None, 0] - D[None, :, 0], E[:, None, 1] - D[None, :, 1]) / m
                keep = {int(i) for i, x in zip(d.argmin(0), d.min(0)) if x < FAR}
            for i, (q, e) in enumerate(v):
                if i in keep: continue
                tail, tot, way = [], 0.0, None
                while True:
                    tail.append(q); tot += float(ln[q]); n = int((na if e else nb)[q]); nx = at[(n, li)]
                    if tot > STUB or len(nx) == 1 or len(tail) > 60: break
                    if len(nx) > 2: way = n; break
                    q, e = next((x for x in nx if x[0] != q), (None, None))
                    if q is None: break
                if way is not None and tot <= STUB and li in calls:
                    D = calls[li]; m = metre(float(E[i][1])); g = shapely.multilinestrings(F[sorted(set(tail))])
                    D = [p for p in D if math.hypot(p[0] - E[i][0], p[1] - E[i][1]) < 2 * STUB * m]
                    if D and ((shapely.distance(g, shapely.points(D)) < 100 * m) & (shapely.distance(shapely.points(shapely.get_coordinates(F[q])[0 if e else -1]), shapely.points(D)) > 200 * m)).any(): continue
                if way is not None and tot <= STUB:
                    for x in tail: off[x].add(li)
        if not off: break
        gone += sum(len(v) for v in off.values()); k = []
        ls = [s - off[q] if q in off else s for q, s in enumerate(ls)]; k = np.array([bool(s) for s in ls]); F, ln = F[k], ln[k]; ls = [s for s in ls if s]
    # a link that leads back along the way the line came: the line leaves for it earlier
    back = 0
    for _ in range(3):
        at, na, nb = _ends(F, ls); M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M
        cut, links, busy = defaultdict(list), defaultdict(set), set()
        for q in np.flatnonzero((shapely.get_num_points(F) == 2) & (ln < 250)).tolist():
            c = shapely.get_coordinates(F[q]); m = float(M[q])
            for e, n in ((0, int(na[q])), (1, int(nb[q]))):
                v = (c[1 - e] - c[e]) / m; side = defaultdict(set)
                for li in ls[q]:
                    nx = [x for x in at[(n, li)] if x[0] != q]
                    if len(nx) == 1: side[nx[0]].add(li)
                for (b, eb), lines in side.items():
                    if (q, 0) in busy or (b, eb) in busy: continue
                    w = shapely.get_coordinates(shapely.line_interpolate_point(F[b], min(25, ln[b]) * m if eb == 0 else float(ln[b]) * m - min(25, ln[b]) * m))[0] - c[e]
                    w = w / (math.hypot(*w) or 1); ahead = float(v @ w); off = abs(float(v[0] * w[1] - v[1] * w[0]))
                    if ahead < 0.35 * math.hypot(*v): continue
                    t = ahead + 1.5 * off + 10
                    if t > 0.8 * ln[b]: continue
                    L_ = float(ln[b]); cut[b] += [(li, 0.0, t) if eb == 0 else (li, L_ - t, L_ + 1) for li in lines]; cut[q] += [(li, 0.0, float(ln[q]) + 1) for li in lines]
                    A = np.round(shapely.get_coordinates(shapely.line_interpolate_point(F[b], (t if eb == 0 else L_ - t) * m))[0], 12)
                    links[(tuple(A), tuple(c[1 - e]))] |= lines; busy |= {(q, 0), (b, eb)}; back += 1
        if not cut: break
        F, ls = change(F, ls, cut, {}, links)
    log(f'track cut where a line changes onto it: {split:,}; stubs left out: {gone:,}; links turned round: {back:,}')
    ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in ls])
    return merged(F, of, list(ks))

def change(F, ls, cut, give, links):
    """The parts without the lines of cut, and with those of give ({part: [(line, from, to)]}, m along it), and the links."""
    G, S = [], []
    for q, s in enumerate(ls):
        if q not in cut and q not in give: G.append(F[q]); S.append(s); continue
        m = float(metre(shapely.get_coordinates(F[q])[0, 1])); ln = float(shapely.length(F[q])) / m; c, g = cut.get(q, []), give.get(q, [])
        br = sorted({0.0, ln} | {min(max(x, 0.0), ln) for _, a, b in c + g for x in (a, b)})
        br = [br[0]] + [b for a, b in zip(br, br[1:]) if b - a > 1e-3]
        br[-1] = ln if len(br) > 1 else br[-1]
        for a, b in zip(br, br[1:]):
            mid = (a + b) / 2; t = (s - {li for li, x, y in c if x < mid < y}) | {li for li, x, y in g if x < mid < y}
            if t: G.append(sub(F[q], a * m, b * m)); S.append(frozenset(t))
    for z, v in links.items():
        if z[0] != z[-1]: G.append(shapely.linestrings(np.array(z))); S.append(frozenset(v))
    F = np.empty(len(G), object); F[:] = G
    return F, S

def reach(F, ls, ends, log=print, look=None):
    """ends: line -> [(x, y) of the dots it ends at]; lines of one look follow one way in from as far as ALONG m beside it."""
    F, ls = node(F, ls)
    at, na, nb = _ends(F, ls, ends)
    loose = defaultdict(list)
    for (n, li), v in at.items():
        if len(v) == 1: loose[li].append((n, *v[0]))
    cut, links, done = defaultdict(list), defaultdict(set), Counter()
    C = {}
    def coords(q):
        if q not in C: C[q] = shapely.get_coordinates(F[q])
        return C[q]
    walk = defaultdict(list)                              # dot -> the lines' ways in, from their ends
    for li, v in loose.items():
        used = set()
        E = np.array([coords(q)[-1 if e else 0] for _, q, e in v]); D = np.array(ends[li]); md = metre(D[:, 1])      # (metres are those at the dot)
        d = np.hypot(E[:, None, 0] - D[None, :, 0], E[:, None, 1] - D[None, :, 1]) / md
        for i, j in sorted(((i, j) for i in range(len(v)) for j in range(len(D)) if d[i, j] < FAR), key=lambda t: d[t]):
            if i in used or ('d', j) in used: continue
            used |= {i, ('d', j)}
            # the line from its end inwards, over as many parts as twice FAR takes
            n, q, e = v[i]; path, src, tot, seen, m = [], [], 0.0, set(), float(md[j])
            while True:
                seen.add(q); c = coords(q)[::-1] if e else coords(q)
                k = np.hypot(*np.diff(c, axis=0).T) / m
                path.append(c if not path else c[1:]); src.append((q, e, tot, tot + float(k.sum()))); tot = src[-1][3]
                if tot > 2 * FAR: break
                far = (na if e else nb)[q]; nx = [x for x in at[(int(far), li)] if x[0] not in seen]
                if len(nx) != 1: break
                q, e = nx[0]
            p = np.concatenate(path); s = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))] / m
            walk[ends[li][j]].append((li, p, s, src, tot, m))
    def point(p, s, t): return np.array([np.interp(t, s, p[:, 0]), np.interp(t, s, p[:, 1])])
    def span(src, a, b, m):                               # the stretch a to b of a way in -> (part, from, to) along the parts,
        for q, e, x, y in src:                            # in metres as change() takes them: those at the part's first point
            lo, hi = max(a, x) - x, min(b, y) - x; f = m / float(metre(coords(q)[0, 1]))
            if hi > lo: yield (q, lo * f, hi * f) if not e else (q, (y - x - hi) * f, (y - x - lo) * f)
    def bend(A, u, D, m):                                 # a curve from A, leaving along u, to D
        h = math.hypot(*(D - A)) / m; B = A + u * m * min(0.5 * h, 0.9 * max(float((D - A) @ u) / m, 0.0)); t = np.linspace(0, 1, 9)[:, None]
        z = np.round((1 - t) ** 2 * A + 2 * t * (1 - t) * B + t ** 2 * D, 12); z[0], z[-1] = A, D
        return tuple(map(tuple, z))
    give = defaultdict(list)
    for dot, v in walk.items():
        D = np.array(dot); m = v[0][5]; P = shapely.points(D)
        same = Counter()                                  # the fullest way into the station leads; the others follow it from as
        for w in v: same.update(x[0] for x in w[3])       # far out as they run beside it
        v.sort(key=lambda w: (-sum((y - x) * same[q] for q, _, x, y in w[3]) / w[4], w[3][0][:2], w[0]))
        lead = None
        for li, p, s, src, tot, _ in v:
            g = shapely.linestrings(p); sq = float(shapely.line_locate_point(g, P)) / m; Q = point(p, s, sq); off = math.hypot(*(D - Q)) / m
            if sq > min(FAR, 0.6 * tot): continue         # (a loop, or a line that ends beyond the station)
            if lead and [x[:2] for x in lead[3]] != [x[:2] for x in src]:
                lp, ls_, lsrc, ltot = lead[1], lead[2], lead[3], lead[4]
                t = np.arange(0, min(tot, 2 * FAR), 15.0); x = np.column_stack([np.interp(t, s, p[:, 0]), np.interp(t, s, p[:, 1])])
                gl = shapely.linestrings(lp); pp = shapely.points(x); far = shapely.distance(pp, gl) / m; pos = shapely.line_locate_point(gl, pp) / m
                wide = np.flatnonzero(far > np.where(t < 500, 220, 90)); run = np.flatnonzero((far < (ALONG if look and look(li) == look(lead[0]) else 45)) & (pos > lead[5] + 5) & (pos < ltot - 60) & (t > 0))
                run = run[run < wide[0]] if len(wide) else run
                if len(run):
                    k = run[-1]; a = float(t[k]); b = float(pos[k]); cut2 = a + 2.5 * float(far[k])
                    if cut2 < tot and b > lead[5] + 5:
                        for q1, x1, x2 in span(src, 0, cut2, m): cut[q1].append((li, x1, x2))
                        for q1, x1, x2 in span(lsrc, lead[5], b, m): give[q1].append((li, x1, x2))
                        A, B = np.round(point(p, s, cut2), 12), np.round(point(lp, ls_, b), 12)
                        if far[k] > 0.5: links[(tuple(A), tuple(B))].add(li)
                        if lead[6]: links[lead[6]].add(li)
                        done['together'] += 1; continue
            if sq < 1.5 and off < 1.5:
                if lead is None: lead = (li, p, s, src, tot, 0.0, None)
                continue
            u = point(p, s, min(sq, tot)) - point(p, s, min(sq + 40, tot)); u = u / (math.hypot(*u) or 1)           # the way the line runs out
            r = (D - Q) / m; ahead = float(r @ u); side = abs(float(r[0] * u[1] - r[1] * u[0]))
            sc = sq if off < 1.5 else min(sq + max(0.0, 1.6 * side - ahead) + 0.25 * off, 0.7 * tot)
            A = np.round(point(p, s, sc), 12) if sc > 0 else p[0]; z = None
            for q1, x1, x2 in span(src, 0, sc, m): cut[q1].append((li, x1, x2))
            if off >= 1.5:
                u = point(p, s, max(sc - 15, 0)) - point(p, s, min(sc + 15, tot)); u = u / (math.hypot(*u) or 1)
                z = bend(A, u, D, m); links[z].add(li)
            if lead is None: lead = (li, p, s, src, tot, sc, z)
            done['led' if off >= 1.5 else 'cut'] += 1
    F, S = change(F, ls, cut, give, links)
    log(f'line ends led to their station: {done["led"]:,}, cut at it: {done["cut"]:,}, joined to another line that ends there: {done["together"]:,}')
    ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in S])
    return merged(F, of, list(ks))

def smooth(F, ls, log=print):
    """Bits of under TINY m taken out (their ends become one point), and the sideways step at a parting, from the shared track to
    the line's own one beside it, drawn out into a gentle slant."""
    na, nb, N = _nodes(F); M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; C = [shapely.get_coordinates(g) for g in F]
    up = list(range(N))
    def top(x):
        while up[x] != x: up[x] = up[up[x]]; x = up[x]
        return x
    tiny = ln < TINY
    for q in np.flatnonzero(tiny).tolist(): up[top(int(na[q]))] = top(int(nb[q]))
    xy = np.zeros((N, 2)); xy[na] = [c[0] for c in C]; xy[nb] = [c[-1] for c in C]
    a, b = shapely.STRtree(shapely.points(xy)).query(shapely.points(xy), predicate='dwithin', distance=3 * metre(xy[:, 1]))     # (ends that all but meet)
    for x, y in zip(a[a < b].tolist(), b[a < b].tolist()): up[top(x)] = top(y)
    new = {n: top(n) for n in range(N) if top(n) != n}
    for q in np.flatnonzero(~tiny).tolist():
        for e, n in ((0, int(na[q])), (-1, int(nb[q]))):
            if n in new: C[q] = C[q].copy(); C[q][e] = xy[new[n]]
    keep = [q for q in np.flatnonzero(~tiny).tolist() if len(C[q]) > 1]; C = [C[q] for q in keep]; ls = [ls[q] for q in keep]; M = M[keep]
    F = np.array([shapely.linestrings(c) for c in C], object); at, na, nb = _ends(F, ls); ln = shapely.length(F) / M; done = 0
    unit = lambda v: v / (math.hypot(*v) or 1)
    def on(q, e, t): return shapely.get_coordinates(shapely.line_interpolate_point(F[q], (t if e == 0 else ln[q] - t) * M[q]))[0]
    for q in range(len(F)):
        for e, n in ((0, int(na[q])), (1, int(nb[q]))):
            if ln[q] < 90: break
            c = C[q] if e == 0 else C[q][::-1]; w = np.r_[0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))] / M[q]
            i = int(np.argmax(w > 3)); first = float(w[i])                     # the first bit, up to its corner
            if len(c) < 3 or first > 60: continue
            go = unit(on(q, e, min(first + 60, ln[q])) - c[i]); v = unit(c[i] - c[0])
            if float(go @ v) > 0.9: continue                                   # (no corner)
            back = {x for li in ls[q] for x in at[(n, li)] if x[0] != q}
            if not any(float(unit(c[0] - on(b, eb, min(40, ln[b]))) @ go) > 0.85 for b, eb in back): continue    # (a real turn)
            side = abs(float(v[0] * go[1] - v[1] * go[0])) * first; t = min(max(first + 3 * side, 60), 0.6 * ln[q])
            c = np.vstack([c[:1], [on(q, e, t)], c[w > t + 1]]); C[q] = c if e == 0 else c[::-1]; F[q] = shapely.linestrings(C[q]); ln[q] = float(shapely.length(F[q]) / M[q]); done += 1
    log(f'bits under {TINY} m taken out: {int(tiny.sum()):,}; steps drawn out: {done:,}')
    ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in ls])
    return merged(F, of, list(ks))

def prune(F, ls, dots, log=print):
    """Loose ends of a line, short of its stations, that other steps have left: up to STUB m go, unless they lead to a station."""
    F, ls = node(F, ls)
    M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; na, nb, N = _nodes(F); ls = [set(s) for s in ls]; n = 0
    xy = np.zeros((N, 2)); xy[na] = shapely.get_coordinates(shapely.get_point(F, 0)); xy[nb] = shapely.get_coordinates(shapely.get_point(F, -1))
    at = defaultdict(set); total = Counter(); by = defaultdict(set)
    for q, s in enumerate(ls):
        for li in s: at[int(na[q]), li].add(q); at[int(nb[q]), li].add(q); total[li] += ln[q]; by[li].add(q)
    todo = [k for k, v in at.items() if len(v) == 1]; gone = Counter()
    while todo:
        x, li = k = todo.pop()
        if len(at[k]) != 1: continue
        q = next(iter(at[k])); D = dots.get(li)
        if na[q] == nb[q] or not D or gone[li] + ln[q] > min(STUB, 0.25 * total[li]): continue
        y = int(nb[q] if na[q] == x else na[q]); P = shapely.points(D)
        if len(at[y, li]) < 2: continue
        d = shapely.distance(F[q], P) / M[q]; to = (d < 500) & (shapely.distance(shapely.points(xy[y]), P) / M[q] > d + 30)
        if to.any() and (shapely.distance(shapely.multilinestrings(F[sorted(by[li] - {q})]), P[to]) / M[q] > d[to] + 30).any(): continue   # (the way to a station)
        ls[q].discard(li); by[li].discard(q); at[k].discard(q); at[y, li].discard(q); gone[li] += ln[q]; n += 1; todo.append((y, li))
    log(f'loose ends taken out: {n:,}')
    k = np.array([bool(s) for s in ls]); ls = [frozenset(s) for s in ls if s]; ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in ls])
    return merged(F[k], of, list(ks))

def regain(F, ls, ends, calls, look, log=print):
    """A line that other steps have left away from a station where it ends (30 m) or calls (150 m) goes there over the track of its like."""
    F, ls = node(F, ls)
    M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; na, nb, N = _nodes(F); ls = [set(s) for s in ls]; n = left = 0
    by, g, tree = defaultdict(list), defaultdict(list), shapely.STRtree(F)
    for q, s in enumerate(ls):
        g[int(na[q])].append(q); g[int(nb[q])].append(q)
        for li in s: by[li].append(q)
    alike = [{look(li) for li in s} for s in ls]
    for li, D in calls.items():
        if not by[li]: continue
        k, P, m, last = look(li), shapely.points(D), float(M[by[li][0]]), set(ends.get(li, ()))
        d = shapely.distance(shapely.multilinestrings(F[by[li]]), P) / m; lim = np.array([30 if tuple(p) in last else 150 for p in D])
        for j in np.flatnonzero((d > lim) & (d < 2500)).tolist():
            best, came, heap, end, to = {}, {}, [], None, {int(x) for q in by[li] for x in (na[q], nb[q])}
            for q in sorted(tree.query(P[j], predicate='dwithin', distance=40 * m).tolist()):         # (from the track at the station)
                if k not in alike[q]: continue
                s_ = float(shapely.line_locate_point(F[q], P[j]) / M[q])
                for x, t in ((int(na[q]), s_), (int(nb[q]), ln[q] - s_)):
                    if t < best.get(x, 1e9): best[x] = t; came[x] = (q if t > 30 else None, None); heapq.heappush(heap, (t, x))
            while heap:
                e, x = heapq.heappop(heap)
                if e > best[x]: continue
                if x in to: end = x; break
                for q in g[x]:
                    if k not in alike[q]: continue
                    y = int(nb[q] if na[q] == x else na[q]); t = e + ln[q]
                    if t < 1.6 * d[j] + 300 and t < best.get(y, 1e9): best[y] = t; came[y] = (q, x); heapq.heappush(heap, (t, y))
            if end is None: left += 1; continue
            while end is not None:
                q, end = came[end]
                if q is not None and li not in ls[q]: ls[q].add(li); by[li].append(q)
            n += 1
    log(f'lines led back to a station of theirs: {n:,}; not: {left:,}')
    ls = [frozenset(s) for s in ls]; ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in ls])
    return merged(F, of, list(ks))

def mend(F, ls, like, log=print):
    """A line in several pieces, from a loose end of one to another: over track of its kind (like[line]) if that leads there, else
    straight across if they are less than GAP m apart."""
    F, ls = node(F, ls); M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; na, nb, N = _nodes(F); ls = [set(s) for s in ls]
    by, g, links, n = defaultdict(list), defaultdict(list), defaultdict(set), Counter()
    xy = np.zeros((N, 2)); xy[na] = shapely.get_coordinates(shapely.get_point(F, 0)); xy[nb] = shapely.get_coordinates(shapely.get_point(F, -1))
    for q, s in enumerate(ls):
        g[int(na[q])].append(q); g[int(nb[q])].append(q)
        for li in s: by[li].append(q)
    kinds = [{like[li] for li in s} for s in ls]
    for li, Q in by.items():
        up = {}
        def top(x):
            while up.setdefault(x, x) != x: up[x] = up[up[x]]; x = up[x]
            return x
        deg = Counter()
        for q in Q: up[top(int(na[q]))] = top(int(nb[q])); deg[int(na[q])] += 1; deg[int(nb[q])] += 1
        of = defaultdict(list)
        for q in Q: of[top(int(na[q]))].append(q)
        if len(of) < 2: continue
        part = {c: shapely.multilinestrings(F[v]) for c, v in of.items()}; m = float(M[Q[0]]); pair = []
        for x in deg:
            if deg[x] > 1: continue
            p = shapely.points(xy[x])
            for c, h in part.items():
                if c != top(x) and (d := float(shapely.distance(p, h)) / m) < 1500: pair.append((d, x, c))
        for d, x, c in sorted(pair):
            if top(x) == top(c): continue
            to = {int(y) for v, w in of.items() if top(v) == top(c) for q in w for y in (na[q], nb[q])}
            best, came, heap, end = {x: 0.0}, {}, [(0.0, x)], None
            while heap:
                e, y = heapq.heappop(heap)
                if e > best[y]: continue
                if y in to: end = y; break
                for q in g[y]:
                    if like[li] not in kinds[q]: continue
                    z = int(nb[q] if na[q] == y else na[q]); t = e + ln[q]
                    if t < 1.5 * d + 250 and t < best.get(z, 1e9): best[z] = t; came[z] = (q, y); heapq.heappush(heap, (t, z))
            if end is not None:
                while end != x: q, end = came[end]; ls[q].add(li)
                n['over track'] += 1
            elif d < GAP:
                p = shapely.get_coordinates(shapely.shortest_line(shapely.points(xy[x]), part[c])); p[0] = xy[x]; links[tuple(map(tuple, p))].add(li); n['across'] += 1
            else: continue
            up[top(x)] = top(c)
    log(f'gaps in a line closed: {n["over track"]:,} over other track, {n["across"]:,} straight across')
    F, ls = change(F, [frozenset(s) for s in ls], {}, {}, links); ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in ls])
    return merged(F, of, list(ks))

def slant(F, ls, log=print):
    """A line that changes over to the track beside it straight across (a rung of up to RUNG m) does so at an angle instead."""
    F, ls = node(F, ls)
    na, nb, N = _nodes(F); M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; at = defaultdict(list)
    short = [q for q in range(len(F)) if 12 < ln[q] < RUNG]; near = {int(x) for q in short for x in (na[q], nb[q])}
    for q, s in enumerate(ls):
        for n, e in ((int(na[q]), 0), (int(nb[q]), 1)):
            if n in near: at[n].append((q, e))
    def on(q, e, t): return shapely.get_coordinates(shapely.line_interpolate_point(F[q], (t if e == 0 else ln[q] - t) * M[q]))[0]
    unit = lambda v: v / (math.hypot(*v) or 1)
    out = lambda q, e: unit(on(q, e, min(60, ln[q])) - on(q, e, 0))                 # the way a part runs from its end
    cut, links, n = defaultdict(list), defaultdict(set), 0
    for q in short:
        a, b = int(na[q]), int(nb[q])
        if a == b: continue
        v = unit(on(q, 1, 0) - on(q, 0, 0)); go = defaultdict(set)
        for li in ls[q]:
            p = [[x for x in at[m] if x[0] != q and li in ls[x[0]]] for m in (a, b)]
            if not p[0] or not p[1] or len(p[0]) > 1 < len(p[1]): continue
            one = 0 if len(p[0]) == 1 else 1; y = p[one][0]; u = out(*y)              # (at a fork, from the way that leads straight on)
            x = max(p[1 - one], key=lambda w: float(-out(*w) @ u)); go[(y, x, one, len(p[1 - one]) > 1) if one == 0 else (x, y, one, len(p[0]) > 1)].add(li)
        for (x, y, one, fork), v_ in go.items():
            ux, uy = out(*x), out(*y); side = ln[q]
            if x[0] == y[0] or float(-ux @ uy) < 0.7 or abs(float(v @ uy)) > 0.75 or abs(float(v @ ux)) > 0.75: continue       # (a turn, or a slant already)
            long, e, far, near_ = (*y, x, 0) if (one == 1 if fork else ln[y[0]] >= ln[x[0]]) else (*x, y, 1)      # the change is drawn out along the longer one
            t = min(3.5 * side, 0.6 * ln[long])
            if t < side: continue
            for li in v_: cut[q].append((li, 0.0, float(ln[q]))); cut[long].append((li, 0.0, t) if e == 0 else (li, float(ln[long] - t), float(ln[long])))
            A, B = on(q, near_, 0), np.round(on(long, e, t), 12); links[(tuple(A), tuple(B))] |= v_; n += 1
    F, S = change(F, ls, cut, defaultdict(list), links)
    log(f'steps across to another track made slants: {n:,}')
    ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in S])
    return merged(F, of, list(ks))

def one_way(F, ls, look, dots, log=print):
    """Lines that look the same (look[line]) and take two ways past each other, such as through a station's points, take one:
    the one most of them take, if it stays within WAY m of the other and has none of their stations (dots: line -> points) on it.
    Then bits of a line that hang together with nothing else of it go."""
    F, ls = node(F, ls)
    M = metre(shapely.get_y(shapely.get_point(F, 0))); ln = shapely.length(F) / M; na, nb, N = _nodes(F); ls = [set(s) for s in ls]; moved = 0
    for _ in range(8):
        G = defaultdict(lambda: defaultdict(list)); n = 0
        for q, s in enumerate(ls):
            for k in {look[li] for li in s}: G[k][int(na[q])].append(q); G[k][int(nb[q])].append(q)
        for k, g in G.items():
            if k is None or not any(len(v) > 2 for v in g.values()): continue
            have = lambda q: sum(look[li] == k for li in ls[q])
            way_ = WAY if len(k) != 2 or isinstance(k[1], str) else YARD
            # the stretches between forks, each of one part or several
            todo, seen = [], set()
            for a, v in g.items():
                if len(v) < 3: continue
                for q in v:
                    if q in seen: continue
                    Q, x, d = [q], int(nb[q] if na[q] == a else na[q]), ln[q]
                    while len(g[x]) == 2 and d < 2500:
                        p = g[x][0] if g[x][1] == Q[-1] else g[x][1]
                        if p in Q: break
                        Q.append(p); d += ln[p]; x = int(nb[p] if na[p] == x else na[p])
                    seen.update(Q)
                    if d < 2500 and x != a and len(g[x]) > 2: todo.append((max(have(p) for p in Q), -d, a, x, Q))
            for _, d, a, b, Q in sorted(todo, key=lambda t: t[:4]):
                mine = {p: {li for li in ls[p] if look[li] == k} for p in Q}; top_ = max(map(len, mine.values()))
                if not all(mine.values()): continue
                most = 1.3 * -d + 60; best, came, heap, own = {a: 0.0}, {}, [(0.0, a)], set(Q)
                while heap:
                    d, x = heapq.heappop(heap)
                    if x == b or d > best[x]: break
                    for p in g[x]:
                        if p in own or not any(look[li] == k for li in ls[p]): continue
                        y = int(nb[p] if na[p] == x else na[p]); e = d + ln[p]
                        if e <= most and e < best.get(y, 1e9): best[y] = e; came[y] = (p, x); heapq.heappush(heap, (e, y))
                if b not in came: continue
                way, x = [], b
                while x != a: p, x = came[x]; way.append(p)
                if min(have(p) for p in way) < 0.3 * top_: continue
                f, t = shapely.multilinestrings(F[Q]), shapely.multilinestrings(F[way]); m = M[Q[0]]
                if shapely.hausdorff_distance(f, t) > way_ * m: continue
                all_ = set().union(*mine.values()); near = shapely.points([P for li in all_ for P in dots.get(li, ())] or [(9, 9)])
                df, dt = shapely.distance(f, near) / m, shapely.distance(t, near) / m
                if ((df < 15) & (dt > 15) | (df < 300) & (dt > df + 100)).any(): continue       # (a station on this way only)
                for p in Q: ls[p] -= mine[p]
                for p in way: ls[p] |= all_
                n += 1
        moved += n
        if not n: break
    # what hangs together, line by line
    at = defaultdict(list); total = defaultdict(float); up = {}
    for q, s in enumerate(ls):
        for li in s: at[(int(na[q]), li)].append(q); at[(int(nb[q]), li)].append(q); up[q, li] = (q, li); total[li] += ln[q]
    def top(x):
        while up[x] != x: up[x] = up[up[x]]; x = up[x]
        return x
    for (_, li), v in at.items():
        for q in v[1:]: up[top((q, li))] = top((v[0], li))
    size = defaultdict(float)
    for x in up: size[top(x)] += ln[x[0]]
    gone = [x for x in up if size[top(x)] < 1200 and size[top(x)] < 0.15 * total[x[1]] and
            not any(shapely.distance(F[x[0]], shapely.points(dots.get(x[1]) or [(9, 9)])) < 15 * M[x[0]])]
    for q, li in gone: ls[q].discard(li)
    log(f'second ways taken out: {moved:,}; loose bits: {len(gone):,}')
    k = np.array([bool(s) for s in ls]); ls = [frozenset(s) for s in ls if s]
    ks = {}; of = np.array([ks.setdefault(s, len(ks)) for s in ls])
    return merged(F[k], of, list(ks))

def sub(g, a, b):
    """The stretch of a line from a to b along it."""
    c = shapely.get_coordinates(g); s = np.r_[0, np.cumsum(np.hypot(*np.diff(c, axis=0).T))]
    k = (s > a) & (s < b); e = lambda t: c[0] if t <= 0 else c[-1] if t >= s[-1] * (1 - 1e-9) else np.round([np.interp(t, s, c[:, 0]), np.interp(t, s, c[:, 1])], 12)
    return shapely.linestrings(np.vstack([e(a), c[k], e(b)]))

# ---------------------------------------------------------------- ribbons
def ribbons(F, ls, strands, taper, log=print):
    n = len(F); M = metre(shapely.get_y(shapely.get_point(F, 0))); na, nb, N = _nodes(F)
    memo = {}
    def st(s):
        if s not in memo: memo[s] = strands(s)
        return memo[s]
    K = [st(s) for s in ls]; cnt = np.array([len(k) for k in K])
    # the way each part runs out of its ends (over 25 m) and where it is 120 m on
    ln = shapely.length(F)
    def along(end, d):
        t = np.minimum(d * M, ln * 0.9); return shapely.get_coordinates(shapely.line_interpolate_point(F, t if end == 0 else ln - t))
    p0 = [shapely.get_coordinates(shapely.get_point(F, 0)), shapely.get_coordinates(shapely.get_point(F, -1))]
    near = [along(0, 25) - p0[0], along(1, 25) - p0[1]]; far = [along(0, 120) - p0[0], along(1, 120) - p0[1]]
    near = [v / np.maximum(np.hypot(*v.T), 1e-15)[:, None] for v in near]
    at = defaultdict(list)
    for q in range(n): at[int(na[q])].append((q, 0)); at[int(nb[q])].append((q, 1))
    # parts that carry a strand on from one to the other, the straightest and those with most strands first
    J = []
    for v in at.values():
        if len(v) < 2 or not any(cnt[q] > 1 for q, _ in v): continue
        for i, (a, ea) in enumerate(v):
            for b, eb in v[i + 1:]:
                if a == b: continue
                c = len(K[a].keys() & K[b].keys())
                if c: J.append((c, -float(near[ea][a] @ near[eb][b]), a, ea, b, eb))
    # one direction for all of a ribbon: a union of parts that remembers which of them are turned
    par, flip = list(range(n)), [0] * n
    def find(x):
        r, f = x, 0
        while par[r] != r: f ^= flip[r]; r = par[r]
        while par[x] != r: nx, g = par[x], flip[x]; par[x], flip[x] = r, f; f ^= g; x = nx
        return r
    def turned(x): find(x); return flip[x] if par[x] != x else 0
    for c, d, a, ea, b, eb in sorted((j for j in J if j[1] > -0.2), key=lambda j: (-j[0], -j[1])):
        ra, rb = find(a), find(b)
        if ra == rb: continue
        rel = int(ea == eb)                               # head to tail they run the same way, head to head they don't
        fa, fb = turned(a), turned(b); par[rb] = ra; flip[rb] = fa ^ fb ^ rel
    size = defaultdict(float); dx = defaultdict(float)
    for q in range(n):
        r = find(q); v = (p0[1][q] - p0[0][q]) * (-1 if turned(q) else 1); dx[r] += float(v[0] - 0.3 * v[1])
    turn = np.array([turned(q) ^ int(dx[find(q)] < 0) for q in range(n)], bool)
    F = F.copy(); F[turn] = shapely.reverse(F[turn])
    flipend = lambda q, e: e ^ int(turn[q])               # (an end of the part as it was -> as it is now)
    # ribbons: parts with two strands or more in common, end to end
    rp = list(range(n))
    def root(x):
        while rp[x] != x: rp[x] = rp[rp[x]]; x = rp[x]
        return x
    for c, d, a, ea, b, eb in J:
        if c > 1 and cnt[a] > 1 and cnt[b] > 1: rp[root(a)] = root(b)
    # which of two strands leaves on the right, wherever they part
    vote, inrib = defaultdict(Counter), defaultdict(Counter)
    for q in np.flatnonzero(cnt > 1).tolist():
        r = root(q)
        for k in K[q]: inrib[r][k] += float(ln[q] / M[q])
        for e in (0, 1):
            d = near[e][q] * (1 if turn[q] ^ (e == 0) else -1)          # the ribbon's direction here, whichever end this is
            right = np.array([-d[1], d[0]])                # (y runs down the map)
            go = {}
            for b, eb in at[int((na, nb)[e][q])]:
                if b == q: continue
                f = far[eb][b] / M[b]; lat = float(f @ right)
                for k in K[b].keys() & K[q].keys(): go.setdefault(k, []).append((b, lat))
            ks = list(go)
            for i, x in enumerate(ks):
                for y in ks[i + 1:]:
                    if {b for b, _ in go[x]} == {b for b, _ in go[y]}: continue
                    dl = sum(t for _, t in go[x]) / len(go[x]) - sum(t for _, t in go[y]) / len(go[y])
                    if abs(dl) > 4: vote[r][(x, y) if x < y else (y, x)] += (1 if dl > 0 else -1) * (1 if x < y else -1)
    order = {}
    for r, have in inrib.items():
        vs = {k: v for k, v in vote[r].items() if v}; left = defaultdict(dict)
        for (x, y), v in vs.items(): left[x][y] = v; left[y][x] = -v          # > 0: x lies right of y
        o = sorted(have)
        for _ in range(6):                                 # each strand to where it crosses the fewest others
            moved = False
            for x in sorted(left, key=lambda k: -len(left[k])):
                i = o.index(x); rest = o[:i] + o[i + 1:]; w = [left[x].get(y, 0) for y in rest]
                # cost of place p: those before it that should be right of x, and those after it that should be left
                cost = np.r_[0, np.cumsum([-v for v in w])]; best = float(cost.min())
                if cost[i] > best + 1e-9:
                    p = min(np.flatnonzero(cost <= best + 1e-9).tolist(), key=lambda p: abs(p - i)); rest.insert(p, x); o = rest; moved = True
            if not moved: break
        order[r] = {k: i for i, k in enumerate(o)}
    # the places across each part
    memo2 = {}
    def places(q):
        r = root(q) if cnt[q] > 1 else -1; key = (r, ls[q])
        if key not in memo2:
            ks = sorted(K[q], key=order[r].get) if r >= 0 else list(K[q])
            if len(ks) == 1: memo2[key] = {ks[0]: (0.0, 1.0)}
            else:
                f = [THIN.get(k[0], 1.0) for k in ks]; f = [1.0] * len(f) if len(set(f)) == 1 and f[0] == 1 else f
                w = min(1.0, max(WIDE / sum(f), 0.3)); c = np.cumsum(f); u = c[-1] / 2
                memo2[key] = {k: (round(float((c[i] - f[i] / 2 - u) * w), 3), round(f[i] * w, 3)) for i, k in enumerate(ks)}
        return memo2[key]
    PL = [places(q) for q in range(n)]
    out, runs = [], eased(K, PL, cnt, ln / M, near, at, na, nb, turn) if taper else {}
    for q in range(n):
        g, m = F[q], float(M[q])
        for k, (o, w) in PL[q].items():
            r = runs.get((q, k))
            if not r: out.append((g, k, K[q][k], o, w, cnt[q], q)); continue
            for a, z, o, w in r: out.append((sub(g, a * m, z * m) if len(r) > 1 else g, k, K[q][k], o, w, cnt[q], q))
    log(f'ribbons: {int((cnt > 1).sum()):,} of {n:,} stretches have several strands, the most {int(cnt.max()) if n else 0}; {len(out):,} strands')
    return out, F, PL, runs

def eased(K, PL, cnt, ln, near, at, na, nb, turn):
    """Where a strand's place changes from one part to the next, it moves over within EASE m either side, mostly on the emptier
    part. -> {(part, strand): [(from, to, offset, width)]}, m along the turned part."""
    mate = {}                                             # (part, end, strand) -> the (part, end) the strand goes on to
    for v in at.values():
        if len(v) < 2: continue
        by = defaultdict(list)
        for q, e in v:
            for k in K[q]: by[k].append((q, e))
        for k, w in by.items():
            if len(w) < 2: continue
            c = sorted((float(near[ea][a] @ near[eb][b]), a, ea, b, eb) for i, (a, ea) in enumerate(w) for b, eb in w[i + 1:] if a != b)
            for d, a, ea, b, eb in c:
                if d > -0.3: break
                if (a, ea, k) in mate or (b, eb, k) in mate: continue
                mate[a, ea, k] = (b, eb); mate[b, eb, k] = (a, ea)
    seen, runs = set(), {}
    for q0 in range(len(K)):
        for k in K[q0]:
            if (q0, k) in seen: continue
            q, e, been = q0, 0, {q0}                      # back to where the strand starts (or round the loop)
            while (q, e, k) in mate:
                b, eb = mate[q, e, k]
                if b in been: break
                been.add(b); q, e = b, 1 - eb
            way, e = [], 1 - e
            while True:                                   # e: the end (of the part as it was) by which the strand leaves it
                way.append((q, e)); seen.add((q, k))
                if (q, e, k) not in mate: break
                b, eb = mate[q, e, k]
                if (b, k) in seen: break
                q, e = b, 1 - eb
            if len(way) < 2: continue
            fwd = [(e == 1) ^ bool(turn[q]) for q, e in way]                       # along the turned part's own direction?
            o = np.array([PL[q][k][0] * (1 if f else -1) for (q, _), f in zip(way, fwd)]); w = np.array([PL[q][k][1] for q, _ in way])
            if np.ptp(o) < 0.05 and np.ptp(w) < 0.05: continue
            l = np.array([ln[q] for q, _ in way]); x = np.r_[0, np.cumsum(l)]; h = np.array([float(cnt[q]) ** 0.5 for q, _ in way])
            H, O, W = (np.r_[0, np.cumsum(l * h * v)] for v in (1.0, o, w))
            for i, (q, _) in enumerate(way):
                lo, hi = np.searchsorted(x, [x[i] - EASE, x[i + 1] + EASE]); lo = max(lo - 1, 0); hi = min(hi, len(o))
                if np.ptp(o[lo:hi]) < 0.05 and np.ptp(w[lo:hi]) < 0.05: continue
                # only the ends within EASE of another place need cutting up
                m = max(1, int(l[i] / 35)) if l[i] < 2 * EASE + 70 else 0
                t = np.linspace(0, l[i], m + 1) if m else np.r_[np.linspace(0, EASE, 6), np.linspace(l[i] - EASE, l[i], 6)]
                c = np.round((t[1:] + t[:-1]) / 2 + x[i], 3); a, z = np.maximum(c - EASE, 0), np.minimum(c + EASE, x[-1])
                v = lambda S: np.interp(z, x, S) - np.interp(a, x, S)
                n_ = np.maximum(v(H), 1e-9); oo, ww = v(O) / n_, v(W) / n_
                r = []
                for y0, y1, p, u in zip(t[:-1].tolist(), t[1:].tolist(), oo.tolist(), ww.tolist()):
                    p, u = round(round(p * 10) / 10, 2), round(round(u * 20) / 20, 2)
                    if r and r[-1][2:] == (p, u): r[-1] = (r[-1][0], y1, p, u)
                    else: r.append((y0, y1, p, u))
                if not fwd[i]: r = [(float(l[i]) - b_, float(l[i]) - a_, -p, u) for a_, b_, p, u in reversed(r)]
                runs[q, k] = r
    return runs
