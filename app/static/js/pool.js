/* T-044 v1.3 — განაწილების აუზი (UI).
 * 1) ოპერატორის სია: „რიგი ივსება…“ + polling (§5): POST pool_poll.url, 30–60 წმ (retry_after) + 0–15 წმ შემთხვევით,
 *    მხოლოდ სანამ visible < min_visible; ჩერდება დამალულ გვერდზე; ერთი ჩანართი ლიდერია (localStorage-ის lease).
 * 2) ადმინის გვერდი: წესის „რომელი“ სიის გადართვა, დაბრუნების გეგმის მწკრივი (HTMX), აკრეფილი დასტური, „შევსება ახლა“-ს busy.
 * სერვერი რჩება ჭეშმარიტების წყაროდ: CSRF (same_origin), როლი, დასტურის ტექსტი — Backend ამოწმებს. */
(() => {
  'use strict';

  // ── 1. ოპერატორის polling ─────────────────────────────────────────
  // View As („მომხმარებლის ხედი“, base.html → .view-as-bar): შაბლონი ბანერს არ ხატავს; აქ — მეორე დაცვა
  const viewAs = !!document.querySelector('.view-as-bar');
  const banner = viewAs ? null : document.getElementById('pool-banner');
  if (banner) {
    const url = banner.dataset.poolUrl;
    const text = banner.querySelector('.pool-banner-text');
    const reload = banner.querySelector('.pool-banner-reload');
    const LEAD = 'qcp-pool-lead', LEASE_MS = 90000;
    const me = Math.random().toString(36).slice(2);
    let timer = 0, stopped = false, wasFilling = banner.dataset.poolFilling === '1', base = null;

    // ინტერვალი ყოველთვის [30, 60] წმ, jitter-ის ჩათვლით: max(30, retry_after) + 0–15 წმ, შემდეგ ზედა ზღვარი 60
    const MIN_S = 30, MAX_S = 60, JITTER_S = 15;
    const delayMs = (s) => {
      const base = Math.max(MIN_S, Number(s) || 0);
      return Math.round(Math.min(MAX_S, base + Math.random() * JITTER_S) * 1000);
    };
    const lead = () => {               // ერთი ჩანართი აკეთებს polling-ს; საცავი მიუწვდომელია → ყველა თავისთვის
      try {
        const now = Date.now(), cur = JSON.parse(localStorage.getItem(LEAD) || 'null');
        if (cur && cur.id !== me && cur.until > now) return false;
        localStorage.setItem(LEAD, JSON.stringify({ id: me, until: now + LEASE_MS }));
        return true;
      } catch (e) { return true; }
    };
    const release = () => {
      try { const cur = JSON.parse(localStorage.getItem(LEAD) || 'null'); if (cur && cur.id === me) localStorage.removeItem(LEAD); } catch (e) { /* ignore */ }
    };
    const show = (msg, withReload) => {
      text.textContent = msg; reload.hidden = !withReload; banner.hidden = false;
      banner.classList.toggle('is-filling', !withReload && wasFilling);
    };
    const stop = () => { stopped = true; clearTimeout(timer); release(); };
    const schedule = (sec) => { clearTimeout(timer); if (!stopped) timer = setTimeout(tick, delayMs(sec)); };

    async function tick() {
      if (stopped) return;
      if (document.hidden) return;                    // visibilitychange აგრძელებს
      if (!lead()) { schedule(60); return; }          // სხვა ჩანართი ლიდერია — მოგვიანებით ისევ შევამოწმებთ
      let r;
      try {
        r = await fetch(url, { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } });
      } catch (e) { schedule(60); return; }          // ქსელი — ჩუმად, მოგვიანებით
      if (r.status === 401 || r.status === 403 || r.status === 404) { stop(); if (!wasFilling) banner.hidden = true; else show('რიგის ავტომატური შევსება ახლა მიუწვდომელია — სია განაახლეთ მოგვიანებით.', true); return; }
      if (!r.ok) { schedule(Number(r.headers.get('Retry-After')) || 60); return; }
      let d;
      try { d = await r.json(); } catch (e) { schedule(60); return; }
      const vis = Number(d.visible) || 0, min = Number(d.min_visible) || 0;
      if (d.filling) { wasFilling = true; show('რიგი ივსება… ახალი ოქმები მალე დაემატება — გვერდის დატოვება არ არის საჭირო.', false); }
      else if (wasFilling || (base !== null && vis > base)) { show(vis >= min ? 'რიგი შეივსო — ახალი ოქმები დაემატა.' : 'რიგს ახალი ოქმები დაემატა.', true); wasFilling = false; }
      if (base === null || vis > base) base = vis;
      if (vis >= min && !d.filling) { stop(); return; }
      schedule(d.retry_after);
    }

    reload.addEventListener('click', () => location.reload());
    document.addEventListener('visibilitychange', () => { if (!document.hidden && !stopped) schedule(0); else clearTimeout(timer); });
    window.addEventListener('pagehide', release);
    if (url) schedule(banner.dataset.poolRetry); else if (!wasFilling) banner.hidden = true;
  }

  // ── 2. ადმინის გვერდი ─────────────────────────────────────────────
  const ruleForm = document.querySelector('[data-rule-form]');
  if (ruleForm) {
    const kind = ruleForm.querySelector('[data-rule-kind]');
    const sync = () => ruleForm.querySelectorAll('[data-rule-for]').forEach((s) => {
      const on = s.dataset.ruleFor === kind.value;
      s.hidden = !on; s.disabled = !on; s.required = on;
      if (on) s.id = 'r-value'; else s.removeAttribute('id');
    });
    kind.addEventListener('change', sync); sync();
  }

  document.addEventListener('click', (ev) => {
    const b = ev.target.closest('[data-rp-open]');
    if (!b) return;
    const row = document.getElementById('rp-row-' + b.dataset.rpOpen);
    if (!row) return;
    const open = row.hidden;
    if (!open) { ev.preventDefault(); ev.stopImmediatePropagation(); }   // მეორე დაჭერა — მხოლოდ დახურვა, მოთხოვნის გარეშე
    row.hidden = !open; b.setAttribute('aria-expanded', String(open));
    if (open) {
      const box = row.querySelector('.pool-rp');
      if (box && !box.childElementCount) box.innerHTML = '<p class="muted pool-rp-wait">იტვირთება…</p>';
    }
  }, true);
  document.body.addEventListener('htmx:responseError', (ev) => {
    const t = ev.detail && ev.detail.target;
    if (t && t.classList.contains('pool-rp')) t.innerHTML = '<p class="notice err">გეგმა ვერ ჩაიტვირთა (' + (ev.detail.xhr ? ev.detail.xhr.status : '—') + '). სცადეთ ხელახლა.</p>';
  });
  document.body.addEventListener('htmx:sendError', (ev) => {
    const t = ev.detail && ev.detail.target;
    if (t && t.classList.contains('pool-rp')) t.innerHTML = '<p class="notice err">კავშირი ვერ დამყარდა. სცადეთ ხელახლა.</p>';
  });

  // აკრეფილი დასტური: ღილაკი აქტიურდება ზუსტ ტექსტზე (სერვერიც ამოწმებს)
  const syncConfirm = (inp) => {
    const btn = inp.form && inp.form.querySelector('button[type=submit]');
    if (btn) btn.disabled = inp.value.trim() !== inp.dataset.confirmExact;
  };
  document.addEventListener('input', (ev) => { if (ev.target.matches('[data-confirm-exact]')) syncConfirm(ev.target); });
  const armConfirms = (root) => root.querySelectorAll('[data-confirm-exact]').forEach(syncConfirm);
  armConfirms(document);
  document.body.addEventListener('htmx:afterSwap', (ev) => armConfirms(ev.detail.target || document));
  // „შევსება ახლა“-ს busy / ორმაგი გაგზავნა — app.js-ის საერთო მოდული (T-038, data-busy-label)
})();
