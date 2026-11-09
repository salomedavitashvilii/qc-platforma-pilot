// შენიშვნები და იდეები — თემა → კონტექსტი (ოქმი ან Pre-QC შემოწმება + წესები).
// 🔐 სერვერი აბრუნებს მხოლოდ ხელმისაწვდომს და შენახვისას ყველაფერს ხელახლა ამოწმებს.
(function () {
  const form = document.getElementById('fb-form');
  if (!form) return;
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const idIn = $('[data-fb-id]'), vidIn = $('[data-fb-vid]'), target = $('[data-fb-target]');
  const label = $('[data-fb-label]'), noTarget = $('[data-fb-notarget]'), ctxName = $('[data-fb-ctxname]');
  const SEC = { preqc: 'Pre-QC', qc: 'ოქმი', stats: 'ოქმი', workflow: 'ოქმი', other: 'ოქმი' };

  function setTarget(text) {
    target.hidden = !text; noTarget.hidden = !!text; label.textContent = text || '';
  }
  function clearTarget() {
    idIn.value = ''; vidIn.value = ''; setTarget('');
    $$('[data-fb-rules] input').forEach((c) => { c.checked = false; });
  }
  $('[data-fb-clear]').addEventListener('click', clearTarget);

  // ── თემის არჩევა: ტიპები და მარჯვენა პანელი ──
  function onSection() {
    const s = ($('[data-fb-section]:checked') || {}).value || '';
    const pq = s === 'preqc';
    $$('[data-fb-types]').forEach((g) => {
      const on = (g.dataset.fbTypes === 'preqc') === pq;
      g.hidden = !on;
      $$('input', g).forEach((i) => { i.disabled = !on; });
    });
    $$('[data-fb-pane]').forEach((p) => { p.hidden = p.dataset.fbPane !== (pq ? 'preqc' : 'item'); });
    ctxName.textContent = s ? SEC[s] : '—';
    if (pq && vidIn.value === '' && idIn.value !== '') clearTarget();
    if (!pq && vidIn.value !== '') clearTarget();
    if (pq) loadPreqc();
    else if (!itemsLoaded) { itemsLoaded = true; loadItems(false); }      // ბოლო 10 ხელმისაწვდომი ოქმი
  }
  $$('[data-fb-section]').forEach((r) => r.addEventListener('change', onSection));

  // ── ოქმის ძებნა (QC და სხვა თემები) ──
  // სერვერის გვერდებით ჩატვირთვა: ბოლო 10, „მეტის ნახვა“ — ძებნა/ფილტრი მთელ ნებადართულ ნაკრებზე
  function pager(ul, url, render, empty) {
    let seq = 0;
    function load(append, offset) {
      const my = ++seq;
      return fetch(url() + '&offset=' + (offset || 0), { credentials: 'same-origin' })
        .then((r) => (r.ok ? r.json() : { items: [] }))
        .then((d) => {
          if (my !== seq) return;
          if (!append) ul.innerHTML = '';
          const old = ul.querySelector('.fb-more'); if (old) old.remove();
          if (!append && !d.items.length) { ul.innerHTML = '<li class="fb-empty-state small muted">' + empty + '</li>'; }
          d.items.forEach((x) => ul.appendChild(render(x)));
          if (d.more) {
            const li = document.createElement('li'); li.className = 'fb-more';
            const b = document.createElement('button'); b.type = 'button'; b.className = 'btn btn-sm btn-ghost'; b.textContent = 'მეტის ნახვა';
            b.addEventListener('click', () => load(true, d.next));
            li.appendChild(b); ul.appendChild(li);
          }
          ul.hidden = false;
        }).catch(() => { ul.innerHTML = '<li class="small muted">ვერ ჩაიტვირთა.</li>'; });
    }
    return load;
  }
  const q = $('[data-fb-q]'), results = $('[data-fb-results]');
  const loadItems = pager(results, () => '/notes/items?q=' + encodeURIComponent(q.value.trim()), (it) => {
    const li = document.createElement('li'), b = document.createElement('button');
    b.type = 'button';
    b.innerHTML = '<span class="mono">№' + esc(it.protocol) + ' · ' + esc(it.cadcode) + '</span><span class="small muted">' + esc(it.state) + '</span>';
    b.addEventListener('click', () => { vidIn.value = ''; idIn.value = it.id; setTarget('ოქმი №' + it.protocol + ' · ' + it.cadcode); });
    li.appendChild(b); return li;
  }, 'ხელმისაწვდომი ოქმი ვერ მოიძებნა. შეცვალეთ ძებნა ან დატოვეთ ზოგადი შენიშვნა.');
  let t1 = null, itemsLoaded = false;
  q.addEventListener('input', () => { clearTimeout(t1); t1 = setTimeout(() => loadItems(false), 250); });

  // ── Pre-QC: სია → დეტალები (drawer) → წესები ──
  const pqList = $('[data-fb-pq-list]'), drawer = $('[data-fb-drawer]'), rulesUl = $('[data-fb-rules]');
  const pqQ = $('[data-fb-pq-q]');
  let pqStatus = '', t2 = null;
  const SEV = { fail: 'FAIL', warn: 'WARN', unknown: 'UNKNOWN' };
  const loadPq = pqList ? pager(pqList, () => '/notes/preqc?q=' + encodeURIComponent(pqQ.value.trim()) + '&status=' + pqStatus, (v) => {
    const c = v.counts || {};
    const li = document.createElement('li');
    li.innerHTML = '<button type="button" class="fb-pq st-' + esc(v.status) + '">' +
      '<span class="fb-pq-badge">' + esc((v.status || '').toUpperCase()) + '</span>' +
      '<span class="fb-pq-main"><b>№' + esc(v.protocol) + '</b><span class="small muted">' + esc(v.checked_at) + '</span></span>' +
      '<span class="fb-pq-counts small">' + (c.fail || 0) + ' FAIL · ' + (c.warn || 0) + ' WARN · ' + (c.unknown || 0) + ' UNKNOWN</span></button>';
    li.firstChild.addEventListener('click', () => openDrawer(v.id));
    return li;
  }, 'Pre-QC შემოწმება ვერ მოიძებნა.') : null;
  function loadPreqc() { if (loadPq) loadPq(false); }
  function openDrawer(id, preRule) {
    fetch('/notes/preqc/' + encodeURIComponent(id), { credentials: 'same-origin' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        $('[data-fb-d-title]').textContent = 'ოქმი №' + d.protocol;
        $('[data-fb-d-meta]').textContent = (d.status || '').toUpperCase() + ' · ქულა ' + (d.score ?? '—') + ' · ' + d.checked_at;
        rulesUl.innerHTML = d.rules.length ? '' : '<li class="muted small">ამ შემოწმებაში დარღვეული წესი არ არის.</li>';
        d.rules.forEach((r) => {
          const li = document.createElement('li');
          li.innerHTML = '<label class="fb-rule sev-' + esc(r.severity) + '"><input type="checkbox" name="rule" form="fb-form" value="' + esc(r.code) + '">' +
            '<span class="fb-rule-sev">' + esc(SEV[r.severity] || r.severity) + '</span>' +
            '<span class="fb-rule-txt"><b>' + esc(r.title) + '</b><span class="small muted mono">' + esc(r.official_code || r.code) +
            (r.critical ? ' · კრიტიკული' : '') + (r.advisory ? ' · რეკომენდაციული' : '') + '</span></span></label>';
          const cb = li.querySelector('input');
          if (preRule && r.code === preRule) cb.checked = true;
          cb.addEventListener('change', updateRules);
          rulesUl.appendChild(li);
        });
        vidIn.value = d.id; idIn.value = '';
        setTarget('Pre-QC №' + d.protocol);
        drawer.hidden = false; pqList.hidden = true;
        requestAnimationFrame(() => drawer.classList.add('open'));
        if (preRule) updateRules();
      });
  }
  function updateRules() {
    const n = $$('[data-fb-rules] input:checked').length;
    const base = label.textContent.split(' · ')[0];
    setTarget(base + (n ? ' · ' + n + ' წესი' : ''));
  }
  if (drawer) {
    $('[data-fb-drawer-close]').addEventListener('click', () => { drawer.classList.remove('open'); drawer.hidden = true; pqList.hidden = false; });
    $$('[data-fb-pq-status]').forEach((b) => b.addEventListener('click', () => {
      $$('[data-fb-pq-status]').forEach((x) => x.classList.toggle('on', x === b));
      pqStatus = b.dataset.fbPqStatus; loadPreqc();
    }));
    pqQ.addEventListener('input', () => { clearTimeout(t2); t2 = setTimeout(loadPreqc, 250); });
  }
  onSection();
  if (form.dataset.preVid && drawer) openDrawer(form.dataset.preVid, form.dataset.preRule);   // Pre-QC გვერდიდან
})();
