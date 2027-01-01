"""China's railways end at the city they are named after: the last step of the China network, after curate.py.

    python3 tools/line_ends.py raw_china.pickle [--dry]

OpenStreetMap's relation of a railway often ends at the junction outside a city, where its trains run on over another line's
track to the city's station (Yinchuan - Bayanhot, Changchun - Tumen), so that the line has no stop there. When a city of the
line's English name ("Changchun–Tumen Railway") is on none of its stops and a loose end of its track lies near a station of
that city which trains serve, the station becomes its first or last stop, and the track between joins the line.
"""
import collections, heapq, json, math, os, pickle, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'); C = os.path.join(ROOT, 'build', 'china')
NOT = {'神朔铁路', '海青铁路', '红会线', '中川线', '广惠城际线'}      # passenger trains on a part of the line only, or it ends right
TO = {'京九线': '北京西', '京广线': '北京西', '京原线': '北京西', '石德铁路': '石家庄', '石太线': '太原', '锦承线': '承德', '吉衡线': '衡阳',
      '达成线': '成都'}                       # where the trains go, when another station of the city is nearer
MAX_RUN, MAX_GAP = 25, 170                   # km along other track to the station; km from the last stop to it
W = pickle.load(open(sys.argv[1], 'rb'))['ways']
d = json.load(open(os.path.join(C, 'network.json'))); G = pickle.load(open(os.path.join(C, 'geometry.pickle'), 'rb')); L, S = d['lines'], d['stations']
def km(a, b): return math.hypot((a[0] - b[0]) * 111.3 * math.cos(math.radians((a[1] + b[1]) / 2)), (a[1] - b[1]) * 111.3)
plain = lambda n: re.sub(r"[^a-z]", '', n.lower())
base = lambda n: plain(re.sub(r'\s*\(.*?\)', '', re.sub(r'(?i)[\s-]+(east|west|north|south|nanzhan)$', '', n.strip())))
served = collections.defaultdict(list)       # city -> its stations with intercity trains
for x, s in enumerate(S):
    if s[4] in 'hr' and any(not L[j][10] and L[j][0] in 'hr' for j in s[5]): served[base(s[1])].append(x)
graph = collections.defaultdict(list)        # the junction graph of main-line track
for w, (t, xy, refs) in W.items():
    if t.get('railway') != 'rail' or t.get('service') in ('spur', 'yard') or t.get('usage') in ('industrial', 'military'): continue
    k = sum(km(a, b) for a, b in zip(xy, xy[1:])); prev = 0
    graph[refs[0]].append((refs[-1], k, w)); graph[refs[-1]].append((refs[0], k, w))
    for i in range(1, len(refs) - 1): graph[refs[i]].append((refs[0], k * i / len(refs), w)); graph[refs[i]].append((refs[-1], k * (1 - i / len(refs)), w))
pos = {n: p for t, xy, refs in W.values() for n, p in zip(refs, xy)}
def run(start, goals):
    """(station, km, ways): the nearest of these stations along the track from this node."""
    seen, q = {}, [(0.0, start, None, None)]
    while q:
        c, n, w, p = heapq.heappop(q)
        if n in seen: continue
        seen[n] = (w, p)
        hit = min(goals, key=lambda x: km(pos[n], S[x][2:4]))
        if km(pos[n], S[hit][2:4]) < 0.7:
            ws, m = [], n
            while seen[m][0] is not None: ws.append(seen[m][0]); m = seen[m][1]
            return hit, c, ws
        for m, k, w2 in graph[n]:
            if m not in seen and c + k < MAX_RUN: heapq.heappush(q, (c + k, m, w2, n))
added = 0
for i, l in enumerate(L):
    if l[10] or l[0] not in 'hr' or len(l[6]) < 2 or l[1] in NOT or '–' not in l[2]: continue
    parts = [p for p in re.split(r'–', re.sub(r'(?i)\s*\([^()]*\)|\s+(high-speed|intercity|passenger|railway|line)\b.*', '', l[2])) if p.strip()]
    ends = None
    for part in (parts[0], parts[-1]):
        b = base(part); on = {base(S[x][1]) for q in [l[6], *l[7]] for x in q}
        if any(o.startswith(b) for o in on) or b not in served: continue
        if ends is None:
            ws = [w for w in G['geometry'][i] if w in W]; c = collections.Counter(n for w in ws for n in (W[w][2][0], W[w][2][-1]))
            inner = {n for w in ws for n in W[w][2][1:-1]}; ends = [n for n, k in c.items() if k == 1 and n not in inner]
        best = None
        for n in ends:
            near = [x for x in served[b] if (TO.get(l[1]) not in [S[y][0] for y in served[b]] or S[x][0] == TO[l[1]]) and km(pos[n], S[x][2:4]) < MAX_RUN]
            r = run(n, near) if near else None
            if r and (best is None or r[1] < best[1]): best = r
        if not best: continue
        x, k, ws = best; a, z = l[6][0], l[6][-1]
        e = min((a, z), key=lambda y: km(S[x][2:4], S[y][2:4])); o = z if e == a else a; gap = km(S[x][2:4], S[e][2:4])
        why = '' if 2 < gap < MAX_GAP and min(l[6], key=lambda y: km(S[x][2:4], S[y][2:4])) == e and km(S[x][2:4], S[o][2:4]) > 0.9 * km(S[e][2:4], S[o][2:4]) else 'not beyond its end'
        print('  ' + ('left: ' + why if why else 'runs on'), l[1], '|', l[2], '|', S[e][1], '->', S[x][0], S[x][1], f'{gap:.0f} km, {k:.1f} km on other track')
        if why: continue
        l[6].insert(0, x) if e == a else l[6].append(x)
        l[9] = round((l[9] or 0) + gap * 1.06); S[x][5].append(i); added += 1
        have = set(G['geometry'][i])
        for w in ws:
            G['ways'].setdefault(w, (W[w][1], W[w][0], W[w][2]))
            if w not in have: G['geometry'][i].append(w); have.add(w)
print('lines run on to the city they are named after:', added)
if '--dry' not in sys.argv:
    json.dump(d, open(os.path.join(C, 'network.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
    pickle.dump(G, open(os.path.join(C, 'geometry.pickle'), 'wb'), protocol=4)
