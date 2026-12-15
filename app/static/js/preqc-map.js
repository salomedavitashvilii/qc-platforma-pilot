/* Pre-QC რუკა: preqc.pilot.map.v1 — ნაკვეთი, ზედდებიანი მეზობელი, GAP/overlap პინები; v2 — ასევე მეზობლები, შენობები, საზღვრები, ქარსაფარი.
   ხარვეზთან კავშირი მხოლოდ map.json-ის links-იდანაა. ყველა ტექსტი textContent-ით ჩაიწერება.
   ნაკვეთის, შენობისა და საზღვრის სიმბოლოები QML-ისაა (layer QML.zip: nakveTi, Senoba, sazRvari). ზედდება, პინი, ქარსაფარი და მონიშვნა
   Local Validator-ის რუკის მიხედვითაა (map-view.js, map.css). გარე წყარო მხოლოდ ორია: Esri-ის ორთოფოტო და NAPR WMS
   (რეგისტრირებული ნაკვეთები; გამოყენების უფლება დადასტურებულია 2026-11-06). მათთან მიდის მხოლოდ ფილის ან ხედის კოორდინატი;
   ოქმი, TAG და საკადასტრო კოდი — არა. */
(function () {
  'use strict';
  var panel = document.getElementById('pq-map');
  if (!panel || !panel.dataset.jsonUrl || !window.L) return;
  var body = document.getElementById('pq-map-body');
  var layout = panel.closest('.pq-layout');
  var cards = [].slice.call(layout.querySelectorAll('.pq-finding[data-preqc-code]'));
  var ROLES = ['parcel', 'overlap', 'pin'];
  var CONTEXT = ['neighbour', 'building', 'boundary', 'windbreak'];
  /* ქვემოდან ზემოთ, Local-ის რიგით: ნაკვეთი და მონიშნული ზემოთ რჩება */
  var LAYER_ORDER = ['windbreak', 'neighbour', 'boundary', 'building', 'overlap', 'halo', 'parcel'];
  var LAYER_NAMES = { neighbour: 'მომიჯნავე ნაკვეთები', building: 'შენობები', boundary: 'საზღვრები', windbreak: 'ქარსაფარი' };
  var LAYER_STATES = { timeout: 'დროულად ვერ ჩაიტვირთა', unavailable: 'მიუწვდომელია' };
  var CODE_TITLES = { GIS_GAP: 'GAP', GIS_OVERLAP: 'ზედდება', GIS_BLD_OUT: 'შენობა საზღვარს გარეთ', GIS_BOUNDARY_TYPE: 'საზღვრის ტიპი — მეზობელი', GIS_ADJ_SAME_PERSON: 'მეზობელი ნაკვეთი' };
  /* v2-ზე ამ კოდების პრობლემურ ბარათს რუკის ობიექტი შეიძლება ჰქონდეს; თუ არ აქვს, ბარათი ამას პირდაპირ ამბობს */
  var MAP_CODES = ['GIS_OVERLAP', 'GIS_GAP', 'GIS_BLD_OUT', 'GIS_BOUNDARY_TYPE', 'GIS_ADJ_SAME_PERSON'];
  var reduce = function () { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; };
  var token = function (n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); };
  var codeOf = function (c) { return c.dataset.preqcCode; };
  var bad = function (s) { return s === 'timeout' || s === 'unavailable'; };
  var cardsFor = function (code) { return cards.filter(function (c) { return codeOf(c) === code; }); };
  var ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
  var NAPR_WMS = 'https://nv.napr.gov.ge/geoserver/wms';
  var REG_MIN_ZOOM = 15;
  var STATUSES = ['fail', 'warn', 'unknown', 'pass', 'none'];
  var STATUS_NAMES = { fail: 'გასასწორებელი', warn: 'შენიშვნა', unknown: 'ხელით შესამოწმებელი', pass: 'წარმატებული', none: 'კავშირის გარეშე' };
  var parcelStatus = panel.dataset.resultStatus;
  var ICONS = {
    fit: [['circle', { cx: 12, cy: 12, r: 7 }], ['circle', { cx: 12, cy: 12, r: 1.5 }], ['path', { d: 'M12 2v3M12 19v3M2 12h3M19 12h3' }]],
    layers: [['path', { d: 'M12 3 2 8l10 5 10-5-10-5z' }], ['path', { d: 'm2 13 10 5 10-5' }]],
    expand: [['path', { d: 'M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7' }]]
  };
  /* QML-ის ზომები მილიმეტრშია; ეკრანზე QGIS-ის მსგავსად 96 dpi */
  var mm = function (v) { return Math.round(v * 9600 / 25.4) / 100; };
  /* nakveTi.qml, FUNCTION: შევსება არ აქვს, კონტური 0.5 მმ. 1 და 2 წვეროებზე 3 მმ-იან ლურჯ ჯვარსაც ხატავს. */
  var QML_PARCEL = { '1': { name: 'სასოფლო-სამეურნეო', color: 'rgb(222,238,74)', cross: true },
                     '2': { name: 'არასასოფლო-სამეურნეო', color: 'rgb(68,239,237)', cross: true },
                     '': { name: '', color: 'rgb(179,190,209)' } };
  /* Senoba.qml, CONDITION: აშენებული — შავი 45° დაშტრიხვა (0.3 მმ ყოველ 2 მმ-ზე) და კონტური; მშენებარე — კონტური; დანგრეული — წერტილოვანი */
  var QML_BUILDING = { aSenebuli: { name: 'აშენებული', color: 'rgb(0,0,0)', width: 0.5, hatch: true },
                       mSenebare: { name: 'მშენებარე', color: 'rgb(0,0,0)', width: 0.5 },
                       dangreuli: { name: 'დანგრეული', color: 'rgb(0,0,0)', width: 0.5, dot: true },
                       '': { name: '', color: 'rgb(203,203,203)', width: 0.26 } };
  /* sazRvari.qml, TYPE: ცარიელი კატეგორია არ აქვს — სხვა მნიშვნელობა QML-ში არ იხატება, აქ „ტიპი უცნობია“ ჩანს */
  var QML_BOUNDARY = { '1': { name: 'ფიქსირებული', color: 'rgb(223,22,6)', width: 0.5 },
                       '2': { name: 'არაფიქსირებული', color: 'rgb(166,206,227)', width: 1.25, dash: [3, 2] },
                       '3': { name: 'დამხმარე ხაზი', arrows: true } };
  var QML_CROSS = 'rgb(60,43,214)';
  /* QML-ის კლასი Map v2-ის ველიდან: ნაკვეთი/მეზობელი — `function` (FUNCTION), შენობა — `condition` (CONDITION), საზღვარი — `type` (TYPE).
     `function` და `condition` არასავალდებულოა (ძველი Sender არ აგზავნის): მაშინ QML-ის ცარიელი კატეგორიაა. მნიშვნელობა — კოდი ან QML-ის სახელი. */
  function classOf(table, value, unknown) {
    var t = value == null ? '' : String(value).trim();
    if (t && Object.prototype.hasOwnProperty.call(table, t)) return t;     // "constructor", "toString" — არა კლასი
    return Object.keys(table).filter(function (k) { return k && table[k].name === t; })[0] || unknown;
  }
  /* sazRvari.qml TYPE: კოდი (1/2/3) ან ქართული მნიშვნელობა — მხოლოდ ზუსტი ჩამონათვალი (ჰარეები გასწორებული).
     „არაფიქსირებული“ შეიცავს „ფიქსირებულს“, ამიტომ ნაწილობრივი დამთხვევა არ გამოიყენება. სხვა → „ტიპი უცნობია“. */
  var BOUNDARY_TYPES = { '1': '1', 'ფიქსირებული': '1', 'ფიქსირებული საზღვარი': '1',
                         '2': '2', 'არაფიქსირებული': '2', 'არა ფიქსირებული': '2', 'არაფიქსირებული საზღვარი': '2',
                         '3': '3', 'დამხმარე ხაზი': '3', 'დამხმარე': '3' };
  function qmlClass(p) {
    if (p.role === 'boundary') {
      var t = p.type == null ? '' : String(p.type).replace(/\s+/g, ' ').trim();
      return Object.prototype.hasOwnProperty.call(BOUNDARY_TYPES, t) ? BOUNDARY_TYPES[t] : null;
    }
    if (p.role === 'parcel' || p.role === 'neighbour') return classOf(QML_PARCEL, p['function'], '');
    if (p.role === 'building') return classOf(QML_BUILDING, p.condition, '');
    return '';
  }
  /* ხაზები და რგოლები [lon, lat]-ით */
  function partsOf(g) {
    if (g.type === 'LineString') return [g.coordinates];
    if (g.type === 'MultiLineString' || g.type === 'Polygon') return g.coordinates;
    if (g.type === 'MultiPolygon') return [].concat.apply([], g.coordinates);
    return [];
  }
  /* წარწერის წერტილი: უდიდესი გარე რგოლის ცენტროიდი (QML: „ცენტროიდის გარშემო“) */
  function centroidOf(g) {
    var best = null;
    (g.type === 'MultiPolygon' ? g.coordinates : [g.coordinates]).forEach(function (poly) {
      var r = poly[0], a = 0, x = 0, y = 0;
      for (var i = 0; i < r.length - 1; i++) {
        var k = r[i][0] * r[i + 1][1] - r[i + 1][0] * r[i][1];
        a += k; x += (r[i][0] + r[i + 1][0]) * k; y += (r[i][1] + r[i + 1][1]) * k;
      }
      if (a && (!best || Math.abs(a) > best.a)) best = { a: Math.abs(a), at: [y / (3 * a), x / (3 * a)] };
    });
    return best ? best.at : [g.coordinates[0][0][1], g.coordinates[0][0][0]];
  }
  /* QML-ის მასშტაბის ზღვარი (1:N) Leaflet-ის მასშტაბიდან, 96 dpi */
  function scaleOf(map) { return 156543.03392 * Math.cos(map.getCenter().lat * Math.PI / 180) / Math.pow(2, map.getZoom()) * 96 / 0.0254; }

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') e.textContent = attrs[k];
      else if (k === 'class') e.className = attrs[k];
      else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== false && attrs[k] != null) e.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return e;
  }
  function svgIcon(parts) {
    var NS = 'http://www.w3.org/2000/svg';   // XML იდენტიფიკატორი, მოთხოვნა არ არის
    var svg = document.createElementNS(NS, 'svg');
    var set = function (e, a) { Object.keys(a).forEach(function (k) { e.setAttribute(k, a[k]); }); };
    set(svg, { width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' });
    parts.forEach(function (p) { var e = document.createElementNS(NS, p[0]); set(e, p[1]); svg.appendChild(e); });
    return svg;
  }
  function notice(title, text) {
    body.textContent = '';
    body.appendChild(el('div', { class: 'pq-map-state', role: 'status' }, [el('b', { text: title }), text ? el('span', { text: text }) : null]));
  }
  function failed() {
    body.textContent = '';
    body.appendChild(el('div', { class: 'pq-map-state', role: 'status' }, [el('b', { text: 'რუკა ვერ ჩაიტვირთა' }), el('span', { text: 'დანარჩენი გვერდი მუშაობს.' }),
      el('button', { type: 'button', class: 'pq-act', text: 'თავიდან ცდა', onclick: load })]));
  }
  function load() {
    body.textContent = '';
    body.appendChild(el('div', { class: 'pq-map-skel', role: 'status', 'aria-busy': 'true', text: 'რუკა იტვირთება…' }));
    fetch(panel.dataset.jsonUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) {
        if (r.redirected) { notice('სესია დასრულდა', 'შედით სისტემაში თავიდან.'); return null; }
        if (r.status === 403) { notice('რუკის ნახვის უფლება არ გაქვთ', ''); return null; }
        if (r.status === 404) { notice('ამ შემოწმებას რუკა არ ახლავს', ''); return null; }
        if (!r.ok) throw new Error('http');
        return r.json();
      })
      .then(function (doc) {
        if (doc === null) return;
        if ((doc.schema_version !== 'preqc.pilot.map.v1' && doc.schema_version !== 'preqc.pilot.map.v2') || !doc.bounds) throw new Error('schema');
        render(doc);
      })
      .catch(failed);
  }

  function refOf(p) { return p.role === 'building' ? p.id : p.cadcode; }
  function isContext(o) { return CONTEXT.indexOf(o.role) >= 0; }
  function labelOf(p) {
    if (p.role === 'neighbour') return ['ნაკვეთი', p.cadcode || ''];
    if (p.role === 'building') return ['შენობა', p.number ? '№' + p.number : ''];
    if (p.role === 'boundary') { var q = QML_BOUNDARY[qmlClass(p)]; return ['საზღვარი', q ? q.name : 'ტიპი უცნობია']; }
    if (p.role === 'windbreak') return ['ქარსაფარი', (p.alt_code || p.object_id) + (p.overlap_m2 != null ? ' · ზედდება ' + p.overlap_m2 + ' კვ.მ' : '')];
    if (p.role === 'parcel') return ['ოქმის ნაკვეთი', p.cadcode];
    if (p.role === 'overlap') return ['ზედდებიანი მეზობელი', p.cadcode + ' · ზედდება ' + p.area + ' მ²'];
    return p.kind === 'gap' ? ['GAP', p.cadcode + ' · ' + p.value + ' სმ'] : ['ზედდების ადგილი', p.cadcode + ' · ' + p.value + ' მ²'];
  }
  function statusOf(links) {
    var found = [];
    links.forEach(function (l) { cardsFor(l.code).forEach(function (c) { found.push(c.dataset.preqcOutcome); }); });
    return STATUSES.filter(function (s) { return found.indexOf(s) >= 0; })[0] || 'none';
  }
  /* ნაკვეთი, მეზობელი, შენობა და საზღვარი — QML-ის ფერი, სისქე და ტირე. ზედდება, ქარსაფარი და მონიშვნა Local-ისაა (მონიშვნა წითელი).
     სტატუსი ტექსტით ჩანს სიასა და დეტალებში. შეუვსებელი პოლიგონი fillOpacity 0-ით რჩება, რომ შიგნით დაწკაპება იმუშაოს. */
  function styleOf(o, on) {
    var white = token('--map-parcel'), red = token('--map-red');
    if (on && o.role !== 'parcel') return { color: red, weight: 3.5, opacity: 1, fill: o.fillable, fillColor: red, fillOpacity: 0.28, dashArray: null };
    if (o.role === 'neighbour') return { color: QML_PARCEL[o.qml].color, weight: mm(0.5), opacity: 1, lineJoin: 'bevel', dashArray: null, fill: false };
    if (o.role === 'boundary') {
      var q = QML_BOUNDARY[o.qml];
      if (!q) return { color: token('--map-boundary'), weight: 1.25, opacity: 0.75, lineCap: 'round', lineJoin: 'round', dashArray: '2 4', fill: false };
      if (q.arrows) return { opacity: 0, weight: mm(0.3), dashArray: null, fill: false };   // ხაზი თავად არ იხატება, მხოლოდ ისრები
      return { color: q.color, weight: mm(q.width), opacity: 1, lineCap: 'square', lineJoin: 'bevel', dashArray: q.dash ? q.dash.map(mm).join(' ') : null, fill: false };
    }
    if (o.role === 'building') {
      if (o.isPoint) return { radius: 3, color: token('--map-boundary'), weight: 1, opacity: 0.9, fill: true, fillColor: token('--map-point'), fillOpacity: 0.9 };
      var b = QML_BUILDING[o.qml], w = mm(b.width);
      return { color: b.color, weight: w, opacity: 1, lineCap: 'square', lineJoin: 'bevel', dashArray: b.dot ? w + ' ' + 2 * w : null,
               fill: true, fillColor: b.hatch ? 'url(#pq-qml-hatch)' : b.color, fillOpacity: b.hatch ? 1 : 0 };
    }
    if (o.role === 'windbreak') {
      if (o.p.overlap_m2 != null) { var wo = token('--map-windbreak-overlap'); return { color: wo, weight: 2, opacity: 0.95, fill: o.fillable, fillColor: wo, fillOpacity: 0.22, dashArray: null }; }
      var wb = token('--map-windbreak'); return { color: wb, weight: 1.5, opacity: 0.9, fill: o.fillable, fillColor: wb, fillOpacity: 0.16, dashArray: '5 3' };
    }
    if (o.role === 'parcel') return { color: QML_PARCEL[o.qml].color, weight: on ? 2 * mm(0.5) : mm(0.5), opacity: 1, lineJoin: 'bevel', dashArray: null, fillColor: white, fillOpacity: on ? 0.12 : 0 };
    return on ? { color: red, weight: 3.5, opacity: 1, fillColor: red, fillOpacity: 0.28 } : { color: red, weight: 1.5, opacity: 0.85, fillColor: red, fillOpacity: 0.12 };
  }
  function typeOf(o) { return o.role === 'pin' ? 'pin-' + o.p.kind : o.role; }
  /* Receiver: არამომიჯნავე ნაკვეთი, რომელსაც ხარვეზი უკავშირდება (`adjacent: false`) — მეზობლებში არასოდეს ჩანს */
  function apart(o) { return o.role === 'neighbour' && o.p.adjacent === false; }
  /* ლეგენდის, სიისა და პანელის ნიშანი იმავე QML-ის კატეგორიიდან */
  function swatchOf(o) {
    if (o.role === 'parcel') return 'parcel qp-f' + (o.qml || '0');
    if (o.role === 'neighbour') return 'qp-f' + (o.qml || '0');
    if (o.role === 'building') return o.isPoint ? 'building-point' : 'qb-' + (o.qml || '0');
    if (o.role === 'boundary') return 'qd-t' + (o.qml || 'x');
    return typeOf(o);
  }

  function render(doc) {
    var map, sel = null, origin = null, objects = [], objButtons = [], objHeads = [], inputs = [], emptyBox = null;
    var layers = doc.layers;
    var isV2 = doc.schema_version === 'preqc.pilot.map.v2';
    var filter = { type: { overlap: true, 'pin-overlap': true, 'pin-gap': true, neighbour: true, building: true, boundary: true, windbreak: true }, status: {} };
    STATUSES.forEach(function (s) { filter.status[s] = true; });
    var groups = { parcel: L.layerGroup(), overlap: L.layerGroup(), pin: L.layerGroup(), neighbour: L.layerGroup(), building: L.layerGroup(), boundary: L.layerGroup(), windbreak: L.layerGroup() };
    var reg = null, regStatus = 'idle', scrollY = 0;
    /* კავშირის გარეშე ფენის ობიექტი არცერთ სტატუსს არ ეკუთვნის, ამიტომ სტატუსის ფილტრი მას არ მალავს */
    var inStatus = function (o) { return !isContext(o) || o.links.length > 0; };
    var visible = function (o) { return o.role === 'parcel' || (filter.type[typeOf(o)] && (!inStatus(o) || filter.status[o.status])); };
    body.textContent = '';

    var filters = el('div', { class: 'pq-map-filters' });
    var tools = el('div', { class: 'pq-map-tools' });
    var layersBox = el('div', { class: 'pq-map-panel', id: 'pq-map-panel', hidden: 'hidden' }, [filters]);
    var canvas = el('div', { class: 'pq-map-canvas', id: 'pq-map-canvas', role: 'region', 'aria-label': 'ნაკვეთის რუკა. იგივე ობიექტები ჩამოთვლილია რუკის ქვემოთ.' });
    var line = el('div', { class: 'pq-map-sel', 'aria-live': 'polite' });
    var baseNote = el('div', { class: 'pq-map-base-note', role: 'status', hidden: 'hidden', text: 'ორთოფოტო მიუწვდომელია' });
    var regLine = el('p', { class: 'pq-map-note', id: 'pq-map-reg-line', role: 'status', hidden: 'hidden' });
    var stage = el('div', { class: 'pq-map-stage' }, [canvas, tools, layersBox, baseNote]);
    var foot = el('div', { class: 'pq-map-foot' }, [line, regLine]);
    [stage, foot].forEach(function (n) { body.appendChild(n); });

    /* შეხებაზე ერთი თითი გვერდს გადაახვევს და რუკა მას არ იჭერს; ორი თითი რუკას მართავს. */
    var touch = window.matchMedia('(pointer: coarse)').matches;
    map = L.map(canvas, { minZoom: 12, maxZoom: 20, dragging: !touch });
    /* ორთო Local-ის ორი ფენაა: საბაზისო z18-ზე ჩერდება, დეტალური blankTile=false-ით z19-ს ითხოვს. z20-ს არცერთი არ ითხოვს. */
    var base = L.layerGroup([
      L.tileLayer(ESRI, { maxNativeZoom: 18, maxZoom: 20, attribution: 'Esri World Imagery', referrerPolicy: 'no-referrer' }),
      L.tileLayer(ESRI + '?blankTile=false', { minZoom: 19, maxNativeZoom: 19, maxZoom: 20, referrerPolicy: 'no-referrer' })]).addTo(map);
    /* 10 წამში ერთი ფილაც თუ არ ჩაიტვირთა: ნეიტრალური ფონი და ჩუმი შენიშვნა. გეომეტრია გამოსადეგი რჩება. */
    var baseLoaded = false;
    base.eachLayer(function (t) { t.on('tileload', function () { baseLoaded = true; baseNote.hidden = true; canvas.classList.remove('is-nobase'); }); });
    setTimeout(function () { if (!baseLoaded && map.hasLayer(base)) { baseNote.hidden = false; canvas.classList.add('is-nobase'); } }, 10000);

    /* QML-ის მარკერები ეკრანის მილიმეტრებშია, ამიტომ ყოველ მასშტაბზე თავიდან ითვლება */
    function decoLatLngs(o) {
      var out = [], ll = function (x, y) { return map.layerPointToLatLng(L.point(x, y)); };
      partsOf(o.geometry).forEach(function (line) {
        var pts = line.map(function (c) { return map.latLngToLayerPoint([c[1], c[0]]); });
        if (o.deco === 'arrows') {
          /* sazRvari 3: arrowhead 1 მმ ყოველ 2.2 მმ-ზე ხაზის დასაწყისიდან, ხაზის მიმართულებით */
          var step = mm(2.2), h = mm(1) / 2, at = 0;
          for (var i = 1; i < pts.length; i++) {
            var a = pts[i - 1], b = pts[i], d = a.distanceTo(b);
            if (!d) continue;
            var ux = (b.x - a.x) / d, uy = (b.y - a.y) / d;
            for (; at <= d; at += step) {
              var x = a.x + ux * at, y = a.y + uy * at;
              out.push([ll(x - h * ux - h * uy, y - h * uy + h * ux), ll(x, y), ll(x - h * ux + h * uy, y - h * uy - h * ux)]);
            }
            at -= d;
          }
        } else {
          /* nakveTi 1/2: cross_fill 3 მმ ყოველ წვეროზე, კიდის კუთხით */
          var r = mm(1.5), n = pts.length - (pts.length > 1 && pts[0].equals(pts[pts.length - 1]) ? 1 : 0);
          for (var j = 0; j < n; j++) {
            var p0 = pts[j - 1] || pts[j], p1 = pts[j + 1] || pts[j], dx = p1.x - p0.x, dy = p1.y - p0.y, len = Math.sqrt(dx * dx + dy * dy) || 1;
            var cx = dx / len * r, cy = dy / len * r, c = pts[j];
            out.push([ll(c.x - cx, c.y - cy), ll(c.x + cx, c.y + cy)], [ll(c.x + cy, c.y - cx), ll(c.x - cy, c.y + cx)]);
          }
        }
      });
      return out;
    }
    /* Senoba.qml-ის დაშტრიხვა: SVG-ის pattern ეკრანის პიქსელებშია, ამიტომ მასშტაბით არ იცვლება */
    function hatchDefs() {
      var svg = canvas.querySelector('.leaflet-overlay-pane svg');
      if (!svg || svg.querySelector('#pq-qml-hatch')) return;
      var NS = svg.namespaceURI, mk = function (tag, a) { var e = document.createElementNS(NS, tag); Object.keys(a).forEach(function (k) { e.setAttribute(k, a[k]); }); return e; };
      var pat = mk('pattern', { id: 'pq-qml-hatch', patternUnits: 'userSpaceOnUse', width: mm(2), height: mm(2), patternTransform: 'rotate(45)' });
      pat.appendChild(mk('line', { x1: 0, y1: 0, x2: 0, y2: mm(2), stroke: 'rgb(0,0,0)', 'stroke-width': mm(0.3) }));
      var defs = mk('defs', {}); defs.appendChild(pat); svg.insertBefore(defs, svg.firstChild);
    }

    var allowed = isV2 ? ROLES.concat(CONTEXT) : ROLES;
    doc.features.filter(function (f) { return allowed.indexOf(f.properties.role) >= 0; }).forEach(function (f) {
      var p = f.properties, t = labelOf(p);
      /* კავშირი: role, ref და პინზე kind ზუსტად უნდა დაემთხვეს */
      var links = refOf(p) ? doc.links.filter(function (l) { return l.role === p.role && l.ref === refOf(p) && (p.role !== 'pin' || (l.code === 'GIS_GAP') === (p.kind === 'gap')); }) : [];
      var o = { role: p.role, p: p, links: links, status: statusOf(links), isPoint: f.geometry.type === 'Point', fillable: /Polygon$/.test(f.geometry.type),
                geometry: f.geometry, qml: qmlClass(p), extras: [] };
      if (p.role === 'pin') {
        var c = f.geometry.coordinates, name = t[0] + ' · ' + t[1] + ' · ' + STATUS_NAMES[o.status];
        o.layer = L.marker([c[1], c[0]], { keyboard: true, title: name, alt: name,
          icon: L.divIcon({ className: 'pq-pin is-' + p.kind, html: '<i></i>', iconSize: [44, 44], iconAnchor: [22, 36] }) });
        /* Leaflet-ის მარკერი Enter-ზე click-ს არ იძახებს */
        o.layer.on('add', function () {
          var e = o.layer.getElement();
          if (e) e.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(o); } });
          if (e) e.classList.toggle('is-on', isOn(o));
        });
      } else {
        /* ნაკვეთის შევსება v2-ზე ქვედა ობიექტებს არ ფარავს: დაწკაპება მხოლოდ კონტურზე მუშაობს */
        o.layer = L.geoJSON(f.geometry, { style: styleOf(o, false), className: isV2 && p.role === 'parcel' ? 'pq-parcel-outline' : '',
          pointToLayer: function (feature, at) { return L.circleMarker(at, styleOf(o, false)); } });
      }
      /* საზღვრის ხაზი 2 პიქსელზე წვრილია: დაწკაპებას უხილავი ფართო ხაზი იჭერს */
      var hit = p.role === 'boundary' ? L.geoJSON(f.geometry, { style: { weight: 14, opacity: 0, fill: false } }) : null;
      if (hit) { o.hit = hit; o.extras.push(hit); }
      if (p.role === 'boundary' && QML_BOUNDARY[o.qml] && QML_BOUNDARY[o.qml].arrows) o.deco = 'arrows';
      if ((p.role === 'parcel' || p.role === 'neighbour') && QML_PARCEL[o.qml].cross) o.deco = 'cross';
      if (o.deco) {
        /* შავი ისარი მუქ ფონზე 2.2:1-ია; ქვეშ ღია ნათება QML-ის არაა და მხოლოდ კითხვადობისთვისაა */
        if (o.deco === 'arrows') { o.casing = L.polyline([], { interactive: false, color: token('--map-parcel'), weight: mm(0.3) + 1, opacity: 0.35, lineCap: 'square', lineJoin: 'bevel' }); o.extras.push(o.casing); }
        o.decoLayer = L.polyline([], o.deco === 'arrows' ?{ interactive: false, color: 'rgb(0,0,0)', weight: mm(0.3), opacity: 1, lineCap: 'square', lineJoin: 'bevel' }
                                                         : { interactive: false, color: QML_CROSS, weight: mm(1), opacity: 1, lineCap: 'butt' });
        o.extras.push(o.decoLayer);
      }
      /* QML-ის წარწერა: CADCODE (SHAPE_AREA Map v2-ში არ მოდის), 1:3000-ზე ახლოს */
      if ((p.role === 'parcel' || p.role === 'neighbour' || p.role === 'overlap') && p.cadcode && o.fillable) {
        o.label = L.marker(centroidOf(f.geometry), { interactive: false, keyboard: false,
          icon: L.divIcon({ className: 'pq-qml-label', html: el('span', { text: p.cadcode }), iconSize: null }) });
      }
      /* შეხებაზე tooltip ვიწრო რუკაზე იჭრება; იგივე ტექსტი რუკის ქვემოთ ჩანს */
      [o.layer, hit].forEach(function (l) {
        if (!l) return;
        if (!touch) l.bindTooltip(el('span', {}, t[1] ? [t[0], ' · ', t[1]] : [t[0]]), { sticky: true, className: 'pq-map-tip' });
        l.on('click', function () { pick(o); });
      });
      groups[p.role].addLayer(o.layer);
      o.extras.forEach(function (l) { groups[p.role].addLayer(l); });
      objects.push(o);
    });
    var things = objects.filter(function (o) { return o.role !== 'parcel'; });
    var countOf = function (type) { return things.filter(function (o) { return typeOf(o) === type && !apart(o); }).length; };
    var ol = layers.overlap || {}, pl = layers.pin || {};

    /* ფილტრები: ფენა და სტატუსი. ნაკვეთი ყოველთვის ჩანს. */
    function filterInput(group, key, off) {
      var i = el('input', { type: 'checkbox', 'data-layer': group === 'type' ? key : false, 'data-status': group === 'status' ? key : false, checked: !off, disabled: off,
        onchange: function (e) { filter[group][key] = e.target.checked; apply(); } });
      if (!off) inputs.push({ i: i, group: group, key: key });
      return i;
    }
    /* ცარიელი ფენა პანელში არ ჩანს; ჩავარდნილი ფენა მიზეზით ჩანს */
    function layerRow(key, swatch, text, n, state) {
      if (!n && !state) return null;
      return el('label', { class: 'pq-map-layer' + (state || !n ? ' is-off' : '') }, [filterInput('type', key, !n), el('i', { class: 'pq-map-sw ' + swatch }), text,
        state ? el('span', { class: 'st', text: state }) : el('span', { class: 'n', text: String(n) })]);
    }
    /* v2-ის ფენა: რაოდენობა და, საჭიროებისას, მიზეზი. ნაწილობრივი ფენა ისევ ჩართვადია. */
    function contextRow(role) {
      var lay = layers[role] || {}, n = countOf(role), state = bad(lay.status) ? LAYER_STATES[lay.status] : '';
      var first = objects.filter(function (o) { return o.role === role; })[0], sw = first ? swatchOf(first) : role;
      if (lay.status === 'limited' && n) return el('label', { class: 'pq-map-layer', 'data-layer-status': 'limited' }, [filterInput('type', role, false), el('i', { class: 'pq-map-sw ' + sw }), LAYER_NAMES[role],
        el('span', { class: 'n', text: n + ' (' + lay.total + '-დან)' })]);
      return layerRow(role, sw, LAYER_NAMES[role], n, n ? '' : state);
    }
    var fs = el('fieldset', { class: 'pq-map-layers' }, [el('legend', { text: 'ფენები' }),
      el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', checked: true, disabled: true }), el('i', { class: 'pq-map-sw parcel' }), 'ოქმის ნაკვეთი'])]);
    var add = function (row) { if (row) fs.appendChild(row); };
    if (ol.status && ol.status !== 'not_sent') add(layerRow('overlap', 'overlap', 'ზედდებიანი მეზობლები', countOf('overlap'), !countOf('overlap') && bad(ol.status) ? 'ვერ ჩაიტვირთა' : ''));
    if (pl.status && pl.status !== 'not_sent') {
      if (bad(pl.status) && !countOf('pin-overlap') && !countOf('pin-gap')) add(layerRow('pin', 'pin-overlap', 'პინები', 0, 'ვერ ჩაიტვირთა'));
      else {
        add(layerRow('pin-overlap', 'pin-overlap', 'ზედდების პინები', countOf('pin-overlap')));
        add(layerRow('pin-gap', 'pin-gap', 'GAP-ის პინები', countOf('pin-gap')));
      }
    }
    if (isV2) CONTEXT.forEach(function (role) { add(contextRow(role)); });
    /* გარე ფონი: ორთოფოტო ნაგულისხმევად ჩართულია; რეგისტრირებული ნაკვეთები (NAPR) — პირველ ჩართვამდე არ იტვირთება */
    add(el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', id: 'pq-map-ortho', 'data-layer': 'ortho', checked: true,
      onchange: function (e) { if (e.target.checked) base.addTo(map); else { map.removeLayer(base); baseNote.hidden = true; } } }),
      el('i', { class: 'pq-map-sw ortho' }), 'ორთოფოტო (Esri)']));
    add(el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', id: 'pq-map-reg', 'data-layer': 'registered', onchange: function (e) { toggleRegistered(e.target.checked); } }),
      el('i', { class: 'pq-map-sw registered' }), 'რეგისტრირებული ნაკვეთები (NAPR)']));
    filters.appendChild(fs);
    var present = STATUSES.filter(function (s) { return things.some(function (o) { return inStatus(o) && o.status === s; }); });
    if (present.length) {
      var st = el('fieldset', { class: 'pq-map-layers pq-map-statuses' }, [el('legend', { text: 'სტატუსი' })]);
      present.forEach(function (s) {
        st.appendChild(el('label', { class: 'pq-map-layer' }, [filterInput('status', s, false), el('span', { class: 'tag' + (s === 'none' ? '' : ' pq-status pq-' + s), text: STATUS_NAMES[s] }),
          el('span', { class: 'n', text: String(things.filter(function (o) { return inStatus(o) && o.status === s; }).length) })]));
      });
      filters.appendChild(st);
    }
    var clearBtn = el('button', { type: 'button', class: 'pq-act', id: 'pq-map-clear', hidden: 'hidden', text: 'ფილტრების გასუფთავება', onclick: clearFilters });
    layersBox.appendChild(clearBtn);
    function tool(id, label, icon, onclick, extra) {
      var attrs = { type: 'button', class: 'pq-map-tool', id: id, title: label, 'aria-label': label, onclick: onclick };
      Object.keys(extra || {}).forEach(function (k) { attrs[k] = extra[k]; });
      var b = el('button', attrs); b.appendChild(svgIcon(icon)); tools.appendChild(b);
      return b;
    }
    tool('pq-map-fit', 'მთელი ხედი', ICONS.fit, function () { frame(objects.filter(visible), 25); });
    var layersBtn = tool('pq-map-layers-btn', 'ფენები', ICONS.layers, function () { showLayers(layersBox.hidden); }, { 'aria-expanded': 'false', 'aria-controls': 'pq-map-panel' });
    var expandBtn = tool('pq-map-expand', 'რუკის გაშლა', ICONS.expand, openFocus);
    var closeBtn = el('button', { type: 'button', class: 'pq-act pq-map-close', id: 'pq-map-close', text: 'დახურვა', onclick: closeFocus });
    panel.querySelector('.pq-map-head').appendChild(closeBtn);
    var backdrop = el('div', { class: 'pq-map-backdrop', hidden: 'hidden', onclick: closeFocus });
    panel.parentNode.insertBefore(backdrop, panel);
    document.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Escape') return;
      if (!layersBox.hidden) { showLayers(false); layersBtn.focus(); }
      else if (panel.classList.contains('is-focused')) closeFocus();
    });

    function showLayers(on) { layersBox.hidden = !on; layersBtn.setAttribute('aria-expanded', String(on)); }
    /* გაშლა იგივე Leaflet-ის რუკაა: კლასი მხოლოდ ზომას ცვლის. შეხებაზე გაშლილ რუკას ერთი თითიც მართავს. */
    function openFocus() {
      scrollY = window.scrollY;
      panel.classList.add('is-focused'); document.body.classList.add('pq-map-lock'); backdrop.hidden = false;
      if (touch) map.dragging.enable();
      setTimeout(function () { map.invalidateSize(); closeBtn.focus({ preventScroll: true }); }, 60);
    }
    function closeFocus() {
      panel.classList.remove('is-focused'); document.body.classList.remove('pq-map-lock'); backdrop.hidden = true;
      if (touch) map.dragging.disable();
      window.scrollTo({ top: scrollY });
      setTimeout(function () { map.invalidateSize(); expandBtn.focus({ preventScroll: true }); }, 60);
    }
    /* რეგისტრირებული ნაკვეთები: ნაგულისხმევად გამორთულია და ფენა პირველ ჩართვამდე არ იქმნება. მასშტაბის ზღვარი სერვერისაა. */
    function toggleRegistered(on) {
      if (on && !reg) {
        reg = L.tileLayer.wms(NAPR_WMS, { layers: 'cite:LR_PARCELS_transparent', styles: '', format: 'image/png', transparent: true, version: '1.3.0',
          tileSize: 512, minZoom: REG_MIN_ZOOM, maxZoom: 20, zIndex: 5, referrerPolicy: 'no-referrer', attribution: 'NAPR', crs: L.CRS.EPSG3857 });
        var failedTiles = 0;
        reg.on('loading', function () { failedTiles = 0; });
        reg.on('tileerror', function () { failedTiles += 1; });
        reg.on('load', function () { regStatus = failedTiles ? 'error' : 'ok'; describeRegistered(); });
      }
      if (on) reg.addTo(map);
      else if (reg) { map.removeLayer(reg); regStatus = 'idle'; }
      describeRegistered();
    }
    function describeRegistered() {
      var on = !!reg && map.hasLayer(reg), text = '', warn = false;
      if (on && map.getZoom() < REG_MIN_ZOOM) text = 'რეგისტრირებული ნაკვეთები ჩანს მხოლოდ მიახლოებისას.';
      else if (on && regStatus === 'error') { text = 'რეგისტრირებული ნაკვეთები — WMS სერვისი მიუწვდომელია (რუკის დანარჩენი ნაწილი მუშაობს).'; warn = true; }
      regLine.textContent = text; regLine.hidden = !text; regLine.classList.toggle('is-warn', warn);
    }
    map.on('zoomend', describeRegistered);

    function clearFilters() {
      inputs.forEach(function (x) { filter[x.group][x.key] = true; });
      apply();
    }
    function apply() {
      inputs.forEach(function (x) { x.i.checked = filter[x.group][x.key]; });
      clearBtn.hidden = inputs.every(function (x) { return x.i.checked; });
      layersBtn.classList.toggle('is-filtered', !clearBtn.hidden);
      sync();
      objButtons.forEach(function (b) { b.el.parentNode.hidden = !visible(b.o); });
      objHeads.forEach(function (h) { h.el.hidden = !h.items.some(visible); });
      emptyBox.hidden = !things.length || things.some(visible);
      if (sel) {
        sel.objects = sel.objects.filter(visible);
        if (!sel.objects.length) { sel = null; origin = null; }
      }
      describe(); paint();
    }
    /* ბარათიდან ან სიიდან არჩეული ობიექტი ფილტრის მიღმა არ რჩება */
    function reveal(list) {
      list.forEach(function (o) { if (o.role !== 'parcel') { filter.type[typeOf(o)] = true; filter.status[o.status] = true; } });
      apply();
    }

    /* რუკაზე: ფილტრი და QML-ის მასშტაბი. Senoba 1:10 000-ზე შორს არ ჩანს, წარწერა 1:3000-ზე შორს. */
    /* QML: displayAll=0 — გადაფარული წარწერა არ იხატება. რიგი: ოქმის ნაკვეთი, ზედდებიანი, დანარჩენი. */
    function declutter() {
      var taken = [], rank = { parcel: 0, overlap: 1, neighbour: 2 };
      objects.filter(function (o) { return o.label && labels.hasLayer(o.label); })
        .sort(function (a, b) { return rank[a.role] - rank[b.role]; })
        .forEach(function (o) {
          var e = o.label.getElement(), s = e && e.firstChild;
          if (!s) return;
          s.style.visibility = '';
          var r = s.getBoundingClientRect();
          var hit = taken.some(function (t) { return r.left < t.right && r.right > t.left && r.top < t.bottom && r.bottom > t.top; });
          if (hit) s.style.visibility = 'hidden'; else taken.push(r);
        });
    }
    function drawn(o) { return visible(o) && (o.role !== 'building' || scaleOf(map) <= 10000); }
    function sync() {
      var near = scaleOf(map) <= 3000;
      objects.forEach(function (o) {
        var g = groups[o.role], v = drawn(o);
        [o.layer].concat(o.extras).forEach(function (l) {
          var has = g.hasLayer(l);
          if (v && !has) g.addLayer(l);
          if (!v && has) g.removeLayer(l);
        });
        if (v && o.decoLayer) { var d = decoLatLngs(o); o.decoLayer.setLatLngs(d); if (o.casing) o.casing.setLatLngs(d); }
        if (o.label) { var on = v && near; if (on && !labels.hasLayer(o.label)) labels.addLayer(o.label); if (!on && labels.hasLayer(o.label)) labels.removeLayer(o.label); }
      });
      hatchDefs();
      declutter();
      order();
      drawLegend();
    }
    function order() {
      LAYER_ORDER.forEach(function (role) {
        if (role === 'halo') { halo.eachLayer(function (l) { l.bringToFront(); }); return; }
        groups[role].eachLayer(function (l) { if (l.bringToFront) l.bringToFront(); });
      });
      /* საზღვარი ხშირად ნაკვეთის კიდეზეა: ხაზის დაწკაპება ნაკვეთის კონტურს სჯობს. ნაკვეთი სიიდან ირჩევა. */
      objects.forEach(function (o) { if (o.hit && groups.boundary.hasLayer(o.hit)) o.hit.bringToFront(); });
    }
    function isOn(o) { return !!sel && sel.objects.indexOf(o) >= 0; }
    function paint() {
      objects.forEach(function (o) {
        if (o.role === 'pin') { var e = o.layer.getElement(); if (e) e.classList.toggle('is-on', isOn(o)); }
        else o.layer.setStyle(styleOf(o, isOn(o)));
      });
      order();
      objects.forEach(function (o) { if (isOn(o) && o.role !== 'pin' && o.role !== 'parcel' && o.layer.bringToFront) o.layer.bringToFront(); });   // მონიშნული ზემოთ
      objButtons.forEach(function (b) { b.el.setAttribute('aria-pressed', String(isOn(b.o))); });
      cards.forEach(function (c) {
        var a = !!sel && !!sel.code && codeOf(c) === sel.code;
        c.classList.toggle('is-selected', a);
        var b = c.querySelector('[data-map-code]'); if (b) b.setAttribute('aria-pressed', String(a));
      });
    }
    function frame(list, pad) {
      var b = L.latLngBounds(doc.bounds);                       // ნაკვეთის კონტექსტი კადრში რჩება
      list.forEach(function (o) { if (o.layer.getBounds) b.extend(o.layer.getBounds()); else b.extend(o.layer.getLatLng()); });
      var p = pad || 40;
      map.fitBounds(b, { padding: [p, p], maxZoom: 19, animate: !reduce() });
    }
    function detailRows(o) {
      var p = o.p;
      if (p.role === 'parcel') return [['საკადასტრო კოდი', p.cadcode, true], ['შემოწმების სტატუსი', panel.dataset.resultLabel || '—'],
        ['ობიექტები რუკაზე', 'ზედდებიანი მეზობელი: ' + countOf('overlap') + ' · პინი: ' + (countOf('pin-overlap') + countOf('pin-gap'))]];
      if (p.role === 'overlap') return [['მეზობელი ნაკვეთი', p.cadcode, true], ['ზედდების ფართობი', p.area + ' მ²']];
      if (p.role === 'neighbour') return [[apart(o) ? 'ხარვეზთან დაკავშირებული ნაკვეთი' : 'მომიჯნავე ნაკვეთი', p.cadcode || '—', true],
        ['მეზობლობა', apart(o) ? 'საერთო საზღვარი არ დადასტურდა — მომიჯნავე არ არის' :
          'საერთო საზღვარი დადასტურებულია' + (o.links.length ? ' · ხარვეზს უკავშირდება' : '')]]
        .concat(o.qml ? [['დანიშნულება', QML_PARCEL[o.qml].name]] : []);
      if (p.role === 'building') return [['შენობის ნომერი', p.number || '—'], ['შენობის ID', p.id, true]]
        .concat(o.qml ? [['მდგომარეობა', QML_BUILDING[o.qml].name]] : []).concat(p.type ? [['ტიპი', String(p.type)]] : []);
      if (p.role === 'boundary') {
        var q = QML_BOUNDARY[o.qml];
        return [['საზღვრის ტიპი', q ? q.name : 'უცნობია'], ['მნიშვნელობა ნახაზში', p.type == null ? '—' : String(p.type), true]];
      }
      if (p.role === 'windbreak') return [['ქარსაფარი', p.alt_code || p.object_id, true]].concat(p.overlap_m2 != null ? [['ზედდება', p.overlap_m2 + ' კვ.მ']] : []);
      return p.kind === 'gap' ? [['მეზობელი ნაკვეთი', p.cadcode, true], ['GAP', p.value + ' სმ']] : [['მეზობელი ნაკვეთი', p.cadcode, true], ['ზედდების ფართობი', p.value + ' მ²']];
    }
    function statusTag() {
      var first = sel.objects[0];
      if (first.role === 'parcel') return panel.dataset.resultLabel ? el('span', { class: 'tag' + (STATUSES.indexOf(parcelStatus) >= 0 ? ' pq-status pq-' + parcelStatus : ''), text: panel.dataset.resultLabel }) : null;
      return el('span', { class: 'tag' + (first.status === 'none' ? '' : ' pq-status pq-' + first.status), text: STATUS_NAMES[first.status] });
    }
    function describe() {
      line.textContent = '';
      if (!sel) { line.appendChild(el('span', { class: 'small muted', text: 'აირჩიეთ ნაკვეთი ან ობიექტი რუკაზე ან სიაში. დეტალები აქ გამოჩნდება.' })); return; }
      var shown = sel.objects.filter(function (o) { return o.role !== 'pin'; });   // იგივე ზედდება პინზე აღარ მეორდება
      if (!shown.length) shown = sel.objects;
      var box = el('div', { class: 'pq-map-detail' }, [el('div', { class: 'pq-map-detail-head' }, [el('b', { text: sel.title }), statusTag()])]);
      var dl = el('dl');
      shown.forEach(function (o) {
        detailRows(o).forEach(function (r) { dl.appendChild(el('dt', { text: r[0] })); dl.appendChild(el('dd', { class: r[2] ? 'mono' : false, text: r[1] })); });
      });
      if (sel.code) cardsFor(sel.code).forEach(function (c) {
        var code = c.querySelector('.code'), name = c.querySelector('.pq-name');
        dl.appendChild(el('dt', { text: 'დაკავშირებული ხარვეზი' }));
        dl.appendChild(el('dd', { text: (code ? code.textContent + ' · ' : '') + (name ? name.textContent.trim() : codeOf(c)) }));
      });
      box.appendChild(dl);
      if (sel.note) box.appendChild(el('p', { class: 'small muted', text: sel.note }));
      var acts = el('div', { class: 'pq-card-acts' });
      if (origin) acts.appendChild(el('button', { type: 'button', class: 'pq-act', id: 'pq-map-back', text: '← ბარათზე', onclick: back }));
      acts.appendChild(el('button', { type: 'button', class: 'pq-act', text: 'მონიშვნის მოხსნა', onclick: function () { sel = null; origin = null; map.closePopup(); describe(); paint(); } }));
      box.appendChild(acts);
      line.appendChild(box);
    }
    function back() {
      if (!origin) return;
      origin.scrollIntoView({ block: 'center', behavior: reduce() ? 'auto' : 'smooth' });
      var b = origin.querySelector('[data-map-code]'); if (b) b.focus({ preventScroll: true });
    }
    /* ობიექტიდან: ხარვეზი მხოლოდ links-ით. link-ის გარეშე ობიექტი არცერთ ბარათს არ ეწერება. */
    function pick(o) {
      /* ერთ ობიექტს რამდენიმე კოდი შეიძლება ჰქონდეს: ვიღებთ პირველს, რომელსაც ბარათი აქვს */
      var carded = o.links.filter(function (l) { return cardsFor(l.code).length; })[0];
      var code = carded ? carded.code : (o.links.length ? o.links[0].code : null);
      if (carded) pickCode(code, null, o);
      else {
        sel = { objects: [o], title: labelOf(o.p)[0],
                note: o.role === 'parcel' ? 'სტატუსი ოქმის საერთო შედეგია და ნაკვეთის კონკრეტულ ხარვეზს არ ნიშნავს.' : code ? 'შესაბამისი ბარათი ამ შემოწმებაში არ არის.' : isContext(o) ? 'შენახული ნახაზის ობიექტია — ხარვეზს არ უკავშირდება.' : 'ავტომატური გამოთვლა — ხარვეზს არ უკავშირდება.' };
        origin = null; reveal([o]); frame([o]);
      }
      if (o.role === 'pin') showPin(o);
      if (!panel.classList.contains('is-focused')) line.scrollIntoView({ block: 'nearest', behavior: reduce() ? 'auto' : 'smooth' });
    }
    /* პინი: GAP სანტიმეტრებშია, ამიტომ ხედი მინიმუმ z18-ზე რჩება. popup-ის შიგთავსი DOM-ია, HTML სტრიქონი არა. */
    function showPin(o) {
      var t = labelOf(o.p), at = o.layer.getLatLng();
      setTimeout(function () {
        if (map.getZoom() < 18) map.setView(at, 18, { animate: !reduce() });
        L.popup({ autoPan: true, offset: [0, -24] }).setLatLng(at).setContent(el('div', { class: 'pq-map-pop' }, [el('i', { class: 'pq-map-sw pin-' + o.p.kind }), t[0] + ' · ' + t[1]])).openOn(map);
      }, reduce() ? 0 : 300);
    }
    /* კავშირი კოდზეა და არა ბარათზე: ერთი კოდის ყველა ბარათი და ყველა ობიექტი ერთად ინიშნება. */
    function pickCode(code, card, first) {
      var list = objects.filter(function (o) { return o.links.some(function (l) { return l.code === code; }); });
      if (!list.length) return;
      if (first) list = [first].concat(list.filter(function (o) { return o !== first; }));   // არჩეული ობიექტი დეტალებში პირველია
      var same = cardsFor(code);
      origin = card || same[0] || null;
      /* ერთი ref-ით რამდენიმე ობიექტი: ვაჩვენებთ ყველას და ვამბობთ ამას, არჩევანს არ ვიგონებთ */
      var same_ref = list.filter(function (o) { return o.role !== 'pin' && list.some(function (x) { return x !== o && x.role === o.role && refOf(x.p) === refOf(o.p); }); }).length;
      sel = { objects: list, code: code, title: CODE_TITLES[code] || 'ზედდება',
              note: same_ref ? 'დაემთხვა ' + same_ref + ' ობიექტი — რომელი ეკუთვნის ბარათს, ვერ დგინდება.' : same.length > 1 ? 'ეს კოდი ამ შემოწმებაში ' + same.length + '-ჯერ გვხვდება — ობიექტი კონკრეტულ ბარათს ვერ მივაწერეთ.' : '' };
      reveal(list); frame(list);
      if (card) panel.scrollIntoView({ block: 'nearest', behavior: reduce() ? 'auto' : 'smooth' });
    }
    /* GIS_WINDBREAK-ს ობიექტის კავშირი არ აქვს: სამიზნე ნაკვეთია და ქარსაფრის ფენა ირთვება (Local-ის წესი). */
    function pickWindbreak(card) {
      var parcel = objects.filter(function (o) { return o.role === 'parcel'; })[0];
      if (!parcel) return;
      filter.type.windbreak = true;
      origin = card;
      var shown = countOf('windbreak');
      sel = { objects: [parcel], code: 'GIS_WINDBREAK', title: 'ქარსაფარი',
              note: shown ? 'ბარათი ნაკვეთს ეხება. ქარსაფრის ფენა ჩართულია; კონკრეტული ობიექტი ბარათს არ უკავშირდება.' : 'ბარათი ნაკვეთს ეხება. ქარსაფრის ობიექტი ამ ნახაზში არ არის.' };
      apply(); frame([parcel].concat(objects.filter(function (o) { return o.role === 'windbreak'; })));
      panel.scrollIntoView({ block: 'nearest', behavior: reduce() ? 'auto' : 'smooth' });
    }

    /* ოქმის ნაკვეთის ნათება QML-ის არაა: ის ნაკვეთს მეზობლებისგან არჩევს. ნაკვეთის ქვეშაა და კლიკს არ იჭერს. */
    var halo = L.layerGroup(), labels = L.layerGroup();
    objects.filter(function (o) { return o.role === 'parcel'; }).forEach(function (o) {
      L.geoJSON(o.layer.toGeoJSON(), { interactive: false, style: { color: token('--map-parcel'), weight: 7, opacity: 0.3, lineJoin: 'bevel', fill: false } }).addTo(halo);
    });
    map.fitBounds(doc.bounds, { padding: [25, 25], maxZoom: 19, animate: false });
    ['windbreak', 'neighbour', 'boundary', 'building', 'overlap'].forEach(function (role) { groups[role].addTo(map); });
    halo.addTo(map);
    groups.parcel.addTo(map);
    groups.pin.addTo(map);
    labels.addTo(map);
    map.on('zoomend', sync);

    var legend = el('div', { class: 'pq-map-legend' });
    /* ლეგენდაში მხოლოდ ის, რაც ახლა რუკაზე მართლა ჩანს */
    function drawLegend() {
      var seen = function (type, test) { return objects.some(function (o) { return typeOf(o) === type && drawn(o) && (!test || test(o)); }); };
      var qml = function (k) { return function (o) { return o.qml === k && !o.isPoint; }; };
      var named = function (text, name) { return name ? text + ' · ' + name : text; };
      var parcel = objects.filter(function (o) { return o.role === 'parcel'; })[0];
      var rows = [['parcel qp-f' + (parcel ? parcel.qml || '0' : '0'), named('ოქმის ნაკვეთი', parcel && QML_PARCEL[parcel.qml].name), true]];
      Object.keys(QML_PARCEL).forEach(function (k) { rows.push(['qp-f' + (k || '0'), named('ნაკვეთი', QML_PARCEL[k].name), seen('neighbour', qml(k))]); });
      rows.push(['overlap', 'ზედდებიანი მეზობელი', seen('overlap')]);
      Object.keys(QML_BUILDING).forEach(function (k) { rows.push(['qb-' + (k || '0'), named('შენობა', QML_BUILDING[k].name), seen('building', qml(k))]); });
      rows.push(['building-point', 'შენობა (წერტილი)', seen('building', function (o) { return o.isPoint; })]);
      Object.keys(QML_BOUNDARY).forEach(function (k) { rows.push(['qd-t' + k, named('საზღვარი', QML_BOUNDARY[k].name), seen('boundary', qml(k))]); });
      rows.push(['qd-tx', 'საზღვარი · ტიპი უცნობია', seen('boundary', function (o) { return !o.qml; })]);
      rows.push(['windbreak', 'ქარსაფარი', seen('windbreak', function (o) { return o.p.overlap_m2 == null; })], ['windbreak-overlap', 'ქარსაფართან ზედდება', seen('windbreak', function (o) { return o.p.overlap_m2 != null; })],
                ['pin-overlap', 'ზედდების ადგილი', seen('pin-overlap')], ['pin-gap', 'GAP-ის ადგილი', seen('pin-gap')]);
      legend.textContent = '';
      rows.forEach(function (x) { if (x[2]) legend.appendChild(el('span', {}, [el('i', { class: 'pq-map-sw ' + x[0] }), x[1]])); });
    }
    sync();
    foot.insertBefore(legend, line);
    foot.insertBefore(el('p', { class: 'pq-map-live', text: 'ობიექტები ამ შემოწმების შენახული ნახაზია; ორთოფოტო და რეგისტრირებული ნაკვეთები ცოცხალი გარე ფონია.' }), line);

    /* სია: ოქმის ნაკვეთი, მეზობლები, შენობები. `neighbour` — მხოლოდ საერთო საზღვრის მქონე ან ხარვეზთან დაკავშირებული ნაკვეთი
       (Receiver ფილტრავს, preqc_adjacency); საზღვრის ხაზები მხოლოდ რუკაზეა და ერთ შეჯამებაში ჩანს. */
    var list = el('ul', { class: 'pq-map-objs', 'aria-label': 'ობიექტები რუკაზე' });
    var sections = [['ოქმის ნაკვეთი', function (o) { return o.role === 'parcel'; }],
                    ['მეზობლები', function (o) { return o.role === 'overlap' || o.role === 'pin' || (o.role === 'neighbour' && !apart(o)); }],
                    ['ხარვეზთან დაკავშირებული (არამომიჯნავე)', apart],
                    ['შენობები', function (o) { return o.role === 'building'; }],
                    ['ქარსაფარი', function (o) { return o.role === 'windbreak' && o.p.overlap_m2 != null; }]];
    sections.forEach(function (s) {
      var items = objects.filter(s[1]);
      if (!items.length) return;
      var head = el('li', { class: 'pq-map-objs-h', text: s[0] + (items.length > 1 ? ' · ' + items.length : '') });
      list.appendChild(head); objHeads.push({ el: head, items: items });
      items.forEach(function (o) {
        var t = labelOf(o.p);
        var b = el('button', { type: 'button', class: 'pq-map-obj', 'aria-pressed': 'false', onclick: function () { pick(o); } }, [
          el('i', { class: 'pq-map-sw ' + swatchOf(o) }),
          el('span', {}, t[1] ? [t[0] + ' · ', el('span', { class: 'mono', text: t[1] })] : [t[0]]),
          o.role === 'parcel' || !inStatus(o) ? null : el('span', { class: 'pq-map-obj-st', text: STATUS_NAMES[o.status] })]);
        objButtons.push({ el: b, o: o });
        list.appendChild(el('li', {}, [b]));
      });
    });
    foot.appendChild(list);
    /* რაც სიაში არ არის: ერთი მოკლე შეჯამება. ხაზის ან ნაკვეთის დეტალი რუკაზე მისი არჩევისას ჩანს. */
    var summary = [];
    var lines = objects.filter(function (o) { return o.role === 'boundary'; });
    if (lines.length) {
      var byType = Object.keys(QML_BOUNDARY).concat([null]).map(function (k) {
        var n = lines.filter(function (o) { return o.qml === k; }).length;
        return n ? (k ? QML_BOUNDARY[k].name : 'ტიპი უცნობია') + ' ' + n : '';
      }).filter(Boolean);
      summary.push('საზღვრის ხაზი ' + lines.length + ': ' + byType.join(' · '));
    }
    var trees = objects.filter(function (o) { return o.role === 'windbreak' && o.p.overlap_m2 == null; }).length;
    if (trees) summary.push('ქარსაფარი ' + trees + ' — ნაკვეთთან ზედდების გარეშე');
    if (summary.length) foot.appendChild(el('p', { class: 'pq-map-note pq-map-summary', text: summary.join('. ') + '. დეტალი რუკაზე არჩევისას ჩანს.' }));
    emptyBox = el('div', { class: 'pq-map-state pq-map-empty', role: 'status', hidden: 'hidden' }, [el('b', { text: 'ამ ფილტრით ობიექტი არ არის' }), el('span', { text: 'ოქმის ნაკვეთი რუკაზე რჩება.' }),
      el('button', { type: 'button', class: 'pq-act', text: 'ფილტრების გასუფთავება', onclick: clearFilters })]);
    foot.appendChild(emptyBox);
    describe();

    function note(text, warn) { foot.appendChild(el('p', { class: 'pq-map-note' + (warn ? ' is-warn' : ''), text: text })); }
    if (touch) note('რუკის გადასაადგილებლად გამოიყენეთ ორი თითი, რუკის გაშლა ან ზემოთ ჩამოთვლილი ობიექტები.');
    if (!countOf('overlap') && !countOf('pin-overlap') && !countOf('pin-gap') && !bad(ol.status) && !bad(pl.status)) note('ამ რუკას ზედდებიანი მეზობელი და პინი არ ახლავს.');
    if (doc.status === 'core') note((layers.pin || {}).status !== 'ok' ? 'ნაჩვენებია ნაკვეთი და ზედდებები; ზუსტი პინები ვერ მივიღეთ.' : 'რუკის მონაცემი ნაწილობრივ მივიღეთ.', true);
    else {
      var failedLayers = [];
      if (bad((layers.overlap || {}).status)) failedLayers.push('ზედდებიანი მეზობლები');
      if (bad((layers.pin || {}).status)) failedLayers.push('პინები');
      if (failedLayers.length) note(failedLayers.join(' და ') + ' ვერ ჩაიტვირთა. ეს ავტომატურ FAIL-ს არ ნიშნავს.', true);
    }
    if ((layers.overlap || {}).status === 'limited') note('ნაჩვენებია უახლოესი ' + layers.overlap.count + ' ზედდებიანი მეზობელი (' + layers.overlap.total + '-დან).');
    if ((layers.pin || {}).status === 'limited') note('ნაჩვენებია ' + layers.pin.count + ' პინი (' + layers.pin.total + '-დან).');
    /* ცარიელი ფენები ერთ ხაზში; ნაწილობრივი და ჩავარდნილი — თითო ხაზი */
    var empty = [];
    if (isV2) CONTEXT.forEach(function (role) {
      var lay = layers[role] || {};
      if (lay.status === 'limited') note(LAYER_NAMES[role] + ': ნაჩვენებია ' + lay.count + ' (' + lay.total + '-დან).');
      else if (bad(lay.status)) note(LAYER_NAMES[role] + ' — ' + LAYER_STATES[lay.status] + '. ეს ავტომატურ FAIL-ს არ ნიშნავს.', true);
      else if (!countOf(role)) empty.push(LAYER_NAMES[role]);
    });
    if (empty.length) note('ამ ნახაზში არ არის: ' + empty.join(', ') + '.');

    /* ღილაკი: კოდი links-შია და მისი ობიექტი მართლა არსებობს. სხვა შემთხვევაში არ ჩანს. */
    cards.forEach(function (c) {
      var code = codeOf(c);
      var linked = objects.some(function (o) { return o.links.some(function (l) { return l.code === code; }); });
      var windbreak = isV2 && code === 'GIS_WINDBREAK';
      var problem = c.dataset.preqcOutcome === 'fail' || c.dataset.preqcOutcome === 'warn';
      if (!linked && !windbreak && !(isV2 && problem && MAP_CODES.indexOf(code) >= 0)) return;
      var acts = c.querySelector('.pq-card-acts');
      if (!acts) { acts = el('div', { class: 'pq-card-acts' }); c.querySelector('.pq-codes').appendChild(acts); }
      if (!linked && !windbreak) { acts.appendChild(el('span', { class: 'small muted pq-map-missing', text: 'ობიექტი რუკის შენახულ ნახაზში ვერ მოიძებნა.' })); return; }
      acts.appendChild(el('button', { type: 'button', class: 'pq-act', 'data-map-code': code, 'aria-pressed': 'false', text: 'რუკაზე ჩვენება', onclick: function () { if (linked) pickCode(code, c); else pickWindbreak(c); } }));
    });
    /* QC ჩანაწერიდან მოსვლისას: ბარათების ღილაკებმა და რუკამ გვერდი ჩასვლის შემდეგ გაზარდეს */
    if (location.hash === '#pq-map') panel.scrollIntoView();
  }
  load();
})();
