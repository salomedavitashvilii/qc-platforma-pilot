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
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(ui)); } catch (e) { /* private mode */ } };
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
      grid: { left: 12, right: 56, top: series.length > 1 ? 30 : 8, bottom: 6, containLabel: true },
      tooltip: Object.assign({}, tip, { valueFormatter: o.pct ? (v) => pc(v) : (v) => fmt(v) }),
      xAxis: { type: 'value', max: o.max, axisLabel: { color: C.muted, formatter: o.pct ? '{value}%' : '{value}' }, splitLine: { lineStyle: { color: C.grid } } },
      yAxis: { type: 'category', inverse: true, data: names, axisTick: { show: false }, axisLine: { lineStyle: { color: C.axis } }, axisLabel: { color: C.ink, fontSize: 12, margin: 10, formatter: short } },
      series: series.map((s) => ({ name: s.name, type: 'bar', stack: o.stack ? 'a' : undefined, barMaxWidth: 18, data: s.data,
        itemStyle: { borderRadius: o.stack ? 0 : [0, 4, 4, 0] },
        label: { show: !o.stack || o.pct, position: o.stack ? 'inside' : 'right', color: o.stack ? '#fff' : C.muted, fontSize: 11,
          formatter: (p) => (o.stack ? (p.value >= 8 ? pc(p.value) : '') : (o.pct ? pc(p.value) : fmt(p.value))) } })),
    }, true);
  }

  // ── 1. QC ოპერატორები ───────────────────────────────────────────
  const OPM = {
    passed: ['გავლილი ოქმები', 'blue'], checked: ['შემოწმებული (სტატუსით)', 'blue'], positive: ['დადებითი', 'pos'], negative: ['უარყოფითი', 'neg'],
    recommendation: ['რეკომენდაცია', 'rec'], defect_rate: ['უარყოფითი გადაწყვეტილებების %', 'neg'], pending: ['გასავლელი', 'blue'], daily_avg: ['აქტიური დღის საშუალო', 'blue'],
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
    hbars(el, rows.map((r) => r.name), [{ name: lbl, color: C[col], data: rows.map((r) => r[m] ?? 0) }], { pct: m === 'defect_rate' });
  }

  // ── 2. გადაწყვეტილებების განაწილება ───────────────────────────────────
  const MON = ['იან', 'თებ', 'მარ', 'აპრ', 'მაი', 'ივნ', 'ივლ', 'აგვ', 'სექ', 'ოქტ', 'ნოე', 'დეკ'];
  const dLabel = (iso) => `${Number(iso.slice(8, 10))} ${MON[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`;
  function decSeries(d, by) {
    if (by === 'week') return (d.trend || []).map((t) => ({ ...t, label: `${dLabel(t.week_start)} – ${dLabel(t.week_end)}`, short: t.label }));
    if (by === 'day') return (d.trend_daily || []).map((t) => ({ ...t, label: dLabel(t.day), short: t.label }));
    return (d.trend_monthly || []).map((t) => ({ ...t, label: `${MON[Number(t.month.slice(5, 7)) - 1]} ${t.month.slice(0, 4)}`, short: t.label }));
  }
  function drawDec(d) {
    const pane = root.querySelector('.ins-pane[data-pane="dec"]'); if (!pane) return;
    const by = ui.decBy || 'week', rows = decSeries(d, by).filter((r) => r.checked || r.positive || r.negative || r.recommendation);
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

  // ── 3. შემოწმებული პასუხები: შეჯამება + დიაგრამა; კვირეული ცხრილი (დღიური — stats.js #chk-table) ─────
  function drawChk(d) {
    const ca = d.checked_answers; if (!ca) return;
    const per = (ca.period && ca.period.rows) || [], weeks = ca.weeks || [];
    const tot = sum(per, 'total'), top = per.slice().sort((a, b) => (b.total || 0) - (a.total || 0))[0];
    kpi($('chk-kpis'), [['გადამოწმებული პასუხი', fmt(tot), ca.period ? `${esc(dLabel(ca.period.date_from || ''))} – ${esc(dLabel(ca.period.date_to || ''))}`.replace(/undefined/g, '') : '', 'blue'],
      ['უნიკალური ოქმები', fmt(ca.period?.unique_items), ''],
      ['სპეციალისტი', fmt(per.filter((r) => r.total).length), 'პერიოდში აქტიური'], ['კვირა', fmt(weeks.length), ''], top && top.total ? ['ყველაზე მეტი', fmt(top.total), esc(top.label)] : null].filter(Boolean));
    const wk = $('chk-weekly');
    if (wk && visible(wk)) {
      const ws = weeks.slice();
      const val = (w, id) => { const r = (w.rows || []).find((x) => x.operator_id === id); return r ? (r.total || 0) : 0; };
      wk.innerHTML = !per.length ? '<p class="empty">არჩეულ პერიოდში შემოწმებული პასუხი არ არის.</p>' :
        `<table class="data compact ins-dec"><thead><tr><th>სპეციალისტი</th>${ws.map((w) => `<th class="num nowrap">${esc(w.label)}</th>`).join('')}<th class="num">პერიოდის ჯამი</th></tr></thead><tbody>` +
        per.map((r) => `<tr><th scope="row">${esc(r.label)}</th>${ws.map((w) => `<td class="num">${fmt(val(w, r.operator_id))}</td>`).join('')}<td class="num"><b>${fmt(r.total || 0)}</b></td></tr>`).join('') +
        `</tbody><tfoot><tr class="r-tot"><th scope="row">სულ</th>${ws.map((w) => `<td class="num">${fmt(sum(w.rows || [], 'total'))}</td>`).join('')}<td class="num"><b>${fmt(tot)}</b></td></tr></tfoot></table>`;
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
    const by = $('dec-by'); if (by) { press(by, ui.decBy || 'week'); by.addEventListener('click', (e) => { const b = e.target.closest('[data-v]'); if (!b) return; ui.decBy = b.dataset.v; save(); press(by, b.dataset.v); draw(); }); }
    const mt = $('opv-metric'); if (mt) { if (ui.opsMetric && OPM[ui.opsMetric] || ['dist', 'mix'].includes(ui.opsMetric)) mt.value = ui.opsMetric; mt.addEventListener('change', () => { ui.opsMetric = mt.value; save(); draw(); }); }
  }
  if (chk) views($('chk-view'), chk, 'chkView', 'sum');
  if (rsSec) {
    tabs('rs-tabs', rsSec, 'rsTab');
    rsSec.querySelectorAll('[data-view-for]').forEach((s) => views(s, s.closest('.ins-pane'), `rs-${s.dataset.viewFor}`, 'chart'));
  }
  window.addEventListener('qcp:stats', (e) => { last = e.detail; draw(); });
  if (window.QCP_STATS_LAST) { last = window.QCP_STATS_LAST; draw(); }   // ქეშიდან ჩატვირთვა ამ სკრიპტამდე დასრულდა
  let t = null;
  window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(draw, 120); });
  document.addEventListener('qcp:theme', () => { colors(); draw(); });
})();
