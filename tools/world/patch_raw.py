"""Bring small areas of the extract up to date with OpenStreetMap as it is now (Overpass): lines that opened after the
planet file was written, or while it was being processed.

    python3 tools/world/patch_raw.py raw_world.pickle out.pickle S,W,N,E [S,W,N,E ...]

In each box, tracks, station nodes and the relations of urban lines (tram, light rail, metro, monorail, funicular) are
replaced by the current ones; relations of trains are added when new. Nothing is removed. Asks each server politely, one
box at a time."""
import json, sys, time, urllib.error, urllib.parse, urllib.request
import numpy as np
import rawio
from extract_world import NODE_KEYS, NAME_LANGS, RAILISH, STN, WAY_KEYS

SERVERS = ('https://overpass.kumi.systems/api/interpreter', 'https://overpass.private.coffee/api/interpreter',
           'https://maps.mail.ru/osm/tools/overpass/api/interpreter')
TRACK = '^(rail|light_rail|subway|tram|monorail|narrow_gauge|funicular)$'
URBAN = '^(tram|light_rail|subway|monorail|funicular)$'

def ask(q):
    for n in range(2):
        for u in SERVERS:
            try:
                r = urllib.request.Request(u, urllib.parse.urlencode({'data': q}).encode(), {'User-Agent': 'rail-map-build/1.0'})
                return json.load(urllib.request.urlopen(r, timeout=150))
            except (OSError, ValueError, urllib.error.URLError) as e: print('  ', u.split('/')[2], str(e)[:80], flush=True)
        time.sleep(20)
    sys.exit('no Overpass server answered')

def patch(raw, box):
    j = ask(f'[out:json][timeout:120][bbox:{box}];way[railway~"{TRACK}"];out geom;'
            f'(node[railway~"^(station|halt|stop|tram_stop|platform)$"];node[public_transport][~"^(train|subway|light_rail|tram|monorail|funicular)$"~"yes"];);out body;'
            f'relation[type=route][route~"{URBAN}"];out body;relation[type=route][route=train];out body;relation[type=route_master];out body;')
    n = dict(way=0, node=0, relation=0); need = set()
    for e in j['elements']:
        t = e.get('tags', {}); k = e['type']; i = e['id']
        if k == 'way':
            g = [(p['lon'], p['lat']) for p in e['geometry'] if p]
            if len(g) < 2 or len(g) != len(e['nodes']): continue
            raw['ways'][i] = ({x: t[x] for x in WAY_KEYS if x in t}, np.array(g, np.float64), np.array(e['nodes'], np.int64))
        elif k == 'node':
            raw['stations'][i] = (e['lon'], e['lat'], {x: v for x, v in t.items() if x in NODE_KEYS or (x.startswith('name:') and x[5:] in NAME_LANGS)})
        else:
            if t.get('type') == 'route' and t.get('route') == 'train' and i in raw['relations']: continue
            mm = [(m['type'][0], m['ref'], m.get('role', '')) for m in e['members']]
            raw['relations'][i] = {'tags': t, 'members': mm}
            need |= {m[1] for m in mm if m[0] == 'w' and m[1] not in raw['ways']} if t.get('type') == 'route' and t.get('route') != 'train' else set()
        n[k] += 1
    print(box, n, f'{len(need)} member ways not in the extract (platforms, or track outside the box)', flush=True)

if __name__ == '__main__':
    raw = rawio.load(sys.argv[1])
    for i, b in enumerate(sys.argv[3:]):
        if i: time.sleep(5)
        patch(raw, b)
    rawio.dump(raw, sys.argv[2])
