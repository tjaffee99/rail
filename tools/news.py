"""The "Just opened" card of the site: data/news.json, shown for a day after an update that adds what has just opened.

    python3 tools/news.py [--hours 24] "Yangsan Line|Busan|new line" "Line 13|Guangzhou|now to Yagang" ...

Each item is a line's English name (as on the map) | its city or country | what opened. The line is looked up in data/ (run
this after monthly.sh --deploy, which renumbers them). Without items the file is emptied. Only real openings of the last days.
"""
import collections, datetime, glob, json, os, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'); D = lambda *p: os.path.join(ROOT, 'data', *p)
a = sys.argv[1:]; hours = 24
if a[:1] == ['--hours']: hours = float(a[1]); a = a[2:]
ix = json.load(open(D('index.json'))); lines = []
for f in sorted(glob.glob(D('net', '*.json'))):
    d = json.load(open(f)); lines += [(d['l0'] + i, l) for i, l in enumerate(d['lines'])]
items, bad = [], []
for x in a:
    name, place, what = (x.split('|') + ['', ''])[:3]
    at = lambda l: [*(ix['cities'][l[5]][:2] if isinstance(l[5], int) and l[5] >= 0 else []), *ix['countries'][l[12]][:3]]
    m = [(i, l) for i, l in lines if name.lower() in (l[1].lower(), l[2].lower()) and (not place or place.lower() in [str(p).lower() for p in at(l)] or place.lower() in l[13].lower())]
    if len(m) != 1: bad.append(f'{x}: {len(m)} lines {[(i, l[2], at(l)[1:2]) for i, l in m][:6]}'); continue
    i, l = m[0]; ref = l[3] or next(iter(re.findall(r'Line (\w{1,3})$', l[2])), '')
    items.append([i, l[2] or l[1], place, what, l[4] or {'h': '#2E63D6'}.get(l[0], '#8657D8'), ref if 0 < len(ref) <= 4 and ref.isascii() and l[0] not in 'hr' else {'h': '', 'r': '', 't': 'T'}.get(l[0], 'M')] + ([[l[13], l[14] if len(l) > 14 else '']] if l[0] in 'hr' else []))
if bad: sys.exit('\n'.join(bad))
now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0); z = lambda t: t.isoformat().replace('+00:00', 'Z')
json.dump({'from': z(now), 'until': z(now + datetime.timedelta(hours=hours)), 'items': items}, open(D('news.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
print(f'{len(items)} items until {z(now + datetime.timedelta(hours=hours))}'); [print(' ', i) for i in items]
