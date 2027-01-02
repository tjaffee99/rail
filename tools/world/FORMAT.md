# Rail Atlas data format (v2, world)

The site covers every passenger rail line in OpenStreetMap worldwide. China (with Hong Kong and
Macau) keeps its curated pipeline (`tools/extract_osm.py`, `build_network.py`, `curate.py`); the rest
of the world comes from the planet (`tools/world/`). `tools/world/assemble.py` merges both.

## Pipeline

```
planet-latest.osm.pbf (streamed twice, never stored)
  pass 1  tools/world/planet_filter.sh   rail ways, rail route relations, station/stop/platform nodes, station areas, places -> planet1.pbf
          tools/world/planet_ids.py      node ids of those ways + relation member nodes                   -> planet_ids.txt
  pass 2  osmium getid                   those nodes, with locations                                       -> planet2.pbf
          osmium merge planet1 planet2                                                                    -> merged.pbf
tools/world/extract_world.py merged.pbf build/world/raw.pickle
tools/world/build_world.py   build/world/raw.pickle build/world         -> build/world/network.json, build/world/geometry.pickle,
             [--cache DIR: reuse each route's processing]                   build/world/sources.json (OSM relations per line),
                                                                            build/world/lines.pickle (way lists, for --lean)
tools/world/build_world.py   build/world/raw.pickle build/tourist --tourist   -> the same files with the tourist lines alone
tools/world/wikidata.py wikilogos build/world/network.json              -> Wikipedia infobox logos of the logo keys (cache)
China:  tools/build_network.py + tools/curate.py + tools/line_ends.py                         -> build/china/network.json, build/china/geometry.pickle
tools/world/assemble.py --world build/world/network.json build/world/geometry.pickle --tourist build/tourist/network.json build/tourist/geometry.pickle
                                                                         -> data/index.json, data/net/*.json, data/search.json,
                                                                            build/full.json, build/geometry.pickle
tools/make_tiles.py build/full.json build/geometry.pickle                -> data/tiles/*.bin, data/manifest.json
```

`build/` is not committed. `build/DATE` holds the data date shown on the site (YYYY-MM-DD).

## Daily check

`tools/daily_check.py check WORK [LAST.json]` reads OpenStreetMap's day diffs since the last check and lists in WORK/daily.md
what could change the map: new routes, new stops on known ones, routes and stops gone, stations closed, track by its opening
date, dated entries of `ref/`. It compares with `state/osm_index.json.gz` (`daily_check.py index WORK`, written on every
deploy), takes a few minutes and needs no planet. Most candidates are edits that change nothing (renamed trains, detours):
confirm each with a source, and look at the news too (urbanrail.net/news.htm), since OSM can be days late. Only a real
opening, closure or new station is worth the rebuild below and a push to main. What was looked into and dismissed goes into
"seen" of last.json with a reason; last.json is kept on the branch `daily-check`, so a day without news leaves main and the
site alone.

## Full rebuild

`tools/monthly.sh WORK` runs the whole pipeline above from the latest planet on a mirror (`stream_planet.py` streams it in
resumable 512 MB ranges, a few in parallel) brought up to date with the day diffs since (`apply_days.py`), with the China extract, the Wikidata caches (WD_DIR=WORK/wd) and the site's
ids (`state/ids.json.gz` from the last build, else `site_state.py` rebuilds them from data/), and writes WORK/out/data and
`WORK/report.md` (`diff_site.py`: lines added, removed and changed, stations added to and removed from kept lines; and
the infill candidates of build/world/infill.tsv, below). Review the report (a removed line whose stations
are no longer served is a loss to explain: a closure, or a relation to force), then `tools/monthly.sh WORK --deploy`,
commit and push. About 4 h on 4 cores / 15 GB RAM / 30 GB disk, most of it the two planet passes and the Wikidata fetch.

## Audits: drops, forced lines, coverage

- `tools/world/ref/drops.json` `{key: why}`: what the builder leaves out. A key is an OSM relation id, or `"w<way id>"`
  for a *synthetic* relation (below) that has that way, or `"n<node id>"` for a station no line is made to from a timetable
  and that is put into no other line (the own stations of a museum railway). The words "duplicate" or "partial" in the reason
  say that ordinary trains use the same track (a panorama train): without them the railway lines along it go as well.
- `tools/world/ref/force.json` `{key: why}`: missing lines an audit found running. A relation id is taken by the fallback
  without its passenger-evidence, freight-name, closed and served-stretch tests (2 stations are enough), and a route=train
  relation is not rejected; `"w<way id>"` makes the unmapped track round that way a synthetic relation in any country
  (when the way is in a railway relation of under 400 ways, that relation is forced instead). Keep whole-network relations
  (a country's trunk, the BAM) out of it: they draw a duplicate of every service on them.
- **Synthetic relations**: where under 60% of a country's main-line track is used by service relations (India, much of
  Africa and Asia; never the Americas, where unmapped track is freight named after its railway company), connected
  main-line ways of one name that no route relation covers become route=railway relations with id `-(lowest way id)`
  (stable across builds), judged like mapped ones; a network (over 6 dead ends or 1,200 km) is left out.
- A railway relation along the track of a service `drops.json` leaves out as not running (closed, suspended, freight,
  tourist; not a duplicate) is left out too, so a suspended service's track does not resurface as a line.
- **Stations** (new infill stations and extensions): the build lists in `build/world/infill.tsv` every station on an
  urban route's track (35 m, between two of its stops, 250 m+ from both) that no route stops within 150 m of, whatever
  its name: a station opened since its relation was last edited (Sacramento's 7th & Railyards and Dos Rios, Oct 2026),
  but as often one closed, not yet open (Pune's Baner stations, Nov 2026) or skipped by that service, so nothing is
  added by itself. A confirmed one goes into `tools/world/ref/add_stops.json` `{relation id: [station node ids]}` for
  each relation of the line (both directions); it is inserted where it adds the least distance. Stations mapped only
  as an area have id 10**12 + way id. A new line whose stops and track are mapped without a relation goes into
  `tools/world/ref/add.json` (stops in order, ways; Sarajevo's tram to Hrasnica, Sep 2026).
  Its fields: `tags`, `stops` (station node ids, or `{"name", "lon", "lat"}` for one OSM lacks), `ways` and/or `track`
  (polylines `[[lon, lat], ...]`, for track OSM still maps as under construction), `why`; `exact` (its stops are all its
  stops), `replaces` (relation ids left out while it is shown), `from` / `until` (dates: a line that opens, or shuts for works).
- `tools/world/ref/extra_nodes.json` `{id from 4 * 10**12: [lon, lat, tags]}`: stations a timetable serves that OSM does not
  have (300 Indian halts, Dec 2026); `rawio.load` adds them to the planet's stations. Take one out once OSM has it.
- `tools/world/ref/nodes.json`: stations checked by hand. `drop` `{node: why}` (no train stops there; it comes back by itself
  once a timetable serves it), `set` `{node: tags}` (corrected names and tags; null removes a tag), `cut` (stretches of a
  railway relation without trains), `keep` (stations no timetable knows that trains do call at), `not` (relation: stops of
  another railway beside the line, by name, or {name: the line's own station}), `number` (relation of an Indian train that
  lists too few stops and has no number in its name: its number, to take the stops from the timetable).
- **What timetables say** (`tools/audit/`, all run by monthly.sh): `gtfs.py` fetches the public timetable feeds with trains (about 600) in
  them, `cisjr.py` reads Czechia's; `evidence.py` lists their stops with the station registers of Japan and Switzerland;
  `served.py` matches those to OSM stations -> `state/served.json.gz`, which build_world.py uses to keep stations with
  trains, to put a served station that is on no line into the line that runs past it, and to make the line where there is
  none (log: `timetable: ...`). `evidence_rules.py` has what does not count (buses, excursions, aerial lifts).
- **After a build**: `score.py` (share of those stops that are on the map: 97% and up), `stations.py` (names that are none,
  one station twice, stops out of order, a line drawn twice), `closed.py` (stations and lines no timetable knows where it knows
  the neighbours: closed?), `reverse.py` (the same, by stop), `coverage.py` (track and Wikidata stations no line uses),
  `foreign.py` (stops of another railway on a line: a subway station on a commuter line beside it), `openings.py` (recent
  openings listed on urbanrail.net against the map). `not_stops.tsv` lists the stops of the timetables that were looked into and
  are no gap (a cable car, a ferry port, a tourist line, on the map under another name): `score.py` leaves them out.
- **Tourist lines** (`tools/world/ref/tourist.json`): lines that are no passenger transit by the rule below but that the site shows
  as a kind of their own, "Tourist" (on by default), next to high-speed, metro and the others. `lines` has the keys of `drops.json`: the world build
  leaves these out exactly as if they were drops, so the regular network never depends on them; `build_world.py --tourist`
  then builds everything with them (and with the file's own `add`, `force` and, in assemble.py, `overrides`; `nodes`: stations
  `nodes.json` drops that only they call at) and writes them alone, and assemble.py lays them over the network, on its stations
  where they call at them. A tourist line found later goes there (its relations or a way of its track, and `n<node>` for each
  station only it calls at), not into `drops.json`; museum and park railways that never were on the map stay in `drops.json`.
- **What counts as passenger transit**: a public timetable, tickets anyone can buy, public stations. No tourist railways: out are
  heritage and museum lines, trains run as an attraction (old railcars, summit railways for sightseers that shut in winter,
  panorama trains over lines that have ordinary ones), lines with trains only on weekends and holidays of the season, park and
  zoo trains, children's railways, hotel, museum and airside shuttles, slope lifts and charter excursions, and lines suspended
  for long. In are public funiculars, scenic lines with ordinary trains all year (Flåm, Gornergrat, the Harz), long-distance
  trains between cities, and a stretch shut for engineering works. A name rarely says which it is: `seasonal.py` counts the days
  a year that trains call at a line's own stops, from a national timetable (run it once a year, when the new timetables are out).
- `tools/world/coverage_report.py <raw.pickle> <build dir> <out.json> [PREV build dir]`: per country the main-line track
  and the part lines use, every unused stretch (km, names, tags, nearby stations, the relations it is in) and every line
  with its track's and stations' tags. The regional audits of 2026-09-28 worked from it.

## Fixes without a rebuild: overrides, stable ids, incremental tiles

`tools/world/ref/overrides.json` holds hand-checked corrections that assemble.py applies to the lines before anything
else (schema at the top of assemble.py):

```
{"lines": [{"note": "why", "match": <OSM relation id of a route of a world line> | "match_cn": "<native name>|<kind>",
            "merge": [relation ids | "<native>|<kind>"], "stops": ["<station name>", ...], "loop": 0|1,
            "set": {"<line field index>": value}, "drop": true}],
 "logos": {key: {name, url}},
 "apart": [{"note": "why", "box": [west, south, east, north], "except": [[name, lon, lat, lon, lat]]}]}
```

`match` finds a world line by any of its route relations (build/world/sources.json); `match_cn` every China line of
that native name and kind. `merge` folds lines into it (stops continue its list where they meet it, else a branch; track
and km added), `stops` sets its main stop list by English or native station names among its (and the merged lines')
stations and clears its branches (the entry is skipped when a name is not there), `loop` sets field 8, `set` sets
fields, `drop` hides the line. `apart` names the cities where urban stations of one name over 150 m apart are different
stations (New York's three 28th Streets), not an interchange; `except` lists the pairs that are one.

`tools/world/ref/colours.json` holds official line colours where OpenStreetMap has another or none: `{relation id: [colour,
line, source]}`, from the operators' timetable feeds (GTFS `route_color`) or English Wikipedia's tables of a system's lines.

`tools/world/ref/names.json` holds English line names set by hand, by the line's first relation id (Japan's: long vowels with
macrons, no service words left over from OSM, "(Local)" / "(Rapid)" where a line has both).

`tools/world/names.py` tidies the English names of lines: working titles ("Linia kolejowa nr 7: A – B" is "Line 7: A – B"), letters left
hanging, numbers given twice, the railways' own train numbers. Run as a script it lists what it would change.

**Stable ids.** `assemble.py --prev <previous build dir>` keeps the ids of that build (its `build/ids.json`: per id the
key it was matched by, the shard table): a world line keeps its id by its OSM route relations (most in common), then by
native name + kind + terminal names, then by the only line of that name and kind; a station by native name within 300 m
(unnamed: 30 m); always within the same country. Ids nothing takes become **tombstones**, kept in their shard:
line `['', '', '', '', '', -1, [], [], 0, 0, 1, '', -1, '', '']` (hidden, no city, no country), station
`['', '', 0, 0, '', [], [], -1, -1]`; the search index, the stats and the tiles leave them out, and the site's country and
city views never list them (they filter lines by country / city). New lines and stations get ids after the last ones,
in one more shard per country, named `<iso><n>.json` after the country's others (so `countryShards()` finds it), appended
to the shard table. `nLines` / `nStations` count tombstones too; `stats` do not. Without `--prev` (or to start over)
ids are positional, by country then build order, as before.

**Withdrawing a line without a rebuild** (`tools/withdraw.py <line id> ...`, on the deployed tree): tombstones the lines and
their own stations in the shards, updates the search index, stats and counts, and rewrites only the tile chunks around them
(one new `rail_<n>.bin`, manifest updated). Add the same lines' relations to `drops.json` so the next build agrees.

**Incremental update** (`tools/update.py PREV OUT`, one-line fixes in about a minute):

```
tools/world/assemble.py --lean build/lean --prev PREV/build ...   way lists from build/lean (no geometry pickles loaded)
                                                                   -> OUT/data/*.json, OUT/build/{full.json, ids.json, lines.pickle}
tools/make_tiles.py OUT/build/full.json OUT/build/lines.pickle OUT/data --store build/lean/store
                    --prev PREV/build/tiles.cache PREV/data --cache OUT/build/tiles.cache
```

The store is the rail network index make_tiles builds (flat node arrays of all ways, the cell grid; about 800 MB of
memory-mapped `.npy`), saved by a full run with `--store`. `tiles.cache` keeps each line's routing results (gap routes,
joins, end cuts) under a digest of everything the stage reads for that line, and each chunk's digest (the simplified
geometry, properties and labels of its features at each zoom, its stations): a run with `--prev` routes only lines
whose inputs changed, encodes only chunks whose digest changed, copies the other chunks byte for byte and writes only
the `.bin` files holding a new, changed or removed chunk, under new names (`rail_<n>.bin` after the last). Decoded
tiles are those a full run makes from the same `full.json`.

## Raw pickle (`extract_world.py`)

```
relations {rid: {'tags': {...all tags}, 'members': [(type 'n'|'w'|'r', ref, role)]}}   type=route / route_master
ways      {wid: (tags subset, coords float64[N,2] (lon, lat), refs int64[N])}           railway=rail|light_rail|subway|tram|monorail|narrow_gauge|funicular
stations  {nid: (lon, lat, tags subset)}   railway=station|halt|stop|tram_stop|platform, rail public_transport nodes, rail route member nodes;
          {10**12 + wid: ...}                stations mapped only as an area (way), at its centre, when no station node of that name is within 300 m
places    {nid: (lon, lat, place, name, name:en, population)}                            place=city|town
```

## Records (build/world/network.json uses these with local ids; country as ISO code string)

line (list):
```
0 kind       h high-speed · r conventional/regional intercity · m metro · s suburban/commuter · l light rail/monorail · t tram · f funicular
1 native     name in the local language (as mapped, cleaned of route descriptions)
2 en         English / Latin name (name:en, else Latin name, else transliteration); may equal native
3 ref        short line code ("1", "S3", "RE 1", "ICE 4") or ''
4 colour     "#RRGGBB" or ''
5 city       city id or -1 (urban kinds only)
6 stations   station ids in running order (main route)
7 branches   [[station ids], ...]
8 loop       1 if a loop
9 km         length in km (int) or 0
10 hidden    always 0 in shipped data (assemble drops hidden lines)
11 label     short text drawn along the track for intercity lines ('' -> en)
12 country   country id (index into countries) — ISO code string in build/world/network.json
13 operator  display name of the operator / network ("Deutsche Bahn", "MTR") or ''
14 logo      logo key: "wd:Q123" (Wikidata item whose P154 logo the page fetches) | key of data/logos.json | ''
```
station (list):
```
0 native, 1 en, 2 lon, 3 lat, 4 kind (main kind at this node, same letters), 5 line ids, 6 transfer station ids (nearby,
linked), 7 complex main station id or -1, 8 country id (ISO string in build/world/network.json)
```
city: `0 native, 1 en, 2 lon, 3 lat, 4 population, 5 number of urban lines, 6 country id, 7 logo key`

country (data/index.json only): `0 ISO code, 1 English name, 2 native name, 3 intercity lines, 4 urban lines, 5 cities with urban rail, 6 bbox [w, s, e, n]`

## Files the site loads

- `data/index.json` (at start): `{v: 2, date, stats: {urban, intercity, stations, cities, countries}, countries: [...], cities: [...], shards: [[file, lineStart, lineCount, stationStart, stationCount], ...], nLines, nStations,
  tourist: {lines: [[lineId, kind, cityId, countryId]], stations: [ids only tourist lines call at], n: how many of those stats.stations counts}}`.
  Stats and counts include the tourist lines; the site takes them off while "Tourist and heritage" is switched off.
  Line and station ids are global and contiguous per shard: id -> shard by the ranges.
- `data/news.json` (at start): `{from, until, items: [[lineId, title, place, what, colour, badge]]}`, the "Just opened" card, shown
  between the two times. `tools/monthly.sh --deploy` empties it; `tools/news.py` fills it when lines or stations have just opened.
- `data/net/<file>.json` (on demand): `{l0, s0, lines: [...], stations: [...]}` — ids `l0 + i`, `s0 + i`.
  One country per shard (large countries split into several). A line lives in the shard of the country
  most of its stations are in; its stations, and lines at its stations, may be in other shards.
- `data/search.json` (on first search): `{l: [[lineId, en, native, ref, cityId, kind, countryId]], s: [[stationId, en ('' if same as native), native, kind, nLines, countryId]]}`.
- `data/manifest.json` + `data/tiles/*.bin`: vector tiles (below).
- `data/logos.json`: `{key: {name, url}}` hand-checked logos (China), plus an entry for every `"wd:Q…"` key the lines and
  cities use, resolved at build time by assemble.py from the `tools/world/wikidata.py` caches (the item's Commons logo, the
  file `tools/world/ref/operators.json` gives it, its English or native-language Wikipedia infobox logo, else its parent
  company's); `{name, wiki}` when only the article is known and was not looked up (hand-checked `{name, wiki}` entries get
  the `url` of that article's infobox logo when it was). The world builder gives a line a `wd:` key only when one of these
  exists, so the site makes no Wikidata calls for them. Which item a line's operator is: its operator / network / brand
  tags (and its route master's), the operator its stations name, the curated names and national operators of
  `ref/operators.json`, then the logo most of its network's (or city's) lines show, or the trains at its stations show.

## Names, operators and colours by hand

- `ref/opnames.json`: operators as they are called today, by the name in OSM (former and parent companies, non-Latin names)
- `ref/logos.json`: logos by operator or city and country; `ref/colours.json`: official line colours by OSM relation, with the source
- `fixnames.py`: tidies line and station names as they come out of OSM (street types, route numbers, stray capitals)

## Tiles

Layers and properties:
- `rail`: `l` primary line id · `ls` "|id|id|" all lines on the track · `k` kind · `c` colour and `r` badge text (urban) ·
  `nm` / `nz` line name for labels (intercity, z5–11; nz = native)
- `stn`: `i` id · `n` English name · `z` native name · `k` kind · `x` lines at the complex · `c` ring colour · `rk` rank 0–13 ·
  `ls` line ids · `ks` kinds at this node · `kc` kinds at the complex · `cx` complex main id · `rep` 1 on the complex's main station
- `rail`, z10+: `o` `w` a strand's place right of the feature's direction and its width, both in strand widths (the site's `RB`
  says how wide one is) · `m` 1 on a strand several lines share (drawn a
  little thicker; one feature per kind of train, on top of each other) · `b` its lines' badges, "ref~hex,ref~hex,+N" · `nn` name of
  the network, for labels along shared track
- `stn`, z10+, on a ribbon: `ca` the ribbon's direction in degrees from north, `cl` `ch` where the strands that call there begin and
  end across it: the site draws a capsule across them
- `link`, z12: straight links between the dots of one station that are under 120 m apart, `a` `b` their kinds, `ga` `gb` their network sets, `cx` the complex
- `v` 1 on both: only tourist lines use the track / call at the station (absent otherwise)
- `g` on both: index into the manifest's `netsets`, the networks (operators) whose lines use the track / call at the station;
  `c2` / `r2` colour and badge of the next line on the track, for when the first one's network is hidden

What is drawn (make_tiles.py):
- **One track per line.** OSM maps every track of a railway, a line is drawn once: `ends()` walks each line's stop lists along
  its own tracks, reusing the track already walked, and keeps that path; the second track, sidings and station throats go. A
  stretch far from it (over 400 m apart for 1.5 km or so: a one-way loop, a branch) stays.
- **One track for lines that look the same.** `one_track.py` puts lines of one kind and colour that run within 30 m of each other
  on the track of the most important of them. A second run (`mix`) does the same for lines of any look that run beside each other
  for 800 m or more.
- **Ribbons.** `ribbons.py` then cleans that network up (stubs, links that lead back, second ways through a station's points,
  ends a few cm apart, loose ends), leads each line to the dots of its stations, and gives each strand on a track its place: same
  order and width all along, easing over where a strand joins or leaves.
- **Shared track.** `shared.py` groups the railway lines that run on the same OSM track (two lines share at least 1 km and 5% of the
  shorter one) into systems; the lines of one system on a track are one strand. Groups of suburban lines with track of their own, and
  the networks in `METRO` there, keep a strand per colour, as metros and light rail do; trams on a track are one strand. A strand has
  the colour of its network: the one most of its lines have, else that of its logo (`tools/world/netcolours.py` writes
  `ref/netcolours.json`). A line that hardly shares track keeps its own colour. assemble.py gives the same colour to a
  railway's trains that have none of their own (kinds h r s), as the railway publishes no line colours; "<network>|h" in
  "set" is for its high-speed lines alone (China's stay in the site's blue).
- **Lines reach their stops.** build_world.py `no_rails()` takes tram and light rail stops off a line where OSM has no rails of
  their kind within 400 m any more (a route cut short for works or for good), and `fill_urban()` draws the track between two stops
  that the route relation leaves out. Here, `onto()` leads a railway line to each of its stops that is over 250 m from its track, by
  the shortest way on the rail network (a break in the mapped track of up to 600 m is crossed straight), and a line that
  passes its station at 250-900 m (London's Stratford International) gets a dot of that station on its own track (`aside()`).
  Ways a relation still lists that its trains no longer use: `ref/nodes.json` `ways_off`.
- **Turning loops** at the ends of tram and light rail lines are drawn where OSM has them (`TURN`).
- **Station dots on the lines.** `centre()` moves each dot onto the nearest drawn track of its own lines (at most 250 m), to the
  crossing of two lines where there is one.

`manifest.json` also has `nets` `[[name, logo key, country id, lines]]`, `netkeys` (a stable key per network, what the site keeps in
localStorage) and `netsets` (lists of indexes into `nets`).

Archive: each file is a sequence of chunks, each `"TPK1" + uint32 n + n × (uint32 key, uint32 off, uint32 len) + gzipped MVTs`,
key `(z << 26) | (x << 13) | y`. `manifest.json`: `{rail: {minzoom: 3, maxzoom: 12, lowmax: 7, lz: 3, rz: 6, chunks: {key: [file, offset, length]}}}`.
Chunk key: z <= lowmax -> `"L" + (x >> (z - lz)) + "_" + (y >> (z - lz))`; otherwise `(x >> (z - rz)) + "_" + (y >> (z - rz))`.

## Proposed changes (frontend)

All optional and backward compatible; the site works without them.

- **station 9 `members`** (new, optional): on a complex's main station only, the ids of every station in the complex,
  itself included. Members can sit in other shards than their main station (129 of them on the China fixture). Without
  this list the site finds members only in shards it has loaded anyway (for the station's own lines and transfers, which
  covered every case tried on the China fixture, but nothing guarantees it); with it, the members are loaded directly.
- **Shard file names** (already what `assemble.py` writes; please keep it): `<lowercase ISO code>.json`, or
  `<code>0.json`, `<code>1.json`… when a country is split. The site finds a country's shards by name: the country and
  city views load them to list the lines, and China's station ids (from the `cn*.json` shards) get the China Railway icon.
- **`data/logos.json`** entries may be `{name, wiki}` instead of `{name, url}`: the logo is read from that English
  Wikipedia article's infobox at runtime (the 26 Chinese cities whose logos the old site looked up that way).

## Accepted changes (v2.1, coordinator)

- a complex holds one station under one name (or names with a word in common, or "Hauptbahnhof" and the like): `places()` in
  assemble.py makes stations that only stand near each other (Ariake, Kokusai-Tenjijo) stations of their own, each listed as
  the other's connection.
- **station 9 `members`** (proposed above) is accepted: assemble.py writes it on every complex main station.
- **Shard file names** stay `<iso>.json` / `<iso><n>.json`.
- **`data/logos.json` `{name, wiki}`** entries are accepted.
- **Tile property `b`** on `stn` features: the second line for the "Both" label mode = the native name when it is not
  Latin script and differs from `n`, else ''. The site shows `n` + `b` in Both mode (falls back to `z` when `b` is absent).
- **Manifest `groups`** (optional; the tile generator may add it): `rail.groups = [[zmin, zmax, az], ...]` covering
  minzoom..maxzoom. For zoom z in group g, the chunk key is `"g" + g + "_" + (x >> (z - az)) + "_" + (y >> (z - az))`.
  Without `groups` the lz/rz scheme above applies. `rail.minzoom` may drop below 3 (e.g. 1) for low-zoom overview tiles.
- **Range requests**: the site fetches a chunk with `Range: bytes=off-(off+len-1)` and falls back to the whole file when
  the server answers 200 (GitHub Pages answers 206; python http.server answers 200).
