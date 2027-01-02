"""Which lines are drawn as one where they run on the same track (a step of tools/make_tiles.py).

Trains that share their track are one line on the map, and a tap on it lists them. Rail (high-speed, intercity, suburban) and
trams are drawn so; metros, light rail and suburban networks with tracks of their own (the S-Bahn of Berlin or Hamburg, the
S-tog, the Yamanote Line) keep a strand for each colour, as on their maps. Trains beside each other on tracks that have nothing
to do with one another (the Shinkansen and JR's other trains in Tokyo) stay apart.

    systems(seg, L, CT) -> Systems:  of(ls) -> {strand key: lines} of a stretch · look(li) what one_track.py takes as alike
    colours(...)        -> each line's colour on the map: its own, or its network's if it is mostly drawn with others
"""
import math, re
from collections import Counter, defaultdict
import numpy as np

KM, PART = 1.0, 0.05     # two lines are of one system if they share this much track, in km and of the shorter one's length
ORDER = 'hrsmltf'
# networks on a city's metro map, in colours of their own: as a metro
METRO = re.compile(r'London Overground|Elizabeth line', re.I)           # (and the RER in Paris)
MERGED = 1               # key[0] of a strand of rail lines drawn as one

class Systems:
    def __init__(self, seg, L, CT, hue, known=None):
        self.L, self.hue = L, hue
        own, sh = known or (Counter(), Counter())
        for c, _, ls, orig in seg if not known else ():
            v = sorted(i for i in orig if L[i][0] in 'hrs')
            if not v: continue
            c = np.asarray(c); km = float(np.hypot(np.diff(c[:, 0]) * math.cos(math.radians(c[0, 1])), np.diff(c[:, 1])).sum()) * 111.2
            for n, a in enumerate(v):
                own[a] += km
                for b in v[n + 1:]: sh[a, b] += km
        metro = {i for i, l in enumerate(L) if l[0] == 's' and (METRO.search(l[13] or '') or CT[l[12]][0] == 'FR' and l[3] in list('ABCDE') and ('RATP' in l[13] or 'SNCF' in l[13]))}
        up = {i: i for i, l in enumerate(L) if l[0] in 'rs' and i not in metro}
        def top(x):
            while up[x] != x: up[x] = up[up[x]]; x = up[x]
            return x
        pairs = [(a, b) for (a, b), k in sorted(sh.items()) if k >= max(KM, PART * min(own[a], own[b]))]
        for a, b in pairs:
            if a in up and b in up: x, y = sorted((top(a), top(b))); up[y] = x
        self.sys = {i: top(i) for i in up}
        size, kinds = Counter(self.sys.values()), defaultdict(set)
        for i, s in self.sys.items(): kinds[s].add(L[i][0])
        # high-speed lines are of every system they share track with; in Japan only together with the very lines on it (the
        # Shinkansen to Yamagata and Akita run on old lines at their far end, but not in Tokyo)
        self.fast, self.local = defaultdict(set), defaultdict(set)
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                if L[x][0] != 'h' or y not in up: continue
                if CT[L[x][12]][0] == 'JP': self.local[x].add(y)
                else: self.fast[x].add(self.sys[y]); kinds[self.sys[y]].add('h')
        self.apart = {s for s in size if kinds[s] == {'s'}}          # suburban networks with their own tracks
        for i in metro: self.sys[i] = -1 - i; self.apart.add(-1 - i)
        # the others of one network are one system, whichever of its tracks they use
        first = {}
        for i, x in sorted(self.sys.items()):
            if x in self.apart or not L[i][13] and not L[i][14]: continue
            t = first.setdefault((L[i][14] or L[i][13], L[i][12]), x); u, v = sorted((top(t), top(x)))
            if u != v: up[v] = u
        self.sys = {i: x if x in self.apart else top(x) for i, x in self.sys.items()}
        self.fast = {i: {top(x) for x in v} for i, v in self.fast.items()}
        self.memo = {}

    def of(self, ls):
        """The strands of a stretch: key -> its lines. A key is (place of its kind, system or colour)."""
        ls = frozenset(ls)
        if ls in self.memo: return self.memo[ls]
        L, d, h = self.L, defaultdict(set), []
        for i in ls:
            k = L[i][0]
            if k == 'h': h.append(i)
            elif k in 'rs': d[(2, self.hue[i]) if self.sys[i] in self.apart else (MERGED, self.sys[i])].add(i)
            elif k in 'tf': d[(ORDER.index(k), '')].add(i)
            else: d[(ORDER.index(k), self.hue[i])].add(i)
        rail = {k[1]: k for k in d if k[0] == MERGED}
        for i in h:
            to = next((s for s in sorted(rail) if s in self.fast.get(i, ())), None)
            if to is None: to = next((s for s in sorted(rail) if any(x in self.local[i] for x in d[rail[s]] if L[x][0] != 'h')), None)
            d[(0, '') if to is None else rail[to]].add(i)
        self.memo[ls] = r = {k: frozenset(v) for k, v in d.items()}
        return r

    def look(self, i):
        """What is taken for the same train when tracks side by side are made one."""
        k = self.L[i][0]
        if k in 'tf': return (k,)
        if k == 'h': return ('r', min(self.fast[i])) if self.fast.get(i) else ('h',)
        if k in 'rs' and self.sys[i] not in self.apart: return ('r', self.sys[i])
        return (k, (self.L[i][4] or '').upper())

def colours(ls_km, sys_, L, net, named, log=print):
    """Each line's colour on the map. ls_km: [(lines, km)] of the stretches; net[li]: its network; named: network -> colour."""
    hue = sys_.hue; km, mixed = Counter(), Counter()
    for ls, k in ls_km:
        for key, v in sys_.of(ls).items():
            several = key[0] in (0, MERGED, 5) and len({hue[i] for i in v}) > 1
            for i in v:
                km[i] += k
                if several: mixed[i] += k
    group = lambda i: (net[i], L[i][5] if L[i][0] not in 'hr' else -1, 't' if L[i][0] in 'tf' else 'r')
    of = defaultdict(list)
    for i in km: of[group(i)].append(i)
    out, n = {}, 0
    for g, v in of.items():
        own = Counter()
        for i in v: own[(L[i][4] or '').upper()] += km[i]
        if len(own) < 2: out.update((i, L[i][4] or '') for i in v); continue
        if g[2] == 't': shared = set(v) if sum(mixed[i] for i in v) > 0.15 * sum(km[i] for i in v) else set()
        else:
            shared = {i for i in v if mixed[i] > min(8, 0.1 * km[i]) and mixed[i] > 1}
            if 2 * len(shared) >= len(v): shared |= {i for i in v if hue[i] in {hue[j] for j in shared}}      # (a branch in its main line's colour)
        c, most = own.most_common(1)[0]
        # the network's colour: most of its lines' own, else the one it is known by
        c = c if most > 0.6 * sum(own.values()) else named.get(g[0], '' if g[2] == 'r' and not any(L[i][0] == 's' for i in v) else max((x for x in own if x), key=own.get, default=''))
        for i in v: out[i] = c if i in shared else L[i][4] or ''
        n += len(shared)
    log(f"lines in their network's colour: {n:,} of {len(km):,}")
    return out
