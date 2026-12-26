"""Audit of the built network (full.json, or a site made into one by tools/site_state.py) for the mistakes a map of the
stations shows: names that are no place name, one station twice on a line, stops out of order, jumps, duplicate lines.

    python3 tools/audit/stations.py full.json out.json

Each check prints its count per country and writes its cases to out.json {check: [case, ...]}, a case being a dict with the
line and station ids, names and the measure it was found by. Findings are candidates: read them, then fix the builder or
tools/world/ref/*.json.
"""
import json, math, re, sys, unicodedata
from collections import Counter, defaultdict
F = json.load(open(sys.argv[1])); L, S = F['lines'], F['stations']
C = [c[0] for c in F.get('countries', [])]
cc = lambda x: C[x] if isinstance(x, int) and 0 <= x < len(C) else x
def d(a, b):
    a, b = S[a], S[b]
    return math.hypot((a[2] - b[2]) * math.cos(math.radians((a[3] + b[3]) / 2)), a[3] - b[3]) * 111195
live = [i for i, l in enumerate(L) if l[0] and l[6] and not l[10] and l[12] != -1]
fold = lambda n: re.sub(r'[\W_]+', '', unicodedata.normalize('NFKD', n or '').casefold())
fold2 = lambda n: ''.join(ch for ch in fold(n) if not unicodedata.combining(ch))
out = defaultdict(list)
def case(chk, li, **k):
    l = L[li] if li is not None else None
    out[chk].append(dict(cc=cc(l[12]) if l else k.pop('cc', ''), line=li, name=(l[2] or l[1]) if l else '', kind=l[0] if l else '', **k))
seqs = lambda l: [q for q in [l[6]] + l[7] if q]
used = {x for i in live for q in seqs(L[i]) for x in q}

# ---- names that are no place name
JUNK = [('number', r'[\d\s０-９①-⑳./\-–]+[a-zA-Z]?'), ('letter', r'[A-Za-zＡ-Ｚ]\d*'),
        ('platform', r'(?i)(?:platform|track|gleis|gl\.|bahnsteig|bstg\.?|steig|voie|quai|binario|bin\.|marciapiede|and[eé]n|v[ií]a|spoor|perron|peron|'
                     r'kolej|sp[aå]r|spor|nástupiště|kolej[ií]?|vágány|платформа|путь|перон|колія|ホーム|のりば|乗り場|月台|站台|승강장|taksim|peronas)'
                     r'\s*(?:№|n[°ºo.]\s*)?[\dIVXA-Za-z０-９一二三四]{0,3}(?:\s*[-/,&+]\s*\w{1,3})*'),
        ('platform end', r'.+\s(?:(?:Gleis|Gl\.|Bstg\.?|Bahnsteig|Steig|Platform|Platforms|Track|Voie|Quai|Binario|Andén|Vía|Spoor|Perron|Peron|Spår|Spor|вл\.|Nást\.)\s*[\dA-Z]{1,3}(?:[-/+,& ]+[\dA-Z]{1,3})*)'),
        ('platform end ja', r'.+?[\d０-９一二三四五六七八九]+(?:番線|番のりば|番ホーム|号线?站台|番乗り場)'),
        ('exit', r'(?i)(?:.*\b(?:exit|entrance|entrée|sortie|ausgang|eingang|elevator|lift|escalator)\b(?:\s*[\dA-Z]{0,2})|.*(?:出口|入口|출구))'),
        ('todo', r'(?i).*\b(?:fixme|todo|unknown|unnamed|no ?name|test|xxx|temp|tbd|noname)\b.*|\?+.*'),
        ('non-stop', r'(?i).*\b(?:depot|yard|siding|junction box|signal box|workshop|car ?wash|sidings|buffer|crossing loop|betriebshof|abstell\w*|wendeschleife|remise|garage)\b.*'),
        ('non-passenger', r'(?i).*(?:\(?(?:closed|disused|abandoned|proposed|under construction|future|planned|former|stillgelegt|fermée?|desafectad[ao]|cerrad[ao]|clausurad[ao]|fuera de servicio|dismess[ao]|zamknięt\w+|закрыт\w*|недейств\w*|заброш\w*|законсерв\w*|строящ\w*|проект\w*|未开通|未開業|廃駅|廃止|休止|在建|预留|預留|폐역|예정)\)?).*'),
        ('separator', r'.*[;|<>=→⇒].*'), ('url', r'(?i).*(?:https?:|www\.|\.com).*')]
JUNK = [(k, re.compile(p + r'\Z', re.S)) for k, p in JUNK]
for x in used:
    s = S[x]; li = next((i for i in s[5] if i < len(L) and L[i][0]), None)
    for nm in dict.fromkeys((s[0], s[1])):
        if not nm: continue
        k = next((k for k, p in JUNK if p.match(nm)), None)
        if k and not (nm == s[1] and s[0] and s[0] != s[1] and k in ('number', 'letter')):
            case('junk name', li, why=k, stn=x, native=s[0], en=s[1], at=[s[2], s[3]]); break
    if not s[0] and not s[1]: case('no name', li, stn=x, at=[s[2], s[3]])
    en = s[1] or s[0]
    if any(unicodedata.name(ch, '').split()[0] not in ('LATIN', 'MODIFIER', 'COMBINING', 'FEMININE', 'MASCULINE') for ch in en if ch.isalpha()):
        case('en not latin', li, stn=x, native=s[0], en=s[1], at=[s[2], s[3]])

# ---- one station twice on a line: two stops close together, or one name twice
for i in live:
    l = L[i]
    xs = list(dict.fromkeys(x for q in seqs(l) for x in q)); lim = {'t': 70, 'f': 60, 'l': 130, 'm': 200, 's': 300, 'r': 300, 'h': 500}[l[0]]
    pos = defaultdict(list)
    for x in xs: pos[(round(S[x][3] * 200), round(S[x][2] * 200 * math.cos(math.radians(S[x][3]))))].append(x)
    seen = set()
    for (r, c), a in pos.items():
        near = [y for dr in (-1, 0, 1) for dc in (-1, 0, 1) for y in pos.get((r + dr, c + dc), ())]
        for x in a:
            for y in near:
                if x < y and (x, y) not in seen and d(x, y) < lim:
                    seen.add((x, y)); case('two stops close', i, a=x, b=y, an=S[x][0], bn=S[y][0], ae=S[x][1], be=S[y][1], m=round(d(x, y)), at=[S[x][2], S[x][3]])
    by = defaultdict(set)
    for x in xs: by[fold2(S[x][0]) or fold2(S[x][1])].add(x)
    for k, v in by.items():
        v = sorted(v)
        if k and len(v) > 1:
            m = min(d(a, b) for n, a in enumerate(v) for b in v[n + 1:])
            if (v[0], v[1]) not in seen: case('same name twice', i, stns=v, stn_name=S[v[0]][0], m=round(m), at=[S[v[0]][2], S[v[0]][3]])

    # next to each other with one name (native or English), up to 1.6 km apart: a station mapped twice, or moved; a few are real
    # pairs (Padang Besar's Thai and Malaysian stations). Printed in full below: these are what a reader of the map sees first
    if l[0] in 'rsh':
        for q in seqs(l):
            for a, b in zip(q, q[1:]):
                if a != b and (fold2(S[a][0]) == fold2(S[b][0]) or fold2(S[a][1] or S[a][0]) == fold2(S[b][1] or S[b][0])) and d(a, b) < 1600:
                    case('neighbours of one name', i, a=a, b=b, an=S[a][0], bn=S[b][0], m=round(d(a, b)), at=[S[a][2], S[a][3]])

# ---- stops out of order: taking a stop out of its place saves much more way than its place needs
    for q in seqs(l):
        if len(set(q)) != len(q): case('stop listed twice', i, stns=[x for x, n in Counter(q).items() if n > 1], names=[S[x][0] for x, n in Counter(q).items() if n > 1])
        g = [d(a, b) for a, b in zip(q, q[1:])]
        if not g: continue
        med = sorted(g)[len(g) // 2]
        for k in range(1, len(q) - 1):
            detour = g[k - 1] + g[k] - d(q[k - 1], q[k + 1])
            if detour > max(3 * med, 1.2 * d(q[k - 1], q[k + 1]), 1000) and min(g[k - 1], g[k]) > 0.6 * detour / 2:
                case('out of order', i, stn=q[k], at_name=S[q[k]][0], prev=S[q[k - 1]][0], next=S[q[k + 1]][0], detour=round(detour), med=round(med), at=[S[q[k]][2], S[q[k]][3]])
        if l[0] in 'mltf' and len(g) >= 4:
            for k, x in enumerate(g):
                if x > max(12 * med, {'m': 12000, 'l': 8000, 't': 5000, 'f': 5000}[l[0]]):
                    case('jump', i, a=q[k], b=q[k + 1], an=S[q[k]][0], bn=S[q[k + 1]][0], m=round(x), med=round(med), at=[S[q[k]][2], S[q[k]][3]])

# ---- the same line twice
sets = {i: frozenset(x for q in seqs(L[i]) for x in q) for i in live}
bys = defaultdict(list)
for i in live:
    for x in sets[i]: bys[x].append(i)
pair = Counter()
for x, v in bys.items():
    if len(v) < 60:
        for n, a in enumerate(v):
            for b in v[n + 1:]: pair[(a, b)] += 1
for (a, b), n in pair.items():
    A, B = L[a], L[b]; u = len(sets[a] | sets[b])
    if n < 2 or n / u < 0.9: continue
    same = A[0] == B[0]
    if same and (fold2(A[1]) == fold2(B[1]) or A[3] == B[3] or not A[3] or not B[3]):
        case('same line twice', a, other=b, other_name=B[2] or B[1], other_native=B[1], native=A[1], jac=round(n / u, 2), n=[len(sets[a]), len(sets[b])], refs=[A[3], B[3]])
    elif not same: case('same line, two kinds', a, other=b, other_name=B[2] or B[1], kinds=A[0] + B[0], jac=round(n / u, 2), n=[len(sets[a]), len(sets[b])])

# ---- line names
for i in live:
    l = L[i]
    if not l[1] and not l[2]: case('line without a name', i, ends=[S[l[6][0]][1] or S[l[6][0]][0], S[l[6][-1]][1] or S[l[6][-1]][0]], n=len(l[6]), op=l[13])
    en = l[2] or l[1]
    if any(unicodedata.name(ch, '').split()[0] not in ('LATIN', 'MODIFIER', 'COMBINING', 'FEMININE', 'MASCULINE') for ch in en if ch.isalpha()): case('line en not latin', i, native=l[1], en=l[2])
    if len(set(l[6])) < 2: case('line of one stop', i, native=l[1], n=len(l[6]))
json.dump(out, open(sys.argv[2], 'w'), ensure_ascii=False)
print('lines', len(live), 'stations used', len(used))
for k, v in sorted(out.items(), key=lambda a: -len(a[1])):
    print(f'{k}: {len(v)}', dict(Counter(x['cc'] for x in v).most_common(12)), dict(Counter(x['why'] for x in v if 'why' in x)) or '')
near = {(min(x['a'], x['b']), max(x['a'], x['b'])): x for x in out['neighbours of one name']}
if near: print('neighbours of one name, to look at:')
for x in list(near.values())[:60]: print(f"  {x['cc']} {x['an']} | {x['bn']} {x['m']} m, {x['name'][:50]}, at {x['at'][1]:.4f},{x['at'][0]:.4f}")
