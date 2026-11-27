/* T-053 P3 — აუზიდან ამოღება / აღდგენის კოდი (/distribution/pool/remove). მხოლოდ კლიენტის დახმარება: ყველას მონიშვნა,
   მონიშნულის მრიცხველი, ღილაკი მონიშვნამდე გამორთულია, დადასტურების ტექსტში არჩეული მიზეზი. ფორმის კონტრაქტი და სერვერის
   შემოწმება უცვლელია — JS-ის გარეშეც მუშაობს. */
(function () {
  'use strict';
  const n = function (x) { return x.toLocaleString('ka-GE'); };

  document.querySelectorAll('form[data-pr-select]').forEach(function (form) {
    const boxes = Array.prototype.slice.call(form.querySelectorAll('input[type=checkbox][name="block"]'));
    const all = form.querySelector('[data-pr-all]');
    const out = form.querySelector('[data-pr-count]');
    const go = form.querySelector('[data-pr-go]');
    const idle = out ? out.textContent : '';
    function update() {
      const on = boxes.filter(function (b) { return b.checked; });
      const items = on.reduce(function (s, b) { return s + (+b.dataset.n || 0); }, 0);
      boxes.forEach(function (b) { const tr = b.closest('tr'); if (tr) tr.classList.toggle('is-on', b.checked); });
      if (out) out.textContent = on.length ? 'მონიშნულია: ' + n(on.length) + ' ბლოკი · ' + n(items) + ' ოქმი' : idle;
      if (go) go.disabled = !on.length;
      if (all) { all.checked = on.length === boxes.length && boxes.length > 0; all.indeterminate = on.length > 0 && on.length < boxes.length; }
    }
    if (all) all.addEventListener('change', function () { boxes.forEach(function (b) { b.checked = all.checked; }); update(); });
    form.addEventListener('change', function (e) { if (e.target !== all) update(); });
    update();
  });

  document.querySelectorAll('form[data-pr-apply]').forEach(function (form) {
    const btn = form.querySelector('[data-pr-base]');
    if (!btn) return;
    form.addEventListener('change', function (e) {
      if (e.target.name !== 'reason') return;
      btn.dataset.confirm = btn.dataset.prBase + ' მიზეზი: „' + (e.target.dataset.label || e.target.value) + '“.';
    });
  });
})();
