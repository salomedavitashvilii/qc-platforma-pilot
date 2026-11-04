/* Pre-QC F2 (Admin): სრული ორიგინალი ტექსტი მხოლოდ მოთხოვნისას, POST-ით (Backend ნახვას აუდიტში წერს).
   ტექსტი მხოლოდ textContent-ით ჩაიწერება და არ იჭრება; ატრიბუტში, URL-სა და ბრაუზერის საცავში არ ინახება.
   F2 მთლიან ოქმს ეკუთვნის: Backend კონკრეტულ ხარვეზთან კავშირს არ აწვდის, ამიტომ UI მას არ ადგენს. */
(function () {
  'use strict';
  var panel = document.getElementById('pq-f2');
  if (!panel || !panel.dataset.revealUrl) return;
  var body = document.getElementById('pq-f2-body');
  var url = panel.dataset.revealUrl;
  var layout = panel.closest('.pq-layout');
  var initial = [].slice.call(body.childNodes);
  var drawer = null, opener = null, request = 0;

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
  var num = function (n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ' '); };

  /* NUL და წყვილის გარეშე surrogate მხოლოდ ჩვენებისას იცვლება ნიშნით; მიღებული ტექსტი არ იცვლება. */
  function displayText(t) {
    var out = '', i = 0;
    while (i < t.length) {
      var c = t.charCodeAt(i);
      if (c === 0) { out += '␀'; i += 1; continue; }
      if (c >= 0xD800 && c <= 0xDBFF && i + 1 < t.length && t.charCodeAt(i + 1) >= 0xDC00 && t.charCodeAt(i + 1) <= 0xDFFF) { out += t.slice(i, i + 2); i += 2; continue; }
      if (c >= 0xD800 && c <= 0xDFFF) { out += '⟨U+' + c.toString(16).toUpperCase() + '⟩'; i += 1; continue; }
      out += t.charAt(i); i += 1;
    }
    return out;
  }

  var MESSAGES = {
    denied: 'F2-ის ტექსტის ნახვის უფლება არ გაქვთ.',
    missing: 'F2-ის ტექსტი ვერ მოიძებნა.',
    audit: 'ნახვა აუდიტში ვერ აღირიცხა, ამიტომ ტექსტი არ ჩანს. სცადეთ თავიდან.',
    session: 'სესია დასრულდა. შედით სისტემაში თავიდან.',
    empty: 'F2 ცარიელია.',
    absent: 'Validator-მა F2 არ გადმოსცა.',
    error: 'F2 ვერ ჩაიტვირთა. დანარჩენი გვერდი მუშაობს.'
  };
  var RETRY = { audit: true, error: true };

  /* რეალური მოთხოვნა: ყოველი გახსნა ახალი POST-ია, პასუხი არსად ინახება. */
  function reveal() {
    return fetch(url, { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } })
      .then(function (r) {
        if (r.redirected) return { problem: 'session' };
        if (r.status === 403) return { problem: 'denied' };
        if (r.status === 404) return { problem: 'missing' };
        if (r.status === 503) return { problem: 'audit' };
        if (!r.ok) return { problem: 'error' };
        return r.json().then(function (d) {
          if (d.state === 'empty' || d.state === 'absent') return { problem: d.state };
          if (d.state !== 'present' || typeof d.text !== 'string') return { problem: 'error' };
          return { doc: d };
        });
      })
      .catch(function () { return { problem: 'error' }; });
  }

  function skeleton() { return el('div', { class: 'pq-f2-skel', role: 'status', 'aria-busy': 'true', 'aria-label': 'F2 იტვირთება' }, [el('i'), el('i'), el('i')]); }
  function textBlock(doc, id) {
    return el('div', { class: 'pq-f2-text', id: id, lang: 'ka', tabindex: '0', role: 'region', 'aria-label': 'F2 შენიშვნის სრული ტექსტი', text: displayText(doc.text) });
  }
  function meta(doc, actions) {
    return el('div', { class: 'pq-f2-meta' }, [el('span', { text: num(doc.char_count) + ' სიმბოლო · ორიგინალი, შემოკლებისა და ცვლილების გარეშე' }),
      doc.nul_count || doc.surrogate_count ? el('span', { id: 'pq-f2-special', text: 'ტექსტი შეიცავს სპეციალურ სიმბოლოებს, ისინი ნიშნით ჩანს.' }) : null].concat(actions || []));
  }
  function message(problem, retry) {
    return el('div', { class: 'pq-f2-state', role: 'status' }, [MESSAGES[problem], RETRY[problem] ? ' ' : null,
      RETRY[problem] ? el('button', { type: 'button', class: 'pq-act', id: 'pq-f2-retry', text: 'თავიდან ცდა', onclick: retry }) : null]);
  }

  /* გვერდის ბლოკი */
  function resetPanel() {
    request += 1;
    body.textContent = '';
    initial.forEach(function (n) { body.appendChild(n); });
  }
  function loadPanel() {
    var id = ++request;
    body.textContent = '';
    body.appendChild(skeleton());
    reveal().then(function (res) {
      if (id !== request) return;
      body.textContent = '';
      if (res.problem) { body.appendChild(message(res.problem, loadPanel)); return; }
      body.appendChild(textBlock(res.doc, 'pq-f2-text'));
      body.appendChild(meta(res.doc, [
        el('button', { type: 'button', class: 'pq-act', id: 'pq-f2-full', text: 'გაშლილად წაკითხვა', onclick: function (e) { openDrawer(null, e.currentTarget); } }),
        el('button', { type: 'button', class: 'pq-act', id: 'pq-f2-hide', text: 'ტექსტის დამალვა', onclick: function () { resetPanel(); document.getElementById('pq-f2-load').focus({ preventScroll: true }); } })]));
      document.getElementById('pq-f2-text').focus({ preventScroll: true });
    });
  }
  document.getElementById('pq-f2-load').addEventListener('click', loadPanel);
  /* QC ჩანაწერიდან მოსვლისას ფოკუსი ღილაკზეა; ტექსტი მხოლოდ დაჭერით მოდის */
  if (location.hash === '#pq-f2') window.addEventListener('load', function () { setTimeout(function () { var b = document.getElementById('pq-f2-load'); if (b) b.focus(); }, 0); });

  /* გვერდითი პანელი: ბარათი ხილული რჩება, ტელეფონზე მთელ ეკრანზე იხსნება */
  function closeDrawer() {
    if (!drawer) return;
    drawer.remove(); drawer = null;                                // ტექსტი DOM-ში დამალულად არ რჩება
    [].forEach.call(document.querySelectorAll('.pq-finding.is-f2'), function (c) { c.classList.remove('is-f2'); });
    if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
  }
  function fillDrawer(d, slot) {
    slot.textContent = '';
    slot.appendChild(skeleton());
    reveal().then(function (res) {
      if (d !== drawer) return;
      slot.textContent = '';
      if (res.problem) { slot.appendChild(el('div', { class: 'pq-f2-drawer-msg' }, [message(res.problem, function () { fillDrawer(d, slot); })])); return; }
      slot.appendChild(textBlock(res.doc, 'pq-f2-d-text'));
      slot.appendChild(meta(res.doc));
    });
  }
  function openDrawer(card, from) {
    closeDrawer();
    opener = from;
    var code = card ? card.querySelector('.code') : null, name = card ? card.querySelector('.pq-name') : null;
    var h = el('h2', { id: 'pq-f2-d', tabindex: '-1', text: 'F2 — მთლიანი შენიშვნა' });
    var slot = el('div', { class: 'pq-f2-slot' });
    drawer = el('aside', { class: 'pq-f2-drawer', id: 'pq-f2-drawer', role: 'dialog', 'aria-modal': 'false', 'aria-labelledby': 'pq-f2-d' }, [
      el('header', {}, [h,
        card ? el('div', { class: 'sub', text: 'ბარათი: ' + (code ? code.textContent + ' · ' : '') + (name ? name.textContent : '') }) : null,
        card ? el('div', { class: 'sub', text: 'F2 ოქმის მთლიანი შენიშვნაა. ამ ხარვეზთან ავტომატური კავშირი არ არის დადგენილი.' }) : null,
        el('button', { type: 'button', class: 'pq-f2-x', id: 'pq-f2-x', 'aria-label': 'F2-ის დახურვა', text: '×', onclick: closeDrawer })]), slot]);
    document.body.appendChild(drawer);
    if (card) {
      card.classList.add('is-f2');
      /* პანელი ბარათს არ ფარავს: სიგანე ბარათის მარჯვენა კიდიდან ითვლება (დინამიკური მნიშვნელობა, DESIGN წესი 1) */
      var free = window.innerWidth - card.getBoundingClientRect().right - 8;
      if (free >= 360) drawer.style.setProperty('--w', Math.min(free, 680) + 'px');
    }
    h.focus({ preventScroll: true });
    fillDrawer(drawer, slot);
  }
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && drawer) closeDrawer(); });
  window.addEventListener('pagehide', function () { opener = null; closeDrawer(); resetPanel(); });

  /* ბარათის ღილაკი: PASS-ზე არ ჩანს. ღილაკი ხარვეზთან კავშირს არ ამტკიცებს. */
  [].forEach.call(layout.querySelectorAll('.pq-finding[data-preqc-code]'), function (c) {
    if (c.getAttribute('data-preqc-outcome') === 'pass') return;
    var acts = c.querySelector('.pq-card-acts');
    if (!acts) { acts = el('div', { class: 'pq-card-acts' }); c.querySelector('.pq-codes').appendChild(acts); }
    acts.appendChild(el('button', { type: 'button', class: 'pq-act', 'data-f2-open': c.dataset.preqcCode, text: 'F2-ის ნახვა', onclick: function (e) { openDrawer(c, e.currentTarget); } }));
  });
})();
