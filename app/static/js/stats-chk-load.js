/* შემოწმებული პასუხები — სექციის საკუთარი პერიოდის ჩატვირთვა (stats-insights.js; Codex QA P2-04, 2026-12-11).
 * მხოლოდ /api/stats/checked-answers — სრული /api/stats აქედან არასოდეს ითხოვება.
 *  • load(range, false) — მომხმარებლის ახალი პერიოდი: ეკრანზე „იტვირთება…“ (ძველი პერიოდის მონაცემი აღარ ჩანს).
 *  • load(range, true)  — იგივე პერიოდი ახალ snapshot-ზე: ბოლო წარმატებული მონაცემი ეკრანზე რჩება, ქეში არ გამოიყენება.
 *  • 503 → ბოლო წარმატებული მონაცემი რჩება; ავტომატური ცდა Retry-After-ით (5–120 წმ), მის გარეშე — 15 / 30 / 60 წმ;
 *    სულ არაუმეტეს 3 ცდისა, მერე ჩერდება (შემდეგი snapshot ან მომხმარებლის მოქმედება იწყებს თავიდან).
 *  • ახალი load / reset — ძველი ცდის ტაიმერი უქმდება; დაგვიანებული პასუხი (ძველი seq) არაფერს წერს.
 * sectionApi — სექციის მოთხოვნა + სესიის ქეში (stats.js-ის SC). ქეშში იწერება მხოლოდ აქტუალური პასუხი:
 *    იმავე გასაღებზე (API + პერიოდი + ფილტრები) ბოლო მოთხოვნა, იმავე snapshot-ის ვერსიაზე, სექციისთვის ჯერ კიდევ
 *    მიმდინარე (isCurrent). ჩანაწერს snapshot-ის ვერსია აწერია — ქეშიდან მხოლოდ მიმდინარე ვერსია მოდის (P2-04).
 * ტესტი: tests/js/stats_chk_load.test.cjs (node --test). */
(function (root) {
  'use strict';
  var PATH = '/api/stats/checked-answers';
  var BACKOFF = [15, 30, 60], MAX_RETRY = 3, MIN_S = 5, MAX_S = 120;

  function retryDelay(e, n) {                       // წამი: Retry-After (სერვერის) ან შეზღუდული backoff
    var raw = e && e.retryAfterHeader;
    if (raw != null && String(raw).trim() !== '' && Number.isFinite(e.retryAfter)) {
      return Math.min(MAX_S, Math.max(MIN_S, e.retryAfter));
    }
    return BACKOFF[Math.min(n, BACKOFF.length - 1)];
  }

  function create(o) {
    // o.get(path, range, fresh) → Promise<data>; o.changed() — ხელახლა დახატვა; o.setTimeout / o.clearTimeout — ტესტისთვის
    var set = o.setTimeout || function (f, ms) { return setTimeout(f, ms); };
    var clr = o.clearTimeout || function (t) { clearTimeout(t); };
    var st = { data: null, err: '', retrying: false, seq: 0 };
    var timer = 0, tries = 0;
    function cancel() { if (timer) { clr(timer); timer = 0; } st.retrying = false; tries = 0; }
    function run(seq, range, fresh) {
      timer = 0;
      var current = function () { return seq === st.seq; };     // ქეშისთვის: ეს მოთხოვნა ჯერ კიდევ მიმდინარეა
      return Promise.resolve().then(function () { return o.get(PATH, range, fresh, current); }).then(function (data) {
        if (seq !== st.seq) return;                 // სხვა პერიოდი უკვე არჩეულია — დაგვიანებული პასუხი არ იწერება
        st.data = data; st.err = ''; st.retrying = false; tries = 0;
        o.changed();
      }, function (e) {
        if (seq !== st.seq) return;
        if (e && e.status === 503 && tries < MAX_RETRY) {
          var s = retryDelay(e, tries++);
          st.retrying = true;
          if (!st.data) st.err = 'სერვერი დატვირთულია — ავტომატურად ვცდით ხელახლა…';
          timer = set(function () { run(seq, range, true); }, s * 1000);
        } else {
          st.retrying = false;
          if (!st.data) st.err = e && e.status === 503 ? 'სერვერი დატვირთულია — სცადეთ ცოტა ხანში.' : 'პერიოდის მონაცემი ვერ ჩაიტვირთა.';
        }
        o.changed();
      });
    }
    return {
      state: st,
      load: function (range, fresh) {
        cancel();
        var seq = ++st.seq;
        if (!fresh) { st.data = null; st.err = ''; }
        return run(seq, range, !!fresh);
      },
      reset: function () { cancel(); st.seq++; st.data = null; st.err = ''; },
      pending: function () { return !!timer; },
    };
  }

  function sectionApi(o) {
    // o.params() → URLSearchParams (ზედა ფილტრები); o.fetch(api, qs) → Promise<data> (ქეშის გარეშე);
    // o.cache = { get(api, qs) → {data}|null, set(api, qs, data), drop(api) } — stats.js-ის SC (sessionStorage)
    var gen = null, n = 0, last = new Map(), used = new Set();
    var key = function (api, qs) { return api + '?' + String(qs); };
    return {
      params: function () { return o.params(); },
      gen: function () { return gen; },
      noteGen: function (g) {                       // ახალი გამოქვეყნებული snapshot — ძველი ვერსიის ჩანაწერები იშლება
        if (!g || g === gen) return false;
        var had = gen; gen = g;
        if (had) used.forEach(function (a) { o.cache.drop(a); });
        return !!had;
      },
      get: function (api, qs, fresh, isCurrent) {
        used.add(api);
        var k = key(api, qs), g0 = gen;
        if (!fresh && g0) {
          var hit = o.cache.get(api, qs), v = hit && hit.data;
          if (v && v.gen === g0 && v.data !== undefined) return Promise.resolve({ data: v.data, cached: true });
        }
        var id = ++n; last.set(k, id);
        return Promise.resolve(o.fetch(api, qs)).then(function (data) {
          if (g0 && g0 === gen && last.get(k) === id && (!isCurrent || isCurrent())) o.cache.set(api, qs, { gen: g0, data: data });
          return { data: data, cached: false };
        });
      },
    };
  }

  var api = { create: create, sectionApi: sectionApi, PATH: PATH, BACKOFF: BACKOFF, MAX_RETRY: MAX_RETRY };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.QCP_CHK_LOADER = api;
})(typeof window !== 'undefined' ? window : globalThis);
