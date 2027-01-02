#!/bin/bash
# Full rebuild from the latest OpenStreetMap planet and the day diffs since, into a work directory; then review and
# deploy. Run when tools/daily_check.py found something that changes the map (tools/world/FORMAT.md "Daily check").
#
#   tools/monthly.sh WORK [planet-YYMMDD.osm.pbf]      build into WORK (about 4 h; ~25 GB disk, ~12 GB RAM)
#   python3 tools/diff_site.py data WORK/out/data WORK/report.md     (run by the script: what the rebuild changes)
#   tools/monthly.sh WORK --deploy                     copy WORK/out/data into data/, save state/ids.json.gz
#
# Every step skips what it already made, so a stopped run starts again where it stopped (delete a step's output to redo
# it). The planet is streamed twice through osmium filters (tools/world/FORMAT.md "Pipeline") and never stored.
# Needs: apt osmium-tool; pip osmium numpy scipy shapely mapbox-vector-tile geonamescache anyascii indic_transliteration
# pythainlp pykakasi pypinyin jieba (jieba builds from source: pip install --ignore-installed setuptools wheel first, then
# pip install --no-build-isolation jieba).
set -euo pipefail
REPO=$(cd "$(dirname "$0")/.." && pwd)
W=$(mkdir -p "${1:?usage: tools/monthly.sh WORK [planet file | --deploy]}" && cd "$1" && pwd)
MIRROR=${PLANET_MIRROR:-https://ftpmirror.your.org/pub/openstreetmap/pbf}     # fast; planet.openstreetmap.org throttles
CHINA_URL=https://download.openstreetmap.fr/extracts/asia/china-latest.osm.pbf
CH_URL=https://data.geo.admin.ch/ch.bav.haltestellen-oev/haltestellen-oev/haltestellen-oev_2056_de.csv.zip
export WD_DIR=$W/wd PYTHONHASHSEED=0
log() { echo "[$(date -u +%H:%M:%S)] $*"; }
cd "$REPO"

if [ "${2:-}" = "--deploy" ]; then
  test -f "$W/out/data/index.json" || { echo "no build in $W/out"; exit 1; }
  rm -rf data/net data/tiles; cp -r "$W/out/data/net" "$W/out/data/tiles" data/
  cp "$W/out/data/"{index.json,search.json,manifest.json,logos.json} data/
  mkdir -p state; gzip -9c "$W/out/build/ids.json" > state/ids.json.gz
  python3 tools/daily_check.py index "$W"          # what tools/daily_check.py compares the next days with
  python3 tools/news.py                            # empty: the card of an earlier update has line ids of that build
  git add -A data state tools; log "staged: review git status, then commit and push"; exit 0
fi

if [ -s "$W/merged.pbf" ] && [ -s "$W/DATE" ]; then PLANET=planet-$(tail -c +3 "$W/DATE" | tr -cd 0-9).osm.pbf; else
PLANET=${2:-$(curl -sSf "$MIRROR/" | grep -o 'planet-[0-9]\{6\}\.osm\.pbf"' | sort -u | tail -1 | tr -d '"')}; fi
D=${PLANET#planet-}; D=20${D:0:2}-${D:2:2}-${D:4:2}
log "planet $PLANET ($D), work dir $W"
stream() { python3 tools/world/stream_planet.py "$MIRROR/$PLANET" "$W/ranges" "$@"; }    # resumable ranges, a few in parallel

if [ ! -s "$W/merged.pbf" ] && [ ! -s "$W/planet1.pbf" ]; then
  log "pass 1: rail ways, relations, stations, places"
  stream | bash tools/world/planet_filter.sh "$W/planet1.tmp.pbf" && mv "$W/planet1.tmp.pbf" "$W/planet1.pbf"
fi
[ -s "$W/planet_ids.txt" ] || python3 tools/world/planet_ids.py "$W/planet1.pbf" "$W/planet_ids.txt"
if [ ! -s "$W/merged.pbf" ] && [ ! -s "$W/planet2.pbf" ]; then
  log "pass 2: the nodes of those ways"
  # (getid exits 1 when some ids are not found, e.g. a relation's member node deleted since: not an error here)
  END=$(python3 tools/world/planet_nodes_end.py "$MIRROR/$PLANET")     # the nodes come first: two thirds of the file
  set +e; stream $END | osmium getid -F pbf - -i "$W/planet_ids.txt" --overwrite -o "$W/planet2.tmp.pbf"; st=("${PIPESTATUS[@]}"); set -e
  [ "${st[0]}" = 0 ] && [ "${st[1]}" -le 1 ] && [ -s "$W/planet2.tmp.pbf" ] || { echo "pass 2 failed: ${st[*]}"; exit 1; }
  mv "$W/planet2.tmp.pbf" "$W/planet2.pbf"
fi
[ -s "$W/merged.pbf" ] || osmium merge "$W/planet1.pbf" "$W/planet2.pbf" --overwrite -o "$W/merged.pbf"
# the planet file is up to ten days old: the day diffs since bring it up to date (what opened this week)
echo "$D" > "$W/DATE"
[ -s "$W/APPLIED" ] || { log "day diffs since the planet"; python3 tools/world/apply_days.py "$W" | tee "$W/apply.log"; }
D=$(sed -n 's/^up to date with //p' "$W/apply.log" | tail -1); D=${D:-$(cat "$W/DATE")}; log "OpenStreetMap as of $D"
[ -s "$W/raw_world.pickle" ] || { log "extract"; python3 tools/world/extract_world.py "$W/merged.pbf" "$W/raw_world.pickle"; }
[ -s "$W/relations.json" ] || python3 tools/world/relindex.py "$W/raw_world.pickle" "$W/relations.json"

# where trains really stop: public timetables of the world, Czechia's national one, the station registers of Japan and
# Switzerland -> served.json.gz (build_world.py keeps, adds and drops stations by it); the last one stays when this fails
if [ ! -s "$W/served.json.gz" ]; then
  log "timetables (an hour the first time)"; mkdir -p "$W/gtfs/zip" "$W/ref/ch"
  python3 tools/audit/gtfs.py fetch "$W/gtfs" > "$W/gtfs.log" 2>&1 || echo "  some feeds failed, see $W/gtfs.log"
  Y=$(date -u -d '+20 days' +%Y)
  [ -s "$W/cz$Y.zip" ] || curl -sSf --retry 3 -m 900 -o "$W/cz$Y.zip" "https://portal.cisjr.cz/pub/draha/celostatni/szdc/$Y/JR$Y.ZIP" || true
  if [ -s "$W/cz$Y.zip" ]; then ln -sf "$W/cz$Y.zip" "$W/JR$Y.ZIP"; python3 tools/audit/cisjr.py "$W/JR$Y.ZIP" "$W/raw_world.pickle" "$W/gtfs" || true; fi
  [ -d "$W/ref/N02" ] || { curl -sSf -m 300 -o "$W/ref/N02.zip" https://nlftp.mlit.go.jp/ksj/gml/data/N02/N02-24/N02-24_GML.zip && unzip -qo "$W/ref/N02.zip" -d "$W/ref/N02"; } || true
  [ -s "$W/ref/ch/Betriebspunkt.csv" ] || { curl -sSf -m 300 -o "$W/ref/ch.zip" "$CH_URL" && unzip -qo "$W/ref/ch.zip" -d "$W/ref/ch"; } || true
  python3 tools/audit/evidence.py "$W/gtfs" "$W/ref" "$W/evidence.tsv" && python3 tools/audit/served.py "$W/raw_world.pickle" "$W/evidence.tsv" "$W/served.tmp.json.gz" "$W/gtfs" &&
    mv "$W/served.tmp.json.gz" "$W/served.json.gz" && cp "$W/served.json.gz" state/served.json.gz || echo "  timetable step failed: state/served.json.gz of last month stays"
fi

# the site as it is: its ids (state/ids.json.gz from the last build, else rebuilt from the published data) and lines
if [ ! -s "$W/prev/ids.json" ] || [ state/ids.json.gz -nt "$W/prev/ids.json" ]; then   # (also after a deploy from the same work dir)
  python3 tools/site_state.py data "$W/prev"
  if [ -s state/ids.json.gz ]; then gunzip -c state/ids.json.gz > "$W/prev/ids.json"; fi
fi
[ -f "$W/wd/summary.json" ] || { log "wikidata"; python3 tools/world/wikidata.py "$W/raw_world.pickle" "$W/relations.json" "$W/prev/full.json"; }

if [ ! -s "$W/raw_china.pickle" ]; then
  log "China extract"
  curl -sSf --retry 5 -o "$W/china.pbf" "$CHINA_URL"
  # (filtered first, with everything the objects refer to: 2 minutes instead of 20)
  osmium tags-filter --overwrite -o "$W/china_rail.pbf" "$W/china.pbf" w/railway=rail,light_rail,subway,tram,monorail,narrow_gauge,funicular \
    r/route=railway,train,subway,light_rail,tram,monorail,funicular r/route_master=railway,train,subway,light_rail,tram,monorail,funicular \
    n/railway=station,halt,stop,tram_stop n/public_transport=station,stop_position n/place=city,town
  python3 tools/extract_osm.py "$W/china_rail.pbf" "$W/raw_china.pickle" && rm -f "$W/china.pbf" "$W/china_rail.pbf"
fi
mkdir -p build/china build/world; echo "$D" > build/DATE
# the stations 12306 sells tickets to (state/12306.txt; the last list stays when it cannot be fetched)
curl -sS -m 60 -A "Mozilla/5.0" "https://kyfw.12306.cn/otn/resources/js/framework/station_name.js" | tr '@' '\n' | awk -F'|' 'NF > 5 { gsub(/[ \t]/, "", $2); print $2 }' | sort -u > "$W/12306.txt" || true
[ "$(wc -l < "$W/12306.txt")" -gt 3000 ] && cp "$W/12306.txt" state/12306.txt
# and the halts of the slow trains, which sell their tickets on board (from the timetable feed of China Railway)
[ -s "$W/evidence.tsv" ] && awk -F'\t' '$1 == "gtfs mdb-3796" && $2 == "rail" { print $5 "\t" $3 "\t" $4 }' "$W/evidence.tsv" | sort -u > "$W/slow_cn.txt"
[ -s "$W/slow_cn.txt" ] && [ "$(wc -l < "$W/slow_cn.txt")" -gt 1000 ] && cp "$W/slow_cn.txt" state/slow_trains_cn.txt
if [ ! -s "$W/china.done" ]; then
  log "China network"
  python3 tools/build_network.py "$W/raw_china.pickle" build/china/geometry.pickle && python3 tools/curate.py && python3 tools/line_ends.py "$W/raw_china.pickle" && echo "$D" > "$W/china.done"
fi
if [ ! -s "$W/world.done" ]; then
  log "world network"
  python3 tools/world/build_world.py "$W/raw_world.pickle" build/world --cache "$W/build_world_cache" && echo "$D" > "$W/world.done"
  python3 tools/world/wikidata.py wikilogos build/world/network.json || true
fi
if [ ! -s "$W/tourist.done" ]; then
  log "tourist lines (tools/world/ref/tourist.json: the site's Tourist lines switch)"
  python3 tools/world/build_world.py "$W/raw_world.pickle" build/tourist --tourist && echo "$D" > "$W/tourist.done"
  python3 tools/world/wikidata.py wikilogos build/tourist/network.json || true
fi
if [ ! -s "$W/out/data/manifest.json" ]; then
  rm -rf "$W/out"; log "assemble"
  python3 tools/world/assemble.py --world build/world/network.json build/world/geometry.pickle \
    --tourist build/tourist/network.json build/tourist/geometry.pickle --prev "$W/prev" \
    --out-data "$W/out/data" --out-build "$W/out/build"
  python3 tools/logo_urls.py "$W/out/data/logos.json"
  log "tiles"
  python3 tools/make_tiles.py "$W/out/build/full.json" "$W/out/build/geometry.pickle" "$W/out/data"
  rm -f "$W/out/build/geometry.pickle"
fi
python3 tools/diff_site.py data "$W/out/data" "$W/report.md"
# infill audit: stations on an urban line's track no line stops at (new stations not yet in their route relation; also
# closed or unopened ones): check each, put confirmed ones in tools/world/ref/add_stops.json and rebuild the world step
if [ -s build/world/infill.tsv ]; then
  { echo; echo "## Infill candidates to check ($(cut -f4 build/world/infill.tsv | sort -u | wc -l) stations; tools/world/ref/add_stops.json)"; echo
    awk -F'\t' '{print "- " $5 " " $3 " (node " $4 ") on " $2 " (relation " $1 ")"}' build/world/infill.tsv; } >> "$W/report.md"
fi
# station audit: names that are none, one station twice, stops out of order, lines drawn twice; stations the timetables serve that
# the map lacks, and those it has where no train stops (each: check, then fix the builder or tools/world/ref/*.json)
mkdir -p "$W/audit"
python3 tools/audit/stations.py "$W/out/build/full.json" "$W/audit/stations.json" > "$W/audit/stations.txt" 2>&1 || true
if [ -s "$W/evidence.tsv" ]; then
  python3 tools/audit/score.py "$W/out/build/full.json" "$W/evidence.tsv" > "$W/audit/score.txt" 2>&1 || true
  (cd tools/audit && python3 closed.py "$REPO/build/world" "$W/gtfs" "$W/evidence.tsv") > "$W/audit/closed.txt" 2>&1 || true
  python3 tools/audit/reverse.py build/world/network.json "$W/evidence.tsv" "$W/audit/reverse.tsv" build/world/sources.json > "$W/audit/reverse.txt" 2>&1 || true
  python3 tools/audit/foreign.py "$W/raw_world.pickle" "$W/served.json.gz" build/world/network.json build/world/sources.json > "$W/audit/foreign.txt" 2>&1 || true
  # stops the trains of a line make that our line of that number lacks (-w puts them into ref/add_stops.json; then the world step again)
  python3 tools/audit/line_stops.py build/world "$W/raw_world.pickle" "$W/gtfs" > "$W/audit/line_stops.txt" 2>&1 || true
  python3 tools/audit/openings.py "$W/out/build/full.json" > "$W/audit/openings.txt" 2>&1 || true
fi
{ echo; echo "## Audit (details in $W/audit)"; echo; head -40 "$W/audit/stations.txt" 2>/dev/null; echo; tail -3 "$W/audit/score.txt" 2>/dev/null; echo; head -60 "$W/audit/openings.txt" 2>/dev/null; } >> "$W/report.md"
log "done: review $W/report.md, then tools/monthly.sh $W --deploy"
