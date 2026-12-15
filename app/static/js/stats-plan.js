/* გეგმის კორექტირება — UI (2026-12-10). მონაცემი და უფლება მხოლოდ სერვერიდან (data-api, ნაგულისხმევი /api/stats/plan):
   GET → { can_edit, standard_per_day?, reasons[{code,label,default_pct}], operators[{id,name,active}], entries[…] }
   POST /preview → { version, conflicts }; POST → state + {group, created, replaced, skipped};
   POST /revoke {group, active_ids} → state.
   გეგმის ვერშესრულება (2026-12-11): GET {API}/shortfalls → {available, pending, rows[{id, operator_id, name, day, checked, norm,
   remaining, pct, status, review}], through, backfilled}. „კორექტირება“ / „შესწორება“ — კომპაქტური ფანჯარა (#sf-dlg,
   2026-12-11), body.shortfall = შემთხვევის id (ოპერატორი და დღე ფიქსირებულია); „კორექტირება არ ეკუთვნის“ — reason no_adjust
   (სერვერზე ვალდებულება 100%). <dialog>-ის გარეშე (ძველი ბრაუზერი) — ქვემოთ არსებული ფორმა (openCase). */
(function () {
  'use strict';
  const root = document.getElementById('plan-root');
  if (!root) return;
  const API = root.dataset.api || '/api/stats/plan';
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const dmy = (s) => (s ? `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)}` : '');
  const when = (s) => (s ? `${s.slice(8, 10)}.${s.slice(5, 7)}.${s.slice(0, 4)} ${s.slice(11, 16)}` : '');
  const today = root.dataset.today || new Date().toISOString().slice(0, 10);
  let st = null, EDIT = false, editing = null, pctTouched = false, pendingPreview = null, CASE = null;
  const NO_ADJ = 'no_adjust';
  const DEF_REASON = 'duty';                          // „განსახილველი“ შემთხვევის ახალი კორექტირება — „სამსახურეობრივი დავალება“ (სალომე, 2026-12-15)
  const SF ={ rows: null, view: 'pending' };
  const fmt1 = (v) => (v == null ? '—' : String(Math.round(v * 10) / 10));
  const sel = new Set();

  async function api(path, body) {
    // GET — დროის ლიმიტით (timeout → შეცდომა სტატუსის გარეშე = დროებითი); POST-ს ლიმიტი არ აქვს და არასოდეს მეორდება
    const signal = !body && typeof AbortSignal !== 'undefined' && AbortSignal.timeout ? AbortSignal.timeout(RETRY.timeout) : undefined;
    const r = await fetch(path, { method: body ? 'POST' : 'GET', credentials: 'same-origin', signal,
      headers: Object.assign({ Accept: 'application/json' }, body ? { 'Content-Type': 'application/json' } : {}), body: body ? JSON.stringify(body) : undefined });
    let j = null; try { j = await r.json(); } catch (e) { /* ცარიელი */ }
    if (!r.ok) {
      const err = new Error((j && (j.error || j.detail)) || `შეცდომა (${r.status})`); err.status = r.status;
      err.retryAfter = r.headers && r.headers.get ? r.headers.get('Retry-After') : null;
      throw err;
    }
    return j;
  }
  // ── განახლების აღდგენა (Codex QA, Recovery Failure) ─────────────────────────────────────────────────────────────
  // სამი კომპონენტი — ისტორია (GET API), სია (GET …/shortfalls), ბეჯი (GET …/shortfalls/count) — თითოეულს თავისი
  // მდგომარეობა აქვს: ok (აქტუალურია) / err (ბოლო ცდა ჩავარდა) / tries / out (ცდები ამოიწურა). წარმატებული ჩაწერის შემდეგ
  // სამივე „განუახლებელია“ (need), სანამ აქტუალური პასუხი არ მოვა. მეორდება მხოლოდ ჩავარდნილი GET და მხოლოდ დროებითი
  // შეცდომისას (500/502/503/504, timeout, ქსელი): მაქსიმუმ RETRY.max ცდა, დაყოვნება 1 → 2 → 4 წმ (Retry-After — თუ მეტია,
  // RETRY.cap-მდე). თითო კომპონენტზე ერთდროულად ერთი ჯაჭვი: ახალი need ძველს აუქმებს (seq) — რამდენიმე ჩაწერა retry-ებს არ
  // ამრავლებს. მოძველებული ცდის პასუხს generation ბლოკავს (stGen / bGen / sfSeq). ამოწურვისას — ბოლო მონაცემი რჩება,
  // #p-sync აჩვენებს ხარვეზს და „ხელახლა განახლება“ ღილაკს. POST / Save / replace არასოდეს მეორდება.
  const RETRY = { max: 4, base: 1000, cap: 30000, timeout: 15000 };
  const SYNC = { hist: { name: 'ისტორია' }, list: { name: 'შემთხვევების სია' }, badge: { name: 'მრიცხველი' } };
  Object.values(SYNC).forEach((p) => Object.assign(p, { ok: true, err: null, tries: 0, out: false, seq: 0, timer: null, from: 0 }));
  let bGen = 0, bDone = 0;                            // ბეჯის generation: სია და მრიცხველი ერთ რიგში
  const transient = (e) => !e.status || [500, 502, 503, 504].includes(e.status);
  function backoff(p, e) {                            // შემდეგი ცდის დაყოვნება (მწ) ან -1 — აღარ მეორდება
    if (!transient(e) || p.tries >= RETRY.max) return -1;
    let ra = 0;
    const v = e.retryAfter;
    if (v) ra = /^\d+$/.test(v.trim()) ? +v * 1000 : Math.max(0, Date.parse(v) - Date.now()) || 0;
    return Math.min(RETRY.cap, Math.max(ra, RETRY.base * 2 ** (p.tries - 1)));
  }
  function syncOk(key) {                              // აქტუალურია: მიმდინარე ჯაჭვი და მისი ტაიმერი უქმდება
    const p = SYNC[key];
    if (key !== 'list') { p.seq += 1; clearTimeout(p.timer); p.timer = null; }
    Object.assign(p, { ok: true, err: null, tries: 0, out: false });
    syncShow();
  }
  function syncFail(key, e) {                         // აბრუნებს დაყოვნებას ან -1-ს (ამოიწურა / არადროებითი)
    const p = SYNC[key];
    p.ok = false; p.err = e;
    const d = backoff(p, e);
    p.out = d < 0;
    syncShow();
    return d;
  }
  const FETCH = {
    async hist(my) {
      const g = ++stGen;
      const d = await api(API);
      if (my !== SYNC.hist.seq) return;               // New refresh started while this history request was in flight.
      if (!d || !d.reasons) throw new Error('ისტორია ვერ წავიკითხე');   // ცარიელი / არასწორი პასუხი — დროებითი
      putState(d, g);
    },
    async badge() {
      const bg = ++bGen;
      const c = await api(`${API}/shortfalls/count`);
      if (!c) throw new Error('მრიცხველი ვერ წავიკითხე');
      if (c.available && bg > bDone) { bDone = bg; sfBadge(c.pending); }
    },
  };
  async function attempt(key, my) {
    const p = SYNC[key];
    if (my !== p.seq) return;                         // ჩანაცვლდა — უფრო ახალი ჯაჭვი მუშაობს
    p.tries += 1;
    try {
      await FETCH[key](my);
      if (my === p.seq) syncOk(key);
    } catch (e) {
      if (my !== p.seq) return;
      const d = syncFail(key, e);
      if (d >= 0) p.timer = setTimeout(() => { p.timer = null; attempt(key, my); }, d);
    }
  }
  function need(key) {                                // კომპონენტი უნდა განახლდეს: ახალი ჯაჭვი (ძველი — უქმდება)
    const p = SYNC[key];
    if (key === 'list') {
      Object.assign(p, { ok: false, tries: 0, out: false });
      sfFresh = loadSF(true);                         // სია — თავისი რიგით (sfRun / sfSeq), retry — sfList-ში
      return sfFresh;
    }
    clearTimeout(p.timer); p.timer = null;
    Object.assign(p, { ok: false, tries: 0, out: false, from: bGen });
    return attempt(key, ++p.seq);
  }
  function syncShow() {
    const bad = Object.keys(SYNC).filter((k) => !SYNC[k].ok && SYNC[k].err);
    let n = $('#p-sync');
    if (!n) {
      if (!bad.length) return;
      n = document.createElement('div'); n.id = 'p-sync'; n.className = 'notice warn'; n.setAttribute('role', 'status');
      n.addEventListener('click', (e) => { if (e.target.closest('[data-sync]')) syncRetry(); });
      root.insertBefore(n, root.firstChild);
    }
    n.hidden = !bad.length;
    if (!bad.length) return;
    const names = bad.map((k) => SYNC[k].name).join(', '), out = bad.every((k) => SYNC[k].out);
    n.innerHTML = (out ? `ვერ განახლდა: ${esc(names)} — ნაჩვენებია ბოლო მიღებული მონაცემი.`
      : `განახლება ვერ მოხერხდა (${esc(names)}) — ავტომატურად ვცდილობ ხელახლა.`) +
      ' <button class="btn btn-ghost btn-sm" type="button" data-sync>ხელახლა განახლება</button>';
  }
  function syncRetry() { Object.keys(SYNC).forEach((k) => { if (!SYNC[k].ok) need(k); }); }   // ხელით: მხოლოდ განუახლებელი
  // ── გვერდის მდგომარეობა (ისტორია, მიზეზები): ერთიანი განახლება generation-ით (Codex QA, Stale Response Race) ──
  // ყოველ მოთხოვნას (GET ან ჩაწერის პასუხი) გაგზავნისას ეძლევა gen; მდგომარეობა იწერება მხოლოდ თუ gen > უკვე ჩაწერილი —
  // დაგვიანებული პასუხი უფრო ახალს ვერ გადაწერს. ყოველი წარმატებული ჩაწერის შემდეგ — სერვერის აქტუალური მდგომარეობის
  // ხელახლა მიღება (refreshAll: ისტორია + შემთხვევების სია და ბეჯი), ამიტომ ძველი პასუხის იგნორირება შედეგს არ კარგავს.
  let stGen = 0, stDone = 0;
  function putState(d, g) {
    if (!d || !d.reasons || g <= stDone) return false;
    stDone = g; st = d; render();
    return true;
  }
  async function write(path, body) {                  // ჩაწერა: პასუხი — თავისი gen-ით; შემდეგ აქტუალური მდგომარეობა
    const g = ++stGen;
    const r = await api(path, body);
    putState(r, g);
    refreshAll();
    return r;
  }
  let sfFresh = null;                                // ბოლო ჩაწერის შემდეგ დაწყებული სიის მოთხოვნა
  function refreshAll() { need('hist'); need('badge'); need('list'); }   // ჩაწერის შემდეგ — სამივე სავალდებულოა
  const opName = (id) => ((st.operators || []).find((o) => o.id === id) || { name: `#${id}` }).name;
  const reason = (c) => (c === NO_ADJ ? 'კორექტირება არ ეკუთვნის' : ((st.reasons || []).find((r) => r.code === c) || {}).label || c);
  const obligation = (v) => v == null ? '—' : `${v}%`;
  const msg = (t, err) => { const m = $('#p-msg'); m.textContent = t || ''; m.classList.toggle('pl-err', !!err); };

  // ── ისტორია: ჯგუფი = ერთი შენახვა (ოპერატორ(ებ)ი × პერიოდი) ──────────────────────
  function groups() {
    const g = new Map();
    (st.entries || []).forEach((e) => { const x = g.get(e.group) || { id: e.group, items: [] }; x.items.push(e); g.set(e.group, x); });
    return Array.from(g.values()).map((x) => {
      const act = x.items.filter((i) => !i.revoked_at), days = x.items.map((i) => i.day).sort();
      const rv = x.items.find((i) => i.revoked_at);
      return Object.assign(x, { e0: x.items[0], act, rv, ops: Array.from(new Set(x.items.map((i) => i.operator_id))), from: days[0], to: days[days.length - 1] });
    }).sort((a, b) => (b.e0.created_at || '').localeCompare(a.e0.created_at || '') || b.id - a.id);
  }
  function render() {
    if (st.standard_per_day) { $('#p-std').textContent = st.standard_per_day; $('#p-std-wrap').hidden = false; }
    const all = $('#p-all').checked, q = $('#p-q').value.trim().toLowerCase();
    const gs = groups().filter((g) => (all || g.act.length) && (!q || g.ops.map(opName).concat(reason(g.e0.reason), g.e0.comment || '').join(' ').toLowerCase().includes(q)));
    $('#p-count').textContent = `${gs.length} ჩანაწერი`;
    if (!gs.length) { $('#p-list').innerHTML = `<div class="empty">${q ? 'ძებნით ჩანაწერი ვერ მოიძებნა.' : 'ჩანაწერი ჯერ არ არის.'}</div>`; return; }
    $('#p-list').innerHTML = '<table class="data cards pl-hist"><thead><tr><th>ოპერატორი</th><th>პერიოდი</th><th>მიზეზი</th><th class="num">%</th><th>შენიშვნა</th><th>შეიტანა</th><th><span class="sr-only">მოქმედება</span></th></tr></thead><tbody>' +
      gs.map((g) => {
        const e = g.e0, on = g.act.length > 0, n = g.items.length;
        const days = on ? `${g.act.length} სამ. დღე${g.act.length < n ? ` <span class="muted">(${n}-დან)</span>` : ''}` : '<span class="pl-badge">გაუქმებულია</span>';
        const rvd = g.rv ? `<div class="muted small">გააუქმა ${esc(g.rv.revoked_by || '')} · ${when(g.rv.revoked_at)}${g.rv.revoke_note ? ` — ${esc(g.rv.revoke_note)}` : ''}</div>` : '';
        return `<tr${on ? '' : ' class="pl-off"'}><td data-label="ოპერატორი"><b>${g.ops.map((i) => esc(opName(i))).join(', ')}</b></td>` +
          `<td data-label="პერიოდი"><span class="nowrap">${dmy(g.from)}${g.to !== g.from ? ` – ${dmy(g.to)}` : ''}</span><div class="muted small">${days}</div></td>` +
          `<td data-label="მიზეზი">${esc(reason(e.reason))}</td><td data-label="%" class="num"><b>${obligation(e.pct)}</b></td>` +
          `<td data-label="შენიშვნა">${esc(e.comment || '')}</td>` +
          `<td data-label="შეიტანა" class="small">${esc(e.created_by || '')}<div class="muted">${when(e.created_at)}</div>${rvd}</td>` +
          `<td class="nowrap pl-act">${EDIT && on ? `${e.reason === NO_ADJ ? '' : `<button class="btn btn-ghost btn-sm" type="button" data-edit="${g.id}">რედაქტირება</button>`}<button class="btn btn-ghost btn-sm" type="button" data-rv="${g.id}">გაუქმება</button>` : ''}</td></tr>`;
      }).join('') + '</tbody></table>';
  }

  // ── ოპერატორების ძებნადი მრავალჯერადი არჩევა (chip-ები) ─────────────────────────
  const qIn = () => $('#p-ops-q'), list = () => $('#p-ops-list');
  function chips() {
    $('#p-chips').innerHTML = Array.from(sel).map((id) => `<span class="pl-chip">${esc(opName(id))}${CASE ? '' : `<button type="button" data-rm="${id}" aria-label="მოშორება: ${esc(opName(id))}">×</button>`}</span>`).join('');
  }
  function drawList() {
    const q = qIn().value.trim().toLowerCase();
    const ops = (st.operators || []).filter((o) => !q || o.name.toLowerCase().includes(q));
    list().innerHTML = (ops.length ? '' : '<li class="pl-none">ვერ მოიძებნა</li>') + ops.map((o) =>
      `<li role="option" data-id="${o.id}" aria-selected="${sel.has(o.id)}" tabindex="-1"><span class="pl-box" aria-hidden="true"></span>${esc(o.name)}${o.active ? '' : ' <span class="muted small">(არააქტიური)</span>'}</li>`).join('');
  }
  const openList = (on) => { list().hidden = !on; qIn().setAttribute('aria-expanded', String(on)); if (on) drawList(); };
  function toggleOp(id) { if (sel.has(id)) sel.delete(id); else sel.add(id); chips(); drawList(); }

  // ── ფორმა ───────────────────────────────────────────────────────
  function syncQuick() { const v = Number($('#p-pct').value); document.querySelectorAll('#p-quick [data-q]').forEach((b) => b.setAttribute('aria-pressed', String($('#p-pct').value !== '' && Number(b.dataset.q) === v))); casePreview(); }
  // შემთხვევა ფორმაში: ფაქტი, სტანდარტული გეგმა და — შენახვამდე — კორექტირებული გეგმა / შესრულება (ნორმა × ვალდებულება)
  function casePreview() {
    const box = $('#p-case'); if (!box) return;
    if (!CASE) { box.hidden = true; return; }
    const raw = $('#p-pct').value, pct = raw === '' ? null : Math.max(0, Math.min(100, Number(raw)));
    const plan = pct == null ? null : CASE.norm * pct / 100;
    const done = plan ? 100 * CASE.checked / plan : null;
    box.innerHTML = `<b>${esc(CASE.name)}</b> · ${dmy(CASE.day)} · შემოწმებული <b>${CASE.checked}</b> · სტანდარტული გეგმა <b>${CASE.norm}</b> (${fmt1(CASE.pct)}%)` +
      `<div class="sf-prev">კორექტირებით: გეგმა <b>${plan == null ? '—' : fmt1(plan)}</b> · შესრულება <b class="${done == null ? '' : done >= 100 ? 'pl-ok' : done < 80 ? 'pl-low' : ''}">${done == null ? (plan === 0 ? '— (გეგმა 0)' : '—') : fmt1(done) + '%'}</b></div>` +
      (CASE.review ? `<div class="muted small">განხილულია: ${esc(CASE.review.label)} ${CASE.review.pct}% · ${esc(CASE.review.by || '')} ${when(CASE.review.at)} — შენახვა ჩაანაცვლებს ამ დღის კორექტირებას</div>` : '');
    box.hidden = false;
  }
  function setPct(v, touched) { $('#p-pct').value = v === '' || v === undefined || v === null ? '' : Math.max(0, Math.min(100, Math.round(Number(v) || 0))); if (touched) pctTouched = true; syncQuick(); }
  const defPct = () => { const r = (st.reasons || []).find((x) => x.code === $('#p-reason').value); return r && r.default_pct !== undefined ? r.default_pct : ''; };
  // შვებულება / ბიულეტენი / დეიოფი — ვალდებულება ყოველთვის 0% (სერვერიც ასე ინახავს): ველი დაბლოკილია, Preview — 0
  const isZero = () => !!((st.reasons || []).find((x) => x.code === $('#p-reason').value) || {}).zero;
  function syncZero() { const z = isZero(); if (z) setPct(0, false); $('#p-pct').disabled = z; document.querySelectorAll('#p-quick [data-q]').forEach((b) => { b.disabled = z; }); }
  function payload(noadj) {
    const b = { operators: Array.from(sel), date_from: $('#p-from').value, date_to: $('#p-to').value || $('#p-from').value,
      reason: noadj ? NO_ADJ : $('#p-reason').value, pct: noadj ? 100 : Number($('#p-pct').value), comment: $('#p-note').value.trim(), edit_group: editing };
    if (CASE) b.shortfall = CASE.id;
    return b;
  }
  function invalid(b) {
    if (!b.operators.length) return 'აირჩიეთ მინიმუმ ერთი ოპერატორი.';
    if (!b.date_from) return 'მიუთითეთ პერიოდი.';
    if (b.date_to < b.date_from) return '„მდე“ თარიღი „დან“-ზე ადრეა.';
    if (!b.reason) return 'აირჩიეთ მიზეზი.';
    if (b.reason !== NO_ADJ && ($('#p-pct').value === '' || b.pct < 0 || b.pct > 100)) return 'ვალდებულება — 0-დან 100%-მდე.';
    return '';
  }
  function resetForm() {
    editing = null; pendingPreview = null; pctTouched = false; CASE = null; sel.clear(); chips(); $('#p-form').reset();
    $('#p-from').value = today; $('#p-to').value = today;
    ['#p-from', '#p-to', '#p-ops-q'].forEach((s) => { $(s).disabled = false; });
    $('#p-noadj').hidden = true; $('#p-case').hidden = true;
    $('#p-form-h').textContent = 'ახალი კორექტირება'; $('#p-cancel').hidden = true; $('#p-conf').hidden = true;
    setPct(defPct(), false); syncZero();
  }
  async function save(mode, noadj) {
    const body = payload(noadj), bad = invalid(body), key = JSON.stringify(body), wasCase = !!CASE;
    if (bad) { msg(bad, true); return; }
    $('#p-save').disabled = true;
    try {
      let version;
      if (mode) {
        if (!pendingPreview || pendingPreview.key !== key) {
          msg('ფორმა შეიცვალა. თავიდან შეამოწმეთ გადაფარვა.', true);
          return;
        }
        version = pendingPreview.version;
      } else {
        const pv = await api(`${API}/preview`, body);
        version = pv.version;
        const conf = pv.conflicts || [];
        if (conf.length) {
          pendingPreview = { key, version, noadj: !!noadj };
          const box = $('#p-conf');
          box.innerHTML = `<b>${conf.length} დღეს უკვე აქვს კორექტირება:</b> ${esc(conf.slice(0, 3).map((c) => `${c.operator} ${dmy(c.day)} — ${c.existing_label || ''} ${obligation(c.existing?.pct)}`).join('; '))}${conf.length > 3 ? ' …' : ''}` +
            '<div class="pl-conf-act"><button class="btn btn-primary btn-sm" type="button" data-mode="replace">ჩანაცვლება</button><button class="btn btn-secondary btn-sm" type="button" data-mode="skip">მხოლოდ თავისუფალი დღეები</button><button class="btn btn-ghost btn-sm" type="button" data-mode="">გაუქმება</button></div>';
          box.hidden = false; return;
        }
      }
      pendingPreview = null;
      const r = await write(API, { ...body, version, mode: mode || undefined });
      resetForm(); render();
      msg(noadj ? 'შემთხვევა განხილულია: კორექტირება არ ეკუთვნის.' : `შენახულია: ${r.created || 0} დღე${r.replaced ? ` · ჩანაცვლდა ${r.replaced}` : ''}${r.skipped ? ` · გამოტოვდა ${r.skipped}` : ''}`);
      if (wasCase) { $('#sf-card').scrollIntoView({ behavior: 'smooth', block: 'start' }); }
    } catch (e) {
      if (e.status === 409 && wasCase) { await refreshCase(); msg(`${e.message} მონაცემები განახლდა — გადაამოწმეთ და შეინახეთ ხელახლა.`, true); }
      else msg(e.message, true);
    } finally { $('#p-save').disabled = false; }
  }

  function bindForm() {
    $('#p-reason').innerHTML = (st.reasons || []).map((r) => `<option value="${esc(r.code)}">${esc(r.label)}</option>`).join('');
    resetForm();
    $('#p-reason').addEventListener('change', () => { if (!pctTouched || $('#p-pct').disabled) setPct(defPct(), false); syncZero(); });
    $('#p-pct').addEventListener('input', () => { pctTouched = true; syncQuick(); });
    $('#p-quick').addEventListener('click', (e) => { const b = e.target.closest('[data-q]'); if (b) setPct(b.dataset.q, true); });
    $('#p-form').addEventListener('submit', (e) => { e.preventDefault(); $('#p-conf').hidden = true; msg(''); save(null); });
    $('#p-conf').addEventListener('click', (e) => { const b = e.target.closest('[data-mode]'); if (!b) return; $('#p-conf').hidden = true; if (b.dataset.mode) save(b.dataset.mode, pendingPreview && pendingPreview.noadj); });
    $('#p-noadj').addEventListener('click', () => { $('#p-conf').hidden = true; msg(''); save(null, true); });
    $('#p-cancel').addEventListener('click', () => { resetForm(); msg(''); });
    const q = qIn();
    q.addEventListener('focus', () => openList(true));
    q.addEventListener('input', () => openList(true));
    q.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { openList(false); return; }
      if (e.key === 'ArrowDown') { e.preventDefault(); openList(true); const f = list().querySelector('[role=option]'); if (f) f.focus(); }
      if (e.key === 'Enter') { e.preventDefault(); const f = list().querySelector('[role=option]'); if (f && !list().hidden) { toggleOp(Number(f.dataset.id)); q.value = ''; drawList(); } }
      if (e.key === 'Backspace' && !q.value && sel.size) { sel.delete(Array.from(sel).pop()); chips(); drawList(); }
    });
    list().addEventListener('mousedown', (e) => e.preventDefault());
    list().addEventListener('click', (e) => { const li = e.target.closest('[data-id]'); if (li) { toggleOp(Number(li.dataset.id)); q.focus(); } });
    list().addEventListener('keydown', (e) => {
      const li = e.target.closest('[data-id]'); if (!li) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const n = e.key === 'ArrowDown' ? li.nextElementSibling : li.previousElementSibling; (n || q).focus(); }
      else if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); const id = Number(li.dataset.id); toggleOp(id); const again = list().querySelector(`[data-id="${id}"]`); if (again) again.focus(); }
      else if (e.key === 'Escape') { openList(false); q.focus(); }
    });
    $('#p-chips').addEventListener('click', (e) => { const b = e.target.closest('[data-rm]'); if (b) { sel.delete(Number(b.dataset.rm)); chips(); if (!list().hidden) drawList(); } });
    document.addEventListener('click', (e) => { if (!e.target.closest('#p-ms')) openList(false); });
  }

  $('#p-all').addEventListener('change', render);
  $('#p-q').addEventListener('input', render);
  $('#p-list').addEventListener('click', async (e) => {
    const ed = e.target.closest('[data-edit]'), rv = e.target.closest('[data-rv]');
    if (ed) {
      const g = groups().find((x) => String(x.id) === ed.dataset.edit); if (!g) return;
      resetForm(); editing = g.id; g.act.forEach((i) => sel.add(i.operator_id)); chips();
      const days = g.act.map((i) => i.day).sort();
      $('#p-from').value = days[0]; $('#p-to').value = days[days.length - 1]; $('#p-reason').value = g.e0.reason;
      setPct(g.e0.pct, true); syncZero(); $('#p-note').value = g.e0.comment || '';
      $('#p-form-h').textContent = 'კორექტირების რედაქტირება'; $('#p-cancel').hidden = false; msg('');
      $('#p-manual').open = true;
      $('#p-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' }); return;
    }
    if (rv) {
      if (rv.dataset.ok !== '1') { rv.dataset.ok = '1'; rv.textContent = 'დაადასტურეთ გაუქმება'; rv.classList.replace('btn-ghost', 'btn-danger'); return; }
      const group = groups().find((g) => g.id === Number(rv.dataset.rv));
      if (!group) return;
      try {
        await write(`${API}/revoke`, { group: group.id, active_ids: group.act.map((i) => i.id) });
      } catch (x) { $('#p-list').insertAdjacentHTML('afterbegin', `<p class="notice warn">${esc(x.message)}</p>`); }
    }
  });

  // ── გეგმის ვერშესრულება: სია (განსახილველი / განხილული / ყველა), ძებნა, თარიღები ─────────────────────
  // openCase — სათადარიგო გზა (<dialog>-ის გარეშე): შემთხვევა იხსნება ქვემოთ არსებულ დიდ ფორმაში
  function openCase(row) {
    if (!EDIT || !row) return;
    resetForm();
    CASE = row; sel.add(row.operator_id); chips();
    $('#p-from').value = row.day; $('#p-to').value = row.day;
    ['#p-from', '#p-to', '#p-ops-q'].forEach((s) => { $(s).disabled = true; });
    const rv = row.review;
    if (rv && rv.reason !== NO_ADJ && (st.reasons || []).some((r) => r.code === rv.reason)) { $('#p-reason').value = rv.reason; setPct(rv.pct, true); $('#p-note').value = rv.comment || ''; }
    else {                                            // განსახილველი — duty (არა სიის პირველი, 0%-იანი მიზეზი); განხილული — უცვლელი
      if (!rv && (st.reasons || []).some((r) => r.code === DEF_REASON)) $('#p-reason').value = DEF_REASON;
      setPct(defPct(), false);
    }
    $('#p-form-h').textContent = rv ? 'შემთხვევის ხელახლა განხილვა' : 'შემთხვევის კორექტირება';
    $('#p-cancel').hidden = false; $('#p-noadj').hidden = false; msg('');
    syncZero(); casePreview();
    $('#p-manual').open = true;
    $('#p-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  // სვეტები: სათაურიდან დახარისხება (↑/↓) და ფილტრი; ფილტრი, დახარისხება და გვერდები — მთლიან სიაზე (2026-12-11).
  const SF_COLS = [
    { k: 'name', t: 'თანამშრომელი', v: (r) => r.name },
    { k: 'day', t: 'თარიღი', v: (r) => r.day, f: (r) => `${dmy(r.day)} ${r.day}` },
    { k: 'checked', t: 'შემოწმებული', n: 1, v: (r) => r.checked },
    { k: 'norm', t: 'გეგმა', n: 1, v: (r) => r.norm },
    { k: 'remaining', t: 'დარჩა', n: 1, v: (r) => r.remaining },
    { k: 'pct', t: 'შესრულება', n: 1, v: (r) => r.pct, f: (r) => `${fmt1(r.pct)}%` },
    { k: 'status', t: 'სტატუსი', v: (r) => (r.review ? `განხილული ${r.review.label}` : 'განსახილველი') },
  ];
  SF.sort = { k: 'day', dir: -1 }; SF.page = 1; SF.size = 25; SF.f = {};   // ნაგულისხმევი: თარიღი, უახლესი ზემოთ
  function sfMatch(c, r, q) {                         // რიცხვი: „>20“, „<=5“, „=25“; სხვა — შემცველობა
    const m = c.n && /^(>=|<=|>|<|=)\s*(-?\d+(?:[.,]\d+)?)$/.exec(q);
    if (m) { const x = +c.v(r), y = +m[2].replace(',', '.'); return { '>': x > y, '<': x < y, '>=': x >= y, '<=': x <= y, '=': x === y }[m[1]]; }
    return String(c.f ? c.f(r) : c.v(r)).toLowerCase().includes(q.toLowerCase());
  }
  // სათაური: ღილაკი სტილის გარეშე (ტექსტი + პატარა ნიშანი: ↕ — დაუხარისხებელი, ▲/▼ — აქტიური; ნიშანს CSS ხატავს th[aria-sort]-ით).
  // ფილტრის ველები — კომპაქტური, ერთი სიმაღლის; „ფილტრების გასუფთავება“ ([data-clear]) — სვეტების და ზედა ფილტრები, ხედი რჩება.
  const sfPh = (c) => (c.n ? '>20, <5' : 'ფილტრი…');
  function sfShell() {
    if ($('#sf-list .sf-t')) return;
    // მობილური / პლანშეტი (≤ 1100px — ცხრილის სათაური იმალება): იგივე ფილტრები და დახარისხება გასაშლელ ბლოკში
    const mob = '<details class="sf-mob"><summary><span class="sf-mob-t">ფილტრები და დახარისხება</span><span class="sf-mob-n" id="sf-mob-n" hidden></span><span class="sf-mob-chev" aria-hidden="true"></span></summary><div class="sf-mob-body">' +
      '<label class="sf-mob-sort"><span>დახარისხება</span><select id="sf-msort">' + SF_COLS.map((c) => `<option value="${c.k}">${c.t}</option>`).join('') +
      '</select></label><button type="button" class="btn btn-ghost btn-sm sf-mob-dir" id="sf-mdir"></button>' +
      '<div class="sf-mob-fs">' + SF_COLS.map((c) => `<label><span>${c.t}</span><input type="search" class="sf-f" data-f="${c.k}" value="${esc(SF.f[c.k] || '')}" placeholder="${sfPh(c)}"></label>`).join('') + '</div>' +
      '<button type="button" class="btn btn-ghost btn-sm sf-mob-clear" data-clear disabled>ფილტრების გასუფთავება</button>' +
      '</div></details>';
    $('#sf-list').innerHTML = mob + '<table class="data cards sf-t"><thead><tr>' + SF_COLS.map((c) =>
      `<th class="${c.n ? 'num' : ''}" data-col="${c.k}" aria-sort="none"><button type="button" class="sf-sort" data-sort="${c.k}">${c.t}<span class="sf-dir" aria-hidden="true"></span></button></th>`).join('') +
      '<th><span class="sr-only">მოქმედება</span></th></tr><tr class="sf-frow">' + SF_COLS.map((c) =>
      `<th class="sf-fcell"><input type="search" class="sf-f" data-f="${c.k}" value="${esc(SF.f[c.k] || '')}" placeholder="${sfPh(c)}" aria-label="${c.t} — ფილტრი"${c.n ? ' title="რიცხვი: >20, <5, >=10, =25"' : ''}></th>`).join('') +
      '<th></th></tr></thead><tbody></tbody></table><div class="sf-pager"><label class="sf-size"><span>გვერდზე</span><select id="sf-size">' +
      [25, 50, 100].map((n) => `<option${n === SF.size ? ' selected' : ''}>${n}</option>`).join('') +
      '</select></label><div class="sf-nav"><span class="sf-range" id="sf-range"></span>' +
      '<button type="button" class="btn btn-ghost btn-sm sf-pg" data-pg="-1" aria-label="წინა გვერდი" title="წინა გვერდი"><span aria-hidden="true">‹</span></button>' +
      '<button type="button" class="btn btn-ghost btn-sm sf-pg" data-pg="1" aria-label="შემდეგი გვერდი" title="შემდეგი გვერდი"><span aria-hidden="true">›</span></button></div></div>';
  }
  function renderSF() {
    const q = $('#sf-q').value.trim().toLowerCase(), from = $('#sf-from').value, to = $('#sf-to').value;
    const fs = SF_COLS.filter((c) => (SF.f[c.k] || '').trim());
    const rows = (SF.rows || []).filter((r) => (SF.view === 'all' || r.status === SF.view) && (!q || r.name.toLowerCase().includes(q)) &&
      (!from || r.day >= from) && (!to || r.day <= to) && fs.every((c) => sfMatch(c, r, SF.f[c.k].trim())));
    const sc = SF_COLS.find((c) => c.k === SF.sort.k), d = SF.sort.dir;
    rows.sort((a, b) => { const x = sc.v(a), y = sc.v(b); return (sc.n ? x - y : String(x).localeCompare(String(y), 'ka')) * d || b.day.localeCompare(a.day) || a.id - b.id; });
    document.querySelectorAll('#sf-view [data-v]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.v === SF.view)));
    sfShell();
    document.querySelectorAll('#sf-list th[data-col]').forEach((th) => {
      const on = th.dataset.col === SF.sort.k;
      th.setAttribute('aria-sort', on ? (d > 0 ? 'ascending' : 'descending') : 'none');
    });
    const nf = fs.length + (q ? 1 : 0) + (from ? 1 : 0) + (to ? 1 : 0);   // აქტიური ფილტრები
    document.querySelectorAll('#sf-card [data-clear]').forEach((b) => { b.disabled = !nf; });
    const mn = $('#sf-mob-n');
    mn.textContent = fs.length ? String(fs.length) : ''; mn.hidden = !fs.length;
    mn.setAttribute('aria-label', `${fs.length} აქტიური ფილტრი`);
    $('#sf-msort').value = SF.sort.k;
    $('#sf-mdir').textContent = d > 0 ? '▲ ზრდადობით' : '▼ კლებადობით';
    $('#sf-mdir').setAttribute('aria-label', d > 0 ? 'ზრდადობით — შეცვლა' : 'კლებადობით — შეცვლა');
    const pages = Math.max(1, Math.ceil(rows.length / SF.size));
    SF.page = Math.min(Math.max(1, SF.page), pages);
    const start = (SF.page - 1) * SF.size, part = rows.slice(start, start + SF.size);
    $('#sf-range').textContent = rows.length ? `${start + 1}–${start + part.length} / ${rows.length}` : '0 / 0';
    $('#sf-list [data-pg="-1"]').disabled = SF.page <= 1;
    $('#sf-list [data-pg="1"]').disabled = SF.page >= pages;
    if (!rows.length) {
      $('#sf-list tbody').innerHTML = `<tr><td colspan="8"><div class="empty">${SF.view === 'pending' && !q && !from && !to && !fs.length ? 'განსახილველი შემთხვევა არ არის.' : 'შემთხვევა ვერ მოიძებნა.'}</div></td></tr>`;
      return;
    }
    $('#sf-list tbody').innerHTML = part.map((r) => {
        const rv = r.review;
        const status = rv ? `<span class="tag">განხილული</span><div class="muted small">${esc(rv.label)}${rv.reason === NO_ADJ ? '' : ` · ${rv.pct}%`}${rv.adjusted_pct != null && rv.reason !== NO_ADJ ? ` → ${fmt1(rv.adjusted_pct)}%` : ''}</div>` : '<span class="tag sf-pend">განსახილველი</span>';
        return `<tr><td data-label="თანამშრომელი"><b>${esc(r.name)}</b></td><td data-label="თარიღი" class="nowrap">${dmy(r.day)}</td>` +
          `<td data-label="შემოწმებული" class="num">${r.checked}</td><td data-label="გეგმა" class="num">${r.norm}</td><td data-label="დარჩა" class="num">${r.remaining}</td>` +
          `<td data-label="შესრულება" class="num"><span class="${r.pct < 80 ? 'pl-low' : ''}">${fmt1(r.pct)}%</span></td><td data-label="სტატუსი">${status}</td>` +
          `<td class="nowrap pl-act">${EDIT ? `<button class="btn ${rv ? 'btn-ghost' : 'btn-secondary'} btn-sm" type="button" data-case="${r.id}" aria-haspopup="dialog" aria-label="${rv ? 'შესწორება' : 'კორექტირება'}: ${esc(r.name)}, ${dmy(r.day)}">${rv ? 'შესწორება' : 'კორექტირება'}</button>` : ''}</td></tr>`;
      }).join('');
  }
  // ფილტრების გასუფთავება: სვეტების ფილტრები + ზედა ძებნა / თარიღები; ხედი (განსახილველი / …) და დახარისხება რჩება
  function sfClear() {
    SF.f = {};
    ['#sf-q', '#sf-from', '#sf-to'].forEach((s) => { $(s).value = ''; });
    document.querySelectorAll('#sf-list [data-f]').forEach((x) => { x.value = ''; });
    SF.page = 1; renderSF();
    $('#sf-q').focus();
  }
  $('#sf-card').addEventListener('click', (e) => { if (e.target.closest('[data-clear]')) sfClear(); });
  $('#sf-list').addEventListener('click', (e) => {
    const s = e.target.closest('[data-sort]'), g = e.target.closest('[data-pg]');
    // სვეტზე პირველი დაჭერა: თარიღი — უახლესი ზემოთ, სხვა — ზრდადობით; მეორე — მიმართულების შეცვლა
    if (s) { const k = s.dataset.sort; SF.sort = { k, dir: SF.sort.k === k ? -SF.sort.dir : (k === 'day' ? -1 : 1) }; SF.page = 1; renderSF(); }
    if (g) { SF.page += +g.dataset.pg; renderSF(); }
    if (e.target.closest('#sf-mdir')) { SF.sort.dir = -SF.sort.dir; SF.page = 1; renderSF(); }
  });
  $('#sf-list').addEventListener('input', (e) => { const f = e.target.closest('[data-f]'); if (f) {
    SF.f[f.dataset.f] = f.value;                      // ცხრილის და მობილური ველები — სინქრონში
    document.querySelectorAll(`#sf-list [data-f="${f.dataset.f}"]`).forEach((x) => { if (x !== f) x.value = f.value; });
    SF.page = 1; renderSF();
  } });
  $('#sf-list').addEventListener('change', (e) => {
    if (e.target.id === 'sf-size') { SF.size = +e.target.value; SF.page = 1; renderSF(); }
    if (e.target.id === 'sf-msort') { SF.sort = { k: e.target.value, dir: SF.sort.dir }; SF.page = 1; renderSF(); }
  });
  // ბეჯი და სია: ფონური შევსებისას — 20 წმ-ში ერთხელ; მერე 5 წთ-ში ერთხელ მხოლოდ მსუბუქი მრიცხველი (…/count), ხილულ ჩანართზე.
  // ერთი მოთხოვნა და ერთი ტაიმერი ერთდროულად (Codex QA P2): sfBusy — მიმდინარე მოთხოვნა {list, p}, sfTimer — ერთადერთი
  // ტაიმერი, sfSeq — ბოლო მოთხოვნის ნომერი. სრული სია მიმდინარე მრიცხველს ანაცვლებს (მრიცხველის დაგვიანებული პასუხი აღარაფერს
  // წერს და ტაიმერს არ აყენებს); მრიცხველი მიმდინარე მოთხოვნას უერთდება. სიის ჩატვირთვისას ახალი loadSF() მას უერთდება და
  // მის შემდეგ სია კიდევ ერთხელ იტვირთება (sfAgain) — შენახვის / 409-ის შემდეგ (refreshCase) სია ყოველთვის ახალია.
  // ტესტი: tests/js/stats_plan_badge.test.cjs (node --test).
  let sfTimer = null, sfSeen = null, sfSeq = 0, sfBusy = null, sfAgain = false;
  function sfBadge(n) { const b = $('#sf-pending'); b.textContent = n; b.hidden = !n; b.setAttribute('aria-label', `${n} განსახილველი შემთხვევა`); }
  function sfLater(fn, ms) {                          // ერთადერთი ტაიმერი; ფარულ ჩანართზე — არცერთი (დაბრუნებისას visibilitychange)
    clearTimeout(sfTimer); sfTimer = null;
    if (!document.hidden) sfTimer = setTimeout(() => { sfTimer = null; if (!document.hidden) fn(); }, ms);
  }
  function sfRun(list, work) {                        // ახალი მოთხოვნა: ტაიმერი უქმდება, წინა (მრიცხველის) პასუხი — მოძველებული
    clearTimeout(sfTimer); sfTimer = null;
    const my = ++sfSeq, live = () => my === sfSeq;
    const p = work(live).finally(() => {
      if (!live()) return;                            // ჩანაცვლდა — მდგომარეობას უკვე ახალი მოთხოვნა ფლობს
      sfBusy = null;
      if (sfAgain) { sfAgain = false; return loadSF(); }
    });
    sfBusy = { list, p };
    return p;
  }
  function sfCount() {
    if (sfBusy) return sfBusy.p;                      // სია ან მრიცხველი უკვე მიმდინარეობს — მეორე მოთხოვნა არა
    return sfRun(false, async (live) => {
      try {
        const c = await api(`${API}/shortfalls/count`);
        if (!live()) return;                          // დაგვიანებული — სია უკვე ახლიდან იტვირთება
        if (!c.available || c.pending !== sfSeen || c.phase !== 'ready') { loadSF(); return; }
      } catch (e) { if (!live()) return; /* შემდეგ ჯერზე */ }
      sfLater(sfCount, 300000);
    });
  }
  function loadSF(fresh) {                           // fresh: ჩაწერის შემდეგ — მიმდინარე (ჩაწერამდე გაგზავნილ) სიას ანაცვლებს, არ უერთდება
    if (!fresh && sfBusy && sfBusy.list) { sfAgain = true; return sfBusy.p; }   // მიმდინარე სიას უერთდება + ერთხელ კიდევ
    if (fresh) sfAgain = false;                       // ახალი მოთხოვნა ყველა წინა თხოვნას ფარავს
    return sfRun(true, sfList);
  }
  async function sfList(live) {
    let d;
    const bg = ++bGen, P = SYNC.list;
    P.tries += 1;
    try { d = await api(`${API}/shortfalls`); if (!d) throw new Error('სია ვერ წავიკითხე'); } catch (e) {
      if (!live()) return;                            // მოძველებული — უფრო ახალი მოთხოვნა უკვე მიმდინარეობს
      $('#sf-card').hidden = false;
      if (!SF.rows) $('#sf-list').innerHTML = `<div class="empty">${esc(e.message)}</div>`;   // მიღებული მონაცემი არ იკარგება
      const ms = syncFail('list', e);
      if (ms >= 0) sfLater(loadSF, ms); else sfLater(sfCount, 300000);   // ამოიწურა — მხოლოდ ჩვეულებრივი მრიცხველი + ხელით
      return;
    }
    if (!live()) return;
    syncOk('list');
    if (!SYNC.badge.ok && bg > SYNC.badge.from) syncOk('badge');   // სია ბეჯზე ახალია — მრიცხველის ცდა აღარ სჭირდება
    if (!d.available) { $('#sf-card').hidden = true; return; }
    $('#sf-card').hidden = false;
    SF.rows = d.rows || [];
    sfSeen = d.pending;
    if (bg > bDone) { bDone = bg; sfBadge(d.pending); }
    const notes = [];
    if (d.phase === 'waiting') notes.push(`ისტორია (${dmy(d.start)}-იდან) ივსება ავტომატურად — დამუშავება მალე დაიწყება.`);
    else if (d.phase === 'backfilling') notes.push(`ისტორია ივსება ფონურად: დამუშავებულია ${dmy(d.start)} – ${dmy(d.through)} (სულ ${dmy(d.cutoff)}-მდე). სია განახლდება ავტომატურად.`);
    else notes.push(`სია ავტომატურად ივსება ყოველდღე ${d.close_at}-ზე (თბილისის დრო). ბოლოს დამუშავებული დღე: ${dmy(d.through)}. ერთი თანამშრომელი × ერთი დღე = ერთი შემთხვევა.`);
    if (d.recheck) notes.push(`ხელახლა ითვლება ${d.recheck} დღე.`);
    if (d.orphans) notes.push(`${d.orphans} შემთხვევა გამოტოვებულია: თანამშრომელი სისტემაში ვერ მოიძებნა.`);
    if (d.error) notes.push('ბოლო ფონური დამუშავება შეწყდა — გაგრძელდება ავტომატურად.');
    $('#sf-meta').textContent = notes.join(' ');
    renderSF();
    if (d.phase !== 'ready' || d.recheck) sfLater(loadSF, 20000); else sfLater(sfCount, 300000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !sfTimer && SF.rows) sfCount(); });
  $('#sf-recheck').addEventListener('click', async () => {
    const from = $('#sf-from').value, to = $('#sf-to').value || from;
    if (!from) { $('#sf-meta').textContent = 'ხელახლა დასათვლელად აირჩიეთ თარიღები (დან – მდე).'; return; }
    try {
      const r = await api(`${API}/shortfalls/recheck`, { date_from: from, date_to: to });
      $('#sf-meta').textContent = `ხელახლა დასათვლელად რიგშია ${r.queued} დღე — სია განახლდება ავტომატურად.`;
      if (sfBusy) loadSF(); else sfLater(loadSF, 20000);   // მიმდინარე მოთხოვნა რიგამდე დაიწყო — სია ახლიდან (მის ნაცვლად / შემდეგ)
    } catch (e) { $('#sf-meta').textContent = e.message; }
  });
  // 409 შემთხვევის შენახვისას: ფაქტი შეიცვალა ან შემთხვევა მოიხსნა → სია და ფორმა — განახლებული მონაცემით
  async function refreshCase() {
    const id = CASE && CASE.id;
    await loadSF();
    const row = (SF.rows || []).find((r) => r.id === id);
    pendingPreview = null;
    if (row) { CASE = row; casePreview(); } else resetForm();
  }
  $('#sf-view').addEventListener('click', (e) => { const b = e.target.closest('[data-v]'); if (b) { SF.view = b.dataset.v; SF.page = 1; renderSF(); } });
  ['#sf-q', '#sf-from', '#sf-to'].forEach((s) => $(s).addEventListener('input', () => { SF.page = 1; renderSF(); }));
  $('#sf-list').addEventListener('click', (e) => { const b = e.target.closest('[data-case]'); if (b) openDlg(SF.rows.find((r) => String(r.id) === b.dataset.case), b); });

  // ── შემთხვევის ფანჯარა (#sf-dlg, 2026-12-11): ფაქტი (მხოლოდ საჩვენებლად) + ვალდებულება %, მიზეზი, კომენტარი ──────────
  // მიზეზებში ნულოვანი სახეები (შვებულება / ბიულეტენი / დეიოფი) არ არის — მხოლოდ ამ ფანჯარაში; „კორექტირება არ ეკუთვნის“ — 100%.
  // შენახვა: Preview (version) → POST. შემთხვევა = ერთი ოპერატორი × ერთი დღე, edit_group არ იგზავნება (სერვერი კრძალავს):
  // განხილულზე ამ დღის არსებული კორექტირება ჩანაცვლდება (Preview-ის conflicts → mode 'replace'), როგორც ძველ ფორმაში.
  // შენახვის შემდეგ სია თავიდან იტვირთება (loadSF) — ფილტრები, დახარისხება და გვერდი რჩება (renderSF გვერდს ზღუდავს).
  const ZERO_KINDS = ['vacation', 'sick_leave', 'sick', 'day_off'];
  // ── Modal-ის state machine (Codex QA, 2026-12-11) ──────────────────────────────────────────────────────────────
  // M.sid — Modal-ის სესია (ყოველ გახსნაზე ახალი); M.op — მიმდინარე ასინქრონული ოპერაცია. ყოველი await-ის შემდეგ live(sid, op)
  // მოწმდება: ძველი სესიის / ოპერაციის პასუხი და მისი finally ახალ Modal-ს ვერ ეხება (დახურვა = ყველა ოპერაციის გავლენის გაუქმება).
  // მდგომარეობები: idle → (save) busy → idle | confirm | gone;  confirm → (confirm) busy → done | confirm (ვერსია შეიცვალა).
  //   • save — replace-ს არასოდეს აგზავნის: არსებული კორექტირება → confirm (მისი აქტუალური ვერსია M.ack-ში);
  //   • confirm — replace მხოლოდ მაშინ, თუ ახალი Preview-ს კონფლიქტი ზუსტად M.ack-ია; სხვაგვარად — ხელახალი დადასტურება;
  //   • busy — ღილაკი გამორთულია და მეორე დაჭერა იგნორირდება. სერვერის 409 დაცვა უცვლელია.
  let MC = null, mBack = null, mIdx = -1, SEQ = 0;
  const M = { sid: 0, op: 0, state: 'closed', ack: null };
  // ცოცხალია: იგივე სესია და ოპერაცია, არ გაუქმებულა და dialog.open (close event-ის მოლოდინის გარეშე — Codex QA, Cancellation Race)
  const live = (sid, op) => M.sid === sid && M.op === op && M.state !== 'closed' && dlg().open === true;
  function mCancel() { M.state = 'closed'; M.op = ++SEQ; M.ack = null; }   // ერთიანი გაუქმება — დახურვის ყველა გზისთვის, მაშინვე
  function mState(next) {
    M.state = next;
    const b = $('#sf-dlg-save');
    b.disabled = next === 'busy' || next === 'gone';
    b.textContent = next === 'confirm' || (next === 'busy' && M.ack) ? 'ჩანაცვლების დადასტურება' : 'შენახვა';
  }
  const dlg = () => $('#sf-dlg');
  const mMsg = (t, err) => { const m = $('#sf-dlg-msg'); m.textContent = t || ''; m.classList.toggle('pl-err', !!err); };
  const mNoAdj = () => $('#sf-dlg-reason').value === NO_ADJ;
  function mReasons() {
    const rs = (st.reasons || []).filter((r) => !r.zero && !ZERO_KINDS.includes(r.code) && r.code !== NO_ADJ);
    $('#sf-dlg-reason').innerHTML = '<option value="">აირჩიეთ…</option>' + rs.map((r) => `<option value="${esc(r.code)}">${esc(r.label)}</option>`).join('') +
      `<option value="${NO_ADJ}">კორექტირება არ ეკუთვნის (100%)</option>`;
  }
  function mPreview() {
    const raw = $('#sf-dlg-pct').value, p = mNoAdj() ? 100 : raw === '' ? null : Number(raw);
    const ok = p != null && Number.isFinite(p) && p >= 0 && p <= 100;
    document.querySelectorAll('#sf-dlg-quick [data-q]').forEach((b) => b.setAttribute('aria-pressed', String(ok && Number(b.dataset.q) === p)));
    if (!MC) return;
    const plan = ok ? MC.norm * p / 100 : null, done = plan ? 100 * MC.checked / plan : null;
    $('#sf-dlg-prev').innerHTML = `<span>კორექტირებული გეგმა <b>${plan == null ? '—' : fmt1(plan)}</b></span>` +
      `<span>შესრულება <b class="${done == null ? '' : done >= 100 ? 'pl-ok' : done < 80 ? 'pl-low' : ''}">${done == null ? '—' : `${fmt1(done)}%`}</b></span>`;
  }
  function mSyncReason() {                            // „არ ეკუთვნის“ — 100%, ველი დაბლოკილია; სხვა მიზეზზე — წინა მნიშვნელობა ბრუნდება
    const na = mNoAdj(), pin = $('#sf-dlg-pct');
    if (na && !pin.disabled) { pin.dataset.before = pin.value; pin.value = 100; }
    else if (!na && pin.disabled) pin.value = pin.dataset.before || '';
    pin.disabled = na;
    document.querySelectorAll('#sf-dlg-quick [data-q]').forEach((b) => { b.disabled = na; });
    mPreview();
  }
  function mFill() {                                  // შემთხვევის ფაქტი (409-ის შემდეგაც — განახლებული მონაცემით)
    const r = MC, rv = r.review, was = $('#sf-dlg-was');
    $('#sf-dlg-h').textContent = rv ? 'შემთხვევის შესწორება' : 'შემთხვევის კორექტირება';
    $('#sf-dlg-name').textContent = r.name;
    $('#sf-dlg-day').textContent = dmy(r.day);
    $('#sf-dlg-checked').textContent = r.checked;
    $('#sf-dlg-norm').innerHTML = `${esc(r.norm)} <span class="muted small">· შესრულება ${fmt1(r.pct)}%</span>`;
    was.textContent = rv ? `ახლა: ${rv.label}${rv.reason === NO_ADJ ? '' : ` · ${rv.pct}%`}${rv.by ? ` · ${rv.by}` : ''}${rv.at ? ` ${when(rv.at)}` : ''}. შენახვა ამ დღის კორექტირებას ჩაანაცვლებს.` : '';
    was.hidden = !rv;
  }
  function openDlg(row, btn) {
    if (!EDIT || !row) return;
    const d = dlg();
    if (typeof d.showModal !== 'function') { openCase(row); return; }   // ძველი ბრაუზერი — დიდი ფორმა
    MC = row; mBack = btn || null; $('#sf-done').hidden = true;
    M.sid = ++SEQ; M.op = ++SEQ; M.ack = null;           // ახალი სესია — ძველი ოპერაციები აღარ მოქმედებს
    mIdx = Array.from(document.querySelectorAll('#sf-list [data-case]')).indexOf(btn);
    $('#sf-dlg-form').reset();
    const pin = $('#sf-dlg-pct'), rs = $('#sf-dlg-reason'), rv = row.review;
    pin.disabled = false; pin.dataset.before = '';
    if (rv) {                                         // შესწორება: წინა გადაწყვეტილება ფორმაში
      rs.value = Array.from(rs.options).some((o) => o.value === rv.reason) ? rv.reason : '';
      pin.value = rv.reason === NO_ADJ || rv.pct == null ? '' : rv.pct;
      $('#sf-dlg-note').value = rv.comment || '';
    } else if (Array.from(rs.options).some((o) => o.value === DEF_REASON)) rs.value = DEF_REASON;   // განსახილველი — მხოლოდ ფორმის არჩევანი, შენახვა არა
    mFill(); mMsg(''); mSyncReason();
    mState('idle');
    d.showModal();
    (pin.disabled ? rs : pin).focus();
  }
  function closeDlg() { mCancel(); const d = dlg(); if (d.open) d.close(); }   // ღილაკი „გაუქმება“, X, პროგრამული დახურვა
  function sfFocus(id) {                              // ფოკუსი — იგივე შემთხვევის ღილაკზე; თუ სიიდან გავიდა — იმავე ადგილას მყოფზე
    const bs = Array.from(document.querySelectorAll('#sf-list [data-case]'));
    const b = bs.find((x) => x.dataset.case === String(id)) || (mBack && mBack.isConnected ? mBack : null) || (mIdx >= 0 && bs.length ? bs[Math.min(mIdx, bs.length - 1)] : null);
    if (b) b.focus(); else { const v = $('#sf-view [aria-pressed="true"]'); if (v) v.focus(); }
  }
  function mBody() {
    const row = MC, code = $('#sf-dlg-reason').value, noadj = code === NO_ADJ, raw = $('#sf-dlg-pct').value, pct = noadj ? 100 : Number(raw);
    if (!code) { mMsg('აირჩიეთ მიზეზი.', true); $('#sf-dlg-reason').focus(); return null; }
    if (!noadj && (raw === '' || !Number.isInteger(pct) || pct < 0 || pct > 100)) { mMsg('ვალდებულება — მთელი რიცხვი 0-დან 100-მდე.', true); $('#sf-dlg-pct').focus(); return null; }
    return { row, code, noadj, pct, body: { operators: [row.operator_id], date_from: row.day, date_to: row.day, reason: code, pct,
      comment: $('#sf-dlg-note').value.trim(), shortfall: row.id } };
  }
  const sigOf = (pv) => {                             // კონფლიქტური კორექტირების აქტუალური ვერსია
    const c = (pv.conflicts || []).map((x) => x.existing || {});
    return c.length ? JSON.stringify(c.map((x) => [x.id, x.reason, x.pct, x.created_at])) : null;
  };
  async function mRows(sid, op, id) {                 // სია ახლდება; Modal — მხოლოდ თუ სესია / ოპერაცია ისევ მიმდინარეა
    await loadSF();
    if (!live(sid, op)) return false;
    const row = (SF.rows || []).find((r) => r.id === id);
    if (!row) return false;
    MC = row; mFill(); mPreview();
    return true;
  }
  async function mAct() {                             // ერთადერთი შესასვლელი (submit): მოქმედება — დაჭერის მომენტის მდგომარეობით
    if (M.state !== 'idle' && M.state !== 'confirm') return;          // busy / gone / closed — დაჭერა იგნორირდება
    const confirm = M.state === 'confirm', ack = M.ack;
    const v = mBody();
    if (!v) return;
    const sid = M.sid, op = M.op = ++SEQ;
    mState('busy'); mMsg('ინახება…');
    try {
      const pv = await api(`${API}/preview`, v.body);
      if (!live(sid, op)) return;
      const sig = sigOf(pv);
      if (sig && !(confirm && sig === ack)) {         // replace — მხოლოდ დადასტურებული, უცვლელი ვერსიისთვის
        const seen = v.row.review && (pv.conflicts || []).length === 1 && pv.conflicts[0].existing.id === v.row.review.adjustment_id;
        const ok = await mRows(sid, op, v.row.id);
        if (!live(sid, op)) return;
        M.ack = sig;
        mState(ok ? 'confirm' : 'gone');
        mMsg(!ok ? 'შემთხვევა სიაში აღარ არის — დახურეთ ფანჯარა.'
          : confirm ? 'კორექტირება ამასობაში ისევ შეიცვალა. მონაცემები განახლდა — საჭიროა ხელახალი დადასტურება.'
            : seen ? 'ამ დღეს უკვე აქვს კორექტირება. მისი ჩანაცვლებისთვის დააჭირეთ „ჩანაცვლების დადასტურება“, ან „გაუქმება“.'
              : 'შემთხვევა უკვე განხილულია სხვა მომხმარებლის მიერ. მონაცემები განახლდა. ჩანაცვლებისთვის დააჭირეთ „ჩანაცვლების დადასტურება“, ან „გაუქმება“.', true);
        return;
      }
      if (!live(sid, op)) return;                     // ბოლო შემოწმება — ჩაწერის მოთხოვნამდე await აღარ არის
      await write(API, Object.assign({}, v.body, { version: pv.version }, sig ? { mode: 'replace' } : {}));   // + refreshAll
      if (!live(sid, op)) return;                     // Modal უკვე დაიხურა / ახალი გაიხსნა — სია write()-მა უკვე განაახლა
      const done = $('#sf-done');
      done.textContent = `შენახულია: ${v.row.name} · ${dmy(v.row.day)} — ${reason(v.code)}${v.noadj ? '' : ` · ${v.pct}%`}.`;
      done.hidden = false;
      closeDlg();
      await sfFresh;                                  // write()-ის განახლება — შემთხვევა „განხილულში“ გადადის, ბეჯი ახლდება; ფილტრები / გვერდი რჩება
      if (M.sid === sid) sfFocus(v.row.id);
    } catch (e) {
      if (!live(sid, op)) return;
      if (e.status === 409) {                         // სერვერის დაცვა: ფაქტი / ვერსია შეიცვალა
        const ok = await mRows(sid, op, v.row.id);
        if (!live(sid, op)) return;
        M.ack = null;
        mState(ok ? 'idle' : 'gone');
        mMsg(ok ? `${e.message} მონაცემები განახლდა — გადაამოწმეთ და შეინახეთ ხელახლა.` : `${e.message} შემთხვევა სიაში აღარ არის — დახურეთ ფანჯარა.`, true);
      } else { mState(confirm ? 'confirm' : 'idle'); mMsg(e.message, true); }
    }
  }
  function bindDlg() {
    const d = dlg();
    mReasons();
    $('#sf-dlg-form').addEventListener('submit', (e) => { e.preventDefault(); mAct(); });
    d.addEventListener('click', (e) => { if (e.target.closest('[data-dlg-close]')) closeDlg(); });
    d.addEventListener('cancel', () => mCancel());   // Esc — გაუქმება მაშინვე, close event-მდე
    d.addEventListener('close', () => {              // დაგვიანებული close event ახლად გახსნილ Modal-ს არ ეხება
      if (d.open) return;
      mCancel();
      const id = MC && MC.id; MC = null; mMsg(''); sfFocus(id);
    });
    $('#sf-dlg-pct').addEventListener('input', () => { mMsg(''); mPreview(); });
    $('#sf-dlg-quick').addEventListener('click', (e) => { const b = e.target.closest('[data-q]'); if (b && !b.disabled) { $('#sf-dlg-pct').value = b.dataset.q; mMsg(''); mPreview(); } });
    $('#sf-dlg-reason').addEventListener('change', () => { mMsg(''); mSyncReason(); });
  }

  (async function init() {
    try {
      const g = ++stGen;
      const d = await api(API);
      EDIT = !!d.can_edit;
      if (g > stDone) { stDone = g; st = d; }        // პირველი მდგომარეობა — bindForm / bindDlg-მდე (მიზეზები)
      if (EDIT) { $('#p-form-card').hidden = false; bindForm(); bindDlg(); }
      render();
    } catch (e) { $('#p-list').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
    loadSF();
  })();
})();
