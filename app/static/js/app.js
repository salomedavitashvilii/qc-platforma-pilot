/* NAPR QC — ინტერფეისის მცირე დამხმარეები (ჩარჩოს გარეშე). */
(function () {
  'use strict';

  // ── მწკრივზე დაწკაპუნება → ბარათი ─────────────────────────────
  document.addEventListener('click', function (e) {
    const tr = e.target.closest('tr[data-href]');
    if (!tr) return;
    if (e.target.closest('a, button, input, select, label, textarea')) return;
    if (e.ctrlKey || e.metaKey) { window.open(tr.dataset.href, '_blank'); return; }
    window.location = tr.dataset.href;
  });

  // ── დადასტურება საშიშ მოქმედებაზე ─────────────────────────────
  document.addEventListener('click', function (e) {
    // data-require="<ველი>": ცარიელ ველზე — შეცდომა ველთან, დადასტურება არ ჩანს (სერვერი მაინც ამოწმებს)
    const r = e.target.closest('[data-require]');
    if (r) {
      const f = document.querySelector(r.dataset.require), err = document.querySelector(r.dataset.requireErr || '');
      const empty = !!f && !f.value.trim();
      if (err) err.hidden = !empty;
      if (f) f.setAttribute('aria-invalid', empty ? 'true' : 'false');
      if (empty) { e.preventDefault(); f.focus(); return; }
    }
    const b = e.target.closest('[data-confirm]');
    if (b && !window.confirm(b.dataset.confirm)) { e.preventDefault(); }
  });

  // სწრაფი ნახვიდან „ამზომველთან დაბრუნება“ (#c-m): სრულ ბარათზე ფოკუსი მენეჯრის კომენტარზე
  if (location.hash === '#c-m') {
    const cm = document.getElementById('c-m');
    if (cm) { cm.focus({ preventScroll: true }); cm.scrollIntoView({ block: 'center' }); }
  }

  // ── ჩეკბოქსი რთავს ღილაკს (data-arms="<ღილაკის id>"; HTMX-ით ჩატვირთულზეც) ──
  document.addEventListener('change', function (e) {
    const c = e.target.closest('input[type=checkbox][data-arms]');
    const b = c && document.getElementById(c.dataset.arms);
    if (b) b.disabled = !c.checked;
  });

  // ── ფილტრები ტელეფონზე ჩაკეცილია (ღილაკი CSS-ით მხოლოდ ვიწრო ეკრანზე ჩანს) ──
  function initFilterToggles() {
    document.querySelectorAll('form.filters, .filter-form > .filters').forEach(function (f) {
      if (f.dataset.toggle || f.classList.contains('always-open')) return;
      f.dataset.toggle = '1';
      const active = Array.prototype.filter.call(
        f.querySelectorAll('input:not([type=hidden]):not([type=checkbox]), select:not([data-nocount])'),
        function (e) { return e.value; }).length;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-ghost filters-toggle';
      b.setAttribute('aria-expanded', 'false');
      b.textContent = 'ფილტრები' + (active ? ' · ' + active + ' აქტიური' : '');
      b.addEventListener('click', function () {
        const open = f.classList.toggle('open');
        b.setAttribute('aria-expanded', open ? 'true' : 'false');
      });
      f.addEventListener('submit', function () {
        if (getComputedStyle(b).display === 'none') return;
        f.classList.remove('open');
        b.setAttribute('aria-expanded', 'false');
      });
      f.parentNode.insertBefore(b, f);
    });
  }
  initFilterToggles();

  // ── სენსორულ ეკრანზე ცხრილის ჩეკბოქსი მთელი უჯრიდან ინიშნება ──────
  const coarse = window.matchMedia('(pointer: coarse)');
  document.addEventListener('click', function (e) {
    if (!coarse.matches || e.target.closest('a, button, input, select, label, textarea')) return;
    const td = e.target.closest('td');
    if (!td || td.closest('tr[data-href]') || td.children.length !== 1) return;
    const c = td.firstElementChild;
    if (c.matches('input[type=checkbox]:not(:disabled)')) c.click();
  });

  // ── ცხრილს გაგრძელება აქვს — მარჯვენა კიდე მინიშნებას აჩვენებს ─────
  // T-070 (INF-009 P3): ზომა იზომება ResizeObserver-ში — განლაგების შემდეგ; სიის ჩატვირთვისას / htmx-ის შემდეგ
  // სინქრონული scrollWidth-ის კითხვა (იძულებითი reflow, 76–107 ms) აღარ არის. ძველ ბრაუზერში — როგორც იყო.
  function markScroll(w) {
    w.classList.toggle('more-right', w.scrollWidth - w.clientWidth - w.scrollLeft > 2);
  }
  const scrollRO = 'ResizeObserver' in window
    ? new ResizeObserver(function (entries) { entries.forEach(function (en) { markScroll(en.target); }); }) : null;
  // T-070-F1 (Codex P3): htmx-ით ჩანაცვლებული (DOM-იდან მოხსნილი) .table-wrap-ს თვალყური აღარ ედევნება — მეხსიერებაში არ რჩება
  const scrollWatched = new Set();
  function initTableScroll() {
    if (scrollRO) scrollWatched.forEach(function (w) {
      if (!w.isConnected) { scrollRO.unobserve(w); scrollWatched.delete(w); }
    });
    document.querySelectorAll('.table-wrap').forEach(function (w) {
      if (w.dataset.scrollHint) { if (!scrollRO) markScroll(w); return; }
      w.dataset.scrollHint = '1';
      if (scrollRO) { scrollRO.observe(w); scrollWatched.add(w); } else markScroll(w);
      w.addEventListener('scroll', function () { markScroll(w); }, { passive: true });
    });
  }
  initTableScroll();
  if (!scrollRO) window.addEventListener('resize', initTableScroll);
  document.addEventListener('htmx:afterSettle', initTableScroll);

  // ── გადახედვის შედეგი ფორმიდან შორსაა — ტელეფონზე თავად გამოჩნდეს ───
  document.addEventListener('htmx:afterSettle', function (e) {
    const t = e.target;
    if (t && t.matches && t.matches('#import-preview, #sp-preview, #preview') && t.firstElementChild) t.scrollIntoView({ block: 'start' });
  });

  // ── ხარვეზის კოდები: ავტომატური შეთავაზება კომენტარიდან ─────────
  function initCodes() {
    const box = document.getElementById('codebox');
    const ta = document.querySelector('textarea[data-classify]');
    const input = document.getElementById('codes-input');
    const add = document.getElementById('code-add');
    const autoBtn = document.getElementById('code-auto');
    if (!box || !ta || !input) return;
    const sev = {}, names = {};               // names — chip-ის tooltip (T-049): „კოდი — დასახელება“
    if (add) Array.from(add.options).forEach(function (o) { if (o.value) { sev[o.value] = o.dataset.sev; names[o.value] = o.textContent; } });
    let manual = box.dataset.manual === '1';
    let touched = false;                       // მომხმარებელმა კოდები შეცვალა
    let codes = (box.dataset.initial || '').split(',').filter(Boolean);
    const src = document.createElement('input');
    src.type = 'hidden'; src.name = 'codes_source';
    input.after(src);

    function verdict() {
      const v = document.querySelector('input[name=verdict]:checked');
      return v ? v.value : '';
    }
    function render() {
      box.innerHTML = '';
      if (verdict() === 'positive') {
        box.innerHTML = '<span class="suggest">დადებით ვერდიქტზე კოდი არ ენიჭება.</span>';
        input.value = ''; src.value = 'auto';
        recRepeat();
        return;
      }
      if (!codes.length) {
        box.innerHTML = '<span class="suggest">კოდი ჯერ არ არის — დაწერეთ კომენტარი ან დაამატეთ ხელით.</span>';
      }
      codes.forEach(function (c) {
        const s = document.createElement('span');
        s.className = 'code sev-' + (sev[c] || '');
        s.textContent = c;
        if (names[c]) s.title = names[c];
        const x = document.createElement('button');
        x.type = 'button'; x.textContent = '×'; x.title = 'მოხსნა';
        x.addEventListener('click', function () { codes = codes.filter(function (k) { return k !== c; }); manual = true; touched = true; render(); });
        s.appendChild(x);
        box.appendChild(s);
      });
      const tag = document.createElement('span');
      tag.className = 'suggest';
      tag.textContent = manual ? (box.dataset.source === 'legacy' && !touched ? ' · ძველი ცხრილიდან' : ' · ხელით შეცვლილი') : ' · ავტომატური';
      if (codes.length) box.appendChild(tag);
      input.value = codes.join(',');
      src.value = manual ? (touched ? 'manual' : (box.dataset.source || 'manual')) : 'auto';
      recRepeat();
    }
    // განმეორებითი რეკომენდაცია: იგივე ამზომველი + იგივე კოდი, უკვე 3+ გაგზავნილი რეკომენდაცია → გაფრთხილება გაგზავნამდე
    let rep = {};
    try { rep = JSON.parse(box.dataset.recRepeat || '{}') || {}; } catch (e) { rep = {}; }
    const warn = document.getElementById('rec-repeat-warn');
    function recRepeat() {
      if (!warn) return;
      const hit = verdict() === 'recommendation' ? codes.filter(function (c) { return rep[c] >= 3; }) : [];
      warn.hidden = !hit.length;
      warn.textContent = hit.length ? '⚠ ამ ამზომველს ' + hit.map(function (c) { return c + ' — ' + rep[c]; }).join(', ') +
        ' რეკომენდაცია უკვე აქვს: რეკომენდაციის ნაცვლად უნდა გაფორმდეს უარყოფითი ხარვეზი.' : '';
    }
    function auto() {
      if (typeof window.classify !== 'function') return;
      codes = window.classify(ta.value);
      if (!ta.value.trim()) codes = [];
    }
    ta.addEventListener('input', function () { if (!manual) { auto(); render(); } });
    document.querySelectorAll('input[name=verdict]').forEach(function (r) { r.addEventListener('change', render); });
    if (add) add.addEventListener('change', function () {
      if (add.value && codes.indexOf(add.value) < 0) { codes.push(add.value); codes.sort(); manual = true; touched = true; render(); }
      add.value = '';
    });
    if (autoBtn) autoBtn.addEventListener('click', function () { manual = false; touched = true; auto(); render(); });
    if (!codes.length && ta.value.trim() && !manual) auto();
    render();
  }
  // DOMContentLoaded — ყველა სკრიპტის (მათ შორის qc-rules.js-ის) შესრულების შემდეგ
  document.addEventListener('DOMContentLoaded', initCodes);

  // ── ჩარჩო: თემა, მენიუს აკეცვა, ტელეფონზე მენიუ ─────────────────
  // არჩევანი მხოლოდ ამ ბრაუზერში ინახება (localStorage); სერვერზე არაფერი იგზავნება.
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } }
  const root = document.documentElement;

  const themeBtn = document.getElementById('theme-toggle');
  if (themeBtn) themeBtn.addEventListener('click', function () {
    const dark = root.dataset.theme !== 'dark';
    root.dataset.theme = dark ? 'dark' : 'light';
    store('qcp.theme', root.dataset.theme);
    document.dispatchEvent(new CustomEvent('qcp:theme'));
  });

  const collapse = document.getElementById('rail-collapse');
  if (collapse) collapse.addEventListener('click', function () {
    const on = root.classList.toggle('rail-collapsed');
    store('qcp.rail', on ? '1' : '0');
    setTimeout(function () { window.dispatchEvent(new Event('resize')); }, 450);   // დიაგრამები სიგანეს მიჰყვეს
  });

  const menuBtn = document.getElementById('menu-toggle');
  const scrim = document.getElementById('rail-scrim');
  const rail = document.getElementById('rail');
  const mainCol = document.querySelector('.app > .main');
  const mobile = window.matchMedia('(max-width: 1100px), (pointer: coarse) and (max-width: 1280px)');
  // ტელეფონზე დახურული მენიუ ეკრანს მიღმაა — inert, რომ Tab უხილავ ბმულებზე არ გადავიდეს;
  // გახსნილისას კი პირიქით — ფონი მიუწვდომელია, ფოკუსი მენიუში რჩება (U-17)
  function syncRail() {
    const open = root.classList.contains('rail-open');
    if (rail) rail.inert = mobile.matches && !open;
    if (mainCol) mainCol.inert = mobile.matches && open;
  }
  function menu(open, refocus) {
    root.classList.toggle('rail-open', open);
    if (menuBtn) menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (scrim) scrim.hidden = !open;
    syncRail();
    if (open && rail) { const first = rail.querySelector('.nav a[href]'); if (first) first.focus(); }
    else if (!open && refocus !== false && menuBtn) menuBtn.focus();
  }
  syncRail();
  mobile.addEventListener('change', function () {
    if (!mobile.matches && root.classList.contains('rail-open')) menu(false, false);
    syncRail();
  });
  if (menuBtn) menuBtn.addEventListener('click', function () { menu(!root.classList.contains('rail-open')); });
  if (scrim) scrim.addEventListener('click', function () { menu(false); });
  document.addEventListener('keydown', function (e) {
    if (!root.classList.contains('rail-open') || !mobile.matches) return;
    if (e.key === 'Escape') menu(false);
    else if (e.key === 'Tab' && rail) {
      const f = focusables(rail), i = f.indexOf(document.activeElement);
      if (!f.length) return;
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (i < 0 || i === f.length - 1)) { e.preventDefault(); f[0].focus(); }
    }
  });

  const esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); };
  const SVG = {
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    up: '<path d="m6 15 6-6 6 6"/>', down: '<path d="m6 9 6 6 6-6"/>'
  };
  function ico(n, s) { return '<svg class="ico-svg" width="' + (s || 16) + '" height="' + (s || 16) + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + SVG[n] + '</svg>'; }

  // ── სწრაფი ნახვა: ოქმის ბარათი გვერდიდან გამოსულ პანელში ──────────
  // იკითხება იგივე /items/{id} გვერდი (GET — მონაცემი არ იცვლება, უფლებებს სერვერი ამოწმებს);
  // ფორმები პანელში არ ჩანს — მოქმედებისთვის „ბარათის გახსნა“.
  // დიალოგია (U-18): გახსნისას ფოკუსი შიგნით, Tab შიგნით ტრიალებს, ფონი (#app) inert-ია;
  // დახურვისას ფოკუსი ბრუნდება იმ რიგის ღილაკზე, რომლის ბარათიც ჩანდა.
  let drawerEl = null, drawerRow = null, drawerView = null, drawerOrder = [];
  let drawerSession = 0, drawerOperation = 0, fieldRefresh = 0, fieldRetry = null;
  const appEl = document.getElementById('app');
  const peekId = (btn) => btn.dataset.peek.split(/[?#]/, 1)[0];
  function currentPeek(view) {
    return !!drawerEl && drawerView.id === view.id && drawerView.session === view.session && drawerView.op === view.op;
  }
  function placeFieldRetry() {
    if (!fieldRetry) return;
    const target = drawerEl ? drawerEl.querySelector('.drawer-body') : document.getElementById('results');
    if (target) target.before(fieldRetry);
  }
  function focusables(el) {
    return Array.prototype.filter.call(el.querySelectorAll('a[href], button:not([disabled]), input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'),
      function (n) { return n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden'; });
  }
  function closeDrawer() {
    if (!drawerEl) return;
    const d = drawerEl, s = document.querySelector('.scrim.for-drawer'), back = drawerRow;
    drawerEl = null; drawerRow = null; drawerView = null; drawerOrder = [];
    placeFieldRetry();
    if (appEl) appEl.inert = false;
    d.classList.add('leaving');
    setTimeout(function () { d.remove(); if (s) s.remove(); }, 200);
    // HTMX-მა რიგი თუ ჩაანაცვლა — იგივე ოქმის ახალი ღილაკი; თუ აღარ არის — მთავარი შიგთავსი
    let t = back && back.isConnected && back.getClientRects().length ? back : null;
    if (!t && back) t = peekRows().find((b) => peekId(b) === peekId(back));
    (t || document.getElementById('main')).focus();
  }
  // მხოლოდ ხილული, რომ ↑ ↓ ეკრანზე ნანახ რიგს მიჰყვეს
  function peekRows() { return Array.prototype.filter.call(document.querySelectorAll('[data-peek]'), function (b) { return b.offsetParent !== null || b === drawerRow; }); }
  function rememberPeekOrder(id) {
    const order = peekRows().map(peekId);
    if (order.includes(id)) drawerOrder = order;
  }
  function movePeek(step) {
    const rows = peekRows(), id = drawerView.id;
    const positions = new Map(rows.map((b, i) => [peekId(b), i]));
    let index = positions.get(id);
    if (index !== undefined) index += step;
    else {
      // The current item disappeared. Prefer the closest surviving neighbour in the old order.
      const previous = drawerOrder.indexOf(id);
      if (previous < 0) return;
      const neighbour = (direction) => {
        for (let i = previous + direction; i >= 0 && i < drawerOrder.length; i += direction) {
          if (positions.has(drawerOrder[i])) return positions.get(drawerOrder[i]);
        }
      };
      const next = neighbour(step), opposite = neighbour(-step);
      index = next ?? (opposite !== undefined ? opposite + step : previous + (step < 0 ? -1 : 0));
    }
    if (rows[index]) openPeek(rows[index]);
  }
  function openPeek(btn, note) {
    const url = btn.dataset.peek;
    const row = btn.closest('tr');
    const link = row && row.querySelector('a[href^="/items/"]');
    const full = link ? link.getAttribute('href') : url;
    if (!drawerEl) {
      drawerSession += 1;
      const s = document.createElement('div'); s.className = 'scrim for-drawer'; s.addEventListener('click', closeDrawer);
      drawerEl = document.createElement('aside');
      drawerEl.className = 'drawer'; drawerEl.setAttribute('role', 'dialog'); drawerEl.setAttribute('aria-modal', 'true'); drawerEl.setAttribute('aria-labelledby', 'drawer-title');
      document.body.append(s, drawerEl);
      if (appEl) appEl.inert = true;
    }
    // წინა / შემდეგი ღილაკით გადასვლისას ფოკუსი იმავე ღილაკზე რჩება, სხვა შემთხვევაში — „დახურვაზე“
    const ae = document.activeElement;
    const keep = ae && drawerEl.contains(ae) && ae.dataset.dmove;
    drawerRow = btn;
    const view = drawerView = { id: peekId(btn), session: drawerSession, op: ++drawerOperation };
    rememberPeekOrder(view.id);
    drawerEl.innerHTML = '<div class="drawer-head"><div class="grow"><div class="eyebrow" id="drawer-title">სწრაფი ნახვა</div><div class="skel" style="width:60%;height:22px"></div></div>' +
      '<button type="button" class="icon-btn" data-dclose aria-label="დახურვა">' + ico('x', 18) + '</button></div>' +
      '<div class="drawer-body"><div class="skel"></div><div class="skel" style="width:80%"></div><div class="skel" style="width:70%"></div><div class="skel"></div></div>' +
      '<div class="drawer-foot"><a class="btn btn-primary" href="' + esc(full) + '">ბარათის გახსნა</a>' +
      '<span class="drawer-nav" role="group" aria-label="ოქმებს შორის"><button type="button" class="btn btn-ghost btn-sm" data-dmove="-1" aria-label="წინა">' + ico('up') + '</button><button type="button" class="btn btn-ghost btn-sm" data-dmove="1" aria-label="შემდეგი">' + ico('down') + '</button></span>' +
      '<span class="hint">↑ ↓ — სხვა ოქმი · Esc — დახურვა</span></div>';
    placeFieldRetry();
    drawerEl.querySelector(keep ? '[data-dmove="' + keep + '"]' : '[data-dclose]').focus();
    fetch(url, { credentials: 'same-origin', headers: { Accept: 'text/html' } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        if (!currentPeek(view)) return;
        const doc = new DOMParser().parseFromString(html, 'text/html');
        // T-056: საერთო სათაური (.qo-info) — საკადასტრო კოდი მთავარია, ოქმის ნომერი მეორეხარისხოვანი; ძველი .page-head — სარეზერვოდ
        const info = doc.querySelector('.qo-info');
        const head = doc.querySelector('.page-head');
        const h1 = info ? info.querySelector('.qo-cad') : (head && head.querySelector('h1'));
        let cad = info ? null : head && head.querySelector('.ws-cad');
        let sub = info ? null : head && head.querySelector('.sub');
        const parts = [];
        let infoCard = '';
        if (info) {
          const proto = info.querySelector('.qo-proto');
          if (proto) { cad = document.createElement('div'); cad.className = 'muted small'; cad.textContent = proto.textContent.trim(); }
          const flags = info.querySelector('.qo-flags');
          if (flags) {
            sub = flags.cloneNode(true);
            sub.querySelectorAll('.presence, .qo-note-btn, .copy-msg, button, a').forEach(function (n) { n.remove(); });
          }
          const kv = info.querySelector(':scope > .qo-kv');
          if (kv) {
            const k = kv.cloneNode(true);
            k.querySelectorAll('button, .qo-sv-dirty').forEach(function (n) { n.remove(); });
            // T-056 (Codex NO-GO 52d886c): ჩაკეცილი „სრული ინფორმაციის“ ველები (ბლოკი, ზონა / სექტორი, საველე წარმოება,
            // შემდგენი, დაინიშნა, შემოწმდა / პირველად გაიგზავნა) — სერვერის პირობებით უკვე დარენდერებული, როგორც ძველ პანელში
            info.querySelectorAll('.qo-more > .qo-kv > div').forEach(function (d) { k.appendChild(d.cloneNode(true)); });
            k.className = 'kv';
            k.querySelectorAll(':scope > div').forEach(function (d) { d.replaceWith.apply(d, Array.prototype.slice.call(d.childNodes)); });
            infoCard = ('<div class="card"><div class="card-head"><h2>ოქმის ინფორმაცია</h2></div><div class="card-body">' + k.outerHTML + '</div></div>');
          }
        }
        // T-056 (Codex, ab1ab6b): სწრაფი ნახვა — მხოლოდ წასაკითხი. გადმოტანილი ნაწილის კლონიდან იშლება ყველა სამუშაო ფორმა და
        // მართვის ელემენტი; სრული ოქმის გვერდი (ეს DOMParser-ის ცალკე დოკუმენტია) არ იცვლება.
        const ro = function (n) { const k = n.cloneNode(true); k.querySelectorAll('form, dialog, button, input, select, textarea').forEach(function (x) { x.remove(); }); return k.outerHTML; };
        ['.stepper', '.resp-banner'].forEach(function (q) { const n = doc.querySelector(q); if (n) parts.push(ro(n)); });
        if (infoCard) parts.push(infoCard);
        doc.querySelectorAll('.split > div:first-child > .card').forEach(function (c) {
          if (c.querySelector('.kv, .quote') && !c.querySelector('form#review-form:not(details form)')) parts.push(ro(c));
        });
        const tl = doc.querySelector('.timeline');
        if (tl) { tl.querySelectorAll('li:nth-child(n+6)').forEach(function (li) { li.remove(); }); parts.push('<div class="card"><div class="card-head"><h2>ისტორია</h2><span class="muted small">ბოლო 5</span></div><div class="card-body">' + ro(tl) + '</div></div>'); }
        const lost = drawerEl.contains(document.activeElement) && drawerEl.querySelector('.drawer-body').contains(document.activeElement);
        drawerEl.querySelector('.drawer-head .grow').innerHTML = '<div class="eyebrow">სწრაფი ნახვა</div><h2 id="drawer-title">' + esc(h1 ? Array.prototype.map.call(h1.childNodes, function (n) { return n.classList && n.classList.contains('sr-only') ? '' : n.textContent; }).join('').trim() : '') + '</h2>' +
          (cad ? cad.outerHTML : '') + (sub ? '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">' + sub.innerHTML + '</div>' : '');
        drawerEl.querySelector('.drawer-body').innerHTML = (note ? '<div class="notice ' + (note.err ? 'err' : 'ok') + '" role="status">' + esc(note.text) + '</div>' : '') +
          (parts.join('') || '<div class="empty">ინფორმაცია ვერ მოიძებნა.</div>');
        quickAct(doc, btn);
        if (lost) drawerEl.querySelector('[data-dclose]').focus();
      })
      .catch(function (e) {
        if (currentPeek(view)) drawerEl.querySelector('.drawer-body').innerHTML = '<div class="notice err">ბარათი ვერ ჩაიტვირთა (' + esc(e.message) + ').</div>';
      });
  }
  // ── სწრაფი ნახვის მოქმედებები (2026-12-11): საველე მენეჯერი — „არ ვეთანხმები“ / „დაბრუნებული — დასავიზებელი“ ──
  // ახალი ლოგიკა არ არის: ბარათის (/items/{id}) სერვერის მიერ დარენდერებული მენეჯრის ფორმა (manager_approve / manager_reject)
  // გადმოდის პანელში მხოლოდ მაშინ, როცა სრულ ბარათზეც ჩანს (უფლება / სტატუსი — სერვერისაა), იგივე version-ით, კომენტარით და
  // data-require-ით; იგზავნება იგივე POST /items/{id}/action. ერთი მოთხოვნა ერთდროულად (ორმაგი დაჭერა — არა). წარმატების
  // შემდეგ — სია (#results), ჩანართების და მენიუს მრიცხველები და პანელი ახლდება გვერდის გადატვირთვის გარეშე.
  const QA_TABS = ['disagree', 'visa'];
  function quickAct(doc, btn) {
    if (location.pathname !== '/field' || QA_TABS.indexOf(new URLSearchParams(location.search).get('tab')) < 0) return;
    const src = Array.prototype.find.call(doc.querySelectorAll('form[action$="/action"]'), function (f) {
      return f.querySelector('button[value="manager_approve"]') && f.querySelector('button[value="manager_reject"]');
    });
    if (!src || !drawerEl) return;
    const view = drawerView;
    const foot = drawerEl.querySelector('.drawer-foot'), open = foot.querySelector('a.btn');
    const form = document.createElement('form');
    form.className = 'drawer-act'; form.id = 'd-mgr'; form.method = 'post'; form.action = src.getAttribute('action');
    // 2026-12-11 (სალომე): კომენტარის ველი პანელში აღარ არის. დადასტურება — პანელიდან (კომენტარი არ სჭირდება);
    // „ამზომველთან დაბრუნება“ — ბმული სრულ ბარათზე, დაბრუნების ფორმის კომენტარზე ფოკუსით (#c-m, სავალდებულო იქვე)
    form.hidden = true;
    form.innerHTML = '<input type="hidden" name="version" value="' + esc((src.querySelector('input[name="version"]') || {}).value) + '">';
    drawerEl.insertBefore(form, foot);
    const back = document.createElement('a');
    back.className = 'btn btn-secondary btn-sm qa-back';
    back.href = open.getAttribute('href') + '#c-m';
    back.innerHTML = src.querySelector('button[value="manager_reject"]').innerHTML;
    open.after(back);
    const ok = src.querySelector('button[value="manager_approve"]').cloneNode(true);
    ok.className = 'btn btn-primary btn-sm qa-ok';
    ok.setAttribute('form', 'd-mgr');
    open.after(ok);
    open.classList.replace('btn-primary', 'btn-ghost');
    open.classList.add('btn-sm', 'qa-open');
    foot.classList.add('has-acts');
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (form.dataset.busy) return;                                  // ორმაგი დაჭერა — მეორე მოთხოვნა არა
      const sb = e.submitter, fd = new FormData(form);
      if (!sb || !sb.value) return;
      fd.set('action', sb.value);
      form.dataset.busy = '1';
      foot.querySelectorAll('button[form="d-mgr"]').forEach(function (b) { b.disabled = true; });
      sb.setAttribute('aria-busy', 'true');
      fetch(form.action, { method: 'POST', body: fd, credentials: 'same-origin', headers: { Accept: 'text/html' } })
        .then(function (r) {
          const q = new URL(r.url, location.href).searchParams;
          if (!r.ok) throw new Error(r.status);
          return q.get('err') ? { err: true, text: q.get('err') } : { text: q.get('ok') || 'შესრულდა.' };
        })
        .catch(function (x) { return { err: true, text: 'მოქმედება ვერ შესრულდა (' + x.message + ').' }; })
        .then(function (res) {
          return refreshField().then(function () {
            if (currentPeek(view)) openPeek(peekRows().find((b) => peekId(b) === view.id) || btn, res);
          });
        });
    });
  }
  function refreshField() {                                           // სია, ჩანართების და მენიუს მრიცხველები — იგივე გვერდიდან
    const request = ++fieldRefresh, url = location.href;
    const live = () => request === fieldRefresh && url === location.href;
    return fetch(url, { credentials: 'same-origin', headers: { Accept: 'text/html' } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        if (!live()) return;
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const res = document.getElementById('results'), nr = doc.getElementById('results');
        if (!res || !nr) throw new Error('სია ვერ მოიძებნა.');
        if (drawerView) rememberPeekOrder(drawerView.id);
        res.innerHTML = nr.innerHTML;
        if (window.htmx) window.htmx.process(res);
        const tabs = document.querySelector('.wtabs'), nt = doc.querySelector('.wtabs');
        if (tabs && nt) tabs.innerHTML = nt.innerHTML;
        document.querySelectorAll('.nav-item[href]').forEach(function (a) {
          const n = doc.querySelector('.nav-item[href="' + CSS.escape(a.getAttribute('href')) + '"]');
          if (n) a.innerHTML = n.innerHTML;
        });
        if (fieldRetry) { fieldRetry.remove(); fieldRetry = null; }
      })
      .catch(function () {
        if (!live()) return;
        if (!fieldRetry) {
          fieldRetry = document.createElement('div');
          fieldRetry.className = 'notice warn';
          fieldRetry.setAttribute('role', 'status');
          fieldRetry.innerHTML = 'სია ვერ განახლდა. <button type="button" class="btn btn-ghost btn-sm">ხელახლა განახლება</button>';
          fieldRetry.querySelector('button').addEventListener('click', refreshField);
        }
        placeFieldRetry();
      });
  }
  document.addEventListener('click', function (e) {
    const p = e.target.closest('[data-peek]');
    if (p) { e.preventDefault(); e.stopPropagation(); openPeek(p); return; }
    if (e.target.closest('[data-dclose]')) { closeDrawer(); return; }
    const m = e.target.closest('[data-dmove]');
    if (m && drawerView) movePeek(+m.dataset.dmove);
  }, true);
  document.addEventListener('keydown', function (e) {
    if (!drawerEl) return;
    if (e.key === 'Escape') { e.stopImmediatePropagation(); closeDrawer(); }   // მხოლოდ ზედა დიალოგი იხურება
    else if (e.key === 'Tab') {
      const f = focusables(drawerEl), i = f.indexOf(document.activeElement);
      if (!f.length) { e.preventDefault(); return; }
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (i < 0 || i === f.length - 1)) { e.preventDefault(); f[0].focus(); }
    }
    else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
      e.preventDefault();
      movePeek(e.key === 'ArrowDown' ? 1 : -1);
    }
  }, true);

  // ── ზონის მინი-რუკა (GIS): ყველა ზონა ნაცრისფრად, ოქმის ზონა — აქცენტით ──
  // წყარო: /static/geo/zones.geojson (იგივე, რასაც სტატისტიკის რუკა იყენებს).
  function drawZoneMap(el) {
    const zone = el.dataset.zone;
    fetch('/static/geo/zones.geojson' + (document.documentElement.dataset.assetV ? '?v=' + encodeURIComponent(document.documentElement.dataset.assetV) : '')).then(function (r) { return r.json(); }).then(function (g) {
      let x0 = 180, x1 = -180, y0 = 90, y1 = -90;
      const each = function (geom, fn) {
        const polys = geom.type === 'Polygon' ? [geom.coordinates] : geom.type === 'MultiPolygon' ? geom.coordinates : [];
        polys.forEach(function (p) { p.forEach(function (ring) { fn(ring); }); });
      };
      g.features.forEach(function (f) { each(f.geometry, function (ring) { ring.forEach(function (pt) {
        if (pt[0] < x0) x0 = pt[0]; if (pt[0] > x1) x1 = pt[0]; if (pt[1] < y0) y0 = pt[1]; if (pt[1] > y1) y1 = pt[1]; }); }); });
      const k = Math.cos((y0 + y1) / 2 * Math.PI / 180), W = 600, sc = W / ((x1 - x0) * k), H = (y1 - y0) * sc;
      const P = function (pt) { return ((pt[0] - x0) * k * sc).toFixed(1) + ',' + ((y1 - pt[1]) * sc).toFixed(1); };
      let paths = '', hi = '', cx = 0, cy = 0, n = 0, name = '';
      g.features.forEach(function (f) {
        let d = '';
        each(f.geometry, function (ring) { d += 'M' + ring.map(P).join('L') + 'Z'; });
        const on = String(f.properties.id) === zone;
        if (on) {
          name = f.properties.name || '';
          each(f.geometry, function (ring) { ring.forEach(function (pt) { const q = P(pt).split(','); cx += +q[0]; cy += +q[1]; n++; }); });
          hi = '<path d="' + d + '" fill="var(--accent)" fill-opacity=".85" stroke="var(--card)" stroke-width="1.2"><title>' + esc(zone + ' — ' + name) + '</title></path>';
        } else paths += '<path d="' + d + '"/>';
      });
      const pin = n ? '<circle cx="' + (cx / n).toFixed(1) + '" cy="' + (cy / n).toFixed(1) + '" r="14" fill="none" stroke="var(--accent)" stroke-width="1.5" opacity=".5"><animate attributeName="r" values="8;22;8" dur="2.6s" repeatCount="indefinite"/><animate attributeName="opacity" values=".7;0;.7" dur="2.6s" repeatCount="indefinite"/></circle>' : '';
      el.innerHTML = '<svg viewBox="-6 -6 ' + (W + 12) + ' ' + (H + 12).toFixed(0) + '" width="100%" height="100%" preserveAspectRatio="xMidYMid meet">' +
        '<g fill="var(--sunk)" stroke="var(--border-strong)" stroke-width=".6">' + paths + '</g>' + hi + pin + '</svg>';
      if (!n) el.insertAdjacentHTML('beforeend', '<div class="hint">ზონა ' + esc(zone) + ' რუკაზე ვერ მოიძებნა.</div>');
    }).catch(function () { el.innerHTML = '<div class="hint">რუკა ვერ ჩაიტვირთა.</div>'; });
  }
  document.querySelectorAll('.zone-map[data-zone]').forEach(drawZoneMap);
})();

// „კომენტარში ჩასმა“ (data-insert → data-insert-into): მხოლოდ ველის შევსება — შენახვა / ვერდიქტი / გაგზავნა არა.
// ველში უკვე წერია სხვა ტექსტი → ჯერ დადასტურება. `input` მოვლენა = იგივე, რაც აკრეფა (კოდების შეთავაზება ახლდება).
document.addEventListener('click', function (e) {
  const b = e.target.closest('[data-insert]');
  if (!b) return;
  const ta = document.querySelector(b.dataset.insertInto || '');
  if (!ta) return;
  const text = b.dataset.insert || '';
  if (ta.value.trim() && ta.value !== text &&
      !window.confirm('კომენტარის ველში უკვე წერია ტექსტი. ჩავანაცვლო არჩეული შენიშვნით?')) return;
  const box = ta.closest('details');
  if (box) box.open = true;
  ta.value = text;
  ta.dispatchEvent(new Event('input', { bubbles: true }));
  ta.focus();
  ta.setSelectionRange(text.length, text.length);
  ta.scrollIntoView({ block: 'center' });
});

// „ციტატა“ (textarea[data-quote]): მონიშნული ხაზები „> “-ით იწყება (უბრალო ტექსტი — შენახვა/ისტორია უცვლელია);
// ხელახლა დაჭერა ციტატას ხსნის. T-049 (სალომე): ველის ქვეშ „გადახედვის“ ბლოკი აღარ ჩანს — ციტატა ჩანს შენახვის შემდეგ.
(function () {
  const P = '> ';
  const isQ = function (l) { return l.indexOf(P) === 0 || l === '>'; };
  document.querySelectorAll('textarea[data-quote]').forEach(function (ta) {
    const bar = document.createElement('div');
    bar.className = 'cq-bar';
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'btn btn-sm btn-ghost cq-btn';
    b.textContent = '❝ ციტატა';
    b.setAttribute('aria-label', 'მონიშნული ტექსტის ციტატად გადაქცევა');
    b.title = 'მონიშნეთ ტექსტი და დააჭირეთ — ხაზები „> “-ით დაიწყება';
    // T-049 §7: QC ოპერატორის სამუშაო სივრცეში ქვედა განმარტება დამალულია (.qo-ws .cq-bar .hint) — სრული ახსნა tooltip-შია
    if (ta.closest('.qo-ws')) b.title = 'მონიშნეთ ტექსტი → „ციტატა“. ხელახლა დაჭერა ციტატას მოხსნის.';
    const h = document.createElement('span');
    h.className = 'hint'; h.textContent = 'მონიშნეთ ტექსტი → „ციტატა“. ხელახლა დაჭერა ციტატას მოხსნის.';
    bar.appendChild(b); bar.appendChild(h);
    ta.insertAdjacentElement('afterend', bar);
    b.addEventListener('mousedown', function (e) { e.preventDefault(); });   // მონიშვნა არ იკარგება
    b.addEventListener('click', function () {
      const v = ta.value, s = ta.selectionStart, e = ta.selectionEnd;
      const a = v.lastIndexOf('\n', s - 1) + 1;
      let z = v.indexOf('\n', (e > s && v[e - 1] === '\n') ? e - 1 : e);
      if (z < 0) z = v.length;
      const ls = v.slice(a, z).split('\n');
      const all = ls.filter(function (l) { return l.trim(); }).every(isQ) && ls.some(isQ);
      const out = ls.map(function (l) {
        if (all) return l === '>' ? '' : (isQ(l) ? l.slice(P.length) : l);
        return l.trim() || ls.length === 1 ? P + l : l;
      }).join('\n');
      ta.focus();
      ta.setRangeText(out, a, z, 'select');
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    });
  });
})();

// „ჩემი კომენტარები“ (/qc/my-comments): გრძელი ტექსტი 4 ხაზზე იკვეცება; „სრულად ნახვა“ ჩანს მხოლოდ მაშინ, როცა ტექსტი მართლა შეკვეცილია
(function () {
  document.querySelectorAll('[data-mc-more]').forEach(function (b) {
    const t = document.getElementById(b.getAttribute('aria-controls'));
    if (!t) return;
    b.hidden = t.scrollHeight <= t.clientHeight + 2;
    b.addEventListener('click', function () {
      const open = t.classList.toggle('open');
      b.setAttribute('aria-expanded', open ? 'true' : 'false');
      b.textContent = open ? 'შეკვეცა' : 'სრულად ნახვა';
    });
  });
})();

// კოპირების ღილაკი (data-copy) — ზუსტად ატრიბუტის მნიშვნელობა, ჰარეების გარეშე
(function () {
  function fallback(text) {
    const ta = document.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    let ok = false; try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove(); return ok ? Promise.resolve() : Promise.reject();
  }
  document.addEventListener('click', function (e) {
    const b = e.target.closest('[data-copy]');
    if (!b) return;
    const text = (b.dataset.copy || '').trim();
    const msg = b.nextElementSibling && b.nextElementSibling.classList.contains('copy-msg') ? b.nextElementSibling : null;
    const done = function (ok) {
      b.classList.toggle('done', ok);
      if (msg) msg.textContent = ok ? (b.dataset.copyOk || 'დაკოპირებულია') : 'ვერ დაკოპირდა';
      clearTimeout(b._t);
      b._t = setTimeout(function () { b.classList.remove('done'); if (msg) msg.textContent = ''; }, 1800);
    };
    const p = navigator.clipboard && window.isSecureContext ? navigator.clipboard.writeText(text) : fallback(text);
    p.then(function () { done(true); }, function () { fallback(text).then(function () { done(true); }, function () { done(false); }); });
  });
})();
/* T-038 — busy states (2026-11-24).
   POST form (ordinary navigation): one submit only (double click / Enter twice). The submitter shows „ინახება…“
   (or its / the form's data-busy-label) and every submit button is disabled AFTER the browser has built the form
   data — so `version`, the T-019 `once` token and the button's own name/value are sent unchanged; the server's
   checks stay the source of truth. Restore: back/forward cache (pageshow) or the htmx answer / error. No timed
   unlock for POST: while the first request may still be running, a second submit must stay impossible (a stopped
   load -> reload the page). Opt-out: data-busy="off" on the form or button.
   GET form (search / filters) and htmx GET: a thin progress bar at the top, aria-busy on the form and on the htmx
   target (#results fades - app.css), the form's submit buttons disabled until the answer (GET: 45 s fallback).
   File downloads (….xlsx / .csv / .pdf) and target=_blank forms are left alone — the page does not navigate. */
(function () {
  'use strict';
  const SUBMITS = 'button:not([type]), button[type=submit], input[type=submit]';
  const FILE = /\.(xlsx|xls|csv|pdf|zip)(\?|#|$)/i;
  const WAIT_MS = 45000;
  let bar = null, pending = 0, showT = 0;

  function barEl() {
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'busy-bar';
      bar.setAttribute('role', 'progressbar');
      bar.setAttribute('aria-label', 'იტვირთება');
      bar.hidden = true;
      document.body.appendChild(bar);
    }
    return bar;
  }
  function barOn() {
    pending += 1;
    if (pending === 1) { clearTimeout(showT); showT = setTimeout(function () { barEl().hidden = false; }, 150); }
  }
  function barOff(all) {
    pending = all ? 0 : Math.max(0, pending - 1);
    if (!pending) { clearTimeout(showT); if (bar) bar.hidden = true; }
  }
  function submitsOf(f) {
    return Array.prototype.filter.call(f.elements, function (el) { return el.matches(SUBMITS); });
  }
  function navigates(f, by) {
    const target = (by && by.getAttribute('formtarget')) || f.getAttribute('target') || '';
    if (target && target !== '_self') return false;
    const action = (by && by.getAttribute('formaction')) || f.getAttribute('action') || '';
    return !FILE.test(action);
  }
  function methodOf(f, by) {
    return ((by && by.getAttribute('formmethod')) || f.getAttribute('method') || 'get').toLowerCase();
  }
  function lock(f, by) {
    f.dataset.sent = '1';
    f.setAttribute('aria-busy', 'true');
    if (by && by.tagName === 'BUTTON' && by.dataset.busy !== 'off' && !by.dataset.busyHtml) {
      const label = by.dataset.busyLabel || f.dataset.busyLabel || 'ინახება…';
      by.dataset.busyHtml = by.innerHTML;
      by.style.minWidth = by.offsetWidth + 'px';
      by.setAttribute('data-busy', '');
      by.innerHTML = '<span class="busy-spin" aria-hidden="true"></span><span class="busy-label"></span>';
      by.lastChild.textContent = label;
    }
    setTimeout(function () { disableSubmits(f); }, 0);   // after the form data set is built: the submitter's value is still sent
  }
  function disableSubmits(f) {
    submitsOf(f).forEach(function (b) { if (!b.disabled) { b.disabled = true; b.dataset.busyLocked = '1'; } });
  }
  function unlock(f) {
    delete f.dataset.sent; delete f.dataset.busyGet;
    f.removeAttribute('aria-busy');
    submitsOf(f).forEach(function (b) {
      if (b.dataset.busyLocked) { b.disabled = false; delete b.dataset.busyLocked; }
      if (b.dataset.busyHtml !== undefined) {
        b.innerHTML = b.dataset.busyHtml;
        delete b.dataset.busyHtml; b.removeAttribute('data-busy'); b.style.minWidth = '';
      }
    });
  }

  // Ordinary navigation. Registered on document: form-level validators (which call preventDefault) run first.
  document.addEventListener('submit', function (e) {
    const f = e.target;
    if (!(f instanceof HTMLFormElement) || f.dataset.busy === 'off') return;
    if (f.dataset.sent) { e.preventDefault(); return; }   // second click / Enter while the first is on its way
    if (e.defaultPrevented) return;                        // validation failed, or JS / htmx sends it itself
    const by = e.submitter || null;
    if (by && by.dataset.busy === 'off') return;
    if (!navigates(f, by)) return;
    if (methodOf(f, by) === 'post') lock(f, by);
    else {                                                 // the new page replaces the bar; a stopped load does not
      f.setAttribute('aria-busy', 'true'); barOn();
      setTimeout(function () { disableSubmits(f); }, 0);
      setTimeout(function () { if (!f.dataset.sent) unlock(f); barOff(); }, WAIT_MS);   // GET only: safe to repeat
    }
  });

  // htmx: POST forms — the same lock until the answer (success or error); GET — the bar and aria-busy on the target.
  function formOf(elt) { return elt && (elt.tagName === 'FORM' ? elt : elt.closest && elt.closest('form')); }
  document.addEventListener('htmx:beforeRequest', function (e) {
    const d = e.detail || {};
    const f = formOf(d.elt);
    if (!f || f.dataset.busy === 'off') return;
    const verb = ((d.requestConfig && d.requestConfig.verb) || 'get').toLowerCase();
    if (verb === 'get') {
      if (!d.xhr || d.xhr.qcBusyBar) return;
      d.xhr.qcBusyBar = true;             // counted per request: two quick filter changes = two answers
      d.xhr.qcBusyForm = f;               // the same form / target are released when THIS request ends
      d.xhr.qcBusyTarget = d.target || null;
      if (d.target) {                     // the target stays busy until its last overlapping request ends
        d.target.dataset.busyN = String(Number(d.target.dataset.busyN || 0) + 1);
        d.target.setAttribute('aria-busy', 'true');
      }
      f.dataset.busyGet = String(Number(f.dataset.busyGet || 0) + 1);
      f.setAttribute('aria-busy', 'true');
      disableSubmits(f);                  // htmx has already collected the parameters
      barOn();
      return;
    }
    if (f.dataset.sent) { e.preventDefault(); return; }
    const by = d.elt.tagName === 'BUTTON' ? d.elt : (document.activeElement && document.activeElement.form === f &&
      document.activeElement.matches(SUBMITS) ? document.activeElement : null);
    lock(f, by);
  });
  function htmxDone(e) {
    const d = e.detail || {};
    let f = formOf(d.elt);
    if (d.xhr && d.xhr.qcBusyBar) {       // error / abort / timeout come with afterRequest: count once per request
      d.xhr.qcBusyBar = false;
      f = d.xhr.qcBusyForm || f;
      const t = d.xhr.qcBusyTarget;
      if (t) {
        const left = Number(t.dataset.busyN || 0) - 1;
        if (left > 0) t.dataset.busyN = String(left);
        else { delete t.dataset.busyN; t.removeAttribute('aria-busy'); }
      }
      barOff();
      if (f && f.dataset.busyGet) {
        const n = Number(f.dataset.busyGet) - 1;
        if (n > 0) f.dataset.busyGet = String(n); else if (!f.dataset.sent) unlock(f);
      }
    }
    if (f && f.dataset.sent) unlock(f);
  }
  ['htmx:afterRequest', 'htmx:sendError', 'htmx:sendAbort', 'htmx:timeout', 'htmx:abort'].forEach(function (n) {
    document.addEventListener(n, htmxDone);
  });

  // ── T-070 #7/#8: სიის ფილტრი (#results) — შეცდომისას შეტყობინება; ახალი შედეგის რაოდენობა ეკრანის წამკითხველს ─
  function resultsBox(t, sel) { var p = t && t.id === 'results' ? t.parentNode : null; return p ? p.querySelector(sel) : null; }
  function resultsFail(e) {
    var err = resultsBox(e.detail && e.detail.target, '[data-results-err]');
    if (err) err.hidden = false;
  }
  ['htmx:responseError', 'htmx:sendError', 'htmx:timeout'].forEach(function (n) { document.addEventListener(n, resultsFail); });
  document.addEventListener('htmx:afterSwap', function (e) {
    var t = e.detail && e.detail.target;
    var err = resultsBox(t, '[data-results-err]'), st = resultsBox(t, '[data-results-status]');
    if (err) err.hidden = true;
    if (st) { var c = t.querySelector('[data-results-count]'); st.textContent = c ? c.textContent.trim() : ''; }
  });

  // Back / forward cache: the page comes back exactly as it was left — „ინახება…“ must not stay.
  window.addEventListener('pageshow', function (e) {
    if (!e.persisted) return;
    document.querySelectorAll('form[data-sent], form[aria-busy]').forEach(unlock);
    document.querySelectorAll('[aria-busy="true"], [data-busy-n]').forEach(function (el) {
      el.removeAttribute('aria-busy'); delete el.dataset.busyN;
    });
    barOff(true);
  });
})();

/* არ დათანხმებული: გაფრთხილება ორმაგ დათვლაზე — მხოლოდ როცა ყველა კოდზე „არ დადასტურდა“ (JS-ის გარეშე ყოველთვის ჩანს) */
(function () {
  document.querySelectorAll('form.qcm-codes').forEach(function (f) {
    var warn = f.querySelector('[data-all-rejected-warn]');
    if (!warn) return;
    var names = Array.from(new Set(Array.from(f.querySelectorAll('input[type=radio][name^="code__"]')).map(function (r) { return r.name; })));
    function update() {
      warn.hidden = !(names.length && names.every(function (n) {
        var c = f.querySelector('input[name="' + n + '"]:checked'); return c && c.value === 'field_right';
      }));
    }
    f.addEventListener('change', update);
    update();
  });
})();

/* ოქმის ამზომველები: მაქსიმუმ data-max (3, 2026-11-25), ნაგულისხმევად — ოქმის მენეჯერის გუნდი, „ყველა ამზომველის ჩვენება“ (2026-11-17).
   JS-ის გარეშე: ჩვეულებრივი სია (ყველა), ერთი დამატება შენახვაზე; ზღვარს სერვერი ამოწმებს. */
(function () {
  document.querySelectorAll('.sv-picker').forEach(function (box, n) {
    var max = parseInt(box.dataset.max, 10) || 3;
    var sel = box.querySelector('.sv-select'), all = box.querySelector('.sv-all');
    var chosen = box.querySelector('.sv-chosen'), note = box.querySelector('.sv-note'), full = box.querySelector('.sv-full');
    if (!sel || !all || !chosen) return;
    var opts = Array.from(sel.options).filter(function (o) { return o.value; })
      .map(function (o) { return { v: o.value, t: o.textContent, team: o.dataset.team === '1' }; });
    var placeholder = sel.options[0];
    // ძებნა (2026-11-17): ველი JS-ით ემატება — JS-ის გარეშე ჩვეულებრივი სია რჩება
    var search = document.createElement('input');
    search.type = 'search'; search.className = 'sv-search'; search.autocomplete = 'off';
    search.id = 'sv-search-' + n; if (!all.id) all.id = 'sv-all-' + n;   // T-070: id (name — არა: ფორმაში გაიგზავნებოდა)
    search.placeholder = 'ამზომველის ძებნა…'; search.setAttribute('aria-label', 'ამზომველის ძებნა');
    sel.parentNode.insertBefore(search, sel);
    var hit = document.createElement('p'); hit.className = 'hint sv-hit'; hit.hidden = true; hit.setAttribute('aria-live', 'polite');
    box.insertBefore(hit, note || full || null);
    function norm(t) { return (t || '').toLocaleLowerCase().replace(/\s+/g, ' ').trim(); }
    function count() { return chosen.querySelectorAll('input[name=surveyors]:checked').length; }
    function picked() { return new Set(Array.from(chosen.querySelectorAll('input[name=surveyors]')).map(function (i) { return i.value; })); }
    function render() {
      var have = picked(), anyTeam = opts.some(function (o) { return o.team && !have.has(o.v); });
      if (!anyTeam) all.checked = true;                 // გუნდში დასამატებელი არავინაა — ყველა, შეტყობინებით
      if (note) note.hidden = anyTeam;
      var q = norm(search.value), shown = 0, elsewhere = 0;
      sel.innerHTML = '';
      sel.appendChild(placeholder);
      opts.forEach(function (o) {
        if (have.has(o.v) || (q && norm(o.t).indexOf(q) < 0)) return;
        if (!all.checked && !o.team) { elsewhere++; return; }
        var el = document.createElement('option'); el.value = o.v; el.textContent = o.t; sel.appendChild(el); shown++;
      });
      sel.value = '';
      if (q && shown) sel.size = Math.min(6, shown + 1); else sel.removeAttribute('size');   // ძებნისას — სია ღიად
      placeholder.textContent = q ? (shown ? 'ნაპოვნია: ' + shown + ' — აირჩიეთ' : 'ვერ მოიძებნა') : '+ ამზომველის დამატება…';
      hit.hidden = !(q && !shown);
      hit.textContent = !shown && elsewhere ? 'ოქმის მენეჯერის გუნდში ვერ მოიძებნა; სხვა გუნდებში — ' + elsewhere +
        '. ჩართეთ „ყველა ამზომველის ჩვენება“.' : 'ასეთი აქტიური ამზომველი ვერ მოიძებნა.';
      var n = count();
      sel.disabled = search.disabled = n >= max;
      if (full) full.hidden = n < max;
    }
    function listbox() { return sel.size > 1; }
    sel.addEventListener('change', function () {                  // ღია სიაში ისრებით მოძრაობა არ ამატებს
      if (!listbox()) add(sel.value);
    });
    sel.addEventListener('click', function () { if (listbox() && sel.value) add(sel.value); });
    function add(v) {
      var o = opts.find(function (x) { return x.v === v; });
      if (!o || count() >= max) { render(); return; }
      var lab = document.createElement('label'); lab.className = 'pchip'; lab.dataset.added = '1';
      var cb = document.createElement('input'); cb.type = 'checkbox'; cb.name = 'surveyors'; cb.value = o.v; cb.checked = true;
      lab.appendChild(cb); lab.appendChild(document.createTextNode(' ' + o.t));
      chosen.appendChild(lab);
      search.value = '';
      render();
      cb.focus();
    }
    chosen.addEventListener('change', function (e) {
      var cb = e.target;
      if (!(cb instanceof HTMLInputElement) || cb.name !== 'surveyors') return;
      if (cb.checked && count() > max) { cb.checked = false; if (full) full.hidden = false; return; }
      var lab = cb.closest('label');
      if (!cb.checked && lab && lab.dataset.added) lab.remove();     // ახლად დამატებული — სიაში ბრუნდება
      render();
    });
    all.addEventListener('change', render);
    search.addEventListener('input', render);
    search.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {                                    // ფორმა არ გაიგზავნოს; პირველი ნაპოვნი — დამატება
        e.preventDefault();
        if (sel.options.length > 1 && !sel.disabled) add(sel.options[1].value);
      } else if (e.key === 'ArrowDown' && sel.options.length > 1) {
        e.preventDefault(); sel.focus(); sel.selectedIndex = 1;
      } else if (e.key === 'Escape' && search.value) {
        e.preventDefault(); search.value = ''; render();
      }
    });
    sel.addEventListener('keydown', function (e) {               // ღია სიაში Enter — არჩევა, ფორმა არ იგზავნება
      if (e.key === 'Enter' && listbox() && sel.value) { e.preventDefault(); add(sel.value); }
    });
    render();
  });
})();

/* სპორადული განაწილება — ოპერატორების ძებნა, ყველას მონიშვნა / მოხსნა (ხილულებზე), მონიშნულების რაოდენობა */
(function () {
  document.querySelectorAll('[data-op-tools]').forEach(function (tools) {
    var table = tools.parentNode.querySelector('.op-table');
    if (!table) return;
    tools.hidden = false;
    var q = tools.querySelector('.op-search'), cnt = tools.querySelector('[data-op-count]');
    var rows = Array.from(table.querySelectorAll('tbody tr'));
    function box(tr) { return tr.querySelector('input[type=checkbox]'); }
    function update() {
      var n = rows.filter(function (tr) { return box(tr) && box(tr).checked; }).length;
      cnt.textContent = 'მონიშნულია: ' + n + ' / ' + rows.length;
    }
    q.addEventListener('input', function () {
      var t = q.value.toLocaleLowerCase().trim();
      rows.forEach(function (tr) { tr.hidden = !!t && tr.textContent.toLocaleLowerCase().indexOf(t) < 0; });
    });
    q.addEventListener('keydown', function (e) { if (e.key === 'Enter') e.preventDefault(); });
    function setAll(v) { rows.forEach(function (tr) { if (!tr.hidden && box(tr)) box(tr).checked = v; }); update(); }
    tools.querySelector('[data-op-all]').addEventListener('click', function () { setAll(true); });
    tools.querySelector('[data-op-none]').addEventListener('click', function () { setAll(false); });
    table.addEventListener('change', update);
    update();
  });
})();

/* QC Excel — სტატუსის / ვერდიქტის არჩევა ღილაკებით; გაგზავნისას — state= / verdict= ველები (Backend: /qc/export.xlsx) */
(function () {
  document.querySelectorAll('form.qc-export').forEach(function (f) {
    var btns = f.querySelectorAll('[data-exp]');
    if (!btns.length) return;
    var sum = f.querySelector('.exp-status > summary');
    function label() {
      var n = f.querySelectorAll('[data-exp][aria-pressed=true]').length;
      if (sum) sum.textContent = n ? 'სტატუსი: ' + n + ' არჩეული' : 'სტატუსი: ყველა';
    }
    btns.forEach(function (b) {
      b.addEventListener('click', function () { b.setAttribute('aria-pressed', b.getAttribute('aria-pressed') === 'true' ? 'false' : 'true'); label(); });
    });
    f.addEventListener('submit', function () {
      f.querySelectorAll('input[data-exp-added]').forEach(function (i) { i.remove(); });
      f.querySelectorAll('[data-exp][aria-pressed=true]').forEach(function (b) {
        var i = document.createElement('input'); i.type = 'hidden'; i.name = b.dataset.exp; i.value = b.dataset.v; i.setAttribute('data-exp-added', '1');
        f.appendChild(i);
      });
    });
  });
})();

/* მრავალჯერადი არჩევის ჩამოსაშლელი (.ms-drop): წარწერა ცოცხლად, დახურვა გარეთ დაჭერით / Esc */
(function () {
  function sync(d) {
    var sum = d.querySelector('.ms-sum'), on = Array.from(d.querySelectorAll('input[type=checkbox]:checked'));
    if (!sum) return;
    sum.textContent = !on.length ? '— ყველა —' : on.length === 1 ? on[0].parentNode.querySelector('span').textContent : 'არჩეულია ' + on.length;
  }
  document.addEventListener('change', function (e) {
    var d = e.target.closest && e.target.closest('.ms-drop');
    if (d) sync(d);
  });
  document.addEventListener('click', function (e) {
    document.querySelectorAll('.ms-drop[open], .exp-status[open]').forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
  });
  // „წაშლა“ (.arch-act): გახსნისას ფოკუსი მიზეზის ველზე; „გაუქმება“ / Escape — დახურვა, ფოკუსი ღილაკზე
  document.querySelectorAll('.arch-act').forEach(function (d) {
    var s = d.querySelector('summary'), t = d.querySelector('textarea'), c = d.querySelector('[data-arch-cancel]'), p = d.querySelector('.arch-pop');
    // popover ღილაკზეა მიბმული; ღილაკი ეკრანის რომელ ნაწილშიც არ უნდა იყოს, popover ეკრანში რჩება (16px დაშორება)
    function place() {
      if (!p) return;
      p.style.transform = '';
      if (!d.open) return;
      var r = p.getBoundingClientRect(), vw = document.documentElement.clientWidth, m = 16, dx = 0;
      if (r.right > vw - m) dx = vw - m - r.right;
      if (r.left + dx < m) dx = m - r.left;
      if (dx) p.style.transform = 'translateX(' + Math.round(dx) + 'px)';
    }
    window.addEventListener('resize', place);
    d.addEventListener('toggle', function () { place(); if (d.open && t) t.focus(); });
    if (c) c.addEventListener('click', function () { d.open = false; if (s) s.focus(); });
    d.addEventListener('keydown', function (e) { if (e.key === 'Escape' && d.open) { e.preventDefault(); d.open = false; if (s) s.focus(); } });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    document.querySelectorAll('.ms-drop[open], .exp-status[open]').forEach(function (d) { d.open = false; var s = d.querySelector('summary'); if (s) s.focus(); });
  });
})();

/* გრძელი სია (მაგ. ადმინი → მომხმარებლის ხედი): ჯერ 15 სტრიქონი, „მეტის ჩვენება“ — კიდევ 15; „ნაჩვენებია X / Y“.
   სია სერვერიდან სრულადაა (ძებნა / როლი მთელ შედეგზე); JS-ის გარეშე ყველა სტრიქონი ჩანს. */
(function () {
  document.querySelectorAll('table[data-page-size]').forEach(function (t) {
    var size = parseInt(t.dataset.pageSize, 10) || 15;
    var rows = Array.from(t.tBodies[0] ? t.tBodies[0].rows : []);
    var box = t.parentNode.querySelector('.page-more');
    if (!box || rows.length <= size) return;
    var shown = size, label = box.querySelector('[data-shown]'), more = box.querySelector('[data-more]');
    function draw() {
      rows.forEach(function (r, i) { r.hidden = i >= shown; });
      label.textContent = 'ნაჩვენებია ' + Math.min(shown, rows.length) + ' / ' + rows.length;
      more.hidden = shown >= rows.length;
      more.textContent = 'მეტის ჩვენება (+' + Math.min(size, rows.length - shown) + ')';
    }
    box.hidden = false;
    more.addEventListener('click', function () { shown += size; draw(); });
    draw();
  });
})();

/* მომხმარებლის ხედი: „მენეჯერი“ ჩანს მხოლოდ „ამზომველზე“; სხვა როლზე იმალება და სუფთავდება */
(function () {
  var role = document.getElementById('va-r'), field = document.getElementById('va-m-field'), sel = document.getElementById('va-m');
  if (!role || !field || !sel) return;
  function sync() {
    var on = role.value === 'surveyor';
    field.hidden = !on;
    if (!on) sel.value = '';
  }
  role.addEventListener('change', sync);
  sync();
})();

/* სავალდებულო სტატუსი (2026-11-17): „გაგზავნა“ ვერდიქტის გარეშე და QC მენეჯერის კოდები სტატუსის გარეშე არ იგზავნება.
   ჩვენი შეტყობინება ველთან (.field-err) და ფოკუსი პირველ ცარიელზე — ბრაუზერის `required`-ის ბუშტის ნაცვლად. დაწერილი ტექსტი
   არ იშლება; „შენახვა“ (save_review) არ იბლოკება. სერვერის ხელახალი ჩვენებისას — ფოკუსი პირველ მონიშნულზე. */
(function () {
  'use strict';
  function setErr(group, on) {
    if (!group) return;
    if (on) group.setAttribute('aria-invalid', 'true'); else group.removeAttribute('aria-invalid');
    const m = group.querySelector('.field-err');
    if (m) m.hidden = !on;
  }
  function focusFirst(group) {
    const r = group && group.querySelector('input[type=radio]');
    if (!r) return;
    r.focus({ preventScroll: true });
    group.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  // ვერდიქტი — მხოლოდ „გაგზავნაზე“
  document.querySelectorAll('form.qc-review').forEach(function (f) {
    const g = f.querySelector('.req-group[data-req=verdict]');
    if (!g) return;
    f.addEventListener('submit', function (e) {
      const by = e.submitter;
      if (!by || by.value !== 'send') return;
      if (f.querySelector('input[name=verdict]:checked')) return;
      e.preventDefault();
      setErr(g, true);
      focusFirst(g);
    });
    g.addEventListener('change', function () { setErr(g, false); });
  });
  // QC მენეჯერი: ყველა ხარვეზის კოდს სტატუსი
  document.querySelectorAll('form.qcm-codes').forEach(function (f) {
    const groups = Array.from(f.querySelectorAll('.req-group[data-req=code]'));
    if (!groups.length) return;
    function empty() { return groups.filter(function (g) { return !g.querySelector('input[type=radio]:checked'); }); }
    function check() {
      const miss = empty();
      groups.forEach(function (g) { setErr(g, miss.indexOf(g) >= 0); });
      if (miss.length) focusFirst(miss[0]);
      return !miss.length;
    }
    let queued = false;
    f.addEventListener('invalid', function (e) {           // `required` რჩება (JS-ის გარეშე), მისი ბუშტი — არა
      if (!(e.target.name || '').startsWith('code__')) return;
      e.preventDefault();
      if (queued) return;
      queued = true;
      setTimeout(function () { queued = false; check(); }, 0);
    }, true);
    f.addEventListener('submit', function (e) { if (!check()) e.preventDefault(); });
    groups.forEach(function (g) { g.addEventListener('change', function () { setErr(g, false); }); });
  });
  const canon = document.querySelector('[data-canon-url]');
  if (canon && /\/action$/.test(location.pathname)) {
    try { history.replaceState(null, '', canon.dataset.canonUrl); } catch (e) { /* უგულებელყოფა */ }
  }
  const first = document.querySelector('[data-restore-focus]');
  if (first) focusFirst(first.closest('.req-group'));
})();

/* data-need="#ველი": ღილაკი (მაგ. „უარყოფა“) ცარიელ ველზე არ იგზავნება — ჩვენი შეტყობინება ფორმაში (data-need-err). */
(function () {
  'use strict';
  document.addEventListener('click', function (e) {
    const b = e.target.closest('button[data-need]');
    if (!b || !b.form) return;
    const f = b.form.querySelector(b.dataset.need);
    const msg = b.form.querySelector('[data-need-err]');
    if (f && !f.value.trim()) {
      e.preventDefault(); e.stopPropagation();
      if (msg) msg.hidden = false;
      f.setAttribute('aria-invalid', 'true');
      f.focus();
    }
  }, true);
  document.addEventListener('input', function (e) {
    const f = e.target;
    if (!f.form || f.getAttribute('aria-invalid') !== 'true') return;
    f.removeAttribute('aria-invalid');
    const msg = f.form.querySelector('[data-need-err]');
    if (msg) msg.hidden = true;
  });
})();

/* QC მენეჯერის ერთიანი ფორმა (form[data-qcm-one], 2026-11-19): ბრაუზერში იგივე შემოწმება, რაც workflow.qcm_submit-ში
   (იგივე ტექსტები; სერვერი მაინც ამოწმებს); „საჭიროა საველე მენეჯერის ჩართვა“ / მეილი — მხოლოდ „ხარვეზი რჩება“-ზე
   (როგორც ადრე); დადასტურება — ღილაკის data-confirm, მხოლოდ სწორ ფორმაზე. ახალი წესი არ არის. */
(function () {
  'use strict';
  const f = document.querySelector('form[data-qcm-one]');
  if (!f) return;
  const flags = f.querySelector('[data-stand-only]');
  const sv = f.querySelector('#c-qcm');
  const MSG_MARKS = 'მონიშნეთ QC ოპერატორის შეფასება.';
  const MSG_CORRECT = '„სწორია“ სხვა შენიშვნასთან ერთად ვერ მოინიშნება.';
  function dec() { const r = f.querySelector('input[name=decision]:checked'); return r ? r.value : ''; }
  function err(id, on, group, text) {
    const p = document.getElementById(id);
    if (!p) return;
    if (text) p.textContent = text;
    p.hidden = !on;
    if (group) group.setAttribute('aria-invalid', on ? 'true' : 'false');
  }
  function sync() {
    if (!flags) return;
    const stand = dec() === 'qcm_stand';
    flags.hidden = !stand;
    flags.querySelectorAll('input').forEach(function (i) { i.disabled = !stand; });
  }
  f.addEventListener('change', function (e) {
    const t = e.target;
    if (t.name === 'decision') { sync(); err('qcm-err-decision', false, f.querySelector('[data-req=decision]')); if (dec() !== 'qcm_stand') err('qcm-err-sv', false, sv); }
    if (t.name === 'marks') err('qcm-err-marks', false, f.querySelector('[data-req=marks]'));
  });
  if (sv) sv.addEventListener('input', function () { if (sv.value.trim()) err('qcm-err-sv', false, sv); });
  function invalid() {
    const d = dec();
    const marks = Array.from(f.querySelectorAll('input[name=marks]:checked')).map(function (i) { return i.value; });
    const mMsg = marks.indexOf(f.dataset.correct) >= 0 && marks.length > 1 ? MSG_CORRECT : '';   // შეფასება არასავალდებულოა (2026-11-21)
    const svBad = d === 'qcm_stand' && sv && !sv.value.trim();
    err('qcm-err-decision', !d, f.querySelector('[data-req=decision]'));
    err('qcm-err-sv', svBad, sv);
    err('qcm-err-marks', !!mMsg, f.querySelector('[data-req=marks]'), mMsg || MSG_MARKS);
    const first = !d ? f.querySelector('input[name=decision]') : svBad ? sv : mMsg ? f.querySelector('input[name=marks]') : null;
    if (first) {
      first.focus();
      first.scrollIntoView({ block: 'center' });
    }
    return !!first;
  }
  f.addEventListener('submit', function (e) { if (invalid()) e.preventDefault(); });
  // „გაგზავნა“ (data-confirm — Backend): არასწორ ფორმაზე დადასტურების ფანჯარა არ ჩანს — ჯერ შეცდომები ველებთან
  f.addEventListener('click', function (e) {
    const btn = e.target.closest('button[type=submit]');
    if (btn && invalid()) { e.preventDefault(); e.stopPropagation(); }
  });
  sync();
})();

/* /deputies — ერთი ფორმა (form[data-dp-one]): ადმინის ტიპის არჩევა რთავს მხოლოდ შესაბამის „მენეჯერი + მონაცვლე“
   fieldset-ს (დანარჩენი disabled — არ იგზავნება); „დანიშვნა“ გამორთულია, თუ ტიპს კანდიდატი არ ჰყავს. სერვერი ამოწმებს. */
(function () {
  'use strict';
  const f = document.querySelector('form[data-dp-one]');
  if (!f) return;
  const sets = Array.from(f.querySelectorAll('fieldset.dp-kindset'));
  const btn = f.querySelector('[data-dp-submit]');
  function sync() {
    const r = f.querySelector('input[name=kind]:checked') || f.querySelector('input[name=kind]');
    const kind = r ? r.value : (sets[0] && sets[0].dataset.kind);
    sets.forEach(function (s) { const on = s.dataset.kind === kind; s.hidden = !on; s.disabled = !on; });
    const cur = sets.find(function (s) { return s.dataset.kind === kind; });
    if (btn) btn.disabled = !!(cur && cur.querySelector('[data-none]'));
  }
  f.addEventListener('change', function (e) { if (e.target.name === 'kind') sync(); });
  sync();
})();

/* [data-details-close] — „გაუქმება“ დახურავს მშობელ <details>-ს (მაგ. „QC ოპერატორთან დაბრუნება“); ფორმა არ იგზავნება. */
document.addEventListener('click', function (e) {
  const b = e.target.closest && e.target.closest('[data-details-close]');
  if (!b) return;
  const d = b.closest('details');
  if (d) { d.open = false; const s = d.querySelector('summary'); if (s) s.focus(); }
});

/* [data-open-details="<id>"] — ✎ ღილაკი ხსნის ჩაკეცილ <details>-ს (QCM-RETURNED-SV: „ამზომველები“ → რედაქტირების ველი;
   სამიზნე შეიძლება ღია ფორმაც იყოს) და ფოკუსს ამზომველების პირველ ველზე გადაიტანს (თუ არ არის — summary-ზე). */
document.addEventListener('click', function (e) {
  const b = e.target.closest && e.target.closest('[data-open-details]');
  if (!b) return;
  const d = document.getElementById(b.getAttribute('data-open-details'));
  if (!d) return;
  if (d.tagName === 'DETAILS') d.open = true;
  const f = d.querySelector('.sv-select input, .sv-select select, .sv-add input, .sv-add select') || d.querySelector('summary');
  d.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  if (f) f.focus({ preventScroll: true });
});

/* T-049: QC ოპერატორის გასავლელი ოქმი (.qo-ws) — ამზომველების dialog და შეუნახავი ცვლილებების დაცვა.
   dialog ფორმის შიგნითაა: ველები იგივეა და შეინახება შეფასებასთან ერთად; „გაუქმება“ / Esc აბრუნებს გახსნამდე მდგომარეობას.
   „სიაში დაბრუნება“ / „შემდეგი ოქმი“ — შეუნახავ ცვლილებაზე data-confirm (საერთო დადასტურების დამმუშავებელი). */
(function () {
  'use strict';
  const dlg = document.getElementById('qo-sv-dlg');
  const list = document.getElementById('qo-sv-list');
  if (dlg && list && typeof dlg.showModal === 'function') {
    const chosen = dlg.querySelector('.sv-chosen'), all = dlg.querySelector('.sv-all');
    const mark = document.getElementById('qo-sv-dirty');
    const saved = (list.dataset.saved || '').split(',').filter(Boolean).sort().join(',');
    const savedView = Array.from(list.childNodes).map(function (n) { return n.cloneNode(true); });   // სერვერის სია (შემდგენი / მიუბმელი)
    let snap = null, states = [], allWas = false;
    function sync() {
      if (!chosen) return;
      const ids = [], frag = document.createDocumentFragment();
      chosen.querySelectorAll('label.pchip').forEach(function (lab) {
        const cb = lab.querySelector('input[name=surveyors]');
        if (!cb || !cb.checked) return;
        ids.push(cb.value);
        const c = lab.cloneNode(true); const i = c.querySelector('input'); if (i) i.remove();
        const s = document.createElement('span'); s.className = 'qo-sv-name'; s.innerHTML = c.innerHTML.trim(); frag.appendChild(s);
      });
      chosen.querySelectorAll('.pchip.off').forEach(function (p) {
        const s = document.createElement('span'); s.className = 'qo-sv-name muted'; s.textContent = p.textContent.trim(); frag.appendChild(s);
      });
      const changed = ids.slice().sort().join(',') !== saved;
      // სია ყოველთვის მიმდინარე არჩევანს ასახავს: შენახულზე დაბრუნებისას — სერვერის სია, სხვა შემთხვევაში — არჩეულიდან აწყობილი
      list.textContent = '';
      if (!changed) list.replaceChildren.apply(list, savedView.map(function (n) { return n.cloneNode(true); }));
      else if (frag.childNodes.length) list.appendChild(frag);
      else list.textContent = '—';
      if (mark) mark.hidden = !changed;
    }
    document.querySelectorAll('[data-open-dialog="qo-sv-dlg"]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (chosen) {
          snap = chosen.cloneNode(true);
          states = Array.from(chosen.querySelectorAll('input[name=surveyors]')).map(function (i) { return i.checked; });
        }
        allWas = !!(all && all.checked);
        dlg.returnValue = '';
        dlg.showModal();
        const first = dlg.querySelector('.sv-search, .sv-select');
        if (first && !first.disabled) first.focus();
      });
    });
    dlg.querySelector('[data-sv-ok]').addEventListener('click', function () { dlg.close('ok'); });
    dlg.querySelector('[data-sv-cancel]').addEventListener('click', function () { dlg.close('cancel'); });
    dlg.addEventListener('close', function () {
      if (dlg.returnValue !== 'ok' && snap && chosen) {          // გაუქმება / Esc — გახსნამდე მდგომარეობა
        chosen.replaceChildren.apply(chosen, Array.from(snap.childNodes).map(function (n) { return n.cloneNode(true); }));
        chosen.querySelectorAll('input[name=surveyors]').forEach(function (i, k) { i.checked = !!states[k]; });
        if (all) { all.checked = allWas; all.dispatchEvent(new Event('change')); }   // picker-ის სია თავიდან
      }
      snap = null;
      sync();
      const opener = document.querySelector('[data-open-dialog="qo-sv-dlg"]');
      if (opener) opener.focus();
    });
    sync();                                                        // form_restore: ბოლო ცდის არჩევანი
  }

  const f = document.querySelector('form[data-qo-guard]');
  if (!f) return;
  let dirty = false;
  function markDirty() {
    if (dirty) return;
    dirty = true;
    document.querySelectorAll('[data-qo-leave]').forEach(function (a) {
      a.dataset.confirm = 'შეფასებაში შეუნახავი ცვლილებებია — გადასვლისას დაიკარგება. გავაგრძელო?';
    });
  }
  if (f.dataset.dirty === '1') markDirty();
  function rel(t) { return t && t.closest && t.closest('form') === f && ((t.name && t.name !== 'go_next') || t.id === 'code-add'); }
  f.addEventListener('input', function (e) { if (e.isTrusted && rel(e.target)) markDirty(); });
  f.addEventListener('change', function (e) { if (e.isTrusted && rel(e.target)) markDirty(); });
  f.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('#codebox button, #code-auto, .cq-btn')) markDirty(); });
})();