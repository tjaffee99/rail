// Line signs: each network's own way of drawing a line's letter or number (a ring in Tokyo, a disc in New York, bars for the
// trams of Paris). Everything is drawn here, as a canvas: the map's icons and the panels' badges are the same pictures. Only
// the Shinkansen's five signs are files (data/signs).
// RailSigns.of({cc, net, k, ref, en, col, city}) -> sign {s shape, t text, c colour, …} · width(sign, h) · draw(ctx, sign, x, y, h)
window.RailSigns = (() => {
  // country -> [network name (pattern), kinds, shape, options]; the first that fits counts. Shapes: o disc, ring, sq rounded square,
  // sq0 square, box bordered square, pill, rect, bars, roundel, seibu, plain (rounded, as wide as its text).
  // Options: b border's share of the height, r corner's share, map {ref: text}, strip (pattern taken out of the ref)
  const SU = [['', 'm', 'o']];
  const RULES = {
    JP: [[/Tokyo Metro|Toei|Tokyo Metropolitan/, 'mls', 'ring', { b: .225 }], [/Yokohama|Osaka Metro|Osaka Municipal|Kita-Osaka/, 'ml', 'o'],
      [/East Japan|JR East|Tokyo Monorail/, 'srl', 'box', { b: .105, r: .14 }], [/West Japan|JR West|Central Japan|JR Central/, 'sr', 'sq0'],
      [/Kyushu Railway|JR Kyushu|Hokkaido Railway/, 'sr', 'box', { b: .1, r: .14 }], [/Shikoku/, 'sr', 'o'],
      [/Tobu|Tōbu/, 'sr', 'box', { b: .115, r: .26 }], [/Tokyu|Sagami/, 'srm', 'sq', { r: .17 }], [/Odakyu/, 'sr', 'ring', { b: .13, sq: .4 }],
      [/Seibu/, 'srm', 'seibu'], [/Keio|Keisei|Keikyu|Nankai|Hokuso|Shin-Keisei/, 'srm', 'ring', { b: .075 }], [/Kintetsu|Ohmi|Hiroshima/, 'srtl', 'o'], ['', 'm', 'ring', { b: .16 }], ['', 'lt', 'sq']],
    KR: [['', 'm', 'o', { strip: /^[가-힣]+(?=\d)/ }], ['', 's', 'pill']],
    TW: [['', 'mlt', 'sq']],
    SG: [['', 'ml', 'pill', { map: { EWL: 'EW', NSL: 'NS', NEL: 'NE', CCL: 'CC', DTL: 'DT', TEL: 'TE', BPLRT: 'BP', SKLRT: 'SK', PGLRT: 'PG' } }]],
    HK: [['', 'mls', 'pill']],
    CN: [[/China Railway/, 's', 'rect'], ['', 'mls', 'sq', { r: .14 }], ['', 't', 'sq']],
    IN: [['', 'm', 'o']],
    MY: [['', 'mls', 'o']],
    US: [[/NYC Subway|New York City|Staten Island/, 'ms', 'o'], [/Washington Metro|WMATA/, 'm', 'o', { map: { R: 'RD', O: 'OR', Y: 'YL', G: 'GR', B: 'BL', S: 'SV', Red: 'RD', Orange: 'OR', Yellow: 'YL', Green: 'GR', Blue: 'BL', Silver: 'SV' } }],
      [/MBTA/, 'mlt', 'o', { map: { Red: 'RL', Orange: 'OL', Blue: 'BL', Mattapan: 'M', 'Green-B': 'B', 'Green-C': 'C', 'Green-D': 'D', 'Green-E': 'E' } }],
      [/Metro Rail|LACMTA|Los Angeles|Muni|San Francisco Municipal|Sound Transit|Link/, 'mlt', 'o'], [/SEPTA/, 'mlt', 'sq', { r: .2 }], [/CTA|Chicago/, 'm', 'pill'], ['', 'mlt', 'sq']],
    CA: [[/TTC|O-Train|OC Transpo/, 'mlt', 'o'], ['', 'ml', 'sq']],
    MX: [['', 'mls', 'sq', { r: .22 }]], AR: [['', 'm', 'o']], CL: [['', 'm', 'o']], BR: [['', 'm', 'sq0'], ['', 's', 'sq0']], VE: [['', 'm', 'o']], CO: [['', 'mtl', 'o']], PE: [['', 'm', 'o']],
    GB: [[/London Underground|Transport for London|Overground|Elizabeth|Docklands|DLR|TfL|MTR Elizabeth/, 'mlst', 'roundel'], ['', 'mlt', 'o']],
    FR: [[/Tramway d'Île de France/, 't', 'bars'], [/Paris|RATP|Île-de-France|IDFM/, 'm', 'o'], [/RATP|SNCF|Transilien|Keolis|Île-de-France|IDFM/, 's', 'sq', { r: .24 }], ['', 'm', 'sq'], [/TBM|Bordeaux/, 't', 'o'], ['', 't', 'sq']],
    DE: [['', 'ml', 'rect'], ['', 's', 'pill'], ['', 't', 'rect'], ['', 'r', 'rect']],
    AT: [['', 'm', 'rect'], ['', 's', 'pill'], ['', 't', 'rect'], ['', 'r', 'rect']],
    CH: [['', 'm', 'sq'], ['', 'slt', 'rect'], ['', 'r', 'rect']],
    LU: [['', 'r', 'rect']], CZ: [['', 'm', 'sq'], ['', 'sr', 'rect'], ['', 't', 'rect']],
    NL: [['', 'mslt', 'rect']], BE: [['', 'm', 'o'], ['', 's', 'pill'], ['', 't', 'sq']],
    DK: [['', 'ml', 'sq'], ['', 's', 'sq']], SE: [['', 'mlst', 'rect']], NO: [['', 'mt', 'sq']], FI: [['', 'mst', 'sq']],
    IT: [['', 'm', 'sq', { r: .12 }], ['', 's', 'sq', { r: .2 }], ['', 't', 'rect']],
    ES: [[/Barcelona|TMB|Generalitat/, 'mls', 'sq', { r: .2 }], ['', 'ms', 'sq', { r: .2 }], ['', 'lt', 'sq']],
    PT: [[/Porto/, 'mls', 'o']],
    HU: [['', 'm', 'o'], ['', 's', 'sq'], ['', 't', 'sq']], PL: [['', 'm', 'o'], ['', 's', 'pill'], [/Pozna/, 't', 'o'], ['', 't', 'sq']], BG: [['', 'm', 'o']], RO: [['', 'm', 'sq']], GR: [['', 'mlt', 'sq']],
    TR: [['', 'msl', 'o'], [/[Iİ]stanbul|T.nektrosu/, 't', 'o'], ['', 't', 'sq']], IR: [['', 'm', 'o']], IL: [['', 'lts', 'o']], AU: [['', 'msl', 'sq', { r: .17 }], ['', 't', 'rect']],
    RU: [[/Diameter|Central Suburban|Moscow/, 's', 'pill'], ['', 'm', 'o'], ['', 't', 'sq']], UA: SU, BY: SU, KZ: SU, UZ: SU, GE: SU, AM: SU, AZ: SU,
  };
  // Japan's railways: the letters on their station signs, by operator and line, where the line's own tag has none
  const LETTERS = [[/East Japan|JR East/, /Ch[uū][oō]|Ome|Itsukaichi/, 'JC'], [/East Japan|JR East/, /Yokosuka/, 'JO'], [/West Japan|JR West/, /Osaka Loop/, 'O'], [/West Japan|JR West/, /Yamatoji/, 'Q'], [/West Japan|JR West/, /Hanwa/, 'R'], [/West Japan|JR West/, /Kobe|Kyoto Line|Kyōto/, 'A'],
    [/Odakyu/, /Enoshima Line$/, 'OE'], [/Odakyu/, /Tama/, 'OT'], [/Odakyu/, '', 'OH'], [/Keio/, /Inokashira/, 'IN'], [/Keio/, '', 'KO'], [/Keisei/, '', 'KS'], [/Keikyu/, '', 'KK'],
    [/Tokyu/, /Denentoshi/, 'DT'], [/Seibu/, /Ikebukuro/, 'SI'], [/Tobu/, /T[oō]j[oō]|Ogose/i, 'TJ'], [/Tobu/, /Isesaki/, 'TI'], [/Tobu/, /Nikko|Utsunomiya/, 'TN'], [/Tobu/, /Skytree|Kameido|Daishi/i, 'TS'],
    [/Sotetsu|Sagami/, '', 'SO'], [/Hankyu/, /Hanky/i, 'HK'], [/Hanshin/, '', 'HS'], [/Keihan/, /Keishin|Ishiyama/i, 'OT'], [/Keihan/, '', 'KH'], [/Nankai/, '', 'NK'], [/Kintetsu/, /Kashihara/, 'B']];
  const SHINKANSEN = [[/Central Japan/, 'c'], [/West Japan/, 'w'], [/Kyushu/, 'k'], [/Hokkaido Railway/, 'h'], ['', 'e']];
  // refs the public sees on intercity lines (RE1, IR 75); the others are the railway's own codes
  const PUBLIC = /^(RE|RB|IRE|MEX|FEX|REX|CJX|IR|R|S|RS|RER|HEX|BRB)\s?\d{1,3}[A-Z]?$/;
  const REGIONAL = { FR: /^[CPK]\d{1,2}\+?$/, BE: /^(IC|L|S)[ -]?\d{1,2}[A-Z]?$/, NL: /^IC\d{1,2}$/, DK: /^IC ?\d{1,2}$/, IT: /^FR\d$/ };
  const COLOURS = /^(red|blue|green|orange|yellow|purple|pink|brown|silver|gold|grey|aqua|magenta|violet|teal|copper)( line)?$/i;
  const fits = (p, s) => p === '' || p.test(s);

  function of({ cc, net = '', k, ref = '', en = '', col = '' }, round = false) {
    if (k === 'h') return cc === 'JP' ? { s: 'img', img: 'shinkansen-' + SHINKANSEN.find(r => fits(r[0], net))[1], t: '' } : null;
    if (k === 'r' && !(cc === 'JP' ? /^[A-Z]{1,2}$/.test(ref) : PUBLIC.test(ref) || (REGIONAL[cc] && REGIONAL[cc].test(ref)))) return null;
    const c = /^#[0-9a-f]{6}$/i.test(col) ? col : k === 't' ? '#3FA34D' : '#7C7C80';
    const rule = (RULES[cc] || []).find(r => fits(r[0], net) && r[1].includes(k)), o = (rule && rule[3]) || {};
    let t = (o.map && (o.map[ref] || o.map[ref.replace(/ Line$/, '')])) || ref.replace(o.strip || /^(?=x)x/, '').replace(/^(S|U|RE|RB|SFM)\s+(?=\d)/, '$1');
    // a line known by its colour (Chicago, BART): a plain disc of it
    if (COLOURS.test(t) || !t && COLOURS.test(en)) return { s: 'o', c, t: '' };
    if (cc === 'JP' && 'srm'.includes(k) && !/^[A-Z]{1,2}$/.test(t)) { const m = LETTERS.find(l => fits(l[0], net) && fits(l[1], en)); if (m) t = m[2]; }
    if (t.length > 4) t = '';
    if (!t) { const m = /Line\s+([A-Za-z]?\d+[A-Za-z]?)\b/.exec(en); t = m ? m[1] : ''; }
    let s = rule ? rule[2] : 'plain';
    if (s === 'roundel') return { s, c, t: '' };
    if (!t) return null;
    if (round) return { s: t.length > 2 ? 'pill' : 'o', c, t };
    if (t.length > 2 && square(s)) s = s === 'o' ? 'pill' : 'plain';       // (too long for a round or square sign)
    return { ...o, s, c, t };
  }

  const FONT = '-apple-system,BlinkMacSystemFont,"Helvetica Neue",Arial,sans-serif';
  const meter = document.createElement('canvas').getContext('2d');
  const wide = (t, px, w = 700) => { meter.font = `${w} ${px}px ${FONT}`; return meter.measureText(t).width; };
  function lum(hex) {
    const f = i => { const v = parseInt(hex.slice(i, i + 2), 16) / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(1) + 0.7152 * f(3) + 0.0722 * f(5);
  }
  const on = c => lum(c) > 0.5 ? '#1C1C1E' : '#FFFFFF';
  const square = s => 'o ring sq sq0 box seibu img roundel'.includes(s);
  function width(g, h) {
    if (g.s === 'roundel') return h * 1.16;
    if (square(g.s)) return h;
    return Math.max(g.s === 'pill' ? h * 1.25 : h, Math.ceil(wide(g.t, h * .66) + h * (g.s === 'pill' ? .62 : .5)));
  }
  function box(x, X, Y, w, h, r) { x.beginPath(); x.moveTo(X + r, Y); x.arcTo(X + w, Y, X + w, Y + h, r); x.arcTo(X + w, Y + h, X, Y + h, r); x.arcTo(X, Y + h, X, Y, r); x.arcTo(X, Y, X + w, Y, r); x.closePath(); }
  function text(x, t, cx, cy, max, px, col, w = 700) {
    const m = wide(t, px, w); if (m > max) px *= max / m;
    x.font = `${w} ${px}px ${FONT}`; x.fillStyle = col; x.textAlign = 'center'; x.textBaseline = 'alphabetic';
    const b = x.measureText('H'); x.fillText(t, cx, cy + (b.actualBoundingBoxAscent - b.actualBoundingBoxDescent) / 2);
  }
  const disc = (x, cx, cy, r, c) => { x.beginPath(); x.arc(cx, cy, r, 0, 7); x.fillStyle = c; x.fill(); };
  // the sign's outline, `e` wider all round: its white edge on the map
  function outline(x, g, X, Y, h, e) {
    const w = width(g, h);
    if (g.s === 'o' || g.s === 'ring' && !g.sq) { x.beginPath(); x.arc(X + h / 2, Y + h / 2, h / 2 + e, 0, 7); }
    else if (g.s === 'roundel') { x.beginPath(); x.arc(X + w / 2, Y + h / 2, h / 2 + e, 0, 7); x.rect(X - e, Y + h * .385 - e, w + 2 * e, h * .23 + 2 * e); }
    else box(x, X - e, Y - e, w + 2 * e, h + 2 * e, h * corner(g) + e);
  }
  const corner = g => g.s === 'pill' ? .5 : g.s === 'rect' ? .13 : g.s === 'sq0' ? .04 : g.s === 'img' ? .1 : g.s === 'bars' ? .05 : g.sq || g.r || .24;
  function draw(x, g, X, Y, h) {
    const w = width(g, h), cx = X + w / 2, cy = Y + h / 2, ink = '#1C1C1E';
    if (g.s === 'img') {
      const im = pic(g.img); if (im.ready) { x.save(); outline(x, g, X, Y, h, 0); x.clip(); x.drawImage(im, X, Y, h, h); x.restore(); return; }
      x.fillStyle = '#1E4FD0'; box(x, X, Y, h, h, h * .1); return x.fill();
    }
    if (g.s === 'roundel') {
      x.beginPath(); x.arc(cx, cy, h * .405, 0, 7); x.lineWidth = h * .19; x.strokeStyle = g.c; x.stroke();
      x.fillStyle = '#FFFFFF'; x.beginPath(); x.arc(cx, cy, h * .31, 0, 7); x.fill();
      x.fillStyle = g.c; x.fillRect(X, cy - h * .115, w, h * .23); return;
    }
    if (g.s === 'bars') {
      x.fillStyle = '#FFFFFF'; x.fillRect(X, Y, w, h); x.fillStyle = g.c; x.fillRect(X, Y, w, h * .15); x.fillRect(X, Y + h * .85, w, h * .15);
      return text(x, g.t, cx, cy, w * .92, h * .68, ink);
    }
    if (g.s === 'seibu') {
      x.fillStyle = '#FFFFFF'; x.fillRect(X, Y, h, h);
      x.strokeStyle = x.fillStyle = g.c; x.lineWidth = h * .1;
      x.beginPath(); x.moveTo(X + h * .3, Y + h * .74); x.lineTo(X + h * .1, Y + h * .99); x.moveTo(X + h * .7, Y + h * .74); x.lineTo(X + h * .9, Y + h * .99); x.stroke();
      box(x, X + h * .1, Y, h * .8, h * .8, h * .16); x.fill();
      x.fillStyle = '#FFFFFF'; box(x, X + h * .17, Y + h * .06, h * .66, h * .48, h * .12); x.fill();
      disc(x, X + h * .28, Y + h * .67, h * .055, '#FFFFFF'); disc(x, X + h * .72, Y + h * .67, h * .055, '#FFFFFF');
      return text(x, g.t, cx, Y + h * .3, h * .58, h * .48, ink);
    }
    x.fillStyle = g.c; outline(x, g, X, Y, h, 0); x.fill();
    if (g.s === 'ring' || g.s === 'box') {
      const b = h * g.b;
      if (g.s === 'ring' && !g.sq) disc(x, cx, cy, h / 2 - b, '#FFFFFF'); else { x.fillStyle = '#FFFFFF'; box(x, X + b, Y + b, h - 2 * b, h - 2 * b, Math.max(0, h * corner(g) - b)); x.fill(); }
      const d = h - 2 * b;
      return text(x, g.t, cx, cy, d * (g.s === 'box' ? .86 : .78), d * (g.t.length > 1 ? .68 : .74), g.s === 'ring' && g.b < .14 && lum(g.c) < .55 ? g.c : ink, 800);
    }
    text(x, g.t, cx, cy, g.s === 'o' ? h * (g.t.length > 2 ? .78 : .7) : w - h * .24, h * (square(g.s) ? g.t.length > 1 ? .62 : .72 : .66), on(g.c));
  }

  // the Shinkansen's signs, fetched once one is wanted
  const pics = {}, waiting = new Set();
  function pic(n) {
    if (pics[n]) return pics[n];
    const im = pics[n] = new Image(); im.onload = () => { im.ready = true; urls.clear(); for (const f of waiting) f(n); }; im.src = `data/signs/${n}.png`;
    return im;
  }
  const urls = new Map();
  // a sign as an image for the panels
  function url(g) {
    if (g.s === 'img') return `data/signs/${g.img}.png`;
    const key = JSON.stringify(g); if (urls.has(key)) return urls.get(key);
    const h = 66, c = document.createElement('canvas'); c.width = Math.ceil(width(g, h)); c.height = h; draw(c.getContext('2d'), g, 0, 0, h);
    const u = c.toDataURL(); urls.set(key, u); return u;
  }
  return { of, width, draw, outline, url, onPicture: f => waiting.add(f) };
})();
