/* T-073 „შეტყობინებები“ (პირველი ეტაპი) — კონვერტი ზედა ზოლში და <dialog> ეკრანის შუაში (base.html: #mail-btn, #mail-dlg).
   სერვერის კონტრაქტი (Backend, 05_TASKS/backlog/T-073.md):
     GET  /mail/badge                    → #mail-badge (htmx: load + `mail-changed`)
     GET  /mail?folder=inbox|important|unread → #mail-panel
     POST /mail/{id}/read | /mail/{id}/unread | /mail/read-all
     ★ (შეთავაზებული გაფართოება, სალომე 2026-12-07): POST /mail/{id}/star | /mail/{id}/unstar, folder=starred, counts.starred
   POST — fetch-ით (same-origin): პასუხის ტანი (fragment ან 204) არ გვჭირდება, მხოლოდ 2xx; შემდეგ `mail-changed` → მრიცხველი.
   წერილის გახსნა = წაკითხული. „მომხმარებლის ხედში“ (data-readonly) არაფერი იგზავნება.
   Esc / ფონზე დაჭერა / ✕ — დახურვა; Tab — dialog-ის შიგნით; დახურვისას ფოკუსი კონვერტზე ბრუნდება. */
(function () {
  'use strict';
  const btn = document.getElementById('mail-btn');
  const dlg = document.getElementById('mail-dlg');
  const panel = document.getElementById('mail-panel');
  if (!btn || !dlg || !panel || typeof dlg.showModal !== 'function') return;
  const errBox = dlg.querySelector('[data-mail-err]');
  const errText = dlg.querySelector('[data-mail-err-text]');
  const status = dlg.querySelector('[data-mail-status]');
  const readonly = dlg.hasAttribute('data-readonly');
  const MSG_LOAD = 'შეტყობინებები ვერ ჩაიტვირთა — შეამოწმეთ კავშირი.';
  const MSG_SAVE = 'ცვლილება ვერ შეინახა — შეამოწმეთ კავშირი და სცადეთ ხელახლა.';
  const FOCUSABLE = 'a[href], button:not([disabled]), summary, input:not([disabled]), select:not([disabled]), ' +
                    'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  let folder = 'inbox';
  let focusFolder = null;
  let downOnBackdrop = false;

  function changed() { if (window.htmx) window.htmx.trigger(document.body, 'mail-changed'); }
  function fail(msg) { if (errText) errText.textContent = msg; if (errBox) errBox.hidden = false; }
  function clearFail() { if (errBox) errBox.hidden = true; }

  function load(f) {
    if (f) folder = f;
    clearFail();
    if (!window.htmx) { fail(MSG_LOAD); return; }
    panel.setAttribute('aria-busy', 'true');
    window.htmx.ajax('GET', '/mail?folder=' + encodeURIComponent(folder), { target: panel, swap: 'innerHTML' });
  }

  function post(url) {
    return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'HX-Request': 'true' } })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r; });
  }

  // საქაღალდის მრიცხველი („წაუკითხავი“ / „ვარსკვლავიანი“) — ადგილზე, სიის ხელახლა ჩატვირთვის გარეშე (გახსნილი წერილი ღია რჩება)
  function bump(key, delta) {
    const n = panel.querySelector('[data-count="' + key + '"]');
    if (!n) return;
    const v = Math.max(0, (parseInt(n.textContent.replace(/\D/g, ''), 10) || 0) + delta);
    n.textContent = String(v);
    n.hidden = v === 0;
    if (key === 'unread') {
      const all = panel.querySelector('[data-mail-readall]');
      if (all) all.hidden = v === 0;
    }
  }
  function mark(li, unread) {
    li.classList.toggle('is-unread', unread);
    const st = li.querySelector('[data-letter-state]');
    if (st) st.textContent = unread ? ', წაუკითხავი' : '';
  }
  function letterUrl(li, what) { return '/mail/' + encodeURIComponent(li.dataset.letter) + '/' + what; }

  btn.addEventListener('click', function () {
    if (dlg.open) return;
    dlg.showModal();
    load('inbox');
  });
  dlg.addEventListener('close', function () { btn.focus(); });

  // ფონზე (::backdrop) დაჭერა ხურავს — მხოლოდ თუ დაჭერაც ფონზე დაიწყო (ტექსტის მონიშვნისას შემთხვევით არ დაიხუროს)
  dlg.addEventListener('pointerdown', function (e) { downOnBackdrop = e.target === dlg; });
  dlg.addEventListener('click', function (e) {
    if (e.target === dlg) { if (downOnBackdrop) dlg.close(); return; }
    const t = e.target.closest('button');
    if (!t || !dlg.contains(t)) return;
    if (t.hasAttribute('data-mail-close')) { dlg.close(); return; }
    if (t.hasAttribute('data-mail-retry')) { load(); return; }
    if (t.dataset.folder) {                                   // GET — htmx (hx-get); აქ მხოლოდ მდგომარეობა
      folder = t.dataset.folder; focusFolder = folder;
      clearFail(); panel.setAttribute('aria-busy', 'true');
      return;
    }
    if (readonly) return;
    if (t.hasAttribute('data-mail-readall')) {
      t.disabled = true;
      post('/mail/read-all').then(function () { changed(); load(); })
        .catch(function () { t.disabled = false; fail(MSG_SAVE); });
      return;
    }
    if (t.hasAttribute('data-mail-unread')) {
      const li = t.closest('[data-letter]');
      if (!li || li.classList.contains('is-unread')) return;
      t.disabled = true;
      post(letterUrl(li, 'unread')).then(function () {
        mark(li, true); bump('unread', 1);
        const d = li.querySelector('details');
        if (d) d.open = false;                                 // ხელახლა გახსნა ისევ წაკითხულად მონიშნავს
        const s = li.querySelector('summary');
        if (s) s.focus();
        changed();
      }).catch(function () { fail(MSG_SAVE); }).then(function () { t.disabled = false; });
      return;
    }
    if (t.hasAttribute('data-mail-star')) {                    // ★ — POST /mail/{id}/star | /unstar
      const li = t.closest('[data-letter]');
      if (!li) return;
      const on = t.getAttribute('aria-pressed') !== 'true';
      t.disabled = true;
      post(letterUrl(li, on ? 'star' : 'unstar')).then(function () {
        t.setAttribute('aria-pressed', on ? 'true' : 'false');
        bump('starred', on ? 1 : -1);
      }).catch(function () { fail(MSG_SAVE); }).then(function () { t.disabled = false; });
    }
  });

  // წერილის გახსნა = წაკითხული. toggle არ ამოდის (bubble) — capture-ით
  dlg.addEventListener('toggle', function (e) {
    const d = e.target;
    if (readonly || !d || d.tagName !== 'DETAILS' || !d.open) return;
    const li = d.closest('[data-letter]');
    if (!li || !li.classList.contains('is-unread')) return;
    mark(li, false); bump('unread', -1);                       // მაშინვე; შეცდომისას — უკან
    post(letterUrl(li, 'read')).then(function () { changed(); })
      .catch(function () { mark(li, true); bump('unread', 1); fail(MSG_SAVE); });
  }, true);

  // Tab — მხოლოდ dialog-ის შიგნით (დახურული წერილის შიგთავსი და დამალული ღილაკები გამოტოვებულია)
  dlg.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab') return;
    const items = Array.prototype.filter.call(dlg.querySelectorAll(FOCUSABLE), function (el) {
      return !el.hidden && el.getClientRects().length > 0;
    });
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    const cur = document.activeElement;
    if (e.shiftKey && (cur === first || cur === dlg)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && cur === last) { e.preventDefault(); first.focus(); }
  });

  // სია ჩაიტვირთა: მდგომარეობა ეკრანის წამკითხველს, ფოკუსი — არჩეულ საქაღალდეზე
  document.addEventListener('htmx:afterSwap', function (e) {
    if (!e.detail || e.detail.target !== panel) return;
    panel.removeAttribute('aria-busy');
    clearFail();
    const w = panel.querySelector('[data-mail-folder]');
    if (w) folder = w.dataset.mailFolder;
    if (status) status.textContent = w ? (w.dataset.mailSummary || '') : '';
    if (focusFolder) {
      const f = panel.querySelector('[data-folder="' + focusFolder + '"]');
      focusFolder = null;
      if (f) f.focus();
    }
  });
  ['htmx:responseError', 'htmx:sendError', 'htmx:timeout'].forEach(function (n) {
    document.addEventListener(n, function (e) {
      if (!e.detail || e.detail.target !== panel) return;
      panel.removeAttribute('aria-busy');
      focusFolder = null;
      fail(MSG_LOAD);
    });
  });
})();
