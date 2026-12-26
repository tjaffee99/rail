"""Turn the merged rail extract (pass 1 + pass 2 nodes) into the pickle the world builder reads.

    python3 tools/world/extract_world.py merged.pbf raw_world.pickle

Output (same layout as tools/extract_osm.py, but geometry is numpy to fit the whole planet in memory):
  relations  {rid: {'tags': {...}, 'members': [(type, ref, role)]}}   route / route_master relations
  ways       {wid: (tags, coords float64[N,2] lon/lat, refs int64[N])}  railway ways (no locations -> skipped)
  stations   {nid: (lon, lat, tags)}   station / halt / stop / platform nodes and relation member nodes; stations
                                        mapped only as an area: 10**12 + way id, at its centre
  places     {nid: (lon, lat, place, name, name:en, population)}      city and town nodes
"""
import math, pickle, sys, time
import rawio
import numpy as np
import osmium

WAY_KEYS = ('railway', 'usage', 'service', 'highspeed', 'maxspeed', 'railway:traffic_mode', 'name', 'name:en', 'ref',
            'tunnel', 'bridge', 'electrified', 'gauge', 'passenger', 'railway:preferred_direction', 'operator')
NODE_KEYS = {'name', 'railway', 'station', 'train', 'subway', 'light_rail', 'tram', 'monorail', 'funicular', 'public_transport',
             'usage', 'railway:traffic_mode', 'passenger', 'disused', 'abandoned', 'historic', 'railway:historic', 'operator',
             'network', 'official_name', 'ref', 'railway:ref', 'uic_ref', 'wikidata', 'int_name', 'short_name', 'level', 'layer'}
NAME_LANGS = {'en', 'zh', 'zh-Hans', 'zh-Hant', 'ja', 'ja-Latn', 'ja_rm', 'ko', 'ko-Latn', 'ru', 'ru-Latn', 'uk', 'ar', 'fa',
              'he', 'hi', 'th', 'el', 'ka', 'hy', 'latin', 'de', 'fr', 'es', 'it', 'pt'}
STN = {'station', 'halt', 'stop', 'tram_stop', 'platform'}
AREA_ID = 10 ** 12        # station areas (ways) are stations with this id plus the way id
RAILISH = ('train', 'subway', 'light_rail', 'tram', 'monorail', 'funicular')   # public_transport stops of these modes only (no bus stops)

def keep_tags(t):
    out = {}
    for k, v in t:
        if k in NODE_KEYS or (k.startswith('name:') and k[5:] in NAME_LANGS): out[k] = v
    return out

def platform_members(rels, stations, platforms, ways):
    """Platforms mapped as an area or a line are stops only where a route lists (nearly) no others (Samara's trams, Toronto's
    512, 2026): those become stop nodes at their centre, id AREA_ID + way id. -> how many routes got some."""
    k = 0
    for r in rels.values():
        if r['tags'].get('type') != 'route': continue
        p = [m for m in r['members'] if m[0] == 'w' and m[2].startswith('platform') and m[1] not in ways]
        named = {stations[m[1]][2].get('name') for m in r['members'] if m[0] == 'n' and m[1] in stations} - {None}
        if len(p) < 3 or len(named) >= 0.7 * len(p) or not any(m[1] in platforms for m in p): continue
        for m in p:
            if m[1] in platforms: stations[AREA_ID + m[1]] = platforms[m[1]]
        r['members'] = [('n', AREA_ID + m[1], m[2]) if m in p and m[1] in platforms else m for m in r['members']]; k += 1
    return k

def main(src, dst):
    t0 = time.time()
    rels, member_nodes, plat = {}, set(), set()
    for r in osmium.FileProcessor(src, osmium.osm.RELATION):
        tp = r.tags.get('type')
        if tp in ('route', 'route_master'):
            members = [(m.type, m.ref, m.role) for m in r.members]
            rels[r.id] = {'tags': dict(r.tags), 'members': members}
            member_nodes.update(ref for typ, ref, role in members if typ == 'n')
            if tp == 'route': plat.update(ref for typ, ref, role in members if typ == 'w' and role.startswith('platform'))
    print('relations', len(rels), round(time.time() - t0), 's', flush=True)
    ways, stations, places, areas, platforms = {}, {}, {}, {}, {}
    fp = osmium.FileProcessor(src, osmium.osm.NODE | osmium.osm.WAY).with_locations().with_filter(osmium.filter.EmptyTagFilter())
    for o in fp:
        if o.is_node():
            t = o.tags
            if not o.location.valid(): continue
            railish = t.get('railway') in STN or any(t.get(k) == 'yes' for k in RAILISH) or t.get('station') in RAILISH
            if railish or o.id in member_nodes:
                stations[o.id] = (o.location.lon, o.location.lat, keep_tags(t))
            pl = t.get('place')
            if pl in ('city', 'town'):
                places[o.id] = (o.location.lon, o.location.lat, pl, t.get('name'), t.get('name:en'), t.get('population'))
        elif o.id in plat and (o.tags.get('railway') == 'platform' or o.tags.get('public_transport') == 'platform'):
            try: c = np.array([(n.lon, n.lat) for n in o.nodes], dtype=np.float64)
            except osmium.InvalidLocationError: continue
            platforms[o.id] = (float((c[:, 0].min() + c[:, 0].max()) / 2), float((c[:, 1].min() + c[:, 1].max()) / 2), keep_tags(o.tags))
        elif (o.tags.get('railway') in ('station', 'halt', 'tram_stop') or o.tags.get('public_transport') == 'station') and o.tags.get('name') and \
                (o.tags.get('railway') in STN or any(o.tags.get(k) == 'yes' for k in RAILISH) or o.tags.get('station') in RAILISH):
            try: c = np.array([(n.lon, n.lat) for n in o.nodes], dtype=np.float64)
            except osmium.InvalidLocationError: continue
            if len(c) > 1 and (c[0] == c[-1]).all(): c = c[:-1]
            areas[AREA_ID + o.id] = (float(c[:, 0].mean()), float(c[:, 1].mean()), keep_tags(o.tags))
        elif o.tags.get('railway') in ('rail', 'light_rail', 'subway', 'tram', 'monorail', 'narrow_gauge', 'funicular', 'preserved'):
            try: c = np.array([(n.lon, n.lat) for n in o.nodes], dtype=np.float64)
            except osmium.InvalidLocationError: continue
            if len(c) < 2: continue
            ways[o.id] = ({k: o.tags.get(k) for k in WAY_KEYS if o.tags.get(k) is not None}, c,
                          np.array([n.ref for n in o.nodes], dtype=np.int64))
    # a station mapped only as an area (Sacramento's 7th & Railyards and Dos Rios, 2026): its centre, when no station
    # node of that name is within 300 m
    near = {}
    for n, (lon, lat, t) in stations.items():
        if t.get('name'): near.setdefault((t['name'], round(lon, 2), round(lat, 2)), []).append((lon, lat))
    na = 0
    for i, (lon, lat, t) in areas.items():
        k = math.cos(math.radians(lat))
        if not any(math.hypot((x - lon) * k, y - lat) * 111195 < 300 for dx in (-0.01, 0, 0.01) for dy in (-0.01, 0, 0.01)
                   for x, y in near.get((t['name'], round(lon + dx, 2), round(lat + dy, 2)), ())):
            stations[i] = (lon, lat, t); na += 1
    print('station areas', len(areas), 'added', na, flush=True)
    print('platform areas', len(platforms), 'routes given them', platform_members(rels, stations, platforms, ways), flush=True)
    print('ways', len(ways), 'stations', len(stations), 'places', len(places), round(time.time() - t0), 's', flush=True)
    rawio.dump({'relations': rels, 'ways': ways, 'stations': stations, 'places': places}, dst)

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
