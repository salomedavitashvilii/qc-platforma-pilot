/* „ვინ ხსნის ოქმს ახლა" — ყვითელი ნელა მოციმციმე ნიშანი სიაში და ბარათზე.
   ბარათი ყოველ 45 წამში აგზავნის სიგნალს; სია ყოველ 45 წამში კითხულობს, რომელ ოქმებს ხსნის სხვა.
   ⚡ 2026-11-24 (Production-ის სტაბილურობა): დამალულ ჩანართში — პაუზა; ჩანართზე დაბრუნებისას — მაშინვე;
   ერთდროულად ერთი მოთხოვნა (წინა პასუხამდე ახალი არ იგზავნება); htmx-ის ცვლილებები — ერთ მოთხოვნად.
   სერვერი „ახლა ხსნის"-ს 100 წამს ინახავს (heartbeat × 2 + მარაგი) — ნიშანი ზედმეტად არ ქრება და არ ჩერდება.
   ორი ამზომველის ერთდროულობისას: ვინც პირველი გაგზავნის, იმისი პასუხი ითვლება (სერვერი ამოწმებს). */
(function () {
  'use strict';
  const EVERY = 45000;

  function paint(el, people) {
    if (!el) return;
    if (!people || !people.length) { el.hidden = true; return; }
    const who = people.map(function (p) { return p.name + (p.role ? ' (' + p.role + ')' : ''); }).join(', ');
    el.hidden = false;
    el.title = 'ახლა ხსნის: ' + who;
    const label = el.querySelector('.presence-who');
    if (label) label.textContent = 'ახლა ხსნის: ' + who;
  }

  // ერთი ციკლი: ხილულ ჩანართში — ყოველ EVERY-ში; დამალულში — არა; დაბრუნებისას — მაშინვე; პარალელურად — არასოდეს
  function loop(run) {
    let busy = false, timer = null, last = 0;
    function tick() {
      clearTimeout(timer);
      timer = null;
      if (document.hidden) return;                       // დაბრუნებისას visibilitychange გააგრძელებს
      if (busy) { timer = setTimeout(tick, 1000); return; }
      busy = true;
      last = Date.now();
      Promise.resolve().then(run).catch(function () {}).then(function () {
        busy = false;
        if (!document.hidden) timer = setTimeout(tick, EVERY);
      });
    }
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) { clearTimeout(timer); timer = null; return; }
      if (Date.now() - last > 5000) tick();              // დაბრუნება — მაშინვე (თუ ახლახან არ გაიგზავნა)
      else if (!timer && !busy) timer = setTimeout(tick, EVERY);
    });
    return { now: tick, soon: function () { clearTimeout(timer); timer = setTimeout(tick, 300); } };
  }

  // ── ბარათი ──
  const self = document.querySelector('[data-presence][data-self]');
  if (self) {
    const id = self.dataset.presence;
    loop(function () {
      return fetch('/api/presence/' + id, { method: 'POST', credentials: 'same-origin' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d) paint(self, d.others); });
    }).now();
    window.addEventListener('pagehide', function () {
      try { navigator.sendBeacon('/api/presence/' + id + '/leave'); } catch (e) { /* არაფერი */ }
    });
    return;
  }

  // ── სია ──
  const list = loop(function () {
    const marks = document.querySelectorAll('[data-presence]');
    if (!marks.length) return null;
    const ids = Array.prototype.map.call(marks, function (m) { return m.dataset.presence; });
    return fetch('/api/presence?ids=' + ids.join(','), { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : {}; })
      .then(function (d) { marks.forEach(function (m) { paint(m, d[m.dataset.presence]); }); });
  });
  list.now();
  document.body.addEventListener('htmx:afterSwap', list.soon);     // რამდენიმე swap ზედიზედ → ერთი მოთხოვნა
})();
