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
    n = re.sub(r'\b(?:station|stasjon|gare|bahnhof|bf|hbf|hm|hcv|h|halt|halta|hlt|p\.?h\.?|stop|rail|railway|metro|tram|platform|northbound|southbound|eastbound|westbound|stn)\b\.?', ' ', n)
    return re.sub(r'[\W_]+', '', n)
def same(a, b):          # the same name, or a spelling of it (Indian Railways: Tufanganj / Toofanganj)
    a, b = fold(a), fold(b)
    if min(len(a), len(b)) < 4: return False
    x, y = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return a == b or len(x & y) >= 0.75 * max(len(x), len(y))
def REACH(feed):         # how far off the coordinates of a railway station of the same name may be: these feeds' are often miles out
    return 10000 if feed.split()[-1] in ('mdb-2867', 't-in_Indian-Railways', 'mdb-3646', 't-tr_tcdd', 'mdb-1104', 'mdb-3236') else 3000
