(() => {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

// ---------------------------------------------------------------- rail tile archive
// The rail network is a pre-built vector tileset packed into a few binary chunk
// files (see data/manifest.json); the base map is streamed from OpenFreeMap.
let manifest = null;
const MAGIC = 0x314b5054;
const chunkCache = new Map(), fileCache = new Map();   // chunks and whole files read lately, most recent last
// a promise from a small cache: made on a miss, moved to the end on a hit, dropped when it fails or grows old
function cached(m, key, max, make) {
  let p = m.get(key);
  if (p) m.delete(key); else p = make().catch(e => { if (m.get(key) === p) m.delete(key); throw e; });
  m.set(key, p);
  while (m.size > max) m.delete(m.keys().next().value);
  return p;
}
function parseChunk(buf, off) {
  const dv = new DataView(buf, off); const n = dv.getUint32(4, true);
  const base = off + 8 + n * 12; const idx = new Map();
  for (let i = 0; i < n; i++) { const o = 8 + i * 12; idx.set(dv.getUint32(o, true), [base + dv.getUint32(o + 4, true), dv.getUint32(o + 8, true)]); }
  return { buf, idx };
}
// whether these bytes are a chunk, whole: its first word is MAGIC, and its tiles fill it to the last byte
function isChunk(buf) {
  if (buf.byteLength < 8) return false;
  const dv = new DataView(buf), n = dv.getUint32(4, true); let end = 8 + n * 12;
  if (dv.getUint32(0, true) !== MAGIC || end > buf.byteLength) return false;
  for (let i = 0; i < n; i++) end = Math.max(end, 8 + n * 12 + dv.getUint32(12 + i * 12, true) + dv.getUint32(16 + i * 12, true));
  return end === buf.byteLength;
}
// The map's files keep their names from one update to the next, so a page opened before an update would read the new ones
// with the old table of contents, and whole regions would come out empty at some zooms. So: every data file is asked
// for by the version of the map it belongs to (dataV, made from the two tables of contents), and the page loads again
// when there is a newer one: looked for when it is returned to after a while, and when a chunk is not what it should be.
let dataV = '', freshAt = 0, freshP = null, freshT = 0;
const ver = file => file + (dataV ? '?v=' + dataV : '');
async function tables() {
  const t = await Promise.all(['data/manifest.json', 'data/index.json'].map(u => fetch(u, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.text(); })));
  let a = 0xdeadbeef, b = 0x41c6ce57;
  for (const x of t) for (let i = 0; i < x.length; i++) { const c = x.charCodeAt(i); a = Math.imul(a ^ c, 2654435761); b = Math.imul(b ^ c, 1597334677); }
  return [t, (a >>> 0).toString(36) + (b >>> 0).toString(36)];
}
function freshen(wait) {
  if (!dataV || freshP || Date.now() - freshAt < wait) return;
  freshAt = Date.now();
  freshP = tables().then(([, v]) => {
    if (v === dataV) return;
    let done = ''; try { done = sessionStorage.getItem('ra-v'); sessionStorage.setItem('ra-v', v); } catch (_) {}
    if (done !== v) location.reload();                       // (once for each version; the address keeps the view and what is open)
  }).catch(() => {}).finally(() => { freshP = null; });
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) freshen(300000); });
addEventListener('pageshow', e => { if (e.persisted) freshen(300000); });
function fetchBuf(url, init) {
  return fetch(url, init).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.arrayBuffer(); });
}
const loadFile = fn => cached(fileCache, fn, 8, () => fetchBuf(ver('data/tiles/' + fn)));
// a chunk is read by its byte range (GitHub Pages answers 206); a server that sends the whole file instead
// (python's http.server) is asked for whole files from then on, and the chunk copied out of the file. The first
// request finds out which it is.
let ranged = null, probe = null;
async function chunkBytes([fn, off, len], cache = 'default') {
  if (ranged === null && probe) await probe.catch(() => {});
  if (ranged !== false) {
    const p = fetch(ver('data/tiles/' + fn), { cache, headers: { Range: `bytes=${off}-${off + len - 1}` } });
    if (ranged === null) probe = p;
    const r = await p;
    if (!r.ok) throw new Error('HTTP ' + r.status);
    if (r.status === 206) { ranged = true; return r.arrayBuffer(); }
    ranged = false;
    cached(fileCache, fn, 8, () => r.arrayBuffer());
  }
  return (await loadFile(fn)).slice(off, off + len);
}
function loadChunk(src, key) {
  const info = manifest[src].chunks[key];
  if (!info) return Promise.resolve(null);
  return cached(chunkCache, src + '/' + key, 64, async () => {
    let buf = await chunkBytes(info);
    if (!isChunk(buf)) buf = await chunkBytes(info, 'reload');        // (the browser's own copy is the wrong one)
    if (isChunk(buf)) return parseChunk(buf, 0);
    freshen(0); clearTimeout(freshT); freshT = setTimeout(() => freshen(0), 60000);
    throw new Error('not a chunk: ' + key);
  });
}
// chunk of a tile (tools/world/FORMAT.md): by zoom group ("g" chunks: the tiles of zooms zmin-zmax under one
// ancestor tile at zoom az); older manifests key low zooms by their ancestor at lz ("L") and the rest at rz
function chunkKey(m, z, x, y) {
  if (m.groups) { const g = m.groups.findIndex(r => z >= r[0] && z <= r[1]), az = m.groups[g][2]; return 'g' + g + '_' + (x >> (z - az)) + '_' + (y >> (z - az)); }
  if (z > m.lowmax) return (x >> (z - m.rz)) + '_' + (y >> (z - m.rz));
  return m.lz == null ? 'low' : 'L' + (x >> (z - m.lz)) + '_' + (y >> (z - m.lz));
}
async function getTile(src, z, x, y) {
  const m = manifest[src];
  if (!m || z < m.minzoom || z > m.maxzoom) return null;
  const ch = await loadChunk(src, chunkKey(m, z, x, y));
  if (!ch) return null;
  const e = ch.idx.get(((z << 26) | (x << 13) | y) >>> 0);
  return e ? new Uint8Array(ch.buf, e[0], e[1]) : null;
}
async function gunzip(u8) {
  if (u8[0] !== 0x1f || u8[1] !== 0x8b) return u8.slice().buffer;
  const s = new Blob([u8]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(s).arrayBuffer();
}
// Glyphs: Latin, Greek and punctuation ranges are served locally; any other
// range (Cyrillic, Thai, Arabic…) comes from OpenFreeMap's Noto Sans. Chinese,
// Japanese and Korean are drawn with the system font (localIdeographFontFamily).
const OFM = 'https://tiles.openfreemap.org';
const GLYPH_RANGES = new Set(['0-255', '256-511', '512-767', '768-1023', '8192-8447', '8448-8703']);
const REMOTE_FONT = { NotoSansMedium: 'Noto Sans Bold', NotoSansRegular: 'Noto Sans Regular', ClassicBold: 'Noto Sans Bold' };
maplibregl.addProtocol('tpg', async (params) => {
  const m = params.url.match(/^tpg:\/\/([^/]+)\/([\d-]+)/);
  if (!m) return { data: new ArrayBuffer(0) };
  const font = decodeURIComponent(m[1]).split(',')[0].trim();
  try {
    if (GLYPH_RANGES.has(m[2])) return { data: await fetchBuf('data/glyphs/' + font + '/' + m[2] + '.pbf') };
    const remote = REMOTE_FONT[font] || 'Noto Sans Regular';
    // a font server that does not answer would hold back every tile with a label in that range
    return { data: await fetchBuf(OFM + '/fonts/' + encodeURIComponent(remote) + '/' + m[2] + '.pbf', { signal: AbortSignal.timeout(10000) }) };
  } catch (_) { return { data: new ArrayBuffer(0) }; }
});
maplibregl.addProtocol('tp', async (params) => {
  const m = params.url.match(/^tp:\/\/(\w+)\/(\d+)\/(\d+)\/(\d+)/);
  const t = await getTile(m[1], +m[2], +m[3], +m[4]);
  return { data: t ? await gunzip(t) : new ArrayBuffer(0) };
});
// Arabic and Hebrew labels need the right-to-left shaping plugin, fetched once such a label shows up
maplibregl.setRTLTextPlugin('vendor/mapbox-gl-rtl-text.js', true).catch(() => {});
// ---------------------------------------------------------------- theme + palette
function isDark() {
  const a = document.documentElement.getAttribute('data-theme');
  if (a === 'dark') return true; if (a === 'light') return false;
  return matchMedia('(prefers-color-scheme: dark)').matches;
}
const PAL = {
  light: { land:'#F2F0EB', urban:'#EAE7E0', water:'#A7D2F2', waterLine:'#8FC3EA', park:'#CDE8C0', reserve:'#DDEEDA', airport:'#E6E4EC', uni:'#EEE6DC',
           road:'#FFFFFF', roadCase:'#D6D1C7', motor:'#FFFFFF', motorCase:'#D2CDC3', roadLow:'#D9D5CC', bnd:'#B0A99E', bnd4:'#C9C3B9', bndGlow:'#DDD7CC',
           hsr:'#2E63D6', rail:'#8657D8', tour:'#B5702F', track:'#BDB7AE', hsrText:'#1F4BB0', railText:'#6A3FC0', casing:'#FFFFFF', label:'#3A3A3C', label2:'#6C6C72', halo:'rgba(255,255,255,0.92)',
           city:'#2C2C2E', town:'#5A5A60', building:'#E3DFD7', buildingEdge:'#D6D1C7', wood:'#DCEAD2', sand:'#EEE8D8', ice:'#FBFBFD', road2:'#FDFBF6', path:'#CFC9BE', poi:'#7A7A80', waterLabel:'#4A7FAE', stnFill:'#FFFFFF', stnStroke:'#2C2C2E', sel:'#0A7AFF', dimOp:0.22 },
  dark:  { land:'#1F2124', urban:'#26282C', water:'#1A3957', waterLine:'#22476B', park:'#1F3829', reserve:'#1D2B22', airport:'#282830', uni:'#2A2724',
           road:'#3A3D43', roadCase:'#2B2D31', motor:'#43464D', motorCase:'#2F3136', roadLow:'#35383D', bnd:'#6E7177', bnd4:'#46494E', bndGlow:'#2C2F33',
           hsr:'#6D98FF', rail:'#AE8BF5', tour:'#B5702F', track:'#55585F', hsrText:'#9DBBFF', railText:'#C7AEFA', casing:'#1E2023', label:'#E9E9EE', label2:'#A1A1A8', halo:'rgba(24,25,28,0.92)',
           city:'#F2F2F7', town:'#C4C4CA', building:'#2B2D31', buildingEdge:'#35383D', wood:'#1E2E23', sand:'#2A2823', ice:'#2C3036', road2:'#36393F', path:'#44474D', poi:'#8E8E95', waterLabel:'#7FA8D0', stnFill:'#FFFFFF', stnStroke:'#101216', sel:'#3D9BFF', dimOp:0.2 }
};
// dark mode: a line colour too dark to see on the dark map (navy, black, maroon) is mixed with white up to this brightness;
// as a function for what is drawn here, and as a style expression for the lines
const BRIGHT = 92;
function lift(hex) {
  if (!isDark() || !/^#[0-9a-f]{6}$/i.test(hex || '')) return hex;
  const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)), y = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2], f = Math.max(0, (BRIGHT - y) / (255 - y));
  return '#' + c.map(v => Math.round(v + (255 - v) * f).toString(16).padStart(2, '0')).join('');
}
function lifted(e) {
  if (!isDark()) return e;
  const v = i => ['at', i, ['var', 'k']], up = i => ['+', v(i), ['*', ['-', 255, v(i)], ['var', 'f']]];
  return ['let', 'k', ['to-rgba', ['to-color', e]], ['let', 'y', ['+', ['*', 0.2126, v(0)], ['*', 0.7152, v(1)], ['*', 0.0722, v(2)]],
    ['let', 'f', ['max', 0, ['/', ['-', BRIGHT, ['var', 'y']], ['-', 255.01, ['var', 'y']]]], ['rgb', up(0), up(1), up(2)]]]];
}
let classic = null;       // Classic mode (classic.js) while it is on
const palette = () => (classic || { PAL }).PAL[isDark() ? 'dark' : 'light'];
let P = palette();

// ---------------------------------------------------------------- state
// the menu's list of rail kinds (key and switches in one: a tap on a row turns it on or off, its colour grey when off): the line kinds each one shows, and its swatch
const MODES = [
  { k: 'h', name: 'High-speed rail', kinds: 'h', sw: 'var(--hsr)' },
  { k: 'r', name: 'Conventional rail', kinds: 'r', sw: 'var(--rail)' },
  { k: 's', name: 'Suburban and commuter', kinds: 's', sw: 'linear-gradient(90deg,#00985F 0 50%,#E2231A 50%)' },
  { k: 'm', name: 'Metro', kinds: 'm', sw: 'linear-gradient(90deg,#E4002B 0 50%,#0057B8 50%)' },
  { k: 'l', name: 'Light rail', kinds: 'l', sw: 'linear-gradient(90deg,#00A3E0 0 50%,#7F3F98 50%)' },
  { k: 't', name: 'Tram', kinds: 'tf', sw: '#3FA34D' },
  { k: 'v', name: 'Tourist and heritage', kinds: '', sw: 'var(--tour)' },   // (lines of any kind: see tourist)
];
const vis = { h: true, r: true, s: true, m: true, l: true, t: true, v: true };
let labelMode = 'both';   // en · both · local (native names)
// lines run for tourists (museum, summit and seasonal excursion lines; index.json "tourist") are a category of their own:
// their switch shows and hides them, whatever kind of rail they are
let tourist = true;
// networks (manifest.json "nets": [name, logo key, country, lines], "netkeys" their lasting names) switched off in the Networks view. A feature's g is a set
// of networks (manifest.json "netsets", the drawn line's first): it goes once all of its networks are off
const netOff = new Set();
let netGone = [], netUnder = [];   // the sets that are hidden; those whose drawn line is, but not another one on that track
function setNets() {
  hiddenChip(); netGone = []; netUnder = []; offKeys = new Set([...netOff].map(i => (manifest.netkeys || [])[i]));
  if (!manifest.nets) return;
  try { netOff.size ? localStorage.setItem('ra-off', JSON.stringify([...netOff].map(i => manifest.netkeys[i]))) : localStorage.removeItem('ra-off'); } catch (_) {}
  if (netOff.size) manifest.netsets.forEach((t, g) => { if (t.every(n => netOff.has(n))) netGone.push(g); else if (netOff.has(t[0])) netUnder.push(g); });
}
// while networks are off the map says so, with a way to have them back: the choice is kept between visits
function hiddenChip() {
  const el = $('#nethid'), off = netOff.size, on = (manifest.nets || []).length - off; el.hidden = !off;
  if (off) el.innerHTML = `<span>${on < off ? (on ? `Only ${plural(on, 'network')} shown` : 'All networks hidden') : `${plural(off, 'network')} hidden`}</span><b>Show all</b>`;
}
const TL = new Map(), TS = new Set();   // tourist line -> [kind, city, country]; stations only such lines call at
const lineOn = i => tourist || !TL.has(i);
// a place's number of lines without the tourist ones, while those are off (f picks the place's own)
const fewer = (n, f) => { if (!tourist) for (const t of TL.values()) if (f(t)) n--; return n; };
const cityLines = ci => fewer(D.cities[ci][5], t => t[1] === ci && !'hr'.includes(t[0]));
const countryLines = (k, urban) => fewer(D.countries[k][urban ? 4 : 3], t => t[2] === k && 'hr'.includes(t[0]) !== urban);
let sel = null;          // selected line id
let selStation = null, selDot = null;      // the station, and which of its dots (its lines, where it has more than one)
let focus = null;         // the network picked on a station's pin: {nets, lines}, drawn in full while the rest is faint
const view = { stack: [] };
let nav = 0;             // bumped by every navigation: a view whose data arrives after the next one started is dropped

// ---------------------------------------------------------------- style
const W = (pairs) => ['interpolate', ['exponential', 1.5], ['zoom'], ...pairs.flat()];
// "Both" labels add the local name only when it is in another script ("Tokyo / 東京", but not "Warsaw Central /
// Warszawa Centralna"): tiles give that second line as b (FORMAT v2.1); older tiles are judged by the first letter
const nonLatin = s => ['let', 'c', ['slice', s, 0, 1], ['all', ['>=', ['var', 'c'], 'ʰ'], ['any', ['<', ['var', 'c'], 'Ḁ'], ['>', ['var', 'c'], 'ỿ']]]];
function nameParts() {
  const n = ['get', 'n'], z = ['get', 'z'];
  if (labelMode === 'en') return [['case', ['==', n, ''], z, n]];
  if (labelMode === 'local') return [z];
  const b = ['coalesce', ['get', 'b'], ['case', ['all', ['!=', z, n], nonLatin(z)], z, '']];
  return [['case', ['==', n, ''], z, n], b];
}
function nameField(bullets = false) {
  const [a, b] = nameParts(), sec = { 'font-scale': 0.86, 'text-color': P.label2 };
  const img = bullets ? ['\n', {}, ['image', ['concat', bullets, ['to-string', ['coalesce', ['get', 'cx'], ['get', 'i']]]]], {}] : [];
  if (!b) return ['format', a, {}, ...img];
  return ['case', ['==', b, ''], ['format', a, {}, ...img], ['format', a, {}, '\n', {}, b, sec, ...img]];
}
// station name with a row of route bullets underneath (image generated on demand: see styleimagemissing)
const nameWithBullets = (few = false) => nameField(few ? 'bn|' : 'bs|');
// POI categories: [OpenMapTiles classes, light label colour, dark label colour]; dot colour = light colour
const POI_COLORS = {
  food: ['#F08A24', '#C8660B', '#F7A95A'], shop: ['#E6A700', '#A87A00', '#F2C94C'], hotel: ['#8E5CE6', '#7443CC', '#B596F2'],
  health: ['#E5484D', '#C53034', '#F07B7F'], edu: ['#9B7652', '#7D5A38', '#C6A27E'], park: ['#35A457', '#1F8440', '#6CCB86'],
  culture: ['#D8508F', '#B53574', '#EC89B7'], transport: ['#2E80E6', '#1C62BA', '#72A9F0'], other: ['#8E8E93', '#6C6C72', '#A1A1A8'],
};
const POI_CAT = ['match', ['get', 'class'],
  ['restaurant', 'fast_food', 'cafe', 'bar', 'beer', 'ice_cream', 'bakery', 'food_court', 'pub'], 'food',
  ['shop', 'grocery', 'clothing_store', 'supermarket', 'mall', 'department_store', 'jewelry', 'books', 'gift', 'shoes', 'hardware', 'mobile_phone', 'electronics', 'furniture', 'convenience', 'alcohol_shop', 'bag', 'cosmetics', 'florist', 'hairdresser', 'optician'], 'shop',
  ['lodging', 'hotel'], 'hotel',
  ['hospital', 'pharmacy', 'doctors', 'dentist', 'clinic', 'veterinary'], 'health',
  ['college', 'school', 'library', 'kindergarten', 'university'], 'edu',
  ['park', 'garden', 'playground', 'zoo', 'campsite', 'golf', 'stadium', 'pitch', 'sports_centre', 'swimming_pool', 'attraction'], 'park',
  ['museum', 'art_gallery', 'theatre', 'cinema', 'music', 'castle', 'monument', 'place_of_worship', 'religion', 'historic', 'arts_centre'], 'culture',
  ['airport', 'harbor', 'ferry_terminal', 'parking', 'fuel', 'car', 'bicycle_rental'], 'transport',
  'other'];
function makePoiDot(color) {
  const s = 13 * DPR; const [c, ctx] = canvas(s, s);
  ctx.beginPath(); ctx.arc(s / 2, s / 2, 5.3 * DPR, 0, 7); ctx.fillStyle = color; ctx.fill();
  ctx.lineWidth = 1.5 * DPR; ctx.strokeStyle = '#FFFFFF'; ctx.stroke();
  ctx.beginPath(); ctx.arc(s / 2, s / 2, 1.7 * DPR, 0, 7); ctx.fillStyle = '#FFFFFF'; ctx.fill();
  return img(c);
}
// base map (OpenMapTiles schema) names
const EN = ['coalesce', ['get', 'name:en'], ['get', 'name_en'], ['get', 'name:latin'], ['get', 'name']];
const LOCAL = ['coalesce', ['get', 'name'], ['get', 'name:latin']];
function baseName(both = true) {
  if (labelMode === 'local') return LOCAL;
  if (labelMode === 'en' || !both) return EN;
  return ['case', ['any', ['==', EN, LOCAL], ['!', nonLatin(LOCAL)]], EN, ['format', EN, {}, '\n', {}, LOCAL, { 'font-scale': 0.86, 'text-color': P.label2 }]];
}
function modeFilter(ks) { return ['in', ['get', 'k'], ['literal', ks]]; }
// line kinds currently switched on (Tram covers funiculars)
const shownKinds = () => MODES.flatMap(m => vis[m.k] ? [...m.kinds] : []);
// a station node is shown when a switched-on mode serves it (ks); a complex label when any mode serves the complex (kc)
// (false, not ['==', 1, 0], which MapLibre would read as a legacy filter and so the whole filter)
const servedBy = (prop, ks) => ks.length ? ['any', ...ks.map(k => ['in', k, ['coalesce', ['get', prop], '']])] : false;
const RB = [[9, 1.3], [12, 2.8], [14, 4.6], [17, 8.6]];          // the width of a ribbon's strand
function buildStyle() {
  const selKey = sel == null ? '|none|' : '|' + sel + '|';
  // a line on shared track whose network is off gives way to the next one's colour and badge
  const under = (v, k, none = v) => netUnder.length ? ['match', ['coalesce', ['get', 'g'], -1], netUnder, ['coalesce', ['get', k + '2'], none], v] : v;
  const calls = sel == null && !focus && selStation != null && D.stations[selStation] ? [...new Set([selStation, ...complexOf(selStation).members].flatMap(m => D.stations[m] ? D.stations[m][5] : []))].filter(lineOn) : [];
  const inStn = calls.length ? ['any', ...calls.map(i => ['in', '|' + i + '|', ['coalesce', ['get', 'ls'], '']])] : null;
  const inNet = sel == null && focus && ['any', ['match', ['coalesce', ['get', 'g'], -1], [-1, ...focus.sets], true, false], ...focus.lines.map(i => ['in', '|' + i + '|', ['coalesce', ['get', 'ls'], '']])];
  // a strand of a ribbon (tools/ribbons.py: lines side by side on one track) is w strand widths wide and o of them to the right
  // of the track; one over another of a different kind (m) is as wide as that
  const rib = ['has', 'w'], at = (ws, z) => { let i = 0; while (i < ws.length - 1 && ws[i + 1][0] <= z) i++; if (i === ws.length - 1 || z <= ws[0][0]) return ws[i][1];
    const [a, v] = ws[i], [b, u] = ws[i + 1]; return v + (u - v) * (1.5 ** (z - a) - 1) / (1.5 ** (b - a) - 1); };
  const wide = (ws, f) => W([...new Set([...ws.map(x => x[0]), ...RB.map(x => x[0])])].sort((a, b) => a - b).map(z => [z, f(at(ws, z), at(RB, z), z)]));
  const thick = ws => wide(ws, (w, b) => { const v = ['case', rib, ['*', b, ['get', 'w']], ['has', 'm'], b * 1.12, w]; return inNet ? ['*', ['case', inNet, 1.5, 1], v] : v; });
  const side = ws => wide(ws, (w, b) => ['*', b, ['coalesce', ['get', 'o'], 0]]);
  const fade = (v, w) => inNet ? ['case', inNet, v, w] : v, dim = sel == null ? inStn ? ['case', inStn, 1, P.dimOp + 0.12] : fade(1, P.dimOp) : P.dimOp;
  const L = [];
  L.push({ id: 'bg', type: 'background', paint: { 'background-color': P.land } });
  // ---- base map: OpenFreeMap / OpenMapTiles
  const B = { source: 'base' };
  const cls = (...c) => ['in', ['get', 'class'], ['literal', c]];
  L.push({ ...B, id: 'landcover', type: 'fill', 'source-layer': 'landcover', filter: cls('wood', 'forest', 'grass', 'wetland', 'sand', 'ice', 'glacier', 'rock'),
    paint: { 'fill-color': ['match', ['get', 'class'], ['wood', 'forest'], P.wood, ['sand', 'rock'], P.sand, ['ice', 'glacier'], P.ice, P.park], 'fill-opacity': ['interpolate', ['linear'], ['zoom'], 3, 0.45, 10, 0.7, 14, 0.85] } });
  L.push({ ...B, id: 'landuse', type: 'fill', 'source-layer': 'landuse', filter: cls('residential', 'suburb', 'neighbourhood', 'commercial', 'industrial', 'retail', 'railway', 'quarry'),
    paint: { 'fill-color': P.urban, 'fill-opacity': ['interpolate', ['linear'], ['zoom'], 4, 0.6, 9, 1, 15, 0.8] } });
  L.push({ ...B, id: 'landuse-civic', type: 'fill', 'source-layer': 'landuse', minzoom: 11, filter: cls('school', 'university', 'college', 'hospital', 'kindergarten', 'stadium', 'pitch', 'cemetery', 'playground', 'zoo', 'theme_park'),
    paint: { 'fill-color': ['match', ['get', 'class'], ['stadium', 'pitch', 'playground', 'zoo', 'theme_park', 'cemetery'], P.park, P.uni] } });
  L.push({ ...B, id: 'park', type: 'fill', 'source-layer': 'park',
    paint: { 'fill-color': ['match', ['get', 'class'], ['national_park', 'nature_reserve', 'protected_area'], P.reserve, P.park], 'fill-opacity': ['interpolate', ['linear'], ['zoom'], 4, 0.5, 10, 0.9] } });
  L.push({ ...B, id: 'aeroway-area', type: 'fill', 'source-layer': 'aeroway', minzoom: 10, filter: ['==', ['geometry-type'], 'Polygon'], paint: { 'fill-color': P.airport } });
  L.push({ ...B, id: 'aeroway-runway', type: 'line', 'source-layer': 'aeroway', minzoom: 11, filter: ['all', ['==', ['geometry-type'], 'LineString'], cls('runway', 'taxiway')],
    paint: { 'line-color': P.roadCase, 'line-width': ['interpolate', ['exponential', 1.5], ['zoom'], 11, ['match', ['get', 'class'], 'runway', 2, 0.5], 17, ['match', ['get', 'class'], 'runway', 40, 10]] } });
  L.push({ ...B, id: 'waterway', type: 'line', 'source-layer': 'waterway', filter: ['any', cls('river', 'canal'), ['>=', ['zoom'], 13]], layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': P.water, 'line-width': ['interpolate', ['exponential', 1.5], ['zoom'], 8, ['match', ['get', 'class'], 'river', 0.8, 0.4], 14, ['match', ['get', 'class'], ['river', 'canal'], 3, 1], 18, ['match', ['get', 'class'], ['river', 'canal'], 12, 3]] } });
  L.push({ ...B, id: 'water', type: 'fill', 'source-layer': 'water', filter: ['!=', ['get', 'brunnel'], 'tunnel'], paint: { 'fill-color': P.water } });
  L.push({ ...B, id: 'building', type: 'fill', 'source-layer': 'building', minzoom: 14,
    paint: { 'fill-color': P.building, 'fill-outline-color': P.buildingEdge, 'fill-opacity': ['interpolate', ['linear'], ['zoom'], 14, 0, 15, 1] } });
  L.push({ ...B, id: 'bnd4', type: 'line', 'source-layer': 'boundary', minzoom: 4, filter: ['all', ['==', ['get', 'admin_level'], 4], ['!=', ['get', 'maritime'], 1]], layout: { 'line-join': 'round' },
    paint: { 'line-color': P.bnd4, 'line-width': W([[4, 0.6], [10, 1.2], [14, 2]]), 'line-dasharray': [3, 2] } });
  const bnd2 = ['all', ['==', ['get', 'admin_level'], 2], ['!=', ['get', 'maritime'], 1]];
  L.push({ ...B, id: 'bnd2-glow', type: 'line', 'source-layer': 'boundary', filter: ['all', bnd2, ['!=', ['get', 'disputed'], 1]], layout: { 'line-join': 'round' },
    paint: { 'line-color': P.bndGlow, 'line-width': W([[3, 3], [10, 8]]), 'line-opacity': 0.55 } });
  L.push({ ...B, id: 'bnd2', type: 'line', 'source-layer': 'boundary', filter: ['all', bnd2, ['!=', ['get', 'disputed'], 1]], layout: { 'line-join': 'round' },
    paint: { 'line-color': P.bnd, 'line-width': W([[3, 0.9], [10, 1.8]]) } });
  L.push({ ...B, id: 'bnd2-disputed', type: 'line', 'source-layer': 'boundary', filter: ['all', bnd2, ['==', ['get', 'disputed'], 1]], layout: { 'line-join': 'round' },
    paint: { 'line-color': P.bnd, 'line-width': W([[3, 0.9], [10, 1.8]]), 'line-dasharray': [2, 2] } });
  // roads (OpenMapTiles 'transportation'; rail classes are left to our own rail tiles)
  const ROADS = ['motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'minor', 'service'];
  const roadW = (stops) => ['interpolate', ['exponential', 1.5], ['zoom'], ...stops.flatMap(([z, m, t, p, s, te, mi, sv]) => [z, ['match', ['get', 'class'], 'motorway', m, 'trunk', t, 'primary', p, 'secondary', s, 'tertiary', te, 'minor', mi, sv]])];
  const roadF = ['all', ['==', ['geometry-type'], 'LineString'], cls(...ROADS)];
  const notTunnel = ['!=', ['get', 'brunnel'], 'tunnel'];
  L.push({ ...B, id: 'path', type: 'line', 'source-layer': 'transportation', minzoom: 14, filter: ['all', cls('path', 'track'), notTunnel],
    paint: { 'line-color': P.path, 'line-width': W([[14, 0.6], [18, 1.8]]), 'line-dasharray': [2, 1.5] } });
  L.push({ ...B, id: 'road-tunnel', type: 'line', 'source-layer': 'transportation', minzoom: 12, filter: ['all', roadF, ['==', ['get', 'brunnel'], 'tunnel']], layout: { 'line-join': 'round' },
    paint: { 'line-color': P.roadCase, 'line-opacity': 0.6, 'line-dasharray': [3, 2], 'line-width': roadW([[12, 1.6, 1.4, 1.2, 1, 0.8, 0.5, 0.3], [18, 18, 16, 15, 13, 12, 10, 5]]) } });
  L.push({ ...B, id: 'road-case', type: 'line', 'source-layer': 'transportation', minzoom: 11, filter: ['all', roadF, notTunnel], layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': ['match', ['get', 'class'], ['motorway', 'trunk'], P.motorCase, P.roadCase], 'line-width': roadW([[11, 3.2, 2.9, 2.6, 2.2, 1.8, 1.2, 0.6], [14, 7, 6.4, 6, 5.2, 4.4, 3.6, 2], [18, 26, 24, 22, 20, 18, 15, 8]]) } });
  L.push({ ...B, id: 'road', type: 'line', 'source-layer': 'transportation', minzoom: 5, filter: ['all', roadF, notTunnel,
      ['any', ['>=', ['zoom'], 11], cls('motorway', 'trunk', 'primary'), ['all', ['>=', ['zoom'], 8], cls('secondary')], ['all', ['>=', ['zoom'], 9.5], cls('tertiary')]]],
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': ['step', ['zoom'], P.roadLow, 11, ['match', ['get', 'class'], ['minor', 'service'], P.road2, ['motorway', 'trunk'], P.motor, P.road]],
      'line-width': roadW([[5, 0.5, 0.4, 0.3, 0.2, 0.2, 0.2, 0.1], [8, 1, 0.9, 0.7, 0.5, 0.4, 0.3, 0.2], [11, 1.6, 1.4, 1.2, 1, 0.8, 0.5, 0.3], [14, 5, 4.6, 4.2, 3.6, 3, 2.4, 1.2], [18, 22, 20, 18, 16, 14, 12, 6]]) } });
  // intercity rail, casings first (a line beside another is not cut by its casing). Track that high-speed and other
  // trains share is a pair of features (pair 1, same geometry): with both kinds shown they run side by side under one
  // casing, high-speed on the right of the pair's direction
  const on = k => vis[k] || tourist ? 'visible' : 'none', both = vis.h && vis.r, pair = ['==', ['get', 'pair'], 1];
  const HW = [[1, 1.3], [3, 1.7], [5, 2.1], [7, 2.4], [9, 2.8], [12, 3.6], [15, 5.2], [18, 7.5]], RW = [[1, 0.65], [3, 0.9], [5, 1.15], [7, 1.45], [9, 1.9], [12, 2.8], [15, 4.4], [18, 6.2]];
  const alone = k => ['all', ['==', ['get', 'k'], k], ['!', rib], ...(both ? [['!', pair]] : [])];
  const half = (ws, s) => wide(ws, (w, b) => ['case', rib, ['*', b, ['get', 'o']], ...(both ? [pair, s * w / 2] : []), 0]);
  L.push({ id: 'rib-case', type: 'line', source: 'rail', 'source-layer': 'rail', minzoom: 9, filter: rib, layout: { 'line-join': 'round', 'line-cap': 'butt' },
    paint: { 'line-color': P.casing, 'line-opacity': dim, 'line-width': W(RB.map(([z, b], i) => [z, ['+', ['*', b, ['get', 'w']], [1.2, 2, 3, 4][i]]])), 'line-offset': side(RB) } });
  L.push({ id: 'rail-r-case', type: 'line', source: 'rail', 'source-layer': 'rail', minzoom: 8, filter: alone('r'), layout: { visibility: on('r'), 'line-join': 'round' },
    paint: { 'line-color': P.casing, 'line-opacity': dim, 'line-width': W([[8, 3], [12, 5], [15, 7.4], [18, 10]]) } });
  L.push({ id: 'rail-p-case', type: 'line', source: 'rail', 'source-layer': 'rail', minzoom: 6, filter: ['all', pair, ['==', ['get', 'k'], 'h']], layout: { visibility: both ? 'visible' : 'none', 'line-join': 'round' },
    paint: { 'line-color': P.casing, 'line-opacity': dim, 'line-width': W(HW.map(([z, w], i) => [z, w + RW[i][1] + [1.2, 1.2, 1.4, 1.6, 2, 2.6, 3.2, 4][i]])),
      'line-offset': W(HW.map(([z, w], i) => [z, (w - RW[i][1]) / 2])) } });
  L.push({ id: 'rail-h-case', type: 'line', source: 'rail', 'source-layer': 'rail', minzoom: 6, filter: alone('h'), layout: { visibility: on('h'), 'line-join': 'round' },
    paint: { 'line-color': P.casing, 'line-opacity': dim, 'line-width': W([[6, 3], [9, 4.6], [12, 6.2], [15, 8.4], [18, 11.5]]) } });
  L.push({ id: 'rail-r', type: 'line', source: 'rail', 'source-layer': 'rail', filter: ['==', ['get', 'k'], 'r'], layout: { visibility: on('r'), 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': lifted(under(['coalesce', ['get', 'c'], P.rail], 'c', P.rail)), 'line-opacity': dim, 'line-width': thick(RW), 'line-offset': half(RW, -1) } });
  L.push({ id: 'rail-h', type: 'line', source: 'rail', 'source-layer': 'rail', filter: ['==', ['get', 'k'], 'h'], layout: { visibility: on('h'), 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': lifted(under(['coalesce', ['get', 'c'], P.hsr], 'c', P.hsr)), 'line-opacity': dim, 'line-width': thick(HW), 'line-offset': half(HW, 1) } });
  // urban rail
  const ucase = { type: 'line', source: 'rail', 'source-layer': 'rail', minzoom: 10, layout: { 'line-join': 'round', 'line-cap': 'round' } };
  // (only for the kinds shown: a hidden suburban line's casing would hide the intercity line on its track)
  L.push(Object.assign({ id: 'u-case', filter: ['all', ['in', ['get', 'k'], ['literal', ['m', 'l', 's', 't']]], ['!', rib]], paint: { 'line-color': P.casing, 'line-opacity': sel == null ? inStn ? ['case', inStn, 0.95, 0.3] : fade(0.95, 0.3) : 0.3, 'line-width': ['interpolate', ['exponential', 1.5], ['zoom'], 10, ['match', ['get', 'k'], 't', 2.8, 'l', 3.6, 4.4], 14, ['match', ['get', 'k'], 't', 5.5, 'l', 7.5, 9], 17, ['match', ['get', 'k'], 't', 9, 'l', 12, 14]] } }, ucase));
  const uline = (id, k, w, extra = {}) => ({ id, type: 'line', source: 'rail', 'source-layer': 'rail', filter: ['==', ['get', 'k'], k], layout: Object.assign({ visibility: on(id === 'u-f' ? 't' : k), 'line-join': 'round', 'line-cap': 'round' }, extra.layout || {}), paint: Object.assign({ 'line-color': lifted(under(['coalesce', ['get', 'c'], P.rail], 'c', P.rail)), 'line-opacity': dim, 'line-width': thick(w), 'line-offset': side(w) }, extra.paint || {}) });
  L.push(uline('u-t', 't', [[9, 0.8], [12, 1.8], [14, 3], [17, 6]]));
  L.push(uline('u-f', 'f', [[11, 1], [14, 2], [17, 4]], { paint: { 'line-dasharray': [1, 1] } }));
  L.push(uline('u-l', 'l', [[8, 0.8], [11, 1.8], [14, 4.4], [17, 8.5]]));
  L.push(uline('u-s', 's', [[7, 0.8], [10, 1.6], [12, 2.8], [14, 4.8], [17, 9.5]]));
  L.push(uline('u-m', 'm', [[7, 0.9], [9, 1.6], [11, 2.6], [12, 3.4], [14, 5.6], [17, 11]]));
  // selected line
  const selF = ['in', selKey, ['get', 'ls']];
  L.push({ id: 'sel-case', type: 'line', source: 'rail', 'source-layer': 'rail', filter: selF, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': P.casing, 'line-width': W([[3, 3.4], [8, 5.6], [12, 8.4], [14, 11], [17, 16]]) } });
  L.push({ id: 'sel-line', type: 'line', source: 'rail', 'source-layer': 'rail', filter: selF, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': sel != null ? lift(lineColor(sel)) : P.sel, 'line-width': W([[3, 1.8], [8, 3.2], [12, 5], [14, 7], [17, 11]]) } });
  // the dots of one station are joined by a white link, as on a subway map
  const linked = ['all', ...['a', 'b'].map(x => servedBy(x, shownKinds())), ...(netGone.length ? ['ga', 'gb'].map(x => ['match', ['get', x], netGone, false, true]) : [])];
  const link = (id, color, w) => ({ id, type: 'line', source: 'rail', 'source-layer': 'link', minzoom: 12.5, filter: linked, layout: { visibility: sel == null ? 'visible' : 'none', 'line-cap': 'round' },
    paint: { 'line-color': color, 'line-width': W(w), 'line-opacity': inStn ? ['case', ['==', ['get', 'cx'], complexOf(selStation).rep], 1, 0.3] : fade(1, 0.3) } });
  L.push(link('link-case', P.stnStroke, [[12, 4], [14, 7.4], [17, 11]]), link('link', P.stnFill, [[12, 1.8], [14, 3.8], [17, 6]]));
  // world overview, below the zoom where the rail tiles show every city's lines: a small dot for every city with a metro or
  // tram network to speak of (the lines are what the overview shows)
  const z0 = Math.max(3, manifest.rail.minzoom), faint = ['interpolate', ['linear'], ['zoom'], z0 - 0.4, 1, z0 + 0.4, 0];
  L.push({ id: 'city-dot', type: 'circle', source: 'cities', maxzoom: z0 + 0.4, filter: ['>=', ['get', 'n'], 15],
    paint: { 'circle-color': P.casing, 'circle-radius': ['interpolate', ['linear'], ['zoom'], 1, ['interpolate', ['linear'], ['get', 'n'], 15, 1.1, 40, 2], z0, ['interpolate', ['linear'], ['get', 'n'], 15, 1.8, 40, 3]],
      'circle-stroke-color': P.label2, 'circle-stroke-width': 1, 'circle-opacity': faint, 'circle-stroke-opacity': faint } });

  // ---- base map labels. MapLibre places symbols from the top layer down, so these go below every rail symbol
  // (rail station names win every collision) and, among themselves, cities are placed first and countries last.
  const halo = { 'text-halo-color': P.halo, 'text-halo-width': 1.5 };
  const waterName = (id, geom, extra) => ({ ...B, id, type: 'symbol', 'source-layer': 'water_name', filter: ['==', ['geometry-type'], geom], ...extra,
    layout: { 'text-field': baseName(), 'text-font': ['NotoSansRegular'], 'text-size': ['match', ['get', 'class'], 'ocean', 14, 'sea', 12.5, 11.5], 'text-max-width': 6, 'text-letter-spacing': 0.08, 'symbol-placement': geom === 'Point' ? 'point' : 'line' },
    paint: { 'text-color': P.waterLabel, ...halo } });
  L.push(waterName('water-name', 'Point', {}));
  L.push(waterName('water-name-line', 'LineString', { minzoom: 10 }));
  L.push({ ...B, id: 'waterway-name', type: 'symbol', 'source-layer': 'waterway', minzoom: 12, filter: cls('river', 'canal'),
    layout: { 'text-field': baseName(), 'text-font': ['NotoSansRegular'], 'text-size': 11, 'symbol-placement': 'line', 'symbol-spacing': 400 },
    paint: { 'text-color': P.waterLabel, ...halo } });
  L.push({ ...B, id: 'road-name', type: 'symbol', 'source-layer': 'transportation_name', minzoom: 13, filter: cls('motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'minor'),
    layout: { 'text-field': baseName(), 'text-font': ['NotoSansRegular'], 'text-size': ['interpolate', ['linear'], ['zoom'], 13, 10, 17, 12.5], 'symbol-placement': 'line', 'symbol-spacing': 350, 'text-max-angle': 30, 'text-padding': 2, 'text-line-height': 1 },
    paint: { 'text-color': P.label2, ...halo } });
  // road numbers: small and grey (China's G/S expressways keep their colours), only once the streets are drawn
  const th = isDark() ? 'D' : 'L';
  L.push({ ...B, id: 'road-shield', type: 'symbol', 'source-layer': 'transportation_name', minzoom: 12,
    filter: ['all', ['has', 'ref'], cls('motorway', 'trunk', 'primary'), ['any', cls('motorway', 'trunk'), ['>=', ['zoom'], 13]]],
    layout: { 'symbol-placement': 'line', 'symbol-spacing': 600, 'icon-rotation-alignment': 'viewport', 'icon-padding': 8,
      'icon-image': ['concat', 'sh|', th, '|', ['match', ['get', 'class'], 'motorway', 'm', 'o'], '|',
        ['let', 'r', ['get', 'ref'], ['slice', ['var', 'r'], 0, ['case', ['>=', ['index-of', ';', ['var', 'r']], 0], ['index-of', ';', ['var', 'r']], ['min', ['length', ['var', 'r']], 7]]]]] },
    paint: { 'icon-opacity': 0.85 } });
  // points of interest: colour-coded by category, label in the same hue (as Apple Maps does)
  const poiF = ['all', ['<=', ['get', 'rank'], ['step', ['zoom'], 3, 16, 12, 17, 30]], ['!', cls('railway', 'bus', 'aerialway')]];
  L.push({ ...B, id: 'poi', type: 'symbol', 'source-layer': 'poi', minzoom: 15, filter: poiF,
    layout: { 'icon-image': ['concat', 'pc|', POI_CAT], 'icon-size': 1, 'text-field': baseName(), 'text-font': ['NotoSansMedium'], 'text-size': 11, 'text-max-width': 8,
      'text-anchor': 'left', 'text-offset': [0.85, 0], 'text-line-height': 1.1, 'text-optional': true, 'symbol-sort-key': ['get', 'rank'], 'text-padding': 3 },
    paint: { 'text-color': ['match', POI_CAT, ...Object.entries(POI_COLORS).flatMap(([k, v]) => [k, isDark() ? v[2] : v[1]]), P.poi], ...halo } });
  L.push({ ...B, id: 'airport', type: 'symbol', 'source-layer': 'aerodrome_label', minzoom: 8, filter: ['has', 'iata'],
    layout: { 'icon-image': 'ap', 'icon-size': ['interpolate', ['linear'], ['zoom'], 8, 0.8, 12, 1], 'text-field': ['step', ['zoom'], ['get', 'iata'], 11, baseName()], 'text-font': ['NotoSansMedium'],
      'text-size': ['interpolate', ['linear'], ['zoom'], 8, 11, 14, 13], 'text-max-width': 8, 'text-anchor': 'left', 'text-offset': [1.05, 0], 'text-optional': true, 'text-padding': 4 },
    paint: { 'text-color': isDark() ? '#6FB1FF' : '#1767D2', ...halo } });
  const place = (id, classes, minzoom, size, font, color, extra = {}) => ({ ...B, id, type: 'symbol', 'source-layer': 'place', minzoom, ...(extra.maxzoom ? { maxzoom: extra.maxzoom } : {}), filter: ['all', cls(...classes), ...(extra.filter || [])],
    layout: Object.assign({ 'text-field': baseName(), 'text-font': [font], 'text-size': size, 'text-max-width': 8, 'text-line-height': 1.1, 'symbol-sort-key': ['get', 'rank'], 'text-padding': 4 }, extra.layout || {}),
    paint: Object.assign({ 'text-color': color, ...halo }, extra.paint || {}) });
  // countries fade out by z7; regions (in English only in "Both" mode) show at z5.5-8, where they no longer hide cities
  L.push(place('place-country', ['country'], 1, ['interpolate', ['linear'], ['zoom'], 1, 11, 5, 15], 'NotoSansMedium', P.label2,
    { layout: { 'text-transform': 'uppercase', 'text-letter-spacing': 0.12, 'text-max-width': 6 }, paint: { 'text-opacity': ['interpolate', ['linear'], ['zoom'], 6, 1, 7, 0] } }));
  L.push(place('place-state', ['state', 'province'], 5.5, ['interpolate', ['linear'], ['zoom'], 5.5, 10.5, 7, 12], 'NotoSansRegular', P.label2,
    { layout: { 'text-field': baseName(false), 'text-transform': 'uppercase', 'text-letter-spacing': 0.1, 'text-max-width': 7 }, paint: { 'text-opacity': ['interpolate', ['linear'], ['zoom'], 5.5, 0.7, 7, 0.7, 8, 0] } }));
  L.push(place('place-s', ['suburb', 'quarter', 'neighbourhood'], 12, ['interpolate', ['linear'], ['zoom'], 12, 10, 16, 12], 'NotoSansRegular', P.town, { layout: { 'text-transform': 'uppercase', 'text-letter-spacing': 0.06 }, paint: { 'text-opacity': 0.75 } }));
  L.push(place('place-v', ['village', 'hamlet'], 12, ['interpolate', ['linear'], ['zoom'], 12, 10.5, 16, 12.5], 'NotoSansRegular', P.town));
  // towns and cities: from z12, where metro stations are named, below them; before that above the metro dots (see below)
  const towns = (id, minzoom, maxzoom) => place(id, ['town'], minzoom, ['interpolate', ['linear'], ['zoom'], 9, 11, 14, 13.5], 'NotoSansRegular', P.town, { maxzoom });
  const cities = (id, minzoom, maxzoom) => place(id, ['city'], minzoom, ['interpolate', ['linear'], ['zoom'], 3, ['case', ['==', ['get', 'capital'], 2], 13, ['<=', ['get', 'rank'], 3], 12, 11], 10, ['case', ['==', ['get', 'capital'], 2], 18, ['<=', ['get', 'rank'], 4], 16, 14], 14, 17], 'NotoSansMedium', P.city,
    { filter: [['<=', ['coalesce', ['get', 'rank'], 99], ['step', ['zoom'], 5, 5, 8, 6, 11, 7, 99]]], maxzoom });
  L.push(towns('place-t', 12), cities('place-c', 12));

  // ---- rail labels, placed before all of the above: line names, route badges, then the stations (below)
  const railKinds = ['h', 'r'];
  // (a pair is named once: after its high-speed line while that is shown)
  L.push({ id: 'rail-name', type: 'symbol', source: 'rail', 'source-layer': 'rail', minzoom: 6, maxzoom: 12,
    filter: ['all', ['has', 'nm'], ['in', ['get', 'k'], ['literal', railKinds]], ['!', ['all', pair, ['==', ['get', 'k'], 'r'], vis.h]],
      ...(netUnder.length ? [['match', ['coalesce', ['get', 'g'], -1], netUnder, false, true]] : [])],
    layout: { visibility: sel == null ? 'visible' : 'none', 'symbol-placement': 'line', 'symbol-spacing': 520, 'text-field': labelMode === 'local' ? ['get', 'nz'] : ['get', 'nm'],
      'text-font': ['NotoSansMedium'], 'text-size': ['interpolate', ['linear'], ['zoom'], 6, 10.5, 11, 12.5], 'text-max-angle': 28, 'text-letter-spacing': 0.02, 'text-padding': 6,
      'symbol-sort-key': ['match', ['get', 'k'], 'h', 0, 1] },
    paint: { 'text-color': ['match', ['get', 'k'], 'h', P.hsrText, P.railText], 'text-halo-color': P.halo, 'text-halo-width': 2 , 'text-opacity': fade(1, 0.25) } });
  // route badges: public line codes only ("U4", "S51", "C-3"), not mapper codes ("SN3.12")
  const ref = under(['coalesce', ['get', 'r'], ''], 'r', '');
  L.push({ id: 'badges', type: 'symbol', source: 'rail', 'source-layer': 'rail', minzoom: 12, filter: ['all', modeFilter(['m', 'l', 's']), ['!=', ref, ''], ['<=', ['length', ref], 5], ['!', ['in', '.', ref]]],
    layout: { 'symbol-placement': 'line', 'symbol-spacing': 420, 'icon-image': ['concat', 'b|', ['get', 'k'], '|', ['to-string', ['coalesce', ['get', 'g'], -1]], '|', under(['get', 'c'], 'c'), '|', ref], 'icon-rotation-alignment': 'viewport', 'icon-size': 1, 'icon-padding': 4, visibility: sel == null ? 'visible' : 'none' }, paint: { 'icon-opacity': fade(1, 0.2) } });
  // on track that several lines share: their numbers in a row (b), or the name of the network that runs there (nn)
  L.push({ id: 'badges-many', type: 'symbol', source: 'rail', 'source-layer': 'rail', minzoom: 12, filter: ['all', modeFilter(['s', 't']), ['has', 'b'], ['any', ['==', ['get', 'k'], 's'], ['>=', ['zoom'], 13.5]]],
    layout: { 'symbol-placement': 'line', 'symbol-spacing': 460, 'icon-image': ['concat', 'bm|', ['get', 'k'], '|', ['to-string', ['coalesce', ['get', 'g'], -1]], '|', ['get', 'b']], 'icon-rotation-alignment': 'viewport', 'icon-padding': 6, visibility: sel == null ? 'visible' : 'none' }, paint: { 'icon-opacity': fade(1, 0.2) } });
  L.push({ id: 'net-name', type: 'symbol', source: 'rail', 'source-layer': 'rail', minzoom: 12.5, filter: ['has', 'nn'],
    layout: { visibility: sel == null ? 'visible' : 'none', 'symbol-placement': 'line', 'symbol-spacing': 620, 'text-field': ['get', 'nn'], 'text-font': ['NotoSansMedium'], 'text-size': ['interpolate', ['linear'], ['zoom'], 12.5, 11, 16, 13],
      'text-max-angle': 28, 'text-letter-spacing': 0.02, 'text-padding': 8 },
    paint: { 'text-color': lifted(under(['coalesce', ['get', 'c'], P.rail], 'c', P.rail)), 'text-halo-color': P.halo, 'text-halo-width': 2, 'text-opacity': fade(1, 0.25) } });
  // Stations, in placement order (top first): the selected station, the selected line's stations, rail stations
  // (by rank), town and city names below z12, metro dots (always drawn; later labels avoid them), metro labels. One
  // label per station complex, on its main station (rep). Every station is a white dot, ringed in its line's colour if it is an
  // urban line's alone, else dark; hubs and transfers are larger. The selected station's dot is a size up, with its operators'
  // logos on a pin above it (showPin) and its name under it in bold.
  const mine = ['==', ['get', 'i'], selStation ?? -1], dotOf = selDot ? ['==', ['get', 'ls'], selDot] : ['!', ['has', 'as']], one = ['all', mine, dotOf];
  // the selected place goes by one name, at the dot that was tapped
  const named = selStation == null ? mine : ['any', mine, ['all', ['==', ['get', 'cx'], complexOf(selStation).rep], ['==', ['get', 'rep'], 1]]], grow = v => ['*', v, ['case', one, 1.45, 1]];
  const sk = tourist ? [...'hrsmltf'] : shownKinds(), rk = ['get', 'rk'], rep1 = ['==', ['get', 'rep'], 1], only = ['all', rep1, ['!', named]];
  const railOn = vis.h || vis.r || vis.s;   // (tourist stations label themselves: they are in no hub)
  const hub = ['any', ['>=', rk, 10], ['>', ['get', 'x'], 2]];
  const own = ['case', ['all', ['==', ['get', 'k'], 's'], ['!=', ['coalesce', ['get', 'c'], '#FFFFFF'], '#FFFFFF']], ['get', 'c'], '-'];
  const ud = ['all', ['!', ['in', ['get', 'k'], ['literal', ['h', 'r', 's']]]], servedBy('ks', sk)], uk = ['all', ud, ['!', named]];
  // if rail is switched off, metro stations inside rail hubs label themselves
  const labelled = railOn ? rep1 : ['any', rep1, ...['h', 'r', 's'].map(k => ['in', k, ['coalesce', ['get', 'kc'], '']])];
  const uLabel = (id, minzoom, extra) => ({ id, type: 'symbol', source: 'rail', 'source-layer': 'stn', minzoom, filter: ['all', uk, labelled, extra],
    layout: { visibility: sel == null ? 'visible' : 'none', 'text-field': ['step', ['zoom'], nameField(), 14, nameWithBullets(true), 16, nameWithBullets()], 'text-font': ['NotoSansMedium'],
      'text-size': ['interpolate', ['linear'], ['zoom'], 12, 11, 16, 13.5], 'text-variable-anchor': ['left', 'right', 'top', 'bottom'], 'text-radial-offset': 0.85, 'text-justify': 'auto',
      'text-max-width': 10, 'text-line-height': 1.2, 'symbol-sort-key': ['-', 0, ['get', 'x']] },
    paint: { 'text-color': P.label, 'text-halo-color': P.halo, 'text-halo-width': 1.6, 'text-opacity': sel == null ? fade(1, 0.3) : 0.3 } });
  L.push(uLabel('stn-u1-label', 12.5, ['<=', ['get', 'x'], 1]));
  L.push(uLabel('stn-u-label', 11, ['>', ['get', 'x'], 1]));
  // metro station dots as icons (not circles) so that route badges and metro labels avoid them
  const dotIcon = transfer => transfer ? 'hubm|' + th : ['concat', 'sd|' + th + '|', ['coalesce', ['get', 'c'], '#888888']];
  // on a ribbon the dot is a capsule across the strands that call there (ca: the way it runs, cl to ch: from where to where), as
  // big as the strands are wide
  const capIcon = ring => ['concat', 'cap|' + th + '|', ['get', 'cl'], '|', ['get', 'ch'], '|', ring];
  const dotImg = (v, ring) => ['step', ['zoom'], v, 12, ['case', ['has', 'ca'], capIcon(ring), v]];
  const dotSize = stops => W([...new Set([...stops.map(x => x[0]), 12, 14, 17])].sort((a, b) => a - b).map(z => { let i = 0; while (i < stops.length - 1 && stops[i + 1][0] <= z) i++;
    const [a, v] = stops[i], [b, u] = stops[Math.min(i + 1, stops.length - 1)], t = b > a ? Math.max(0, z - a) / (b - a) : 0, mix = typeof v === 'number' ? v + (u - v) * t : ['+', v, ['*', t, ['-', u, v]]];
    return [z, z < 12 ? grow(mix) : ['case', ['has', 'ca'], ['*', at(RB, z) / at(RB, 14), ['case', one, 1.25, 1]], grow(mix)]]; }));
  const turnCap = ['step', ['zoom'], 0, 12, ['coalesce', ['get', 'ca'], 0]];
  const uDot = (id, minzoom, extra, transfer) => ({ id, type: 'symbol', source: 'rail', 'source-layer': 'stn', minzoom, filter: ['all', ud, extra],
    layout: { 'icon-image': dotImg(dotIcon(transfer), transfer ? '' : ['coalesce', ['get', 'c'], '']), 'icon-rotate': turnCap, 'icon-rotation-alignment': 'map',
      'icon-size': dotSize(transfer ? [[11, 0.42], [14, 0.85], [17, 1.3]] : [[11, 0.38], [14, 0.78], [17, 1.15]]),
      'icon-allow-overlap': true, 'icon-padding': 0, 'symbol-sort-key': ['-', 0, ['get', 'x']] },
    paint: { 'icon-opacity': sel == null ? fade(1, 0.25) : 0.3 } });
  L.push(uDot('stn-u1', 10.5, ['<=', ['get', 'x'], 1], false));
  L.push(uDot('stn-u', 10, ['>', ['get', 'x'], 1], true));
  // town and city names up to z12 (before metro stations are named) go before the metro dots, which would hide them
  L.push(towns('place-t-lz', 9, 12), cities('place-c-lz', 3, 12));
  // rail station names by rank: none below z5 (the cities' names are there), 11+ to z6, 10+ to z7, 8+ to z8, 5+ to z10, then all
  const dot1 = fade(1, 0.25);
  const railLabel = (min, f) => ['case', min == null ? only : ['all', only, ['>=', rk, min]], f, ''];
  L.push({ id: 'stn-rail', type: 'symbol', source: 'rail', 'source-layer': 'stn', filter: ['all', ['in', ['get', 'k'], ['literal', ['h', 'r', 's']]], servedBy('ks', sk)],
    layout: { 'icon-image': ['step', ['zoom'], ['case', hub, 'hub', ['concat', 'ds|', th, '|', own]], 11, ['case', hub, 'hubm|' + th, ['concat', 'sd|', th, '|', own]], 12, ['case', ['has', 'ca'], capIcon(own), hub, 'hubm|' + th, ['concat', 'sd|', th, '|', own]]],
      'icon-rotate': turnCap, 'icon-rotation-alignment': 'map',
      'icon-size': dotSize([[4, 0.6], [8, 0.85], [10.99, ['case', hub, 0.95, 1]], [11, ['case', hub, 0.58, 0.54]], [14, ['case', hub, 1, 0.84]], [17, ['case', hub, 1.4, 1.2]]]), 'icon-allow-overlap': true, 'icon-ignore-placement': true,
      'symbol-sort-key': ['-', 0, rk],
      'text-field': sel != null ? '' : ['step', ['zoom'], '', 5, railLabel(11, nameField()), 6, railLabel(10, nameField()), 7, railLabel(8, nameField()), 8, railLabel(5, nameField()),
        10, railLabel(null, nameField()), 14, railLabel(null, nameWithBullets(true)), 16, railLabel(null, nameWithBullets())],
      'text-font': ['case', hub, ['literal', ['NotoSansMedium']], ['literal', ['NotoSansRegular']]],
      'text-size': ['interpolate', ['linear'], ['zoom'], 5, ['case', hub, 12, 10.5], 10, ['case', hub, 14, 12], 16, ['case', hub, 16, 13.5]],
      'text-justify': 'auto', 'text-optional': true, 'text-max-width': 12, 'text-line-height': 1.15,
      'text-variable-anchor': ['left', 'right', 'top', 'bottom'], 'text-radial-offset': ['step', ['zoom'], 0.7, 13, 0.9] },
    paint: { 'text-color': ['case', hub, P.label, P.label2], 'text-halo-color': P.halo, 'text-halo-width': 1.8,
      // one dot per complex below z9; below z7 only for the higher ranks, below z5 none: the network itself is the picture
      'icon-opacity': sel != null ? ['step', ['zoom'], 0, 7, 0.35] : ['step', ['zoom'], ['case', one, 1, 0], 5, ['case', ['any', one, ['all', rep1, ['>=', rk, 10]]], dot1, 0], 6, ['case', ['any', one, ['all', rep1, ['>=', rk, 8]]], dot1, 0],
        7, ['case', ['any', one, rep1], dot1, 0], 9, dot1], 'text-opacity': fade(1, 0.3) } });
  // selected line stations (always labelled): white dots, ringed in an urban line's own colour, else dark
  const sl = sel != null && D.lines[sel], ringCol = sl && !'hr'.includes(sl[0]) && sl[4] ? lift(sl[4]) : P.stnStroke;
  L.push({ id: 'sel-stn', type: 'circle', source: 'rail', 'source-layer': 'stn', filter: selF,
    paint: { 'circle-color': P.stnFill, 'circle-radius': ['interpolate', ['linear'], ['zoom'], 5, 2.5, 10, 4, 14, 6.5, 17, 8], 'circle-stroke-color': ['case', ['>', ['get', 'x'], 1], P.stnStroke, ringCol], 'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 5, 1.4, 12, 2.2, 17, 3] } });
  L.push({ id: 'sel-stn-label', type: 'symbol', source: 'rail', 'source-layer': 'stn', filter: selF,
    layout: { 'text-field': nameField(), 'text-font': ['NotoSansMedium'], 'text-size': ['interpolate', ['linear'], ['zoom'], 6, 11, 16, 14], 'text-variable-anchor': ['left', 'right', 'top', 'bottom'], 'text-radial-offset': 0.9, 'text-justify': 'auto', 'text-max-width': 10, 'text-line-height': 1.15, 'symbol-sort-key': ['-', 0, rk] },
    paint: { 'text-color': P.label, 'text-halo-color': P.halo, 'text-halo-width': 1.8 } });
  // the selected station: its name under it (the operators' logos go above it)
  L.push({ id: 'sel-one-label', type: 'symbol', source: 'rail', 'source-layer': 'stn', filter: one,
    layout: { 'text-field': ['step', ['zoom'], nameWithBullets(true), 16, nameWithBullets()], 'text-font': ['NotoSansMedium'], 'text-size': ['interpolate', ['linear'], ['zoom'], 6, 13, 16, 15], 'text-anchor': 'top', 'text-offset': [0, 1.3],
      'text-max-width': 12, 'text-line-height': 1.15, 'text-allow-overlap': true },
    paint: { 'text-color': P.label, 'text-halo-color': P.halo, 'text-halo-width': 2 } });
  L.push({ id: 'me-acc', type: 'fill', source: 'me', filter: ['==', ['geometry-type'], 'Polygon'], paint: { 'fill-color': P.sel, 'fill-opacity': 0.14 } });
  L.push({ id: 'me', type: 'circle', source: 'me', filter: ['==', ['geometry-type'], 'Point'], paint: { 'circle-color': P.sel, 'circle-radius': 7, 'circle-stroke-color': '#FFFFFF', 'circle-stroke-width': 2.5 } });
  // what is switched off: kinds of rail, tourist lines and networks (the selected line and station stay)
  const isV = ['==', ['get', 'v'], 1], kinds = shownKinds();
  const keep = ['any', ['==', ['get', 'i'], selStation ?? -1], ['in', selKey, ['coalesce', ['get', 'ls'], '']]];
  const gate = f => ['any', keep, ['all', ['case', isV, tourist, f], ...(netGone.length ? [['match', ['coalesce', ['get', 'g'], -1], netOff.size > manifest.nets.length / 2 ? [-1, ...netGone] : netGone, false, true]] : [])]];      // (-1: the overview of the lowest zooms)
  for (const l of L) if (l.source === 'rail' && l['source-layer'] !== 'link') l.filter = ['all', gate(l['source-layer'] === 'stn' ? servedBy('ks', kinds) : modeFilter(kinds)), l.filter];
  const st = {
    version: 8,
    glyphs: 'tpg://{fontstack}/{range}',
    sources: {
      base: { type: 'vector', url: OFM + '/planet' },
      rail: { type: 'vector', tiles: ['tp://rail/{z}/{x}/{y}'], minzoom: manifest.rail.minzoom, maxzoom: manifest.rail.maxzoom },
      cities: { type: 'geojson', data: CITY_DOTS },
      me: { type: 'geojson', data: ME },
    },
    layers: L,
  };
  return classic ? classic.style(st) : st;
}

// ---------------------------------------------------------------- images (badges, station icons)
const DPR = Math.min(3, Math.max(2, window.devicePixelRatio || 1));
function lum(hex) {
  const h = hex.replace('#', ''); const r = parseInt(h.slice(0, 2), 16) / 255, g = parseInt(h.slice(2, 4), 16) / 255, b = parseInt(h.slice(4, 6), 16) / 255;
  const f = v => v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}
function textOn(hex) { return lum(hex || '#888888') > 0.52 ? '#1C1C1E' : '#FFFFFF'; }
// a line's sign with a white edge, for the map; nothing for a line without one
function makeBadge(g) {
  if (!g) return img(canvas(1, 1)[0]);
  const h = 17 * DPR, e = 1.2 * DPR, [c, ctx] = canvas(RailSigns.width(g, h) + 2 * e, h + 2 * e);
  ctx.fillStyle = '#FFFFFF'; RailSigns.outline(ctx, g, e, e, h, e); ctx.fill(); RailSigns.draw(ctx, g, e, e, h);
  return img(c);
}
// ... and several in a row: "4~0B7A3B,13~FFD200,+3"
function makeBadges(k, net, list) {
  const h = 15 * DPR, e = 1.2 * DPR, gap = 1.6 * DPR, gs = list.split(',').map(t => { const [ref, c] = t.split('~');
    return (c && RailSigns.of({ cc: (D.countries[net[2]] || [''])[0], net: net[0] + ' ' + logoName(net[1]), k, ref: latinRef(ref), col: '#' + c }, !!classic)) || { s: 'rect', c: c ? '#' + c : '#8E8E93', t: ref }; });
  const ws = gs.map(g => RailSigns.width(g, h)), [c, ctx] = canvas(ws.reduce((a, b) => a + b, 0) + gap * (gs.length - 1) + 2 * e, h + 2 * e); let x = e;
  for (const [i, g] of gs.entries()) { ctx.fillStyle = '#FFFFFF'; RailSigns.outline(ctx, g, x, e, h, e); ctx.fill(); x += ws[i] + gap; } x = e;
  for (const [i, g] of gs.entries()) { RailSigns.draw(ctx, g, x, e, h); x += ws[i] + gap; }
  return img(c);
}
function rr(ctx, x, y, w, h, r) { ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath(); }
function canvas(w, h) { const c = document.createElement('canvas'); c.width = Math.ceil(w); c.height = Math.ceil(h); return [c, c.getContext('2d')]; }
function img(c) { return { width: c.width, height: c.height, data: c.getContext('2d').getImageData(0, 0, c.width, c.height).data }; }
// station dot: white disc with a coloured ring (Apple-style)
function makeDot(ring, r, w, fill) {
  const s = (r + w + 1) * 2 * DPR; const [c, ctx] = canvas(s, s);
  ctx.beginPath(); ctx.arc(s / 2, s / 2, r * DPR, 0, 7); ctx.fillStyle = fill; ctx.fill();
  ctx.lineWidth = w * DPR; ctx.strokeStyle = ring; ctx.stroke();
  return img(c);
}
// ... and on a ribbon of lines side by side: a capsule across its strands lo to hi (strand widths from the middle), at the
// strands' width at z14; one strand alone has a dot on it
function makeCapsule(lo, hi, ring, fill) {
  const u = 4.6, one = hi - lo <= 1.05, r = one ? 4.9 : 4.3, w = 2.1, a = one ? (lo + hi) / 2 * u : lo * u + 2.2, b = one ? a : hi * u - 2.2;
  const s = 2 * (Math.max(Math.abs(a), Math.abs(b)) + r + w + 1) * DPR, h = 2 * (r + w + 1) * DPR, [c, ctx] = canvas(s, h);
  ctx.translate(s / 2, h / 2); ctx.scale(DPR, DPR); rr(ctx, a - r, -r, b - a + 2 * r, 2 * r, r); ctx.fillStyle = fill; ctx.fill(); ctx.lineWidth = w; ctx.strokeStyle = ring; ctx.stroke();
  return img(c);
}
const dotRing = (col, pal) => /^#[0-9A-Fa-f]{6}$/.test(col) && col.toUpperCase() !== '#FFFFFF' ? lift(col) : pal.stnStroke;
// the lines of a station, of the rest of its complex, and of those joined to it within 200 m (not the next avenue's station of
// the same name)
function linesNear(si) {
  const S = D.stations, a = S[si], near = (i, max = 200) => S[i] && Math.hypot((S[i][2] - a[2]) * Math.cos(a[3] * Math.PI / 180), S[i][3] - a[3]) * 111320 < max;
  const all = new Set([si, ...complexOf(si).members.filter(m => near(m, S[m] && S[m][1] !== a[1] ? 450 : 200))].flatMap(m => S[m] ? [m, ...S[m][6].filter(t => near(t))] : []).flatMap(m => S[m][5]));
  return [...all].filter(i => D.lines[i] && lineOn(i) && signShown(i));
}
// is a line on the map, as far as the kinds of rail and the networks switched off go?
let offKeys = new Set();     // the networks switched off, by their lasting names (setNets)
const signShown = i => { const l = D.lines[i]; return (TL.has(i) ? tourist : shownKinds().includes(l[0])) && !(offKeys.size && (offKeys.has(l[14]) || !l[14] && l[13] && offKeys.has('n:' + l[13] + '|' + (D.countries[l[12]] || [''])[0]))); };
// the signs of a station's lines, under its name: up to two rows of eight
function makeBulletRow(si, few = false) {
  const h = 16 * DPR, gap = 2.5 * DPR, e = DPR, seen = new Set(), items = [];
  for (const i of sortLines(D.stations[si] ? linesNear(si) : [])) {
    const l = D.lines[i], g = signOf(i) || ('hr'.includes(l[0]) ? null : { s: 'o', c: l[4] || '#888888', t: '', small: 1 }), k = JSON.stringify(g);
    if (g && !seen.has(k)) { seen.add(k); items.push({ g, h: g.small ? h * 0.7 : h, w: g.small ? h * 0.7 : RailSigns.width(g, h) }); }
  }
  // a busy station shows whose trains call there first, and its lines from closer up
  const many = few && (items.length > 6 || items.some(x => x.g.small)) && netItems(si, h);
  if (many && many.length && (many.length > 2 || items.length > 16 || items.some(x => x.g.small))) items.splice(0, 99, ...many);
  if (!items.length) return img(canvas(1, 1)[0]);
  const rows = items.length > 8 ? [items.slice(0, Math.ceil(Math.min(16, items.length) / 2)), items.slice(Math.ceil(Math.min(16, items.length) / 2), 16)] : [items];
  const ws = rows.map(r => r.reduce((a, b) => a + b.w, 0) + gap * (r.length - 1)), W = Math.max(...ws) + 2 * e, [c, ctx] = canvas(W, rows.length * (h + 2 * e + gap) - gap);
  rows.forEach((r, j) => { let x = (W - ws[j]) / 2; const y = e + j * (h + 2 * e + gap);
    for (const it of r) { const top = y + (h - it.h) / 2; ctx.fillStyle = '#FFFFFF';
      if (it.art) { rr(ctx, x - e, top - e, it.w + 2 * e, it.h + 2 * e, h * .26); ctx.fill(); it.art(ctx, x, top); x += it.w + gap; continue; }
      RailSigns.outline(ctx, it.g, x, top, it.h, e); ctx.fill(); RailSigns.draw(ctx, it.g, x, top, it.h); x += it.w + gap; } });
  return img(c);
}
// the networks at a station as small tiles with their logos, as on the pin of a selected one
const netArt = {};           // network -> its logo ready to draw; null while it loads, false without one
function netItems(si, h) {
  return pinPanels(linesNear(si)).slice(0, 8).map(e => {
    if (e.sign) return { g: e.sign, h, w: RailSigns.width(e.sign, h) };
    if (e.mark) return { g: { s: e.mark === 'S' ? 'o' : 'sq', c: e.c, t: e.mark }, h, w: h };
    const k = e.key || '';
    if (k && !(k in netArt)) { netArt[k] = null; brand(k).then(b => { if (!b) throw 0; const im = new Image(); im.onload = () => { netArt[k] = { im, ...b }; redrawSigns('bn|'); }; im.onerror = () => { netArt[k] = false; redrawSigns('bn|'); }; im.src = b.src; }).catch(() => { netArt[k] = false; redrawSigns('bn|'); }); }
    const a = netArt[k]; if (k && a === null) return null;
    if (a) {
      const w = h * Math.max(1, Math.min(3.4, a.full ? a.ratio : a.ratio * .72 + .28));
      return { h, w, art: (x, X, Y) => { x.save(); rr(x, X, Y, w, h, h * .22); x.clip(); x.fillStyle = a.bg; x.fillRect(X, Y, w, h); const m = a.full ? 0 : h * .14, f = Math.min((w - 2 * m) / a.ratio, h - 2 * m); x.imageSmoothingQuality = 'high';
        try { x.drawImage(a.im, X + (w - f * a.ratio) / 2, Y + (h - f) / 2, f * a.ratio, f); } catch (_) {} x.restore(); } };
    }
    const t = netTag(Object.assign([], { 13: e.name, 14: e.key })), g = { s: 'rect', c: lineless(e.c), t }; return { g, h, w: RailSigns.width(g, h) };
  }).filter(Boolean);
}
const dropSigns = () => { for (const id of map.listImages()) if (/^b[sn]\|/.test(id)) map.removeImage(id); };      // (drawn anew when the map asks)
const redrawSigns = pre => { if (map) for (const id of map.listImages()) if (id.startsWith(pre)) { map.removeImage(id); map.addImage(id, bulletRow(id), { pixelRatio: DPR }); } };
// road shields: small grey boxes; China's expressways green (red band = national G, yellow band = provincial S),
// its other national roads red and provincial ones yellow
function makeShield(dark, kind, ref) {
  const fs = 9 * DPR, h = 13 * DPR, pad = 3.5 * DPR;
  const [m, mctx] = canvas(1, 1); const font = `600 ${fs}px -apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif`; mctx.font = font;
  const w = Math.max(h * 1.2, mctx.measureText(ref).width + pad * 2);
  const [c, ctx] = canvas(w + 2 * DPR, h + 2 * DPR); ctx.font = font; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  const cn = /^[GS]\d/.test(ref), p = ref[0], edge = dark ? '#1E2023' : '#FFFFFF';
  let bg = dark ? '#3A3D43' : '#F7F6F3', fg = dark ? '#A1A1A8' : '#6C6C72', band = null;
  if (cn && kind === 'm') { bg = '#1E7B4A'; fg = '#FFFFFF'; band = p === 'G' ? '#D0202E' : '#F2B705'; }
  else if (cn) { bg = p === 'G' ? '#C8202E' : '#F2B705'; fg = p === 'G' ? '#FFFFFF' : '#1C1C1E'; }
  ctx.fillStyle = edge; rr(ctx, 0, 0, w + 2 * DPR, h + 2 * DPR, 4 * DPR); ctx.fill();
  ctx.fillStyle = bg; rr(ctx, DPR, DPR, w, h, 3 * DPR); ctx.fill();
  if (!cn) { ctx.strokeStyle = dark ? '#55585F' : '#C9C5BD'; ctx.lineWidth = DPR; rr(ctx, 1.5 * DPR, 1.5 * DPR, w - DPR, h - DPR, 3 * DPR); ctx.stroke(); }
  if (band) { ctx.save(); rr(ctx, DPR, DPR, w, h, 3 * DPR); ctx.clip(); ctx.fillStyle = band; ctx.fillRect(DPR, DPR, w, 3 * DPR); ctx.restore(); }
  ctx.fillStyle = fg; ctx.fillText(ref, DPR + w / 2, DPR + h / 2 + (band ? 1.2 : 0.5) * DPR);
  return img(c);
}
// airport: blue tile with a plane
function makeAirport() {
  const s = 18 * DPR, u = DPR; const [c, ctx] = canvas(s, s);
  ctx.fillStyle = '#FFFFFF'; rr(ctx, 0, 0, s, s, 5 * u); ctx.fill();
  ctx.fillStyle = '#1C7CF4'; rr(ctx, 1.2 * u, 1.2 * u, s - 2.4 * u, s - 2.4 * u, 4 * u); ctx.fill();
  ctx.save(); ctx.translate(s / 2, s / 2); ctx.rotate(Math.PI / 4); ctx.fillStyle = '#FFFFFF';
  ctx.beginPath();
  ctx.moveTo(0, -6 * u); ctx.quadraticCurveTo(1 * u, -6 * u, 1 * u, -4.5 * u); ctx.lineTo(1 * u, -1.2 * u); ctx.lineTo(5.5 * u, 1.3 * u); ctx.lineTo(5.5 * u, 2.4 * u);
  ctx.lineTo(1 * u, 1 * u); ctx.lineTo(1 * u, 3.8 * u); ctx.lineTo(2.4 * u, 5 * u); ctx.lineTo(2.4 * u, 5.9 * u); ctx.lineTo(0, 5.1 * u);
  ctx.lineTo(-2.4 * u, 5.9 * u); ctx.lineTo(-2.4 * u, 5 * u); ctx.lineTo(-1 * u, 3.8 * u); ctx.lineTo(-1 * u, 1 * u); ctx.lineTo(-5.5 * u, 2.4 * u); ctx.lineTo(-5.5 * u, 1.3 * u);
  ctx.lineTo(-1 * u, -1.2 * u); ctx.lineTo(-1 * u, -4.5 * u); ctx.quadraticCurveTo(-1 * u, -6 * u, 0, -6 * u); ctx.fill(); ctx.restore();
  return img(c);
}
function addIcons(map, force = false) {
  // add once; on a theme change update in place (same size), which keeps laid-out tiles valid
  const set = (id, im) => { if (!map.hasImage(id)) map.addImage(id, im, { pixelRatio: DPR }); else if (force) map.updateImage(id, im); };
  set('hub', makeDot(P.stnStroke, 4.2, 2, P.stnFill)); set('ap', makeAirport());
}
const STATIC_ICONS = new Set(['hub', 'ap']);

// ---------------------------------------------------------------- network data
// data/index.json (countries, cities, shard table) loads at start. Lines and stations come from the
// data/net/*.json shards when a view needs them, into the sparse arrays D.lines and D.stations.
// line: [k, native, en, ref, colour, city, stations, branches, loop, km, hidden, label, country, operator, logo]
// station: [native, en, lon, lat, kind, lines, transfers, complex main, country, (complex members)]
// city: [native, en, lon, lat, population, urban lines, country, logo] · country: [iso, en, native, intercity, urban, cities, bbox]
let IX = null, CITY_DOTS = null;
const D = { lines: [], stations: [], cities: [], countries: [] };
const COMPLEX = new Map();     // complex main station -> members, from the shards loaded so far
const shardP = [], loaded = new Set();
const shardUse = [];           // the navigation that last used each shard
const LR = [], SR = [];        // [first id, end, shard] of each shard's lines / stations
const placeReady = new Set();  // stations whose complex, transfers and lines are all loaded
// lines and stations kept loaded; beyond this, shards no view has used for two navigations are dropped
const BUDGET = innerWidth <= 640 || (navigator.deviceMemory || 8) <= 4 ? 30000 : 90000;
function fetchJSON(url) { return fetch(url).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }); }
function shardOf(R, id) {
  let lo = 0, hi = R.length - 1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (id < R[m][0]) hi = m - 1; else if (id >= R[m][1]) lo = m + 1; else return R[m][2]; }
  return -1;
}
function loadShard(k) {
  shardUse[k] = nav;
  if (!shardP[k]) evict();
  return shardP[k] ||= fetchJSON(ver('data/net/' + IX.shards[k][0])).then(d => {
    d.lines.forEach((l, i) => { if (!l[14] && l[12] >= 0) { const cc = '|' + D.countries[l[12]][0]; l[14] = ['l:' + l[1], l[13] ? 'n:' + l[13] : l[0] === 'r' ? 'r:' : l[5] >= 0 ? 'y:' + cityName(l[5]) : ''].map(k => k + cc).find(k => LOGOS[k]) || ''; } D.lines[d.l0 + i] = l; });
    d.stations.forEach((s, i) => { D.stations[d.s0 + i] = s; if (s[7] >= 0) { if (!COMPLEX.has(s[7])) COMPLEX.set(s[7], []); COMPLEX.get(s[7]).push(d.s0 + i); } });
    loaded.add(k);
  }).catch(e => { shardP[k] = null; throw e; });
}
function evict() {
  const size = k => IX.shards[k][2] + IX.shards[k][4];
  let n = [...loaded].reduce((a, k) => a + size(k), 0);
  for (const k of [...loaded].sort((a, b) => shardUse[a] - shardUse[b])) {
    if (n <= BUDGET || shardUse[k] >= nav - 1) break;
    const [, l0, nl, s0, ns] = IX.shards[k];
    for (let i = s0; i < s0 + ns; i++) {
      const s = D.stations[i], m = s && s[7] >= 0 && COMPLEX.get(s[7]);
      if (m) { m.splice(m.indexOf(i) >>> 0, 1); if (!m.length) COMPLEX.delete(s[7]); }
      delete D.stations[i];
    }
    for (let i = l0; i < l0 + nl; i++) delete D.lines[i];
    loaded.delete(k); shardP[k] = null; placeReady.clear(); n -= size(k);
  }
}
// load the shards holding these lines and stations
function need(lines, stations = []) {
  const ks = new Set([...lines].map(i => shardOf(LR, i)).concat([...stations].map(i => shardOf(SR, i))));
  ks.delete(-1);
  for (const k of ks) shardUse[k] = nav;
  return Promise.all([...ks].map(loadShard));
}
// what a station's panel, stop row or label bullets show: its complex, the members' transfers and all their lines
async function needStations(ids) {
  const S = i => D.stations[i];
  await need([], ids);
  await need([], ids.filter(S).flatMap(i => [S(i)[7], ...S(i)[6]]).filter(i => i >= 0));
  const place = [...new Set(ids.filter(S).flatMap(i => complexOf(i).members.concat(i)))];
  await need([], place);
  const near = place.filter(S).flatMap(m => S(m)[6]);
  await need([], near);
  await need(place.concat(near).filter(S).flatMap(m => S(m)[5]));
  for (const i of ids) placeReady.add(i);
}
async function needLine(id) {
  await need([id]);
  const l = D.lines[id];
  if (l) await needStations(l[6].concat(...l[7]));
}
// a country's shards are named after its ISO code (cn0.json, cn1.json, hk.json…)
function countryShards(k) {
  const cc = D.countries[k] ? D.countries[k][0].toLowerCase() : '-';
  return IX.shards.flatMap((s, i) => s[0].replace(/\d*\.json$/, '') === cc ? [i] : []);
}
function needCountry(k) { const ks = countryShards(k); for (const x of ks) shardUse[x] = nav; return Promise.all(ks.map(loadShard)); }
// a city's lines: those of its country, and any filed under a neighbouring country (the search index knows them)
async function needCity(ci) {
  await needCountry(D.cities[ci][6]);
  if (loadedLines(l => l[5] === ci).length >= cityLines(ci)) return;
  await loadSearch();
  await need(IDX.l.filter(e => e[4] === ci).map(e => e[0]));
}
function loadedLines(f) { const ids = []; D.lines.forEach((l, i) => { if (f(l) && lineOn(i)) ids.push(i); }); return ids; }

// ---------------------------------------------------------------- helpers over data
const KNAME = { h: 'High-speed railway', r: 'Railway', m: 'Metro', l: 'Light rail', s: 'Suburban rail', t: 'Tram', f: 'Funicular' };
const alt = (a, b) => a && a !== b ? a : '';    // a second name, if it says something new
const countryName = k => D.countries[k] ? D.countries[k][1] : '';
// a country's own name(s), for index.json files without them: the browser's name for it in its languages (or as given)
const NATIVE = ('AE:ar AF:fa AL:sq AM:hy AO:pt AR:es AT:de AZ:az BA:bs BD:bn BE:nl,fr BF:fr BG:bg BJ:fr BO:es BR:pt BY:be ' +
  'CD:fr CG:fr CH:de,fr,it CI:fr CL:es CN:zh CO:es CR:es CU:es CZ:cs DE:de DJ:fr DK:da DO:es DZ:ar EC:es EE:et EG:ar ER:ti ' +
  'ES:es ET:am FI:fi FR:fr GE:ka GN:fr GR:el GT:es HK:=香港 HR:hr HU:hu ID:id IE:ga IL:he IN:hi IQ:ar IR:fa IT:it JO:ar JP:ja ' +
  'KG:ky KH:km KP:=조선 KR:ko KZ:kk LA:lo LK:si LT:lt LU:lb LV:lv MA:ar MC:fr MD:ro ME:sr-Latn MG:mg MK:mk MM:my MN:mn MO:=澳門 ' +
  'MR:ar MX:es MY:ms MZ:pt NL:nl NO:nb NP:ne PA:es PE:es PH:fil PK:ur PL:pl PR:es PS:=فلسطين PT:pt PY:es QA:ar RO:ro RS:sr ' +
  'RU:ru SA:ar SD:ar SE:sv SI:sl SK:sk SN:fr SY:ar TG:fr TH:th TJ:tg TM:tk TN:ar TR:tr TW:zh-Hant TZ:sw UA:uk UY:es UZ:uz ' +
  'VE:es VN:vi XK:sq').split(' ').reduce((a, x) => (a[x.slice(0, 2)] = x.slice(3), a), {});
function nativeCountry(cc) {
  const v = NATIVE[cc]; if (!v) return '';
  if (v[0] === '=') return v.slice(1);
  try { return [...new Set(v.split(',').map(l => new Intl.DisplayNames([l], { type: 'region' }).of(cc)))].join(' / '); } catch (_) { return ''; }
}
// other names people search for
const COUNTRY_ALIAS = { US: 'USA, United States of America, America', GB: 'UK, Britain, Great Britain, England, Scotland, Wales, Northern Ireland',
  KR: 'Korea, South Korea', KP: 'North Korea, DPRK', CZ: 'Czech Republic', NL: 'Holland', MM: 'Burma', CI: 'Ivory Coast', TR: 'Turkey',
  RU: 'Russian Federation', CN: 'PRC', TW: 'Republic of China', AE: 'UAE, Emirates', CD: 'DR Congo, DRC', MK: 'Macedonia', SZ: 'Swaziland', VN: 'Vietnam' };
// flag emoji from the ISO code (regional indicator letters)
const flag = cc => /^[A-Z]{2}$/.test(cc) ? String.fromCodePoint(...[...cc].map(c => 0x1F1A5 + c.charCodeAt(0))) : '';
const ring = k => k === 'h' ? 'var(--hsr)' : k === 'r' ? 'var(--rail)' : k === 's' ? 'var(--sub)' : 'var(--ink)';
function fmtDate(d) { const m = /^(\d{4})-(\d\d)-(\d\d)$/.exec(d || ''); return m ? `${+m[3]} ${'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[m[2] - 1]} ${m[1]}` : (d || ''); }
function lineColor(id) { const l = D.lines[id]; return !l ? P.sel : l[4] || (TL.has(id) ? P.tour : l[0] === 'h' ? P.hsr : P.rail); }
// a line's sign, in its network's own style (signs.js); null for lines without a number or letter the public sees
// a line's letter or number for people who read English: Korean lines by the letter on their station signs (K314), Cyrillic and
// Greek letters as Latin ones; '' where there is only a name, which the line's English name already gives
const KOREAN = { '수인·분당': 'K', '경의·중앙': 'K', '경춘': 'P', '경강': 'K', '동해': 'K', '서해': 'S', '공항철도': 'AREX', '신분당': 'D', '용인': 'Y' };
const LOOKS = Object.fromEntries([...'АаБбВвГгДдЕеЖжЗзИиКкЛлМмНнОоПпРрСсТтУуФфХхЭэ'].map((c, i) => [c, 'AaBbVvGgDdEeZzZzIiKkLlMmNnOoPpRrSsTtUuFfHhEe'[i]]).concat([...'ΑΒΓΔΕΗΙΚΛΜΝΟΠΡΣΤΥΧ'].map((c, i) => [c, 'ABGDEIIKLMNOPRSTYX'[i]])));
function latinRef(r) {
  if (labelMode === 'local' || !/[^\u0000-\u024f\u2000-\u206f]/.test(r)) return r;
  if (KOREAN[r]) return KOREAN[r];
  const n = /^(?:Тр|[가-힣]+)?(\d+)(?:号線|호선|号线| .*)?$/u.exec(r); if (n) return n[1];
  const t = [...r].map(c => LOOKS[c] || c).join('');
  return t.length <= 4 && !/[^\u0000-\u024f]/.test(t) ? t.replace(/[a-z]+$/, x => x.toUpperCase()) : '';
}
function signOf(id, l = D.lines[id]) {
  return RailSigns.of({ cc: (D.countries[l[12]] || [''])[0], net: logoName(l[14]) + ' ' + (l[13] || ''), k: l[0], ref: latinRef(l[3] || ''), en: l[2] || '', col: l[4] || '' }, !!classic);
}
// a sign that says which line it is: a plain disc of the line's colour does not
const ownSign = g => !!g && !!(g.t || g.s === 'img' || g.s === 'roundel');
const signHTML = (g, cls = '', title = '') => `<img class="sign ${cls}${g.s === 'o' && !g.t ? ' disc' : ''}" src="${esc(RailSigns.url(g))}" alt="${esc(title)}"${title ? ` title="${esc(title)}"` : ''}>`;
// a train's own brand, by the line's name or number: [pattern, what the badge says ('' what matched), colour where the line has none]
const TRAINS = [[/^ICE ?\d*/, '', '#EC0016'], [/^(TGV Lyria|Lyria)/, 'Lyria'], [/^TGV/, 'TGV'], [/^ou?igo/i, 'Ouigo'], [/^Eurostar/, 'Eurostar', '#00286A'], [/^Lumo/, 'Lumo', '#2B6EF5'], [/^Frecciarossa/, 'Frecciarossa', '#C8102E'],
  [/^Iryo/i, 'Iryo'], [/^(AVE|Avlo|Alvia|Euromed|Avant)\b/, ''], [/^FLX ?\d*/, '', '#73D700'], [/^(Railjet|RJX?)\b/, 'Railjet'], [/^(Nightjet|NJ) ?\d*/, ''], [/^(Intercités|InterCity|Intercity direct)/, ''], [/^IC[ -]?\d+/, ''], [/^EC ?\d+/, ''],
  [/^Kintetsu Limited/, 'Kintetsu'], [/^TER ?\d+\w*/, ''], [/^CP (Alfa Pendular|Intercidades|InterRegional)/, ''], [/^(Lastochka|Sapsan|Finist|Orlan|Intercity\+|Vande Bharat|Rajdhani|Shatabdi|Duronto|Madaraka|Acela|Brightline|KTX|SRT|ITX|Puyouma|Sprinter)\b/, '']];
function trainBrand(l) {
  for (const x of [l[3], l[2]]) for (const [rx, t, c] of TRAINS) { const m = x && rx.exec(x); if (m) return { t: t || m[0].replace(/^CP /, ''), c }; }
  return null;
}
// A line's mark, the same width for every line so that lists stay in step: its own sign where the line has one (a letter or
// number the public sees), else its network's logo on a tile with a bar of the line's colour beside it. A network without a
// logo has its short name on the tile.
function tile(key, name, lazy = true) {
  const u = key ? logoUrl(key) : '';
  const q = u && LOGOS[key] ? LOGOS[key].sq : 0;      // a square or round mark; 2: coloured to its edge
  return `<span class="tile${q ? q === 2 ? ' sq full' : ' sq' : ''}${u === '' ? '' : ' cnone'}">${u === '' ? '' : logoImg(key, 'alt=""', lazy)}<i${name.length > 6 ? ' class="long"' : ''}>${esc(name)}</i></span>`;
}
const markOf = (inner, c, cls = '') => `<span class="mark ${cls}" aria-hidden="true">${inner}${c ? `<u style="background:${c}"></u>` : ''}</span>`;
const opMark = (name, key, cls = '', lazy = true) => markOf(tile(key, name || logoName(key) ? netTag(Object.assign([], { 13: name || '', 14: key || '' })) : '', lazy), '', cls);
// the logo on a line's tile and the name that stands in for it: its train's brand (logos.json "b:ICE"), else its operator's
function lineLogo(l) {
  const b = 'hr'.includes(l[0]) && trainBrand(l), key = b && 'b:' + b.t.replace(/[ -]?\d.*$/, '');
  if (b && LOGOS[key]) return [key, b.t, b.c];
  return b && !LOGOS[l[14]] ? ['', b.t, b.c] : [l[14], l[13] || logoName(l[14]) ? netTag(l) : '', b && b.c];
}
function badgeHTML(id, cls = '', l = D.lines[id]) {
  const g = signOf(id, l); if (ownSign(g)) return markOf(signHTML(g, cls), '', cls);
  const [key, name, c] = lineLogo(l), col = l[4] || c || (TL.has(id) ? P.tour : l[0] === 'h' ? P.hsr : 'hr'.includes(l[0]) ? P.rail : '#8E8E93');
  return key || name ? markOf(tile(key, name), col, cls) : markOf(`<span class="ln" style="background:${col}"></span>`, '', cls);
}
// how the railways themselves shorten their names, where the initials would not be it
const TAGS = { 'SNCF Voyageurs': 'SNCF', 'Federal Passenger Company': 'RZD', 'Russian Railways': 'RZD', 'Ukrainian Railways': 'UZ', 'České dráhy': 'ČD', 'MÁV-Start': 'MÁV', 'Korean State Railway': 'KSR', 'Korea Railroad Corporation': 'Korail', 'CFR Călători': 'CFR', 'ÖBB-Personenverkehr AG': 'ÖBB', 'Belarusian Railway': 'BCh', 'Kazakhstan Temir Zholy': 'KTZ', 'PKP Intercity': 'PKP IC', 'Renfe Operadora': 'Renfe', 'Bulgarian State Railways': 'BDZ', 'Transport for Wales': 'TfW', 'Taiwan Railway Corporation': 'TRA', 'Hessische Landesbahn': 'HLB', 'Bayerische Regiobahn': 'BRB', 'Uzbek Railways': 'UTY', 'NSW TrainLink': 'NSW', 'Greater Anglia': 'GA', 'Abellio Rail Mitteldeutschland GmbH': 'Abellio', 'Železničná spoločnosť Slovensko': 'ZSSK', 'Société nationale des transports ferroviaires': 'SNTF', 'Southeastern': 'SE', 'Central Suburban Passenger Company': 'CPPK', 'Northwest Suburban Passenger Company': 'SZPPK', 'Express Primorye': 'Express', 'Trenitalia': 'FS', 'Berliner Verkehrsbetriebe': 'BVG', 'EuroCity': 'EC', 'ÖBB nightjet': 'Nightjet', 'Ostdeutsche Eisenbahn GmbH': 'ODEG', 'Ostdeutsche Eisenbahn': 'ODEG' };
// lines without a number of their own (commuter branches) go under their network's name, shortened: "LIRR", "NJT"
function netTag(l) {
  const full = l[13] || logoName(l[14]); const lg = logoName(l[14]); if (TAGS[full]) return TAGS[full]; if (/^DB /.test(full)) return 'DB'; if (lg.length < 7 && lg === lg.toUpperCase() && lg) return lg;
  const n = (SHORT[l[13]] || l[13] || logoName(l[14]) || lineTitle(l)).replace(/\s*\(.*\)/, '').trim(), w = n.split(/[\s–-]+/).filter(x => /^[\p{Lu}\d]/u.test(x));
  if (n.length <= 9) return n;
  if (w.length > 1) return w.map(x => /^[\p{Lu}\d]{2,4}$/u.test(x) ? x : x[0]).join('').slice(0, 6);
  return n.slice(0, 7) + '…';
}
function transferBadges(ids, max = 6) {
  const out = [], nets = new Map();
  for (const i of ids) { const l = D.lines[i], g = signOf(i);
    if (ownSign(g)) { const b = signHTML(g, 'sm', lineTitle(l)); if (!out.includes(b)) out.push(b); continue; }
    // the rest by network: its logo with a bar for each of its colours here
    const [key, tag] = lineLogo(l), k = LOGOS[key] ? key : tag;
    if (!k) continue;
    if (!nets.has(k)) { nets.set(k, { key, tag, ls: [] }); out.push(k); } nets.get(k).ls.push(l); }
  const h = out.map(x => { const g = nets.get(x); if (!g) return x;
    const cs = [...new Set(g.ls.map(l => 'hr'.includes(l[0]) ? '' : l[4]).filter(Boolean))].slice(0, 5);
    return `<span class="mark sm" title="${esc(g.ls.map(lineTitle).slice(0, 8).join(', '))}">${tile(g.key, g.tag)}${cs.map(c => `<u style="background:${c}"></u>`).join('')}</span>`; });
  return h.length > max ? h.slice(0, max - 1).join('') + `<span class="badge sm more">+${h.length - max + 1}</span>` : h.join('');
}
function cityName(ci) { const c = D.cities[ci]; return c ? (c[1] || c[0]) : ''; }
function lineTitle(l) { return l[2] || l[1]; }
// a line's own name under its English one: not where that only leaves out a mapper's number or says "Line" for "Linie"
const GENERIC = /^(line|tram|metro|rail|railway|suburban|regional|express|train|night|intercity|international)$/;
function lineAlt(l) {
  const t = lineTitle(l), n = alt(l[1], t), words = x => x.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) || [];
  if (!n || /[^\u0000-\u024f\u1e00-\u1eff\u2000-\u206f]/.test(l[1])) return n;
  const own = new Set(words(l[1])), ref = (l[3] || '').replace(/\s/g, '').toLowerCase();
  return words(t).every(w => own.has(w) || GENERIC.test(w) || w === ref || /^\p{L}{0,3}\d+\p{L}?$/u.test(w)) ? '' : n;
}
function termini(id) {
  const st = D.lines[id][6]; if (st.length < 2) return '';
  const a = D.stations[st[0]], b = D.stations[st[st.length - 1]];
  if (D.lines[id][8]) return 'Loop line';
  return a && b ? `${stnName(a)} – ${stnName(b)}` : '';
}
// a station in a list: the dot it has on the map
const STN_DOT = '<span class="mark" aria-hidden="true"><span class="sdot"></span></span>';
function stnName(s) { return s ? s[1] || s[0] : ''; }
// the heading of a station's panel: "Todaimae Station", unless the name says what it is (Grand Central Terminal, Berlin
// Hauptbahnhof, Gare du Nord); "Hirai Station (Saitama)". A tram's street stop is a stop.
const SAYS_STATION = /(station|stop|halt|bahnhof|bhf\.?|stasjon|asema|pályaudvar|banegård|nádraží|stanica|stanice)$|(^|[\s(-])(terminal|terminus|interchange|hbf|gare|gares|estaci[oó]n?|estació|estação|stazione|gara|gar[ıi]?|dworzec|nádraží|vokzal|stantsiya|station|hauptbahnhof|bahnhof)($|[\s)-])/iu;
function stnTitle(s, tram) {
  const n = stnName(s), m = /^(.*\S)(\s*\([^)]*\))$/.exec(n), w = m ? m[1] : n, rest = m ? m[2] : '';
  if (labelMode === 'local' || /[^\u0000-\u024f\u1e00-\u1eff\u2000-\u206f]/.test(n) || SAYS_STATION.test(w) && !/\bterminal \w+$/i.test(w)) return n;
  return w + (tram ? ' Stop' : ' Station') + rest;
}
// station complexes: a railway station and the metro stations built into it (station[7] = main station id)
function complexOf(si) {
  const s = D.stations[si], rep = s && s[7] >= 0 ? s[7] : si, r = D.stations[rep];
  return { rep, members: (r && r[9]) || COMPLEX.get(rep) || [si] };
}
function allLinesAt(si) {
  // lines serving the whole complex plus lines at linked transfer stations
  const set = new Set(), S = i => D.stations[i];
  for (const m of complexOf(si).members) { if (!S(m)) continue; for (const l of S(m)[5]) set.add(l); for (const t of S(m)[6]) if (S(t)) for (const l of S(t)[5]) set.add(l); }
  return [...set].filter(i => D.lines[i] && (lineOn(i) || TS.has(si)));     // (a tourist line's own station, opened by a link)
}
// by kind; intercity lines longest first (their refs are internal codes: China Railway's "0007"), urban lines by
// their line number ("S2" before "S10")
const collate = new Intl.Collator(undefined, { numeric: true });
function sortLines(ids) {
  const ord = { m: 0, s: 1, l: 2, t: 3, f: 4, h: 5, r: 6 };
  return ids.sort((a, b) => {
    const A = D.lines[a], B = D.lines[b];
    if (ord[A[0]] !== ord[B[0]]) return ord[A[0]] - ord[B[0]];
    if ('hr'.includes(A[0])) { if (A[9] !== B[9]) return (B[9] || 0) - (A[9] || 0); }
    else if (!A[3] !== !B[3]) return A[3] ? -1 : 1;
    else if (A[3] && A[3] !== B[3]) return collate.compare(A[3], B[3]);
    return collate.compare(lineTitle(A), lineTitle(B));
  });
}

// ---------------------------------------------------------------- operators and logos
// A logo key (line[14], city[7]) is a key of data/logos.json: {name, url}, {name, wiki} (the logo in that English
// Wikipedia article's infobox) or {name} (no logo). The build writes an entry for every "wd:Q…" key (a Wikidata
// item); one it hasn't is looked up at runtime (the item's logo image, P154). Looked-up logos are remembered in the
// browser for 30 days.
let LOGOS = {};
const logoP = {};
let logoCache = {};
try { const c = JSON.parse(localStorage.getItem('ra-logos') || '{}'), old = Date.now() - 30 * 864e5; for (const k in c) if (c[k][1] > old) logoCache[k] = c[k]; } catch (_) {}
const logoName = key => (LOGOS[key] && LOGOS[key].name) || '';
// a logo's url, '' if there is none, undefined while it hasn't been looked up
function logoUrl(key) {
  const lg = key && LOGOS[key];
  if (lg && (lg.file || lg.url || !lg.wiki)) return lg.file || lg.url || '';
  if (logoCache[key]) return logoCache[key][0];
  return key && (key.startsWith('wd:') || (lg && lg.wiki)) ? undefined : '';
}
function resolveLogo(key) {
  const u = logoUrl(key);
  if (u !== undefined) return Promise.resolve(u);
  return logoP[key] ||= (key.startsWith('wd:') ? wikidataLogo(key.slice(3)) : lookup(() => wikiLogo(LOGOS[key].wiki))).then(url => {
    logoCache[key] = [url, Date.now()];
    try { localStorage.setItem('ra-logos', JSON.stringify(logoCache)); } catch (_) {}
    return url;
  }, () => '').then(url => { fillLogos(key, url); return url; });
}
// at most four lookups at a time, to be kind to the public APIs
const lookupQ = []; let lookups = 0;
function lookup(fn) { return new Promise((res, rej) => { lookupQ.push(() => fn().then(res, rej).finally(() => { lookups--; pump(); })); pump(); }); }
function pump() { while (lookups < 4 && lookupQ.length) { lookups++; lookupQ.shift()(); } }
// Wikidata logos are asked for in batches: one query to the Wikidata Query Service for up to 40 items (the item API,
// one request per item, soon answers "429 Too Many Requests")
const wdWait = new Map(); let wdT = 0;
function wikidataLogo(q) {
  if (!/^Q\d+$/.test(q)) return Promise.resolve('');
  return new Promise((res, rej) => { wdWait.set(q, (wdWait.get(q) || []).concat([[res, rej]])); clearTimeout(wdT); wdT = setTimeout(wdFlush, 50); });
}
async function wdFlush() {
  const batch = [...wdWait].slice(0, 40); for (const [q] of batch) wdWait.delete(q);
  if (wdWait.size) wdT = setTimeout(wdFlush, 50);
  try {
    const d = await lookup(() => fetchJSON('https://query.wikidata.org/sparql?format=json&query=' + encodeURIComponent(`SELECT ?i ?l ?r WHERE { VALUES ?i { ${batch.map(([q]) => 'wd:' + q).join(' ')} }
      ?i p:P154 ?s. ?s ps:P154 ?l; wikibase:rank ?r. FILTER(?r != wikibase:DeprecatedRank) }`)));
    const got = {};
    for (const b of d.results.bindings) {
      const q = b.i.value.split('/').pop(), pref = /Preferred/.test(b.r.value);
      if (!got[q] || pref) got[q] = decodeURIComponent(b.l.value.split('/Special:FilePath/').pop());
    }
    for (const [q, cbs] of batch) for (const [res] of cbs) res(got[q] ? 'https://commons.wikimedia.org/wiki/Special:FilePath/' + encodeURIComponent(got[q].replace(/ /g, '_')) + '?width=120' : '');
  } catch (e) { for (const [, cbs] of batch) for (const [, rej] of cbs) rej(e); }
}
const WIKI_API = 'https://en.wikipedia.org/w/api.php?origin=*&format=json&formatversion=2&';
async function wikiLogo(title) {
  const p = await fetchJSON(WIKI_API + 'action=parse&prop=wikitext&section=0&redirects=1&page=' + encodeURIComponent(title));
  const wt = (p.parse && p.parse.wikitext) || '';
  const m = /\|\s*logo\s*=\s*(?:\[\[)?\s*(?:File:|Image:)?\s*([^|\]\n{}=]+?\.(?:svg|png|jpe?g|gif))/i.exec(wt);
  if (!m) return '';
  const q = await fetchJSON(WIKI_API + 'action=query&prop=imageinfo&iiprop=url&iiurlwidth=120&titles=' + encodeURIComponent('File:' + m[1].trim()));
  const pg = q.query && q.query.pages && q.query.pages[0], ii = pg && pg.imageinfo && pg.imageinfo[0];
  return ii ? (ii.thumburl || ii.url || '') : '';
}
// <img> of a logo, loaded as it scrolls into view; one still being looked up is filled in (or dropped) when the answer
// comes. Its holder shows the logo (class clogo instead of cnone) once the image has loaded, and keeps its placeholder
// (same size) if it never does.
function logoImg(key, attrs = 'alt=""', lazy = true) {
  const u = logoUrl(key);
  if (u === '') return '';
  if (u === undefined) resolveLogo(key);
  return `<img ${attrs} data-lg="${esc(key)}"${u ? ` src="${esc(u)}"` : ''}${lazy ? ' loading="lazy"' : ''} referrerpolicy="no-referrer" onload="this.parentNode.classList.replace('cnone','clogo')" onerror="logoFailed(this)">`;
}
// Wikimedia turns requests away when there are many at once: once more, a little later
window.logoFailed = im => { if (im.dataset.again || !/wikimedia/.test(im.src)) return im.remove(); im.dataset.again = 1; const u = im.src; setTimeout(() => { im.loading = 'eager'; im.src = u + (u.includes('?') ? '&' : '?') + 'again'; }, 1500 + Math.random() * 2000); };
function fillLogos(key, url) {
  for (const im of document.querySelectorAll('img[data-lg]:not([src])')) {
    if (im.dataset.lg !== key) continue;
    if (url) im.src = url; else im.remove();
  }
}
// operators of these lines as [name, logo key, one of its lines], one per logo, intercity operators first
function operators(ids) {
  const m = new Map();
  for (const i of [...ids].sort((a, b) => 'hr'.includes(D.lines[b][0]) - 'hr'.includes(D.lines[a][0]))) {
    const l = D.lines[i], name = l[13] || logoName(l[14]), k = l[14] || name;
    if (k && !m.has(k)) m.set(k, [name, l[14], i]);
  }
  return [...m.values()];
}
// an operator's logo and name, which open its network
const opHTML = (i, h) => `<button class="op" data-op="${i}" title="All its lines">${h}<svg viewBox="0 0 8 12" aria-hidden="true"><path d="M2 2l4 4-4 4"/></svg></button>`;
function operatorsHTML(ids) {
  const ops = operators(ids);
  return ops.slice(0, 6).map(([name, key, i]) => opHTML(i, logoImg(key) + esc(name))).join('') + (ops.length > 6 ? `<span class="op">+${ops.length - 6} more</span>` : '');
}

// ---------------------------------------------------------------- panel rendering
const body = $('#body');
// phones (and foldables, small tablets) start with the map alone; the menu opens from its button, and a line or station
// tapped on the map shows it until that is closed again
const phone = () => innerWidth <= 640, handheld = () => phone() || matchMedia('(pointer: coarse)').matches && Math.min(innerWidth, innerHeight) <= 900;
let peek = false;      // the panel is open only for what was tapped
// size: falsy leaves the sheet as it is, 'full' opens it, 'card' (phones: a line or station) shows its head alone, the rest a
// swipe or tap away
function setBody(html, size, quiet) {
  const pn = $('#panel');
  if (quiet) { if (peek) { peek = false; sheet('hid'); } }        // the home view never opens a hidden panel
  else if (pn.classList.contains('hid')) { peek = handheld(); pn.classList.remove('hid'); if (phone()) pn.classList.add('min'); }
  body.innerHTML = html; body.scrollTop = 0; $('#phead').classList.remove('scrolled');
  if (size) sheet(size === 'card' && handheld() ? 'card' : 'full');
  else if (pn.classList.contains('card')) sheet('min');
}
body.addEventListener('scroll', () => $('#phead').classList.toggle('scrolled', body.scrollTop > 2));
// wait for a view's data (showing that it's loading if that takes a moment); false if it failed or another view took over
async function ready(p, t, what = 'Loading…') {
  const tm = setTimeout(() => { if (t === nav) setBody(`<div class="note loading">${what}</div>`); }, 250);
  try { await p; return t === nav; }
  catch (e) { if (t === nav) setBody(`<div class="note">This did not load (${esc(e.message)}). Please try again.</div>`); return false; }
  finally { clearTimeout(tm); }
}
// the city's metro operator logo, or an empty slot (keeps the names aligned) when there isn't one
function cityIcon(ci, big = false) {
  const key = D.cities[ci] && D.cities[ci][7], u = logoUrl(key);
  if (!u && u !== undefined) return big ? '' : '<span class="ico cnone" aria-hidden="true"></span>';
  const name = esc(logoName(key));
  return `<span class="ico cnone${big ? ' big' : ''}">${logoImg(key, `alt="${name}" title="${name}"`, !big)}</span>`;
}
const GO = '<svg viewBox="0 0 9 14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 1.5 7.5 7 2 12.5"/></svg>';
const BACK = '<button class="back" data-act="back"><svg viewBox="0 0 9 14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7.5 1.5 2 7l5.5 5.5"/></svg>Back</button>';
const CLOSE = '<button class="ibtn" data-act="close" aria-label="Close"><svg viewBox="0 0 12 12" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M2 2l8 8M10 2l-8 8"/></svg></button>';
const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? '' : 's'}`;

function renderHome() {
  nav++; view.stack = [];
  if (map) setURL();
  const cs = D.countries.filter((c, i) => countryLines(i, false) + countryLines(i, true) > 0);
  const st = IX.stats;
  let h = `<div class="stats">` + [[fewer(st.urban, t => !'hr'.includes(t[0])), 'urban lines'], [fewer(st.intercity, t => 'hr'.includes(t[0])), 'intercity lines'],
    [st.stations - (tourist ? 0 : (IX.tourist || {}).n || 0), 'stations'], [cs.length, 'countries']]
    .map(([n, w]) => `<div><b>${(n || 0).toLocaleString()}</b><span>${w}</span></div>`).join('') + `</div>`;
  h += `<div class="modes" id="modes" role="group" aria-label="Show on the map">` + MODES.map(m =>
    `<button class="mode" role="switch" data-mode="${m.k}" aria-checked="${vis[m.k]}"><i class="ln" style="background:${m.sw}"></i><span>${m.name}</span></button>`).join('') + `</div>`;
  h += `<div class="opts"><span>Labels</span><div class="seg" role="group" aria-label="Label language">` +
    [['en', 'English'], ['both', 'Both'], ['local', 'Local']].map(([m, t]) => `<button data-lab="${m}" aria-pressed="${labelMode === m}">${t}</button>`).join('') + `</div></div>`;
  if (manifest.nets) h += `<button class="opts go" data-act="nets"><span>Networks</span><span class="val">${netOff.size ? (manifest.nets.length - netOff.size).toLocaleString() + ' of ' + manifest.nets.length.toLocaleString() + ' shown' : 'All shown'}${GO}</span></button>`;
  if (classic) h += `<button class="opts go" data-act="classic"><span>Classic mode</span><span class="val">Back to the usual map${GO}</span></button>`;
  h += `<button class="opts go" data-act="about"><span>About</span><span class="val">${GO}</span></button>`;
  setBody(h, false, true);
}
// ---- the About view: where the map's data, its background and the logos come from
function renderAbout(push = true) {
  nav++;
  if (push) pushView(['about']);
  const a = (u, t) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`;
  setBody(BACK + `<div class="dhead"><div><h2>About</h2></div>${CLOSE}</div><div class="about">
<p>Rail Atlas is a noncommercial map of the world\u2019s passenger rail lines.</p>
<h3>Rail data</h3><p>\u00a9 ${a('https://www.openstreetmap.org/copyright', 'OpenStreetMap')} contributors, as mapped on ${esc(fmtDate(IX.date))}. New or changed services may differ from timetables.</p>
<h3>Background map</h3><p>${a('https://openfreemap.org', 'OpenFreeMap')}, \u00a9 ${a('https://www.openmaptiles.org/', 'OpenMapTiles')}, data from ${a('https://www.openstreetmap.org/copyright', 'OpenStreetMap')}.</p>
<h3>Logos</h3><p>Logos belong to their operators. ${a('data/logos/SOURCES.tsv', 'Where each one is from')}</p></div>`, 'full');
}
// ---- the Networks view: the networks on the part of the map in view; a tap shows or hides one
const netName = n => manifest.nets[n][0], netLines = n => manifest.nets[n][3];
function netsInView() {
  const b = map.getBounds(), w = b.getWest(), e = b.getEast(), s = b.getSouth(), n = b.getNorth(), at = new Map(), out = new Set();
  if (map.getZoom() < 3) return null;      // (the world overview has no lines of its own)
  for (const f of map.querySourceFeatures('rail', { sourceLayer: 'rail' })) {
    const g = f.properties.g; if (g == null || out.has(g)) continue;
    const t = f.geometry.type === 'LineString' ? [f.geometry.coordinates] : f.geometry.coordinates;
    let x0 = 999, x1 = -999, y0 = 999, y1 = -999, hit = false;
    for (const c of t) { let prev = null; for (const p of c) {
      if (p[0] >= w && p[0] <= e && p[1] >= s && p[1] <= n) { hit = true; break; }
      if (prev) { x0 = Math.min(p[0], prev[0]); x1 = Math.max(p[0], prev[0]); y0 = Math.min(p[1], prev[1]); y1 = Math.max(p[1], prev[1]); if (x0 <= e && x1 >= w && y0 <= n && y1 >= s && (x0 >= w && x1 <= e || y0 >= s && y1 <= n)) { hit = true; break; } }
      prev = p; } if (hit) break; }
    if (hit) { out.add(g); for (const k of manifest.netsets[g]) at.set(k, 1); }
  }
  return [...at.keys()];
}
let netQ = '', netIds = [];      // what is typed in the view's search box; the networks it lists
const netsFound = q => manifest.nets.map((_, i) => i).filter(i => norm(netName(i) + ' ' + logoName(manifest.nets[i][1]) + ' ' + countryName(manifest.nets[i][2])).includes(q));
const netHTML = () => {
  const q = norm(netQ), here = netsInView(), found = q && netsFound(q);
  netIds = found || here || manifest.nets.map((_, i) => i);
  let ids = [...netIds];
  ids = ids.sort((a, b) => netLines(b) - netLines(a) || netName(a).localeCompare(netName(b)));
  const total = ids.length; ids = ids.slice(0, 80);
  let h = `<div class="sec nets"><span>${q ? 'Networks found' : here ? 'On the map now' : 'Largest networks'} · ${total.toLocaleString()}</span>` +
    `<span class="acts"><button data-act="netall">Show all</button><button data-act="netnone">Hide ${q ? 'these' : 'all'}</button></span></div>`;
  for (const i of ids) { const [name, nk, k, n] = manifest.nets[i], key = nk || (LOGOS[manifest.netkeys[i]] ? manifest.netkeys[i] : '');
    h += `<div class="row net${netOff.has(i) ? ' off' : ''}"><button class="tap" role="switch" data-net="${i}" aria-checked="${!netOff.has(i)}">${opMark(name, key)}<span class="t"><b>${esc(name)}</b><span>${esc([countryName(k), plural(n, 'line')].join(' · '))}</span></span></button>` +
      `<button class="only" data-only="${i}" aria-label="Show only ${esc(name)}">Only</button></div>`; }
  if (!ids.length) h += `<div class="note">${q ? 'No network has that name.' : 'No rail lines in this part of the map.'}</div>`;
  else if (total > ids.length) h += `<div class="note">${(total - ids.length).toLocaleString()} more: ${here ? 'zoom in or ' : ''}search by name.</div>`;
  return h;
};
function renderNets(push = true) {
  nav++;
  const h = BACK + `<div class="dhead"><div><h2>Networks</h2><div class="meta">Tap a network to show or hide its lines</div></div>${CLOSE}</div>` +
    `<div class="netq"><input id="nq" type="search" autocomplete="off" spellcheck="false" placeholder="Find a network" aria-label="Find a network" value="${esc(netQ)}"></div><div id="netlist">${netHTML()}</div>`;
  if (push) pushView(['nets']);
  setBody(h, true);
  netsAt = netsView();
}
let netsAt = '';        // the view the list was made for
function updateNets() {
  const el = $('#netlist'); if (!el) return;
  const f = document.activeElement, k = el.contains(f) && ['net', 'only', 'act'].find(x => f.dataset[x] != null), v = k && f.dataset[k];
  netsAt = netsView(); el.innerHTML = netHTML();
  if (k) { const b = el.querySelector(`[data-${k}="${v}"]`); if (b) b.focus({ preventScroll: true }); }
}
const netsView = () => [...map.getBounds().toArray().flat(), map.getZoom()].map(x => x.toFixed(4)).join();
function netsChanged() { setNets(); dropSigns(); applyStyle(); updateNets(); }

function countryRow(k) {
  const c = D.countries[k], ic = countryLines(k, false), ur = countryLines(k, true);
  const sub = [alt(c[2], c[1]), ic ? ic.toLocaleString() + ' intercity' : '', ur ? ur.toLocaleString() + ' urban' : ''].filter(Boolean).join(' · ');
  return `<button class="row" data-country="${k}"><span class="ico flag" aria-hidden="true">${flag(c[0])}</span><span class="t"><b>${esc(c[1])}</b><span>${esc(sub)}</span></span><span class="n">${plural(ic + ur, 'line')}</span></button>`;
}
function cityRow(i, showCountry = false) {
  const c = D.cities[i];
  const sub = [alt(c[0], c[1]), showCountry ? countryName(c[6]) : ''].filter(Boolean).join(' · ') || countryName(c[6]);
  return `<button class="row" data-city="${i}">${cityIcon(i)}<span class="t"><b>${esc(c[1] || c[0])}</b><span>${esc(sub)}</span></span><span class="n">${plural(cityLines(i), 'line')}</span></button>`;
}
async function renderCountry(k, push = true, fit = false) {
  const t = ++nav, fitted = fit && fitCountry(k);
  if (!await ready(needCountry(k), t)) return;
  if (fit && !fitted) fitCountry(k);
  const c = D.countries[k];
  const ids = sortLines(loadedLines(l => l[12] === k && 'hr'.includes(l[0])));
  const cities = D.cities.map((x, i) => [i, x]).filter(([i, x]) => x[6] === k && cityLines(i) > 0).sort((a, b) => cityLines(b[0]) - cityLines(a[0]) || b[1][4] - a[1][4]);
  const ic = countryLines(k, false), ur = countryLines(k, true);
  const meta = [ic ? plural(ic, 'intercity line') : '', ur ? plural(ur, 'urban line') : ''].filter(Boolean).join(' · ');
  let h = BACK + `<div class="dhead"><span class="ico flag big" aria-hidden="true">${flag(c[0])}</span><div><h2>${esc(c[1])}</h2>${alt(c[2], c[1]) ? `<div class="nat">${esc(c[2])}</div>` : ''}<div class="meta">${esc(meta)}</div></div>${CLOSE}</div>`;
  if (cities.length) { h += `<div class="sec">Cities with urban rail · ${cities.length}</div>`; for (const [i] of cities) h += cityRow(i); }
  for (const [kk, name] of [['h', 'High-speed rail'], ['r', 'Rail']]) {
    const g = ids.filter(i => D.lines[i][0] === kk);
    if (!g.length) continue;
    h += `<div class="sec">${name} · ${g.length.toLocaleString()}</div>` + lineRows(g);
  }
  if (push) pushView(['country', k]);
  setBody(h, true);
}
async function renderCity(ci, push = true, fly = false) {
  const t = ++nav, c = D.cities[ci];
  if (!await ready(needCity(ci), t)) return;
  const ids = sortLines(loadedLines(l => l[5] === ci));
  if (fly) flyCity(ids, c);
  const groups = { m: [], s: [], l: [], t: [], f: [] };
  for (const i of ids) (groups[D.lines[i][0]] || (groups[D.lines[i][0]] = [])).push(i);
  const meta = [plural(ids.length, 'urban rail line'), countryName(c[6])].filter(Boolean).join(' · ');
  let h = BACK + `<div class="dhead">${cityIcon(ci, true)}<div><h2>${esc(c[1] || c[0])}</h2>${alt(c[0], c[1]) ? `<div class="nat">${esc(c[0])}</div>` : ''}<div class="meta">${esc(meta)}</div></div>${CLOSE}</div>`;
  const GN = { m: 'Metro', s: 'Suburban & commuter rail', l: 'Light rail, monorail & maglev', t: 'Tram', f: 'Funicular' };
  for (const k of ['m', 's', 'l', 't', 'f']) if (groups[k].length) h += `<div class="sec">${GN[k]}</div>` + lineRows(groups[k]);
  if (push) pushView(['city', ci]);
  setBody(h, true);
}
// a line's row; search results pass a stand-in record built from data/search.json until its shard is loaded (and
// leave out the stop count, which only loaded lines know). Lines of the same name also say where they run.
function lineRow(i, showPlace = true, l = D.lines[i], ends = false, stops = true) {
  const urban = !'hr'.includes(l[0]);
  const place = !showPlace ? '' : urban ? cityName(l[5]) : countryName(l[12]);
  const sub = [ends && D.lines[i] ? termini(i) : '', lineAlt(l), !urban && l[9] ? l[9].toLocaleString() + ' km' : '', place, TL.has(i) ? 'tourist line' : ''].filter(Boolean).join(' · ');
  return `<button class="row" data-line="${i}">${badgeHTML(i, '', l)}<span class="t"><b>${esc(lineTitle(l))}</b><span>${esc(sub)}</span></span><span class="n">${stops && l[6].length ? l[6].length + ' stops' : ''}</span></button>`;
}
const sameTitle = ls => { const n = new Map(); for (const l of ls) n.set(lineTitle(l), (n.get(lineTitle(l)) || 0) + 1); return l => n.get(lineTitle(l)) > 1; };
function lineRows(ids, showPlace = false) { const dup = sameTitle(ids.map(i => D.lines[i])); return ids.map(i => lineRow(i, showPlace, D.lines[i], dup(D.lines[i]))).join(''); }
function renderLine(id, push = true) {
  const l = D.lines[id]; const col = lineColor(id);
  const urban = !'hr'.includes(l[0]);
  const meta = [KNAME[l[0]], TL.has(id) ? 'Tourist line' : '', urban ? cityName(l[5]) : countryName(l[12]), l[6].length ? `${l[6].length} stations` : '', l[9] ? `${l[9].toLocaleString()} km` : ''].filter(Boolean).join(' · ');
  let h = (view.stack.length ? BACK : '') + `<div class="dhead">${ownSign(signOf(id)) || !(l[13] || l[14]) ? badgeHTML(id) : `<button class="opb" data-op="${id}" aria-label="${esc((l[13] || logoName(l[14])) + ': all its lines')}">${badgeHTML(id)}</button>`}<div><h2>${esc(lineTitle(l))}</h2>${lineAlt(l) ? `<div class="nat">${esc(l[1])}</div>` : ''}<div class="meta">${esc(meta)}</div>${termini(id) ? `<div class="meta">${esc(termini(id))}</div>` : ''}<div class="ops">${ownSign(signOf(id)) ? operatorsHTML([id]) : l[13] || l[14] ? opHTML(id, esc(l[13] || logoName(l[14]))) : ''}</div></div>${CLOSE}</div>`;
  if (!l[6].length) h += `<div class="note">OpenStreetMap has no station data for this line.</div>`;
  h += stopList(l[6], col, id, !!l[8]);
  for (const br of l[7]) {
    const main = new Set(l[6]); const extra = br.filter(s => !main.has(s));
    if (!extra.length) continue;
    h += `<div class="sec">Branch · ${esc(stnName(D.stations[br[0]]))} – ${esc(stnName(D.stations[br[br.length - 1]]))}</div>` + stopList(br, col, id, false);
  }
  if (push) pushView(['line', id]);
  setBody(h, 'card');
}
function stopList(st, col, lineId, loop) {
  let h = `<ol class="stops${loop ? ' loop' : ''}" style="--lc:${col}">`;
  for (const si of st) {
    const s = D.stations[si]; if (!s) continue;
    const other = sortLines(allLinesAt(si).filter(x => x !== lineId));
    const urb = other.filter(x => 'mlstf'.includes(D.lines[x][0]));
    const inter = other.filter(x => 'hr'.includes(D.lines[x][0]));
    let tx = transferBadges(urb, 5);
    if (inter.length) tx += transferBadges(inter, 3);
    h += `<li class="stop${other.length ? ' x' : ''}" data-stn="${si}" tabindex="0"><span class="rail"></span><span class="st"><b>${esc(stnName(s))}</b>${alt(s[0], stnName(s)) ? `<span>${esc(s[0])}</span>` : ''}</span><span class="tx">${tx}</span></li>`;
  }
  return h + '</ol>';
}
const STN_KIND = { h: 'High-speed rail', r: 'Railway', m: 'Metro', l: 'Light rail', s: 'Suburban rail', t: 'Tram', f: 'Funicular' };
const UKIND = { m: 'metro', l: 'light rail', t: 'tram', f: 'funicular' };
const andList = a => a.length > 1 ? a.slice(0, -1).join(', ') + ' & ' + a[a.length - 1] : a[0] || '';
// si: the station whose dot was tapped; its panel has the whole place's lines, under the name on that dot
function renderStation(si, push = true) {
  const { rep, members } = complexOf(si);
  const s = D.stations[si] || D.stations[rep], S = members.filter(m => D.stations[m]);
  const lines = sortLines([...new Set(S.flatMap(m => D.stations[m][5]))].filter(i => D.lines[i] && (lineOn(i) || TS.has(rep))));
  const kinds = [...new Set(lines.map(i => D.lines[i][0]))].sort((a, b) => 'hrsmlft'.indexOf(a) - 'hrsmlft'.indexOf(b));
  const kindText = kinds.map(k => STN_KIND[k]).filter(Boolean).join(' · ') + ('hrs'.includes(s[4]) ? ' station' : '');
  const meta = [kindText, countryName(s[8])].filter(Boolean).join(' · ');
  // the other names inside the complex (St Pancras in King's Cross, Lo Wu in Luohu)
  const names = [...new Set(S.map(m => stnName(D.stations[m])))].filter(n => n && n !== stnName(s));
  const also = names.length ? `<div class="meta">Also ${esc(names.slice(0, 4).join(', '))}${names.length > 4 ? ` and ${names.length - 4} more` : ''}</div>` : '';
  let h = (view.stack.length ? BACK : '') + `<div class="dhead"><div><h2>${esc(stnTitle(s, kinds.every(k => k === 't')))}</h2>${alt(s[0], stnName(s)) ? `<div class="nat">${esc(s[0])}</div>` : ''}<div class="meta">${esc(meta)}</div>${also}</div>${CLOSE}</div>`;
  h += `<div class="cardx">${transferBadges(lines.filter(i => !'hr'.includes(D.lines[i][0])), 14)}<span class="all">${plural(lines.length, 'line')}</span></div>`;
  for (const [title, ids] of stationSections(lines)) h += `<div class="sec">${esc(title)}${ids.length > 12 ? ' · ' + ids.length : ''}</div>` + (ids.every(i => 'hr'.includes(D.lines[i][0])) ? byOperator(ids) : lineRows(ids));
  const inComplex = new Set(members);
  const near = [...new Set(S.flatMap(m => D.stations[m][6]))].filter(t => D.stations[t] && !inComplex.has(t) && complexOf(t).rep !== rep && (tourist || !TS.has(t)));
  if (near.length) {
    h += `<div class="sec">Connections nearby</div>`;
    for (const t of near) {
      const o = D.stations[t]; const n = o[5].filter(i => D.lines[i] && lineOn(i)).length;
      h += `<button class="row" data-stn="${t}">${STN_DOT}<span class="t"><b>${esc(stnName(o))}</b><span>${esc(STN_KIND[o[4]] || '')}${n ? ' · ' + plural(n, 'line') : ''}</span></span></button>`;
    }
  }
  if (push) pushView(['stn', si]);
  setBody(h, 'card');
}
// the lines of a station under headings, as the station's own guide has them: high-speed trains (the Shinkansen) first, then
// other trains, then the city's suburban trains, metro, light rail and trams. In Japan the lines of a railway stay together under its
// name, JR's first, and the named expresses, which run over those lines, have a heading of their own.
const isJP = l => (D.countries[l[12]] || [])[0] === 'JP', COMPANY = /,? *\b(Company|Corporation|Co\.|Ltd\.?|Inc\.?|Kabushiki ?gaisha)(?=,| |$)/gi;
const opShort = o => SHORT[o] || (o || '').replace(COMPANY, '').replace(/[, ]+$/, '');
const opKey = o => opShort(o).replace(/ (Electric )?(Railways?|Railroad)$/, '');
const isExpress = l => l[0] === 'r' && !/線|ライン|快速|–|系統/.test(l[1]) && !/\b(Lines?|Rapid|Local)\b/.test(l[2] || '');
function stationSections(lines) {
  const out = [], put = (t, ids) => { if (ids.length) out.push([t, ids]); }, kind = (ids, ks) => ids.filter(i => ks.includes(D.lines[i][0]));
  const jp = lines.filter(i => isJP(D.lines[i])), rest = lines.filter(i => !isJP(D.lines[i]));
  put('Shinkansen', kind(jp, 'h').sort((a, b) => /shinkansen/i.test(lineTitle(D.lines[b])) - /shinkansen/i.test(lineTitle(D.lines[a]))));
  put('High-speed rail', byRailway(kind(rest, 'h')));
  const own = jp.filter(i => D.lines[i][0] !== 'h'), ex = own.filter(i => isExpress(D.lines[i])), ops = new Map();
  for (const i of own) if (!ex.includes(i)) { const o = D.lines[i][13] || logoName(D.lines[i][14]), k = opKey(o), g = ops.get(k) || { t: '', ids: [] }; if (opShort(o).length > g.t.length) g.t = opShort(o); g.ids.push(i); ops.set(k, g); }
  const rank = g => /^JR /.test(g.t) ? 0 : g.ids.some(i => 'rs'.includes(D.lines[i][0])) ? 1 : g.ids.some(i => D.lines[i][0] === 'm') ? 2 : 3;
  const groups = [...ops.values()].sort((a, b) => rank(a) - rank(b) || b.ids.length - a.ids.length || collate.compare(a.t, b.t)), jr = groups.filter(g => !rank(g));
  for (const g of jr) put(g.t, byCode(g.ids));
  put('Limited expresses', byRailway(ex));
  for (const g of groups) if (rank(g)) put(g.t || 'Other lines', byCode(g.ids));
  put('Rail', byRailway(kind(rest, 'r')));
  const byCity = new Map(); for (const i of kind(rest, 'smltf')) { const c = cityName(D.lines[i][5]); if (!byCity.has(c)) byCity.set(c, []); byCity.get(c).push(i); }
  for (const [c, ids] of byCity) {
    const other = kind(ids, 'mltf'), what = andList([...new Set(other.map(i => UKIND[D.lines[i][0]]))]);
    put(c ? c + ' suburban & commuter rail' : 'Suburban & commuter rail', kind(ids, 's'));
    put(c ? c + ' ' + what : what.replace(/^./, x => x.toUpperCase()), other);
  }
  return out;
}
// by the line's letter or number; lines without one after those, the longest first
function byCode(ids) {
  const code = i => D.lines[i][3] || (signOf(i) || {}).t || '';
  return ids.sort((a, b) => { const A = D.lines[a], B = D.lines[b], x = code(a), y = code(b); return !x - !y || collate.compare(x, y) || (B[9] || 0) - (A[9] || 0) || collate.compare(lineTitle(A), lineTitle(B)); });
}
// the railway with the most lines here first, and each one's lines together
function byRailway(ids) {
  const n = new Map(), o = i => opKey(D.lines[i][13] || logoName(D.lines[i][14])); for (const i of ids) n.set(o(i), (n.get(o(i)) || 0) + 1);
  const at = new Map(byCode(ids).map((i, k) => [i, k]));
  return ids.sort((a, b) => o(a) === o(b) ? at.get(a) - at.get(b) : n.get(o(b)) - n.get(o(a)) || collate.compare(o(a), o(b)));
}
// a long list of intercity lines (Russian and Indian stations list every train) folds each big operator's lines
function byOperator(ids) {
  if (ids.length <= 12) return lineRows(ids);
  const ops = new Map(); for (const i of ids) { const o = D.lines[i][13] || ''; if (!ops.has(o)) ops.set(o, []); ops.get(o).push(i); }
  let h = '', rest = [];
  for (const [o, g] of [...ops].sort((a, b) => b[1].length - a[1].length)) {
    if (g.length < 4) { rest = rest.concat(g); continue; }
    h += `<details class="fold"><summary class="row">${opMark(o, (g.map(i => D.lines[i]).find(l => l[14]) || [])[14])}<span class="t"><b>${esc(o || 'Other operators')}</b></span><span class="n">${plural(g.length, 'line')}</span></summary>${lineRows(g)}</details>`;
  }
  return h + lineRows(sortLines(rest));
}
async function renderChooser(ids) {
  const t = ++nav;
  if (!await ready(need(ids), t)) return;
  ids = sortLines(ids.filter(i => D.lines[i]));
  let h = `<div class="dhead"><div><h2>${ids.length} Lines</h2></div>${CLOSE}</div>`;
  h += lineRows(ids, true);
  pushView(['choose', ids]);
  setBody(h, true);
}
// ---- the open view in the URL (#view=zoom/lat/lng&line=<id>-<name>, stn=, city=, cc=<ISO>) and in the browser
// history: each view is a history entry holding the panel's view stack, so Back and Forward walk through them
const slug = t => (t || '').normalize('NFKD').replace(/[\u0300-\u036f'’]/g, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '').slice(0, 40);
function viewParam(v) {
  if (!v) return '';
  if (v[0] === 'line' && D.lines[v[1]]) return 'line=' + v[1] + '-' + encodeURIComponent(slug(lineTitle(D.lines[v[1]])));
  if (v[0] === 'stn' && D.stations[v[1]]) return 'stn=' + v[1] + '-' + encodeURIComponent(slug(stnName(D.stations[v[1]])));
  if (v[0] === 'city') return 'city=' + v[1] + '-' + encodeURIComponent(slug(cityName(v[1])));
  if (v[0] === 'country') return 'cc=' + D.countries[v[1]][0];
  return '';
}
let replaceNav = -1;   // the navigation that restores a history entry (or opens a link) replaces the entry, not adds one
function setURL(replace = nav === replaceNav) {
  const p = viewParam(view.stack[view.stack.length - 1]);
  const h = '#' + location.hash.slice(1).split('&').filter(x => x && !/^(line|stn|city|cc)=/.test(x)).concat(p ? [p] : []).join('&');
  const d = (history.state && history.state.d) || 0;
  if (replace || h === location.hash) history.replaceState({ ra: view.stack.slice(), d }, '', h);
  else history.pushState({ ra: view.stack.slice(), d: d + 1 }, '', h);
}
function pushView(v) { view.stack.push(v); setURL(); }
// show the last view of a stack, with the rest behind it for the panel's Back button
function openView(stack) {
  view.stack = stack.slice(0, -1);
  const v = stack[stack.length - 1], q = $('#q').value.trim();
  replaceNav = nav + 1;
  if (!v) { clearSelection(); return q ? renderResults(q) : renderHome(); }
  if (v[0] === 'country') { clearSelection(); renderCountry(v[1]); }
  else if (v[0] === 'city') { clearSelection(); renderCity(v[1]); }
  else if (v[0] === 'line') selectLine(v[1], { fit: false });
  else if (v[0] === 'stn') showStation(v[1], { fly: false });
  else if (v[0] === 'choose') { clearSelection(); renderChooser(v[1]); }
  else if (v[0] === 'net') showNetwork(v[1], v[2], v[3], { fit: false });
  else if (v[0] === 'nets') { clearSelection(); renderNets(); }
  else if (v[0] === 'about') { clearSelection(); renderAbout(); }
}
// the panel's Back button goes back in the browser history when the previous entry is this view stack's
function goBack() {
  const st = history.state;
  if (st && st.d > 0 && st.ra && st.ra.length === view.stack.length) return history.back();
  openView(view.stack.slice(0, -1));
}
// (a link pasted over this one, or an edited URL, is an entry without a state)
addEventListener('popstate', e => {
  if (!IX || !map) return;
  if (e.state && e.state.ra) openView(e.state.ra);
  else if (/[#&](line|stn|city|cc)=/.test(location.hash)) openLink(location.hash);
  else openView([]);
});
// a shared link: the view it names, checked against the name in it (ids change between data builds)
async function openLink(hash) {
  const p = new Map(hash.slice(1).split('&').map(x => [x.slice(0, x.indexOf('=')), decodeURIComponent(x.slice(x.indexOf('=') + 1))]));
  const fit = !p.has('view'), id = v => parseInt(v, 10), name = v => v.replace(/^\d+-?/, '');
  replaceNav = nav + 1;
  if (p.has('cc')) {
    const k = D.countries.findIndex(c => c[0] === p.get('cc').toUpperCase());
    if (k >= 0) return renderCountry(k, true, fit);
  }
  if (p.has('city')) {
    const v = p.get('city'), ci = slug(cityName(id(v))) === name(v) ? id(v) : D.cities.findIndex((c, i) => c[5] && slug(cityName(i)) === name(v));
    if (ci >= 0) return renderCity(ci, true, fit);
  }
  for (const [key, R, title] of [['line', LR, i => lineTitle(D.lines[i])], ['stn', SR, i => stnName(D.stations[i])]]) {
    if (!p.has(key)) continue;
    const v = p.get(key); let i = id(v);
    try {
      if (shardOf(R, i) >= 0) await (key === 'line' ? need([i]) : need([], [i]));
      if (!(key === 'line' ? D.lines[i] : D.stations[i]) || slug(title(i)) !== name(v)) {
        await loadSearch();
        const e = IDX[key === 'line' ? 'l' : 's'].find(e => slug(e[1] || e[2]) === name(v));
        if (!e) return;
        i = e[0];
      }
    } catch (_) { return; }
    replaceNav = nav + 1;
    return key === 'line' ? selectLine(i, { fit }) : showStation(i, { fly: fit });
  }
}

// ---------------------------------------------------------------- search
// data/search.json loads on first use: {l: [[line, en, native, ref, city, kind, country]], s: [[station, en, native, kind, lines, country]]}.
// Names are compared word by word, in lower case without accents and with common abbreviations spelled out ("Hbf" is
// "Hauptbahnhof", "St" is "Saint", so that a word still being typed matches), and results are ranked by how well they
// match times how much the place matters:
// a station by its lines, a city by its population, a line by its kind and city. The index is built a slice at a time
// (the page stays responsive) and dropped after a few idle minutes (phones).
const FOLD = { hbf: 'hauptbahnhof', hb: 'hauptbahnhof', st: 'saint', ste: 'sainte', stn: 'station', mt: 'mount', ft: 'fort',
  centraal: 'central', centrale: 'central', centrala: 'central', centralna: 'central', centralny: 'central', centralnyy: 'central' };
function norm(s, fold = true) {
  const w = (s || '').toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g, '').replace(/ß/g, 'ss').replace(/['’`]/g, '').split(/[^\p{L}\p{N}\p{M}]+/u).filter(Boolean);
  return w.length ? [''].concat(fold ? w.map(x => FOLD[x] || x) : w).join(' ') : '';   // ' word word', one flat string
}
// IDX: per entry its type (l line, s station, c city, n country), id, names (a, b), other words (x: a line's city, a
// country's other names), code (r: line ref, country ISO), importance (w) and search.json row (e)
let IDX = null, idxP = null, idxUsed = 0;
function loadSearch() {
  idxUsed = Date.now();
  return idxP ||= fetchJSON(ver('data/search.json')).then(async d => {
    const X = { l: d.l, s: d.s, t: [], i: [], a: [], b: [], x: [], r: [], w: [], e: [] };
    const add = (t, i, a, b, x, r, w, e) => { X.t.push(t); X.i.push(i); X.a.push(a); X.b.push(b === a ? a : b); X.x.push(x); X.r.push(r); X.w.push(w); X.e.push(e); };
    const lg = Math.log10, cn = D.cities.map((c, i) => norm(cityName(i)));
    const cw = D.countries.map(c => 0.03 * lg(1 + c[3] + c[4]));
    const pop = ci => D.cities[ci] ? lg(1 + D.cities[ci][4]) : 0;
    D.countries.forEach((c, i) => { if (c[3] + c[4] > 0) add('n', i, norm(c[1]), norm(c[2]) || norm(c[1]), norm(COUNTRY_ALIAS[c[0]]), ' ' + c[0].toLowerCase(), 1.3, null); });
    D.cities.forEach((c, i) => { if (c[5] > 0) add('c', i, cn[i], norm(c[0]) || cn[i], '', '', 0.55 + 0.08 * pop(i), null); });
    const slice = async (rows, f) => { for (let k = 0; k < rows.length; k += 2500) { rows.slice(k, k + 2500).forEach(f); await new Promise(r => setTimeout(r)); } };
    await slice(d.l, e => { const a = norm(e[1]); add('l', e[0], a, norm(e[2]) || a, cn[e[4]] || '', norm(e[3]), 0.3 + ({ h: 0.2, r: 0.05, s: 0.1, m: 0.1 }[e[5]] || 0) + 0.02 * pop(e[4]) + (cw[e[6]] || 0), e); });
    await slice(d.s, e => { const b = norm(e[2]); add('s', e[0], norm(e[1]) || b, b, '', '', 0.85 * Math.min(1, Math.log2(1 + e[4]) / Math.log2(41)) + ('hr'.includes(e[3]) ? 0.15 : e[3] === 's' ? 0.08 : 0) + (cw[e[5]] || 0), e); });
    IDX = X; idxUsed = Date.now();
  }).catch(e => { idxP = null; throw e; });
}
setInterval(() => { if (IDX && !$('#q').value && Date.now() - idxUsed > 180e3) IDX = idxP = null; }, 60e3);
function search(q) {
  const n = norm(q); if (!n) return [];
  idxUsed = Date.now();
  // the query as typed too, when it has an abbreviation ("Liverpool St" is also "Liverpool Street")
  const qs = [...new Set([n, norm(q, false)])].map(n => ({ n, words: n.slice(1).split(' '), sw: n.slice(1).split(' ').map(w => ' ' + w) }));
  const num = /\d$/.test(n);
  // q at the start of a word of s, not inside a longer number ("line 1" is not "line 10"); -1 if none
  const at = (s, q) => { let i = s.indexOf(q); while (i >= 0 && num && /\d/.test(s[i + q.length] || '')) i = s.indexOf(q, i + 1); return i; };
  const X = IDX, res = [];
  const match = (j, { n, words, sw }) => {
    const a = X.a[j], b = X.b[j], x = X.x[j], r = X.r[j], ia = at(a, n), ib = b === a ? ia : at(b, n);
    if (a === n || b === n || r === n) return 1;
    if (ia === 0 || ib === 0) return 0.8;
    if (ia > 0 || ib > 0 || at(x, n) >= 0) return 0.7;
    if (sw.length > 1 && sw.every(w => at(a, w) >= 0 || at(b, w) >= 0 || at(x, w) >= 0 || r === w)) return 0.5;
    if (words.every(w => a.includes(w) || b.includes(w) || x.includes(w))) return 0.35;
    return 0;
  };
  for (let j = 0; j < X.t.length; j++) {
    let m = match(j, qs[0]);
    if (qs[1] && m < 1) m = Math.max(m, match(j, qs[1]));
    if (!m || !tourist && (X.t[j] === 'l' ? TL.has(X.i[j]) : X.t[j] === 's' ? TS.has(X.i[j]) : X.t[j] === 'c' ? !cityLines(X.i[j]) : !(countryLines(X.i[j], false) + countryLines(X.i[j], true)))) continue;
    // a line named after its termini ("London Victoria – Epsom Downs") after the station; a line whose number is not
    // the one asked for ("U5" is not "U6")
    const r = X.r[j];
    if (X.t[j] === 'l' && m < 0.8) m *= 0.8;
    if (X.t[j] === 'l' && num && r && /\d/.test(r) && !qs[0].words.includes(r.slice(1))) m *= 0.6;
    res.push([m * (1 + 3 * X.w[j]), j]);
  }
  res.sort((p, q) => q[0] - p[0]);
  return res.slice(0, 50).map(([, j]) => ({ t: X.t[j], i: X.i[j], e: X.e[j] }));
}
function resultRow(e, dup) {
  if (e.t === 'n') return countryRow(e.i);
  if (e.t === 'c') return cityRow(e.i, true);
  const r = e.e;
  if (e.t === 'l') { const l = D.lines[e.i] || [r[5], r[2], r[1], r[3], '', r[4], [], [], 0, 0, 0, '', r[6]]; return lineRow(e.i, true, l, dup(l), false); }
  const s = D.stations[e.i], k = s ? s[4] : r[3], name = s ? stnName(s) : r[1] || r[2];
  const ls = s ? sortLines(allLinesAt(e.i)) : [];
  const city = ls.map(x => D.lines[x][5]).find(ci => ci >= 0);
  const sub = [alt(r[2], name), city != null ? cityName(city) : STN_KIND[k], countryName(r[5])].filter(Boolean).join(' · ');
  return `<button class="row" data-stn="${e.i}">${STN_DOT}<span class="t"><b>${esc(name)}</b><span>${esc(sub)}</span></span><span class="tx">${transferBadges(ls, 4)}</span></button>`;
}
async function renderResults(q) {
  const t = ++nav;
  if (!await ready(loadSearch(), t, 'Loading search…')) return;
  const res = search(q), egg = CLASSIC.test(q) ? `<button class="row" data-act="classic">${STN_DOT}<span class="t"><b>Classic mode</b><span>${classic ? 'Back to the usual map' : 'The world as a New York subway map'}</span></span></button>` : '';
  if (!res.length && !egg) { setBody(`<div class="note">No lines, stations, cities or countries match “${esc(q)}”.</div>`); return; }
  // one row per station complex, once its shard is loaded (St Pancras International and London St Pancras)
  const draw = () => {
    const seen = new Set(), rows = res.filter(e => { if (e.t !== 's' || !D.stations[e.i]) return true; const r = complexOf(e.i).rep; return !seen.has(r) && seen.add(r); });
    const dup = sameTitle(rows.filter(e => e.t === 'l').map(e => D.lines[e.i] || [0, e.e[2], e.e[1]]));
    setBody(egg + rows.map(e => resultRow(e, dup)).join(''));
  };
  draw();
  // colours and connections of the first results come with their shards (at most three new ones per search)
  const ks = [...new Set(res.slice(0, 20).map(e => e.t === 'l' ? shardOf(LR, e.i) : e.t === 's' ? shardOf(SR, e.i) : -1))].filter(k => k >= 0 && !loaded.has(k));
  const load = ks.filter(k => shardP[k]).concat(ks.filter(k => !shardP[k]).slice(0, 3));
  if (!load.length) return;
  try { await Promise.all(load.map(loadShard)); } catch (_) { return; }
  if (t === nav) draw();
}

// ---------------------------------------------------------------- map
let map;
function applyStyle() { map.setStyle(buildStyle(), { diff: true }); }
function lineBounds(id) {
  let a = null;
  for (const si of D.lines[id][6].concat(...D.lines[id][7])) {
    const s = D.stations[si]; if (!s) continue;
    a = a ? [Math.min(a[0], s[2]), Math.min(a[1], s[3]), Math.max(a[2], s[2]), Math.max(a[3], s[3])] : [s[2], s[3], s[2], s[3]];
  }
  return a;
}
function padding(card = false) {
  const mobile = innerWidth <= 640;
  if (card && handheld()) return { top: 60, bottom: 220, left: 30, right: mobile ? 30 : 70 };
  if (mobile) { const c = $('#panel').classList;
    return { top: 60, bottom: c.contains('hid') ? 50 : c.contains('min') ? 100 : Math.round(innerHeight * 0.52) + 20, left: 30, right: 30 }; }
  return { top: 60, bottom: 60, left: $('#panel').classList.contains('hid') ? 70 : Math.min(380, innerWidth * 0.45), right: 70 };
}
async function selectLine(id, { fit = true } = {}) {
  const t = ++nav;
  if (!await ready(needLine(id), t) || !D.lines[id]) return;
  showPin(null);
  sel = id; selStation = null; focus = null;
  applyStyle();
  if (fit) {
    const b = lineBounds(id);
    if (b) {
      if (b[2] - b[0] < 0.002 && b[3] - b[1] < 0.002) map.flyTo({ center: [b[0], b[1]], zoom: 14 });
      else map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: padding(true), maxZoom: 14.5, duration: 900 });
    }
  }
  renderLine(id);
}
function clearSelection() { showPin(null); if (sel != null || selStation != null || focus) { sel = null; selStation = null; focus = null; applyStyle(); } }
// A pin over the selected station with a panel for each operator, in the operator's colour. A logo of one colour is drawn white
// on that colour; one with a background of its own fills the panel; any other stands on white.
let pin = null, pinTok = 0;
const CAPTION = { 'wd:Q7733': 'Subway', 'wd:Q682894': '東京メトロ', 'wd:Q499071': 'JR東日本', 'wd:Q502125': 'JR西日本', 'wd:Q513679': 'JR東海', 'wd:Q498366': 'JR九州', 'wd:Q498930': 'JR北海道', 'wd:Q496531': 'JR四国' };
// whose panel a line goes under: {key, name, sign, colour}
function panelOf(l, i) {
  const [k] = l, cc = (D.countries[l[12]] || [''])[0], name = l[13] || logoName(l[14]), nm = logoName(l[14]) + ' ' + name;
  if (k === 'h' && cc === 'JP') return { key: 'shinkansen', name: 'Shinkansen', sign: signOf(i, l) };
  if (k === 's' && cc === 'DE' && /^S/.test(l[3])) return { key: 'S', name: 'S-Bahn', mark: 'S', c: '#008D4F' };
  if (k === 'm' && (cc === 'DE' || cc === 'AT') && /^U/.test(l[3])) return { key: 'U', name: 'U-Bahn', mark: 'U', c: '#0065AE' };
  if (cc === 'GB' && 'hrs'.includes(k) && LOGOS.gb && !/Transport for London|Eurostar|Overground|Elizabeth|MTR/.test(nm)) return { key: 'gb', name: 'National Rail' };
  if (cc === 'IN' && 'hrs'.includes(k) && LOGOS['wd:Q819425'] && !/Metro/.test(nm)) return { key: 'wd:Q819425', name: 'Indian Railways' };
  if (cc === 'FR' && k === 's' && /^[A-E]$/.test(l[3]) && /SNCF|RATP/.test(nm) && LOGOS['b:RER']) return { key: 'b:RER', name: 'RER' };
  if (cc === 'ES' && k === 's' && /Renfe/i.test(nm) && /^C/.test(l[3]) && LOGOS['b:Cercanías']) return { key: 'b:Cercanías', name: 'Cercanías' };
  if ('hrs'.includes(k) && /^\s*(DB |Deutsche Bahn)/.test(nm) && LOGOS['wd:Q9322']) return { key: 'wd:Q9322', name: 'Deutsche Bahn' };
  return { key: l[14] || '', name };
}
// the panels of a station, by their number of lines here, a metro's counting for more
function pinPanels(lines) {
  const m = new Map(), named = new Map(), rank = k => 'mlstfrh'.indexOf(k);
  for (const i of lines) {
    const l = D.lines[i], [k] = l, e = panelOf(l, i);
    const id = e.key || e.name; if (!id) continue;
    const pic = e.mark || e.sign ? '' : logoUrl(e.key) || '', at = m.get(id) || named.get(e.name) || (pic && named.get(pic)); if (at) { at.n++; at.r = Math.min(at.r, rank(k)); if (!at.ids.includes(id)) at.ids.push(id); at.key ||= e.key; continue; }
    const p = { ...e, ids: [id], k: l[12], city: e.mark ? l[5] : -1, n: 1, r: rank(k), c: e.c || l[4] || '' }; m.set(id, p); named.set(e.name, p); if (pic) named.set(pic, p);
  }
  const w = e => e.n + (e.r <= 1 ? 5 : 0);
  return [...m.values()].sort((a, b) => (b.key === 'shinkansen') - (a.key === 'shinkansen') || w(b) - w(a));
}
// a panel tapped: its whole network in full colour, the rest of the map faint, and its lines in the panel. ids as in pinPanels; an
// S-Bahn or U-Bahn is its city's
const opId = l => 'op:' + (l[14] || l[13]);          // (an operator's own lines, National Rail's or the Shinkansen's among them)
async function showNetwork(ids, k, city = -1, { fit = true, push = true } = {}) {
  const t = ++nav;
  if (!await ready(needCountry(k), t)) return;
  const mine = loadedLines(l => { if (l[12] !== k || city >= 0 && l[5] !== city) return false; const e = panelOf(l, -1); return ids.includes(e.key || e.name) || ids.includes(opId(l)); }).filter(lineOn);
  if (!mine.length) return;
  const own = new Set(mine), l0 = D.lines[mine[0]], e = ids.includes(opId(l0)) ? { key: l0[14] || '', name: l0[13] || logoName(l0[14]) } : panelOf(l0, mine[0]), all = new Map();      // its networks as the tiles know them, those that are its alone
  for (const i of loadedLines(l => l[12] === k)) { const n = netOf(D.lines[i]); if (n == null) continue; if (!all.has(n)) all.set(n, []); all.get(n).push(i); }
  const nets = new Set([...all].filter(([n, ls]) => ls.every(i => own.has(i) || !lineOn(i))).map(([n]) => n)), lines = mine.filter(i => !nets.has(netOf(D.lines[i])));
  showPin(null); sel = null; selStation = null;
  focus = { sets: manifest.netsets.flatMap((s, g) => s.some(n => nets.has(n)) ? [g] : []), lines };
  applyStyle();
  if (fit) { const b = netBounds(mine); if (b) map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: padding(true), maxZoom: 13, duration: 900 }); }
  const ls = sortLines(mine), km = ls.reduce((a, i) => a + (D.lines[i][9] || 0), 0), name = e.mark && city >= 0 ? `${cityName(city)} ${e.name}` : SHORT[e.name] || e.name;
  const head = e.sign ? signHTML(e.sign) : e.mark ? `<span class="badge" style="background:${e.c};color:#fff">${e.mark}</span>` : opMark(name, e.key, '', false);
  let h = (view.stack.length ? BACK : '') + `<div class="dhead">${head}<div><h2>${esc(name)}</h2><div class="meta">${esc([countryName(k), plural(ls.length, 'line'), km ? km.toLocaleString() + ' km of routes' : ''].filter(Boolean).join(' · '))}</div></div>${CLOSE}</div>`;
  for (const [ks, title] of [['h', 'High-speed rail'], ['r', 'Rail'], ['s', 'Suburban & commuter rail'], ['m', 'Metro'], ['l', 'Light rail'], ['t', 'Tram'], ['f', 'Funicular']]) {
    const g = ls.filter(i => D.lines[i][0] === ks); if (g.length) h += `<div class="sec">${title}${g.length > 12 ? ' · ' + g.length : ''}</div>` + lineRows(g, ks !== 'h' && ks !== 'r');
  }
  if (push) pushView(['net', ids, k, city]);
  setBody(h, 'card');
}
// the network (manifest.nets) of a line, by the same key as tools/make_tiles.py gives it
let netIdx = null;
function netOf(l) {
  if (!manifest.nets) return null;
  netIdx ||= new Map([...manifest.nets.map((n, i) => ['=' + n[0], i]), ...manifest.netkeys.map((k, i) => [k, i])]);
  const n = netIdx.get(l[14] || 'n:' + l[13] + '|' + D.countries[l[12]][0]), m = n == null && l[13] ? netIdx.get('=' + l[13]) : null;
  return n ?? (m != null && manifest.nets[m][2] === l[12] ? m : null);
}
// where most of a network is: without the few lines far from the others (a through train abroad)
function netBounds(ids) {
  const bs = ids.map(lineBounds).filter(Boolean); if (!bs.length) return null;
  const at = (q, j) => { const v = bs.map(b => b[j]).sort((a, b) => a - b); return v[Math.min(v.length - 1, Math.max(0, Math.round(q * (v.length - 1))))]; }, q = bs.length > 20 ? .02 : 0;
  return [at(q, 0), at(q, 1), at(1 - q, 2), at(1 - q, 3)];
}
// its name, short where a word of it is wider than a panel
const panelText = e => SHORT[e.name] || (/\p{L}{13}/u.test(e.name) ? netTag(Object.assign([], { 13: e.name, 14: e.key })) : e.name);
// what a panel says until its logo is there, or without one
const SHORT = { 'East Japan Railway Company': 'JR East', 'West Japan Railway Company': 'JR West', 'Central Japan Railway Company': 'JR Central', 'Kyushu Railway Company': 'JR Kyushu', 'Hokkaido Railway Company': 'JR Hokkaido', 'Shikoku Railway Company': 'JR Shikoku' };
const brands = {};
// {bg, src, ratio, full}: a logo ready for its panel, null if it can't be had
function brand(key) {
  return brands[key] ||= resolveLogo(key).then(u => {
    if (!u) return null;
    const own = LOGOS[key] && LOGOS[key].file, urls = own ? [own] : ((LOGOS[key] || {}).map || [u]).flatMap(x => x.includes('/120px-') ? [x.replace('/120px-', '/250px-'), x] : [x]);
    const get = (i, cors = true) => new Promise((res, rej) => {
      const im = new Image(); if (cors) im.crossOrigin = 'anonymous'; im.referrerPolicy = 'no-referrer'; im.onload = () => res(im); im.onerror = rej; im.src = urls[i] || u;
    });
    return urls.reduce((p, _, i) => p.catch(() => get(i)), Promise.reject()).then(panelArt, () => get(-1, false).then(im => ({ bg: '#FFFFFF', src: im.src, ratio: im.naturalWidth / im.naturalHeight || 1 })));
  }).catch(() => { delete brands[key]; return null; });
}
function panelArt(im) {
  const w = im.naturalWidth || 120, h = im.naturalHeight || 120, [c, x] = canvas(w, h); x.drawImage(im, 0, 0, w, h);
  const d = x.getImageData(0, 0, w, h), p = d.data, n = w * h, at = (X, Y) => { const i = (Y * w + X) * 4; return [p[i], p[i + 1], p[i + 2], p[i + 3]]; };
  const near = (a, b, t) => Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) + Math.abs(a[2] - b[2]) < t, hex = a => '#' + a.slice(0, 3).map(v => v.toString(16).padStart(2, '0')).join('');
  const out = (bg, o = {}) => ({ bg, src: c.toDataURL(), ratio: w / h, ...o });
  // opaque to the edge in one colour (rounded corners aside): that is the panel's
  const edge = [], e = 1 + Math.round(Math.min(w, h) * .03); for (let i = 0; i < 24; i++) { const a = .2 + .6 * i / 23, X = Math.round(a * (w - 1)), Y = Math.round(a * (h - 1)); edge.push(at(X, e), at(X, h - 1 - e), at(e, Y), at(w - 1 - e, Y)); }
  const solid = edge.filter(e => e[3] > 250);
  if (solid.length > edge.length * .9) { const q = solid[solid.length >> 1]; if (solid.filter(e => near(e, q, 40)).length > solid.length * .9) return out(hex(q), { full: true }); return out('#FFFFFF'); }
  // the colour most of it has
  const bins = new Map(); let m = 0;
  for (let i = 0; i < n; i++) { if (p[i * 4 + 3] < 200) continue; m++; const k = (p[i * 4] >> 4) << 8 | (p[i * 4 + 1] >> 4) << 4 | p[i * 4 + 2] >> 4, b = bins.get(k) || [0, 0, 0, 0]; b[0]++; b[1] += p[i * 4]; b[2] += p[i * 4 + 1]; b[3] += p[i * 4 + 2]; bins.set(k, b); }
  if (!m) return null;
  const top = [...bins.values()].sort((a, b) => b[0] - a[0])[0], main = [1, 2, 3].map(i => Math.round(top[i] / top[0]));
  let same = 0, pale = 0; for (let i = 0; i < n; i++) if (p[i * 4 + 3] >= 200) { const q = [p[i * 4], p[i * 4 + 1], p[i * 4 + 2]]; if (near(q, main, 75)) same++; if (Math.min(...q) > 225) pale++; }
  if (pale > .97 * m) return out('#3A3A3C');
  if (same > .93 * m && lum(hex(main)) < .5) {
    for (let i = 0; i < n; i++) p[i * 4] = p[i * 4 + 1] = p[i * 4 + 2] = 255;
    x.putImageData(d, 0, 0); return out(hex(main), { white: true });
  }
  return out('#FFFFFF');
}
function showPin(si, dot = null) {
  const t = ++pinTok; if (pin) { pin.remove(); pin = null; }
  if (si == null) return;
  const all = pinPanels(complexOf(si).members.flatMap(m => D.stations[m] ? D.stations[m][5] : []).filter(i => D.lines[i] && (lineOn(i) || TS.has(si))));
  if (!all.length) return;
  const el = document.createElement('div'); el.className = 'pin';
  const pic = (e, b) => {      // a panel with its logo; a line of small print says less than the name
    const r = Math.max(.5, b.ratio), hgt = Math.min(CAPTION[e.key] ? 34 : 46, r < 1.35 ? 46 / Math.max(1, 1 / r) : Math.min(40, 112 / r));
    return r > 12 && e.name.length > 7 ? [b.bg, `<b${b.white ? '' : ' style="color:#1C1C1E"'}>${esc(panelText(e))}</b>`]
      : [b.bg, `<img src="${esc(b.src)}" alt="${esc(e.name)}" style="width:${Math.round(hgt * r)}px;height:${Math.round(hgt)}px" referrerpolicy="no-referrer">${CAPTION[e.key] ? `<i>${CAPTION[e.key]}</i>` : ''}`];
  };
  const text = e => [lineless(e.c), `<b>${esc(panelText(e))}</b>`];
  // rows of up to four; the more there are, the more in a row
  const per = all.length <= 3 ? 0 : all.length === 4 ? innerWidth > 640 ? 0 : 2.7 : all.length <= 6 ? 3 : 4;
  el.innerHTML = `<div class="pins${per ? ' many' : ''}"${per ? ` style="--per:${per}"` : ''}>${all.map((e, i) => `<button class="pn${e.mark ? ' mk mk' + e.mark : e.sign ? '' : ' wait'}" data-pn="${i}" title="${esc(e.name)}" aria-label="${esc(e.name)}: show its network" style="--c:${esc(lineless(e.c))}">${e.sign ? `<img class="full" src="${esc(RailSigns.url(e.sign))}" alt="Shinkansen">` : e.mark ? `<b>${esc(e.mark)}</b>` : ''}</button>`).join('')}</div>`;
  el.addEventListener('click', ev => { ev.stopPropagation(); const b = ev.target.closest('[data-pn]'); if (b) { const e = all[+b.dataset.pn]; showNetwork(e.ids, e.k, e.city); } });
  const pns = el.querySelectorAll('.pn'), set = (i, [bg, h]) => { pns[i].classList.remove('wait'); pns[i].style.background = bg; pns[i].innerHTML = h; };
  const show = () => {
    if (t !== pinTok || pin) return;
    pin = new maplibregl.Marker({ element: el, anchor: 'bottom', offset: [0, -11] }).setLngLat(dot ? dot.at : [D.stations[si][2], D.stations[si][3]]).addTo(map);
    // on the station's dot, which the tiles put on its line
    const onDot = () => { if (t !== pinTok || !pin) return;
      const f = map.querySourceFeatures('rail', { sourceLayer: 'stn', filter: ['all', ['==', ['get', 'i'], si], dot ? ['==', ['get', 'ls'], dot.ls] : ['!', ['has', 'as']]] })[0]; if (f) pin.setLngLat(f.geometry.coordinates); };
    onDot(); map.once('idle', onDot);
    setTimeout(() => { if (t === pinTok) clearPin(el); }, 60);
  };
  // the pin waits a moment for its logos, so that it comes up whole; one still loading then is an empty panel, and only an
  // operator without a logo, or whose logo can't be had, goes by its name
  const got = all.map((e, i) => e.sign || e.mark ? null : !e.key || logoUrl(e.key) === '' ? set(i, text(e)) : brand(e.key).then(b => {
    if (t !== pinTok) return;
    set(i, b ? pic(e, b) : text(e));
    if (pin) { clearTimeout(el.moved); el.moved = setTimeout(() => { if (t === pinTok) clearPin(el); }, 120); }
  }));
  // a drawn sign (the Shinkansen's) goes on in its own colour where its panel is wider
  el.querySelectorAll('img.full').forEach(im => { im.onload = () => { const [, x] = canvas(20, 20); x.drawImage(im, 0, 0, 20, 20); const p = x.getImageData(2, 9, 1, 1).data; im.parentNode.style.background = `rgb(${p[0]},${p[1]},${p[2]})`; }; if (im.complete && im.naturalWidth) im.onload(); });
  const wait = got.filter(Boolean); if (!wait.length) return show();
  Promise.all(wait).then(show); setTimeout(show, 700);
}
// a pin under the panel, the buttons or the map's edge: the map moves over
function clearPin(el) {
  if (map.isMoving()) return map.once('moveend', () => { if (pin && pin.getElement() === el) clearPin(el); });
  const b = el.getBoundingClientRect(), q = $('#panel').getBoundingClientRect(), side = innerWidth > 640 && q.width && !$('#panel').classList.contains('hid') ? q.right + 12 : 12;
  const dx = b.left < side ? b.left - side : b.right > innerWidth - 64 ? b.right - innerWidth + 64 : 0, low = innerWidth <= 640 && q.width ? q.top - 70 : innerHeight - 70;
  const dy = b.top < 14 ? b.top - 14 : b.bottom > low ? b.bottom - low : 0;
  if (dx || dy) map.panBy([dx, dy], { duration: 350 });
}
const lineless = c => /^#[0-9a-f]{6}$/i.test(c) && lum(c) < .42 ? c : '#5A5A5F';
async function showStation(si, { fly = true, dot = null } = {}) {
  const t = ++nav;
  if (!await ready(needStations([si]), t)) return;
  const s = D.stations[si]; if (!s) return;
  sel = null; selStation = si; selDot = dot && dot.ls; focus = null; applyStyle(); showPin(si, dot);
  if (fly) {
    const z = Math.max(map.getZoom(), 'hrs'.includes(s[4]) ? 12.5 : 14);
    // centred in the part of the map the panel leaves free (flyTo's padding option would stay on the map)
    const pd = padding(true);
    map.flyTo({ center: [s[2], s[3]], zoom: z, offset: [(pd.left - pd.right) / 2, (pd.top - pd.bottom) / 2], duration: 800 });
  }
  renderStation(si);
  // tapped where the card now lies, or under the top edge: the map moves just enough for the dot and its pin
  if (!fly && phone()) {
    const q = map.project(dot ? dot.at : [s[2], s[3]]), lo = innerHeight - $('#panel').offsetHeight - 40, hi = 130, y = q.y > lo ? q.y - lo : q.y < hi ? q.y - hi : 0;
    if (y) map.panBy([0, y], { duration: 300 });
  }
}
function flyCity(ids, c) {
  let a = null;
  for (const id of ids) { const b = lineBounds(id); if (!b) continue; a = a ? [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])] : b; }
  if (a) map.fitBounds([[a[0], a[1]], [a[2], a[3]]], { padding: padding(), maxZoom: 13, duration: 900 });
  else if (c[2] != null) map.flyTo({ center: [c[2], c[3]], zoom: 10.5 });
}
// a country's view box; one wider than 60 degrees (overseas territories, stray stations) gives way, once the country
// is loaded, to the box around the middle 96% of its stations
function countryBox(k) {
  const b = D.countries[k][6];
  if (b[2] - b[0] <= 60 && b[3] - b[1] <= 40) return b;
  if (!countryShards(k).every(x => loaded.has(x))) return null;
  const xs = [], ys = [];
  D.stations.forEach(s => { if (s[8] === k && s[5].length) { xs.push(s[2]); ys.push(s[3]); } });
  if (xs.length < 2) return b;
  const q = (a, f) => a.sort((x, y) => x - y)[Math.round(f * (a.length - 1))];
  return [q(xs, 0.02), q(ys, 0.02), q(xs, 0.98), q(ys, 0.98)];
}
function fitCountry(k) { const b = countryBox(k); if (b) map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: padding(), maxZoom: 10, duration: 900 }); return !!b; }
const WORLD = [[-165, -50], [175, 70]];
// the whole world; a phone can't fit it, so there it shows the visitor's part of it (longitude from the time zone)
function fitWorld(opts) {
  if (innerWidth > 640) map.fitBounds(WORLD, { padding: padding(), ...opts });
  else map.easeTo({ center: [Math.max(-150, Math.min(150, -new Date().getTimezoneOffset() / 4)), 30], zoom: 1, ...opts });
}
// the location button: jumps to where the visitor is and marks it, with a circle as wide as the fix is uncertain. The mark
// follows while the page stays open; the position never leaves the browser
let ME = { type: 'FeatureCollection', features: [] }, mePos = null, meWatch = null, toastT = 0;
function toast(t) { const el = $('#toast'); el.textContent = t; el.classList.add('show'); clearTimeout(toastT); toastT = setTimeout(() => el.classList.remove('show'), 5000); }
function setMe(p) {
  mePos = p;
  const { longitude: x, latitude: y, accuracy: r } = p.coords, ring = [];
  for (let i = 0; i <= 64; i++) { const a = i / 32 * Math.PI; ring.push([x + r * Math.cos(a) / (111320 * Math.cos(y * Math.PI / 180)), y + r * Math.sin(a) / 110540]); }
  ME = { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [ring] } }, { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [x, y] } }] };
  const src = map.getSource('me'); if (src) src.setData(ME);
}
function goToMe() {
  const { longitude, latitude, accuracy } = mePos.coords;
  const fit = Math.log2(Math.min(innerWidth, innerHeight) * 156543 * Math.cos(latitude * Math.PI / 180) / (accuracy * 4 || 1));     // a vague fix: its whole circle
  map.jumpTo({ center: [longitude, latitude], zoom: Math.min(Math.max(map.getZoom(), 14), Math.max(4, fit)) });
}
function locate() {
  if (!navigator.geolocation) return toast('This browser cannot tell where you are.');
  const b = $('#locate');
  if (mePos && Date.now() - mePos.timestamp < 60000) return goToMe();
  b.classList.add('busy');
  navigator.geolocation.getCurrentPosition(p => {
    b.classList.remove('busy'); setMe(p); goToMe();
    if (meWatch == null) meWatch = navigator.geolocation.watchPosition(setMe, () => {}, { enableHighAccuracy: true, maximumAge: 10000 });
  }, e => {
    b.classList.remove('busy');
    toast(e.code === 1 ? 'Location is turned off for this site. Allow it in your browser\u2019s settings, then try again.' : 'Your location could not be found. Please try again.');
  }, { enableHighAccuracy: true, timeout: 12000, maximumAge: 30000 });
}
// route bullets under a station's label: blank until the station's lines are loaded, then redrawn
const bulletWait = new Set(); let bulletT = 0;
function bulletRow(id) {
  const si = +id.slice(3);
  if (placeReady.has(si)) return makeBulletRow(si, id[1] === 'n');
  bulletWait.add(id); clearTimeout(bulletT); bulletT = setTimeout(drawBullets, 40);
  return img(canvas(1, 1)[0]);
}
RailSigns.onPicture(() => { redrawSigns('bs|'); redrawSigns('bn|'); });
async function drawBullets() {
  const ids = [...bulletWait]; bulletWait.clear();
  try { await needStations([...new Set(ids.map(x => +x.slice(3)))]); } catch (_) { return; }
  for (const id of ids) { if (map.hasImage(id)) map.removeImage(id); map.addImage(id, makeBulletRow(+id.slice(3), id[1] === 'n'), { pixelRatio: DPR }); }
}

function closeView() { clearSelection(); view.stack = []; $('#q').value = ''; $('#qclear').classList.remove('show'); renderHome(); }
// panel clicks
$('#panel').addEventListener('click', e => {
  const b = e.target.closest('[data-line],[data-stn],[data-city],[data-country],[data-act],[data-lab],[data-net],[data-only],[data-mode],[data-op]');
  if (!b) return;
  if (b.dataset.op) { const l = D.lines[+b.dataset.op]; return showNetwork([opId(l)], l[12]); }
  if (b.dataset.act === 'back') return goBack();
  if (b.dataset.act === 'close') return closeView();
  if (b.dataset.lab) { labelMode = b.dataset.lab; try { localStorage.setItem('ra-lab', labelMode); } catch (_) {} applyStyle(); renderHome(); return; }
  if (b.dataset.mode) return setMode(b);
  if (b.dataset.act === 'classic') { $('#q').value = ''; $('#qclear').classList.remove('show'); return setClassic(!classic).then(renderHome); }
  if (b.dataset.act === 'nets') return renderNets();
  if (b.dataset.act === 'about') return renderAbout();
  if (b.dataset.act === 'netall') { netOff.clear(); return netsChanged(); }
  if (b.dataset.act === 'netnone') { for (const i of norm(netQ) ? netIds : manifest.nets.keys()) netOff.add(i); return netsChanged(); }      // (not only those in view: zooming out shows no others)
  if (b.dataset.net != null) { const i = +b.dataset.net; if (!netOff.delete(i)) netOff.add(i); return netsChanged(); }
  if (b.dataset.only != null) { manifest.nets.forEach((_, i) => netOff.add(i)); netOff.delete(+b.dataset.only); return netsChanged(); }
  if (b.dataset.line != null) return selectLine(+b.dataset.line);
  if (b.dataset.stn != null) return showStation(+b.dataset.stn);
  if (b.dataset.city != null) { clearSelection(); return renderCity(+b.dataset.city, true, true); }
  if (b.dataset.country != null) { clearSelection(); return renderCountry(+b.dataset.country, true, true); }
});
$('#panel').addEventListener('keydown', e => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('li[data-stn]')) { e.preventDefault(); showStation(+e.target.dataset.stn); }
});
// kinds of rail on and off
function setMode(b) {
  const k = b.dataset.mode; vis[k] = !vis[k];
  b.setAttribute('aria-checked', vis[k]);
  if (k === 'v') {
    tourist = vis.v; try { localStorage.setItem('ra-tour', tourist ? 'on' : 'off'); } catch (_) {}
    CITY_DOTS = cityDots();
    renderHome();                                                                           // its counts
    const f = body.querySelector('[data-mode="v"]'); if (f) f.focus({ preventScroll: true });
  }
  dropSigns(); applyStyle();
}
// search
let qt = null;
$('#q').addEventListener('focus', () => { $('#panel').classList.remove('min'); if (IX) loadSearch().catch(() => {}); });
$('#body').addEventListener('input', e => { if (e.target.id === 'nq') { netQ = e.target.value; updateNets(); } });
$('#q').addEventListener('input', e => {
  const v = e.target.value; $('#qclear').classList.toggle('show', !!v);
  clearTimeout(qt);
  qt = setTimeout(() => { if (!v.trim()) return renderHome(); if (view.stack.length) { view.stack = []; setURL(); } renderResults(v); }, 120);
});
$('#q').addEventListener('keydown', e => { if (e.key === 'Enter') { const f = body.querySelector('.row'); if (f) f.click(); } if (e.key === 'Escape') { e.target.value = ''; $('#qclear').classList.remove('show'); renderHome(); } });
$('#qclear').addEventListener('click', () => { $('#q').value = ''; $('#qclear').classList.remove('show'); renderHome(); $('#q').focus(); });
// the mobile sheet: full (half the screen), tall (nearly all of it, phones), card (the head of a line or station), min (search)
// or hidden (the round menu button brings it back). The grip toggles; the chevron hides it. On a phone the sheet follows
// the finger, from its head or (at the top of its list) anywhere on it, and settles at the height it was thrown towards.
const sheetState = () => { const c = $('#panel').classList; return ['hid', 'card', 'min', 'tall'].find(x => c.contains(x)) || 'full'; };
const still = matchMedia('(prefers-reduced-motion: reduce)');
let sheetMove = null;
function sheet(st, from = null) {
  const pn = $('#panel'), was = sheetState(), h0 = from ? from.h : was === 'hid' ? 0 : pn.offsetHeight, off = from ? from.off : 0;
  const put = x => { for (const c of ['min', 'hid', 'card', 'tall']) pn.classList.toggle(c, x === c); $('#phide').setAttribute('aria-expanded', String(st !== 'hid')); };
  if (was === st && !from) return put(st);
  if (sheetMove) { sheetMove.onfinish = null; sheetMove.cancel(); sheetMove = null; } pn.classList.remove('going');
  const go = (a, b) => { sheetMove = pn.animate([a, b], { duration: 240, easing: 'cubic-bezier(.2,.8,.2,1)' }); return sheetMove; };
  const slide = phone() && !still.matches && pn.animate;
  if (!slide) return put(st);
  if (st === 'hid') { const m = go({ transform: `translateY(${off}px)` }, { transform: 'translateY(100%)' }); pn.classList.add('going'); m.onfinish = () => { sheetMove = null; pn.classList.remove('going'); }; return put('hid'); }
  put(st); const h1 = pn.offsetHeight;
  if (Math.abs(h1 - h0) > 3 || off) go({ height: h0 + 'px', maxHeight: 'none', transform: `translateY(${off}px)` }, { height: h1 + 'px', maxHeight: 'none', transform: 'none' }).onfinish = () => { sheetMove = null; };
}
const small = () => ['line', 'stn', 'net'].includes((view.stack[view.stack.length - 1] || [])[0]) ? 'card' : 'min';
const lower = st => { if (st === 'card' && small() === 'card' && view.stack.length) closeView(); else { peek = false; sheet('hid'); } };
$('#grip').addEventListener('click', () => sheet(['full', 'tall'].includes(sheetState()) ? small() : 'full'));
$('#body').addEventListener('click', e => { if (sheetState() === 'card' && !e.target.closest('button,a')) sheet('full'); });
$('#phide').addEventListener('click', () => { peek = false; sheet('hid'); });
$('#pshow').addEventListener('click', () => { peek = false; sheet('full'); });
{
  const pn = $('#panel'); let d = null;      // the drag: where it began, the sheet's height then, the heights it can settle at
  const heights = st => {                    // (measured with the sheet as it would be)
    const c = pn.className, h = {}, css = pn.style.cssText; pn.style.cssText = '';
    for (const x of [small(), 'full', 'tall']) { pn.className = x === 'full' ? '' : x; h[x] = pn.offsetHeight; }
    pn.className = c; pn.style.cssText = css;
    if (h.tall < h.full + 40) delete h.tall;
    return h;
  };
  pn.addEventListener('touchstart', e => {
    d = null; const st = sheetState(), t = e.touches[0];
    if (e.touches.length !== 1 || st === 'hid' || e.target.closest('input[type=range]')) return;
    const list = e.target.closest('#body') && (st === 'full' || st === 'tall');
    d = { st, x: t.clientX, y: t.clientY, list, h: pn.offsetHeight, on: false, last: [[e.timeStamp, t.clientY]] };
  }, { passive: true });
  pn.addEventListener('touchmove', e => {
    if (!d) return;
    if (e.touches.length !== 1) { if (d.on) finish(0); d = null; return; }
    const t = e.touches[0], dy = t.clientY - d.y;
    if (!d.on) {
      if (d.list && dy > 0 && body.scrollTop <= 0 && e.cancelable) e.preventDefault();          // (not the list's own bounce)
      if (Math.abs(dy) < 7 && Math.abs(t.clientX - d.x) < 7) return;
      // sideways, or a list with more above or below it: that is its own scrolling
      if (Math.abs(t.clientX - d.x) > Math.abs(dy) || d.list && (dy < 0 || body.scrollTop > 0)) { d = null; return; }
      d.on = true; if (document.activeElement && document.activeElement.id === 'q') document.activeElement.blur();
      if (phone()) {
        if (sheetMove) { sheetMove.onfinish = null; sheetMove.cancel(); sheetMove = null; }
        d.at = heights(d.st); if (d.st !== 'full' && d.st !== 'tall' && dy < 0) pn.className = ''; d.y = t.clientY - Math.sign(dy);
      }
    }
    if (e.cancelable) e.preventDefault();
    d.last.push([e.timeStamp, t.clientY]); if (d.last.length > 6) d.last.shift();
    if (!phone()) return;
    const top = d.at.tall || d.at.full, lo = d.at[small()], want = d.h - (t.clientY - d.y), h = want > top ? top + (want - top) * .2 : Math.max(want, lo);
    d.now = { h, off: Math.max(0, lo - want) };
    pn.style.cssText = `height:${h}px;max-height:none;transition:none;transform:translateY(${d.now.off}px)`;
  }, { passive: false });
  const finish = v => {                      // v: how fast the finger left, px a second (down is more)
    const { st, at, now } = d;
    if (!at) {                               // a card or panel that stays in place (tablets, unfolded phones): up opens, down closes
      const dy = d.last[d.last.length - 1][1] - d.y; if (Math.abs(dy) < 40) return;
      return dy < 0 ? sheet('full') : st === 'full' ? sheet(small()) : lower(st);
    }
    if (!now) return;
    const end = now.h - now.off - v * .25, lo = small(), stops = Object.entries(at).concat([['hid', 0]]);
    let to = stops.reduce((a, b) => Math.abs(b[1] - end) < Math.abs(a[1] - end) ? b : a)[0];
    if (Math.abs(v) > 250) {                 // a flick: at least one height on, however short
      const on = stops.filter(x => v < 0 ? x[1] > now.h - now.off + 1 : x[1] < now.h - now.off - 1).sort((a, b) => v < 0 ? a[1] - b[1] : b[1] - a[1])[0];
      if (on && (v < 0 ? at[to] || 0 : -(at[to] || 0)) < (v < 0 ? on[1] : -on[1])) to = on[0];
    }
    if (to === 'hid' && (st === 'full' || st === 'tall') && now.off < at[lo] * .5) to = lo;       // (one throw down puts it small, not away)
    pn.style.cssText = '';
    if (to === 'hid' && lo === 'card') { sheet('hid', now); closeView(); peek = false; } else { if (to === 'hid') peek = false; sheet(to, now); }
  };
  const end = e => {
    if (d && d.on) { const a = d.last[0], b = d.last[d.last.length - 1], dt = e.timeStamp - a[0]; finish(e.type === 'touchend' && dt > 0 && e.timeStamp - b[0] < 90 ? (b[1] - a[1]) / dt * 1000 : 0); }
    d = null;
  };
  pn.addEventListener('touchend', end, { passive: true }); pn.addEventListener('touchcancel', end, { passive: true });
}
$('#zin').addEventListener('click', () => map.zoomIn());
$('#zout').addEventListener('click', () => map.zoomOut());
$('#compass').addEventListener('click', () => map.easeTo({ bearing: 0, pitch: 0 }));
$('#locate').addEventListener('click', locate);
$('#nethid').addEventListener('click', () => { netOff.clear(); netsChanged(); });

// ---------------------------------------------------------------- Classic mode
// an easter egg: searching "classic" offers it, the menu leaves it again
const CLASSIC = /^\s*(classic( mode| map)?|(new york|nyc)? ?subway map|vignelli)\s*$/i;
const loadTag = (tag, attrs) => new Promise((res, rej) => document.head.append(Object.assign(document.createElement(tag), attrs, { onload: res, onerror: rej })));
async function setClassic(on) {
  if (on && !window.RailClassic) {
    try { await Promise.all([loadTag('link', { rel: 'stylesheet', href: 'classic.css?v=7815b30642' }), loadTag('script', { src: 'classic.js?v=773f63c241' })]); } catch (_) { return toast('Classic mode did not load'); }
  }
  classic = on ? window.RailClassic({ map, D, need, makeDot, lift, state: () => ({ sel, dark: isDark(), lineOn }) }) : null;
  document.documentElement.classList.toggle('classic', on);
  try { on ? localStorage.setItem('ra-classic', '1') : localStorage.removeItem('ra-classic'); } catch (_) {}
  for (const id of map.listImages()) if (/^bs?\|/.test(id)) map.removeImage(id);      // (bullets: round in Classic mode)
  P = palette(); applyStyle(); addIcons(map, true);
}

// ---------------------------------------------------------------- just opened
// data/news.json {from, until, items: [[line id, title, place, what, colour, badge, [operator, logo key] of an intercity line]]}: written when an update adds lines or
// stations that have just opened (tools/news.py); the card shows for that day only, and not again once closed
async function showNews() {
  const n = await fetchJSON('data/news.json?d=' + new Date().toISOString().slice(0, 10)), now = Date.now(), el = $('#news');
  let seen = ''; try { seen = localStorage.getItem('ra-news'); } catch (_) {}
  if (!(now >= Date.parse(n.from) && now < Date.parse(n.until)) || seen === n.from || !n.items.length) return;
  el.innerHTML = `<div class="nh"><b>Just opened</b><button class="ibtn" data-x aria-label="Close">${CLOSE.replace(/^<button[^>]*>|<\/button>$/g, '')}</button></div><div class="nl">` +
    n.items.map(([id, title, place, what, c, t, op]) => `<button class="row" data-line="${+id}">${op ? markOf(tile(op[1], netTag(Object.assign([], { 13: op[0], 14: op[1] })), false), esc(c)) : markOf(`<span class="badge" style="background:${esc(c)};color:${textOn(c)}">${esc(t)}</span>`)}<span class="t"><b>${esc(title)}</b><span>${esc([place, what].filter(Boolean).join(' · '))}</span></span></button>`).join('') + `</div>`;
  el.hidden = false;
  el.addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.x != null) { el.hidden = true; try { localStorage.setItem('ra-news', n.from); } catch (_) {} return; }
    if (handheld()) el.hidden = true;
    selectLine(+b.dataset.line);
  });
}

// ---------------------------------------------------------------- boot
const cityDots = () => ({ type: 'FeatureCollection', features: D.cities.flatMap((c, i) => { const n = cityLines(i);
  return n > 0 ? [{ type: 'Feature', geometry: { type: 'Point', coordinates: [c[2], c[3]] }, properties: { ci: i, n } }] : []; }) });
async function boot() {
  let offKeys = new Set();
  try { localStorage.removeItem('ra-nets');       // (from when nothing on the map said that networks were hidden)
  const lm = localStorage.getItem('ra-lab'); if (['en', 'both', 'local'].includes(lm)) labelMode = lm; vis.v = tourist = localStorage.getItem('ra-tour') !== 'off'; offKeys = new Set(JSON.parse(localStorage.getItem('ra-off') || '[]')); } catch (_) {}
  const [[t, v], lg] = await Promise.all([tables(), fetchJSON('data/logos.json').catch(() => ({}))]);
  const m = manifest = JSON.parse(t[0]); IX = JSON.parse(t[1]); LOGOS = lg; dataV = v; freshAt = Date.now();
  if (offKeys.size && m.netkeys) { m.netkeys.forEach((k, i) => { if (offKeys.has(k)) netOff.add(i); }); setNets(); }
  D.cities = IX.cities; D.countries = IX.countries;
  for (const c of D.countries) c[2] ||= nativeCountry(c[0]);
  IX.shards.forEach(([, l0, nl, s0, ns], k) => { if (nl) LR.push([l0, l0 + nl, k]); if (ns) SR.push([s0, s0 + ns, k]); });
  LR.sort((a, b) => a[0] - b[0]); SR.sort((a, b) => a[0] - b[0]);
  for (const [i, ...t] of (IX.tourist || {}).lines || []) TL.set(i, t);
  for (const i of (IX.tourist || {}).stations || []) TS.add(i);
  CITY_DOTS = cityDots();
  renderHome();
  if (handheld()) sheet('hid');
  showNews().catch(() => {});
  const link = location.hash;
  map = window.__map = new maplibregl.Map({
    container: 'map', style: buildStyle(), bounds: WORLD, fitBoundsOptions: { padding: padding() },
    minZoom: 0.5, maxZoom: 19, maxPitch: 60, attributionControl: false, hash: 'view', bearingSnap: 12,
    touchPitch: !phone(),                // (two fingers moving up a phone's screen are a zoom that slipped: the map stays flat)
    localIdeographFontFamily: '"PingFang SC","PingFang TC","Hiragino Sans GB","Noto Sans CJK SC","Source Han Sans SC","Microsoft YaHei",' +
      '"Hiragino Sans","Hiragino Kaku Gothic ProN","Yu Gothic","Meiryo","Noto Sans CJK JP","Apple SD Gothic Neo","Malgun Gothic","Noto Sans CJK KR",sans-serif',
    fadeDuration: 150,
  });
  if (innerWidth <= 640 && !/[#&]view=/.test(location.hash)) fitWorld({ duration: 0 });
  if (!history.state) history.replaceState({ ra: [], d: 0 }, '');
  map.once('load', () => openLink(link));
  // moving the map by hand puts an open sheet down to its head, out of the way
  map.on('dragstart', e => { if (phone() && e.originalEvent && ['full', 'tall'].includes(sheetState())) { document.activeElement && document.activeElement.id === 'q' && document.activeElement.blur(); sheet(small()); } });
  map.on('idle', () => { if (classic) classic.draw(); if (netsAt !== netsView()) updateNets(); });     // the Networks view lists what is on the map
  map.on('styleimagemissing', e => {
    const id = e.id;
    if (id.startsWith('b|')) {
      const [, k, g, col, ref] = id.split('|'), net = manifest.nets && manifest.netsets[g] ? manifest.nets[manifest.netsets[g][0]] : ['', '', -1];
      if (!map.hasImage(id)) map.addImage(id, makeBadge(RailSigns.of({ cc: (D.countries[net[2]] || [''])[0], net: net[0] + ' ' + logoName(net[1]), k, ref: latinRef(ref), col }, !!classic)), { pixelRatio: DPR });
    } else if (id.startsWith('bm|')) {
      const [, k, g, list] = id.split('|'), net = manifest.nets && manifest.netsets[g] ? manifest.nets[manifest.netsets[g][0]] : ['', '', -1];
      if (!map.hasImage(id)) map.addImage(id, makeBadges(k, net, list), { pixelRatio: DPR });
    } else if (id.startsWith('cap|')) {
      const [, t, lo, hi, col] = id.split('|'), pal = t === 'D' ? PAL.dark : PAL.light;
      if (!map.hasImage(id)) map.addImage(id, makeCapsule(+lo, +hi, dotRing(col, pal), pal.stnFill), { pixelRatio: DPR });
    } else if (/^b[sn]\|/.test(id)) {
      if (!map.hasImage(id)) map.addImage(id, bulletRow(id), { pixelRatio: DPR });
    } else if (id.startsWith('sh|')) {
      const [, t, kind, ref] = id.split('|');
      if (!map.hasImage(id)) map.addImage(id, makeShield(t === 'D', kind, ref || ''), { pixelRatio: DPR });
    } else if (id.startsWith('ds|')) {
      const [, t, col] = id.split('|'), pal = t === 'D' ? PAL.dark : PAL.light;
      if (!map.hasImage(id)) map.addImage(id, makeDot(dotRing(col, pal), 2.8, 1.5, pal.stnFill), { pixelRatio: DPR });
    } else if (id.startsWith('sd|')) {
      const [, t, col] = id.split('|'), pal = t === 'D' ? PAL.dark : PAL.light;
      if (!map.hasImage(id)) map.addImage(id, makeDot(dotRing(col, pal), 5, 2.1, pal.stnFill), { pixelRatio: DPR });
    } else if (id.startsWith('cl-')) {
      if (!map.hasImage(id) && classic) map.addImage(id, classic.icon(id), { pixelRatio: DPR });
    } else if (id.startsWith('hubm|')) {
      const t = id.slice(5), pal = t === 'D' ? PAL.dark : PAL.light;
      if (!map.hasImage(id)) map.addImage(id, makeDot(pal.stnStroke, 6.2, 2.3, pal.stnFill), { pixelRatio: DPR });
    } else if (id.startsWith('pc|')) {
      if (!map.hasImage(id)) map.addImage(id, makePoiDot((POI_COLORS[id.slice(3)] || POI_COLORS.other)[0]), { pixelRatio: DPR });
    } else if (STATIC_ICONS.has(id)) addIcons(map);
  });
  map.on('load', () => { addIcons(map); try { if (localStorage.getItem('ra-classic')) setClassic(true).then(() => { if (!sel && selStation == null && !$('#q').value) renderHome(); }); } catch (_) {} $('#loading').classList.add('done'); });
  setTimeout(() => $('#loading').classList.add('done'), 15000);   // the rail map, even if the base map does not load
  map.on('rotate', () => { $('#compass svg').style.transform = `rotate(${-map.getBearing()}deg)`; });
  const railLayers = ['u-m', 'u-s', 'u-l', 'u-t', 'u-f', 'rail-h', 'rail-r', 'sel-line'];
  const stnLayers = ['stn-u', 'stn-u1', 'stn-rail', 'sel-stn'];
  const hitBox = (p, r) => [[p.x - r, p.y - r], [p.x + r, p.y + r]];
  const layers = l => l.filter(x => map.getLayer(x));
  // Lines on one track are drawn side by side from the same middle line (o: how far beside it, in strands; pair: high-speed and
  // other trains). A click on one of them means the track: the strands whose middle line passes the click as far off as the
  // one that was hit, the same way
  const beside = f => f.properties.w != null || f.properties.pair != null;
  const passing = (f, p) => {
    let best = [1e9, 0]; const g = f.geometry;
    for (const c of g.type === 'LineString' ? [g.coordinates] : g.coordinates) {
      let a = map.project(c[0]);
      for (let i = 1; i < c.length; i++) {
        const b = map.project(c[i]), x = b.x - a.x, y = b.y - a.y, n = x * x + y * y, t = n ? Math.max(0, Math.min(1, ((p.x - a.x) * x + (p.y - a.y) * y) / n)) : 0;
        const d = Math.hypot(a.x + t * x - p.x, a.y + t * y - p.y); if (n && d < best[0]) best = [d, Math.atan2(y, x)];
        a = b;
      }
    }
    return best;
  };
  const ribbonAt = (p, hit) => {
    const at = hit.filter(beside).map(f => passing(f, p)), R = Math.max(...at.map(x => x[0])) + 4;
    return map.queryRenderedFeatures(hitBox(p, Math.max(R, 30)), { layers: layers(railLayers) }).filter(beside).filter(f => {
      const [d, w] = passing(f, p); return at.some(([d0, w0]) => Math.abs(d - d0) < 2.5 && Math.abs(Math.sin(w - w0)) < 0.35); });
  };
  map.on('mousemove', e => {
    const f = map.queryRenderedFeatures(hitBox(e.point, 5), { layers: layers([...stnLayers, ...railLayers, 'city-dot']) });
    map.getCanvasContainer().classList.toggle('pointer', f.some(x => x.properties.l !== -1));   // not the overview's lines (l -1)
  });
  map.on('click', e => {
    const dot = map.queryRenderedFeatures(hitBox(e.point, 6), { layers: layers(['city-dot']) });
    if (dot.length) {
      const d = f => { const q = map.project(f.geometry.coordinates); return (q.x - e.point.x) ** 2 + (q.y - e.point.y) ** 2; };
      clearSelection(); view.stack = [];
      return renderCity(dot.sort((a, b) => d(a) - d(b))[0].properties.ci, true, true);
    }
    // a station only when the click is on its drawn dot (else the line under it): stations whose dot is drawn (stn-rail
    // keeps the others' dots transparent: see icon-opacity), within the dot's radius on screen, a few px more for a finger
    const z = map.getZoom(), minRk = z < 5 ? 99 : z < 6 ? 10 : z < 7 ? 8 : 0;
    const lerp = (stops) => { if (z <= stops[0]) return stops[1]; for (let i = 2; i < stops.length; i += 2) if (z <= stops[i]) {
      const t = (z - stops[i - 2]) / (stops[i] - stops[i - 2]); return stops[i - 1] + t * (stops[i + 1] - stops[i - 1]); } return stops[stops.length - 1]; };
    const radius = f => {        // the dot's outer radius in CSS px, as the style draws it
      const p = f.properties, me = p.i === selStation ? 1.3 : 1;
      if (f.layer.id === 'sel-stn') return lerp([5, 2.5, 10, 4, 14, 6.5, 17, 8]) + lerp([5, 1.4, 12, 2.2, 17, 3]);
      if (f.layer.id === 'stn-rail') {
        const size = lerp([4, 0.6, 8, 0.85, 11, 0.8, 14, 1]) * me;
        if (z >= 11 || p.i === selStation) return 8 * size;
        return size * ((p.rk >= 10 || p.x > 2) ? 6.2 : p.k === 'h' ? 4.9 : 4.3);              // hub / high-speed / other dot
      }
      const transfer = f.layer.id === 'stn-u';
      return (transfer ? 8.5 : 7.1) * lerp(transfer ? [11, 0.42, 14, 0.85, 17, 1.3] : [11, 0.38, 14, 0.78, 17, 1.15]) * me;
    };
    const touch = e.originalEvent && (e.originalEvent.pointerType === 'touch' || (e.originalEvent.sourceCapabilities || {}).firesTouchEvents);
    const slack = touch ? 6 : 1.5;
    const dist = f => { const q = map.project(f.geometry.coordinates); return Math.hypot(q.x - e.point.x, q.y - e.point.y); };
    const st = map.queryRenderedFeatures(hitBox(e.point, 16), { layers: layers(stnLayers) })
      .filter(f => f.layer.id !== 'stn-rail' || sel != null || z >= 9 || f.properties.rep === 1 && f.properties.rk >= minRk)
      .filter(f => dist(f) <= radius(f) + slack);
    if (st.length) {
      st.sort((a, b) => dist(a) - dist(b) || (b.properties.x || 0) - (a.properties.x || 0));
      const p = st[0].properties;      // (as: a dot of its own on a line that passes further off)
      return showStation(p.i, { fly: false, dot: p.as ? { ls: p.ls, at: st[0].geometry.coordinates } : null });
    }
    // the line under the finger, else the nearest one
    let fs = []; for (const r of [1, 3, 6, touch ? 11 : 6]) if (!fs.length) fs = map.queryRenderedFeatures(hitBox(e.point, r), { layers: layers(railLayers) });
    if (fs.some(beside)) fs = fs.concat(ribbonAt(e.point, fs));
    const ids = new Set();
    for (const f of fs) {
      const ls = String(f.properties.ls || '').split('|').filter(Boolean).map(Number);
      for (const x of ls) ids.add(x);
      if (!ls.length && f.properties.l >= 0) ids.add(f.properties.l);
    }
    let arr = [...ids].filter(i => i >= 0 && i < IX.nLines && (lineOn(i) || i === sel));
    if (sel != null && arr.includes(sel) && arr.length > 1) arr = arr.filter(i => i !== sel).concat([sel]);
    if (!arr.length) { if (sel != null || selStation != null) { clearSelection(); view.stack = []; $('#q').value = ''; $('#qclear').classList.remove('show'); renderHome(); } return; }
    view.stack = [];
    if (arr.length === 1) selectLine(arr[0], { fit: false });
    else renderChooser(arr);
  });
  // theme changes
  const reTheme = () => { const want = palette(); if (want !== P) { P = want; applyStyle(); addIcons(map, true); } };
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', reTheme);
  new MutationObserver(reTheme).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
}
boot().catch(err => {
  $('#loading div').innerHTML = `<span>The map data did not load (${esc(err.message)}). Reload the page to try again.</span>`;
});
})();
