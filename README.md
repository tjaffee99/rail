# Rail Atlas

Interactive map of every passenger rail line in the world: high-speed and conventional
railways, metro, suburban rail, light rail, trams and funiculars, from OpenStreetMap.
Intended to be served at <https://trains.theojaffee.net>.

A fully static site: no build step, no API keys.

```
index.html          page shell
style.css           UI styles (light + dark)
app.js              map style, search, country / city / line / station panels
signs.js            line signs: each network's own rings, discs, squares, roundels (see Line signs)
classic.js, .css    Classic mode: the map as a New York subway map (loaded when it is switched on)
favicon.svg
vendor/             MapLibre GL JS 5.24.0 and mapbox-gl-rtl-text 0.3.0 (self-hosted)
data/index.json     totals, countries, cities and the shard table (loaded at start)
data/net/*.json     lines and stations, one file per country or part of one (loaded when a view needs them)
data/search.json    names for search (loaded when the search box is first used)
data/logos.json     hand-checked operator logos (China)
data/manifest.json  index into the rail tile chunks
data/tiles/*.bin    rail vector tiles (z0–12), packed into chunk files
data/logos/          the site's own copies of the main operators' logos, and where each is from (SOURCES.tsv)
data/signs/          the Shinkansen's station signs, one per JR company (Wikimedia Commons, "Shinkansen jre.svg" …)
data/glyphs/        label glyphs: Noto Sans, and Inter Display for Classic mode (Latin/Greek/punctuation ranges)
CNAME               trains.theojaffee.net
tools/              data pipeline (tools/world/FORMAT.md describes every file above)
```

The page starts with `data/manifest.json` and `data/index.json` only: the home panel (world
totals) comes from the index. A country, city, line or
station view loads the network shards it needs (a line brings in its stations, the lines at
those stations and their transfers), and so do map clicks and the route bullets under station
labels; on phones, shards no view has used for a while are dropped again. Rail tiles are read
from the chunk files by HTTP range request (a server that ignores ranges gets asked for whole
files instead). Below zoom 3 each city with urban rail is also drawn as a dot.

Rail station names win every label collision on the map (MapLibre places the top layers' symbols
first, so the base map's labels sit below them), one per station complex, by rank: the biggest
hubs from the world view, more as you zoom in. Road numbers only appear from zoom 12, small and grey.

The base map (streets, buildings, water, parks, place and POI labels, worldwide,
zoom 0–14 overzoomed to 19) streams from [OpenFreeMap](https://openfreemap.org),
which is free and needs no key. Glyph ranges not bundled locally (Cyrillic, Thai, Arabic,
etc.) also come from OpenFreeMap; Chinese, Japanese and Korean use the system font, and
Arabic and Hebrew labels are shaped by the RTL text plugin, fetched only once such a label
is on screen. Labels can be shown in English, in the local language, or both.

The list in the menu is key and switches in one: each kind of rail (tourist lines are one of them) with its colour and
an on/off switch; "Networks" below it shows and hides
operators (NYC Subway, LIRR, Amtrak…), listing those on the map at the moment. Both are remembered in the browser. The
location button goes to where you are. On phones the panel starts hidden, and a tapped station or line opens as a small
card that a tap or a swipe up unfolds. The sheet follows the finger: half the screen, then nearly all of it; pulled down from
the top of its list it goes back to the card, and off the screen. Dragging the map puts it down to the card. A station with
several dots opens at the dot that was tapped, under that dot's name.

An update that adds something just opened also shows a "Just opened" card (`data/news.json`, written by `tools/news.py`)
for 24 hours.

The data files keep their names between updates, so the page asks for them by the version of the map it belongs to
(`?v=`, made from `data/manifest.json` and `data/index.json`), checks every tile chunk it reads, and loads again when there
is a newer map: on coming back to it after five minutes or more, or when a chunk is not what it should be.

Networks switched off in the Networks view stay off between visits (`ra-off` in the browser's storage); while any are, a chip on the
map says how many, and brings them back. A click on lines drawn side by side as a ribbon lists all of them.

The map position and the open view are kept in the URL (`#view=zoom/lat/lng&line=<id>-<name>`,
or `stn=`, `city=`, `cc=<ISO code>`), so links are shareable; each view is a browser history
entry, so Back and Forward work. A link whose id no longer matches its name (after a data
rebuild) is looked up by the name.

Search (`data/search.json`, loaded on first use and indexed a slice at a time) matches names in
any script word by word, folds common abbreviations ("Hbf", "HB", "St", "Stn"), and ranks
results by how well they match and how much the place matters: a station by its lines, a city
by its population, then lines. Countries are also found by their own names ("Deutschland", "日本").

## Data curation

This is a passenger rail atlas, built from OpenStreetMap by four scripts in `tools/`:

1. `extract_osm.py` reads the China extract (mainland, Hong Kong, Macau) from
   <https://download.openstreetmap.fr/extracts/asia/china-latest.osm.pbf> and keeps the rail
   route relations, rail ways, station nodes and city places.
2. `build_network.py` turns those into lines, stations and cities. Urban lines come from
   route masters (one line per master, branches kept). Intercity lines come from
   `route=railway` relations; their stops are the relation's stations plus passenger stations
   on the line's own track. A station only counts if the nearest main-line track is the line's
   own, so a line passing over or beside another line's station doesn't pick it up. Stations
   with no open track nearby (lines still under construction) are left out. Relations often
   miss stretches of their own line, so each line is extended along connected track that
   carries its name.
3. `curate.py` cleans `data/network.json` in place (below).
   `line_ends.py` then runs railways on to the city they are named after, over the track they share.
4. `make_tiles.py` draws each listed line's track and packs the vector tiles. If a line has no
   track of its own between two stops, it is routed along the rail network (shortest path)
   and that track is drawn as part of the line (e.g. Beijing–Hong Kong between Lushan and
   Nanchang East). Any pieces of a line still apart are joined along the rail network
   (station tracks included); a piece that can't be joined and has no station is dropped.
   Track shared by a high-speed and a conventional line is coloured by its own OSM tags.

- **Removed:** freight-only railways (list in `tools/names.py`, from news and Wikipedia
  research; the low-confidence ones are marked), port, mine and coal branches, depot and
  yard tracks (动车段/动车所/走行线), bridges mapped as lines (特大桥), connectors and reversing
  spurs (联络线/疏解线/直通线/立折线), unnamed industrial track, lines outside China, duplicate relations (e.g. Batong Line,
  now part of Line 1), and stubs with fewer than two mapped stops. Their track is not drawn.
- **Stop order:** lists that OSM has out of order are re-sequenced, and intercity lines are
  listed in the order their name reads (Beijing–Shanghai starts at Beijing).
- **Station complexes:** a railway station and the metro stations built into it (OSM
  transfers, or metro within 400 m) are one place, with one label, one panel and all lines.
- **Station names:** one spelling per station (e.g. "Fangshandong" and "Fangshan East" both become
  "Fangshan East").
- **English names:** hand-checked names for high-speed, trunk and named urban lines
  (`tools/names.py`); "N号线" becomes "Line N"; auto-romanised pinyin is re-spelled word by
  word.

```
pip install osmium numpy shapely jieba pypinyin mapbox-vector-tile protobuf
curl -LO https://download.openstreetmap.fr/extracts/asia/china-latest.osm.pbf   # ~1.8 GB
python3 tools/extract_osm.py china-latest.osm.pbf raw.pickle                     # ~15 min
python3 tools/build_network.py raw.pickle geometry.pickle
python3 tools/curate.py -v      # -v lists every removed line and why
python3 tools/make_tiles.py geometry.pickle
```

## Operator logos

Each line names its operator and a logo key (cities have one too). A key like `wd:Q…` is a
Wikidata item: the page asks the Wikidata Query Service for the logo images (P154) of up to
40 items at once and shows 120 px thumbnails from Wikimedia Commons. Intercity lines show
their operator's logo in lists (a high-speed / rail badge when there is none). Other keys are entries of `data/logos.json`,
hand-checked logos of China's operators: a Wikimedia image URL, or the English Wikipedia
article whose infobox logo is used. The main operators' logos that are free files on Commons have a copy in `data/logos`
(named after the key, `:` as `_`, or `c_` / `w_` and the MD5 of the file's name on Commons / on the Wikipedia that shows it under fair use, as this noncommercial site does, or `x_` and the MD5 of the address for one from the operator's own site; `SOURCES.tsv` says where each is from; `tools/logo_urls.py` puts the path into `data/logos.json` as `file`). Looked-up logos are cached in the browser for 30 days,
and any logo that fails to load is simply left out. A wide logo has a square or round mark in its place where there is one
(`tools/world/ref/square.json`, applied by `tools/logo_urls.py`; `sq` in `logos.json` marks those that suit a square tile). China Railway's logo is the rail station
icon in China; elsewhere the fallback icon is a drawn train.

Every station on the map is a dot. The selected one gets a pin with a panel for each operator (`pinPanels`, `brand` and
`panelArt` in `app.js`): a logo of one colour is drawn white on that colour, one with a background of its own fills its panel,
any other stands on white. All high-speed lines in Japan share one panel, the Shinkansen's sign; in Germany S-Bahn and U-Bahn
stand for their operators, in Britain National Rail. For the pixels the page needs pictures with CORS headers, so
`tools/logo_urls.py` adds the direct addresses of bitmap logos to `data/logos.json` (`map`). Each panel is a button: it shows its
operator's whole network in full colour, the rest of the map faint, and lists its lines (`showNetwork`, `focus`). All of a station's operators are on the pin at once, in rows of up to four; it waits up to 0.7 s for their logos so that it comes up whole, and an operator goes by its name only if it has no logo or the logo can't be had.

An intercity line's badge in the panels is its train's brand where it has one (`TRAINS`: ICE, TGV, Eurostar), else its
operator's logo, or a train brand's (`TRAINS`, `b:ICE` in `logos.json`); the short name (`netTag`) is for those without one.
`tools/world/ref/logos.json` is the hand-checked list of logos that Wikidata has no answer for, by operator and country.

The map's sources and credits are on the About page in the menu (`renderAbout`).

## Busy stations

Railway and tram lines that share track in real life are one line on the map, in their network's colour; clicking it lists them
("5 Lines"). `tools/shared.py` works out which do. What has its own track stays apart (the Shinkansen beside the JR lines), and metros,
light rail and suburban lines known by their colour (S-Bahn Berlin, the RER, London Overground) keep their colours and run side by
side as a ribbon, each strand the same width and in the same order all along (`tools/ribbons.py`).
Small badges on a shared track name its lines in their own colours. A suburban line keeps its own colour there whatever expresses run over it, and in
Japan every line is a strand in its own colour (the Chūō line's orange beside the yellow local), with the expresses on it.
A station's marker is one capsule across the lines that stop there, and markers of one station less than 120 m apart are joined by a short link.
Zoomed out the trains of a kind are one line. Under a busy station's name are its networks' logos, and from zoom 16 its lines.
Selecting a station fades every line that doesn't stop there.

## Line signs

`signs.js` draws a line's letter or number the way its network does: a ring for Tokyo Metro, a bordered square for JR East, a
disc in New York and Paris, a pill for a German S-Bahn, a roundel in London. `RULES` lists the networks by country; the others
get a rounded box. The same pictures serve as badges in the panels, as icons along the lines and, from zoom 14, as the row of
signs under a station's name. Lines known by a colour are a disc of it. In dark mode colours too dark for the map are
lightened (`lift`, `lifted` in `app.js`).

## Classic mode

Searching "classic" (or "subway map", "vignelli") offers Classic mode, an easter egg: cream streets, flat water, and from
zoom 11 bold bands side by side, with a black dot where a line stops. `classic.js` changes the style that
`app.js` builds and draws the bands from the map's own tiles; `classic.css` restyles the panel. The choice is kept in the
browser, and the menu has a row to go back.

## Run locally

```
python3 -m http.server 8000   # then open http://localhost:8000
```

## Deploying

Served by GitHub Pages from the `main` branch (root). The `CNAME` file sets the
custom domain; DNS has a `CNAME chinarail -> tjaffee99.github.io` record.
Push to `main` and the site updates within a minute or two.
