/* „დღიური გეგმა“ — ღილაკის მრიცხველი სტატისტიკის გვერდზე (2026-12-11). გახსნილ გვერდზე 5 წთ-ში ერთხელ (მხოლოდ ხილულ
   ჩანართზე) მსუბუქი GET …/shortfalls/count → {available, pending, phase}: ერთი COUNT, სრული სტატისტიკა / სია არა.
   0 → მრიცხველი იმალება. ღილაკი და ეს სკრიპტი მხოლოდ QC მენეჯერსა და ადმინს უჩანს (სერვერი იგივეს ამოწმებს). */
(function () {
  'use strict';
  const btn = document.querySelector('a.plan-btn[data-count-api]');
  if (!btn) return;
  const url = btn.dataset.countApi, EVERY = 300000;
  let timer = null;
  function show(n) {
    let b = btn.querySelector('.cnt');
    if (!n) { if (b) b.remove(); return; }
    if (!b) { b = document.createElement('span'); b.className = 'cnt hot'; btn.appendChild(b); }
    b.textContent = String(n);
    b.setAttribute('aria-label', `${n} განსახილველი შემთხვევა`);
  }
  async function tick() {
    timer = null;
    if (document.hidden) return;                      // ფარულ ჩანართზე — არა; დაბრუნებისას visibilitychange
    try {
      const r = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (r.ok) { const d = await r.json(); if (d && d.available) show(d.pending); }
    } catch (e) { /* ქსელი — შემდეგ ჯერზე */ }
    timer = setTimeout(tick, EVERY);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !timer) tick(); });
  timer = setTimeout(tick, EVERY);
})();
