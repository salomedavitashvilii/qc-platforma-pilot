/* სტატისტიკა — ფილტრები ერთ რიგში, ყველა დიაგრამა ერთსა და იმავე ჭრილზე.
   ვიზუალი: qc-dashboard-main-ის მიდგომა (დანომრილი სექციები, ფერადი KPI, საშუალოს ხაზი,
   კოდების რეიტინგი, ყვითლიდან წითლამდე რუკა რეიტინგით, დასკვნები) „იზოხაზის“ ტოკენებით.
   ფერები: დადებითი #0a8f5f · რეკომენდაცია #e08600 · უარყოფითი #d92d20 — ყოველ დიაგრამას
   ცხრილი ახლავს (ფერი მარტო მნიშვნელობას არ ატარებს). მონაცემი — მხოლოდ /api/stats. */
(function () {
  'use strict';
  const C = {
    pos: '#0a8f5f', rec: '#e08600', neg: '#d92d20', series: '#2a55d9', crit: '#d92d20',
    ink: '#14181f', ink2: '#4b505c', muted: '#6f737d', grid: '#e4e0d5', axis: '#d3cec1',
    surface: '#fcfbf8', empty: '#efece4',
    ramp: ['#fffbe0', '#ffe7a0', '#fbc75a', '#f4913a', '#dc3f1c', '#8f1a10'],
  };
  const MIN_ZONE = 10;               // ზონა <10 შემოწმებით ფერს არ იღებს (qc-dashboard-main-ის წესი)
  // ჩარჩოს და მონაცემის ფერები app.css-ის ტოკენებიდან — ღია და მუქი თემისთვის
  function themeColors() {
    const s = getComputedStyle(document.documentElement);
    const v = (name, fb) => (s.getPropertyValue(name) || '').trim() || fb;
    const dark = document.documentElement.dataset.theme === 'dark';
    Object.assign(C, {
      ink: v('--text', C.ink), ink2: v('--text-2', C.ink2), muted: v('--muted', C.muted),
      grid: v('--hairline', C.grid), axis: v('--border-strong', C.axis), surface: v('--card', C.surface),
      empty: v('--sunk', C.empty), series: v('--accent', C.series),
      pos: v('--pos', C.pos), rec: v('--major', C.rec), neg: v('--neg', C.neg), crit: v('--crit', C.crit),
      ramp: dark ? ['#3a3417', '#6b5419', '#a3701c', '#c95a22', '#e0442a', '#ff8a7a'] : ['#fffbe0', '#ffe7a0', '#fbc75a', '#f4913a', '#dc3f1c', '#8f1a10'],
    });
  }
  themeColors();
  document.addEventListener('qcp:theme', () => { themeColors(); if (last) render(last); });

  const FONT = '"Noto Sans Georgian", "Segoe UI", system-ui, sans-serif';
  const fmt = (n) => (n === null || n === undefined) ? '—' :
    (Number.isInteger(n) ? n.toLocaleString('en-US').replace(/,/g, ' ') : (Math.round(n * 10) / 10).toString());
  const pct = (n) => (n === null || n === undefined) ? '—' : `${fmt(n)}%`;
  const p1 = (n) => Math.round(n * 10) / 10;
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const charts = {};
  let zonesGeo = null;
  let last = null;
  let trendMode = 'pct';
  let trendUser = false;           // მომხმარებელმა ხელით აირჩია? თუ არა — ≥30-იანი დღის / კვირის გარეშე ავტომატურად „რაოდენობა“
  let trendBy = 'day';             // დღიურად (ნაგულისხმევი) | კვირეულად — ორივე /api/stats-ის ერთ პასუხშია
  const UNIT = { day: { pl: 'დღეების', in: 'დღეში', one: 'ერთ დღეშია' }, week: { pl: 'კვირების', in: 'კვირაში', one: 'ერთ კვირაშია' } };
  const trendData = (d) => (d ? (trendBy === 'day' ? (d.trend_daily || []) : (d.trend || [])) : null);

  function chart(id) {
    const el = document.getElementById(id);
    if (!el) return null;
    if (!charts[id] || charts[id].getDom() !== el) charts[id] = echarts.init(el, null, { renderer: 'canvas' });
    return charts[id];
  }
  window.addEventListener('resize', () => Object.values(charts).forEach((c) => c && c.resize()));
  // სახელების ღერძი: ECharts-ის containLabel ქართულ წარწერას ზოგჯერ ნაკლებად ზომავს და პირველი ასო იჭრება
  // (მაგ. „ადმინისტრატორი“). სიგანე იზომება იმავე შრიფტით canvas-ზე; grid.left = წარწერა + დაშორება.
  const measureCtx = document.createElement('canvas').getContext('2d');
  function nameGrid(names, px, g) {
    measureCtx.font = `${px || 11.5}px ${FONT}`;
    const w = names.reduce((m, s) => Math.max(m, measureCtx.measureText(String(s ?? '')).width), 0);
    return Object.assign({ right: 48, top: 8, bottom: 26 }, g, { left: Math.ceil(w * 1.06) + 24, containLabel: false });
  }
  window.QCP_NAME_GRID = nameGrid;

  const tip = () => ({
    backgroundColor: C.surface, borderColor: C.axis, borderWidth: 1, padding: [9, 12],
    textStyle: { color: C.ink, fontFamily: FONT, fontSize: 12.5 },
    extraCssText: 'box-shadow:0 10px 28px rgba(16,24,40,.16);border-radius:10px;',
  });
  const base = () => ({
    aria: { enabled: true },
    textStyle: { fontFamily: FONT, color: C.ink, fontSize: 12 },
    grid: { left: 8, right: 16, top: 16, bottom: 8, containLabel: true },
    tooltip: tip(),
    animationDuration: 700, animationEasing: 'cubicOut',
  });
  const axisCat = () => ({ axisLine: { lineStyle: { color: C.axis } }, axisTick: { show: false }, axisLabel: { color: C.ink2, fontFamily: FONT, fontSize: 11.5 }, splitLine: { show: false } });
  const axisVal = (unit) => ({ axisLine: { show: false }, axisTick: { show: false }, name: unit || '', nameTextStyle: { color: C.muted, fontSize: 11 },
    axisLabel: { color: C.muted, fontFamily: FONT, fontSize: 11, formatter: unit === '%' ? '{value}%' : '{value}' },
    splitLine: { lineStyle: { color: C.grid, type: 'dashed' } } });
  // სიმძიმე: კოდი შეიძლება ცნობარში არ იყოს (outer join) — მაშინ „—“ და არა „მნიშვნელოვანი“
  const SEV = { Critical: 'კრიტიკული', Major: 'მნიშვნელოვანი' };
  const sevLabel = (s) => SEV[s] || '—';
  const sevColor = (s) => (s === 'Critical' ? C.crit : s === 'Major' ? C.rec : C.muted);
  const dot = (c) => `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${c};margin-right:6px"></span>`;

  // ── ფილტრები ──────────────────────────────────────────────────
  const form = document.getElementById('stats-filters');
  const range = document.getElementById('s-range');
  const dFrom = document.getElementById('s-from');
  const dTo = document.getElementById('s-to');
  // ადგილობრივი თარიღი (არა UTC) — თბილისში 00:00–04:00 შუალედში „დღეს“ წინა დღეზე აღარ გადადის
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  function applyRange() {
    const v = range.value;
    const today = new Date();
    if (v === 'all') { dFrom.value = ''; dTo.value = ''; }
    else if (v === 'today') { dFrom.value = iso(today); dTo.value = iso(today); }
    else if (v === 'yesterday') { const y = new Date(today); y.setDate(y.getDate() - 1); dFrom.value = iso(y); dTo.value = iso(y); }
    else if (v === 'thismonth') { dFrom.value = iso(new Date(today.getFullYear(), today.getMonth(), 1)); dTo.value = iso(today); }
    else if (/^\d+$/.test(v)) { const f = new Date(today); f.setDate(f.getDate() - Number(v) + 1); dFrom.value = iso(f); dTo.value = iso(today); }
    else if (v === 'year') { dFrom.value = `${today.getFullYear()}-01-01`; dTo.value = iso(today); }
    else if (v.startsWith('m')) { const o = range.selectedOptions[0]; dFrom.value = o.dataset.from; dTo.value = o.dataset.to; }
  }
  range.addEventListener('change', () => { applyRange(); syncQuick(); if (range.value !== 'custom') load(); });
  // „მეტი ფილტრი“: დამატებითი ველები (.f-more) ჩაკეცილია; აქტიური დამატებითი ფილტრი — ღილაკზე რიცხვით და ღიად
  const moreBtn = document.getElementById('s-more');
  function syncMore(open) {
    if (!moreBtn) return;
    const n = Array.from(form.querySelectorAll('.f-more select, .f-more input')).filter((e) => e.value).length;
    if (open !== undefined) form.classList.toggle('more', open);
    else if (n) form.classList.add('more');
    const on = form.classList.contains('more');
    moreBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
    moreBtn.textContent = (on ? 'ნაკლები ფილტრი' : 'მეტი ფილტრი') + (n ? ` (${n})` : '');
  }
  if (moreBtn) moreBtn.addEventListener('click', () => syncMore(!form.classList.contains('more')));
  form.addEventListener('change', () => syncMore());
  form.addEventListener('reset', () => setTimeout(() => syncMore(false), 0));
  // სწრაფი პერიოდი — იგივე „პერიოდის“ არჩევანი, ერთი დაჭერით
  const quick = document.getElementById('s-quick');
  function syncQuick() { if (quick) quick.querySelectorAll('[data-range]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.range === range.value ? 'true' : 'false')); }
  if (quick) quick.addEventListener('click', (e) => {
    const b = e.target.closest('[data-range]');
    if (!b) return;
    range.value = b.dataset.range; range.dispatchEvent(new Event('change'));
  });
  [dFrom, dTo].forEach((i) => i.addEventListener('change', () => { range.value = 'custom'; syncQuick(); }));
  form.addEventListener('submit', (e) => { e.preventDefault(); load(); });
  form.addEventListener('reset', () => setTimeout(() => { range.value = 'all'; applyRange(); load(); }, 0));
  form.querySelectorAll('select:not(#s-range)').forEach((s) => s.addEventListener('change', load));

  const modeSeg = document.getElementById('trend-mode');
  if (modeSeg) modeSeg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-mode]');
    if (!b) return;
    trendMode = b.dataset.mode; trendUser = true;
    modeSeg.querySelectorAll('[data-mode]').forEach((x) => x.setAttribute('aria-pressed', x === b ? 'true' : 'false'));
    if (last && last.trend) renderTrend(trendData(last));
  });
  const bySeg = document.getElementById('trend-by');
  if (bySeg) bySeg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-by]');
    if (!b || b.dataset.by === trendBy) return;
    trendBy = b.dataset.by; trendEnd = null;
    if (last && last.trend) renderTrend(trendData(last));
  });

  function params() {
    const p = new URLSearchParams();
    new FormData(form).forEach((v, k) => { if (k !== 'range' && v) p.set(k, v); });
    return p;
  }
  function restore() {
    const q = new URLSearchParams(location.search);
    q.forEach((v, k) => { const el = form.elements[k]; if (el) el.value = v; });
    if (q.get('date_from') || q.get('date_to')) range.value = 'custom';
    if (typeof syncMore === 'function') syncMore();
  }
  function scope() {
    const el = document.getElementById('stats-scope');
    if (!el) return;
    const parts = [];
    form.querySelectorAll('select, input').forEach((f) => {
      if (!f.value || f.type === 'hidden' || f.id === 's-range' && f.value === 'all') return;
      const lbl = form.querySelector(`label[for="${f.id}"]`);
      const val = f.tagName === 'SELECT' ? f.selectedOptions[0].textContent : f.value;
      parts.push(`${esc(lbl ? lbl.textContent.replace(/\s*\(.*\)/, '') : f.name)}: <b>${esc(val)}</b>`);
    });
    el.innerHTML = parts.length ? parts.join(' · ') : 'ჭრილი: <b>მთელი სისტემა, მთელი პერიოდი</b>';
    const x = document.getElementById('xlsx');            // Excel — იგივე ჭრილი, რაც ეკრანზე
    if (x) x.title = 'ჩამოიტვირთება მიმდინარე ფილტრებით: ' + (el.textContent || '');
  }

  // ── ოპერატორების შედარება (/api/stats/operators) ─────────────────────────
  let opsData = null, opsMetric = 'passed', opsView = 'total', opsBy = 'week';
  const opsSec = document.getElementById('ops-cmp');
  function segPress(id, attr, val) {
    const el = document.getElementById(id);
    if (el) el.querySelectorAll(`[data-${attr}]`).forEach((b) => b.setAttribute('aria-pressed', b.dataset[attr] === val ? 'true' : 'false'));
  }
  async function loadOps(p, fresh = false) {                      // fresh — ამ კონკრეტული ჩატვირთვის რეჟიმი (F5 / განახლება)
    if (!opsSec) return;
    const q = new URLSearchParams(p); q.set('by', opsBy);
    const my = ++opsSeq;
    let data;
    clearTimeout(opsRetryT);
    try {
      data = (await getJSON('/api/stats/operators', q.toString(), fresh, () => my === opsSeq)).data;   // `by` — გასაღებში (q-ში)
    } catch (e) {
      if (my !== opsSeq) return;
      if (e.status === 503) {                                      // T-040: დატვირთულია — სექცია რჩება, თავიდან ცდა
        const sub = document.getElementById('ops-sub');
        const again = opsRetryN < RETRY_MAX;
        if (sub && !opsSec.hidden) sub.textContent = busyText(e, again);
        if (again) {
          opsRetryN += 1;
          opsRetryT = setTimeout(() => { if (my === opsSeq) loadOps(p, fresh); }, e.retryAfter * 1000);
        }
        return;
      }
      if (e.status === 401) { wipeAll(401); return; }              // T-040: სესია დასრულდა — ყველაფერი იშლება
      if (e.status === 403) { wipeOps(); return; }                 // ამ როლს შედარება (აღარ) ეკუთვნის — მისი მონაცემი იშლება
      opsSec.hidden = true; return;
    }
    opsRetryN = 0;
    if (my !== opsSeq) return;                                     // დაგვიანებული პასუხი — უგულებელყოფა
    opsData = data;
    if (opsData.denied) { opsSec.hidden = true; return; }
    opsSec.hidden = false;
    renderOps();
  }
  function renderOps() {
    const d = opsData;
    if (!d) return;
    const mbox = document.getElementById('ops-metric');
    if (mbox && !mbox.options.length) {
      mbox.innerHTML = Object.entries(d.metrics || {}).map(([k, m]) => `<option value="${esc(k)}">${esc(m.label)}</option>`).join('');
    }
    if (mbox) mbox.value = opsMetric;
    segPress('ops-view', 'view', opsView); segPress('ops-by', 'by', opsBy);
    const bySeg = document.getElementById('ops-by'); if (bySeg) bySeg.hidden = opsView === 'total';
    const meta = (d.metrics || {})[opsMetric] || { label: opsMetric, unit: '' };
    const isPct = meta.unit === '%';
    const isPlan = opsMetric === 'plan_pct';                         // გეგმის შესრულება 100%-ს შეიძლება გადააჭარბოს
    const cap = isPct && !isPlan ? 100 : null, faint = isPct && !isPlan;
    const ops = (d.operators || []).filter((o) => o.totals && (o.totals.passed || o.totals.checked || o.totals.rechecked));
    const sub = document.getElementById('ops-sub');
    if (sub) sub.textContent = `${meta.label} (${meta.unit})` + (d.date_from ? ` · ${d.date_from} — ${d.date_to}` : '') +
      (opsMetric === 'daily_avg' ? ' · შემოწმებული ÷ დღეები, როცა ≥1 ოქმი შემოწმდა' : '') +
      (opsMetric === 'adj_daily_avg' ? ' · შემოწმებული ÷ სამუშაო დღის ეკვივალენტი (გეგმის კორექტირებით)' : '') +
      (isPlan ? ' · შემოწმებული ÷ გეგმა (ნორმა × ვალდებულება); „—“ — გეგმა 0' : '') +
      (opsMetric === 'negative_rate' ? ` · უარყოფითი ÷ შემოწმებული; ${d.reliable_min}-ზე ნაკლებ შემოწმებაზე — მცირე შერჩევა (ფერმკრთალი)` : '');
    const note = document.getElementById('ops-note');
    const un = d.unassigned && (d.unassigned.passed || d.unassigned.checked);
    if (note) { note.hidden = !un; if (un) note.textContent = `ოპერატორი ვერ დადგინდა: ${fmt(d.unassigned.checked || 0)} შემოწმებული ოქმი (დიაგრამაში არ შედის).`; }
    const ch = chart('ch-ops');
    if (!ch) return;
    const el = document.getElementById('ch-ops');
    if (opsView === 'total') {
      const rows = ops.slice().sort((a, b) => (b.totals[opsMetric] || 0) - (a.totals[opsMetric] || 0));
      el.style.height = Math.max(200, rows.length * 30 + 60) + 'px'; ch.resize();
      ch.setOption(Object.assign(base(), {
        grid: nameGrid(rows.map((o) => o.name), 11.5, { right: 48, top: 8 }),
        tooltip: Object.assign(tip(), { trigger: 'axis', axisPointer: { type: 'shadow' },
          formatter: (ps) => { const o = rows[ps[0].dataIndex]; return `<b>${esc(o.name)}</b><br>${esc(meta.label)}: <b>${o.totals[opsMetric] === null ? '—' : fmt(o.totals[opsMetric])}${isPct ? '%' : ''}</b>` +
            `<br><span style="color:${C.muted}">შემოწმებული: ${fmt(o.totals.checked)} · აქტიური დღე: ${fmt(o.totals.active_days)}</span>` + (isPlan && o.totals.plan != null ? `<br><span style="color:${C.muted}">გეგმა: ${fmt(o.totals.plan)} ოქმი</span>` : '') + (faint && !o.totals.reliable ? '<br>მცირე შერჩევა' : ''); } }),
        graphic: rows.length ? [] : [emptyGraphic('არჩეულ ჭრილში ოპერატორის მონაცემი არ არის.')],
        xAxis: Object.assign({ type: 'value', max: cap }, axisVal(isPct ? '%' : ''), { name: '' }),
        yAxis: Object.assign({ type: 'category', inverse: true, data: rows.map((o) => o.name) }, axisCat()),
        series: [{ type: 'bar', barMaxWidth: 22, data: rows.map((o) => ({ value: o.totals[opsMetric],
          itemStyle: { color: C.series, opacity: faint && !o.totals.reliable ? 0.35 : 1, borderRadius: [0, 4, 4, 0] } })),
          label: { show: true, position: 'right', color: C.ink2, fontSize: 10.5, formatter: (q) => (q.value === null || q.value === undefined ? '—' : fmt(q.value) + (isPct ? '%' : '')) } }],
      }), true);
      return;
    }
    el.style.height = ''; ch.resize();
    const x = (d.buckets || []).map((b) => b.label);
    ch.setOption(Object.assign(base(), {
      legend: { type: 'scroll', top: 0, left: 0, textStyle: { color: C.ink2, fontFamily: FONT }, itemWidth: 12, itemHeight: 8 },
      grid: { left: 8, right: 12, top: 40, bottom: 8, containLabel: true },
      tooltip: Object.assign(tip(), { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v) => (v === null || v === undefined ? '—' : fmt(v) + (isPct ? '%' : '')) }),
      graphic: x.length && ops.length ? [] : [emptyGraphic('არჩეულ ჭრილში ოპერატორის მონაცემი არ არის.')],
      xAxis: Object.assign({ type: 'category', data: x }, axisCat()),
      yAxis: Object.assign({ type: 'value', max: cap, minInterval: isPct ? 0 : 1 }, axisVal(isPct ? '%' : ''), { name: '' }),
      series: ops.map((o) => ({ name: o.name, type: 'bar', barMaxWidth: 18, emphasis: { focus: 'series' }, data: (o.series || {})[opsMetric] || [] })),
    }), true);
  }
  const metricSel = document.getElementById('ops-metric');
  if (metricSel) metricSel.addEventListener('change', () => { opsMetric = metricSel.value; renderOps(); });
  [['ops-view', 'view'], ['ops-by', 'by']].forEach(([id, attr]) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('click', (e) => {
      const b = e.target.closest(`[data-${attr}]`);
      if (!b) return;
      if (attr === 'view') { opsView = b.dataset.view; renderOps(); }
      else { opsBy = b.dataset.by; loadOps(params()); }
    });
  });

  // ── Session Cache (2026-11-18): sessionStorage, გასაღები = სესიის ნიშანი (#stats-root[data-cache-scope]) + API + სრული
  //    ფილტრები. გვერდზე დაბრუნებისას (მენიუ / Back) — შენახული; F5 / Reload და „მონაცემების განახლება“ — სერვერიდან.
  //    ნიშანი შეიცვალა (სხვა სესია / მომხმარებელი / View As) → ძველი `qcp-stats:` ჩანაწერები იშლება. ცარიელი ნიშანი ან
  //    sessionStorage-ის ნებისმიერი შეცდომა → ჩვეულებრივი მოთხოვნა (cache-ის გარეშე).
  const SC = (() => {
    const PFX = 'qcp-stats:';
    const root = document.getElementById('stats-root');
    const scopeV = (root && root.dataset.cacheScope) || '';
    let on = !!scopeV;
    const keys = () => { const out = []; for (let i = 0; i < sessionStorage.length; i++) { const k = sessionStorage.key(i); if (k && k.startsWith(PFX)) out.push(k); } return out; };
    const purge = () => { try { keys().forEach((k) => sessionStorage.removeItem(k)); } catch (e) { /* უგულებელყოფა */ } };
    try {
      if (on) {
        if (sessionStorage.getItem(PFX + 'scope') !== scopeV) { purge(); sessionStorage.setItem(PFX + 'scope', scopeV); }
      } else {
        purge();                                                     // ნიშნის გარეშე — არაფერი რჩება და არაფერი ინახება
      }
    } catch (e) { on = false; }
    const nav = (performance.getEntriesByType && performance.getEntriesByType('navigation')[0]) || null;
    const key = (api, qs) => `${PFX}${scopeV}|${api}?${qs}`;
    const ticket = new Map();                                       // გასაღები → ბოლო გაგზავნილი მოთხოვნის ნომერი
    let nTicket = 0;
    return {
      reload: !!(nav && nav.type === 'reload'),                     // F5 — პირველი ჩატვირთვა ორივე API-ს თავიდან ითხოვს
      get(api, qs) {
        if (!on) return null;
        try { const v = sessionStorage.getItem(key(api, qs)); return v ? JSON.parse(v) : null; } catch (e) { return null; }
      },
      set(api, qs, data) {
        if (!on) return;
        const v = JSON.stringify({ at: Date.now(), data });
        try { sessionStorage.setItem(key(api, qs), v); } catch (e) {
          try { keys().filter((k) => k !== PFX + 'scope').forEach((k) => sessionStorage.removeItem(k)); sessionStorage.setItem(key(api, qs), v); } catch (e2) { /* ვერ შეინახა — უბრალოდ არ ვინახავთ */ }
        }
      },
      // F5 / „განახლება“: განახლებამდე შენახული ყველა ჩანაწერი ძველია — ვშლით (ნიშანი რჩება), რომ პარალელურმა
      // ჩვეულებრივმა ჩატვირთვამ (სხვა ფილტრი / `by`) ძველი მონაცემი აღარ აიღოს
      dropData() { if (!on) return; try { keys().filter((k) => k !== PFX + 'scope').forEach((k) => sessionStorage.removeItem(k)); } catch (e) { /* უგულებელყოფა */ } },
      // T-040: 403 მხოლოდ ერთ API-ზე (მაგ. ოპერატორების შედარება) — იშლება მხოლოდ მისი ჩანაწერები
      dropApi(api) { if (!on) return; try { keys().filter((k) => k.startsWith(`${PFX}${scopeV}|${api}?`)).forEach((k) => sessionStorage.removeItem(k)); } catch (e) { /* უგულებელყოფა */ } },
      take(api, qs) { const t = ++nTicket; ticket.set(key(api, qs), t); return t; },
      latest(api, qs, t) { return ticket.get(key(api, qs)) === t; },
    };
  })();
  // cache → ან სერვერი. cache-ში იწერება მხოლოდ აქტუალური პასუხი: isCurrent() — მოთხოვნა ჯერ კიდევ ბოლოა ეკრანისთვის
  // (ფილტრი არ შეცვლილა) და იმავე გასაღებზე მის შემდეგ ახალი მოთხოვნა არ გაგზავნილა (გადაფარული მოთხოვნები).
  // T-040: მიმდინარე მოთხოვნები (AbortController → API) — 401 / 403-ზე უქმდება (abortRequests); დაგვიანებული პასუხი
  // cache-ში მაინც ვერ ჩაიწერება: isCurrent() ამ დროს უკვე false-ია (loadSeq / opsSeq გაიზარდა).
  const inflight = new Map();
  function abortRequests(api) {
    inflight.forEach((a, ac) => { if (!api || a === api) { try { ac.abort(); } catch (x) { /* უგულებელყოფა */ } inflight.delete(ac); } });
  }
  async function getJSON(api, qs, fresh, isCurrent) {
    if (!fresh) {
      const hit = SC.get(api, qs);
      if (hit && hit.data !== undefined) return { data: hit.data, at: hit.at, cached: true };
    }
    const t = SC.take(api, qs);
    const ac = typeof AbortController === 'function' ? new AbortController() : null;
    if (ac) inflight.set(ac, api);
    try {
      const r = await fetch(`${api}?${qs}`, ac ? { headers: { Accept: 'application/json' }, signal: ac.signal } : { headers: { Accept: 'application/json' } });
      if (!r.ok) {
        const e = new Error(r.status); e.status = r.status;
        if (r.status === 503) {                                    // T-040: დატვირთულია — Retry-After + სერვერის ტექსტი
          e.retryAfter = retryAfterSec(r.headers.get('Retry-After'));
          e.retryAfterHeader = r.headers.get('Retry-After');      // null — სათაური არ არის (stats-chk-load.js: backoff)
          try { const b = await r.json(); if (b && typeof b.error === 'string') e.msg = b.error; } catch (x) { /* სხეული არ არის */ }
        }
        throw e;
      }
      const data = await r.json();
      if (isCurrent() && SC.latest(api, qs, t)) SC.set(api, qs, data);
      return { data, at: Date.now(), cached: false };
    } finally { if (ac) inflight.delete(ac); }
  }

  // stats-insights.js: სექციის საკუთარი პერიოდი — ზედა ფილტრები + იგივე სესიის ქეში (SC); მთლიანი სტატისტიკა არ ითვლება.
  // ქეშში ჩაწერას აქ არ ვაკეთებთ (isCurrent → false): აქტუალურობას და snapshot-ის ვერსიას ამოწმებს
  // stats-chk-load.js → sectionApi (P2-04)
  window.QCP_STATS_CORE = { params: () => params(), fetch: (api, qs) => getJSON(api, qs, true, () => false).then((x) => x.data),
    cache: { get: (api, qs) => SC.get(api, qs), set: (api, qs, data) => SC.set(api, qs, data), drop: (api) => SC.dropApi(api) } };

  // ── T-040: სერვერის snapshot (≤ 10 წთ) ────────────────────────────────
  //    computed_at — „YYYY-MM-DDTHH:MM:SS+04:00“, რიცხვების გამოთვლის დრო თბილისით. HH:MM სტრიქონიდან იკითხება —
  //    ბრაუზერის სასაათო სარტყელი მას არ ცვლის. ველი არ არის (ძველი სერვერი) → ძველი „მონაცემი: HH:MM“ (მიღების დრო).
  //    503 — Retry-After წამი (ან HTTP-თარიღი), 5–120 წმ-ის ფარგლებში, ნაგულისხმევი 15; ავტომატური ცდა ≤ 3-ჯერ ზედიზედ.
  const SNAP_MIN = 10, RETRY_MAX = 3;
  function retryAfterSec(v) {
    let s = Number(v);
    if (v === null || v === '' || !Number.isFinite(s)) { const t = Date.parse(v || ''); s = Number.isFinite(t) ? (t - Date.now()) / 1000 : 15; }
    return Math.min(120, Math.max(5, Math.round(s)));
  }
  function computedHHMM(d) {
    const m = d && typeof d.computed_at === 'string' ? /T(\d{2}):(\d{2})/.exec(d.computed_at) : null;
    return m ? `${m[1]}:${m[2]}` : '';
  }
  function showAsOf(at, cached, data) {
    const el = document.getElementById('stats-asof');
    if (RS.applies(data)) { RS.apply(data); if (cached) RS.probe(); return; }   // გეგმური განახლება; შენახულზე — მიმდინარე მდგომარეობა
    if (!el || !at) return;
    const hm = computedHHMM(data);
    const tail = cached ? ' (შენახული)' : '';
    el.textContent = '';
    if (!hm) {
      const d = new Date(at);
      el.textContent = `მონაცემი: ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}${tail}`;
      el.removeAttribute('title');
      return;
    }
    const main = document.createElement('span');
    main.textContent = `განახლდა ${hm}${tail}`;
    const hint = document.createElement('span');
    hint.className = 'stats-asof-hint';
    hint.textContent = ` · ახლდება ყოველ ${SNAP_MIN} წთ-ში`;
    el.append(main, hint);
    el.title = `სტატისტიკა სერვერზე ითვლება არაუმეტეს ${SNAP_MIN} წუთში ერთხელ. „განახლდა“ — რიცხვების გამოთვლის დრო; ` +
      'ახლად შემოწმებული ოქმი სტატისტიკაში მომდევნო განახლებისას გამოჩნდება.';
  }
  // ── გეგმური განახლება (Backend-ის კონტრაქტი: handoff/statistics-v2/CODEX-SCHEDULED-SNAPSHOTS-CONTRACT.md) ─────────
  //    /api/stats-ის დამატებითი ველები: last_successful_refresh_at, next_scheduled_refresh_at, refresh_in_progress,
  //    refresh_failed, can_refresh. ველები არ არის (ძველი სერვერი) → ძველი ქცევა უცვლელია. განახლებისას ეკრანზე რჩება
  //    ბოლო წარმატებული მონაცემი; მიმდინარეობისას იკითხება მხოლოდ მსუბუქი /api/stats/refresh-state და მონაცემი
  //    თავიდან იტვირთება მხოლოდ მაშინ, როცა წარმატებული განახლების დრო შეიცვალა. ღილაკი — მხოლოდ can_refresh-ზე.
  const RS = (() => {
    const STATE = '/api/stats/refresh-state', POST = '/api/stats/refresh';
    const POLL_MS = [5000, 10000, 15000, 30000], POLL_MAX_MS = 20 * 60 * 1000;
    let st = null, pollT = 0, pollStart = 0, pollN = 0, busyPost = false;
    const fmtP = (() => {
      try { return new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Tbilisi', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }); } catch (e) { return null; }
    })();
    function parts(iso) {                                           // თბილისის დრო, ბრაუზერის სარტყლისგან დამოუკიდებლად
      const t = Date.parse(iso || '');
      if (!Number.isFinite(t)) return null;
      if (fmtP) { const o = {}; fmtP.formatToParts(new Date(t)).forEach((p) => { o[p.type] = p.value; }); return { d: `${o.day}.${o.month}`, ymd: `${o.year}-${o.month}-${o.day}`, hm: `${o.hour}:${o.minute}` }; }
      const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
      return m ? { d: `${m[3]}.${m[2]}`, ymd: `${m[1]}-${m[2]}-${m[3]}`, hm: `${m[4]}:${m[5]}` } : null;
    }
    function when(iso) {
      const p = parts(iso); if (!p) return '';
      const today = parts(new Date().toISOString());
      return today && today.ymd === p.ymd ? `დღეს ${p.hm}` : `${p.d} ${p.hm}`;
    }
    const pick = (d) => ({ last: d.last_successful_refresh_at || null, next: d.next_scheduled_refresh_at || null,
      running: d.refresh_in_progress === true, failed: d.refresh_failed === true, can: d.can_refresh === true });
    function paint() {
      const el = document.getElementById('stats-asof');
      if (el) {
        el.textContent = '';
        const main = document.createElement('span');
        main.textContent = st.running ? 'მიმდინარეობს განახლება…' : (st.last ? `განახლდა ${when(st.last)}` : 'სტატისტიკა ჯერ არ მომზადებულა');
        if (st.running) main.className = 'stats-refreshing';
        el.append(main);
        if (st.next) { const h = document.createElement('span'); h.className = 'stats-asof-hint'; h.textContent = ` · შემდეგი განახლება ${when(st.next)}`; el.append(h); }
        el.title = 'სტატისტიკა ახლდება გეგმით, დღეში სამჯერ (09:00, 13:00, 18:00, თბილისის დროით). „განახლდა“ — ბოლო წარმატებული ' +
          'განახლების დრო; ამ დროის შემდეგ შემოწმებული ოქმი მომდევნო განახლებისას გამოჩნდება.';
      }
      if (refreshBtn) {
        refreshBtn.hidden = !st.can;
        refreshBtn.disabled = st.running || busyPost;
        refreshBtn.setAttribute('aria-busy', String(st.running));
        refreshBtn.title = 'სტატისტიკის განახლება ახლავე (ფონურად, რამდენიმე წუთი). განახლებისას ეკრანზე რჩება ბოლო მონაცემი.';
      }
      if (st.failed) setStatus(`ბოლო განახლება ვერ შესრულდა. ნაჩვენებია ${st.last ? when(st.last) + '-ის' : 'ბოლო ხელმისაწვდომი'} მონაცემი` +
        (st.can ? ' — შეგიძლიათ სცადოთ „მონაცემების განახლება“.' : ' — განახლდება მომდევნო გეგმური დროისას.'));
      else if (!st.running) setStatus('');
    }
    function stopPoll() { clearTimeout(pollT); pollT = 0; pollN = 0; }
    function schedule() {
      clearTimeout(pollT);
      if (Date.now() - pollStart > POLL_MAX_MS) { pollT = 0; return; }  // ძალიან დიდხანს — ვჩერდებით (F5 / ღილაკი თავიდან იწყებს)
      pollT = setTimeout(poll, POLL_MS[Math.min(pollN++, POLL_MS.length - 1)]);
    }
    async function poll() {
      pollT = 0;
      if (document.hidden) { schedule(); return; }
      try {
        const r = await fetch(STATE, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
        if (r.status === 401 || r.status === 403) { stopPoll(); wipeAll(r.status); return; }
        if (!r.ok) { schedule(); return; }
        settle(pick(await r.json()));
      } catch (e) { schedule(); }
    }
    function settle(n) {                                            // ახალი მდგომარეობა სერვერიდან
      const before = st ? st.last : null;
      st = n; paint();
      if (n.running) { if (!pollT) { if (!pollStart) pollStart = Date.now(); schedule(); } return; }
      stopPoll(); pollStart = 0;
      if (n.last && n.last !== before) load(true);                  // ახალი წარმატებული განახლება — მონაცემი თავიდან
    }
    return {
      get on() { return !!st; },
      async probe() {                                               // 503 (პირველი გამოქვეყნებამდე) — მსუბუქი მდგომარეობა; 404 → ძველი რეჟიმი
        try {
          const r = await fetch(STATE, { headers: { Accept: 'application/json' }, credentials: 'same-origin' });
          if (r.ok) { const b = await r.json(); if (b && typeof b === 'object' && 'last_successful_refresh_at' in b) settle(pick(b)); }   // ახალი განახლება → მონაცემი თავიდან
        } catch (e) { /* კავშირი — ძველი 503-ის შეტყობინება რჩება */ }
      },
      applies: (d) => !!d && typeof d === 'object' && 'last_successful_refresh_at' in d,
      apply(d) {
        const n = pick(d);
        const had = st;
        st = n; paint();
        if (n.running) { if (!pollT) { pollStart = pollStart || Date.now(); schedule(); } }
        else if (had && had.running) { stopPoll(); pollStart = 0; }
      },
      async request() {
        if (!st || !st.can || st.running || busyPost) return;
        busyPost = true; paint();
        try {
          const r = await fetch(POST, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' } });
          if (r.status === 401 || r.status === 403) { if (r.status === 401) wipeAll(401); else { st.can = false; paint(); } return; }
          let b = null; try { b = await r.json(); } catch (x) { /* ცარიელი */ }
          if (!r.ok && r.status !== 202) { setStatus((b && typeof b.error === 'string' && b.error) || 'განახლება ვერ დაიწყო — სცადეთ ცოტა ხანში.'); return; }
          pollStart = Date.now(); pollN = 0;
          settle(b && typeof b === 'object' && 'refresh_in_progress' in b ? pick(b) : Object.assign({}, st, { running: true }));
        } catch (e) {
          setStatus('განახლება ვერ დაიწყო — კავშირის შეცდომა. სცადეთ ცოტა ხანში.');
        } finally { busyPost = false; if (st) paint(); }
      },
    };
  })();

  // ── T-040: 401 / 403 — ძველი მონაცემი ეკრანზე, მეხსიერებაში და Session Cache-ში აღარ რჩება ────────────────
  //    wipeOps — ოპერატორების შედარება (403 მხოლოდ მასზე: ამ როლს აღარ ეკუთვნის); wipeAll — სესია დასრულდა (401) ან
  //    სტატისტიკაზე წვდომა აღარ არის (403 /api/stats-ზე). მიმდინარე მოთხოვნები უქმდება, retry-ები ჩერდება, seq
  //    იზრდება — დაგვიანებული პასუხი არც ეკრანზე ჩნდება, არც cache-ში იწერება. ახალი ჩატვირთვა (ფილტრი / განახლება) —
  //    ჩვეულებრივად, სერვერის თავიდან შემოწმებით.
  function dropChart(id) {
    const c = charts[id];
    if (c) { try { c.dispose(); } catch (x) { /* უგულებელყოფა */ } delete charts[id]; }
  }
  function wipeOps() {
    ++opsSeq;
    clearTimeout(opsRetryT); opsRetryN = 0;
    abortRequests('/api/stats/operators');
    SC.dropApi('/api/stats/operators');
    opsData = null;
    dropChart('ch-ops');
    if (opsSec) {
      opsSec.hidden = true;
      const sub = document.getElementById('ops-sub'); if (sub) sub.textContent = '';
      const mbox = document.getElementById('ops-metric'); if (mbox) mbox.innerHTML = '';
    }
  }
  function wipeAll(status) {
    ++loadSeq;
    wipeOps();
    clearTimeout(retryT); retryN = 0;
    abortRequests();
    SC.dropData();
    last = null; trendEnd = null; codeRows = []; TM.data = null;
    Object.keys(charts).forEach(dropChart);
    const root = document.getElementById('stats-root');
    if (root) {
      root.querySelectorAll('[data-sec], #reports, #teams').forEach((el) => { el.hidden = true; });
      root.querySelectorAll('.table-wrap, .chart, #tm-list, #codes-sum, #ops-sub').forEach((el) => { el.innerHTML = ''; });
      root.style.opacity = '1';
    }
    setStatus('');
    const asof = document.getElementById('stats-asof'); if (asof) { asof.textContent = ''; asof.removeAttribute('title'); }
    const kpis = document.getElementById('kpis');
    if (kpis) kpis.innerHTML = status === 401
      ? '<div class="notice err" role="alert">სესია დასრულდა — სტატისტიკა აღარ ჩანს. <a href="/login?next=/stats">შესვლა თავიდან</a></div>'
      : '<div class="notice err" role="alert">სტატისტიკის ნახვის უფლება აღარ გაქვთ — მონაცემი ეკრანიდან წაიშალა.</div>';
  }
  const refreshBtn = document.getElementById('stats-refresh');
  if (refreshBtn) refreshBtn.addEventListener('click', async () => {
    if (RS.on) { RS.request(); return; }                            // გეგმური რეჟიმი: სერვერზე რიგში, გამოთვლა — ფონურად
    refreshBtn.disabled = true;
    try { await load(true); } finally { refreshBtn.disabled = false; }
  });

  let loadSeq = 0, opsSeq = 0;                                     // ძველი / დაგვიანებული პასუხი ახალ ფილტრებს არ გადაეწერება
  let retryT = 0, retryN = 0, opsRetryT = 0, opsRetryN = 0;        // 503-ის ავტომატური ცდა (load / loadOps ცალ-ცალკე)
  function setStatus(text) {                                       // #stats-status — 503-ის შეტყობინება (role=status)
    const el = document.getElementById('stats-status');
    if (!el) return;
    el.textContent = text || '';
    el.hidden = !text;
  }
  function busyText(e, willRetry) {
    const base = e.msg || 'სტატისტიკა ახლა დატვირთულია — სცადეთ ცოტა ხანში.';
    return willRetry ? `${base} ავტომატურად ვცდით ${e.retryAfter} წამში.`
      : `${base} ავტომატური ცდა შეჩერდა — დააჭირეთ „მონაცემების განახლებას“.`;
  }
  async function load(force, auto) {                              // force === true — მხოლოდ ამ ჩატვირთვისთვის: ორივე API სერვერიდან
    const my = ++loadSeq;
    const fresh = force === true;                                  // listener-ები Event-ს გადასცემენ — ის განახლება არ არის
    clearTimeout(retryT); clearTimeout(opsRetryT);
    if (auto !== true) { retryN = 0; opsRetryN = 0; setStatus(''); }   // მომხმარებლის ქმედება — მრიცხველი თავიდან
    if (auto !== true && force !== true && typeof REP === 'object') { REP.def = true; REP.off = 0; }   // ზედა ფილტრი → სექციის პერიოდი ნაგულისხმევზე
    if (auto !== true && force !== true) { try { window.dispatchEvent(new Event('qcp:filters')); } catch (e) { /* ძველი ბრაუზერი */ } }   // stats-insights: სექციის პერიოდი → ნაგულისხმევი
    if (fresh) SC.dropData();
    const p = params();
    history.replaceState(null, '', `?${p}`);
    scope();
    const root = document.getElementById('stats-root');
    root.style.opacity = last ? '0.55' : '1';                  // წინა გამოსახულება რჩება — ხტომის გარეშე
    try {
      const res = await getJSON('/api/stats', p, fresh, () => my === loadSeq);
      if (my !== loadSeq) return;                                  // ამასობაში ფილტრი შეიცვალა — ეს პასუხი აღარ ჩანს
      last = res.data;
      retryN = 0; setStatus('');
      showAsOf(res.at, res.cached, last);
      trendEnd = null;
      render(last);
      await loadOps(p, fresh);
    } catch (e) {
      if (my !== loadSeq) return;
      if (e.status === 503) {                                      // წინა გამოსახულება რჩება; ვადაგასული snapshot არ ჩანს
        const again = retryN < RETRY_MAX;
        setStatus(busyText(e, again));
        if (auto !== true) RS.probe();                             // გეგმური რეჟიმი: „ჯერ არ მომზადებულა“ / მიმდინარეობს
        if (again) {
          retryN += 1;
          retryT = setTimeout(() => { if (my === loadSeq) load(fresh, true); }, e.retryAfter * 1000);
        }
        return;
      }
      if (e.status === 401 || e.status === 403) { wipeAll(e.status); return; }   // T-040: ძველი მონაცემი არ რჩება
      document.getElementById('kpis').innerHTML = `<div class="notice err">სტატისტიკა ვერ ჩაიტვირთა (${esc(e.message)}).</div>`;
    } finally { if (my === loadSeq) root.style.opacity = '1'; }
  }

  // ── KPI: სამი ჯგუფი — მოცულობა / ხარისხი / პროცესი ───────────────
  // განმარტება — ჯგუფზე ერთი info-ღილაკი (ზედა მარჯვენა კუთხე); ტექსტი index.html-ის <template id="tip-…">-შია
  const INFO_SVG = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9.25"/><path d="M12 16.25v-5"/><path d="M12 7.75h.01"/></svg>';
  const infoBtn = (id, label) => `<button type="button" class="info-btn" data-tip-for="tip-${id}" aria-label="განმარტება: ${esc(label)}" aria-haspopup="true" aria-expanded="false">${INFO_SVG}</button>`;
  function tile(k, v, s, accent, extra, style) {
    return `<div class="kpi ${accent || ''} ${extra || ''} ${style || ''}"><div class="k">${k}</div><div class="v">${v}</div>${s ? `<div class="s">${s}</div>` : ''}</div>`;
  }
  let hasPendingCard = true;
  function renderKpi(k) {
    const posRate = k.checked ? 100 * k.positive / k.checked : 0;
    const recRate = k.checked ? 100 * k.recommendation / k.checked : 0;
    const hasPending = k.pending !== undefined && k.pending !== null;   // როლს თუ „გასავლელი“ არ ეკუთვნის — ბარათი არ არის
    hasPendingCard = hasPending;
    const top = hasPending ? 'k-third' : 'k-half';
    const group = (id, title, tiles, cls) => `<section class="kpi-group ${cls || ''}" aria-label="${title}"><header class="kpi-group-head"><h2>${title}</h2>${infoBtn(id, title)}</header><div class="kpis">${tiles.join('')}</div></section>`;
    document.getElementById('kpis').innerHTML = '<div class="kpi-groups">' + [
      group('volume', 'მოცულობა', [
        tile('შემოწმებული (სისტემური)', fmt(k.systematic), '', 'accent-info', '', top),
        tile('შემოწმებული (სპორადული)', fmt(k.sporadic), '', 'accent-info', '', top),
        hasPending ? tile('გასავლელი', fmt(k.pending), '', 'accent-info', '', top + ' k-wide-m') : '',
        tile('დადებითი', fmt(k.positive), `${pct(p1(posRate))} შემოწმებულიდან`, 'accent-pos', '', 'k-half'),
        tile('რეკომენდაცია', fmt(k.recommendation), `${pct(p1(recRate))} შემოწმებულიდან`, 'accent-rec', '', 'k-half'),
      ], 'kpi-volume'),
      group('quality', 'ხარისხი', [
        tile('უარყოფითი გადაწყვეტილებების %', pct(k.defect_rate), `${fmt(k.negative)} ოქმი`, 'accent-neg', 'hero'),
        tile('კრიტიკული ხარვეზი', pct(k.critical_rate), '', 'accent-neg', ''),
        tile('გასწორდა', pct(k.corrected_rate), '', 'accent-pos', ''),
        // ცალკე მაჩვენებელი (closed_no_fix): უარყოფითი + ველი „გავითვალისწინებთ“ → QC-მ დახურა; „გასწორდა“-ში არ შედის
        tile('დაიხურა გამოსწორების გარეშე', fmt(k.closed_no_fix || 0), 'უარყოფითი · ველი „გავითვალისწინებთ“', 'accent-warn', '', 'k-span2'),
      ], 'kpi-quality'),
      group('process', 'პროცესი', [
        // სტატუსის წარწერა — D.labels(role)-იდან (#kpis data-qcm-state): ველს „… ხარისხის კონტროლთან“ (T-031)
        tile('ველის გასავლელი ოქმები', fmt(k.in_field), `${fmt(k.awaiting_qcm)} ${esc(document.getElementById('kpis').dataset.qcmState)}`, 'accent-warn', ''),
        tile('QC დასადასტურებელი ოქმები', fmt(k.awaiting_qc), 'ველმა უპასუხა', 'accent-warn', ''),
      ], 'kpi-process'),
    ].join('') + '</div>';
  }

  // ── დიაგრამა 1: შედეგები დღეების / კვირების მიხედვით (დღიურად ↔ კვირეულად, პროცენტი ↔ რაოდენობა) ──
  const emptyGraphic = (text) => ({ type: 'text', left: 'center', top: 'middle', silent: true,
    style: { text, fill: C.muted, font: `12.5px ${FONT}`, width: 280, overflow: 'break', textAlign: 'center', lineHeight: 19 } });
  // ── დროის ფანჯარა (2026-11-18): დღიურად 30 დღე, კვირეულად 8 კვირა (ვიწრო ეკრანზე 6). მონაცემი — უკვე მიღებული
  //    სრული სერია (ახალი მოთხოვნა არა); ნაგულისხმევად — უახლესი მონაკვეთი, სადაც მონაცემია. ორივე დიაგრამა — ერთი ფანჯარა.
  let trendEnd = null;                           // ფანჯრის ბოლო (exclusive) ინდექსი; null — ავტომატურად
  const winSize = () => (trendBy === 'day' ? 30 : (window.innerWidth < 600 ? 6 : 8));
  function trendWindow(full) {
    const n = full.length, w = winSize();
    const nav = document.getElementById('trend-nav');
    if (n <= w) { if (nav) nav.hidden = true; return { t: full, s: 0, e: n }; }
    if (trendEnd === null) {
      let e = n;
      while (e > 0 && !(full[e - 1].checked || 0)) e--;          // ბოლო მონაცემიანი ერთეული
      trendEnd = e || n;
    }
    trendEnd = Math.min(n, Math.max(w, trendEnd));
    const s = trendEnd - w;
    if (nav) {
      nav.hidden = false;
      const unit = trendBy === 'day' ? `${w} დღე` : `${w} კვირა`;
      document.querySelector('#trend-prev span').textContent = `წინა ${unit}`;
      document.querySelector('#trend-next span').textContent = `შემდეგი ${unit}`;
      document.getElementById('trend-prev').disabled = s <= 0;
      document.getElementById('trend-next').disabled = trendEnd >= n;
      const first = full[s], lastU = full[trendEnd - 1];
      const a = trendBy === 'day' ? first.label : (first.label || '').split('–')[0];
      const b = trendBy === 'day' ? lastU.label : ((lastU.label || '').split('–')[1] || lastU.label);
      document.getElementById('trend-range').textContent = `${a} — ${b} · ${s + 1}–${trendEnd} / ${n}`;
    }
    return { t: full.slice(s, trendEnd), s, e: trendEnd };
  }
  ['trend-prev', 'trend-next'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('click', () => {
      const w = winSize();
      trendEnd = (trendEnd || 0) + (id === 'trend-next' ? w : -w);
      if (last && last.trend) renderTrend(trendData(last));
    });
  });

  function renderTrend(tFull) {
    const t = trendWindow(tFull || []).t;
    const ch = chart('ch-trend');
    if (!ch) return;
    const x = t.map((d) => d.label);
    const anyReliable = t.some((d) => d.reliable);
    const u = UNIT[trendBy];
    if (bySeg) bySeg.querySelectorAll('[data-by]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.by === trendBy ? 'true' : 'false'));
    const setText = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
    setText('trend-title', `შემოწმების შედეგები ${u.pl} მიხედვით`);
    setText('rate-title', `უარყოფითი გადაწყვეტილებების % ${u.pl} მიხედვით`);
    const sub = document.getElementById('trend-sub');
    if (sub) sub.textContent = sub.dataset[trendBy];
    const lbl = (id, txt) => { const el = document.getElementById(id); if (el) el.setAttribute('aria-label', txt); };
    lbl('ch-trend', `შემოწმებული ოქმები ${u.pl} მიხედვით`); lbl('ch-rate', `უარყოფითი გადაწყვეტილებების პროცენტი ${u.pl} მიხედვით`);
    if (!trendUser) trendMode = anyReliable ? 'pct' : 'cnt';
    if (modeSeg) modeSeg.querySelectorAll('[data-mode]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.mode === trendMode ? 'true' : 'false'));
    const asPct = trendMode === 'pct';
    const note = document.getElementById('trend-note');
    if (note) {
      const msg = !t.length ? '' : (t.length === 1 ? `მონაცემი ჯერ ${u.one} (${t[0].label}).` : '') +
        (asPct && !anyReliable ? ` ${u.in} ≥30 შემოწმება ჯერ არ არის — პროცენტი არ ისახება; გადართეთ „რაოდენობა“-ზე.` : '');
      note.textContent = msg.trim(); note.hidden = !msg.trim();
    }
    // მნიშვნელი — Backend-ის „checked“ (იგივე, რაც defect_rate-ში); ძველი პასუხისთვის — ჯამი
    const tot = t.map((d) => d.checked || ((d.positive || 0) + (d.recommendation || 0) + (d.negative || 0)));
    const defs = [['დადებითი', 'positive', C.pos], ['რეკომენდაცია', 'recommendation', C.rec], ['უარყოფითი', 'negative', C.neg]];
    ch.setOption(Object.assign(base(), {
      legend: { top: 0, left: 0, right: 30, textStyle: { color: C.ink2, fontFamily: FONT }, itemWidth: 14, itemHeight: 9, itemGap: 16 },
      grid: { left: 8, right: 12, top: document.getElementById('ch-trend').clientWidth < 620 ? 62 : 38, bottom: 8, containLabel: true },   // ვიწროზე ლეგენდა 2 ხაზად
      tooltip: Object.assign(tip(), { trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(42,85,217,.06)' } },
        formatter: (ps) => {
          const i = ps[0].dataIndex;
          return `<b>${esc(x[i])}</b><br><span style="color:${C.muted}">სულ: ${fmt(tot[i])}</span><br>` +
            defs.map((d) => `${dot(d[2])}${d[0]}: <b>${fmt(t[i][d[1]])}</b> (${pct(tot[i] ? p1(100 * t[i][d[1]] / tot[i]) : 0)})`).join('<br>');
        } }),
      graphic: t.length ? [] : [emptyGraphic('არჩეულ ჭრილში შემოწმებული ოქმი არ არის.')],
      xAxis: Object.assign({ type: 'category', data: x, show: t.length > 0 }, axisCat()),
      yAxis: Object.assign({ type: 'value', max: asPct ? 100 : null, minInterval: asPct ? 0 : 1 }, axisVal(asPct ? '%' : ''), { name: '' }),
      series: defs.map((d, k) => ({
        name: d[0], type: 'bar', stack: 'v', barMaxWidth: 44,
        data: t.map((r, i) => asPct ? (tot[i] && (r.reliable !== false) ? p1(100 * r[d[1]] / tot[i]) : null) : r[d[1]]),
        itemStyle: { color: d[2], borderColor: C.surface, borderWidth: 1, borderRadius: k === 2 ? [5, 5, 0, 0] : 0 },
        emphasis: { focus: 'series' },
        label: { show: k === 2 ? t.length <= 31 : !asPct && t.length <= 8, position: k === 2 ? (asPct ? 'insideTop' : 'top') : 'inside',
          color: k === 2 && !asPct ? C.ink2 : '#fff', fontSize: 10.5, fontWeight: 600,
          formatter: (p) => (k === 2 && !asPct ? (tot[p.dataIndex] ? fmt(tot[p.dataIndex]) : '') : (p.value ? (asPct ? `${p.value}%` : fmt(p.value)) : '')) },
      })),
    }), true);

    // დღიური საშუალო (მხოლოდ „დღიურად“): შემოწმებული ოქმების ჯამი ÷ დღეები, როცა ≥1 ოქმი შემოწმდა (ცარიელი დღე არ ითვლება)
    const avgEl = document.getElementById('trend-avg');
    if (avgEl) {
      const totFull = (tFull || []).map((d) => d.checked || ((d.positive || 0) + (d.recommendation || 0) + (d.negative || 0)));
      const active = totFull.filter((v) => v > 0);                 // საშუალო — მთელი არჩეული პერიოდით, არა მხოლოდ ხილული ფანჯრით
      const sum = active.reduce((a, v) => a + v, 0);
      const davg = active.length ? Math.round(10 * sum / active.length) / 10 : null;
      avgEl.hidden = trendBy !== 'day' || davg === null;
      if (davg !== null) avgEl.innerHTML = `აქტიური დღის საშუალო: <b>${fmt(davg)}</b> შემოწმებული ოქმი დღეში ` +
        `<span class="muted">(${fmt(sum)} ოქმი ÷ ${fmt(active.length)} დღე; ითვლება მხოლოდ დღეები, როცა ≥1 ოქმი შემოწმდა)</span>`;
      if (davg !== null && trendBy === 'day' && !asPct) {
        ch.setOption({ series: [{}, {}, { markLine: { silent: true, symbol: 'none', data: [{ yAxis: davg }],
          lineStyle: { color: C.muted, type: 'dashed', width: 1 },
          label: { formatter: `აქტიური დღის საშუალო ${fmt(davg)}`, color: C.muted, fontSize: 10.5, position: 'insideEndTop' } } }] });
      }
    }

    const ch2 = chart('ch-rate');
    if (!ch2) return;
    const rel = t.filter((d) => d.reliable && d.defect_rate !== null);
    const relFull = (tFull || []).filter((d) => d.reliable && d.defect_rate !== null);   // საშუალო ხაზი — მთელი პერიოდით
    const avg = relFull.length ? p1(relFull.reduce((a, d) => a + d.negative, 0) * 100 / Math.max(1, relFull.reduce((a, d) => a + (d.checked || (d.positive + d.recommendation + d.negative)), 0))) : null;
    ch2.setOption(Object.assign(base(), {
      grid: { left: 8, right: 18, top: 26, bottom: 8, containLabel: true },
      tooltip: Object.assign(tip(), { trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: C.axis } }, valueFormatter: (v) => (v === null ? '—' : `${v}%`) }),
      graphic: rel.length ? [] : [emptyGraphic(t.length ? `${u.in} ≥30 შემოწმება ჯერ არ არის — უარყოფითი გადაწყვეტილებების % აქ არ ისახება. საერთო მაჩვენებელი — „ხარისხი“ ზემოთ.` : 'არჩეულ ჭრილში შემოწმებული ოქმი არ არის.')],
      xAxis: Object.assign({ type: 'category', data: x, boundaryGap: rel.length < 2, show: rel.length > 0 }, axisCat()),
      yAxis: Object.assign({ type: 'value', min: 0, show: rel.length > 0 }, axisVal('%'), { name: '' }),
      series: [{ name: 'უარყოფითი გადაწყვეტილებების %', type: 'line', data: t.map((d) => (d.reliable ? d.defect_rate : null)), smooth: .25, connectNulls: false,
        lineStyle: { width: 2.6, color: C.series }, itemStyle: { color: C.series, borderColor: C.surface, borderWidth: 2 }, symbol: 'circle', symbolSize: 8,
        areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: 'rgba(42,85,217,.20)' }, { offset: 1, color: 'rgba(42,85,217,0)' }]) },
        label: { show: t.length <= 31, position: 'top', color: C.ink2, fontSize: 10.5, fontWeight: 600, formatter: (p) => (p.value === null ? '' : `${p.value}%`) },
        markLine: avg === null ? undefined : { silent: true, symbol: 'none', data: [{ yAxis: avg }], lineStyle: { color: C.muted, type: 'dashed', width: 1 },
          label: { formatter: `საშუალო ${avg}%`, color: C.muted, fontSize: 10.5, position: 'insideEndTop' } } }],
    }), true);
  }

  // ── დიაგრამა 2: უარყოფითი გადაწყვეტილებების % მენეჯერების მიხედვით + საშუალოს ხაზი ──────
  function renderManagerChart(rows, baseline) {
    const ch = chart('ch-managers');
    if (!ch) return;
    const data = rows.filter((r) => r.checked).slice().sort((a, b) => (b.defect_rate || 0) - (a.defect_rate || 0));
    const el = document.getElementById('ch-managers');
    el.style.height = Math.max(180, data.length * 36 + 64) + 'px';     // ცოტა მენეჯერზეც კომპაქტური
    ch.resize();
    // საშუალო — ამავე ჭრილის საერთო უარყოფითი გადაწყვეტილებების % (kpi.defect_rate). მენეჯერების ჯამი არ გამოდგება:
    // ოქმი ყველა მიკუთვნებულ მენეჯერს ეთვლება (by_manager) და ზოგი ოქმი ორჯერ მოხვდებოდა.
    const tc = data.reduce((a, r) => a + r.checked, 0), tn = data.reduce((a, r) => a + (r.negative || 0), 0);
    const avg = (baseline !== null && baseline !== undefined) ? p1(baseline) : (tc ? p1(100 * tn / tc) : 0);
    ch.setOption(Object.assign(base(), {
      grid: nameGrid(data.map((d) => d.name), 11.5, { right: 64, top: 26 }),
      graphic: data.length ? [] : [emptyGraphic('არჩეულ ჭრილში შემოწმებული ოქმი არ არის.')],
      tooltip: Object.assign(tip(), { trigger: 'axis', confine: true, axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(42,85,217,.06)' } },
        formatter: (ps) => { const d = data[ps[0].dataIndex]; return `<b>${esc(d.name)}</b><br>შემოწმებული: <b>${fmt(d.checked)}</b><br>უარყოფითი: <b>${fmt(d.negative)}</b> (${pct(d.defect_rate)})<br>კრიტიკული: ${pct(d.critical_rate)} · გასწორდა: ${pct(d.corrected_rate)}<br><span style="color:${C.muted}">საშუალო: ${avg}%</span>`; } }),
      xAxis: Object.assign({ type: 'value', min: 0, max: (v) => Math.max(10, Math.ceil((Math.max(v.max, avg) * 1.15) / 5) * 5) }, axisVal('%'), { name: '' }),
      yAxis: Object.assign({ type: 'category', data: data.map((d) => d.name), inverse: true }, axisCat()),
      series: [{ type: 'bar', barMaxWidth: 18, barCategoryGap: '38%',
        data: data.map((d) => ({ value: d.defect_rate, itemStyle: { color: d.defect_rate > avg ? C.neg : C.series, borderRadius: [0, 5, 5, 0], opacity: d.defect_rate > avg ? 1 : .75 } })),
        label: { show: true, position: 'right', color: C.ink2, fontSize: 11, fontWeight: 600, formatter: '{c}%' },
        markLine: { silent: true, symbol: 'none', data: [{ xAxis: avg }], lineStyle: { color: C.muted, type: 'dashed', width: 1 },
          label: { formatter: `საშუალო ${avg}%`, color: C.muted, fontSize: 10.5, position: 'start', distance: 6 } } }],
    }), true);
  }

  // ── ცხრილები (დალაგებადი) ─────────────────────────────────────
  function table(el, cols, rows, opts) {
    opts = opts || {};
    const host = document.getElementById(el);
    if (!host) return;
    let sortKey = opts.sort || cols[1].key, dir = -1;
    const draw = () => {
      const q = opts.search ? (document.getElementById(opts.search).value || '').toLowerCase() : '';
      const data = rows.filter((r) => !q || String(r.name || '').toLowerCase().includes(q))
        .sort((a, b) => ((a[sortKey] ?? -1) > (b[sortKey] ?? -1) ? 1 : -1) * dir);
      if (!data.length) { host.innerHTML = '<div class="empty">მონაცემი არ არის.</div>'; return; }
      const th = (c, extra) => `<th class="${c.num ? 'num' : ''}${c.g ? ' g-start' : ''}" data-k="${c.key}" style="cursor:pointer" title="${esc(c.title || 'დალაგება')}"${c.key === sortKey ? ` aria-sort="${dir < 0 ? 'descending' : 'ascending'}"` : ''}${extra || ''}>${c.label}${c.key === sortKey ? (dir < 0 ? ' ↓' : ' ↑') : ''}</th>`;
      // opts.groups — [[სათაური, სვეტების რაოდენობა], …] პირველი სვეტის შემდეგ: ორსართულიანი სათაური (მხოლოდ ოპერატორების ცხრილი)
      const head = opts.groups
        ? `<tr class="g-row">${th(cols[0], ' rowspan="2"')}${opts.groups.map(([g, span]) => `<th class="g-h g-start" colspan="${span}" scope="colgroup">${esc(g)}</th>`).join('')}</tr><tr>${cols.slice(1).map((c) => th(c)).join('')}</tr>`
        : `<tr>${cols.map((c) => th(c)).join('')}</tr>`;
      host.innerHTML = `<table class="data compact${opts.cls ? ' ' + opts.cls : ''}"><thead>${head}</thead><tbody>${
        data.map((r) => `<tr>${cols.map((c, i) => (i === 0 && opts.groups ? `<th scope="row">${c.fmt ? c.fmt(r[c.key], r) : esc(r[c.key])}</th>`
          : `<td class="${c.num ? 'num' : ''}${c.g ? ' g-start' : ''}">${c.fmt ? c.fmt(r[c.key], r) : esc(r[c.key])}</td>`)).join('')}</tr>`).join('')}</tbody></table>`;
      host.querySelectorAll('th[data-k]').forEach((th) => th.addEventListener('click', () => {
        const k = th.dataset.k; if (k === sortKey) dir = -dir; else { sortKey = k; dir = -1; } draw();
      }));
    };
    if (opts.search) document.getElementById(opts.search).oninput = draw;
    draw();
  }
  const rateBar = (v) => `<span style="display:inline-flex;align-items:center;gap:8px;justify-content:flex-end;width:100%">${pct(v)}<span class="bar neg" style="width:64px"><span style="width:${Math.min(100, v || 0)}%"></span></span></span>`;
  const n = (v) => fmt(v);

  // ── დიაგრამა 5: კოდები — qc-dashboard-main „დიაგრამა 4“ (renderCodes) ───────────────
  // მონაცემი Backend-იდან (S.codes): count — უარყოფით ოქმებში, ერთი კოდი ერთ ოქმზე ერთხელ; share — ყველა კოდის ჯამიდან.
  // ყველა კოდი ჩანს (TOP-ის გარეშე); სიმაღლე კოდების რაოდენობით; ფერი — კრიტიკული / მნიშვნელოვანი.
  const sevBadge = (c) => c.severity === 'pending'
    ? '<span class="sev pending" title="დროებითი სტატუსი — კოდი ჯერ დაზუსტებული არ არის">დასაზუსტებელი</span>'
    : (SEV[c.severity] ? `<span class="sev ${esc(c.severity)}">${sevLabel(c.severity)}</span>` : '');
  let codeRows = [];
  function renderCodes(codes, catalog) {
    const fixed = codes.filter((c) => c.count > 0).map((c, i) => Object.assign({ rank: i + 1 }, c));
    // ცხრილი — სრული ცნობარი: დაფიქსირებული (რანგით) + ნულოვანი (ცნობარის რიგით). ცნობარში არმყოფი კოდიც რჩება.
    const seen = new Set(codes.map((c) => c.code));
    const zero = (catalog || []).filter((c) => !seen.has(c.code)).map((c) => Object.assign({ count: 0, share: 0, rank: null }, c));
    codeRows = fixed.concat(codes.filter((c) => !(c.count > 0)).map((c) => Object.assign({ rank: null }, c)), zero);
    const sum = document.getElementById('codes-sum');
    const total = fixed.reduce((a, c) => a + c.count, 0);
    if (sum) sum.textContent = fixed.length ? `${fmt(fixed.length)} კოდი · ${fmt(total)} დაფიქსირება` : '';
    const ch = chart('ch-codes');
    if (ch) {
      const el = document.getElementById('ch-codes');
      el.style.height = Math.max(300, fixed.length * 28 + 40) + 'px';   // ყველა ეტიკეტი ჩაეტევა; მეტი — შიდა scroll-ით
      ch.resize();
      const asc = fixed.slice().reverse();
      ch.setOption(Object.assign(base(), {
        grid: { left: 8, right: 52, top: 6, bottom: 6, containLabel: true },
        graphic: fixed.length ? [] : [emptyGraphic('არჩეულ ჭრილში ხარვეზის კოდი არ დაფიქსირებულა.')],
        tooltip: Object.assign(tip(), { trigger: 'axis', confine: true, axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(42,85,217,.06)' } },
          formatter: (ps) => {
            if (!ps || !ps.length) return '';
            const d = asc[ps[0].dataIndex];
            return `<div style="max-width:300px;white-space:normal"><b>${d.rank}. ${esc(d.code)}</b> — ${esc(d.name || '')}<br>რაოდენობა: <b>${fmt(d.count)}</b> · წილი: <b>${p1(d.share)}%</b><br>` +
              `<span style="color:${C.muted}">${d.severity === 'pending' ? 'დასაზუსტებელი' : sevLabel(d.severity)}${d.group ? ' · ' + esc(d.group) : ''}</span></div>`;
          } }),
        xAxis: Object.assign({ type: 'value', show: fixed.length > 0, min: 0 }, axisVal('%')),
        yAxis: Object.assign({ type: 'category', data: asc.map((x) => `${x.rank}|${x.code}`), show: fixed.length > 0 }, axisCat(), {
          axisLabel: { fontSize: 11.5, color: C.ink2, fontFamily: FONT,
            formatter: (v) => { const i = v.indexOf('|'); return `{num|${v.slice(0, i)}.}{cd|${v.slice(i + 1)}}`; },
            rich: { num: { color: C.muted, fontWeight: 700, fontSize: 11, padding: [0, 4, 0, 0] },
                    cd: { color: C.ink, fontWeight: 600, fontSize: 11.5 } } } }),
        series: [{ type: 'bar', barMaxWidth: 14, barCategoryGap: '36%',
          data: asc.map((x) => ({ value: p1(x.share), itemStyle: { color: x.severity === 'Critical' ? C.crit : x.severity === 'pending' ? C.muted : C.rec, borderRadius: [0, 3, 3, 0] } })),
          label: { show: true, position: 'right', fontSize: 10.5, color: C.ink2, fontWeight: 600, formatter: (p) => `${p.value}%` } }],
      }), true);
    }
    drawCodeTable();
  }
  function drawCodeTable() {
    const host = document.getElementById('t-codes');
    if (!host) return;
    const qi = document.getElementById('codes-q');
    const q = (qi && qi.value || '').trim().toLowerCase();
    const rows = codeRows.filter((x) => !q || `${x.code} ${x.name || ''} ${x.group || ''}`.toLowerCase().includes(q));
    const cnt = document.getElementById('codes-count');
    if (cnt) cnt.textContent = q ? `${fmt(rows.length)} / ${fmt(codeRows.length)}` : `${fmt(codeRows.length)} კოდი`;
    host.innerHTML = rows.length ? rows.map((x) => `<tr class="${x.count ? '' : 'zero'}"><td class="c-rank">${x.rank ? `<span class="rank">${x.rank}</span>` : '<span class="muted">—</span>'}</td>` +
      `<td><div class="code-line"><code class="cd">${esc(x.code)}</code>${sevBadge(x)}</div><div class="tname">${esc(x.name || '')}</div>` +
      `${x.description ? `<details class="tdesc"><summary>განმარტება</summary><p>${esc(x.description)}</p></details>` : ''}</td>` +
      `<td class="num">${fmt(x.count)}</td><td class="num">${x.count ? `<b>${p1(x.share)}%</b>` : '<span class="muted">—</span>'}</td></tr>`).join('')
      : `<tr><td colspan="4" class="empty">${q ? 'ძებნით კოდი ვერ მოიძებნა.' : 'კოდების ცნობარი ცარიელია.'}</td></tr>`;
  }
  { const qi = document.getElementById('codes-q'); if (qi) qi.addEventListener('input', drawCodeTable); }

  // ── დიაგრამა 5: ზონები — რუკა (GIS) + რეიტინგი ─────────────────────
  async function renderZones(z) {
    table('t-zones', [
      { key: 'zone', label: 'ზონა' }, { key: 'name', label: 'დასახელება' },
      { key: 'checked', label: 'შემოწმებული', num: true, fmt: n },
      { key: 'negative', label: 'უარყოფითი', num: true, fmt: n },
      { key: 'defect_rate', label: 'უარყოფითი გადაწყვეტილებების %', num: true, fmt: rateBar },
    ], z, { sort: 'checked' });
    const reliable = z.filter((d) => d.checked >= MIN_ZONE && d.defect_rate !== null).sort((a, b) => b.defect_rate - a.defect_rate);
    const panel = document.getElementById('zone-rank');
    if (panel) {
      const tc = z.reduce((a, d) => a + d.checked, 0), tn = z.reduce((a, d) => a + d.negative, 0);
      panel.innerHTML = `<h3>ზონების რეიტინგი</h3><div class="sub">უარყოფითი გადაწყვეტილებების % · მხოლოდ ≥${MIN_ZONE} შემოწმებით · საშუალო <b>${tc ? p1(100 * tn / tc) : 0}%</b></div>` +
        reliable.slice(0, 14).map((d, i) => `<button type="button" class="rank-row" data-zone="${esc(d.zone)}"><span class="pos">${i + 1}</span><span class="zn">${esc(d.zone)} · ${esc(d.name || '')}</span><span class="rt" style="color:${d.defect_rate > (tc ? 100 * tn / tc : 0) ? C.neg : C.ink}">${p1(d.defect_rate)}%</span><span class="qt">${fmt(d.checked)}</span></button>`).join('') +
        (reliable.length ? '' : '<div class="empty">საკმარისი მონაცემი არ არის.</div>');
    }
    const ch = chart('ch-map');
    if (!ch) return;
    if (!zonesGeo) {
      zonesGeo = await (await fetch('/static/geo/zones.geojson' + (document.documentElement.dataset.assetV ? '?v=' + encodeURIComponent(document.documentElement.dataset.assetV) : ''))).json();
      echarts.registerMap('zones', zonesGeo);
    }
    const data = z.map((d) => ({ name: d.zone, value: d.checked >= MIN_ZONE ? d.defect_rate : null, checked: d.checked, label: d.name, rate: d.defect_rate }));
    const max = Math.max(10, ...reliable.map((d) => d.defect_rate || 0));
    ch.setOption(Object.assign(base(), {
      tooltip: Object.assign(tip(), { trigger: 'item', formatter: (p) => {
        const d = p.data;
        if (!d) return `${esc(p.name)} — მონაცემი არ არის`;
        return `<b>${esc(d.name)} · ${esc(d.label || '')}</b><br>შემოწმებული: ${fmt(d.checked)}<br>უარყოფითი გადაწყვეტილებები: <b>${pct(d.rate)}</b>${d.value === null ? `<br><span style="color:${C.muted}">&lt;${MIN_ZONE} შემოწმება — ფერი არ ენიჭება</span>` : ''}`;
      } }),
      visualMap: { min: 0, max: Math.ceil(max), left: 8, bottom: 8, orient: 'horizontal', calculable: true,
        text: [`${Math.ceil(max)}%`, '0%'], textStyle: { color: C.muted, fontFamily: FONT }, inRange: { color: C.ramp }, itemWidth: 10, itemHeight: 140 },
      series: [{ type: 'map', map: 'zones', nameProperty: 'id', roam: true, data, scaleLimit: { min: 1, max: 8 },
        itemStyle: { areaColor: C.empty, borderColor: C.surface, borderWidth: 0.8 },
        emphasis: { label: { show: false }, itemStyle: { areaColor: '#8fbdf5', borderColor: C.ink, borderWidth: 1 } },
        select: { disabled: true }, label: { show: false } }],
    }), true);
    if (panel && !panel.dataset.bound) {
      panel.dataset.bound = '1';
      panel.addEventListener('click', (e) => {
        const b = e.target.closest('[data-zone]');
        if (!b) return;
        ch.dispatchAction({ type: 'downplay' });
        ch.dispatchAction({ type: 'highlight', name: b.dataset.zone });
        ch.dispatchAction({ type: 'showTip', name: b.dataset.zone, seriesIndex: 0 });
      });
    }
  }

  // Report tables and their downloads use the same server aggregation.
  // შეჯამება (ნაგულისხმევი): კომპაქტური მაჩვენებლები + ოპერატორების / დინამიკის დიაგრამა; დეტალური ცხრილი — უცვლელი.
  // მხოლოდ სერვერის ველები და მათი ჯამი (totals, values, total, active_day_avg, negative_pct, rechecked_total) — ახალი ფორმულა არ არის.
  let repType = 'daily', repSeq = 0, repData = null;
  // სექციის პერიოდი: def — სერვერის ნაგულისხმევი (ზედა ფილტრის) პერიოდი, გამოქვეყნებული შედეგიდან;
  // კვირა / თვე (off — რამდენი ერთეულით უკან) ან დიაპაზონი. მოთხოვნა — მხოლოდ /api/stats/reports (არა მთლიანი სტატისტიკა).
  const REP = { def: true, unit: 'week', off: 0, from: '', to: '' };
  const WDS = ['კვ', 'ორ', 'სა', 'ოთ', 'ხუ', 'პა', 'შა'];
  const isIso = (k) => /^\d{4}-\d{2}-\d{2}$/.test(String(k || ''));
  const dayLbl = (k) => (isIso(k) ? `${WDS[new Date(k + 'T12:00:00').getDay()]} ${dm(k)}` : String(k ?? ''));
  const spanLbl = (a, b) => (a.slice(0, 4) === b.slice(0, 4) ? `${dm(a)} – ${dm(b)}.${b.slice(0, 4)}` : `${dm(a)}.${a.slice(0, 4)} – ${dm(b)}.${b.slice(0, 4)}`);
  const isoD = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  function repRange() {
    if (repType === 'weekly' && REP.unit === 'week') REP.unit = 'month';   // კვირეულ რეპორტში ერთეული — თვე ან დიაპაზონი
    if (REP.def) return null;
    if (REP.unit === 'range') return REP.from && REP.to ? [REP.from <= REP.to ? REP.from : REP.to, REP.from <= REP.to ? REP.to : REP.from] : null;
    const t = new Date(); t.setHours(12, 0, 0, 0);
    if (REP.unit === 'month') {
      const a = new Date(t.getFullYear(), t.getMonth() - REP.off, 1, 12), b = new Date(a.getFullYear(), a.getMonth() + 1, 0, 12);
      return [isoD(a), isoD(b)];
    }
    const mon = new Date(t); mon.setDate(t.getDate() - ((t.getDay() + 6) % 7) - 7 * REP.off);
    const sun = new Date(mon); sun.setDate(mon.getDate() + 6);
    return [isoD(mon), isoD(sun)];
  }
  const repNav = document.getElementById('rep-nav');
  function repNavPaint(data) {
    if (!repNav) return;
    const unit = document.getElementById('rep-unit');
    const wk = unit && unit.querySelector('option[value=week]');
    if (wk) wk.hidden = wk.disabled = repType === 'weekly';            // კვირეულ რეპორტში ერთეული — თვე ან დიაპაზონი
    if (repType === 'weekly' && REP.unit === 'week') REP.unit = 'month';
    if (unit) unit.value = REP.unit;
    const rg = repNav.querySelector('.pn-range'); if (rg) rg.hidden = REP.unit !== 'range';
    const lbl = repNav.querySelector('.pn-label');
    if (lbl) lbl.innerHTML = data && data.date_from ? spanLbl(data.date_from, data.date_to) +
      (REP.def ? ' <small>(ნაგულისხმევი)</small>' : '') : (lbl.innerHTML || '');
    repNav.querySelector('[data-pn=prev]').disabled = REP.unit === 'range';
    repNav.querySelector('[data-pn=next]').disabled = REP.def || REP.unit === 'range' || REP.off <= 0;
    repNav.querySelector('[data-pn=cur]').disabled = REP.def;
  }
  if (repNav) {
    repNav.addEventListener('click', (e) => {
      const b = e.target.closest('[data-pn]'); if (!b || b.disabled) return;
      const a = b.dataset.pn;
      if (a === 'cur') { REP.def = true; REP.off = 0; }
      else if (a === 'apply') { REP.from = document.getElementById('rep-from').value; REP.to = document.getElementById('rep-to').value; if (!REP.from || !REP.to) return; REP.def = false; }
      else { REP.off = REP.def ? (a === 'prev' ? 1 : 0) : Math.max(0, REP.off + (a === 'prev' ? 1 : -1)); REP.def = false; }
      if (last) renderReports(last);
    });
    const unit = document.getElementById('rep-unit');
    if (unit) unit.addEventListener('change', () => {
      REP.unit = unit.value; REP.off = 0;
      if (REP.unit === 'range') {                                   // დიაპაზონი — მიმდინარე ჩვენებიდან, „ჩვენება“-ზე იტვირთება
        const d = repData && repData.data;
        if (d) { document.getElementById('rep-from').value = d.date_from; document.getElementById('rep-to').value = d.date_to; }
        repNavPaint(null); return;
      }
      REP.def = false;
      if (last) renderReports(last);
    });
  }
  const REP_VIEW_KEY = 'qcp-stats-rep-view:v1';
  const repSec = document.getElementById('reports');
  const shown = (el) => !!(el && el.getClientRects().length);
  function repView(v) {
    if (!repSec) return;
    repSec.dataset.view = v === 'table' ? 'table' : 'sum';
    repSec.querySelectorAll('#rep-view [data-v]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.v === repSec.dataset.view)));
  }
  let repV = 'sum'; try { repV = localStorage.getItem(REP_VIEW_KEY) || 'sum'; } catch (e) { /* private mode */ }
  repView(repV);
  const repViewSeg = document.getElementById('rep-view');
  if (repViewSeg) repViewSeg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-v]'); if (!b) return;
    repView(b.dataset.v); try { localStorage.setItem(REP_VIEW_KEY, b.dataset.v); } catch (x) { /* private mode */ }
    drawRep();
  });
  function repSummary() {
    const box = document.getElementById('rep-kpis');
    if (!box || !repData) return;
    const { kind, data, rechecks } = repData;
    const tot = (data.totals && data.totals.total) || 0;
    const colTot = (data.totals && data.totals.columns) || [];
    const active = data.rows.filter((r) => r.total);
    const top = active.slice().sort((a, b) => b.total - a.total)[0];
    let peak = -1; colTot.forEach((v, i) => { if (v > (peak < 0 ? 0 : colTot[peak])) peak = i; });
    const rc = rechecks.reduce((a, r) => a + (r.rechecked_total || 0), 0);
    // პერიოდის % = Σ შემოწმებული ÷ Σ ზუსტი გეგმა — სერვერის totals (Excel-ის იგივე რიცხვი); დამრგვალება მხოლოდ ჩვენებისას
    const T = data.totals || {};
    const plan = T.plan != null ? T.plan : data.rows.reduce((a, r) => a + (r.plan_exact != null ? r.plan_exact : r.plan || 0), 0);
    const fact = data.rows.reduce((a, r) => a + (r.total || 0), 0);
    const planPct = T.plan_pct !== undefined ? T.plan_pct : (plan ? Math.round(1000 * fact / plan) / 10 : null);
    const per = data.date_from && data.date_to ? spanLbl(data.date_from, data.date_to) : '';
    const item = (k, v, s, c) => `<div class="ins-kpi${c ? ' k-' + c : ''}"><span class="k">${esc(k)}</span><span class="v">${v}</span>${s ? `<span class="s">${esc(s)}</span>` : ''}</div>`;
    box.innerHTML = item('შემოწმებული სულ', fmt(tot), per, 'blue') +
      item('აქტიური ოპერატორი', fmt(active.length), `${fmt(data.rows.length)}-დან`) +
      (top ? item('ყველაზე მეტი', fmt(top.total), top.label) : '') +
      (peak >= 0 ? item(kind === 'weekly' ? 'პიკური კვირა' : 'პიკური დღე', fmt(colTot[peak]), kind === 'weekly' ? data.columns[peak].label : dayLbl(data.columns[peak].key)) : '') +
      (plan && planPct != null ? item('გეგმის შესრულება', pct(planPct), `გეგმა ${fmt(Math.round(plan * 10) / 10)} ოქმი`, 'blue') : '') +
      (kind === 'daily' && rechecks.length ? item('დაბრუნებული პასუხი დამუშავდა', fmt(rc), `${fmt(rechecks.length)} ოპერატორი`, 'rec') : '');
    const h = document.getElementById('rep-dyn-h');
    if (h) h.textContent = kind === 'weekly' ? 'შემოწმებული კვირების მიხედვით' : 'შემოწმებული დღეების მიხედვით';
  }
  function drawRep() {
    if (!repData || !repSec || repSec.hidden) return;
    const { kind, data } = repData;
    const opsEl = document.getElementById('ch-rep-ops'), dynEl = document.getElementById('ch-rep-dyn');
    if (shown(opsEl)) {                                             // დამალულ / აკეცილ კონტეინერს არ ხატავს — გაშლისას resize ხატავს
      const rows = data.rows.filter((r) => r.total).sort((a, b) => b.total - a.total);
      opsEl.style.height = Math.max(260, rows.length * 28 + 50) + 'px';    // ორი ბარათი — ერთი სიმაღლით (მინ. 260)
      const ch = chart('ch-rep-ops'); ch.resize();
      ch.setOption(Object.assign(base(), {
        animationDuration: 300,
        grid: nameGrid(rows.map((r) => (r.label.length > 28 ? r.label.slice(0, 27) + '…' : r.label)), 12, { right: 48, top: 6 }),
        tooltip: Object.assign(tip(), { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: (ps) => {
          const r = rows[ps[0].dataIndex];
          return `<b>${esc(r.label)}</b><br>შემოწმებული: <b>${fmt(r.total)}</b><br>აქტიური დღის საშუალო: <b>${fmt(r.active_day_avg)}</b>` +
            (r.active_days ? ` (${fmt(r.active_days)} დღე)` : '') +
            (r.plan ? `<br>გეგმის შესრულება: <b>${pct(r.plan_pct)}</b> (გეგმა ${fmt(r.plan)})` : '') + `<br>უარყოფითი გადაწყვეტილებების %: <b>${pct(r.negative_pct)}</b>`;
        } }),
        xAxis: Object.assign(axisVal(), { type: 'value', minInterval: 1 }),
        yAxis: Object.assign(axisCat(), { type: 'category', inverse: true, data: rows.map((r) => r.label), axisLabel: { color: C.ink, fontFamily: FONT, fontSize: 12, margin: 10, formatter: (v) => (v.length > 28 ? v.slice(0, 27) + '…' : v) } }),
        series: [{ type: 'bar', name: 'შემოწმებული', barMaxWidth: 18, data: rows.map((r) => r.total), itemStyle: { color: C.series, borderRadius: [0, 4, 4, 0] },
          label: { show: true, position: 'right', color: C.muted, fontSize: 11, formatter: (p) => fmt(p.value) } }],
      }), true);
      if (!rows.length) ch.setOption({ graphic: { type: 'text', left: 'center', top: 'middle', style: { text: 'არჩეულ პერიოდში შემოწმება არ არის.', fill: C.muted, fontSize: 13, fontFamily: FONT } } });
    }
    if (shown(dynEl)) {
      const cols = data.columns, vals = (data.totals && data.totals.columns) || [];
      dynEl.style.height = '260px';
      const ch = chart('ch-rep-dyn'); ch.resize();
      const many = cols.length > 31;
      ch.setOption(Object.assign(base(), {
        animationDuration: 300,
        grid: { left: 8, right: 12, top: 12, bottom: many ? 40 : 8, containLabel: true },
        tooltip: Object.assign(tip(), { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v) => fmt(v) }),
        xAxis: Object.assign(axisCat(), { type: 'category', data: cols.map((c) => (kind === 'weekly' ? c.label : dayLbl(c.key))) }),
        yAxis: Object.assign(axisVal(), { type: 'value', minInterval: 1 }),
        dataZoom: many ? [{ type: 'slider', height: 16, bottom: 6, startValue: cols.length - 31, endValue: cols.length - 1, brushSelect: false }, { type: 'inside' }] : [],
        series: [{ type: 'bar', name: 'შემოწმებული', barMaxWidth: kind === 'weekly' ? 34 : 22, data: vals, itemStyle: { color: C.series, borderRadius: [4, 4, 0, 0] } }],
      }), true);
    }
  }
  let repT = 0;
  window.addEventListener('resize', () => { clearTimeout(repT); repT = setTimeout(drawRep, 120); });   // აკეცილი სექციის გაშლა → resize
  const repSeg = document.getElementById('rep-type');
  if (repSeg) repSeg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-rep]');
    if (!b || b.hidden) return;
    repType = b.dataset.rep;
    if (last) renderReports(last);
  });
  const cell = (v, cls) => `<td class="num${cls ? ' ' + cls : ''}">${v}</td>`;
  const dm = (iso) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;
  async function renderReports(d) {
    const sec = document.getElementById('reports');
    if (!sec) return;
    sec.hidden = !d.report_exports;
    if (sec.hidden) return;
    sec.querySelectorAll('[data-rep]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.rep === repType ? 'true' : 'false'));
    const box = document.getElementById('rep-table');
    const kind = repType, request = ++repSeq, parent = loadSeq, query = params();
    const span = repRange();                                         // სექციის პერიოდი — მხოლოდ ამ მოთხოვნაში (ზედა ფილტრი უცვლელია)
    if (span) { query.set('date_from', span[0]); query.set('date_to', span[1]); }
    repNavPaint(null);
    const current = () => request === repSeq && parent === loadSeq;
    box.textContent = 'იტვირთება…';
    repData = null;
    try {
      const { data } = await getJSON(`/api/stats/reports/${kind}`, query, true, current);
      if (!current()) return;
      document.getElementById('rep-title').textContent = data.title;
      repNavPaint(data);
      const WD = ['კვ', 'ორ', 'სა', 'ოთ', 'ხუ', 'პა', 'შა'];
      const colHead = (c) => (kind === 'daily' && /^\d{4}-\d{2}-\d{2}$/.test(c.key)
        ? `${WD[new Date(c.key + 'T12:00:00').getDay()]}<small>${dm(c.key)}</small>` : esc(c.label));
      const columns = data.columns.map((c) => `<th class="num">${colHead(c)}</th>`).join('');
      const vmax = Math.max(0, ...data.rows.map((r) => Math.max(0, ...r.values.map((v) => v || 0))));
      const hcell = (v, raw, max, tip) => `<td class="num hm${raw ? '' : ' hm0'}"${raw && max ? ` style="--a:${(raw / max).toFixed(3)}"` : ''}${tip ? ` title="${esc(tip)}"` : ''}>${v}</td>`;
      const planTip = (r, i) => (r.col_plan_pct && r.col_plan_pct[i] != null ? `გეგმის შესრულება: ${fmt(r.col_plan_pct[i])}%` : '');
      const headings = '<th class="num">აქტიური დღის საშუალო</th><th class="num" title="შემოწმებული ÷ სამუშაო დღის ეკვივალენტი">კორექტ. საშუალო</th><th class="num">სულ შემოწმებული</th>' +
        '<th class="num" title="დღის ნორმა × ვალდებულება">გეგმა</th><th class="num" title="შემოწმებული ÷ გეგმა">გეგმის შესრ. %</th><th class="num">უარყოფითი გადაწყვეტილებების %</th>';
      const planCls = (v) => (v == null ? 'r-sum' : v >= 100 ? 'r-sum pl-ok' : v < 80 ? 'r-sum pl-low' : 'r-sum');
      const rows = data.rows.map((r) => {
        const status = data.statuses?.[r.operator_id] || {};
        const values = r.values.map((v, i) => kind === 'weekly'
          ? (!v && status[data.columns[i].key] ? esc(status[data.columns[i].key]) : fmt(r.week_avg[i]))
          : fmt(v));
        return `<tr><th scope="row">${esc(r.label)}</th>` + values.map((v, i) => hcell(v, r.values[i], vmax, planTip(r, i))).join('') +
          cell(fmt(r.active_day_avg), 'r-sum') + cell(r.adj_day_avg == null ? '—' : fmt(r.adj_day_avg), 'r-sum') + cell(fmt(r.total), 'r-sum') +
          cell(r.plan ? fmt(r.plan) : '—', 'r-sum') + cell(pct(r.plan_pct), planCls(r.plan_pct)) + cell(pct(r.negative_pct), 'r-sum') + '</tr>';
      }).join('');
      const rechecks = [...data.rows, ...(data.recheck_extra || [])].filter((r) => r.rechecked_total);
      const rmax = Math.max(0, ...rechecks.map((r) => Math.max(0, ...r.rechecked.map((v) => v || 0))));
      const detail = rechecks.length ? '<h3 class="rep-h3">დაბრუნებული პასუხების დამუშავება</h3><table class="data compact rep hm-t"><thead><tr><th>ოპერატორი</th>' +
        columns + '<th class="num">სულ</th></tr></thead><tbody>' + rechecks.map((r) =>
          `<tr><th scope="row">${esc(r.label)}</th>${r.rechecked.map((v) => hcell(fmt(v), v, rmax)).join('')}${cell(`<b>${fmt(r.rechecked_total)}</b>`, 'r-sum')}</tr>`).join('') +
        `</tbody><tfoot><tr class="r-tot"><th scope="row">სულ</th>${data.columns.map((c, i) => cell(fmt(rechecks.reduce((a, r) => a + (r.rechecked[i] || 0), 0)))).join('')}${cell(`<b>${fmt(rechecks.reduce((a, r) => a + (r.rechecked_total || 0), 0))}</b>`, 'r-sum')}</tr></tfoot></table>` : '';
      const ctot = (data.totals && data.totals.columns) || [];
      const foot = kind === 'daily' ? `<tfoot><tr class="r-tot"><th scope="row">სულ</th>${ctot.map((v) => cell(fmt(v))).join('')}${cell('')}${cell('')}${cell(`<b>${fmt(data.totals.total)}</b>`, 'r-sum')}${cell('')}${cell('')}${cell('')}</tr></tfoot>` : '';
      box.innerHTML = '<table class="data compact rep hm-t"><thead><tr><th>ოპერატორი</th>' + columns + headings +
        '</tr></thead><tbody>' + rows + '</tbody>' + foot + '</table>' + detail;
      const note = document.getElementById('rep-note');
      if (note) note.innerHTML = `${esc(data.definitions)} <a href="/stats/reports/${kind}.xlsx?${esc(query.toString())}" download>Excel — იგივე ფილტრები</a>`;
      repData = { kind, data, rechecks };
      repSummary();
      drawRep();
    } catch (e) {
      if (!current()) return;
      if (e.status === 401) { wipeAll(e.status); return; }
      if (e.status === 403) { sec.hidden = true; SC.dropApi(`/api/stats/reports/${kind}`); }
      box.textContent = 'რეპორტი ვერ ჩაიტვირთა.';
      const k = document.getElementById('rep-kpis'); if (k) k.innerHTML = '';
      ['ch-rep-ops', 'ch-rep-dyn'].forEach(dropChart);
    }
  }

  // ── T-063 §5 / T-064: შემოწმებული პასუხების სტატისტიკა — Backend checked_answers:
  //    {weeks:[{key, label, columns:[{key, label, in_range}], rows:[{label, values (5; პერიოდის გარეთ — null), total}]}],
  //     period:{date_from, date_to, rows:[{label, total}]}}. თითო კვირა — ცალკე ბლოკი (ახალი ზემოთ), ბოლოს მთლიანი პერიოდი.
  function renderChecked(d) {                                       // ხედები (შეჯამება / დღიური / კვირეული) — stats-insights.js
    const sec = document.getElementById('chk-ans');
    if (sec) sec.hidden = !d.checked_answers;
  }

  // ── გუნდების ეფექტიანობა ─────────────────────────────────────────────
  const TM = { open: new Set(), view: 'teams' };
  const tmEl = (id) => document.getElementById(id);
  const norm = (s) => (s || '').toLocaleLowerCase().replace(/\s+/g, ' ').trim();
  const pctCell = (v, bar) => (v === null || v === undefined) ? '<span class="muted">—</span>'
    : `<span class="tm-pct">${pct(v)}${bar ? `<span class="tm-mini"><span style="width:${Math.min(100, v || 0)}%"></span></span>` : ''}</span>`;
  function mix(r) {
    const c = r.checked || 0;
    if (!c) return '<span class="muted">—</span>';
    const w = (k) => (100 * (r[k] || 0) / c).toFixed(1);
    return `<span class="tm-mix" title="დადებითი ${fmt(r.positive || 0)} · რეკომენდაცია ${fmt(r.recommendation || 0)} · უარყოფითი ${fmt(r.negative || 0)}">` +
      `<span class="p" style="width:${w('positive')}%"></span><span class="r" style="width:${w('recommendation')}%"></span><span class="n" style="width:${w('negative')}%"></span></span>`;
  }
  function metrics(r, isMgr) {
    return `<span class="tm-m tm-chk" data-l="შემოწმებული"><b>${fmt(r.checked || 0)}</b></span>` +
      `<span class="tm-m" data-l="შედეგები">${mix(r)}</span>` +
      `<span class="tm-m" data-l="უარყოფითი %">${pctCell(r.defect_rate, true)}</span>` +
      `<span class="tm-m" data-l="კრიტიკული %">${pctCell(r.critical_rate)}</span>` +
      `<span class="tm-m" data-l="გასწორდა %">${pctCell(r.corrected_rate)}</span>` +
      `<span class="tm-m" data-l="ველზე ღია">${fmt(r.in_field || 0)}</span>` +
      `<span class="tm-m" data-l="არ დათანხმება">${fmt(r.disputed || 0)}${isMgr && r.median_response_days !== null && r.median_response_days !== undefined
        ? `<small class="tm-sub" title="პასუხის დრო">პასუხი ${fmt(r.median_response_days)} დღ.</small>` : ''}</span>`;
  }
  const initials = (nm) => (nm || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((x) => x[0]).join('');
  const sortRows = (rows, key) => rows.slice().sort((a, b) => key === 'name'
    ? (a.name || '').localeCompare(b.name || '', 'ka') : ((b[key] || 0) - (a[key] || 0)) || ((b.checked || 0) - (a.checked || 0)));
  function renderTeams(d) {
    const sec = tmEl('teams');
    if (!sec) return;
    const teams = Array.isArray(d.teams) ? d.teams : null;
    sec.hidden = !teams;
    // გუნდების ხედი ცვლის მენეჯერების ცხრილს და ამზომველების ცხრილს (დიაგრამა რჩება); სხვა როლებს — ძველი სექციები
    const mc = tmEl('t-managers-card'); if (mc) mc.hidden = !!teams;
    const sv = document.querySelector('[data-sec=surveyors]'); if (sv && teams) sv.hidden = true;
    if (!teams) return;
    TM.data = d;
    const sel = tmEl('tm-mgr');
    const keep = sel.value;
    sel.innerHTML = '<option value="">ყველა მენეჯერი</option>' + teams.map((t) => `<option value="${t.id === null ? 'none' : t.id}">${esc(t.name || 'მენეჯერი მიუთითებელი არ არის')}</option>`).join('');
    sel.value = keep; if (sel.value !== keep) sel.value = '';
    drawTeams();
  }
  function drawTeams() {
    const d = TM.data; if (!d) return;
    const teams = d.teams || [];
    const q = norm(tmEl('tm-q').value), mgr = tmEl('tm-mgr').value, key = tmEl('tm-sort').value;
    const list = tmEl('tm-list');
    document.querySelectorAll('#teams [data-view]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.view === TM.view ? 'true' : 'false'));
    tmEl('tm-mgr').disabled = TM.view === 'all';
    tmEl('tm-toggle-all').hidden = TM.view === 'all';
    if (TM.view === 'all') {                                       // ყველა ამზომველი — არსებული სრული სია (მენეჯერის გარეშე ოქმებიც)
      const rows = sortRows((d.surveyors || []).filter((s) => !q || norm(s.name).includes(q)), key);
      list.innerHTML = rows.map((s) => `<div class="tm-row tm-flat" role="treeitem"><span class="tm-name"><span class="tm-av sm">${esc(initials(s.name))}</span><span class="tm-nm">${esc(s.name)}</span></span>${metrics(s, false)}</div>`).join('');
      tmEl('tm-empty').hidden = rows.length > 0;
      return;
    }
    const count = {};                                               // ამზომველი რამდენი მენეჯერის ოქმებზეა
    teams.filter((t) => t.id !== null).forEach((t) => (t.surveyors || []).forEach((s) => { count[s.id] = (count[s.id] || 0) + 1; }));   // „გარეშე“ გუნდი არ არის
    const shown = [];
    const ordered = sortRows(teams.map((t) => Object.assign({}, t.totals || {}, { _t: t, name: t.name })), key);
    ordered.sort((a, b) => (a._t.id === null) - (b._t.id === null));   // „მენეჯერის გარეშე“ — ყოველთვის ბოლოში
    ordered.forEach((row) => {
      const t = row._t, tid = t.id === null ? 'none' : String(t.id);
      if (mgr && mgr !== tid) return;
      const mHit = !q || norm(t.name).includes(q);
      const svs = sortRows((t.surveyors || []).filter((s) => mHit || norm(s.name).includes(q)), key);
      if (!mHit && !svs.length) return;
      const open = TM.open.has(tid) || (!!q && !mHit && svs.length > 0);   // ამზომველი მოიძებნა — ჯგუფი იხსნება
      shown.push({ t, tid, row, svs, open });
    });
    list.innerHTML = shown.map(({ t, tid, row, svs, open }) => {
      const name = t.id === null ? 'მენეჯერი მიუთითებელი არ არის' : (t.name || '—');
      const head = `<div class="tm-row tm-mgr${open ? ' open' : ''}${t.id === null ? ' tm-nomgr' : ''}" role="treeitem" aria-expanded="${open}" data-tid="${tid}" tabindex="0">` +
        `<span class="tm-name"><span class="tm-chev" aria-hidden="true"></span><span class="tm-av${t.id === null ? ' none' : ''}">${t.id === null ? '—' : esc(initials(name))}</span>` +
        `<span class="tm-nm">${esc(name)}<small>${fmt((t.surveyors || []).length)} ამზომველი${t.id === null ? ' · ოქმები მენეჯერის გარეშე' : ''}</small></span></span>${metrics(row, true)}</div>`;
      if (!open) return head;
      const kids = svs.length ? svs.map((s) => {
        const hit = !!q && norm(s.name).includes(q);
        return `<div class="tm-row tm-sv${hit ? ' hit' : ''}" role="treeitem"><span class="tm-name"><span class="tm-av sm">${esc(initials(s.name))}</span>` +
          `<span class="tm-nm">${esc(s.name)}${count[s.id] > 1 ? `<span class="tm-badge" title="ამ ამზომველს სხვა მენეჯერის ოქმებიც აქვს — იქ თავისი შედეგით ჩანს">${count[s.id]} გუნდში</span>` : ''}</span></span>${metrics(s, false)}</div>`;
      }).join('') : '<div class="tm-row tm-sv tm-none">ამ ჭრილში ამზომველი არ არის.</div>';
      return head + `<div class="tm-kids" role="group">${kids}</div>`;
    }).join('');
    tmEl('tm-empty').hidden = shown.length > 0;
    tmEl('tm-toggle-all').textContent = shown.some((x) => !x.open) ? 'ყველას გაშლა' : 'ყველას ჩაკეცვა';
  }
  (function initTeams() {
    const list = tmEl('tm-list');
    if (!list) return;
    const toggle = (row) => { const id = row.dataset.tid; if (TM.open.has(id)) TM.open.delete(id); else TM.open.add(id); drawTeams(); };
    list.addEventListener('click', (e) => { const r = e.target.closest('.tm-mgr'); if (r) toggle(r); });
    list.addEventListener('keydown', (e) => { const r = e.target.closest('.tm-mgr'); if (r && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); toggle(r); } });
    let tmr = null;
    tmEl('tm-q').addEventListener('input', () => { clearTimeout(tmr); tmr = setTimeout(drawTeams, 120); });
    tmEl('tm-mgr').addEventListener('change', () => { const v = tmEl('tm-mgr').value; if (v) TM.open.add(v); drawTeams(); });
    tmEl('tm-sort').addEventListener('change', drawTeams);
    document.querySelectorAll('#teams [data-view]').forEach((b) => b.addEventListener('click', () => { TM.view = b.dataset.view; drawTeams(); }));
    tmEl('tm-toggle-all').addEventListener('click', () => {
      const rows = Array.from(list.querySelectorAll('.tm-mgr'));
      const anyClosed = rows.some((r) => !r.classList.contains('open'));
      rows.forEach((r) => (anyClosed ? TM.open.add(r.dataset.tid) : TM.open.delete(r.dataset.tid)));
      drawTeams();
    });
  })();

  function render(d) {
    const sec = new Set(d.sections);
    document.querySelectorAll('[data-sec]').forEach((el) => { el.hidden = !sec.has(el.dataset.sec); });
    if (d.kpi) renderKpi(d.kpi);
    if (d.trend) renderTrend(trendData(d));
    renderReports(d);
    renderChecked(d);
    if (d.operators) {
      // ჯგუფები: პროდუქტიულობა · გადამოწმებული პასუხები · გადაწყვეტილებები · მიმდინარე სამუშაო. ყველა მაჩვენებელი უცვლელია;
      // სათაური მოკლეა ჯგუფის შიგნით, სრული — title-ში. წილი = რაოდენობა ÷ შემოწმებული (როგორც ცხრილის „%“-ში).
      const share = (v, r) => (r.checked ? Math.round(1000 * (v || 0) / r.checked) / 10 : null);
      const dec = (cls) => (v, r) => `<span class="dv ${cls}">${n(v)}<small>${share(v, r) === null ? '' : pct(share(v, r))}</small></span>`;
      const mix = (v, r) => { const c = r.checked || 0, w = (k) => (c ? (100 * (r[k] || 0) / c).toFixed(1) : 0);
        return `<b>${n(v)}</b>${c ? `<span class="tm-mix op-mix" title="დადებითი ${pct(share(r.positive, r))} · რეკომენდაცია ${pct(share(r.recommendation, r))} · უარყოფითი ${pct(share(r.negative, r))}"><span class="p" style="width:${w('positive')}%"></span><span class="r" style="width:${w('recommendation')}%"></span><span class="n" style="width:${w('negative')}%"></span></span>` : ''}`; };
      table('t-operators', [
        { key: 'name', label: 'ოპერატორი', fmt: (v) => `<span class="op-name">${esc(v)}</span>` },
        { key: 'passed', label: 'გავლილი', num: true, fmt: (v) => `<b>${n(v)}</b>`, g: true, title: 'გავლილი ოქმები' },
        { key: 'daily_avg', label: 'დღის საშ.', num: true, fmt: n, title: 'აქტიური დღის საშუალო' },
        { key: 'adj_daily_avg', label: 'კორექტ. საშ.', num: true, fmt: (v) => (v == null ? '—' : n(v)), title: 'კორექტირებული დღიური საშუალო: შემოწმებული ÷ სამუშაო დღის ეკვივალენტი' },
        { key: 'plan_pct', label: 'გეგმა %', num: true, fmt: (v, r) => (v == null ? '—' : `<span class="${v >= 100 ? 'pl-ok' : v < 80 ? 'pl-low' : ''}">${pct(v)}</span>`), title: 'გეგმის შესრულება: შემოწმებული ÷ (ნორმა × ვალდებულება)' },
        { key: 'sporadic', label: 'მ.შ. სპორ.', num: true, fmt: n, title: 'მ.შ. სპორადული' },
        { key: 'recheck_rechecked', label: 'სულ', num: true, fmt: (v) => `<b>${n(v)}</b>`, g: true, title: 'ველის პასუხის გადამოწმება' },
        { key: 'recheck_confirmed', label: 'დადასტ.', num: true, fmt: n, title: 'მ.შ. დადასტურდა' },
        { key: 'recheck_returned', label: 'ხელახლა დაბრ.', num: true, fmt: n, title: 'მ.შ. ხელახლა დაბრუნდა' },
        { key: 'recheck_clarified', label: 'დაზუსტ.', num: true, fmt: n, title: 'მ.შ. დაზუსტება გადაწყდა' },
        { key: 'recheck_closed_no_fix', label: 'დაიხურა', num: true, fmt: n, title: 'მ.შ. დაიხურა გამოსწორების გარეშე' },
        { key: 'checked', label: 'შემოწმებული', num: true, fmt: mix, g: true, title: 'შემოწმებული (სტატუსით); ზოლი — გადაწყვეტილებების განაწილება' },
        { key: 'positive', label: 'დადებითი', num: true, fmt: dec('dv-pos') },
        { key: 'recommendation', label: 'რეკომ.', num: true, fmt: dec('dv-rec'), title: 'რეკომენდაცია' },
        { key: 'negative', label: 'უარყოფითი', num: true, fmt: dec('dv-neg') },
        { key: 'defect_rate', label: 'უარყ. %', num: true, fmt: rateBar, title: 'უარყოფითი გადაწყვეტილებების %' },
        { key: 'pending', label: 'გასავლელი', num: true, fmt: (v) => `<b>${n(v)}</b>`, g: true },
        { key: 'returned_to_check', label: 'დაბრ. შესამოწმ.', num: true, fmt: n, title: 'დაბრუნებული შესამოწმებელი (ახლა)' },
        { key: 'returned', label: 'QC-მ დააბრუნა', num: true, fmt: n },
      ], d.operators, { sort: 'checked', cls: 'op-t', groups: [['პროდუქტიულობა', 5], ['გადამოწმებული პასუხები', 5], ['გადაწყვეტილებები', 5], ['მიმდინარე სამუშაო', 3]] });
    }
    if (d.managers) {
      renderManagerChart(d.managers, d.kpi ? d.kpi.defect_rate : null);
      table('t-managers', [
        { key: 'name', label: 'მენეჯერი' },
        { key: 'checked', label: 'შემოწმებული', num: true, fmt: n },
        { key: 'negative', label: 'უარყოფითი', num: true, fmt: n },
        { key: 'defect_rate', label: 'უარყოფითი გადაწყვეტილებების %', num: true, fmt: rateBar },
        { key: 'critical_rate', label: 'კრიტიკული %', num: true, fmt: pct },
        { key: 'corrected_rate', label: 'გასწორდა %', num: true, fmt: pct },
        { key: 'in_field', label: 'ველზე ღია', num: true, fmt: n },
        { key: 'disputed', label: 'არ დათანხმება', num: true, fmt: n },
        { key: 'median_response_days', label: 'პასუხის დრო', num: true, fmt: (v) => v === null || v === undefined ? '—' : `${fmt(v)} დღე` },
      ], d.managers, { sort: 'checked' });
    }
    if (d.surveyors) table('t-surveyors', [
      { key: 'name', label: 'ამზომველი' },
      { key: 'checked', label: 'შემოწმებული', num: true, fmt: n },
      { key: 'positive', label: 'დადებითი', num: true, fmt: n },
      { key: 'negative', label: 'უარყოფითი', num: true, fmt: n },
      { key: 'recommendation', label: 'რეკომ.', num: true, fmt: n },
      { key: 'defect_rate', label: 'უარყოფითი გადაწყვეტილებების %', num: true, fmt: rateBar },
      { key: 'corrected', label: 'გასწორდა', num: true, fmt: n },
      { key: 'in_field', label: 'დარჩა გასასწორებელი', num: true, fmt: n },
      { key: 'disputed', label: 'არ დაეთანხმა', num: true, fmt: n },
    ], d.surveyors, { sort: 'checked', search: 'surv-q' });
    renderTeams(d);
    if (d.codes) renderCodes(d.codes, d.code_catalog);
    if (d.zones) renderZones(d.zones);
    if (d.restricted) {
      const r = d.restricted;
      if (r.qc_errors) table('t-qcerr', [
        { key: 'name', label: 'ოპერატორი' },
        { key: 'error_rate', label: 'შეცდომის %', num: true, fmt: (v) => (v == null ? '—' : v + '%') },
        { key: 'error_items', label: 'შეცდომიანი ოქმი', num: true, fmt: n },
        { key: 'errors_total', label: 'შეცდომა სულ', num: true, fmt: n },
        { key: 'qc_errors', label: 'ველი მართალია', num: true, fmt: n },
        { key: 'qc_partial_errors', label: 'ნაწილობრივ (კოდით)', num: true, fmt: n },
        { key: 'wrong_defect', label: 'არასწორი ხარვეზი', num: true, fmt: n },
        { key: 'missed_defect', label: 'გამორჩენილი', num: true, fmt: n },
        { key: 'incomplete_info', label: 'არასრულყოფილი ინფ.', num: true, fmt: n },
        { key: 'correct', label: 'სწორია', num: true, fmt: n },
        { key: 'reviewed', label: 'შეფასებული', num: true, fmt: n },
        { key: 'both_right', label: 'ორივე მართალია', num: true, fmt: n },
        { key: 'checked', label: 'შემოწმებული', num: true, fmt: n },
      ], r.qc_errors, { sort: 'errors_total' });
      const lf = document.getElementById('legacy-flags');
      if (lf && r.review_sources) {
        const s = r.review_sources;
        lf.textContent = `შეფასებებიდან ${fmt(s.legacy)} — ძველი ცხრილის TYPE სვეტიდან, ${fmt(s.manual)} — ახალ სისტემაში.`;
      }
      if (r.false_fix_by_manager) table('t-falsefix', [
        { key: 'name', label: 'საველე მენეჯერი' },
        { key: 'false_fix', label: 'ცრუ „შესწორდა“', num: true, fmt: n },
        { key: 'returned_items', label: 'დაბრუნებული შემთხვევა', num: true, fmt: n },
        { key: 'returns', label: 'დაბრუნება სულ', num: true, fmt: n },
      ], r.false_fix_by_manager, { sort: 'returns' });
    }
    // stats-insights.js (შეჯამებები / დიაგრამები) — იგივე პასუხი, ახალი მოთხოვნის გარეშე
    window.QCP_STATS_LAST = d;      // stats-insights.js შეიძლება მოგვიანებით ჩაიტვირთოს (ქეშიდან ჩატვირთვა — microtask-ში, მის listener-მდე)
    try { window.dispatchEvent(new CustomEvent('qcp:stats', { detail: d })); } catch (e) { /* ძველი ბრაუზერი */ }
  }

  // ── განმარტებები: ერთი popover მთელ გვერდზე (info-btn → <template id="tip-…">) ─────────────────────
  // hover (მცირე დაყოვნებით) / focus (კლავიატურა) / დაჭერა (მობილური — ფიქსირდება); Esc ხურავს და ფოკუსს აბრუნებს.
  // position: fixed + viewport-ის საზღვრები — scroll-კონტეინერი ან overflow არ ჭრის; ზემოთ/ქვემოთ ავტომატურად ბრუნდება.
  const tipBox = document.createElement('div');
  tipBox.className = 'tipbox'; tipBox.id = 'stats-tip'; tipBox.setAttribute('role', 'tooltip'); tipBox.hidden = true;
  document.body.appendChild(tipBox);
  let tipFor = null, pinned = false, hoverT = 0, escFrom = null;   // escFrom — Esc-ის შემდეგ ფოკუსის დაბრუნება ხელახლა არ ხსნის
  function place() {
    if (!tipFor) return;
    const r = tipFor.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight, m = 12;
    tipBox.style.maxWidth = Math.min(380, vw - 2 * m) + 'px';
    tipBox.style.maxHeight = '';
    const bw = tipBox.offsetWidth, bh = tipBox.offsetHeight;
    // ღილაკი ზედა მარჯვენა კუთხეშია — popover მისი მარჯვენა კიდიდან მარცხნივ იშლება
    const x = Math.max(m, Math.min(r.right - bw + 6, vw - bw - m));
    const spaceBelow = vh - r.bottom - 8 - m, spaceAbove = r.top - 8 - m;
    // ქვემოთ, თუ ეტევა; თუ არა — ზემოთ; თუ არც ერთი — მეტი ადგილის მხარე, შიდა scroll-ით (ტელეფონი)
    const below = bh <= spaceBelow || (bh > spaceAbove && spaceBelow >= spaceAbove);
    const room = below ? spaceBelow : spaceAbove;
    if (bh > room) tipBox.style.maxHeight = Math.max(120, room) + 'px';
    const h = Math.min(bh, Math.max(120, room));
    const y = below ? r.bottom + 8 : r.top - 8 - h;
    tipBox.style.left = x + 'px'; tipBox.style.top = Math.max(m, y) + 'px';
    tipBox.dataset.side = below ? 'bottom' : 'top';
  }
  function showTip(btn, pin) {
    const tpl = document.getElementById(btn.dataset.tipFor);
    if (!tpl) return;
    if (tipFor && tipFor !== btn) { tipFor.removeAttribute('aria-describedby'); tipFor.setAttribute('aria-expanded', 'false'); }
    tipFor = btn; pinned = !!pin;
    tipBox.replaceChildren(tpl.content.cloneNode(true));          // სერვერის შაბლონის ტექსტი — მომხმარებლის მონაცემი არა
    if (btn.dataset.tipFor === 'tip-volume' && !hasPendingCard) tipBox.querySelectorAll('[data-k="pending"]').forEach((e) => e.remove());
    tipBox.hidden = false;
    btn.setAttribute('aria-describedby', 'stats-tip'); btn.setAttribute('aria-expanded', 'true');
    place();
  }
  function hideTip() {
    clearTimeout(hoverT);
    if (tipFor) { tipFor.removeAttribute('aria-describedby'); tipFor.setAttribute('aria-expanded', 'false'); }
    tipFor = null; pinned = false; tipBox.hidden = true;
  }
  const tipOf = (e) => (e.target && e.target.closest ? e.target.closest('.info-btn') : null);
  document.addEventListener('mouseover', (e) => {
    const b = tipOf(e);
    if (!b || pinned) return;
    clearTimeout(hoverT); hoverT = setTimeout(() => showTip(b, false), 90);
  });
  document.addEventListener('mouseout', (e) => {
    const b = tipOf(e);
    if (!b) return;
    clearTimeout(hoverT);
    if (b === tipFor && !pinned && document.activeElement !== b) hideTip();
  });
  document.addEventListener('focusin', (e) => {
    const b = tipOf(e);
    if (b) { if (b !== tipFor && b !== escFrom) showTip(b, false); escFrom = null; } else if (tipFor && !pinned) hideTip();
  });
  document.addEventListener('focusout', (e) => { if (e.target === tipFor && !pinned) hideTip(); });
  document.addEventListener('click', (e) => {
    const b = tipOf(e);
    if (b) { e.preventDefault(); if (tipFor === b && pinned) hideTip(); else showTip(b, true); return; }
    if (tipFor && !tipBox.contains(e.target)) hideTip();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && tipFor) { const b = tipFor; hideTip(); if (document.activeElement !== b) { escFrom = b; b.focus({ preventScroll: true }); } } });
  window.addEventListener('scroll', () => { if (tipFor) { if (pinned || document.activeElement === tipFor) place(); else hideTip(); } }, { passive: true, capture: true });
  window.addEventListener('resize', () => { if (tipFor) place(); });

  restore();
  load(SC.reload);
})();
