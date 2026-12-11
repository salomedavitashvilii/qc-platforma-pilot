// შემოწმებული პასუხები — სექციის პერიოდის ჩატვირთვა, 503 და ავტომატური ცდა (Codex QA P2-04). გაშვება: node --test tests/js
// ბრაუზერი და ქსელი არ გამოიყენება: get() და ტაიმერები ყალბია, მონაცემი — გამოგონილი.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const L = require(path.join(__dirname, '..', '..', 'app', 'static', 'js', 'stats-chk-load.js'));

const R1 = ['2026-11-02', '2026-11-08'], R2 = ['2026-10-01', '2026-10-31'];
const flush = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };
const e503 = (header, sec) => Object.assign(new Error('503'), { status: 503, retryAfterHeader: header, retryAfter: sec });

function harness(responses) {
  // responses — რიგი: მონაცემი, Error ან { defer: true } (ხელით გადაწყვეტადი პასუხი)
  const calls = [], timers = new Map(), cleared = [];
  let id = 0, draws = 0;
  const defers = [];
  const cl = L.create({
    get: (p, range, fresh) => {
      calls.push({ p, range, fresh });
      const r = responses.shift();
      if (r && r.defer) return new Promise((res, rej) => defers.push({ res, rej }));
      return r instanceof Error ? Promise.reject(r) : Promise.resolve(r);
    },
    changed: () => { draws++; },
    setTimeout: (fn, ms) => { timers.set(++id, { fn, ms }); return id; },
    clearTimeout: (t) => { cleared.push(t); timers.delete(t); },
  });
  const fire = async () => {                       // შემდეგი ტაიმერი (ცდა)
    const [k, t] = timers.entries().next().value; timers.delete(k); t.fn(); await flush(); return t.ms;
  };
  return { cl, calls, timers, cleared, defers, fire, draws: () => draws };
}

test('success → new snapshot → 503 → old data kept → automatic retry (Retry-After) → updated', async () => {
  const d1 = { period: { date_from: R1[0], date_to: R1[1] }, v: 1 }, d2 = { period: d1.period, v: 2 };
  const h = harness([d1, e503('7', 7), d2]);
  h.cl.load(R1, false); await flush();
  assert.equal(h.cl.state.data, d1);
  h.cl.load(R1, true); await flush();                                  // ახალი snapshot — იგივე პერიოდი, ქეშის გარეშე
  assert.equal(h.cl.state.data, d1, '503: ბოლო წარმატებული მონაცემი ეკრანზე რჩება');
  assert.equal(h.cl.state.err, '');
  assert.equal(h.cl.state.retrying, true);
  assert.deepEqual([...h.timers.values()].map((t) => t.ms), [7000], 'Retry-After: 7 წამი');
  assert.equal(await h.fire(), 7000);
  assert.equal(h.cl.state.data, d2, 'წარმატებული ცდის შემდეგ — ახალი მონაცემი');
  assert.equal(h.cl.state.retrying, false);
  assert.equal(h.timers.size, 0);
  assert.deepEqual(h.calls.map((c) => [c.p, c.range, c.fresh]),
    [[L.PATH, R1, false], [L.PATH, R1, true], [L.PATH, R1, true]], 'მხოლოდ checked-answers, იგივე პერიოდი');
  assert.ok(h.calls.every((c) => c.p === '/api/stats/checked-answers'), 'სრული /api/stats არ ითხოვება');
});

test('no Retry-After: bounded backoff 15/30/60 s, at most 3 retries, then stops; data kept', async () => {
  const d1 = { v: 1 };
  const h = harness([d1, e503(null, 15), e503(null, 15), e503(null, 15), e503(null, 15), { v: 'never' }]);
  h.cl.load(R1, false); await flush();
  h.cl.load(R1, true); await flush();
  const waits = [];
  while (h.timers.size) waits.push(await h.fire());
  assert.deepEqual(waits, [15000, 30000, 60000]);
  assert.equal(h.calls.length, 5, '1 + 1 + 3 ცდა — მეტი არა');
  assert.equal(h.cl.state.data, d1);
  assert.equal(h.cl.state.retrying, false);
  assert.equal(h.cl.pending(), false);
});

test('Retry-After is clamped to 5..120 s', async () => {
  const h = harness([e503('999', 999), e503('1', 1)]);
  h.cl.load(R1, false); await flush();
  assert.deepEqual([...h.timers.values()].map((t) => t.ms), [120000]);
  await h.fire();
  assert.deepEqual([...h.timers.values()].map((t) => t.ms), [5000]);
});

test('period change cancels the pending retry; the user period is not changed', async () => {
  const d1 = { v: 1 }, d3 = { v: 3 };
  const h = harness([d1, e503('10', 10), d3]);
  h.cl.load(R1, false); await flush();
  h.cl.load(R1, true); await flush();
  assert.equal(h.timers.size, 1);
  const [pendingId] = [...h.timers.keys()];
  h.cl.load(R2, false); await flush();                                 // მომხმარებელმა სხვა პერიოდი აირჩია
  assert.deepEqual(h.cleared, [pendingId], 'ძველი ცდის ტაიმერი გაუქმდა');
  assert.equal(h.timers.size, 0);
  assert.equal(h.cl.state.data, d3);
  assert.deepEqual(h.calls.map((c) => c.range), [R1, R1, R2]);
});

test('a late response of the old period does not overwrite the new period', async () => {
  const d2 = { v: 'R2' };
  const h = harness([{ defer: true }, d2]);
  h.cl.load(R1, false); await flush();                                 // R1 — პასუხი ჯერ არ მოსულა
  h.cl.load(R2, false); await flush();
  assert.equal(h.cl.state.data, d2);
  h.defers[0].res({ v: 'R1-late' }); await flush();
  assert.equal(h.cl.state.data, d2, 'დაგვიანებული R1 არ იწერება');
  const h2 = harness([{ defer: true }, d2]);                           // დაგვიანებული 503 — ცდას არ იწყებს
  h2.cl.load(R1, false); await flush();
  h2.cl.load(R2, false); await flush();
  h2.defers[0].rej(e503('5', 5)); await flush();
  assert.equal(h2.timers.size, 0);
  assert.equal(h2.cl.state.data, d2);
});

test('reset (top filters changed) cancels retry and clears the section period data', async () => {
  const h = harness([{ v: 1 }, e503('5', 5)]);
  h.cl.load(R1, false); await flush();
  h.cl.load(R1, true); await flush();
  h.cl.reset();
  assert.equal(h.timers.size, 0);
  assert.equal(h.cl.state.data, null);
});

test('first load 503 without data shows a retry notice, then the data', async () => {
  const d = { v: 1 };
  const h = harness([e503('5', 5), d]);
  h.cl.load(R1, false); await flush();
  assert.equal(h.cl.state.data, null);
  assert.match(h.cl.state.err, /ავტომატურად/);
  await h.fire();
  assert.equal(h.cl.state.data, d);
  assert.equal(h.cl.state.err, '');
});

// ── ქეშის აქტუალურობა (Codex QA, PR #48 @ a32d573): sectionApi + create ერთად, sessionStorage-ის ნაცვლად Map ─────────
function cacheHarness() {
  const store = new Map(), fetches = [], drops = [];
  const filters = 'source=all';
  const core = {
    params: () => new URLSearchParams(filters),
    fetch: (api, qs) => new Promise((res, rej) => fetches.push({ api, qs: String(qs), res, rej })),
    cache: {
      get: (api, qs) => (store.has(`${api}?${qs}`) ? { at: 0, data: store.get(`${api}?${qs}`) } : null),
      set: (api, qs, data) => { store.set(`${api}?${qs}`, data); },
      drop: (api) => { drops.push(api); for (const k of [...store.keys()]) if (k.startsWith(`${api}?`)) store.delete(k); },
    },
  };
  const SA = L.sectionApi(core);
  const cl = L.create({
    get: (p, r, fresh, cur) => { const q = SA.params(); q.set('date_from', r[0]); q.set('date_to', r[1]); return SA.get(p, q, fresh, cur).then((x) => x.data); },
    changed: () => {},
    setTimeout: () => 0, clearTimeout: () => {},
  });
  const cached = (r) => store.get(`${L.PATH}?source=all&date_from=${r[0]}&date_to=${r[1]}`);
  return { SA, cl, fetches, store, drops, cached };
}

test('late old-snapshot response is not cached; reselecting the period serves only current data', async () => {
  const h = cacheHarness();
  h.SA.noteGen('G1');
  h.cl.load(R1, false); await flush();                                 // 1. ძველი მოთხოვნა იწყება (G1)
  assert.equal(h.fetches.length, 1);
  const old = h.fetches[0];
  assert.equal(h.SA.noteGen('G2'), true);                              // 2. ახალი snapshot გამოქვეყნდა
  h.cl.load(R1, true); await flush();                                  //    იგივე პერიოდი, ქეშის გარეშე
  h.fetches[1].res({ v: 'G2-R1' }); await flush();                     // 3. ახალი მონაცემი მოვიდა
  assert.deepEqual(h.cl.state.data, { v: 'G2-R1' });
  assert.deepEqual(h.cached(R1), { gen: 'G2', data: { v: 'G2-R1' } });
  old.res({ v: 'G1-R1-late' }); await flush();                         // 4. ძველი მოთხოვნის დაგვიანებული პასუხი
  assert.deepEqual(h.cl.state.data, { v: 'G2-R1' }, 'ეკრანზე არ ჩანს');
  assert.deepEqual(h.cached(R1), { gen: 'G2', data: { v: 'G2-R1' } }, 'ქეშში არ ჩაიწერა');
  h.cl.load(R2, false); await flush(); h.fetches[2].res({ v: 'G2-R2' }); await flush();
  h.cl.load(R1, false); await flush();                                 // 5. იგივე პერიოდის ხელახლა არჩევა
  assert.equal(h.fetches.length, 3, 'ქეშიდან — ახალი მოთხოვნის გარეშე');
  assert.deepEqual(h.cl.state.data, { v: 'G2-R1' }, '6. ქეშიდან მხოლოდ აქტუალური მონაცემი');
});

test('late response of an abandoned period from the old snapshot is not cached (no newer request for that key)', async () => {
  const h = cacheHarness();
  h.SA.noteGen('G1');
  h.cl.load(R1, false); await flush();                                 // R1 — G1-ზე, პასუხი ჯერ არ მოსულა
  h.cl.load(R2, false); await flush();                                 // მომხმარებელი R2-ზე გადავიდა
  h.SA.noteGen('G2');
  h.cl.load(R2, true); await flush(); h.fetches[2].res({ v: 'G2-R2' }); await flush();
  h.fetches[0].res({ v: 'G1-R1-late' }); await flush();                // R1-ის დაგვიანებული პასუხი (ძველი ვერსია)
  assert.equal(h.cached(R1), undefined, 'ძველი ვერსიის / არააქტუალური პასუხი ქეშში არ იწერება');
  h.cl.load(R1, false); await flush();                                 // R1 თავიდან → სერვერიდან (ახალი ვერსია)
  assert.equal(h.fetches.length, 4);
  h.fetches[3].res({ v: 'G2-R1' }); await flush();
  assert.deepEqual(h.cl.state.data, { v: 'G2-R1' });
});

test('entries of the previous snapshot version are never served after a new version', async () => {
  const h = cacheHarness();
  h.SA.noteGen('G1');
  h.cl.load(R1, false); await flush(); h.fetches[0].res({ v: 'G1-R1' }); await flush();
  assert.deepEqual(h.cached(R1), { gen: 'G1', data: { v: 'G1-R1' } });
  h.SA.noteGen('G2');
  assert.deepEqual(h.drops, [L.PATH], 'ძველი ვერსიის ჩანაწერები იშლება');
  h.store.set(`${L.PATH}?source=all&date_from=${R1[0]}&date_to=${R1[1]}`, { gen: 'G1', data: { v: 'stale' } });   // მაინც დარჩა
  h.cl.load(R1, false); await flush();
  assert.equal(h.fetches.length, 2, 'G1-ის ჩანაწერი G2-ზე არ გამოიყენება');
  h.fetches[1].res({ v: 'G2-R1' }); await flush();
  assert.deepEqual(h.cl.state.data, { v: 'G2-R1' });
});

test('filters are part of the cache key; 503 / retry path is unchanged with sectionApi', async () => {
  const h = cacheHarness();
  h.SA.noteGen('G1');
  h.cl.load(R1, false); await flush();
  assert.match(h.fetches[0].qs, /^source=all&date_from=2026-11-02&date_to=2026-11-08$/);
  h.fetches[0].rej(e503('5', 5)); await flush();
  assert.equal(h.cl.state.retrying, true);
  assert.equal(h.cached(R1), undefined, '503 ქეშში არ იწერება');
});
