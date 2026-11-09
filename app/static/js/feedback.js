// შენიშვნები და იდეები — ოქმის არჩევა (სერვერი აბრუნებს მხოლოდ ხელმისაწვდომ ოქმებს და შენახვისას ხელახლა ამოწმებს)
(function () {
  const box = document.querySelector('[data-fb-item]');
  if (!box) return;
  const q = box.querySelector('[data-fb-q]'), list = box.querySelector('[data-fb-results]');
  const id = box.querySelector('[data-fb-id]'), picked = box.querySelector('[data-fb-picked]');
  const label = box.querySelector('[data-fb-label]'), search = box.querySelector('[data-fb-searchbox]');
  let timer = null, seq = 0;
  function pick(it) {
    id.value = it ? it.id : '';
    label.textContent = it ? '№' + it.protocol + ' · ' + it.cadcode : '';
    picked.hidden = !it; search.hidden = !!it; list.hidden = true;
    if (!it) { q.value = ''; q.focus(); }
  }
  box.querySelector('[data-fb-clear]').addEventListener('click', function () { pick(null); });
  q.addEventListener('input', function () {
    clearTimeout(timer);
    const v = q.value.trim();
    if (v.replace(/\D/g, '').length < 3) { list.hidden = true; return; }
    timer = setTimeout(function () {
      const my = ++seq;
      fetch('/notes/items?q=' + encodeURIComponent(v), { credentials: 'same-origin' })
        .then(function (r) { return r.ok ? r.json() : { items: [] }; })
        .then(function (d) {
          if (my !== seq) return;
          list.innerHTML = '';
          if (!d.items.length) { list.innerHTML = '<li class="muted small">ვერ მოიძებნა</li>'; }
          d.items.forEach(function (it) {
            const li = document.createElement('li');
            const b = document.createElement('button');
            b.type = 'button'; b.setAttribute('role', 'option');
            b.textContent = '№' + it.protocol + ' · ' + it.cadcode;
            b.addEventListener('click', function () { pick(it); });
            li.appendChild(b); list.appendChild(li);
          });
          list.hidden = false;
        }).catch(function () { list.hidden = true; });
    }, 250);
  });
})();
