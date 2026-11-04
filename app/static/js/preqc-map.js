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
  var cardsFor = function (code) { return cards.filter(function (c) { return codeOf(c) === code; }); };
  /* ფერი მხოლოდ არსებული მონაცემიდანაა: ნაკვეთს ოქმის სტატუსი, ობიექტს links-ით დაკავშირებული ბარათის შედეგი. */
  var COLORS = { fail: '--crit', warn: '--warn-ink', review: '--info-ink', unknown: '--muted', pass: '--good-ink', none: '--text-2' };
  var STATUSES = ['fail', 'warn', 'unknown', 'pass', 'none'];
  var STATUS_NAMES = { fail: 'FAIL', warn: 'WARN', unknown: 'UNKNOWN', pass: 'PASS', none: 'კავშირის გარეშე' };
  var parcelStatus = panel.dataset.resultStatus;
  var parcelClass = COLORS[parcelStatus] ? ' pq-c-' + parcelStatus : '';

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
  function statusOf(links) {
    var found = [];
    links.forEach(function (l) { cardsFor(l.code).forEach(function (c) { found.push(c.dataset.preqcOutcome); }); });
    return STATUSES.filter(function (s) { return found.indexOf(s) >= 0; })[0] || 'none';
  }
  function styleOf(o, on) {
    if (o.role === 'parcel') {
      var pc = token(COLORS[parcelStatus] || '--text');
      return { color: pc, weight: on ? 4 : 2.5, opacity: 1, fillColor: pc, fillOpacity: on ? 0.1 : 0.04 };
    }
    var c = token(COLORS[o.status]);
    return { color: c, weight: on ? 3 : 1.5, opacity: 1, fillColor: c, fillOpacity: on ? 0.22 : 0.1, dashArray: o.status === 'none' ? '6 5' : null };
  }
  function typeOf(o) { return o.role === 'pin' ? 'pin-' + o.p.kind : o.role; }

  function render(doc) {
    var map, sel = null, origin = null, objects = [], objButtons = [], inputs = [], emptyBox = null;
    var layers = doc.layers;
    var filter = { type: { overlap: true, 'pin-overlap': true, 'pin-gap': true }, status: {} };
    STATUSES.forEach(function (s) { filter.status[s] = true; });
    var groups = { parcel: L.layerGroup(), overlap: L.layerGroup(), pin: L.layerGroup() };
    var visible = function (o) { return o.role === 'parcel' || (filter.type[typeOf(o)] && filter.status[o.status]); };
    body.textContent = '';

    var filters = el('div', { class: 'pq-map-filters' });
    var tools = el('div', { class: 'pq-map-tools' });
    var canvas = el('div', { class: 'pq-map-canvas', id: 'pq-map-canvas', role: 'region', 'aria-label': 'ნაკვეთის რუკა. იგივე ობიექტები ჩამოთვლილია რუკის ქვემოთ.' });
    var line = el('div', { class: 'pq-map-sel', 'aria-live': 'polite' });
    [filters, tools, canvas, line].forEach(function (n) { body.appendChild(n); });

    /* შეხებაზე ერთი თითი გვერდს გადაახვევს და რუკა მას არ იჭერს; ორი თითი რუკას მართავს. */
    var touch = window.matchMedia('(pointer: coarse)').matches;
    map = L.map(canvas, { zoomSnap: 0.5, attributionControl: false, maxZoom: 22, minZoom: 12, dragging: !touch });
    L.control.scale({ imperial: false, position: 'bottomleft' }).addTo(map);

    doc.features.filter(function (f) { return ROLES.indexOf(f.properties.role) >= 0; }).forEach(function (f) {
      var p = f.properties, t = labelOf(p);
      /* კავშირი: role, ref და პინზე kind ზუსტად უნდა დაემთხვეს */
      var links = doc.links.filter(function (l) { return l.role === p.role && l.ref === p.cadcode && (p.role !== 'pin' || (l.code === 'GIS_GAP') === (p.kind === 'gap')); });
      var o = { role: p.role, p: p, links: links, status: statusOf(links) };
      if (p.role === 'pin') {
        var c = f.geometry.coordinates, name = t[0] + ' · ' + t[1] + ' · ' + STATUS_NAMES[o.status];
        o.layer = L.marker([c[1], c[0]], { keyboard: true, title: name, alt: name,
          icon: L.divIcon({ className: 'pq-pin is-' + p.kind + ' pq-c-' + o.status, html: '<i></i>', iconSize: [44, 44], iconAnchor: [22, 22] }) });
        /* Leaflet-ის მარკერი Enter-ზე click-ს არ იძახებს */
        o.layer.on('add', function () {
          var e = o.layer.getElement();
          if (e) e.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(o); } });
          if (e) e.classList.toggle('is-on', isOn(o));
        });
      } else {
        o.layer = L.geoJSON(f.geometry, { style: styleOf(o, false) });
      }
      /* შეხებაზე tooltip ვიწრო რუკაზე იჭრება; იგივე ტექსტი რუკის ქვემოთ ჩანს */
      if (!touch) o.layer.bindTooltip(el('span', {}, [t[0], ' · ', t[1]]), { sticky: true, className: 'pq-map-tip' });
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
    var fs = el('fieldset', { class: 'pq-map-layers' }, [el('legend', { text: 'ფენები' }),
      el('label', { class: 'pq-map-layer' }, [el('input', { type: 'checkbox', checked: true, disabled: true }), el('i', { class: 'pq-map-sw parcel' + parcelClass }), 'ოქმის ნაკვეთი'])]);
    if (ol.status && ol.status !== 'not_sent') fs.appendChild(layerRow('overlap', 'overlap', 'ზედდებიანი მეზობლები', countOf('overlap'), !countOf('overlap') && bad(ol.status) ? 'ვერ ჩაიტვირთა' : ''));
    if (pl.status && pl.status !== 'not_sent') {
      if (bad(pl.status) && !countOf('pin-overlap') && !countOf('pin-gap')) fs.appendChild(layerRow('pin', 'pin-overlap', 'პინები', 0, 'ვერ ჩაიტვირთა'));
      else {
        fs.appendChild(layerRow('pin-overlap', 'pin-overlap', 'ზედდების პინები', countOf('pin-overlap')));
        fs.appendChild(layerRow('pin-gap', 'pin-gap', 'GAP-ის პინები', countOf('pin-gap')));
      }
    }
    filters.appendChild(fs);
    var present = STATUSES.filter(function (s) { return things.some(function (o) { return o.status === s; }); });
    if (present.length) {
      var st = el('fieldset', { class: 'pq-map-layers pq-map-statuses' }, [el('legend', { text: 'სტატუსი' })]);
      present.forEach(function (s) {
        st.appendChild(el('label', { class: 'pq-map-layer' }, [filterInput('status', s, false), el('span', { class: 'tag' + (s === 'none' ? '' : ' pq-status pq-' + s), text: STATUS_NAMES[s] }),
          el('span', { class: 'n', text: String(things.filter(function (o) { return o.status === s; }).length) })]));
      });
      filters.appendChild(st);
    }
    var clearBtn = el('button', { type: 'button', class: 'pq-act', id: 'pq-map-clear', hidden: 'hidden', text: 'ფილტრების გასუფთავება', onclick: clearFilters });
    tools.appendChild(el('button', { type: 'button', class: 'pq-act', id: 'pq-map-fit', text: 'მთელი ხედი', onclick: function () { frame(objects.filter(visible)); } }));
    tools.appendChild(clearBtn);

    function clearFilters() {
      inputs.forEach(function (x) { filter[x.group][x.key] = true; });
      apply();
    }
    function apply() {
      inputs.forEach(function (x) { x.i.checked = filter[x.group][x.key]; });
      clearBtn.hidden = inputs.every(function (x) { return x.i.checked; });
      objects.forEach(function (o) {
        var g = groups[o.role], v = visible(o), has = g.hasLayer(o.layer);
        if (v && !has) { g.addLayer(o.layer); if (o.role === 'overlap') o.layer.bringToBack(); }   // ნაკვეთი მეზობელს ზემოთ რჩება
        if (!v && has) g.removeLayer(o.layer);
      });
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

    function isOn(o) { return !!sel && sel.objects.indexOf(o) >= 0; }
    function paint() {
      objects.forEach(function (o) {
        if (o.role === 'pin') { var e = o.layer.getElement(); if (e) e.classList.toggle('is-on', isOn(o)); }
        else o.layer.setStyle(styleOf(o, isOn(o)));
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
    function detailRows(o) {
      var p = o.p;
      if (p.role === 'parcel') return [['საკადასტრო კოდი', p.cadcode, true], ['შემოწმების სტატუსი', panel.dataset.resultLabel || '—'],
        ['ობიექტები რუკაზე', 'ზედდებიანი მეზობელი: ' + countOf('overlap') + ' · პინი: ' + (countOf('pin-overlap') + countOf('pin-gap'))]];
      if (p.role === 'overlap') return [['მეზობელი ნაკვეთი', p.cadcode, true], ['ზედდების ფართობი', p.area + ' მ²']];
      return p.kind === 'gap' ? [['მეზობელი ნაკვეთი', p.cadcode, true], ['GAP', p.value + ' სმ']] : [['მეზობელი ნაკვეთი', p.cadcode, true], ['ზედდების ფართობი', p.value + ' მ²']];
    }
    function statusTag() {
      var first = sel.objects[0];
      if (first.role === 'parcel') return panel.dataset.resultLabel ? el('span', { class: 'tag' + (parcelClass ? ' pq-status pq-' + parcelStatus : ''), text: panel.dataset.resultLabel }) : null;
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
      acts.appendChild(el('button', { type: 'button', class: 'pq-act', text: 'მონიშვნის მოხსნა', onclick: function () { sel = null; origin = null; describe(); paint(); } }));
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
      var code = o.links.length ? o.links[0].code : null;
      if (code && cardsFor(code).length) pickCode(code, null, o);
      else {
        sel = { objects: [o], title: labelOf(o.p)[0],
                note: o.role === 'parcel' ? 'ფერი ოქმის საერთო სტატუსს აჩვენებს და ნაკვეთის კონკრეტულ ხარვეზს არ ნიშნავს.' : code ? 'შესაბამისი ბარათი ამ შემოწმებაში არ არის.' : 'ავტომატური გამოთვლა — ხარვეზს არ უკავშირდება.' };
        origin = null; reveal([o]); frame([o]);
      }
      line.scrollIntoView({ block: 'nearest', behavior: reduce() ? 'auto' : 'smooth' });
    }
    /* კავშირი კოდზეა და არა ბარათზე: ერთი კოდის ყველა ბარათი და ყველა ობიექტი ერთად ინიშნება. */
    function pickCode(code, card, first) {
      var list = objects.filter(function (o) { return o.links.some(function (l) { return l.code === code; }); });
      if (!list.length) return;
      if (first) list = [first].concat(list.filter(function (o) { return o !== first; }));   // არჩეული ობიექტი დეტალებში პირველია
      var same = cardsFor(code);
      origin = card || same[0] || null;
      sel = { objects: list, code: code, title: code === 'GIS_GAP' ? 'GAP' : 'ზედდება',
              note: same.length > 1 ? 'ეს კოდი ამ შემოწმებაში ' + same.length + '-ჯერ გვხვდება — ობიექტი კონკრეტულ ბარათს ვერ მივაწერეთ.' : '' };
      reveal(list); frame(list);
      if (card) panel.scrollIntoView({ block: 'nearest', behavior: reduce() ? 'auto' : 'smooth' });
    }

    groups.overlap.addTo(map);
    groups.parcel.addTo(map);
    groups.pin.addTo(map);
    map.fitBounds(doc.bounds, { padding: [60, 60], animate: false });

    var list = el('ul', { class: 'pq-map-objs', 'aria-label': 'ობიექტები რუკაზე' });
    objects.forEach(function (o) {
      var t = labelOf(o.p), sw = o.role === 'pin' ? 'pin-' + o.p.kind : o.role;
      var b = el('button', { type: 'button', class: 'pq-map-obj', 'aria-pressed': 'false', onclick: function () { pick(o); } }, [
        el('i', { class: 'pq-map-sw ' + sw + (o.role === 'parcel' ? parcelClass : ' pq-c-' + o.status) }),
        el('span', {}, [t[0] + ' · ', el('span', { class: 'mono', text: t[1] })]),
        o.role === 'parcel' ? null : el('span', { class: 'pq-map-obj-st', text: STATUS_NAMES[o.status] })]);
      objButtons.push({ el: b, o: o });
      list.appendChild(el('li', {}, [b]));
    });
    body.appendChild(list);
    emptyBox = el('div', { class: 'pq-map-state pq-map-empty', role: 'status', hidden: 'hidden' }, [el('b', { text: 'ამ ფილტრით ობიექტი არ არის' }), el('span', { text: 'ოქმის ნაკვეთი რუკაზე რჩება.' }),
      el('button', { type: 'button', class: 'pq-act', text: 'ფილტრების გასუფთავება', onclick: clearFilters })]);
    body.appendChild(emptyBox);
    describe();

    function note(text, warn) { body.appendChild(el('p', { class: 'pq-map-note' + (warn ? ' is-warn' : ''), text: text })); }
    if (touch) note('რუკის გადასაადგილებლად გამოიყენეთ ორი თითი ან ზემოთ ჩამოთვლილი ობიექტები.');
    if (!things.length && !bad(ol.status) && !bad(pl.status)) note('ამ რუკას ზედდებიანი მეზობელი და პინი არ ახლავს.');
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
    /* QC ჩანაწერიდან მოსვლისას: ბარათების ღილაკებმა და რუკამ გვერდი ჩასვლის შემდეგ გაზარდეს */
    if (location.hash === '#pq-map') panel.scrollIntoView();
  }
  load();
})();
