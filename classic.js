// Classic mode, an easter egg (search "classic"): the map drawn like a New York subway map. app.js loads this file the first
// time it is switched on. White land, flat water, heavy lines; from z11 every metro, light rail and suburban line on a track
// is a band of its own, side by side, with a black dot on the band at each stop that line makes.
// RailClassic({map, D, need, makeDot, state}) -> {PAL, style(style), icon(id), draw(), off()}
window.RailClassic = ({ map, D, need, makeDot, state }) => {
  const PAL = {
    light: { land:'#FFFFFF', urban:'#FFFFFF', water:'#BFE0F0', waterLine:'#BFE0F0', park:'#CBE5B9', reserve:'#E4F1DA', airport:'#E8E8E8', uni:'#FFFFFF',
             road:'#E4E4E4', roadCase:'#E4E4E4', motor:'#DDDDDD', motorCase:'#DDDDDD', roadLow:'#ECECEC', bnd:'#9A9A9A', bnd4:'#D2D2D2', bndGlow:'#FFFFFF',
             hsr:'#0039A6', rail:'#FF6319', tour:'#996633', track:'#BDBDBD', hsrText:'#0039A6', railText:'#C23F00', casing:'#FFFFFF', label:'#000000', label2:'#6B6B6B', halo:'#FFFFFF',
             city:'#000000', town:'#7A7A7A', building:'#F0F0F0', buildingEdge:'#E6E6E6', wood:'#DDEED1', sand:'#FFFFFF', ice:'#FFFFFF', road2:'#EEEEEE', path:'#EEEEEE', poi:'#7A7A80', waterLabel:'#3E86A8', stnFill:'#FFFFFF', stnStroke:'#000000', sel:'#0039A6', dimOp:0.16 },
    dark: { land:'#161616', urban:'#161616', water:'#000000', waterLine:'#000000', park:'#17261A', reserve:'#172019', airport:'#222222', uni:'#161616',
             road:'#2A2A2A', roadCase:'#2A2A2A', motor:'#303030', motorCase:'#303030', roadLow:'#242424', bnd:'#6A6A6A', bnd4:'#333333', bndGlow:'#161616',
             hsr:'#2F7BFF', rail:'#FF7A33', tour:'#B98A55', track:'#55585F', hsrText:'#8DB7FF', railText:'#FFA273', casing:'#161616', label:'#FFFFFF', label2:'#A8A8A8', halo:'#161616',
             city:'#FFFFFF', town:'#8E8E8E', building:'#1C1C1C', buildingEdge:'#222222', wood:'#17231A', sand:'#161616', ice:'#161616', road2:'#242424', path:'#242424', poi:'#8E8E95', waterLabel:'#5E7F90', stnFill:'#FFFFFF', stnStroke:'#000000', sel:'#2F7BFF', dimOp:0.22 },
  };
  const DROP = /^(road|path|poi|landuse|landcover|building|aeroway-runway|bnd2-glow|waterway-name|place-s$|place-v|place-state|badges|rail-name)/;
  const WIDER = { 'rail-r': 1.35, 'rail-h': 1.6, 'rail-r-case': 1.35, 'rail-h-case': 1.5, 'rail-p-case': 1.5, 'u-t': 1.6, 'u-l': 1.7, 'u-s': 1.7, 'u-m': 1.8, 'u-case': 1.3, 'sel-line': 2.4, 'sel-case': 2.1 };
  // the numbers an expression over the zoom gives, times f
  const times = (e, f) => typeof e === 'number' ? e * f : !Array.isArray(e) ? e :
    e[0] === 'interpolate' ? e.map((v, i) => i > 2 && i % 2 === 0 ? times(v, f) : v) : e[0] === 'case' || e[0] === 'match' ? ['*', f, e] : e;
  const BANDED = ['m', 'l', 's'], FROM = 11, BW = [[11, 3.6], [12, 5], [14, 8], [17, 14]], GAP = 1.2, DOT = 0.62;
  const W = f => ['interpolate', ['exponential', 1.5], ['zoom'], ...BW.flatMap(([z, w]) => [z, f(w)])], q = ['get', 'q'];
  const EMPTY = { type: 'FeatureCollection', features: [] };
  let bands = EMPTY, dots = EMPTY, tok = 0, last = '';

  function style(st) {
    const { sel, dark } = state(), P = dark ? PAL.dark : PAL.light, out = [], op = sel == null ? 1 : P.dimOp;
    for (const l of st.layers) {
      if (DROP.test(l.id)) continue;
      const f = WIDER[l.id], p = l.paint ||= {}, y = l.layout ||= {};
      if (f) for (const k of ['line-width', 'line-offset']) if (p[k]) p[k] = times(p[k], f);
      if (y['text-font']) y['text-font'] = JSON.parse(JSON.stringify(y['text-font']).replace(/NotoSansMedium/g, 'ClassicBold').replace(/NotoSansRegular/g, 'ClassicMedium'));
      if (y['text-transform']) { delete y['text-transform']; delete y['text-letter-spacing']; }
      if (l.id === 'stn-u' || l.id === 'stn-u1') {        // the bands' own dots show the stops: these stay for clicks and labels
        y['icon-image'] = l.id === 'stn-u' ? 'cl-hub' : 'cl-dot';
        p['icon-opacity'] = ['step', ['zoom'], op, FROM, ['case', ['in', ['get', 'k'], ['literal', BANDED]], 0, op]];
      } else if (l.id === 'stn-rail') { const hub = ['any', ['>=', ['get', 'rk'], 10], ['>', ['get', 'x'], 2]]; y['icon-image'] = ['step', ['zoom'], ['case', hub, 'cl-hub', 'cl-dot'], 11, ['case', hub, 'cl-hub', 'cl-stn']]; }
      else if (l.id === 'sel-stn') Object.assign(p, { 'circle-color': ['case', ['>', ['get', 'x'], 1], '#FFFFFF', '#000000'], 'circle-stroke-color': '#000000',
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 5, 1.6, 10, ['case', ['>', ['get', 'x'], 1], 4.4, 3.1], 14, 6], 'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 5, ['case', ['>', ['get', 'x'], 1], 1.2, 0], 12, ['case', ['>', ['get', 'x'], 1], 2.2, 0]] });
      if (l.id === 'stn-u1-label' || l.id === 'stn-u-label') y['text-radial-offset'] = 1.2;
      if (l.id === 'sel-case') out.push(
        { id: 'cl-case', type: 'line', source: 'cl-bands', minzoom: FROM, layout: { 'line-join': 'round', 'line-cap': 'butt' }, paint: { 'line-color': P.casing, 'line-opacity': op, 'line-width': W(w => ['*', w * (2 * GAP - 1), q]), 'line-offset': W(w => ['*', w * GAP, ['get', 'o']]) } },
        { id: 'cl-band', type: 'line', source: 'cl-bands', minzoom: FROM, layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': ['get', 'c'], 'line-opacity': op, 'line-width': W(w => ['*', w, q]), 'line-offset': W(w => ['*', w * GAP, ['get', 'o']]) } },
        // (icon offsets are in units of the icon's size: 20 px across at size 1)
        { id: 'cl-dots', type: 'symbol', source: 'cl-dots', minzoom: FROM, layout: { 'icon-image': 'cl-stop', 'icon-size': W(w => ['*', w * DOT / 20, q]), 'icon-rotate': ['get', 'r'], 'icon-rotation-alignment': 'map', 'icon-pitch-alignment': 'map',
          'icon-offset': ['interpolate', ['linear'], ['get', 'e'], -20, ['literal', [0, -20 * GAP * 20 / DOT]], 20, ['literal', [0, 20 * GAP * 20 / DOT]]], 'icon-allow-overlap': true, 'icon-ignore-placement': true }, paint: { 'icon-opacity': op } });
      out.push(l);
    }
    return { ...st, layers: out, sources: { ...st.sources, 'cl-bands': { type: 'geojson', data: bands, tolerance: 0.2 }, 'cl-dots': { type: 'geojson', data: dots } } };
  }
  function icon(id) {
    return id === 'cl-stop' ? makeDot('#000000', 9.99, 0.01, '#000000') : id === 'cl-hub' ? makeDot('#000000', 5, 2.4, '#FFFFFF') : id === 'cl-stn' ? makeDot('#000000', 3.8, 2, '#FFFFFF') : makeDot('#000000', 2, 0.01, '#000000');
  }

  // on a shared track a colour's lines stay together, in the order of their numbers
  const ord = i => { const l = D.lines[i]; return (l[3] || l[2] || '').padStart(6, '0') + i; };
  function inOrder(ids) {
    const first = {}; for (const i of ids) { const c = D.lines[i][4] || ''; if (!(c in first) || ord(i) < first[c]) first[c] = ord(i); }
    return ids.sort((a, b) => { const x = first[D.lines[a][4] || ''], y = first[D.lines[b][4] || '']; return x < y ? -1 : x > y ? 1 : ord(a) < ord(b) ? -1 : 1; });
  }
  const my = y => Math.log(Math.tan(Math.PI / 4 + y * Math.PI / 360)) * 180 / Math.PI;
  const idsOf = f => (f.properties.ls || '').split('|').filter(Boolean).map(Number);
  // the bands and stops of what is in view, from the map's own tiles
  async function draw() {
    if (!map.getSource('cl-bands') || map.getZoom() < FROM - 0.3) return;
    const t = ++tok, { lineOn } = state(), b = map.getBounds(), at = (x, y) => x > b.getWest() - .05 && x < b.getEast() + .05 && y > b.getSouth() - .04 && y < b.getNorth() + .04;
    const filter = k => { const l = map.getLayer(k); return l && map.getFilter(k); };
    const fs = [];
    for (const k of BANDED) if (map.getLayer('u-' + k) && map.getLayoutProperty('u-' + k, 'visibility') !== 'none') fs.push(...map.querySourceFeatures('rail', { sourceLayer: 'rail', filter: filter('u-' + k) }));
    const want = new Set(fs.flatMap(idsOf)); if (!want.size) return;
    const sig = [map.getZoom().toFixed(1), map.getCenter().lng.toFixed(4), map.getCenter().lat.toFixed(4), fs.length, want.size].join(); if (sig === last) return;
    try { await need([...want]); } catch (_) { return; }
    if (t !== tok || !map.getSource('cl-bands')) return;
    last = sig;
    const B = [], S = [];
    for (const f of fs) {
      const ids = inOrder([...new Set(idsOf(f))].filter(i => D.lines[i] && lineOn(i) && D.lines[i][0] === f.properties.k)), n = ids.length, sq = n > 6 ? 6 / n : 1;
      for (let g of f.geometry.type === 'LineString' ? [f.geometry.coordinates] : f.geometry.coordinates) {
        if (!n || !g.some(p => at(p[0], p[1]))) continue;
        const a = g[0], z = g[g.length - 1]; if ((z[0] - a[0]) * .35 + my(z[1]) - my(a[1]) < 0) g = [...g].reverse();      // one way round, so a line keeps its side
        ids.forEach((i, j) => B.push({ type: 'Feature', properties: { c: D.lines[i][4] || f.properties.c || '#888888', o: (j - (n - 1) / 2) * sq, q: sq }, geometry: { type: 'LineString', coordinates: g } }));
        for (let j = 1; j < g.length; j++) S.push([g[j - 1][0], my(g[j - 1][1]), g[j][0], my(g[j][1]), ids, sq]);
      }
    }
    const O = [], seen = new Set();
    for (const s of map.querySourceFeatures('rail', { sourceLayer: 'stn', filter: ['in', ['get', 'k'], ['literal', [...BANDED, 'h', 'r']]] })) {
      const [x, lat] = s.geometry.coordinates; if (seen.has(s.properties.i) || !at(x, lat)) continue; seen.add(s.properties.i);
      const y = my(lat), mine = new Set(idsOf(s)), best = new Map(), R = 0.0011;        // (within about 100 m of the track)
      for (const [x0, y0, x1, y1, ids, sq] of S) {
        if (x < Math.min(x0, x1) - R || x > Math.max(x0, x1) + R || y < Math.min(y0, y1) - R || y > Math.max(y0, y1) + R) continue;
        const vx = x1 - x0, vy = y1 - y0, L = vx * vx + vy * vy; if (!L) continue;
        const u = Math.max(0, Math.min(1, ((x - x0) * vx + (y - y0) * vy) / L)), px = x0 + u * vx, py = y0 + u * vy, d = Math.hypot(px - x, py - y); if (d > R) continue;
        ids.forEach((id, j) => { if (mine.has(id) && !(best.get(id)?.[0] <= d)) best.set(id, [d, px, py, -Math.atan2(vy, vx) * 180 / Math.PI, j - (ids.length - 1) / 2, sq]); });
      }
      for (const [, px, py, r, e, sq] of best.values()) O.push({ type: 'Feature', properties: { r, e, q: sq }, geometry: { type: 'Point', coordinates: [px, Math.atan(Math.exp(py * Math.PI / 180)) * 360 / Math.PI - 90] } });
    }
    bands = { type: 'FeatureCollection', features: B }; dots = { type: 'FeatureCollection', features: O };
    map.getSource('cl-bands').setData(bands); map.getSource('cl-dots').setData(dots);
  }
  return { PAL, style, icon, draw, redraw() { last = ''; draw(); } };
};
