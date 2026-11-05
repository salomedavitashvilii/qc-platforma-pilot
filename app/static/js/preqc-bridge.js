/* QC ჩანაწერი → Pre-QC (Admin): ბმული ჩნდება მხოლოდ არსებული გვერდების პასუხით.
   ნომერი: /preqc/validator/{id} და მისი კავშირის მდგომარეობა. ნაკვეთი: map.json-ის parcel cadcode = ჩანაწერის cadcode.
   მხოლოდ დადასტურებულ ნაკვეთზე ჩანს რუკა და F2. F2-ის ტექსტი აქ არ მოითხოვება: ის Pre-QC გვერდზე ღილაკით იხსნება. */
(function () {
  'use strict';
  var box = document.getElementById('pq-bridge');
  if (!box || !box.dataset.probeUrl) return;
  var body = document.getElementById('pq-bridge-body');
  var url = box.dataset.probeUrl;
  var STATUS = ['fail', 'warn', 'review', 'pass', 'unknown'];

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
  function show(state, title, text, retry) {
    box.dataset.state = state;
    body.textContent = '';
    body.appendChild(el('div', { class: 'pq-bridge-state', role: 'status' }, [el('b', { text: title }), text ? el('span', { text: text }) : null,
      retry ? el('button', { type: 'button', class: 'pq-act', id: 'pq-bridge-retry', text: 'თავიდან ცდა', onclick: load }) : null]));
  }
  function problem(r) {
    if (r.redirected) { show('session', 'სესია დასრულდა', 'შედით სისტემაში თავიდან.'); return true; }
    if (r.status === 403) { show('denied', 'Pre-QC-ის ნახვის უფლება არ გაქვთ', ''); return true; }
    return false;
  }
  function failed() { show('error', 'Pre-QC-ის კავშირი ვერ შემოწმდა', 'დანარჩენი გვერდი მუშაობს.', true); }

  function result(state, info, note, extra) {
    box.dataset.state = state;
    body.textContent = '';
    var tag = STATUS.indexOf(info.status) >= 0 ? el('span', { class: 'tag pq-status pq-' + info.status, text: info.label }) : null;
    body.appendChild(el('div', { class: 'pq-bridge-head' }, [tag, info.checked ? el('span', { class: 'small muted', text: 'უახლესი შემოწმება · ' + info.checked }) : null]));
    body.appendChild(el('p', { class: 'pq-bridge-note', text: note }));
    body.appendChild(el('div', { class: 'pq-card-acts' }, [el('a', { class: 'pq-act', id: 'pq-bridge-open', href: url, text: 'Pre-QC შედეგის ნახვა' })].concat(extra || [])));
  }
  function confirmed(info, f2) {
    var links = [el('a', { class: 'pq-act', id: 'pq-bridge-map', href: url + '#pq-map', text: 'რუკის გახსნა' })];
    if (f2) links.push(el('a', { class: 'pq-act', id: 'pq-bridge-f2', href: url + '#pq-f2', text: 'F2-ის გახსნა' }));
    result('confirmed', info, 'ოქმის ნომერი და ნაკვეთის საკადასტრო კოდი ემთხვევა.' + (f2 ? ' F2-ის ტექსტი Pre-QC გვერდზე ღილაკით იხსნება და ნახვა აუდიტში აღირიცხება.' : ''), links);
  }
  function numberOnly(info, why) {
    result('number', info, 'ოქმის ნომრით დაემთხვა, მაგრამ ' + why + ' ამიტომ რუკა და F2 აქედან არ იხსნება.');
  }
  function mismatch() {
    show('mismatch', 'Pre-QC ბმული არ ჩანს', 'Pre-QC-ის მონაცემი ამ ჩანაწერს არ ემთხვევა. შედეგი ადმინისტრატორმა Pre-QC სიიდან უნდა გადაამოწმოს.');
  }

  function verify(jsonUrl, info, f2) {
    return fetch(jsonUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } }).then(function (r) {
      if (problem(r)) return;
      if (!r.ok) { numberOnly(info, 'რუკის მონაცემი ვერ წავიკითხეთ და ნაკვეთი ვერ დადასტურდა,'); return; }
      return r.json().then(function (doc) {
        var parcels = /^preqc\.pilot\.map\.v[12]$/.test(doc.schema_version) ? doc.features.filter(function (f) { return f.properties.role === 'parcel'; }) : [];
        if (parcels.length !== 1) numberOnly(info, 'რუკის მონაცემი ვერ წავიკითხეთ და ნაკვეთი ვერ დადასტურდა,');
        else if (!box.dataset.cadcode) numberOnly(info, 'ჩანაწერს საკადასტრო კოდი არ აქვს,');
        else if (parcels[0].properties.cadcode === box.dataset.cadcode) confirmed(info, f2);
        else mismatch();
      });
    });
  }
  function read(html) {
    var page = new DOMParser().parseFromString(html, 'text/html');   // მხოლოდ კითხვა: DOMParser სკრიპტს არ ასრულებს
    var sec = page.getElementById('preqc-validation');
    if (!sec) throw new Error('page');
    if (sec.dataset.linkKind !== 'unique') {
      show('ambiguous', 'Pre-QC ბმული არ ჩანს', 'ეს ოქმის ნომერი რამდენიმე ჩანაწერს აქვს, ამიტომ შედეგი ავტომატურად არ უკავშირდება.');
      return null;
    }
    if (sec.dataset.latestProtocol !== box.dataset.protocol) { mismatch(); return null; }
    var map = page.getElementById('pq-map'), f2 = page.getElementById('pq-f2'), time = sec.querySelector('time');
    var info = { status: sec.dataset.latestStatus, label: sec.dataset.latestStatusLabel, checked: time ? time.textContent.trim() : '' };
    var hasF2 = !!(f2 && f2.dataset.revealUrl), jsonUrl = map ? map.dataset.jsonUrl : '';
    if (jsonUrl && jsonUrl.indexOf('/preqc/received/') === 0) return verify(jsonUrl, info, hasF2);
    numberOnly(info, 'რუკა არ ახლავს და ნაკვეთი ვერ დადასტურდა,');
    return null;
  }
  function load() {
    box.dataset.state = 'loading';
    body.textContent = '';
    body.appendChild(el('div', { class: 'pq-bridge-state pq-bridge-skel', role: 'status', 'aria-busy': 'true', text: 'Pre-QC-ის კავშირი მოწმდება…' }));
    fetch(url, { credentials: 'same-origin', headers: { Accept: 'text/html' } })
      .then(function (r) {
        if (problem(r)) return null;
        if (r.status === 404) { show('empty', 'Pre-QC შედეგი არ არის', 'ამ ჩანაწერის ოქმის ნომერზე Validator-ის შედეგი არ მიღებულა.'); return null; }
        if (!r.ok) throw new Error('http');
        return r.text().then(read);
      })
      .catch(failed);
  }
  load();
})();
