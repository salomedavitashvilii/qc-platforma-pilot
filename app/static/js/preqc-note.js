// Pre-QC → შენიშვნა გვერდითა პანელში (იგივე POST /notes; სერვერი ვალიდაციასა და წესს ხელახლა ამოწმებს).
// JS-ის გარეშე ღილაკები ჩვეულებრივი ბმულია — /notes წინასწარ შერჩეული კონტექსტით.
(function () {
  const drawer = document.querySelector('[data-note-drawer]');
  if (!drawer) return;
  const form = drawer.querySelector('[data-note-form]'), msg = drawer.querySelector('[data-note-msg]');
  const vidIn = drawer.querySelector('[data-note-vid-in]'), ruleIn = drawer.querySelector('[data-note-rule-in]');
  const target = drawer.querySelector('[data-note-target]'), submit = drawer.querySelector('[data-note-submit]');
  let opener = null;

  function open(btn) {
    opener = btn;
    vidIn.value = btn.dataset.noteVid;
    ruleIn.value = btn.dataset.noteRule || '';
    ruleIn.disabled = !btn.dataset.noteRule;
    target.textContent = btn.dataset.noteRule ? 'წესი: ' + btn.dataset.noteLabel : 'მთლიანი შემოწმება';
    msg.hidden = true; form.reset(); vidIn.value = btn.dataset.noteVid; ruleIn.value = btn.dataset.noteRule || '';
    drawer.hidden = false;
    requestAnimationFrame(() => drawer.classList.add('open'));
    setTimeout(() => { const r = form.querySelector('input[name=intent]'); if (r) r.focus(); }, 120);
  }
  function close() {
    drawer.classList.remove('open');
    setTimeout(() => { drawer.hidden = true; if (opener) opener.focus(); }, 180);
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-note-vid]');
    if (b && !drawer.contains(b)) { e.preventDefault(); open(b); }
    if (e.target.closest('[data-note-close]')) close();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !drawer.hidden) close(); });

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (!form.reportValidity()) return;
    submit.disabled = true;
    fetch(form.action, { method: 'POST', body: new FormData(form), credentials: 'same-origin' })
      .then((r) => {
        const u = new URL(r.url);
        const ok = u.searchParams.get('ok'), err = u.searchParams.get('err');
        msg.hidden = false;
        msg.className = 'note-drawer-msg notice ' + (ok ? 'ok' : 'err');
        msg.textContent = ok ? '✓ ' + ok + ' შენიშვნა ისტორიაში გამოჩნდა.' : '⚠ ' + (err || 'შენახვა ვერ მოხერხდა.');
        if (ok) { form.querySelector('textarea').value = ''; }
      })
      .catch(() => { msg.hidden = false; msg.className = 'note-drawer-msg notice err'; msg.textContent = '⚠ კავშირის შეცდომა — სცადეთ თავიდან.'; })
      .finally(() => { submit.disabled = false; });
  });
})();
