/* /help: თემის არჩევა და ვიდეოს ნაწილზე გადასვლა. დაკვრას, ხმას, სუბტიტრებსა და სრულ ეკრანს ბრაუზერის პლეერი მართავს. */
(function () {
  'use strict';
  var box = document.querySelector('[data-hv]');
  if (!box) return;
  var player = box.querySelector('[data-hv-player]'), track = box.querySelector('[data-hv-track]');
  var title = box.querySelector('[data-hv-title]'), desc = box.querySelector('[data-hv-desc]');
  var items = [].slice.call(box.querySelectorAll('[data-hv-item]'));
  var showCaptions = function () { if (player.textTracks[0]) player.textTracks[0].mode = 'showing'; };
  var whenReady = function (fn) { if (player.readyState >= 1) fn(); else player.addEventListener('loadedmetadata', fn, { once: true }); };

  items.forEach(function (a) {
    a.addEventListener('click', function (e) {
      e.preventDefault();
      if (a.getAttribute('aria-current')) return;
      items.forEach(function (x) { x.removeAttribute('aria-current'); });
      a.setAttribute('aria-current', 'true');
      var file = a.dataset.file;
      player.src = '/help/video/' + file + '.mp4';
      if (track) track.src = '/help/video/' + file + '.vtt';
      player.load();
      title.textContent = a.dataset.title;
      desc.textContent = a.dataset.desc;
      box.querySelectorAll('[data-hv-chapters]').forEach(function (o) { o.hidden = o.dataset.hvChapters !== file; });
      whenReady(showCaptions);
    });
  });
  box.addEventListener('click', function (e) {
    var b = e.target.closest('[data-hv-seek]');
    if (!b) return;
    var go = function () { player.currentTime = parseFloat(b.dataset.hvSeek) || 0; player.play().catch(function () {}); };
    whenReady(go);
  });
  whenReady(showCaptions);
})();
