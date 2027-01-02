"""Lines that look the same drawn on one track (a step of tools/make_tiles.py).

make_tiles.py's "ends" stage leaves every line one track of its route. Two lines on the same corridor can still hold
different tracks of it: the northbound one of one relation, the southbound one of the next, an express on the middle
tracks and its local outside. Here a line moves onto the track of a more important line (RANK) beside it, within NEAR
metres and parallel, if the two look the same (kind and colour) or its own OSM track includes that one. A second run
(mix) then does the same for lines that look different but run together for a while: tools/ribbons.py draws those side by
side. Where a line leaves the shared track, a slanted link joins the two.

    one_track(seg, L, tour, log, mix, look) -> [(frozenset of lines, coords array)]
      seg   list of (way's coords, its node refs, lines on each segment: one frozenset or a list of them,
            frozenset of the lines whose OSM track the way is)
      L     the lines of full.json; tour: the tourist lines; look(line): what it is taken for (kind and colour)
"""
import gc, math, multiprocessing as mp
from collections import defaultdict
import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

# NEAR, WIDE m: tracks this close are one corridor; short bits between shared stretches may bulge to WIDE. SHORT, BRIEF m: a bit of
# own track shorter than SHORT between shared stretches goes; sharing for less than BRIEF is undone. First for the lines
# that look the same, then (mix) for a corridor's different lines
ALIKE, MIXED = (30, 60, 400, 200), (38, 85, 800, 700)
NEAR, WIDE, SHORT, BRIEF = ALIKE
PIECE = 250              # m: long segments are cut to this, so that a line leaves the shared track about where it does
KINDS = 'hrsmlft'
CELL = 2.0               # degrees: the unit of work of the neighbour search

def _uniq(v):           # (np.unique without an inverse hashes, which is slow on big arrays)
    v = np.sort(v); return v[np.r_[True, v[1:] != v[:-1]]] if len(v) else v

def _near(job):
    """Pairs (a, b) of pieces: the middle of a lies beside b -> a, b, distance, |cos| of the angle between them."""
    own, halo = job
    c = math.cos(math.radians(float(_P[own, 1].mean())))
    k = np.array([111320 * c, 110540])
    A, B = _P[halo] * k, _Q[halo] * k
    v = B - A; ln = np.maximum(np.hypot(*v.T), 1e-6); u = v / ln[:, None]
    mid = (_P[own] + _Q[own]) / 2 * k
    a, b = shapely.STRtree(shapely.linestrings(np.stack([A, B], 1))).query(shapely.points(mid), predicate='dwithin', distance=WIDE)
    w = _Q[own] * k - _P[own] * k; w /= np.maximum(np.hypot(*w.T), 1e-6)[:, None]
    cos = np.abs((w[a] * u[b]).sum(1)); r = mid[a] - A[b]; t = (r * u[b]).sum(1)
    d = np.abs(r[:, 0] * u[b][:, 1] - r[:, 1] * u[b][:, 0])
    ok = (cos > 0.5) & (t >= -2) & (t <= ln[b] + 2) & (own[a] != halo[b])
    return own[a[ok]].astype(np.int32), halo[b[ok]].astype(np.int32), d[ok].astype(np.float32), cos[ok].astype(np.float32)

def _cells(P, Q):
    m = (P + Q) / 2; key = lambda p: np.floor(p[:, 0] / CELL).astype(np.int64) * 1000 + np.floor(p[:, 1] / CELL).astype(np.int64)
    k = key(m); pad = np.column_stack([0.0045 / np.maximum(np.cos(np.radians(m[:, 1])), 0.05), np.full(len(m), 0.0045)])
    ks, ix = [k], [np.arange(len(m))]
    for sx, sy in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        q = key(m + pad * (sx, sy)); j = np.flatnonzero(q != k); ks.append(q[j]); ix.append(j)
    kh, ih = np.concatenate(ks), np.concatenate(ix); u = np.unique(np.column_stack([kh, ih]), axis=0); kh, ih = u.T
    o = np.argsort(k, kind='stable'); cells, at = np.unique(k[o], return_index=True)
    lo, hi = np.searchsorted(kh, cells), np.searchsorted(kh, cells, 'right')
    return sorted(((w, ih[a:b]) for w, a, b in zip(np.split(o, at[1:]), lo.tolist(), hi.tolist())), key=lambda j: -len(j[0]))

def _comp(items, nodes_a, nodes_b, tag, n):
    """Components of the items, joined where two with the same tag meet at a node -> label per item."""
    key = np.unique(np.concatenate([nodes_a, nodes_b]) * n + np.concatenate([tag, tag]), return_inverse=True)[1]
    m = len(items); k = int(key.max()) + 1 if m else 0
    return connected_components(coo_matrix((np.ones(2 * m, np.int8), (np.r_[np.arange(m), np.arange(m)], m + key)), shape=(m + k, m + k)), directed=False)[1][:m], key

def _decide(x, y, s_, ie, il, irank, ilook, na, nb, nl, I):
    """Which items move to another track, and each one's best item to move to."""
    xs, ys = x[s_], y[s_]
    # best first: an item follows the best-ranked one it may move to that stays, unless that is on its own piece
    o = np.lexsort((ie[ys] != ie[xs], irank[ys], xs)); xs, ys = xs[o], ys[o]
    state = np.ones(I, np.int8); state[xs] = 0                      # 1 stays, 2 moves to a better item beside it
    while (state == 0).any():
        un = (state[xs] == 0) & (state[ys] != 2); xs, ys = xs[un], ys[un]
        state[state == 0] = -1; f = np.r_[True, xs[1:] != xs[:-1]] if len(xs) else np.zeros(0, bool); X_, Y_ = xs[f], ys[f]
        new = np.where(state[Y_] == 1, np.where(ie[X_] == ie[Y_], 1, 2), 0); state[X_] = new
        state[state == -1] = 1
    xs, ys = x[s_], y[s_]
    def targets():
        """Each moving item's best-ranked staying neighbour (strictly beside it, else in the wide sense); -1 none."""
        best = np.full(I, -1, np.int32)
        for X_, Y_ in ((x, y), (xs, ys)):
            g = (state[X_] == 2) & (state[Y_] == 1); X_, Y_ = X_[g], Y_[g]
            o = np.lexsort((ie[Y_] != ie[X_], irank[Y_], X_)); X_, Y_ = X_[o], Y_[o]
            f = np.r_[True, X_[1:] != X_[:-1]] if len(X_) else np.zeros(0, bool); best[X_[f]] = Y_[f]
        return best
    def runs(sel):
        """Items sel, joined along the line -> total length of each one's run, whether the run meets an item outside sel."""
        it = np.flatnonzero(sel); lab, _ = _comp(it, na[ie[it]], nb[ie[it]], ilook[it], nl)
        tot = np.bincount(lab, il[it])
        out = np.flatnonzero(~sel); K = _uniq(np.r_[na[ie[out]], nb[ie[out]]] * nl + np.r_[ilook[out], ilook[out]].astype(np.int64))
        t = np.isin(na[ie[it]] * nl + ilook[it], K) | np.isin(nb[ie[it]] * nl + ilook[it], K)
        return it, lab, tot[lab], np.bincount(lab, t)[lab]
    # short bits of own track between shared stretches go too
    best = targets(); moved = (state == 2) & (best >= 0) & (ie[best] != ie)
    it, lab, tot, touch = runs(~moved)
    wide = np.zeros(I, bool); g = state[y] == 1; wide[x[g]] = True
    allw = np.bincount(lab, ~wide[it]) == 0
    close = it[(tot < SHORT) & (touch >= 2) & allw[lab]]; state[close] = 2
    best = targets(); state[(state == 2) & (best < 0)] = 1; best = targets()
    moved = (state == 2) & (best >= 0) & (ie[best] != ie)
    # and sharing for a moment (two lines that cross at a flat angle) is none
    it, lab, tot, touch = runs(moved); back = it[(tot < BRIEF) & (touch > 0)]
    moved[back] = False
    return moved, best

def one_track(seg, L, tour=frozenset(), log=print, mix=False, look=None):
    global _P, _Q, NEAR, WIDE, SHORT, BRIEF
    NEAR, WIDE, SHORT, BRIEF = MIXED if mix else ALIKE
    # the pieces: segments cut to PIECE, each with its way, place in it and set of lines
    sets, sid = [], {}
    def set_id(s):
        if s not in sid: sid[s] = len(sets); sets.append(s)
        return sid[s]
    n = np.array([len(s[0]) for s in seg]); off = np.cumsum(n) - n
    X = np.concatenate([s[0] for s in seg]); R = np.concatenate([s[1] for s in seg])
    R = np.unique(R, return_inverse=True)[1].astype(np.int64)
    way = np.repeat(np.arange(len(seg)), n - 1)
    i = np.ones(len(X), bool); i[off + n - 1] = False; i = np.flatnonzero(i)
    st = np.concatenate([np.full(len(s[0]) - 1, set_id(s[2])) if isinstance(s[2], frozenset) else np.array([set_id(x) for x in s[2]]) for s in seg])
    P, Q, na, nb = X[i], X[i + 1], R[i], R[i + 1]
    c = np.cos(np.radians(P[:, 1])); ln = np.hypot((Q - P)[:, 0] * 111320 * c, (Q - P)[:, 1] * 110540)
    m = np.maximum(np.ceil(ln / PIECE), 1).astype(np.int64); j = np.repeat(np.arange(len(P)), m)
    t = np.arange(m.sum()) - np.repeat(np.cumsum(m) - m, m); first, last = t == 0, t == m[j] - 1
    nn = int(R.max()) + 1; mid = nn + np.arange(len(j))           # (the node after each piece that is not its segment's last)
    d = Q[j] - P[j]; P, Q = P[j] + d * (t / m[j])[:, None], np.where(last[:, None], Q[j], P[j] + d * ((t + 1) / m[j])[:, None])
    na, nb = np.where(first, na[j], np.r_[0, mid[:-1]]), np.where(last, nb[j], mid)
    way, st, ln = way[j], st[j], (ln / m)[j]
    del X, R, i, j, t, d
    E = len(P); _P, _Q = P, Q

    # items: the lines on a piece that look the same; the best of them gives its rank
    order = sorted({li for s in sets for li in s}, key=lambda li: (li in tour, KINDS.index(L[li][0]), -(L[li][9] or 0), li))
    rank = {li: r for r, li in enumerate(order)}
    looks, lk = {}, look or (lambda li: (L[li][0], (L[li][4] or '').upper()))
    subs, subid, per = [], {}, []                                   # a set of lines -> its items: (subset, look, rank)
    for s in sets:
        g = defaultdict(list)
        for li in s: g[lk(li)].append(li)
        row = []
        for k, ls in g.items():
            f = frozenset(ls)
            if f not in subid: subid[f] = len(subs); subs.append(f)
            row.append((subid[f], looks.setdefault(k, len(looks)), min(rank[x] for x in ls)))
        per.append(row)
    cnt = np.array([len(r) for r in per]); tab = np.array([x for r in per for x in r], np.int64).reshape(-1, 3); to = np.cumsum(cnt) - cnt
    k = cnt[st]; io = np.cumsum(k) - k; I = int(k.sum())           # item io[e] .. io[e] + k[e]
    ie = np.repeat(np.arange(E), k); ti = np.repeat(to[st], k) + np.arange(I) - io[ie]
    isub, ilook, irank = (v.astype(np.int32) for v in tab[ti].T); ie = ie.astype(np.int32); del ti
    log(f'one track: {E:,} pieces, {I:,} items, {len(order):,} lines')

    # neighbours
    gc.collect(); gc.freeze()
    with mp.get_context('fork').Pool(mp.cpu_count()) as pool: res = list(pool.imap_unordered(_near, _cells(P, Q), chunksize=1))
    a, b, dist, cos = (np.concatenate(x) for x in zip(*res)); del res
    o = np.lexsort((b, a)); a, b, dist, cos = a[o], b[o], dist[o], cos[o]
    strict = (dist <= NEAR) & (cos > 0.9)
    # pairs of items (x may move to y): on neighbouring pieces, or on the same one (where it stays)
    def expand(a, b):
        ka, kb = k[a], k[b]; r = np.repeat(np.arange(len(a)), ka * kb); q = np.arange(len(r)) - np.repeat(np.cumsum(ka * kb) - ka * kb, ka * kb)
        return (io[a][r] + q // kb[r]).astype(np.int32), (io[b][r] + q % kb[r]).astype(np.int32), r
    e2 = np.flatnonzero(k > 1)
    x1, y1, r1 = expand(a, b); x2, y2, _ = expand(e2, e2)
    x = np.r_[x1, x2]; y = np.r_[y1, y2]; s_ = np.r_[strict[r1], np.ones(len(x2), bool)]
    ok = irank[y] < irank[x]; x, y, s_ = x[ok], y[ok], s_[ok]
    member = s_ | (ie[x] == ie[y]) if mix else (ilook[x] == ilook[y]) | (ie[x] == ie[y])
    q = np.flatnonzero(~member); key = isub[x[q]].astype(np.int64) * len(seg) + way[ie[y[q]]]; uk, inv = np.unique(key, return_inverse=True)
    good = np.fromiter((subs[int(v) // len(seg)] <= seg[int(v) % len(seg)][3] for v in uk), bool, len(uk)); member[q] = good[inv]
    del a, b, dist, cos, x1, y1, r1, x2, y2, q, key, inv
    keep = member | s_; x, y, s_, member = x[keep], y[keep], s_[keep], member[keep]; del keep
    log(f'one track: {len(x):,} pairs of neighbours')
    il = ln[ie]; ALL = (x, y, s_); nl = len(looks)
    for turn in range(3):
        x, y, s_ = (v[member] for v in ALL)
        moved, best = _decide(x, y, s_, ie, il, irank, ilook, na, nb, nl, I)
        mv = np.flatnonzero(moved); tr = irank[best]                # the rank they moved to
        hx, hy = _beside(P, Q, ie[mv], mv, tr, ie, irank, moved)    # the pieces of that track beside them
        if turn == 2: break
        # a line now on a track it does not look like (its own OSM track includes that one) takes its likes there too
        log(f'one track: {il[moved].sum() / 1e3:,.0f} km moved in turn {turn + 1}')
        K = _uniq(hx * nl + ilook[hy]); more = ~member & ALL[2] & ~moved[ALL[0]]; more[more] = np.isin(ie[ALL[1][more]].astype(np.int64) * nl + ilook[ALL[0][more]], K)
        if not more.any(): break
        member |= more
    log(f'one track: {il[moved].sum() / 1e3:,.0f} km of lines moved to the track beside')
    del ALL, member

    # the lines of each piece now: its own that stay, and those that moved onto it
    add = defaultdict(set)
    for e, s in set(zip(ie[best[mv]].tolist(), isub[mv].tolist())): add[e].update(subs[s])
    # (and every piece of that track whose middle lies beside a moved one)
    for e, s in set(zip(hx.tolist(), isub[hy].tolist())): add[e].update(subs[s])
    gone = defaultdict(set)
    for e, s in set(zip(ie[mv].tolist(), isub[mv].tolist())): gone[e].update(subs[s])

    # links where a line changes track: from its own track's last node, or one shared track, to the (next) shared one
    links = _links(P, Q, na, nb, ie, isub, subs, moved, mv, tr, io, k, irank, order, add, gone, sets, st)
    out = []
    o = np.flatnonzero(np.r_[True, way[1:] != way[:-1]]); ends = np.r_[o[1:], E]
    chg = np.zeros(E, bool)
    for e in set(add) | set(gone): chg[e] = True
    anyc = np.add.reduceat(chg, o) > 0
    for a, b, ch in zip(o.tolist(), ends.tolist(), anyc.tolist()):
        cur = st[a:b].tolist()
        if ch: cur = [set_id((sets[s] - gone[e] if e in gone else sets[s]) | (add[e] if e in add else frozenset())) if chg[e] else s for e, s in zip(range(a, b), cur)]
        j0 = 0
        for j in range(1, b - a + 1):
            if j == b - a or cur[j] != cur[j0]:
                if sets[cur[j0]]: out.append((sets[cur[j0]], np.concatenate([P[a + j0:a + j], Q[a + j - 1:a + j]])))
                j0 = j
    log(f'one track: {len(links):,} links')
    out += links
    # what the moves left in two: joined where the pieces come nearest
    global _O
    on = {li for v in add.values() for li in v}; by = defaultdict(list)
    for q, (ls, _) in enumerate(out):
        for li in ls & on if len(ls) < len(on) else on & ls: by[li].append(q)
    _O = out
    todo = sorted(by.items(), key=lambda v: -len(v[1]))
    gc.collect(); gc.freeze()
    with mp.get_context('fork').Pool(mp.cpu_count()) as pool: res = pool.map(_mend, todo, chunksize=4)
    fix = defaultdict(set); far = 0
    for (li, _), (got, left) in zip(todo, res):
        far += left
        for a, b in got: fix[(a, b)].add(li)
    log(f'one track: {len(fix):,} gaps closed, {far:,} wider than {GAP} m')
    return out + [(frozenset(v), np.array(q)) for q, v in fix.items()]

GAP = 150
def _mend(job):
    """Straight links that join the pieces of a line (up to GAP m) -> [(point, point)], gaps left."""
    li, qs = job
    E = np.concatenate([np.stack([_O[q][1][:-1], _O[q][1][1:]], 1) for q in qs])
    c = np.array([111320 * math.cos(math.radians(float(E[:, 0, 1].mean()))), 110540])
    u, inv = np.unique(E.reshape(-1, 2).round(7), axis=0, return_inverse=True); inv = inv.reshape(-1, 2); U = u * c
    eq = lambda a, b, n: connected_components(coo_matrix((np.ones(len(a), np.int8), (a, b)), shape=(n, n)), directed=False)
    n, lab = eq(inv[:, 0], inv[:, 1], len(u))
    if n < 2: return [], 0
    T = shapely.linestrings(E * c); tree = shapely.STRtree(T); el = lab[inv[:, 0]]
    a, b = tree.query(shapely.points(U), predicate='dwithin', distance=GAP); k = lab[a] != el[b]; a, b = a[k], b[k]
    d = shapely.distance(shapely.points(U[a]), T[b]); o = np.argsort(d); par = list(range(n)); got = []
    def f(x):
        while par[x] != x: par[x] = par[par[x]]; x = par[x]
        return x
    for i in o.tolist():
        p, q = f(int(lab[a[i]])), f(int(el[b[i]]))
        if p == q: continue
        par[p] = q; n -= 1
        if d[i] > 1:
            z = shapely.get_coordinates(shapely.line_interpolate_point(T[b[i]], shapely.line_locate_point(T[b[i]], shapely.points(U[a[i]]))))[0] / c
            got.append((tuple(u[a[i]].tolist()), (round(float(z[0]), 7), round(float(z[1]), 7))))
    return got, n - 1

def _beside(P, Q, me, mv, tr, ie, irank, moved):
    """Pieces whose middle lies beside a moved item's piece and that carry, as their own, the line it moved to
    -> (piece, moved item)."""
    global _B
    if not len(mv): return np.zeros(0, np.int64), np.zeros(0, np.int64)
    own = np.flatnonzero(~moved); tl = np.zeros(int(irank.max()) + 1, bool); tl[tr[mv]] = True; own = own[tl[irank[own]]]      # the lines moved to
    top = int(irank.max()) + 1; K = _uniq(ie[own].astype(np.int64) * top + irank[own]); pc = _uniq(ie[own]).astype(np.int64)
    bm = np.floor(P[me, 1]).astype(np.int64); bo = np.floor(P[pc, 1]).astype(np.int64)
    o, oo = np.argsort(bm, kind='stable'), np.argsort(bo, kind='stable'); pc, bo = pc[oo], bo[oo]
    zs, at = np.unique(bm[o], return_index=True); parts = np.split(o, at[1:])
    _B = me, mv, tr, top, K
    jobs = [(z, i, pc[np.searchsorted(bo, z - 1):np.searchsorted(bo, z + 1, 'right')]) for z, i in zip(zs.tolist(), parts)]
    gc.collect(); gc.freeze()
    with mp.get_context('fork').Pool(mp.cpu_count()) as pool: res = pool.map(_beside1, sorted(jobs, key=lambda j: -len(j[1])), chunksize=1)
    return np.concatenate([r[0] for r in res]), np.concatenate([r[1] for r in res])
def _beside1(job):
    z, i, j = job; me, mv, tr, top, K = _B
    if not len(j): return np.zeros(0, np.int64), np.zeros(0, np.int64)
    kk = np.array([111320 * math.cos(math.radians(z + .5)), 110540]); A = _P[me[i]] * kk; v = _Q[me[i]] * kk - A
    mid = (_P[j] + _Q[j]) / 2 * kk
    f, m = shapely.STRtree(shapely.linestrings(np.stack([A, A + v], 1))).query(shapely.points(mid), predicate='dwithin', distance=WIDE)
    t = ((mid[f] - A[m]) * v[m]).sum(1) / np.maximum((v[m] ** 2).sum(1), 1e-6)
    ok = (t > -0.02) & (t < 1.02); hx, hy = j[f[ok]], mv[i[m[ok]]]
    q = hx * top + tr[hy]; at = np.searchsorted(K, q); ok = K[np.minimum(at, len(K) - 1)] == q       # does the piece carry that line as its own?
    return hx[ok], hy[ok]

def _links(P, Q, na, nb, ie, isub, subs, moved, mv, tr, io, k, irank, order, add, gone, sets, st):
    at = defaultdict(list)                                          # (node, line) -> [(rank moved to, piece, at its start)]
    for m, e, s, t in zip(mv.tolist(), ie[mv].tolist(), isub[mv].tolist(), tr[mv].tolist()):
        for li in subs[s]: at[(int(na[e]), li)].append((t, e, True)); at[(int(nb[e]), li)].append((t, e, False))
    nodes = np.unique(np.array([n for n, _ in at] or [0])); stay = set()
    for ends in (na, nb):
        for e in np.flatnonzero(np.isin(ends, nodes)).tolist():
            n = int(ends[e])
            for li in sets[st[e]] - gone.get(e, frozenset()): 
                if (n, li) in at: stay.add((n, li))
    want = []                                                       # (node point, unit vector in, rank) and what to join
    for (n, li), v in at.items():
        ts = {}
        for t, e, s in v: ts.setdefault(t, (e, s))
        own = (n, li) in stay
        if len(ts) + own < 2: continue
        want.append((n, li, own, ts))
    if not want: return []
    qs = {}                                                         # (node, rank) -> question
    for n, li, own, ts in want:
        for t, (e, s) in ts.items(): qs.setdefault((n, t), (e, s))
    ks = list(qs); e = np.array([qs[q][0] for q in ks]); s = np.array([qs[q][1] for q in ks]); T = np.array([t for _, t in ks])
    N = np.where(s[:, None], P[e], Q[e]); M = np.where(s[:, None], Q[e], P[e])
    own = np.flatnonzero(~moved); own = own[np.isin(irank[own], np.unique(T))]
    u, inv = np.unique(ie[own], return_inverse=True)
    out = {}
    w = 2
    b = np.floor(N[:, 1] / w).astype(np.int64); bu = np.floor(P[u, 1] / w).astype(np.int64)
    for z in np.unique(b).tolist():
        i = np.flatnonzero(b == z); sel = np.flatnonzero(np.abs(bu[inv] - z) <= 1)
        if not len(sel): continue
        kk = np.array([111320 * math.cos(math.radians(w * z + w / 2)), 110540]); pc = ie[own[sel]]; rk = irank[own[sel]]
        g = shapely.linestrings(np.stack([P[pc] * kk, Q[pc] * kk], 1)); tree = shapely.STRtree(g)
        def nearest(pts, lim):
            a, m = tree.query(shapely.points(pts), predicate='dwithin', distance=lim); ok = rk[m] == T[i[a]]; a, m = a[ok], m[ok]
            d = shapely.distance(g[m], shapely.points(pts[a])); o = np.lexsort((d, a)); a, m, d = a[o], m[o], d[o]
            f = np.r_[True, a[1:] != a[:-1]] if len(a) else np.zeros(0, bool); a, m, d = a[f], m[f], d[f]
            pr = shapely.line_interpolate_point(g[m], shapely.line_locate_point(g[m], shapely.points(pts[a])))
            r = np.full((len(pts), 2), np.nan); r[a] = shapely.get_coordinates(pr); D = np.full(len(pts), np.inf); D[a] = d
            return r, D
        p0 = N[i] * kk; r0, d0 = nearest(p0, 2 * WIDE)
        v = M[i] * kk - p0; v /= np.maximum(np.hypot(*v.T), 1e-6)[:, None]
        r1, d1 = nearest(p0 + v * np.minimum(6 * np.where(np.isfinite(d0), d0, 0), 150)[:, None], WIDE)
        use = d1 <= d0 + 15
        for a, q in enumerate(i.tolist()):
            if np.isfinite(d0[a]): out[ks[q]] = ((r1[a] if use[a] else r0[a]) / kk, d0[a], r0[a] / kk)
    res = defaultdict(set)
    pt = lambda p: (round(float(p[0]), 7), round(float(p[1]), 7))
    for n, li, own, ts in want:
        got = [(t, out[(n, t)]) for t in sorted(ts) if (n, t) in out]
        e, s = next(iter(ts.values())); here = pt(P[e] if s else Q[e])
        if own:
            for t, (p, d, _) in got:
                if d > 0.5: res[(here, pt(p))].add(li)
        elif len(got) > 1:
            base = got[0][1]
            for t, (p, d, r) in got[1:]:
                if math.hypot((r[0] - base[2][0]) * 111320 * math.cos(math.radians(r[1])), (r[1] - base[2][1]) * 110540) > 1: res[(pt(base[0]), pt(p))].add(li)
    return [(frozenset(v), np.array(q)) for q, v in res.items() if q[0] != q[1]]
