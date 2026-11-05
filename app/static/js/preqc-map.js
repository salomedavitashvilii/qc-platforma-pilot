/* Pre-QC რუკა: preqc.pilot.map.v1 — ნაკვეთი, ზედდებიანი მეზობელი, GAP/overlap პინები; v2 — ასევე მეზობლები, შენობები, საზღვრები, ქარსაფარი.
   ხარვეზთან კავშირი მხოლოდ map.json-ის links-იდანაა. ყველა ტექსტი textContent-ით ჩაიწერება.
   ვიზუალი Local Validator-ის რუკის მიხედვითაა (map-view.js, map.css). გარე წყარო მხოლოდ ორია: Esri და NAPR WMS (Lead-ის ნებართვა).
   მათთან მიდის მხოლოდ ფილის ან ხედის კოორდინატი; ოქმი, TAG და საკადასტრო კოდი არა. */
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
  var LAYER_NAMES = { neighbour: 'მეზობელი ნაკვეთები', building: 'შენობები', boundary: 'საზღვრები', windbreak: 'ქარსაფარი' };
  var LAYER_STATES = { timeout: 'დროულად ვერ ჩაიტვირთა', unavailable: 'მიუწვდომელია', no_data: 'მონაცემი არ არის' };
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
  var STATUS_NAMES = { fail: 'FAIL', warn: 'WARN', unknown: 'UNKNOWN', pass: 'PASS', none: 'კავშირის გარეშე' };
  var parcelStatus = panel.dataset.resultStatus;
  var ICONS = {
    fit: [['circle', { cx: 12, cy: 12, r: 7 }], ['circle', { cx: 12, cy: 12, r: 1.5 }], ['path', { d: 'M12 2v3M12 19v3M2 12h3M19 12h3' }]],
    layers: [['path', { d: 'M12 3 2 8l10 5 10-5-10-5z' }], ['path', { d: 'm2 13 10 5 10-5' }]],
    expand: [['path', { d: 'M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7' }]]
  };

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
    if (p.role === 'neighbour') return ['მეზობელი', p.cadcode || ''];
    if (p.role === 'building') return ['შენობა', p.number ? '№' + p.number : ''];
    if (p.role === 'boundary') return ['საზღვარი', p.type || ''];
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
  /* სისქე, გამჭვირვალობა და ფერები Local-ისაა: ნაკვეთი თეთრია, ზედდება და მონიშვნა წითელი. სტატუსი ტექსტით ჩანს სიასა და დეტალებში. */
  function styleOf(o, on) {
    var white = token('--map-parcel'), red = token('--map-red');
    if (on && o.role !== 'parcel') return { color: red, weight: 3.5, opacity: 1, fill: o.fillable, fillColor: red, fillOpacity: 0.28, dashArray: null };
    if (o.role === 'neighbour') return { color: white, weight: 1, opacity: 0.6, dashArray: '4 3', fill: false };
    if (o.role === 'boundary') { var bc = token('--map-boundary'); return { color: bc, weight: 1.25, opacity: 0.75, dashArray: '2 4', fill: false }; }
    if (o.role === 'building') {
      if (o.isPoint) return { radius: 3, color: token('--map-boundary'), weight: 1, opacity: 0.9, fill: true, fillColor: token('--map-point'), fillOpacity: 0.9 };
      var bl = token('--map-building'); return { color: bl, weight: 1.5, opacity: 0.95, fill: true, fillColor: bl, fillOpacity: 0.16 };
    }
    if (o.role === 'windbreak') {
      if (o.p.overlap_m2 != null) { var wo = token('--map-windbreak-overlap'); return { color: wo, weight: 2, opacity: 0.95, fill: o.fillable, fillColor: wo, fillOpacity: 0.22, dashArray: null }; }
      var wb = token('--map-windbreak'); return { color: wb, weight: 1.5, opacity: 0.9, fill: o.fillable, fillColor: wb, fillOpacity: 0.16, dashArray: '5 3' };
    }
    if (o.role === 'parcel') return { color: white, weight: on ? 3.5 : 2.75, opacity: 1, fillColor: white, fillOpacity: on ? 0.14 : 0.07 };
    return on ? { color: red, weight: 3.5, opacity: 1, fillColor: red, fillOpacity: 0.28 } : { color: red, weight: 1.5, opacity: 0.85, fillColor: red, fillOpacity: 0.12 };
  }
  function typeOf(o) { return o.role === 'pin' ? 'pin-' + o.p.kind : o.role; }

  function render(doc) {
    var map, sel = null, origin = null, objects = [], objButtons = [], inputs = [], emptyBox = null;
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
    var baseNote = el('div', { class: 'pq-map-base-note', role: 'status', hidden: 'hidden', text: 'ორთოფოტო მიუწვდომელია' });
    var canvas = el('div', { class: 'pq-map-canvas', id: 'pq-map-canvas', role: 'region', 'aria-label': 'ნაკვეთის რუკა. იგივე ობიექტები ჩამოთვლილია რუკის ქვემოთ.' });
    var line = el('div', { class: 'pq-map-sel', 'aria-live': 'polite' });
    var regLine = el('p', { class: 'pq-map-note', id: 'pq-map-reg-line', role: 'status', hidden: 'hidden' });
    var stage = el('div', { class: 'pq-map-stage' }, [canvas, tools, layersBox, baseNote]);
    var foot = el('div', { class: 'pq-map-foot' }, [line, regLine]);
    [stage, foot].forEach(function (n) { body.appendChild(n); });

    /* შეხებაზე ერთი თითი გვერდს გადაახვევს და რუკა მას არ იჭერს; ორი თითი რუკას მართავს. */
    var touch = window.matchMedia('(pointer: coarse)').matches;
    map = L.map(canvas, { dragging: !touch });
    /* ორთო Local-ის ორი ფენაა: საბაზისო z18-ზე ჩერდება, დეტალური blankTile=false-ით z19-ს ითხოვს. z20-ს არცერთი არ ითხოვს. */
    var base = L.tileLayer(ESRI, { maxNativeZoom: 18, maxZoom: 20, attribution: 'Esri World Imagery', referrerPolicy: 'no-referrer' }).addTo(map);
    L.tileLayer(ESRI + '?blankTile=false', { minZoom: 19, maxNativeZoom: 19, maxZoom: 20, referrerPolicy: 'no-referrer' }).addTo(map);
    /* 10 წამში ერთი ფილაც თუ არ ჩაიტვირთა: ნეიტრალური ფონი და ჩუმი შენიშვნა. გეომეტრია გამოსადეგი რჩება. */
    var baseLoaded = false;
    base.on('tileload', function () { baseLoaded = true; baseNote.hidden = true; canvas.classList.remove('is-nobase'); });
    setTimeout(function () { if (!baseLoaded) { baseNote.hidden = false; canvas.classList.add('is-nobase'); } }, 10000);

    var allowed = isV2 ? ROLES.concat(CONTEXT) : ROLES;
    doc.features.filter(function (f) { return allowed.indexOf(f.properties.role) >= 0; }).forEach(function (f) {
      var p = f.properties, t = labelOf(p);
      /* კავშირი: role, ref და პინზე kind ზუსტად უნდა დაემთხვეს */
      var links = refOf(p) ? doc.links.filter(function (l) { return l.role === p.role && l.ref === refOf(p) && (p.role !== 'pin' || (l.code === 'GIS_GAP') === (p.kind === 'gap')); }) : [];
      var o = { role: p.role, p: p, links: links, status: statusOf(links), isPoint: f.geometry.type === 'Point', fillable: /Polygon$/.test(f.geometry.type) };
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
      /* შეხებაზე tooltip ვიწრო რუკაზე იჭრება; იგივე ტექსტი რუკის ქვემოთ ჩანს */
      if (!touch) o.layer.bindTooltip(el('span', {}, t[1] ? [t[0], ' · ', t[1]] : [t[0]]), { sticky: true, className: 'pq-map-tip' });
      o.layer.on('click', function () { pick(o); });
      groups[p.role].addLayer(o.layer);
      objects.push(o);
    });
    var things = objects.filter(function (o) { return o.role !== 'parcel'; });
    var countOf = function (type) { return things.filter(function (o) { return typeOf(o) === type; }).length; };
    var ol = layers.overlap || {}, pl = layers.pin || {};

    /* ფილტრები: ფენა და სტატუსი. ნაკვეთი ყოველთვის ჩანს. */
    function filterInput(group, key, off) {
      var i = el('input', { type: 'checkbox', 'data-layer': group === 'type' ? key : false, 'data-status': group === 'status' ? key : false, checked: !off, disabled: off,
        onchange: function (e) { filter[group][key] = e.target.checked; apply(); } });
      if (!off) inputs.push({ i: i, group: group, key: key });
      return i;
    }
    function layerRow(key, swatch, text, n, state) {
      return el('label', { class: 'pq-map-layer' + (state || !n ? ' is-off' : '') }, [filterInput('type', key, !n), el('i', { class: 'pq-map-sw ' + swatch }), text,
        state ? el('span', { class: 'st', text: state }) : el('span', { class: 'n', text: String(n) })]);
    }
    /* v2-ის ფენა: რაოდენობა და, საჭიროებისას, მიზეზი. ნაწილობრივი ფენა ისევ ჩართვადია. */
    function contextRow(role) {
      var lay = layers[role] || {}, n = countOf(role), state = LAYER_STATES[lay.status] || '';
      if (lay.status === 'limited') return el('label', { class: 'pq-map-layer', 'data-layer-status': 'limited' }, [filterInput('type', role, !n), el('i', { class: 'pq-map-sw ' + role }), LAYER_NAMES[role],
        el('span', { class: 'n', text: n + ' (' + lay.total + '-დან)' })]);
      return layerRow(role, role, LAYER_NAMES[role], n, n ? '' : state);
    }
    var fs = el('fieldset', { class: 'pq-map-layers' }, [el('legend', { text: 'ფენები' }),
      el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', checked: true, disabled: true }), el('i', { class: 'pq-map-sw parcel' }), 'ოქმის ნაკვეთი'])]);
    if (ol.status && ol.status !== 'not_sent') fs.appendChild(layerRow('overlap', 'overlap', 'ზედდებიანი მეზობლები', countOf('overlap'), !countOf('overlap') && bad(ol.status) ? 'ვერ ჩაიტვირთა' : ''));
    if (pl.status && pl.status !== 'not_sent') {
      if (bad(pl.status) && !countOf('pin-overlap') && !countOf('pin-gap')) fs.appendChild(layerRow('pin', 'pin-overlap', 'პინები', 0, 'ვერ ჩაიტვირთა'));
      else {
        fs.appendChild(layerRow('pin-overlap', 'pin-overlap', 'ზედდების პინები', countOf('pin-overlap')));
        fs.appendChild(layerRow('pin-gap', 'pin-gap', 'GAP-ის პინები', countOf('pin-gap')));
      }
    }
    if (isV2) CONTEXT.forEach(function (role) { fs.appendChild(contextRow(role)); });
    fs.appendChild(el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', id: 'pq-map-reg', 'data-layer': 'registered', onchange: function (e) { toggleRegistered(e.target.checked); } }),
      el('i', { class: 'pq-map-sw registered' }), 'რეგისტრირებული ნაკვეთები']));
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
      objects.forEach(function (o) {
        var g = groups[o.role], v = visible(o), has = g.hasLayer(o.layer);
        if (v && !has) g.addLayer(o.layer);
        if (!v && has) g.removeLayer(o.layer);
      });
      order();
      drawLegend();
      objButtons.forEach(function (b) { b.el.parentNode.hidden = !visible(b.o); });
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

    function order() {
      LAYER_ORDER.forEach(function (role) {
        if (role === 'halo') { halo.eachLayer(function (l) { l.bringToFront(); }); return; }
        groups[role].eachLayer(function (l) { if (l.bringToFront) l.bringToFront(); });
      });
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
      if (p.role === 'neighbour') return [['მეზობელი ნაკვეთი', p.cadcode || '—', true]];
      if (p.role === 'building') return [['შენობის ნომერი', p.number || '—'], ['შენობის ID', p.id, true]];
      if (p.role === 'boundary') return [['საზღვრის ტიპი', p.type || '—']];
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

    /* halo ნაკვეთის ქვეშაა და კლიკს არ იჭერს */
    var halo = L.layerGroup();
    objects.filter(function (o) { return o.role === 'parcel'; }).forEach(function (o) {
      L.geoJSON(o.layer.toGeoJSON(), { interactive: false, style: { color: token('--map-halo'), weight: 6, opacity: 0.45, fill: false } }).addTo(halo);
    });
    ['windbreak', 'neighbour', 'boundary', 'building', 'overlap'].forEach(function (role) { groups[role].addTo(map); });
    halo.addTo(map);
    groups.parcel.addTo(map);
    groups.pin.addTo(map);
    map.fitBounds(doc.bounds, { padding: [25, 25], maxZoom: 19, animate: false });

    var legend = el('div', { class: 'pq-map-legend' });
    /* ლეგენდაში მხოლოდ ის, რაც ახლა რუკაზე მართლა ჩანს */
    function drawLegend() {
      var seen = function (type, test) { return objects.some(function (o) { return typeOf(o) === type && visible(o) && (!test || test(o)); }); };
      legend.textContent = '';
      [['parcel', 'ოქმის ნაკვეთი', true], ['neighbour', 'მეზობელი', seen('neighbour')], ['overlap', 'ზედდებიანი მეზობელი', seen('overlap')],
       ['building', 'შენობა', seen('building')], ['boundary', 'საზღვარი', seen('boundary')],
       ['windbreak', 'ქარსაფარი', seen('windbreak', function (o) { return o.p.overlap_m2 == null; })], ['windbreak-overlap', 'ქარსაფართან ზედდება', seen('windbreak', function (o) { return o.p.overlap_m2 != null; })],
       ['pin-overlap', 'ზედდების ადგილი', seen('pin-overlap')], ['pin-gap', 'GAP-ის ადგილი', seen('pin-gap')]].forEach(function (x) {
        if (x[2]) legend.appendChild(el('span', {}, [el('i', { class: 'pq-map-sw ' + x[0] }), x[1]]));
      });
    }
    drawLegend();
    foot.insertBefore(legend, line);
    foot.insertBefore(el('p', { class: 'pq-map-live', text: (isV2 ? 'ნაკვეთი, ზედდებები, პინები, მეზობლები, შენობები, საზღვრები და ქარსაფარი' : 'ნაკვეთი, ზედდებები და პინები') + ' ამ შემოწმების შენახული ნახაზია. ორთოფოტო და რეგისტრირებული ნაკვეთები ცოცხალი გარე ფონია და შეიძლება მიმდინარე მდგომარეობას აჩვენებდეს.' }), line);

    var list = el('ul', { class: 'pq-map-objs', 'aria-label': 'ობიექტები რუკაზე' });
    objects.forEach(function (o) {
      var t = labelOf(o.p), sw = o.role === 'pin' ? 'pin-' + o.p.kind : o.role;
      var b = el('button', { type: 'button', class: 'pq-map-obj', 'aria-pressed': 'false', onclick: function () { pick(o); } }, [
        el('i', { class: 'pq-map-sw ' + sw }),
        el('span', {}, t[1] ? [t[0] + ' · ', el('span', { class: 'mono', text: t[1] })] : [t[0]]),
        o.role === 'parcel' || !inStatus(o) ? null : el('span', { class: 'pq-map-obj-st', text: STATUS_NAMES[o.status] })]);
      objButtons.push({ el: b, o: o });
      list.appendChild(el('li', {}, [b]));
    });
    foot.appendChild(list);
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
    if (isV2) CONTEXT.forEach(function (role) {
      var lay = layers[role] || {};
      if (lay.status === 'limited') note(LAYER_NAMES[role] + ': ნაჩვენებია ' + lay.count + ' (' + lay.total + '-დან).');
      else if (lay.status === 'no_data') note(LAYER_NAMES[role] + ' — ' + LAYER_STATES.no_data + '.');
      else if (LAYER_STATES[lay.status]) note(LAYER_NAMES[role] + ' — ' + LAYER_STATES[lay.status] + '. ეს ავტომატურ FAIL-ს არ ნიშნავს.', true);
    });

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
