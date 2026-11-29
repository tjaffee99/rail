#!/bin/bash
# Monthly full rebuild from the latest OpenStreetMap planet, into a work directory; then review and deploy.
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
export WD_DIR=$W/wd PYTHONHASHSEED=0
log() { echo "[$(date -u +%H:%M:%S)] $*"; }
cd "$REPO"

if [ "${2:-}" = "--deploy" ]; then
  test -f "$W/out/data/index.json" || { echo "no build in $W/out"; exit 1; }
  rm -rf data/net data/tiles; cp -r "$W/out/data/net" "$W/out/data/tiles" data/
  cp "$W/out/data/"{index.json,search.json,manifest.json,logos.json} data/
  mkdir -p state; gzip -9c "$W/out/build/ids.json" > state/ids.json.gz
  git add -A data state tools; log "staged: review git status, then commit and push"; exit 0
fi

PLANET=${2:-$(curl -sSf "$MIRROR/" | grep -o 'planet-[0-9]\{6\}\.osm\.pbf"' | sort -u | tail -1 | tr -d '"')}
D=${PLANET#planet-}; D=20${D:0:2}-${D:2:2}-${D:4:2}
log "planet $PLANET ($D), work dir $W"
stream() { python3 tools/world/stream_planet.py "$MIRROR/$PLANET" "$W/ranges"; }    # resumable ranges, a few in parallel

if [ ! -s "$W/planet1.pbf" ]; then
  log "pass 1: rail ways, relations, stations, places"
  stream | bash tools/world/planet_filter.sh "$W/planet1.tmp.pbf" && mv "$W/planet1.tmp.pbf" "$W/planet1.pbf"
fi
[ -s "$W/planet_ids.txt" ] || python3 tools/world/planet_ids.py "$W/planet1.pbf" "$W/planet_ids.txt"
if [ ! -s "$W/planet2.pbf" ]; then
  log "pass 2: the nodes of those ways"
  # (getid exits 1 when some ids are not found, e.g. a relation's member node deleted since: not an error here)
  set +e; stream | osmium getid -F pbf - -i "$W/planet_ids.txt" --overwrite -o "$W/planet2.tmp.pbf"; st=("${PIPESTATUS[@]}"); set -e
  [ "${st[0]}" = 0 ] && [ "${st[1]}" -le 1 ] && [ -s "$W/planet2.tmp.pbf" ] || { echo "pass 2 failed: ${st[*]}"; exit 1; }
  mv "$W/planet2.tmp.pbf" "$W/planet2.pbf"
fi
[ -s "$W/merged.pbf" ] || osmium merge "$W/planet1.pbf" "$W/planet2.pbf" --overwrite -o "$W/merged.pbf"
[ -s "$W/raw_world.pickle" ] || { log "extract"; python3 tools/world/extract_world.py "$W/merged.pbf" "$W/raw_world.pickle"; }
[ -s "$W/relations.json" ] || python3 tools/world/relindex.py "$W/raw_world.pickle" "$W/relations.json"

# the site as it is: its ids (state/ids.json.gz from the last build, else rebuilt from the published data) and lines
if [ ! -s "$W/prev/ids.json" ]; then
  python3 tools/site_state.py data "$W/prev"
  if [ -s state/ids.json.gz ]; then gunzip -c state/ids.json.gz > "$W/prev/ids.json"; fi
fi
[ -f "$W/wd/summary.json" ] || { log "wikidata"; python3 tools/world/wikidata.py "$W/raw_world.pickle" "$W/relations.json" "$W/prev/full.json"; }

if [ ! -s "$W/raw_china.pickle" ]; then
  log "China extract"
  curl -sSf --retry 5 -o "$W/china.pbf" "$CHINA_URL"
  python3 tools/extract_osm.py "$W/china.pbf" "$W/raw_china.pickle" && rm -f "$W/china.pbf"
fi
mkdir -p build/china build/world; echo "$D" > build/DATE
if [ ! -s "$W/china.done" ]; then
  log "China network"
  python3 tools/build_network.py "$W/raw_china.pickle" build/china/geometry.pickle && python3 tools/curate.py && echo "$D" > "$W/china.done"
fi
if [ ! -s "$W/world.done" ]; then
  log "world network"
  python3 tools/world/build_world.py "$W/raw_world.pickle" build/world --cache "$W/build_world_cache" && echo "$D" > "$W/world.done"
  python3 tools/world/wikidata.py wikilogos build/world/network.json || true
fi
if [ ! -s "$W/out/data/manifest.json" ]; then
  rm -rf "$W/out"; log "assemble"
  python3 tools/world/assemble.py --world build/world/network.json build/world/geometry.pickle --prev "$W/prev" \
    --out-data "$W/out/data" --out-build "$W/out/build"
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
log "done: review $W/report.md, then tools/monthly.sh $W --deploy"
