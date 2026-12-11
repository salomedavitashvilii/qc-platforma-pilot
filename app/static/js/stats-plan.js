/* გეგმის კორექტირება — UI (2026-12-10). მონაცემი და უფლება მხოლოდ სერვერიდან (data-api, ნაგულისხმევი /api/stats/plan):
   GET → { can_edit, standard_per_day?, reasons[{code,label,default_pct}], operators[{id,name,active}], entries[…] }
   POST /preview → { version, conflicts }; POST → state + {group, created, replaced, skipped};
   POST /revoke {group, active_ids} → state.
   გეგმის ვერშესრულება (2026-12-11): GET {API}/shortfalls → {available, pending, rows[{id, operator_id, name, day, checked, norm,
   remaining, pct, status, review}], through, backfilled}. „კორექტირება“ — იგივე ფორმა, body.shortfall = შემთხვევის id
   (ოპერატორი და დღე ფიქსირებულია); „კორექტირება არ ეკუთვნის“ — reason no_adjust (სერვერზე ვალდებულება 100%). */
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
  const SF = { rows: null, view: 'pending' };
  const fmt1 = (v) => (v == null ? '—' : String(Math.round(v * 10) / 10));
  const sel = new Set();

  async function api(path, body) {
    const r = await fetch(path, { method: body ? 'POST' : 'GET', credentials: 'same-origin',
      headers: Object.assign({ Accept: 'application/json' }, body ? { 'Content-Type': 'application/json' } : {}), body: body ? JSON.stringify(body) : undefined });
    let j = null; try { j = await r.json(); } catch (e) { /* ცარიელი */ }
    if (!r.ok) { const err = new Error((j && (j.error || j.detail)) || `შეცდომა (${r.status})`); err.status = r.status; throw err; }
    return j;
  }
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
      const r = await api(API, { ...body, version, mode: mode || undefined });
      st = r;
      resetForm(); render();
      msg(noadj ? 'შემთხვევა განხილულია: კორექტირება არ ეკუთვნის.' : `შენახულია: ${r.created || 0} დღე${r.replaced ? ` · ჩანაცვლდა ${r.replaced}` : ''}${r.skipped ? ` · გამოტოვდა ${r.skipped}` : ''}`);
      if (wasCase) { loadSF(); $('#sf-card').scrollIntoView({ behavior: 'smooth', block: 'start' }); }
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
      $('#p-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' }); return;
    }
    if (rv) {
      if (rv.dataset.ok !== '1') { rv.dataset.ok = '1'; rv.textContent = 'დაადასტურეთ გაუქმება'; rv.classList.replace('btn-ghost', 'btn-danger'); return; }
      const group = groups().find((g) => g.id === Number(rv.dataset.rv));
      if (!group) return;
      try {
        st = await api(`${API}/revoke`, { group: group.id, active_ids: group.act.map((i) => i.id) });
        render();
      } catch (x) { $('#p-list').insertAdjacentHTML('afterbegin', `<p class="notice warn">${esc(x.message)}</p>`); }
    }
  });

  // ── გეგმის ვერშესრულება: სია (განსახილველი / განხილული / ყველა), ძებნა, თარიღები ─────────────────────
  function openCase(row) {
    if (!EDIT || !row) return;
    resetForm();
    CASE = row; sel.add(row.operator_id); chips();
    $('#p-from').value = row.day; $('#p-to').value = row.day;
    ['#p-from', '#p-to', '#p-ops-q'].forEach((s) => { $(s).disabled = true; });
    const rv = row.review;
    if (rv && rv.reason !== NO_ADJ && (st.reasons || []).some((r) => r.code === rv.reason)) { $('#p-reason').value = rv.reason; setPct(rv.pct, true); $('#p-note').value = rv.comment || ''; }
    else setPct(defPct(), false);
    $('#p-form-h').textContent = rv ? 'შემთხვევის ხელახლა განხილვა' : 'შემთხვევის კორექტირება';
    $('#p-cancel').hidden = false; $('#p-noadj').hidden = false; msg('');
    syncZero(); casePreview();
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
  SF.sort = { k: 'day', dir: -1 }; SF.page = 1; SF.size = 25; SF.f = {};
  function sfMatch(c, r, q) {                         // რიცხვი: „>20“, „<=5“, „=25“; სხვა — შემცველობა
    const m = c.n && /^(>=|<=|>|<|=)\s*(-?\d+(?:[.,]\d+)?)$/.exec(q);
    if (m) { const x = +c.v(r), y = +m[2].replace(',', '.'); return { '>': x > y, '<': x < y, '>=': x >= y, '<=': x <= y, '=': x === y }[m[1]]; }
    return String(c.f ? c.f(r) : c.v(r)).toLowerCase().includes(q.toLowerCase());
  }
  function sfShell() {
    if ($('#sf-list .sf-t')) return;
    // მობილური / პლანშეტი (≤ 1100px — ცხრილის სათაური იმალება): იგივე ფილტრები და დახარისხება გასაშლელ ბლოკში
    const mob = '<details class="sf-mob"><summary>ფილტრები და დახარისხება</summary><div class="sf-mob-body">' +
      '<label class="sf-mob-sort">დახარისხება <select id="sf-msort">' + SF_COLS.map((c) => `<option value="${c.k}">${c.t}</option>`).join('') +
      '</select></label><button type="button" class="btn btn-ghost btn-sm" id="sf-mdir"></button>' +
      SF_COLS.map((c) => `<label>${c.t}<input type="search" class="sf-f" data-f="${c.k}" value="${esc(SF.f[c.k] || '')}" placeholder="${c.n ? '>20, <5…' : 'ფილტრი…'}"></label>`).join('') +
      '</div></details>';
    $('#sf-list').innerHTML = mob + '<table class="data cards sf-t"><thead><tr>' + SF_COLS.map((c) =>
      `<th class="${c.n ? 'num' : ''}" data-col="${c.k}"><button type="button" class="sf-sort" data-sort="${c.k}">${c.t} <span class="sf-dir" aria-hidden="true"></span></button></th>`).join('') +
      '<th><span class="sr-only">მოქმედება</span></th></tr><tr class="sf-frow">' + SF_COLS.map((c) =>
      `<th><input type="search" class="sf-f" data-f="${c.k}" value="${esc(SF.f[c.k] || '')}" placeholder="${c.n ? '>20, <5…' : 'ფილტრი…'}" aria-label="${c.t} — ფილტრი"></th>`).join('') +
      '<th></th></tr></thead><tbody></tbody></table><div class="sf-pager muted small"><label>ჩანაწერი გვერდზე <select id="sf-size">' +
      [25, 50, 100].map((n) => `<option${n === SF.size ? ' selected' : ''}>${n}</option>`).join('') +
      '</select></label> <span id="sf-range"></span> <button type="button" class="btn btn-ghost btn-sm" data-pg="-1">‹ წინა</button><button type="button" class="btn btn-ghost btn-sm" data-pg="1">შემდეგი ›</button></div>';
  }
  function renderSF() {
    const q = $('#sf-q').value.trim().toLowerCase(), from = $('#sf-from').value, to = $('#sf-to').value;
    const fs = SF_COLS.filter((c) => (SF.f[c.k] || '').trim());
    const rows = (SF.rows || []).filter((r) => (SF.view === 'all' || r.status === SF.view) && (!q || r.name.toLowerCase().includes(q)) &&
      (!from || r.day >= from) && (!to || r.day <= to) && fs.every((c) => sfMatch(c, r, SF.f[c.k].trim())));
    const sc = SF_COLS.find((c) => c.k === SF.sort.k), d = SF.sort.dir;
    rows.sort((a, b) => { const x = sc.v(a), y = sc.v(b); return (sc.n ? x - y : String(x).localeCompare(String(y), 'ka')) * d || a.id - b.id; });
    document.querySelectorAll('#sf-view [data-v]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.v === SF.view)));
    sfShell();
    document.querySelectorAll('#sf-list th[data-col]').forEach((th) => {
      const on = th.dataset.col === SF.sort.k;
      th.setAttribute('aria-sort', on ? (d > 0 ? 'ascending' : 'descending') : 'none');
      th.querySelector('.sf-dir').textContent = on ? (d > 0 ? '▲' : '▼') : '';
    });
    $('#sf-msort').value = SF.sort.k;
    $('#sf-mdir').textContent = d > 0 ? '▲ ზრდადობით' : '▼ კლებადობით';
    $('#sf-mdir').setAttribute('aria-label', d > 0 ? 'ზრდადობით — შეცვლა' : 'კლებადობით — შეცვლა');
    const pages = Math.max(1, Math.ceil(rows.length / SF.size));
    SF.page = Math.min(Math.max(1, SF.page), pages);
    const start = (SF.page - 1) * SF.size, part = rows.slice(start, start + SF.size);
    $('#sf-range').textContent = rows.length ? `${start + 1}–${start + part.length} / ${rows.length}` : '0';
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
          `<td class="nowrap pl-act">${EDIT ? `<button class="btn ${rv ? 'btn-ghost' : 'btn-secondary'} btn-sm" type="button" data-case="${r.id}">${rv ? 'შესწორება' : 'კორექტირება'}</button>` : ''}</td></tr>`;
      }).join('');
  }
  $('#sf-list').addEventListener('click', (e) => {
    const s = e.target.closest('[data-sort]'), g = e.target.closest('[data-pg]');
    if (s) { SF.sort = { k: s.dataset.sort, dir: SF.sort.k === s.dataset.sort ? -SF.sort.dir : 1 }; SF.page = 1; renderSF(); }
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
  function loadSF() {
    if (sfBusy && sfBusy.list) { sfAgain = true; return sfBusy.p; }   // მიმდინარე სიას უერთდება + ერთხელ კიდევ მის შემდეგ
    return sfRun(true, sfList);
  }
  async function sfList(live) {
    let d;
    try { d = await api(`${API}/shortfalls`); } catch (e) { if (!live()) return; $('#sf-card').hidden = false; $('#sf-list').innerHTML = `<div class="empty">${esc(e.message)}</div>`; sfLater(loadSF, 60000); return; }
    if (!live()) return;
    if (!d.available) { $('#sf-card').hidden = true; return; }
    $('#sf-card').hidden = false;
    SF.rows = d.rows || [];
    sfSeen = d.pending; sfBadge(d.pending);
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
  $('#sf-list').addEventListener('click', (e) => { const b = e.target.closest('[data-case]'); if (b) openCase(SF.rows.find((r) => String(r.id) === b.dataset.case)); });

  (async function init() {
    try {
      st = await api(API);
      EDIT = !!st.can_edit;
      if (EDIT) { $('#p-form-card').hidden = false; bindForm(); }
      render();
    } catch (e) { $('#p-list').innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
    loadSF();
  })();
})();
