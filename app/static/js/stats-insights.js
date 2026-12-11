/* სტატისტიკა — შეჯამებები და დიაგრამები (2026-12-10): QC ოპერატორები, გადაწყვეტილებების განაწილება,
   შემოწმებული პასუხები, შეზღუდული სტატისტიკა. მონაცემი — stats.js-ის იგივე /api/stats პასუხი (event `qcp:stats`),
   ახალი მოთხოვნა და ახალი ფორმულა არ არის: მხოლოდ ჯამები და წილი = რაოდენობა ÷ შემოწმებული (როგორც არსებულ ცხრილებში).
   ხილულია მხოლოდ ის, რაც როლს სერვერმა დაუბრუნა; დამალულ / აკეცილ დიაგრამას არ ხატავს. */
(function () {
  'use strict';
  const root = document.getElementById('stats-root');
  if (!root || !window.echarts) return;
  const ROLE = root.dataset.role || '';
  const KEY = `qcp-stats-ins:v1:${ROLE}`;
  let ui = {}; try { ui = JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { ui = {}; }
  delete ui.decOff; delete ui.chkWeek;            // პერიოდის არჩევანი — მხოლოდ ამ ვიზიტზე; ყოველი გახსნა მიმდინარეთი იწყება
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(Object.assign({}, ui, { decOff: undefined }))); } catch (e) { /* private mode */ } };
  const $ = (id) => document.getElementById(id);
  const FONT = '"Noto Sans Georgian", "Segoe UI", system-ui, sans-serif';
  const fmt = (n) => (n === null || n === undefined || Number.isNaN(n)) ? '—' : (Number.isInteger(n) ? n.toLocaleString('en-US').replace(/,/g, ' ') : (Math.round(n * 10) / 10).toString());
  const pct = (a, b) => (b ? Math.round(1000 * a / b) / 10 : null);
  const pc = (v) => (v === null || v === undefined ? '—' : `${fmt(v)}%`);
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const sum = (rows, k) => rows.reduce((a, r) => a + (Number(r[k]) || 0), 0);
  const C = {};
  function colors() {
    const s = getComputedStyle(document.documentElement), v = (n, f) => (s.getPropertyValue(n) || '').trim() || f;
    Object.assign(C, { pos: v('--pos', '#16a34a'), neg: v('--neg', '#dc2626'), rec: v('--major', '#d97706'), blue: v('--accent', '#2563eb'),
      ink: v('--text', '#111'), muted: v('--muted', '#667'), grid: v('--hairline', '#e5e7eb'), surface: v('--card', '#fff'), axis: v('--border-strong', '#ccc') });
  }
  colors();
  const visible = (el) => !!(el && el.getClientRects().length);
  function chart(el) { return echarts.getInstanceByDom(el) || echarts.init(el, null, { renderer: 'canvas' }); }
  const tip = { trigger: 'axis', axisPointer: { type: 'shadow' }, confine: true, backgroundColor: C.surface, borderColor: C.axis, textStyle: { fontFamily: FONT, fontSize: 12.5 } };
  const kpi = (box, items) => { if (box) box.innerHTML = items.map(([k, v, s, c]) => `<div class="ins-kpi${c ? ' k-' + c : ''}"><span class="k">${esc(k)}</span><span class="v">${v}</span>${s ? `<span class="s">${s}</span>` : ''}</div>`).join(''); };
  const empty = (el, t) => { const c = echarts.getInstanceByDom(el); if (c) c.dispose(); el.style.height = '120px'; el.innerHTML = `<p class="ins-empty">${esc(t)}</p>`; };

  // ღერძის წარწერა: ECharts-ის width + overflow:'truncate' + containLabel ქართულ სახელს მარცხნიდან ჭრიდა (პირველი ასო);
  // ამიტომ სახელი JS-ით მოკლდება ბოლოდან, სრული — tooltip-ში
  const short = (s) => { s = String(s ?? ''); return s.length > 28 ? s.slice(0, 27) + '…' : s; };
  // ჰორიზონტალური სვეტები (ოპერატორი / მენეჯერი) — ერთი ან რამდენიმე სერია
  function hbars(el, names, series, o) {
    o = o || {};
    if (!names.length) { empty(el, 'არჩეულ ჭრილში მონაცემი არ არის.'); return; }
    if (el.querySelector('.ins-empty')) el.innerHTML = '';
    el.style.height = Math.max(170, names.length * (series.length > 1 && !o.stack ? 34 : 28) + 70) + 'px';
    const c = chart(el); c.resize();
    c.setOption({
      animationDuration: 250, textStyle: { fontFamily: FONT }, color: series.map((s) => s.color),
      legend: series.length > 1 ? { top: 0, left: 0, icon: 'roundRect', itemWidth: 10, itemHeight: 10, textStyle: { color: C.muted, fontSize: 12 } } : undefined,
      grid: (window.QCP_NAME_GRID || ((n, px, g) => Object.assign({ left: 12, bottom: 6, containLabel: true }, g)))(names.map(short), 12, { right: 56, top: series.length > 1 ? 30 : 8 }),
      tooltip: Object.assign({}, tip, { valueFormatter: o.pct ? (v) => pc(v) : (v) => fmt(v) }),
      xAxis: { type: 'value', max: o.max, axisLabel: { color: C.muted, formatter: o.pct ? '{value}%' : '{value}' }, splitLine: { lineStyle: { color: C.grid } } },
      yAxis: { type: 'category', inverse: true, data: names, axisTick: { show: false }, axisLine: { lineStyle: { color: C.axis } }, axisLabel: { color: C.ink, fontSize: 12, margin: 10, formatter: short } },
      series: series.map((s) => ({ name: s.name, type: 'bar', stack: o.stack ? 'a' : undefined, barMaxWidth: 18, data: s.data,
        itemStyle: { borderRadius: o.stack ? 0 : [0, 4, 4, 0] },
        label: { show: !o.stack || o.pct, position: o.stack ? 'inside' : 'right', color: o.stack ? '#fff' : C.muted, fontSize: 11,
          formatter: (p) => (o.stack ? (p.value >= 8 ? pc(p.value) : '') : (p.value == null ? '—' : o.pct ? pc(p.value) : fmt(p.value))) } })),
    }, true);
  }

  // პერიოდის ნავიგაცია (‹ › მიმდინარე) — მხოლოდ ამ სექციის ხედი; ზედა ფილტრებს არ ცვლის
  function navSet(id, label, canPrev, canNext, isCur) {
    const nav = $(id); if (!nav) return;
    nav.hidden = !label;
    nav.querySelector('.pn-label').innerHTML = label || '';
    nav.querySelector('[data-pn=prev]').disabled = !canPrev;
    nav.querySelector('[data-pn=next]').disabled = !canNext;
    nav.querySelector('[data-pn=cur]').disabled = !!isCur;
  }
  function navOn(id, fn) { const nav = $(id); if (nav) nav.addEventListener('click', (e) => { const b = e.target.closest('[data-pn]'); if (b && !b.disabled) fn(b.dataset.pn); }); }
  // სითბური უჯრა: ფერის სიმკვრივე = მნიშვნელობა ÷ ცხრილის მაქსიმუმი (მხოლოდ ვიზუალი; რიცხვი უცვლელია)
  const hm = (v, max, txt) => `<td class="num hm${v ? '' : ' hm0'}"${v && max ? ` style="--a:${(v / max).toFixed(3)}"` : ''}>${txt === undefined ? fmt(v || 0) : txt}</td>`;
  const tbar = (v, max) => `<td class="num r-sum"><span class="tbar"><i style="--w:${max ? (v / max).toFixed(3) : 0}"></i><b>${fmt(v || 0)}</b></span></td>`;

  // ── 1. QC ოპერატორები ───────────────────────────────────────────
  const OPM = {
    passed: ['გავლილი ოქმები', 'blue'], checked: ['შემოწმებული (სტატუსით)', 'blue'], positive: ['დადებითი', 'pos'], negative: ['უარყოფითი', 'neg'],
    recommendation: ['რეკომენდაცია', 'rec'], defect_rate: ['უარყოფითი გადაწყვეტილებების %', 'neg'], pending: ['გასავლელი', 'blue'], daily_avg: ['აქტიური დღის საშუალო', 'blue'],
    adj_daily_avg: ['კორექტირებული დღიური საშუალო', 'blue'], plan_pct: ['გეგმის შესრულება %', 'blue'],
  };
  function drawOps(d) {
    const el = $('ch-opv'); if (!el) return;
    const rows = (d.operators || []).slice();
    const ck = sum(rows, 'checked'), ps = sum(rows, 'positive'), ng = sum(rows, 'negative'), rc = sum(rows, 'recommendation');
    kpi($('opv-kpis'), [['გავლილი', fmt(sum(rows, 'passed')), '', 'blue'], ['შემოწმებული', fmt(ck), 'სტატუსით', 'blue'],
      ['დადებითი', fmt(ps), pc(pct(ps, ck)), 'pos'], ['რეკომენდაცია', fmt(rc), pc(pct(rc, ck)), 'rec'], ['უარყოფითი', fmt(ng), pc(pct(ng, ck)), 'neg']]);
    if (!visible(el)) return;
    const m = $('opv-metric').value;
    if (m === 'dist' || m === 'mix') {
      rows.sort((a, b) => (b.checked || 0) - (a.checked || 0));
      const v = (r, k) => (m === 'dist' ? pct(r[k] || 0, r.checked || 0) || 0 : (r[k] || 0));
      hbars(el, rows.map((r) => r.name), [
        { name: 'დადებითი', color: C.pos, data: rows.map((r) => v(r, 'positive')) },
        { name: 'რეკომენდაცია', color: C.rec, data: rows.map((r) => v(r, 'recommendation')) },
        { name: 'უარყოფითი', color: C.neg, data: rows.map((r) => v(r, 'negative')) }], { stack: true, pct: m === 'dist', max: m === 'dist' ? 100 : undefined });
      return;
    }
    const [lbl, col] = OPM[m];
    rows.sort((a, b) => (b[m] || 0) - (a[m] || 0));
    const none = m === 'plan_pct' || m === 'adj_daily_avg';            // გეგმა 0 → „—“, არა 0
    hbars(el, rows.map((r) => r.name), [{ name: lbl, color: C[col], data: rows.map((r) => r[m] ?? (none ? null : 0)) }], { pct: m === 'defect_rate' || m === 'plan_pct' });
  }

  // ── 2. გადაწყვეტილებების განაწილება ───────────────────────────────────
  const MON = ['იან', 'თებ', 'მარ', 'აპრ', 'მაი', 'ივნ', 'ივლ', 'აგვ', 'სექ', 'ოქტ', 'ნოე', 'დეკ'];
  const dLabel = (iso) => `${Number(iso.slice(8, 10))} ${MON[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`;
  function decSeries(d, by) {
    if (by === 'week') return (d.trend || []).map((t) => ({ ...t, label: `${dLabel(t.week_start)} – ${dLabel(t.week_end)}`, short: t.label }));
    if (by === 'day') return (d.trend_daily || []).map((t) => ({ ...t, label: dLabel(t.day), short: t.label }));
    return (d.trend_monthly || []).map((t) => ({ ...t, label: `${MON[Number(t.month.slice(5, 7)) - 1]} ${t.month.slice(0, 4)}`, short: t.label }));
  }
  // ფანჯარა: დღე — კალენდარული თვე, კვირა — 13 კვირა (კვარტალი), თვე — კალენდარული წელი; 0 = ბოლო ფანჯარა
  function decWindow(all, by) {
    const groups = [];
    if (by === 'week') { for (let e = all.length; e > 0; e -= 13) groups.unshift(all.slice(Math.max(0, e - 13), e)); }
    else {
      const key = (r) => (by === 'day' ? r.day.slice(0, 7) : r.month.slice(0, 4));
      all.forEach((r) => { const g = groups[groups.length - 1]; if (g && key(g[0]) === key(r)) g.push(r); else groups.push([r]); });
    }
    const off = Math.min(Math.max(0, ui.decOff || 0), Math.max(0, groups.length - 1));
    const rows = groups[groups.length - 1 - off] || [];
    let label = '';
    if (rows.length) {
      if (by === 'day') label = `${MON[Number(rows[0].day.slice(5, 7)) - 1]} ${rows[0].day.slice(0, 4)}`;
      else if (by === 'month') label = rows[0].month.slice(0, 4);
      else label = `${dLabel(rows[0].week_start)} – ${dLabel(rows[rows.length - 1].week_end)}`;
    }
    navSet('dec-nav', label, off < groups.length - 1, off > 0, off === 0);
    return rows;
  }
  function drawDec(d) {
    const pane = root.querySelector('.ins-pane[data-pane="dec"]'); if (!pane) return;
    const by = ui.decBy || 'week', rows = decWindow(decSeries(d, by), by).filter((r) => r.checked || r.positive || r.negative || r.recommendation);
    const ck = sum(rows, 'checked'), ps = sum(rows, 'positive'), rc = sum(rows, 'recommendation'), ng = sum(rows, 'negative');
    const undated = d.decisions_undated || {};
    kpi($('dec-kpis'), [['შემოწმებული', fmt(ck), rows.length ? `${rows[0].label.split(' – ')[0]} – ${rows[rows.length - 1].label.split(' – ').pop()}` : '', 'blue'],
      ['დადებითი', fmt(ps), pc(pct(ps, ck)), 'pos'], ['რეკომენდაცია', fmt(rc), pc(pct(rc, ck)), 'rec'], ['უარყოფითი', fmt(ng), pc(pct(ng, ck)), 'neg'],
      ...(undated.checked ? [['ისტორიული თარიღის გარეშე', fmt(undated.checked),
        `დადებითი ${fmt(undated.positive)} · რეკომენდაცია ${fmt(undated.recommendation)} · უარყოფითი ${fmt(undated.negative)}`]] : [])]);
    const tb = $('dec-table');
    if (tb && visible(tb.parentElement.parentElement || tb)) {
      if (!rows.length) tb.innerHTML = '<p class="empty">არჩეულ ჭრილში შემოწმებული ოქმი არ არის.</p>';
      else {
        const bar = (r) => { const t = r.checked || 1; return `<span class="ins-dist" title="დადებითი ${pc(pct(r.positive, t))} · რეკომენდაცია ${pc(pct(r.recommendation, t))} · უარყოფითი ${pc(pct(r.negative, t))}"><i style="--w:${100 * r.positive / t}%;background:var(--pos)"></i><i style="--w:${100 * r.recommendation / t}%;background:var(--major)"></i><i style="--w:${100 * r.negative / t}%;background:var(--neg)"></i></span>`; };
        const c = (n, t) => `<td class="num">${fmt(n)} <span class="muted small">${pc(pct(n, t))}</span></td>`;
        tb.innerHTML = `<table class="data compact ins-dec"><thead><tr><th>${by === 'day' ? 'დღე' : by === 'week' ? 'კვირა' : 'თვე'}</th><th class="num">შემოწმებული</th><th>განაწილება</th><th class="num">დადებითი</th><th class="num">რეკომენდაცია</th><th class="num">უარყოფითი</th></tr></thead><tbody>` +
          rows.slice().reverse().map((r) => `<tr><th scope="row" class="nowrap">${esc(r.label)}</th><td class="num"><b>${fmt(r.checked)}</b></td><td>${bar(r)}</td>${c(r.positive, r.checked)}${c(r.recommendation, r.checked)}${c(r.negative, r.checked)}</tr>`).join('') +
          `</tbody><tfoot><tr class="r-tot"><th scope="row">სულ</th><td class="num"><b>${fmt(ck)}</b></td><td>${bar({ checked: ck, positive: ps, recommendation: rc, negative: ng })}</td>${c(ps, ck)}${c(rc, ck)}${c(ng, ck)}</tr></tfoot></table>`;
      }
    }
    const el = $('ch-dec');
    if (!el || !visible(el)) return;
    if (!rows.length) { empty(el, 'არჩეულ ჭრილში შემოწმებული ოქმი არ არის.'); return; }
    if (el.querySelector('.ins-empty')) el.innerHTML = '';
    el.style.height = '300px';
    const c = chart(el); c.resize();
    const many = rows.length > 36;
    c.setOption({
      animationDuration: 250, textStyle: { fontFamily: FONT }, color: [C.pos, C.rec, C.neg],
      legend: { top: 0, left: 0, icon: 'roundRect', itemWidth: 10, itemHeight: 10, textStyle: { color: C.muted, fontSize: 12 } },
      grid: { left: 8, right: 12, top: 32, bottom: many ? 44 : 8, containLabel: true },
      tooltip: Object.assign({}, tip, { formatter: (ps2) => { const r = rows[ps2[0].dataIndex]; return `<b>${esc(r.label)}</b><br>შემოწმებული: <b>${fmt(r.checked)}</b><br>` + ps2.map((p) => `${p.marker}${p.seriesName}: <b>${fmt(p.value)}</b> (${pc(pct(p.value, r.checked))})`).join('<br>'); } }),
      xAxis: { type: 'category', data: rows.map((r) => r.short || r.label), axisTick: { show: false }, axisLine: { lineStyle: { color: C.axis } }, axisLabel: { color: C.muted, fontSize: 11 } },
      yAxis: { type: 'value', minInterval: 1, axisLabel: { color: C.muted }, splitLine: { lineStyle: { color: C.grid } } },
      dataZoom: many ? [{ type: 'slider', height: 18, bottom: 6, startValue: rows.length - 30, endValue: rows.length - 1, brushSelect: false }, { type: 'inside' }] : [],
      series: [['დადებითი', 'positive'], ['რეკომენდაცია', 'recommendation'], ['უარყოფითი', 'negative']].map(([n, k]) => ({ name: n, type: 'bar', stack: 'a', barMaxWidth: 26, data: rows.map((r) => r[k] || 0) })),
    }, true);
  }

  // მონაცემი / შეცდომა / 503-ის ავტომატური ცდა — stats-chk-load.js (CL); აქ — მხოლოდ არჩეული პერიოდი
  const SA = window.QCP_CHK_LOADER && window.QCP_STATS_CORE ? window.QCP_CHK_LOADER.sectionApi(window.QCP_STATS_CORE) : null;
  const CL = SA && window.QCP_CHK_LOADER.create({
    get: (path, r, fresh, cur) => { const q = SA.params(); q.set('date_from', r[0]); q.set('date_to', r[1]); return SA.get(path, q, fresh, cur).then((x) => x.data); },
    changed: () => draw(),
  });
  const CHK = { def: true, unit: 'week', off: 0, from: '', to: '', gen: null,
    get data() { return CL ? CL.state.data : null; }, get err() { return CL ? CL.state.err : ''; } };
  // snapshot-ის თაობა: გეგმური რეჟიმი — ბოლო წარმატებული განახლება; ძველი რეჟიმი — გამოთვლის დრო
  const chkGen = (d) => (d && (d.last_successful_refresh_at || d.computed_at)) || null;
  const isoD = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  function chkRange() {
    if (CHK.def) return null;
    if (CHK.unit === 'range') return CHK.from && CHK.to ? [CHK.from <= CHK.to ? CHK.from : CHK.to, CHK.from <= CHK.to ? CHK.to : CHK.from] : null;
    const t = new Date(); t.setHours(12, 0, 0, 0);
    if (CHK.unit === 'month') { const a = new Date(t.getFullYear(), t.getMonth() - CHK.off, 1, 12); return [isoD(a), isoD(new Date(a.getFullYear(), a.getMonth() + 1, 0, 12))]; }
    const mon = new Date(t); mon.setDate(t.getDate() - ((t.getDay() + 6) % 7) - 7 * CHK.off);
    const sun = new Date(mon); sun.setDate(mon.getDate() + 6);
    return [isoD(mon), isoD(sun)];
  }
  function chkLoad(fresh) {                                       // fresh — ახალი snapshot: ძველი რჩება ეკრანზე, ქეში არ გამოიყენება
    const r = chkRange();
    if (CHK.def || !r || !CL) { CHK.def = true; if (CL) CL.reset(); draw(); return; }
    CL.load(r, fresh);                                            // ძველი პერიოდის ცდა უქმდება (stats-chk-load.js)
    if (!fresh) draw();                                           // „იტვირთება…“
  }
  function chkNavPaint(ca) {
    const nav = $('chk-nav'); if (!nav) return;
    const unit = $('chk-unit'); if (unit) unit.value = CHK.unit;
    const rg = nav.querySelector('.pn-range'); if (rg) rg.hidden = CHK.unit !== 'range';
    const p = ca && ca.period, r = chkRange();
    const a = p ? p.date_from : r && r[0], b = p ? p.date_to : r && r[1];
    nav.querySelector('.pn-label').innerHTML = a && b ? `${esc(dLabel(a))} – ${esc(dLabel(b))}${CHK.def ? ' <small>(ნაგულისხმევი)</small>' : ''}` : '';
    nav.querySelector('[data-pn=prev]').disabled = CHK.unit === 'range';
    nav.querySelector('[data-pn=next]').disabled = CHK.def || CHK.unit === 'range' || CHK.off <= 0;
    nav.querySelector('[data-pn=cur]').disabled = CHK.def;
  }

  // ── 3. შემოწმებული პასუხები: შეჯამება + დიაგრამა; კვირეული ცხრილი (დღიური — stats.js #chk-table) ─────
  function drawChk(d) {
    if (!d.checked_answers) return;                     // როლს სექცია არ აქვს
    const ca = CHK.def ? d.checked_answers : CHK.data;
    chkNavPaint(ca);
    if (!ca) {                                          // სექციის პერიოდი იტვირთება / ვერ ჩაიტვირთა
      const msg = `<p class="empty">${esc(CHK.err || 'იტვირთება…')}</p>`;
      kpi($('chk-kpis'), []); ['chk-table', 'chk-weekly'].forEach((id) => { const b = $(id); if (b) b.innerHTML = msg; });
      const el = $('ch-chk'); if (el) empty(el, CHK.err || 'იტვირთება…');
      return;
    }
    const per = (ca.period && ca.period.rows) || [], weeks = ca.weeks || [];
    const tot = sum(per, 'total'), top = per.slice().sort((a, b) => (b.total || 0) - (a.total || 0))[0];
    kpi($('chk-kpis'), [['გადამოწმებული პასუხი', fmt(tot), ca.period ? `${esc(dLabel(ca.period.date_from || ''))} – ${esc(dLabel(ca.period.date_to || ''))}`.replace(/undefined/g, '') : '', 'blue'],
      ['უნიკალური ოქმები', fmt(ca.period?.unique_items), ''],
      ['სპეციალისტი', fmt(per.filter((r) => r.total).length), 'პერიოდში აქტიური'], ['კვირა', fmt(weeks.length), ''], top && top.total ? ['ყველაზე მეტი', fmt(top.total), esc(top.label)] : null].filter(Boolean));
    // დღიური: სექციის მთელი პერიოდი — სპეციალისტი × სამუშაო დღე (სითბური უჯრები), კვირის საზღვარი — ხაზით; ბოლოს პერიოდის ჯამი
    const box = $('chk-table');
    if (box) {
      const cols = [], val = new Map();
      weeks.forEach((w) => (w.columns || []).forEach((c, k) => {
        if (!c.in_range) return;
        cols.push({ key: c.key, label: c.label, wk: k === 0 || !cols.length || cols[cols.length - 1].week !== w.key, week: w.key });
        (w.rows || []).forEach((r) => { const v = (r.values || [])[k]; if (v) val.set(`${r.operator_id}|${c.key}`, v); });
      }));
      const rows = per.filter((r) => r.total).slice().sort((a, b) => (b.total || 0) - (a.total || 0));
      const get = (r, c) => val.get(`${r.operator_id}|${c.key}`) || 0;
      const long = cols.length > 31;                          // გრძელ პერიოდში — მხოლოდ დღეები ≥1 პასუხით
      if (long) { const act = cols.filter((c) => rows.some((r) => get(r, c))); cols.length = 0; act.forEach((c, k) => cols.push(Object.assign(c, { wk: k === 0 || act[k - 1].week !== c.week }))); }
      const WD = ['კვ', 'ორ', 'სა', 'ოთ', 'ხუ', 'პა', 'შა'];
      const head = (c) => (/^\d{4}-\d{2}-\d{2}$/.test(c.key) ? [WD[new Date(c.key + 'T12:00:00').getDay()], `${c.key.slice(8, 10)}.${c.key.slice(5, 7)}${long ? '.' + c.key.slice(2, 4) : ''}`] : String(c.label).split(' '));
      const max = Math.max(0, ...rows.map((r) => Math.max(0, ...cols.map((c) => get(r, c)))));
      const maxT = Math.max(0, ...rows.map((r) => r.total || 0));
      const ws = (c) => (c.wk ? ' wk-start' : '');
      box.innerHTML = !rows.length || !cols.length ? '<p class="empty">არჩეულ პერიოდში შემოწმებული პასუხი არ არის.</p>' :
        `<table class="data compact rep hm-t"><thead><tr><th>სპეციალისტი</th>${cols.map((c) => { const [wd, dd] = head(c); return `<th class="num${ws(c)}">${esc(wd)}<small>${esc(dd || '')}</small></th>`; }).join('')}<th class="num">პერიოდის ჯამი</th></tr></thead><tbody>` +
        rows.map((r) => `<tr><th scope="row">${esc(r.label)}</th>${cols.map((c) => hm(get(r, c), max).replace('<td class="num hm', `<td class="num${ws(c)} hm`)).join('')}${tbar(r.total, maxT)}</tr>`).join('') +
        `</tbody><tfoot><tr class="r-tot"><th scope="row">სულ</th>${cols.map((c) => `<td class="num${ws(c)}">${fmt(rows.reduce((t, r) => t + get(r, c), 0))}</td>`).join('')}<td class="num r-sum"><b>${fmt(tot)}</b></td></tr></tfoot></table>` +
        `<p class="hint rep-note">სვეტი — სამუშაო დღე (ორშ.–პარ.)${long ? ', მხოლოდ დღეები ≥1 პასუხით' : ''}, ხაზი — ახალი კვირა; ფერის სიმკვრივე — რაოდენობა ცხრილის მაქსიმუმთან შედარებით.</p>`;
      box.scrollLeft = box.scrollWidth;                       // უახლესი დღეები — ხილვად არეში
    }
    // კვირეული: სპეციალისტი × კვირა (სითბური უჯრები) + პერიოდის ჯამი
    const wk = $('chk-weekly');
    if (wk) {
      const ws = weeks.slice();
      const val = (w, id) => { const r = (w.rows || []).find((x) => x.operator_id === id); return r ? (r.total || 0) : 0; };
      const pr = per.slice().sort((a, b) => (b.total || 0) - (a.total || 0));
      const max = Math.max(0, ...ws.map((w) => Math.max(0, ...(w.rows || []).map((r) => r.total || 0))));
      const maxT = Math.max(0, ...pr.map((r) => r.total || 0));
      wk.innerHTML = !per.length ? '<p class="empty">არჩეულ პერიოდში შემოწმებული პასუხი არ არის.</p>' :
        `<table class="data compact rep hm-t"><thead><tr><th>სპეციალისტი</th>${ws.map((w) => `<th class="num nowrap">${esc(w.label)}</th>`).join('')}<th class="num">პერიოდის ჯამი</th></tr></thead><tbody>` +
        pr.map((r) => `<tr><th scope="row">${esc(r.label)}</th>${ws.map((w) => hm(val(w, r.operator_id), max)).join('')}${tbar(r.total, maxT)}</tr>`).join('') +
        `</tbody><tfoot><tr class="r-tot"><th scope="row">სულ</th>${ws.map((w) => `<td class="num">${fmt(sum(w.rows || [], 'total'))}</td>`).join('')}<td class="num r-sum"><b>${fmt(tot)}</b></td></tr></tfoot></table>`;
      wk.scrollLeft = wk.scrollWidth;                         // უახლესი კვირები — ხილვად არეში
    }
    const el = $('ch-chk');
    if (el && visible(el)) { const r = per.slice().sort((a, b) => (b.total || 0) - (a.total || 0)); hbars(el, r.map((x) => x.label), [{ name: 'გადამოწმებული პასუხი', color: C.blue, data: r.map((x) => x.total || 0) }]); }
  }

  // ── 4. შეზღუდული: ოპერატორის შეცდომები · ცრუ „შესწორდა“ ─────────────────────
  function drawRestricted(d) {
    const r = d.restricted || {};
    if (r.qc_errors) {
      const rows = r.qc_errors;
      kpi($('err-kpis'), [['შეცდომა სულ', fmt(sum(rows, 'errors_total')), '', 'neg'], ['შეცდომიანი ოქმი', fmt(sum(rows, 'error_items')), ''], ['ველი მართალია', fmt(sum(rows, 'qc_errors')), ''],
        ['შეფასებული', fmt(sum(rows, 'reviewed')), ''], ['შემოწმებული', fmt(sum(rows, 'checked')), '', 'blue']]);
      const el = $('ch-err');
      if (el && visible(el)) { const s = rows.slice().sort((a, b) => (b.error_rate || 0) - (a.error_rate || 0)); hbars(el, s.map((x) => x.name), [{ name: 'შეცდომის %', color: C.neg, data: s.map((x) => x.error_rate ?? 0) }], { pct: true }); }
    }
    if (r.false_fix_by_manager) {
      const rows = r.false_fix_by_manager;
      kpi($('ff-kpis'), [['ცრუ „შესწორდა“', fmt(sum(rows, 'false_fix')), '', 'neg'], ['დაბრუნებული შემთხვევა', fmt(sum(rows, 'returned_items')), ''], ['დაბრუნება სულ', fmt(sum(rows, 'returns')), '']]);
      const el = $('ch-ff');
      if (el && visible(el)) { const s = rows.slice().sort((a, b) => (b.false_fix || 0) - (a.false_fix || 0)); hbars(el, s.map((x) => x.name), [{ name: 'ცრუ „შესწორდა“', color: C.neg, data: s.map((x) => x.false_fix || 0) }, { name: 'დაბრუნება სულ', color: C.blue, data: s.map((x) => x.returns || 0) }]); }
    }
  }

  // ── ჩანართები / ხედები (მდგომარეობა ინახება) ─────────────────────────────────
  let last = null;
  function draw() { if (!last) return; try { drawOps(last); } catch (e) { /* */ } try { drawDec(last); } catch (e) { /* */ } try { drawChk(last); } catch (e) { /* */ } try { drawRestricted(last); } catch (e) { /* */ } }
  function press(seg, v) { seg.querySelectorAll('[data-v],[data-pane]').forEach((b) => { const on = (b.dataset.v || b.dataset.pane) === v; b.setAttribute('aria-pressed', String(on)); if (b.getAttribute('role') === 'tab') b.setAttribute('aria-selected', String(on)); }); }
  function tabs(segId, sec, key) {
    const seg = $(segId); if (!seg) return;
    const ids = Array.from(seg.querySelectorAll('[data-pane]')).map((b) => b.dataset.pane);
    const set = (v) => { if (!ids.includes(v)) v = ids[0]; press(seg, v); sec.querySelectorAll(':scope > .ins-pane').forEach((p) => { p.hidden = p.dataset.pane !== v; }); };
    set(ui[key] || ids[0]);
    seg.addEventListener('click', (e) => { const b = e.target.closest('[data-pane]'); if (!b) return; ui[key] = b.dataset.pane; save(); set(b.dataset.pane); draw(); });
  }
  function views(seg, host, key, def) {
    if (!seg || !host) return;
    const set = (v) => { press(seg, v); host.dataset.view = v; };
    set(ui[key] || def);
    seg.addEventListener('click', (e) => { const b = e.target.closest('[data-v]'); if (!b) return; ui[key] = b.dataset.v; save(); set(b.dataset.v); draw(); });
  }
  const opsSec = $('ops-sec'), rsSec = $('restricted-sec'), chk = $('chk-ans');
  if (opsSec) {
    tabs('ops-tabs', opsSec, 'opsTab');
    views($('opv-view'), opsSec.querySelector('.ins-pane[data-pane="ops"]'), 'opsView', 'chart');
    views($('dec-view'), opsSec.querySelector('.ins-pane[data-pane="dec"]'), 'decView', 'chart');
    const by = $('dec-by'); if (by) { press(by, ui.decBy || 'week'); by.addEventListener('click', (e) => { const b = e.target.closest('[data-v]'); if (!b) return; ui.decBy = b.dataset.v; ui.decOff = 0; save(); press(by, b.dataset.v); draw(); }); }
    const mt = $('opv-metric'); if (mt) { if (ui.opsMetric && OPM[ui.opsMetric] || ['dist', 'mix'].includes(ui.opsMetric)) mt.value = ui.opsMetric; mt.addEventListener('change', () => { ui.opsMetric = mt.value; save(); draw(); }); }
  }
  if (chk) views($('chk-view'), chk, 'chkView', 'sum');
  // შემოწმებული პასუხები — სექციის პერიოდი (კვირა / თვე / დიაპაზონი). def — ზედა ფილტრის პერიოდი /api/stats-ის პასუხიდან;
  // სხვა პერიოდი — მხოლოდ /api/stats/checked-answers (გამოქვეყნებულ snapshot-ზე; მთლიანი სტატისტიკა თავიდან არ ითვლება)
  const chkNav = $('chk-nav');
  if (chkNav) {
    chkNav.addEventListener('click', (e) => {
      const b = e.target.closest('[data-pn]'); if (!b || b.disabled) return;
      const a = b.dataset.pn;
      if (a === 'cur') { CHK.def = true; CHK.off = 0; }
      else if (a === 'apply') { CHK.from = $('chk-from').value; CHK.to = $('chk-to').value; if (!CHK.from || !CHK.to) return; CHK.def = false; }
      else { CHK.off = CHK.def ? (a === 'prev' ? 1 : 0) : Math.max(0, CHK.off + (a === 'prev' ? 1 : -1)); CHK.def = false; }
      chkLoad();
    });
    const unit = $('chk-unit');
    if (unit) unit.addEventListener('change', () => {
      CHK.unit = unit.value; CHK.off = 0;
      if (CHK.unit === 'range') {                                // დიაპაზონი — მიმდინარე ჩვენებიდან; „ჩვენება“-ზე იტვირთება
        const ca = CHK.def ? last && last.checked_answers : CHK.data;
        if (ca && ca.period) { $('chk-from').value = ca.period.date_from; $('chk-to').value = ca.period.date_to; }
        chkNavPaint(ca); return;
      }
      CHK.def = false; chkLoad();
    });
  }
  window.addEventListener('qcp:filters', () => { CHK.def = true; CHK.off = 0; if (CL) CL.reset(); });
  navOn('dec-nav', (a) => { ui.decOff = a === 'prev' ? (ui.decOff || 0) + 1 : a === 'next' ? Math.max(0, (ui.decOff || 0) - 1) : 0; save(); draw(); });
  if (rsSec) {
    tabs('rs-tabs', rsSec, 'rsTab');
    rsSec.querySelectorAll('[data-view-for]').forEach((s) => views(s, s.closest('.ins-pane'), `rs-${s.dataset.viewFor}`, 'chart'));
  }
  function onStats(d) {                                           // ახალი snapshot → არჩეული პერიოდიც (იგივე პერიოდით) თავიდან
    const g = chkGen(d), prev = CHK.gen;
    if (SA) SA.noteGen(g);                                        // ახალი ვერსია — ძველი ვერსიის ქეში აღარ გამოიყენება
    last = d; CHK.gen = g; draw();
    if (prev && g && g !== prev && !CHK.def) chkLoad(true);
  }
  window.addEventListener('qcp:stats', (e) => onStats(e.detail));
  if (window.QCP_STATS_LAST) onStats(window.QCP_STATS_LAST);   // ქეშიდან ჩატვირთვა ამ სკრიპტამდე დასრულდა
  let t = null;
  window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(draw, 120); });
  document.addEventListener('qcp:theme', () => { colors(); draw(); });
})();
