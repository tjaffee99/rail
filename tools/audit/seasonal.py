#!/usr/bin/env python3
"""Lines that only run for visitors: on how many days of the timetable year do trains call at a line's own stops?

  python3 tools/audit/seasonal.py build/world FEED.zip CC [days]

FEED.zip is a national GTFS feed that covers the whole timetable year (Czechia's CZPTT, Hungary's MÁV, Austria's, Slovakia's,
Switzerland's ... at api.transitous.org/gtfs), CC the country. Prints the lines with trains on fewer than `days` days (100), or on
no working day: old railcars on summer weekends, a museum railway's ten days. A name rarely gives them away ("T5", "Os 16205"), the
calendar does. A line shut for works shows the same way, so look each one up before it goes into world/ref/drops.json: its relations,
"w<way>" for unmapped track, and "n<node>" for its own stations, or the timetable draws the line again.
"""
import csv, datetime, io, json, math, os, sys, zipfile
from collections import Counter, defaultdict

RAIL = lambda t: t in ('0', '1', '2', '7', '12') or len(t) == 3 and t[0] == '1' or len(t) == 3 and t[:2] == '90' or t in ('400', '401', '402', '405')
metres = lambda a, b: math.hypot((a[0] - b[0]) * math.cos(math.radians((a[1] + b[1]) / 2)), a[1] - b[1]) * 111195
day = lambda s: datetime.date(int(s[:4]), int(s[4:6]), int(s[6:]))


def main(build, feed, cc, limit=100):
    csv.field_size_limit(10 ** 9)
    net = json.load(open(os.path.join(build, 'network.json'))); S, L = net['stations'], net['lines']
    src = json.load(open(os.path.join(build, 'sources.json')))
    z = zipfile.ZipFile(feed); rows = lambda n: csv.DictReader(io.TextIOWrapper(z.open(n), 'utf-8-sig'), skipinitialspace=True)
    days = defaultdict(set)
    if 'calendar.txt' in z.namelist():
        for r in rows('calendar.txt'):
            a, b = day(r['start_date']), day(r['end_date'])
            on = [r[k] == '1' for k in ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')]
            while any(on) and a <= b:
                if on[a.weekday()]: days[r['service_id']].add(a)
                a += datetime.timedelta(1)
    if 'calendar_dates.txt' in z.namelist():
        for r in rows('calendar_dates.txt'):
            (days[r['service_id']].add if r['exception_type'] == '1' else days[r['service_id']].discard)(day(r['date']))
    span = set().union(*days.values()); print(f'{feed}: {min(span)} to {max(span)}, {len(span)} days')
    if len(span) < 330: print('  (not a whole year: a line that runs in another season shows no trains at all)')
    rail = {r['route_id'] for r in rows('routes.txt') if RAIL(r['route_type'])}
    trip = {r['trip_id']: r['service_id'] for r in rows('trips.txt') if r['route_id'] in rail}
    own, cell = {}, defaultdict(list)            # the stops only this line has say when it runs (all of them where it has none)
    for i, l in enumerate(L):
        st = set(l[6]) | {s for b in l[7] for s in b}
        if l[0] in 'tm' or not st or Counter(S[s][8] for s in st).most_common(1)[0][0] != cc: continue
        own[i] = [s for s in st if len(S[s][5]) == 1] or list(st)
        for s in own[i]: cell[int(S[s][2] * 50), int(S[s][3] * 50)].append(s)
    near = defaultdict(set)
    for r in rows('stops.txt'):
        if not r.get('stop_lon'): continue
        p = float(r['stop_lon']), float(r['stop_lat'])
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                near[r['stop_id']].update(s for s in cell.get((int(p[0] * 50) + a, int(p[1] * 50) + b), ()) if metres(p, S[s][2:4]) < 400)
    seen = defaultdict(set)
    for r in rows('stop_times.txt'):
        if r['trip_id'] in trip:
            for s in near.get(r['stop_id'], ()): seen[s].add(trip[r['trip_id']])
    out = []
    for i, st in own.items():
        d = sorted((set().union(*(days[k] for k in seen[s])) for s in st if seen.get(s)), key=len)
        if not d: out.append((0, 0, '', i)); continue
        d = d[len(d) // 2]; work = sum(x.weekday() < 5 for x in d)
        if len(d) < limit or not work: out.append((len(d), work, ' '.join(map(str, sorted({x.month for x in d}))), i))
    for n, work, months, i in sorted(out):
        print(f'{n:4} days, {work:3} on workdays, months {months or "-":20} | {L[i][2] or L[i][1]} {src[i][:3]} [{len(own[i])} own stops]')


if __name__ == '__main__':
    if len(sys.argv) < 4: sys.exit(__doc__)
    main(*sys.argv[1:4], *map(int, sys.argv[4:5]))
