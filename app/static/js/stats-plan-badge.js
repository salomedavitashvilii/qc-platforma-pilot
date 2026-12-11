/* „დღიური გეგმა“ — ღილაკის მრიცხველი სტატისტიკის გვერდზე (2026-12-11). გახსნილ გვერდზე 5 წთ-ში ერთხელ (მხოლოდ ხილულ
   ჩანართზე) მსუბუქი GET …/shortfalls/count → {available, pending, phase}: ერთი COUNT, სრული სტატისტიკა / სია არა.
   0 → მრიცხველი იმალება. ღილაკი და ეს სკრიპტი მხოლოდ QC მენეჯერსა და ადმინს უჩანს (სერვერი იგივეს ამოწმებს).
   ერთი მოთხოვნა და ერთი ტაიმერი ერთდროულად (Codex QA P2):
    • inflight — მიმდინარე მოთხოვნა: ჩანართზე დაბრუნება / ხელახლა გამოძახება მას უერთდება, მეორე მოთხოვნა არ იგზავნება;
    • timer — ერთადერთი ტაიმერი: ახლის დაყენებამდე ძველი ყოველთვის უქმდება; ფარულ ჩანართზე ტაიმერი არ დგება;
    • seq — ბოლო მოთხოვნის ნომერი: პასუხი იწერება მხოლოდ მაშინ, თუ ის ბოლოა. თუ მოთხოვნას მთელი პერიოდი (5 წთ)
      პასუხი არ მოსვლია, ძველი უქმდება (AbortController) და მხოლოდ მერე იწყება ახალი.
   ტესტი: tests/js/stats_plan_badge.test.cjs (node --test). */
(function () {
  'use strict';
  const btn = document.querySelector('a.plan-btn[data-count-api]');
  if (!btn) return;
  const url = btn.dataset.countApi, EVERY = 300000;
  let inflight = null, timer = null, seq = 0, ctl = null;
  function show(n) {
    let b = btn.querySelector('.cnt');
    if (!n) { if (b) b.remove(); return; }
    if (!b) { b = document.createElement('span'); b.className = 'cnt hot'; btn.appendChild(b); }
    b.textContent = String(n);
    b.setAttribute('aria-label', `${n} განსახილველი შემთხვევა`);
  }
  function later() {                                  // ერთადერთი ტაიმერი; ფარულ ჩანართზე — არცერთი
    if (timer) { clearTimeout(timer); timer = null; }
    if (!document.hidden) timer = setTimeout(() => { timer = null; refresh(true); }, EVERY);
  }
  function refresh(stuck) {
    if (document.hidden) return Promise.resolve();    // ფარულ ჩანართზე — არა; დაბრუნებისას visibilitychange
    if (inflight && !stuck) { if (!timer) later(); return inflight; }   // უკვე მიმდინარეობს — იგივე მოთხოვნა
    if (ctl) ctl.abort();                             // გაჭედილი მოთხოვნა უქმდება — აქტიური ყოველთვის მაქსიმუმ ერთია
    const my = ++seq;
    ctl = typeof AbortController === 'function' ? new AbortController() : null;
    later();                                          // სათადარიგო: თუ პასუხი არ მოვა, შემდეგი ტიკი ახალს დაიწყებს
    const p = fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' },
                           signal: ctl ? ctl.signal : undefined })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (my === seq && d && d.available) show(d.pending); })
      .catch(() => { /* ქსელი — შემდეგ ჯერზე */ })
      .then(() => {
        if (my !== seq) return;                       // დაგვიანებული პასუხი — ახალი მოთხოვნა უკვე მიმდინარეობს
        inflight = null;
        ctl = null;
        later();                                      // შემდეგი — პასუხიდან 5 წთ-ში (შეცდომისასაც — ერთხელ)
      });
    inflight = p;
    return p;
  }
  // ჩანართზე დაბრუნება: მხოლოდ მაშინ, თუ ტაიმერი ფარულ ჩანართზე ამოიწურა (სხვაგვარად გრაფიკი ისედაც ცოცხალია)
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !timer) refresh(false); });
  later();                                            // გვერდის გახსნისას რიცხვი სერვერიდან მოდის — პირველი შემოწმება 5 წთ-ში
})();
