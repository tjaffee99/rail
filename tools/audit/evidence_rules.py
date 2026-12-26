"""What counts as a rail service in a timetable feed (evidence.py, served.py)."""
import re, unicodedata
FAM = lambda t: 'tram' if t in (0, 5) or 900 <= t <= 906 else 'metro' if t in (1, 12) or 400 <= t <= 405 else 'funicular' if t in (7, 1400) else 'rail'
# buses given a rail route type, trains replaced by buses, excursions and museum lines, aerial lifts
BUS = re.compile(r'(?i)\bbus\b|busverkehr|buslin|rail replacement|schienenersatz|\bSEV\b|autocar|autobus|\bcoach\b|ferry|ersatzverkehr|buss för|togbuss|\bcar\b|navette routière|substitu')
OLD = re.compile(r'(?i)museum|miljoenenlijn|historisch|historick|parní|heritage|steam|dampf|nostalg|veteran|draisin|funivia|cabinovia|télécabine|gondola|teleférico|sondertarif|emmentalbahn|\bDRF\b')
def NOT_RAIL(feed, ty): return feed == 't-kr_korea' and FAM(ty) == 'tram'      # Korea has no trams: its national feed calls city buses so
def KEY(r):
    '''A stop's service, for "does this service run on rails the map knows?" (feed, its first route). A feed that gives
    each train a route of its own (Indian Railways' 8,000) counts as one service: else a train with a few stops a mile
    out took off the stations it alone is listed first at (Udaipur in Tripura, Baidyanathdham).'''
    k = r[5].split(', ')[0] if len(r) > 5 else ''
    return (r[0], re.sub(r'^(Indian Railways): .*', r'\1', k))
def fold(n):
    n = ''.join(c for c in unicodedata.normalize('NFKD', re.sub(r'\([^)]*\)|（[^）]*）', '', n or '').lower()) if not unicodedata.combining(c))
    n = re.sub(r'\b(?:station|stasjon|gare|bahnhof|bf|hbf|hm|hcv|h|halt|halta|hlt|p\.?h\.?|stop|rail|railway|metro|tram|platform|northbound|southbound|eastbound|westbound|stn|jn|junction)\b\.?', ' ', n)
    return re.sub(r'[\W_]+', '', n)
def same(a, b):          # the same name, or a spelling of it (Indian Railways: Tufanganj / Toofanganj)
    a, b = fold(a), fold(b)
    if min(len(a), len(b)) < 4: return a == b != ''       # 朝倉
    x, y = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return a == b or len(x & y) >= 0.75 * max(len(x), len(y))
CY = dict(zip('абвгдежзийклмнопрстуфхцчшщъыьэюяіїєґў', ['a', 'b', 'v', 'g', 'd', 'e', 'zh', 'z', 'i', 'i', 'k', 'l', 'm', 'n', 'o', 'p', 'r', 's', 't', 'u', 'f', 'kh', 'ts', 'ch', 'sh', 'shch', '', 'y', '', 'e', 'yu', 'ya', 'i', 'i', 'ye', 'g', 'u']))
def within(a, b):
    """A tram or metro stop's name that holds the other's: with its city ("Bochum Ruhr-Universität"), its street or its
    railway station ("Station Nieuwland", "Schiedam Nieuwland"), a platform, or in another alphabet."""
    def forms(x):
        x = re.sub(r'(?i)^(?:ул|вул|пр-?к?т|пл|бул|ст|fermata \d+ -)\.? ?', '', x or '')
        for y in (x, re.sub(r'\s*(?:[-–,/(].{0,12}|\d+)$', '', x)):
            y = ''.join(CY.get(c, c) for c in fold(re.sub(r'(?i)str(?:\.|aße\b|asse\b)', 'str', y)))
            if len(y) >= 5: yield y
    return any(p in q or q in p for p in forms(a) for q in forms(b))
# points of a timetable where nobody gets on: borders, signals, depots, posts by kilometre
TECH = re.compile(r'(?i)\(gr\)|\bsignal\b|\bdummy\b|\bdepot\b|betriebshof|\brelief\b|not a stop|\bvjezd\b|\bodb\.|makas|^km\.? ?\d+\+|\babzw\.')
WIDE = 500              # how far a tram or metro stop of the same name may be: its other platforms, round the corner of a junction
def REACH(feed):         # how far off the coordinates of a railway station of the same name may be: these feeds' are often miles out
    return 10000 if feed.split()[-1] in ('mdb-2867', 't-in_Indian-Railways', 'mdb-3646', 't-tr_tcdd', 'mdb-1104', 'mdb-3236') else 3000
