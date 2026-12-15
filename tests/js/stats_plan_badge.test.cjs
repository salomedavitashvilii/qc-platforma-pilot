// „დღიური გეგმა“ — მრიცხველის / სიის განახლება: ერთი მოთხოვნა და ერთი ტაიმერი ერთდროულად (Codex QA P2, 2026-12-11).
// stats-plan-badge.js (სტატისტიკის გვერდის ღილაკი) და stats-plan.js-ის სიის ნაწილი (loadSF / sfCount).
// გაშვება: node --test tests/js/stats_plan_badge.test.cjs
// ბრაუზერი და ქსელი არ გამოიყენება: სკრიპტი vm-ში იტვირთება ყალბი document-ით; fetch და ტაიმერები ყალბია,
// პასუხებს ტესტი ხელით აბრუნებს. მონაცემი — გამოგონილი.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const JS = path.join(__dirname, '..', '..', 'app', 'static', 'js');
const BADGE_SRC = fs.readFileSync(path.join(JS, 'stats-plan-badge.js'), 'utf8');
const PLAN_SRC = fs.readFileSync(path.join(JS, 'stats-plan.js'), 'utf8');
const COUNT_API = '/api/stats/plan/shortfalls/count';
const LIST_API = '/api/stats/plan/shortfalls';
const EVERY = 300000;

const flush = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };

function fakeTimers() {
  // live — მოქმედი ტაიმერები; max — ერთდროულად მოქმედი ტაიმერების მაქსიმუმი ტესტის განმავლობაში
  const live = new Map();
  let id = 0, max = 0;
  return {
    live,
    max: () => max,
    ms: () => [...live.values()].map((t) => t.ms),
    setTimeout: (fn, ms) => { live.set(++id, { fn, ms }); max = Math.max(max, live.size); return id; },
    clearTimeout: (t) => { live.delete(t); },
    async fire() {                                   // მოქმედი ტაიმერის ამოწურვა
      assert.ok(live.size > 0, 'ტაიმერი არ არის');
      const [k, t] = live.entries().next().value;
      live.delete(k);
      t.fn();
      await flush();
      return t.ms;
    },
  };
}

function fakeFetch() {
  const calls = [];
  let active = 0, maxActive = 0;
  const fetch = (url, opts) => new Promise((resolve, reject) => {
    const call = { url, method: (opts && opts.method) || 'GET', body: opts && opts.body, aborted: false, done: false };
    active += 1; maxActive = Math.max(maxActive, active);
    const end = () => { if (!call.done) { call.done = true; active -= 1; } };
    call.resolve = (v) => { end(); resolve(v); };
    call.reject = (e) => { end(); reject(e); };
    const sig = opts && opts.signal;
    if (sig) sig.addEventListener('abort', () => { call.aborted = true; call.reject(new Error('AbortError')); });
    calls.push(call);
  });
  return {
    calls,
    active: () => active,
    maxActive: () => maxActive,
    fetch,
    to: (url) => calls.filter((c) => c.url === url && c.method === 'GET'),
    async reply(call, data, status = 200) {
      call.resolve({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(data) });
      await flush();
    },
    async fail(call) { call.reject(new TypeError('Failed to fetch')); await flush(); },
    async badJson(call) {
      call.resolve({ ok: true, status: 200, json: () => Promise.reject(new SyntaxError('bad json')) });
      await flush();
    },
  };
}

function fakeDoc(hidden) {
  const listeners = {};
  return {
    hidden: !!hidden,
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    dispatch(type) { (listeners[type] || []).forEach((fn) => fn({ type })); },
    count(type) { return (listeners[type] || []).length; },
  };
}

// ── stats-plan-badge.js ───────────────────────────────────────────────────────

function span() {
  return {
    className: '', textContent: '', attrs: {}, parent: null,
    setAttribute(k, v) { this.attrs[k] = String(v); },
    remove() { if (this.parent) { const c = this.parent.children; c.splice(c.indexOf(this), 1); this.parent = null; } },
  };
}

function badge({ hidden = false, initial = null, button = true } = {}) {
  const t = fakeTimers(), f = fakeFetch(), doc = fakeDoc(hidden);
  const btn = {
    dataset: { countApi: COUNT_API },
    children: [],
    querySelector(s) { return s === '.cnt' ? this.children.find((c) => c.className.split(' ').includes('cnt')) || null : null; },
    appendChild(c) { c.parent = this; this.children.push(c); return c; },
  };
  if (initial != null) { const c = span(); c.className = 'cnt hot'; c.textContent = String(initial); btn.appendChild(c); }
  doc.querySelector = (s) => (button && s === 'a.plan-btn[data-count-api]' ? btn : null);
  doc.createElement = () => span();
  const ctx = vm.createContext({ document: doc, fetch: f.fetch, setTimeout: t.setTimeout, clearTimeout: t.clearTimeout,
                                 AbortController });
  vm.runInContext(BADGE_SRC, ctx, { filename: 'stats-plan-badge.js' });
  const cnt = () => btn.querySelector('.cnt');
  return { t, f, doc, btn, cnt, text: () => (cnt() ? cnt().textContent : null) };
}

test('badge: no button → no timer, no request, no listener', async () => {
  const h = badge({ button: false });
  await flush();
  assert.equal(h.t.live.size, 0);
  assert.equal(h.f.calls.length, 0);
  assert.equal(h.doc.count('visibilitychange'), 0);
});

test('badge: page open → one timer, first check after 5 min (count comes from the server)', async () => {
  const h = badge({ initial: 2 });
  assert.equal(h.f.calls.length, 0);
  assert.deepEqual(h.t.ms(), [EVERY]);
  assert.equal(h.doc.count('visibilitychange'), 1);
  assert.equal(await h.t.fire(), EVERY);
  assert.equal(h.f.calls.length, 1);
  assert.equal(h.f.calls[0].url, COUNT_API);
  await h.f.reply(h.f.calls[0], { available: true, pending: 2, phase: 'ready' });
  assert.deepEqual(h.t.ms(), [EVERY], 'შემდეგი — 5 წთ-ში, ისევ ერთი ტაიმერი');
});

test('badge (a): visibilitychange ×3 while a request is in flight → one fetch, at most one timer', async () => {
  const h = badge({ hidden: true, initial: 1 });
  assert.equal(h.t.live.size, 0, 'ფარულ ჩანართზე ტაიმერი არ დგება');
  h.doc.hidden = false;
  h.doc.dispatch('visibilitychange');
  h.doc.dispatch('visibilitychange');
  h.doc.dispatch('visibilitychange');
  await flush();
  assert.equal(h.f.calls.length, 1, 'ერთი მოთხოვნა');
  assert.equal(h.t.live.size, 1);

  // ფარული → ტაიმერი ამოიწურა (მოთხოვნა ჯერ კიდევ მიმდინარეობს) → ისევ ხილული ×2: იგივე მოთხოვნას უერთდება
  h.doc.hidden = true; h.doc.dispatch('visibilitychange');
  await h.t.fire();
  assert.equal(h.f.calls.length, 1, 'ფარულ ჩანართზე მოთხოვნა არ იგზავნება');
  assert.equal(h.t.live.size, 0, 'ფარულ ჩანართზე ტაიმერი არ რჩება');
  h.doc.hidden = false;
  h.doc.dispatch('visibilitychange');
  h.doc.dispatch('visibilitychange');
  h.doc.dispatch('visibilitychange');
  await flush();
  assert.equal(h.f.calls.length, 1, 'მიმდინარე მოთხოვნას უერთდება — ახალი არ იგზავნება');
  assert.equal(h.t.live.size, 1);

  await h.f.reply(h.f.calls[0], { available: true, pending: 4, phase: 'ready' });
  assert.equal(h.text(), '4');
  assert.equal(h.t.live.size, 1);
  assert.equal(h.f.calls.length, 1);
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);
});

test('badge (b): slow request A, then B → B shown; late A does not overwrite B or reschedule', async () => {
  const h = badge({ initial: 1 });
  await h.t.fire();                                  // A
  assert.equal(h.f.calls.length, 1);
  assert.equal(h.t.live.size, 1, 'სათადარიგო ტაიმერი');
  await h.t.fire();                                  // A-ს მთელი პერიოდი პასუხი არ მოსვლია → B
  assert.equal(h.f.calls.length, 2);
  assert.equal(h.t.live.size, 1);
  const [A, B] = h.f.calls;
  assert.ok(A.aborted, 'გაჭედილი A გაუქმდა (Codex round 3)');
  assert.equal(h.f.active(), 1, 'აქტიური მხოლოდ B');
  assert.equal(h.f.maxActive(), 1, 'ერთდროულად აქტიური მოთხოვნა არასოდეს ყოფილა ორი');
  await h.f.reply(B, { available: true, pending: 5, phase: 'ready' });
  assert.equal(h.text(), '5');
  const after = [...h.t.live.keys()];
  assert.equal(after.length, 1);
  await h.f.reply(A, { available: true, pending: 2, phase: 'ready' });
  assert.equal(h.text(), '5', 'დაგვიანებული A არ იწერება');
  assert.deepEqual([...h.t.live.keys()], after, 'დაგვიანებული A ტაიმერს არ ცვლის');
  assert.equal(h.f.calls.length, 2);
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);

  // დაგვიანებული A შეცდომით — ასევე არაფერს ცვლის
  const h2 = badge({ initial: 1 });
  await h2.t.fire(); await h2.t.fire();
  await h2.f.reply(h2.f.calls[1], { available: true, pending: 7, phase: 'ready' });
  const keys2 = [...h2.t.live.keys()];
  await h2.f.fail(h2.f.calls[0]);
  assert.equal(h2.text(), '7');
  assert.deepEqual([...h2.t.live.keys()], keys2);
});

test('badge (c): hidden tab → timer fires → no fetch, no timer; visible → exactly one fetch', async () => {
  const h = badge({ initial: 1 });
  h.doc.hidden = true; h.doc.dispatch('visibilitychange');
  await h.t.fire();
  assert.equal(h.f.calls.length, 0);
  assert.equal(h.t.live.size, 0);
  h.doc.hidden = false; h.doc.dispatch('visibilitychange');
  await flush();
  assert.equal(h.f.calls.length, 1);
  assert.equal(h.t.live.size, 1);
  await h.f.reply(h.f.calls[0], { available: true, pending: 2, phase: 'ready' });
  assert.equal(h.text(), '2');

  // ცოცხალი ტაიმერით ჩანართზე დაბრუნება ახალ მოთხოვნას არ იწყებს
  h.doc.hidden = true; h.doc.dispatch('visibilitychange');
  h.doc.hidden = false; h.doc.dispatch('visibilitychange');
  await flush();
  assert.equal(h.f.calls.length, 1);
  assert.equal(h.t.live.size, 1);

  // პასუხი ფარულ ჩანართზე მოვიდა → ტაიმერი არ დგება; დაბრუნებისას — ერთი მოთხოვნა
  await h.t.fire();
  assert.equal(h.f.calls.length, 2);
  h.doc.hidden = true; h.doc.dispatch('visibilitychange');
  await h.f.reply(h.f.calls[1], { available: true, pending: 3, phase: 'ready' });
  assert.equal(h.text(), '3');
  assert.equal(h.t.live.size, 0);
  h.doc.hidden = false; h.doc.dispatch('visibilitychange'); h.doc.dispatch('visibilitychange');
  await flush();
  assert.equal(h.f.calls.length, 3);
  assert.equal(h.t.live.size, 1);
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);
});

test('badge (d): count 0 → badge removed; count 3 → "3" with aria-label; unavailable → unchanged', async () => {
  const h = badge({ initial: 7 });
  await h.t.fire();
  await h.f.reply(h.f.calls[0], { available: true, pending: 0, phase: 'ready' });
  assert.equal(h.cnt(), null);
  assert.equal(h.btn.children.length, 0);
  await h.t.fire();
  await h.f.reply(h.f.calls[1], { available: true, pending: 3, phase: 'ready' });
  const b = h.cnt();
  assert.ok(b);
  assert.equal(b.textContent, '3');
  assert.equal(b.className, 'cnt hot');
  assert.equal(b.attrs['aria-label'], '3 განსახილველი შემთხვევა');
  await h.t.fire();
  await h.f.reply(h.f.calls[2], { available: false });
  assert.equal(h.text(), '3', 'available:false — მრიცხველი უცვლელია');
  assert.equal(h.btn.children.length, 1);
  assert.deepEqual(h.t.ms(), [EVERY]);
});

test('badge (e): network error / 503 / bad JSON → one timer rescheduled, no exception, badge kept', async () => {
  const h = badge({ initial: 2 });
  await h.t.fire();
  await h.f.fail(h.f.calls[0]);
  assert.deepEqual(h.t.ms(), [EVERY], 'შეცდომის შემდეგ — ერთი ტაიმერი');
  assert.equal(h.text(), '2');
  await h.t.fire();
  await h.f.reply(h.f.calls[1], { error: 'busy' }, 503);
  assert.deepEqual(h.t.ms(), [EVERY]);
  assert.equal(h.text(), '2');
  await h.t.fire();
  await h.f.badJson(h.f.calls[2]);
  assert.deepEqual(h.t.ms(), [EVERY]);
  assert.equal(h.text(), '2');
  await h.t.fire();
  await h.f.reply(h.f.calls[3], { available: true, pending: 6, phase: 'ready' });
  assert.equal(h.text(), '6', 'შეცდომების შემდეგ განახლება გრძელდება');
  assert.equal(h.f.calls.length, 4);
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);
});

// ── stats-plan.js: სიის ნაწილი (loadSF / sfCount) ─────────────────────────────
// გვერდის საწყისი GET /api/stats/plan ტესტში 500-ით სრულდება (ფორმა და ისტორია არ იხატება) — მხოლოდ სია მოწმდება.

function plan() {
  const t = fakeTimers(), f = fakeFetch(), doc = fakeDoc(false);
  const els = new Map();
  const node = (key) => {
    if (!els.has(key)) {
      els.set(key, {
        key, hidden: false, disabled: false, value: '', textContent: '', innerHTML: '', dataset: {}, attrs: {}, on: {},
        get options() { return [...String(this.innerHTML).matchAll(/<option value="([^"]*)"/g)].map((m) => ({ value: m[1] })); },   // <select>-ისთვის
        setAttribute(k, v) { this.attrs[k] = String(v); },
        addEventListener(type, fn) { (this.on[type] = this.on[type] || []).push(fn); },
        classList: { toggle() {}, add() {}, remove() {} },
        scrollIntoView() {}, focus() {}, reset() {},
        showModal() { this.open = true; },
        close() { this.open = false; (this.on.close || []).forEach((fn) => fn({ target: this })); },
        closest() { return null; },
      });
    }
    return els.get(key);
  };
  const root = node('#plan-root');
  root.dataset.api = '/api/stats/plan';
  root.dataset.today = '2026-12-11';
  doc.getElementById = (id) => (id === 'plan-root' ? root : null);
  root.insertBefore = (n) => { els.set("#" + n.id, n); };
  doc.querySelector = (s) => (s === "#p-sync" ? els.get(s) || null : node(s));
  doc.querySelectorAll = () => [];
  doc.createElement = () => node(`new-${els.size}`);
  const ctx = vm.createContext({ document: doc, fetch: f.fetch, setTimeout: t.setTimeout, clearTimeout: t.clearTimeout,
                                 AbortController });
  vm.runInContext(PLAN_SRC, ctx, { filename: 'stats-plan.js' });
  return {
    t, f, doc, el: node,
    badge: () => String(node('#sf-pending').textContent),
    click(s) { (node(s).on.click || []).forEach((fn) => fn({ target: node(s) })); },   // პასუხს ტესტი ცალკე აბრუნებს
    posts: () => f.calls.filter((c) => c.method === 'POST'),
    fire(s, type, target = node(s)) { (node(s).on[type] || []).forEach((fn) => fn({ target, preventDefault() {} })); },
  };
}
async function boot(h) {
  await flush();
  const g = h.f.to('/api/stats/plan');
  assert.equal(g.length, 1);
  await h.f.reply(g[0], { error: 'synthetic' }, 500);
  assert.equal(h.f.to(LIST_API).length, 1, 'გვერდის გახსნისას — ერთი სიის მოთხოვნა');
}
const ready = (pending, extra) => Object.assign({ available: true, pending, phase: 'ready', rows: [], through: '2026-12-10', close_at: '20:00' }, extra || {});

test('plan page: count check in flight — visibilitychange ×3 → one /count request, at most one timer', async () => {
  const h = plan();
  await boot(h);
  await h.f.reply(h.f.to(LIST_API)[0], ready(2));
  assert.equal(h.badge(), '2');
  assert.deepEqual(h.t.ms(), [EVERY]);

  h.doc.hidden = true; h.doc.dispatch('visibilitychange');
  await h.t.fire();
  assert.equal(h.f.to(COUNT_API).length, 0, 'ფარულ ჩანართზე — არა');
  assert.equal(h.t.live.size, 0);

  h.doc.hidden = false;
  h.doc.dispatch('visibilitychange');
  h.doc.dispatch('visibilitychange');
  h.doc.dispatch('visibilitychange');
  await flush();
  assert.equal(h.f.to(COUNT_API).length, 1, 'ერთი /count მოთხოვნა');
  assert.equal(h.t.live.size, 0, 'მოთხოვნის დროს ტაიმერი არ დგას');

  await h.f.reply(h.f.to(COUNT_API)[0], { available: true, pending: 2, phase: 'ready' });
  assert.equal(h.f.to(LIST_API).length, 1, 'რიცხვი უცვლელია — სია არ იტვირთება');
  assert.deepEqual(h.t.ms(), [EVERY]);
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);
});

test('plan page: a newer list load supersedes the count check; the late count changes nothing', async () => {
  const h = plan();
  await boot(h);
  await h.f.reply(h.f.to(LIST_API)[0], ready(2));
  await h.t.fire();                                  // /count (A) — პასუხი ჯერ არ მოსულა
  assert.equal(h.f.to(COUNT_API).length, 1);

  h.el('#sf-from').value = '2026-12-01';
  h.click('#sf-recheck');
  await flush();
  assert.equal(h.posts().length, 1);
  assert.equal(h.posts()[0].url, `${LIST_API}/recheck`);
  await h.f.reply(h.posts()[0], { queued: 3 });
  assert.equal(h.f.to(LIST_API).length, 2, 'სია (B) მაშინვე იტვირთება — A-ს ნაცვლად');

  await h.f.reply(h.f.to(LIST_API)[1], ready(4, { recheck: 3 }));
  assert.equal(h.badge(), '4');
  assert.deepEqual(h.t.ms(), [20000], 'ხელახლა დათვლისას — 20 წმ');
  const keys = [...h.t.live.keys()];

  await h.f.reply(h.f.to(COUNT_API)[0], { available: true, pending: 9, phase: 'ready' });
  assert.equal(h.f.to(LIST_API).length, 2, 'დაგვიანებული /count ახალ სიას არ იწყებს');
  assert.equal(h.badge(), '4', 'დაგვიანებული /count ბეჯს არ ცვლის');
  assert.deepEqual([...h.t.live.keys()], keys, 'დაგვიანებული /count ტაიმერს არ ცვლის');
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);
});

test('plan page: loadSF while a list load is in flight joins it and runs exactly one more after it', async () => {
  const h = plan();
  await boot(h);                                     // სია (A) — პასუხი ჯერ არ მოსულა
  h.el('#sf-from').value = '2026-12-01';
  h.click('#sf-recheck');
  h.click('#sf-recheck');
  await flush();
  assert.equal(h.posts().length, 2);
  for (const p of h.posts()) await h.f.reply(p, { queued: 1 });
  assert.equal(h.f.to(LIST_API).length, 1, 'მიმდინარე სიას უერთდება — მეორე პარალელური მოთხოვნა არა');
  assert.equal(h.t.live.size, 0);

  await h.f.reply(h.f.to(LIST_API)[0], ready(2));
  assert.equal(h.f.to(LIST_API).length, 2, 'A-ს შემდეგ — ზუსტად ერთი ახალი ჩატვირთვა');
  assert.equal(h.t.live.size, 0, 'A-ს ტაიმერი ახალმა ჩატვირთვამ გააუქმა');

  await h.f.reply(h.f.to(LIST_API)[1], ready(5, { recheck: 1 }));
  assert.equal(h.badge(), '5');
  assert.equal(h.f.to(LIST_API).length, 2);
  assert.deepEqual(h.t.ms(), [20000]);
  assert.ok(h.t.max() <= 1, `ერთდროულად მაქსიმუმ ერთი ტაიმერი (იყო ${h.t.max()})`);
});

test('plan page: an in-flight history retry cannot roll back a newer successful save', async () => {
  const h = plan();
  const api = '/api/stats/plan';
  const day = '2026-12-07';
  const operators = [1, 2].map((id) => ({ id, name: 'Synthetic ' + id }));
  const reasons = [{ code: 'field', label: 'Field' }];
  const rows = operators.map(({ id, name }) => ({
    id, operator_id: id, name, day, checked: 21, norm: 35, remaining: 14, pct: 60, status: 'pending',
  }));
  const state = (count) => ({
    can_edit: true, operators, reasons, entries: operators.slice(0, count).map(({ id }) => ({
      id, group: id, operator_id: id, day, reason: 'field', pct: 60, created_at: day,
    })),
  });
  const submit = async (id) => {
    h.fire('#sf-list', 'click', { closest: (s) => s === '[data-case]' ? { dataset: { case: String(id) } } : null });
    h.el('#sf-dlg-reason').value = 'field';
    h.el('#sf-dlg-pct').value = '60';
    h.fire('#sf-dlg-form', 'submit');
    const preview = h.posts().at(-1);
    assert.equal(preview.url, api + '/preview');
    await h.f.reply(preview, { version: String(id), conflicts: [] });
    const save = h.posts().at(-1);
    assert.equal(save.url, api);
    return save;
  };

  await h.f.reply(h.f.to(api)[0], state(0));
  await h.f.reply(h.f.to(LIST_API)[0], ready(2, { rows }));
  await h.f.reply(await submit(1), state(1));
  await h.f.reply(h.f.to(api).at(-1), { error: 'temporary' }, 503);
  const secondSave = await submit(2);
  assert.equal(await h.t.fire(), 1000);
  const oldRetry = h.f.to(api).at(-1);

  await h.f.reply(secondSave, state(2));
  const fresh = h.f.to(api).at(-1);
  assert.notEqual(fresh, oldRetry);
  assert.equal(h.el('#p-count').textContent, '2 ჩანაწერი');

  await h.f.reply(oldRetry, state(1));
  assert.equal(h.el('#p-count').textContent, '2 ჩანაწერი');
  await h.f.reply(fresh, state(2));
  assert.equal(h.el('#p-count').textContent, '2 ჩანაწერი');
  assert.equal(h.posts().filter((p) => p.url === api).length, 2);
});

// ── შემთხვევის კორექტირება: ნაგულისხმევი მიზეზი (სალომე, 2026-12-15) ──────────────
// form.reset() — ბრაუზერივით: <select> სიის პირველ მიზეზზე ბრუნდება (options — საერთო ყალბი node-იდან, innerHTML-ით).
// fallback = true — ბრაუზერს showModal() არ აქვს: შემთხვევა იხსნება ქვემოთ არსებულ დიდ ფორმაში (openCase).
async function caseDialog(review, fallback = false) {
  const h = plan();
  const [form, field, pctSel] = fallback ? ['#p-form', '#p-reason', '#p-pct'] : ['#sf-dlg-form', '#sf-dlg-reason', '#sf-dlg-pct'];
  const sel = h.el(field);
  h.el(form).reset = () => { sel.value = (sel.options[0] || { value: '' }).value; h.el(pctSel).value = ''; };
  if (fallback) h.el('#sf-dlg').showModal = undefined;
  const api = '/api/stats/plan';
  const day = '2026-12-07';
  // vacation — სიაში პირველი და 0%-იანი: ძველ fallback-ში სწორედ ის ირჩეოდა და % 0-ზე იბლოკებოდა (Codex QA P2)
  const reasons = [{ code: 'vacation', label: 'Vacation', zero: true, default_pct: 0 }, { code: 'field', label: 'Field' },
                   { code: 'duty', label: 'Duty' }, { code: 'technical', label: 'Technical' }];
  const rows = [{ id: 7, operator_id: 1, name: 'Synthetic 1', day, checked: 13, norm: 35, remaining: 22, pct: 37.1, status: review ? 'reviewed' : 'pending', review }];
  await flush();
  await h.f.reply(h.f.to(api)[0], { can_edit: true, operators: [{ id: 1, name: 'Synthetic 1' }], reasons, entries: [] });
  await h.f.reply(h.f.to(LIST_API)[0], ready(review ? 0 : 1, { rows }));
  h.fire('#sf-list', 'click', { closest: (s) => s === '[data-case]' ? { dataset: { case: '7' } } : null });
  if (!fallback) assert.equal(h.el('#sf-dlg').open, true, 'ფანჯარა გაიხსნა');
  else assert.notEqual(h.el('#sf-dlg').open, true, 'ფანჯარა არ იხსნება — დიდი ფორმაა');
  const submit = () => {
    h.fire(form, 'submit');
    const p = h.posts().at(-1);
    assert.equal(p && p.url, api + '/preview');
    return JSON.parse(p.body);
  };
  return { h, sel, submit };
}

test('case dialog: a pending case opens with "duty" selected and saves it without another choice', async () => {
  const { h, sel, submit } = await caseDialog(null);
  assert.equal(sel.value, 'duty');
  assert.deepEqual(sel.options.map((o) => o.value), ['', 'field', 'duty', 'technical', 'no_adjust'], 'სხვა მიზეზები ისევ ასარჩევია');
  assert.equal(h.posts().length, 0, 'გახსნისას ავტომატური შენახვა არ ხდება');
  h.el('#sf-dlg-pct').value = '50';
  const b = submit();
  assert.equal(b.reason, 'duty');
  assert.equal(b.pct, 50);
  assert.equal(b.shortfall, 7);
});

test('case dialog: another reason can still be chosen instead of the default', async () => {
  const { h, sel, submit } = await caseDialog(null);
  sel.value = 'technical';
  h.fire('#sf-dlg-reason', 'change');
  h.el('#sf-dlg-pct').value = '75';
  assert.equal(submit().reason, 'technical');
});

test('case dialog: editing a reviewed case keeps its saved reason, not the default', async () => {
  const { h, sel, submit } = await caseDialog({ reason: 'field', label: 'Field', pct: 60, comment: '' });
  assert.equal(sel.value, 'field');
  assert.equal(h.el('#sf-dlg-pct').value, 60);
  assert.equal(h.posts().length, 0, 'გახსნისას ავტომატური შენახვა არ ხდება');
  assert.equal(submit().reason, 'field');
});

test('case dialog: a reviewed case with a reason outside the list stays unselected, as before', async () => {
  const { h, sel } = await caseDialog({ reason: 'vacation', label: 'Vacation', pct: 0, comment: '' });
  assert.equal(sel.value, '', 'განხილულზე ნაგულისხმევი არ ჩაისმება');
  h.fire('#sf-dlg-form', 'submit');
  assert.equal(h.posts().length, 0, 'მიზეზის გარეშე შენახვა არ იწყება');
});

test('fallback form (no showModal): a pending case gets "duty" and an editable percentage, not 0%', async () => {
  const { h, sel, submit } = await caseDialog(null, true);
  assert.equal(sel.value, 'duty');
  assert.equal(h.el('#p-pct').value, '', 'ვალდებულება 0-ზე არ ჩაიწერა');
  assert.equal(h.el('#p-pct').disabled, false, 'ვალდებულება არ არის დაბლოკილი');
  assert.equal(h.posts().length, 0, 'გახსნისას ავტომატური შენახვა არ ხდება');
  h.el('#p-pct').value = '50';
  const b = submit();
  assert.equal(b.reason, 'duty');
  assert.equal(b.pct, 50);
  assert.equal(b.shortfall, 7);
  assert.deepEqual(b.operators, [1]);
});

test('fallback form (no showModal): another reason can still be chosen', async () => {
  const { h, sel, submit } = await caseDialog(null, true);
  sel.value = 'technical';
  h.fire('#p-reason', 'change');
  h.el('#p-pct').value = '75';
  assert.equal(submit().reason, 'technical');
});

test('fallback form (no showModal): a reviewed case keeps its saved reason and percentage', async () => {
  const { h, sel, submit } = await caseDialog({ reason: 'field', label: 'Field', pct: 60, comment: 'synthetic note' }, true);
  assert.equal(sel.value, 'field');
  assert.equal(h.el('#p-pct').value, 60);
  assert.equal(h.el('#p-pct').disabled, false);
  assert.equal(h.el('#p-note').value, 'synthetic note');
  assert.equal(h.posts().length, 0);
  assert.equal(submit().reason, 'field');
});

test('fallback form (no showModal): a reviewed "no adjustment" case is unchanged (no duty default)', async () => {
  const { h, sel } = await caseDialog({ reason: 'no_adjust', label: 'No adjustment', pct: 100, comment: '' }, true);
  assert.equal(sel.value, 'vacation', 'როგორც ადრე — სიის პირველი მიზეზი');
  assert.equal(h.posts().length, 0);
});
