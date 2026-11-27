/* T-058 UI — PID-ის იმპორტი (/admin/pid-import, წინასწარი შემოწმება). მხოლოდ კლიენტის დახმარება: არჩევა → მონიშვნა,
   შეჯამება, დუბლიკატი / არჩევანის გარეშე მონიშნული სტრიქონის გაფრთხილება. ფორმის კონტრაქტი (token, inc_<row>, pick_<row>) და
   სერვერის შემოწმება უცვლელია — JS-ის გარეშეც მუშაობს. 🔐 პირადი ნომერი გვერდზე არ არის. */
(function () {
  'use strict';
  // ეტაპი 1: ქართული ფაილის არჩევა — არჩეული ფაილის სახელი; „წინასწარი შემოწმება“ არააქტიურია ფაილის არჩევამდე
  const up = document.querySelector('form[data-pi-up]');
  if (up) {
    const file = up.querySelector('#pi-file'), name = up.querySelector('#pi-file-name'), go = up.querySelector('#pi-up-go');
    const empty = name ? name.textContent : '';
    const sync = function () {
      const f = file && file.files && file.files[0];
      if (name) name.textContent = f ? f.name : empty;
      if (go) go.disabled = !f;
    };
    if (file) file.addEventListener('change', sync);
    sync();
  }
  const form = document.querySelector('form[data-pi]');
  if (!form) return;
  const btn = document.getElementById('pi-apply');
  const sum = document.getElementById('pi-sum');
  const err = document.getElementById('pi-err');
  const rows = Array.prototype.slice.call(form.querySelectorAll('tr.pi-row'));
  const n = function (x) { return x.toLocaleString('ka-GE'); };

  function picked(tr) {
    const sel = tr.querySelector('select.pi-pick');
    if (sel) return sel.value;
    const h = tr.querySelector('input[type=hidden][name^="pick_"]');
    return h ? h.value : '';
  }

  function update() {
    const by = { ready: 0, confirm: 0, choose: 0 };
    let skip = 0;
    const missing = [], users = {};
    rows.forEach(function (tr) {
      const cb = tr.querySelector('input[type=checkbox][name^="inc_"]');
      if (!cb) return;
      tr.classList.toggle('is-skip', !cb.checked);
      if (!cb.checked) { skip++; return; }
      by[tr.dataset.group] = (by[tr.dataset.group] || 0) + 1;
      const u = picked(tr);
      const sel = tr.querySelector('select.pi-pick');
      if (sel) sel.setAttribute('aria-invalid', u ? 'false' : 'true');
      if (!u) { missing.push(tr.dataset.row); return; }
      (users[u] = users[u] || []).push(tr.dataset.row);
    });
    const total = by.ready + by.confirm + by.choose;
    const dups = Object.keys(users).filter(function (u) { return users[u].length > 1; })
      .map(function (u) { return users[u].join(' და '); });
    const problems = [];
    if (missing.length) problems.push('მომხმარებელი არ არის არჩეული — სტრიქონი ' + missing.join(', '));
    if (dups.length) problems.push('ერთი მომხმარებელი რამდენიმე სტრიქონზე — ' + dups.join('; '));
    sum.textContent = total
      ? 'ჩაიწერება ' + n(total) + ' სტრიქონი: ზუსტი ' + n(by.ready) + ' · დადასტურებული ' + n(by.confirm) +
        ' · ხელით არჩეული ' + n(by.choose) + '. გამოტოვდება ' + n(skip) + '.'
      : 'არცერთი სტრიქონი არ არის მონიშნული — ჩასაწერი არაფერია.';
    err.hidden = !problems.length;
    err.textContent = problems.join('. ') + (problems.length ? '.' : '');
    btn.disabled = !total || problems.length > 0;
    btn.dataset.confirm = 'ჩაიწეროს პირადი ნომერი ' + n(total) + ' სტრიქონზე? თუ რომელიმე სტრიქონი შეცდომას შეიცავს, არაფერი ჩაიწერება.';
  }

  form.addEventListener('change', function (e) {
    const sel = e.target.closest('select.pi-pick');
    if (sel) {
      const cb = document.getElementById(sel.dataset.for);
      if (cb) cb.checked = !!sel.value;
    }
    update();
  });
  form.addEventListener('submit', function (e) { update(); if (btn.disabled) e.preventDefault(); });
  update();
})();
