/* სტატისტიკა — სექციების აკეცვა / გაშლა (2026-12-10). stats.js-ის ლოგიკას არ ცვლის: მხოლოდ კლასი DOM-ზე.
   მდგომარეობა — localStorage, როლის მიხედვით. ფილტრები და KPI ყოველთვის ჩანს. */
(function () {
  'use strict';
  const root = document.getElementById('stats-root');
  if (!root) return;
  const ROLE = root.dataset.role || '';
  const KEY = `qcp-stats-layout:v1:${ROLE}`;
  // ნაგულისხმევად აკეცილი; დანარჩენი (შედეგები, QC ოპერატორები, შემოწმებული პასუხები, კოდები, ამზომველები) — ღია
  const COLLAPSED = ['reports', 'managers', 'teams', 'zones', 'restricted-sec', 'restricted'];
  let st = { col: {} };
  try { const s = JSON.parse(localStorage.getItem(KEY) || 'null'); if (s && typeof s === 'object' && s.col) st = { col: s.col }; } catch (e) { /* ცარიელი */ }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) { /* private mode */ } };
  const resize = () => setTimeout(() => window.dispatchEvent(new Event('resize')), 30);

  const secs = Array.from(root.querySelectorAll('section.sec'));
  const keyOf = (s, i) => s.id || s.dataset.sec || `sec-${i}`;
  const CHEV = '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
  const isCol = (s, k) => (k in st.col ? !!st.col[k] : COLLAPSED.includes(s.id) || COLLAPSED.includes(s.dataset.sec));
  function apply(s, k) {
    const c = isCol(s, k); s.classList.toggle('is-col', c);
    const b = s.querySelector('.sec-tg'); if (b) b.setAttribute('aria-expanded', String(!c));
  }
  secs.forEach((s, i) => {
    const k = keyOf(s, i), h2 = s.querySelector('.sec-head h2');
    if (!h2) return;
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'sec-tg'; b.innerHTML = CHEV;
    Array.from(h2.childNodes).forEach((n) => { if (!(n.nodeType === 1 && n.classList.contains('sec-tools'))) b.appendChild(n); });
    h2.insertBefore(b, h2.firstChild);
    b.addEventListener('click', () => { st.col[k] = !s.classList.contains('is-col'); save(); apply(s, k); if (!st.col[k]) resize(); });
    apply(s, k);
  });

  const bar = document.createElement('div'); bar.className = 'sec-layout';
  bar.innerHTML = '<button type="button" data-l="open">ყველას გაშლა</button><button type="button" data-l="close">ყველას აკეცვა</button><button type="button" data-l="reset">ნაგულისხმევი განლაგება</button>';
  const first = secs[0]; if (first) first.parentNode.insertBefore(bar, first);
  bar.addEventListener('click', (e) => {
    const b = e.target.closest('[data-l]'); if (!b) return;
    if (b.dataset.l === 'reset') st = { col: {} };
    else secs.forEach((s, i) => { st.col[keyOf(s, i)] = b.dataset.l === 'close'; });
    save(); secs.forEach((s, i) => apply(s, keyOf(s, i))); resize();
  });
})();
