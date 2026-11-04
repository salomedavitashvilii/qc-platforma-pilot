/* Pre-QC რუკა (M2.0): preqc.pilot.map.v1 — ნაკვეთი, ზედდებიანი მეზობელი, GAP/overlap პინები.
   ხარვეზთან კავშირი მხოლოდ map.json-ის links-იდანაა. ყველა ტექსტი textContent-ით ჩაიწერება.
   გარე მოთხოვნა არ არის: ფონი თემის ფერია. */
(function () {
  'use strict';
  var panel = document.getElementById('pq-map');
  if (!panel || !panel.dataset.jsonUrl || !window.L) return;
  var body = document.getElementById('pq-map-body');
  var layout = panel.closest('.pq-layout');
  var cards = [].slice.call(layout.querySelectorAll('.pq-finding[data-preqc-code]'));
  var ROLES = ['parcel', 'overlap', 'pin'];
  var reduce = function () { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; };
  var token = function (n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); };
  var codeOf = function (c) { return c.dataset.preqcCode; };
  var bad = function (s) { return s === 'timeout' || s === 'unavailable'; };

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
        if (doc.schema_version !== 'preqc.pilot.map.v1' || !doc.bounds) throw new Error('schema');
        render(doc);
      })
      .catch(failed);
  }

  function labelOf(p) {
    if (p.role === 'parcel') return ['ოქმის ნაკვეთი', p.cadcode];
    if (p.role === 'overlap') return ['ზედდებიანი მეზობელი', p.cadcode + ' · ზედდება ' + p.area + ' მ²'];
    return p.kind === 'gap' ? ['GAP', p.cadcode + ' · ' + p.value + ' სმ'] : ['ზედდების ადგილი', p.cadcode + ' · ' + p.value + ' მ²'];
  }
  function styleOf(role, on) {
    var c = role === 'parcel' ? '--text' : '--crit';
    return { color: token(c), weight: role === 'parcel' ? (on ? 4 : 2.5) : (on ? 3 : 1.5), opacity: 1, fillColor: token(c),
             fillOpacity: role === 'parcel' ? (on ? 0.1 : 0.04) : (on ? 0.22 : 0.1) };
  }

  function render(doc) {
    var map, sel = null, origin = null, objects = [], objButtons = [];
    var layers = doc.layers, on = { overlap: !bad((layers.overlap || {}).status), pin: !bad((layers.pin || {}).status) };
    var groups = { parcel: L.layerGroup(), overlap: L.layerGroup(), pin: L.layerGroup() };
    body.textContent = '';

    function layerRow(k, swatch, text) {
      var s = layers[k];
      if (!s || s.status === 'not_sent') return null;
      var off = bad(s.status);
      return el('label', { class: 'pq-map-layer' + (off ? ' is-off' : '') }, [
        el('input', { type: 'checkbox', 'data-layer': k, checked: !off, disabled: off, onchange: function (e) { on[k] = e.target.checked; toggle(k); } }), swatch, text,
        off ? el('span', { class: 'st', text: 'ვერ ჩაიტვირთა' }) : el('span', { class: 'n', text: s.status === 'limited' ? s.count + ' / ' + s.total : String(s.count) })]);
    }
    var fs = el('fieldset', { class: 'pq-map-layers' }, [el('legend', { text: 'ფენები' }),
      el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', checked: true, disabled: true }), el('i', { class: 'pq-map-sw parcel' }), 'ოქმის ნაკვეთი'])]);
    [layerRow('overlap', el('i', { class: 'pq-map-sw overlap' }), 'ზედდებიანი მეზობლები'),
     layerRow('pin', el('span', {}, [el('i', { class: 'pq-map-sw pin-overlap' }), el('i', { class: 'pq-map-sw pin-gap' })]), 'ზედდებისა და GAP-ის პინები')].forEach(function (r) { if (r) fs.appendChild(r); });
    body.appendChild(fs);

    var canvas = el('div', { class: 'pq-map-canvas', id: 'pq-map-canvas', role: 'region', 'aria-label': 'ნაკვეთის რუკა. იგივე ობიექტები ჩამოთვლილია რუკის ქვემოთ.' });
    var line = el('div', { class: 'pq-map-sel', 'aria-live': 'polite' });
    body.appendChild(canvas); body.appendChild(line);

    /* შეხებაზე ერთი თითი გვერდს გადაახვევს და რუკა მას არ იჭერს; ორი თითი რუკას მართავს. */
    var touch = window.matchMedia('(pointer: coarse)').matches;
    map = L.map(canvas, { zoomSnap: 0.5, attributionControl: false, maxZoom: 22, minZoom: 12, dragging: !touch });
    L.control.scale({ imperial: false, position: 'bottomleft' }).addTo(map);

    doc.features.filter(function (f) { return ROLES.indexOf(f.properties.role) >= 0; }).forEach(function (f) {
      var p = f.properties, t = labelOf(p);
      /* კავშირი: role, ref და პინზე kind ზუსტად უნდა დაემთხვეს */
      var links = doc.links.filter(function (l) { return l.role === p.role && l.ref === p.cadcode && (p.role !== 'pin' || (l.code === 'GIS_GAP') === (p.kind === 'gap')); });
      var o = { role: p.role, p: p, links: links };
      if (p.role === 'pin') {
        var c = f.geometry.coordinates, name = t[0] + ' · ' + t[1];
        o.layer = L.marker([c[1], c[0]], { keyboard: true, title: name, alt: name,
          icon: L.divIcon({ className: 'pq-pin is-' + p.kind, html: '<i></i>', iconSize: [44, 44], iconAnchor: [22, 22] }) });
        /* Leaflet-ის მარკერი Enter-ზე click-ს არ იძახებს */
        o.layer.on('add', function () {
          var e = o.layer.getElement();
          if (e) e.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(o); } });
        });
      } else {
        o.layer = L.geoJSON(f.geometry, { style: styleOf(p.role, false) });
      }
      /* შეხებაზე tooltip ვიწრო რუკაზე იჭრება; იგივე ტექსტი რუკის ქვემოთ ჩანს */
      if (!touch) o.layer.bindTooltip(el('span', {}, [t[0], ' · ', t[1]]), { sticky: true, className: 'pq-map-tip' });
      o.layer.on('click', function () { pick(o); });
      groups[p.role].addLayer(o.layer);
      objects.push(o);
    });

    function toggle(k) { if (on[k]) groups[k].addTo(map); else map.removeLayer(groups[k]); paint(); }
    function isOn(o) { return !!sel && sel.objects.indexOf(o) >= 0; }
    function paint() {
      objects.forEach(function (o) {
        if (o.role === 'pin') { var e = o.layer.getElement(); if (e) e.classList.toggle('is-on', isOn(o)); }
        else o.layer.setStyle(styleOf(o.role, isOn(o)));
      });
      objButtons.forEach(function (b) { b.el.setAttribute('aria-pressed', String(isOn(b.o))); });
      cards.forEach(function (c) {
        var a = !!sel && !!sel.code && codeOf(c) === sel.code;
        c.classList.toggle('is-selected', a);
        var b = c.querySelector('[data-map-code]'); if (b) b.setAttribute('aria-pressed', String(a));
      });
    }
    function frame(list) {
      var b = L.latLngBounds(doc.bounds);                       // ნაკვეთის კონტექსტი კადრში რჩება
      list.forEach(function (o) { if (o.layer.getBounds) b.extend(o.layer.getBounds()); else b.extend(o.layer.getLatLng()); });
      map.fitBounds(b, { padding: [50, 50], maxZoom: 20, animate: !reduce() });
    }
    function describe() {
      line.textContent = '';
      if (!sel) return;
      var shown = sel.objects.filter(function (o) { return o.role !== 'pin'; });   // იგივე ზედდება პინზე აღარ მეორდება
      if (!shown.length) shown = sel.objects;
      var values = shown.map(function (o) { return labelOf(o.p)[1]; }).filter(function (v, i, a) { return a.indexOf(v) === i; });
      line.appendChild(el('span', {}, [el('b', { text: sel.title }), ' · ', el('span', { class: 'mono', text: values.join(', ') })]));
      if (sel.note) line.appendChild(el('span', { class: 'small muted', text: sel.note }));
      if (origin) line.appendChild(el('button', { type: 'button', class: 'pq-act', id: 'pq-map-back', text: '← ბარათზე', onclick: back }));
      line.appendChild(el('button', { type: 'button', class: 'pq-act', text: 'მონიშვნის მოხსნა', onclick: function () { sel = null; origin = null; describe(); paint(); } }));
    }
    function back() {
      if (!origin) return;
      origin.scrollIntoView({ block: 'center', behavior: reduce() ? 'auto' : 'smooth' });
      var b = origin.querySelector('[data-map-code]'); if (b) b.focus({ preventScroll: true });
    }
    function cardsFor(code) { return cards.filter(function (c) { return codeOf(c) === code; }); }
    /* ობიექტიდან: ხარვეზი მხოლოდ links-ით. link-ის გარეშე ობიექტი არცერთ ბარათს არ ეწერება. */
    function pick(o) {
      var code = o.links.length ? o.links[0].code : null;
      if (code && cardsFor(code).length) { pickCode(code, null); return; }
      sel = { objects: [o], title: labelOf(o.p)[0],
              note: o.role === 'parcel' ? '' : code ? 'შესაბამისი ბარათი ამ შემოწმებაში არ არის.' : 'ავტომატური გამოთვლა — ხარვეზს არ უკავშირდება.' };
      origin = null; describe(); paint(); frame([o]);
    }
    /* კავშირი კოდზეა და არა ბარათზე: ერთი კოდის ყველა ბარათი და ყველა ობიექტი ერთად ინიშნება. */
    function pickCode(code, card) {
      var list = objects.filter(function (o) { return o.links.some(function (l) { return l.code === code; }); });
      if (!list.length) return;
      var same = cardsFor(code);
      origin = card || same[0] || null;
      sel = { objects: list, code: code, title: code === 'GIS_GAP' ? 'GAP' : 'ზედდება',
              note: same.length > 1 ? 'ეს კოდი ამ შემოწმებაში ' + same.length + '-ჯერ გვხვდება — ობიექტი კონკრეტულ ბარათს ვერ მივაწერეთ.' : '' };
      describe(); paint(); frame(list);
      if (card) panel.scrollIntoView({ block: 'nearest', behavior: reduce() ? 'auto' : 'smooth' });
    }

    if (on.overlap) groups.overlap.addTo(map);
    groups.parcel.addTo(map);
    if (on.pin) groups.pin.addTo(map);
    map.fitBounds(doc.bounds, { padding: [60, 60], animate: false });

    var list = el('ul', { class: 'pq-map-objs', 'aria-label': 'ობიექტები რუკაზე' });
    objects.forEach(function (o) {
      var t = labelOf(o.p), sw = o.role === 'pin' ? 'pin-' + o.p.kind : o.role;
      var b = el('button', { type: 'button', class: 'pq-map-obj', 'aria-pressed': 'false', onclick: function () { pick(o); } }, [el('i', { class: 'pq-map-sw ' + sw }), el('span', {}, [t[0] + ' · ', el('span', { class: 'mono', text: t[1] })])]);
      objButtons.push({ el: b, o: o });
      list.appendChild(el('li', {}, [b]));
    });
    body.appendChild(list);

    function note(text, warn) { body.appendChild(el('p', { class: 'pq-map-note' + (warn ? ' is-warn' : ''), text: text })); }
    if (touch) note('რუკის გადასაადგილებლად გამოიყენეთ ორი თითი ან ზემოთ ჩამოთვლილი ობიექტები.');
    if (doc.status === 'core') note((layers.pin || {}).status !== 'ok' ? 'ნაჩვენებია ნაკვეთი და ზედდებები; ზუსტი პინები ვერ მივიღეთ.' : 'რუკის მონაცემი ნაწილობრივ მივიღეთ.', true);
    else {
      var failedLayers = [];
      if (bad((layers.overlap || {}).status)) failedLayers.push('ზედდებიანი მეზობლები');
      if (bad((layers.pin || {}).status)) failedLayers.push('პინები');
      if (failedLayers.length) note(failedLayers.join(' და ') + ' ვერ ჩაიტვირთა. ეს ავტომატურ FAIL-ს არ ნიშნავს.', true);
    }
    if ((layers.overlap || {}).status === 'limited') note('ნაჩვენებია უახლოესი ' + layers.overlap.count + ' ზედდებიანი მეზობელი (' + layers.overlap.total + '-დან).');
    if ((layers.pin || {}).status === 'limited') note('ნაჩვენებია ' + layers.pin.count + ' პინი (' + layers.pin.total + '-დან).');
    note('რუკა შენახულ ნახაზს აჩვენებს. ფონური სურათი და გარე ფენა არ გამოიყენება.');

    /* ღილაკი: კოდი links-შია და მისი ობიექტი მართლა არსებობს. სხვა შემთხვევაში არ ჩანს. */
    cards.forEach(function (c) {
      var code = codeOf(c);
      if (!objects.some(function (o) { return o.links.some(function (l) { return l.code === code; }); })) return;
      var acts = c.querySelector('.pq-card-acts');
      if (!acts) { acts = el('div', { class: 'pq-card-acts' }); c.querySelector('.pq-codes').appendChild(acts); }
      acts.appendChild(el('button', { type: 'button', class: 'pq-act', 'data-map-code': code, 'aria-pressed': 'false', text: 'რუკაზე ჩვენება', onclick: function () { pickCode(code, c); } }));
    });
    new MutationObserver(paint).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }
  load();
})();
