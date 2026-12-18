/* Admin · აუდიტის ჟურნალი (admin/audit.html): სწრაფი პერიოდი, მომხმარებლის ძებნა, დეტალის გაშლა.
   ფილტრავს სერვერი; JS-ის გარეშე ფორმა, ბმულები და ჩვეულებრივი select ისევ მუშაობს. */
(function () {
  'use strict';
  var form = document.getElementById('aud-form');

  // სწრაფი პერიოდი: ფორმის დანარჩენი ველები (გაუგზავნელიც) რჩება. იგზავნება მხოლოდ სახელი (range=today) და არა თარიღი —
  // დღეს სერვერი ითვლის თბილისის დროით, ამიტომ შუაღამის შემდეგ ღიად დარჩენილი გვერდიც სწორ დღეს აჩვენებს.
  // ძველ ბრაუზერში (formdata / requestSubmit არ აქვს) მუშაობს ჩვეულებრივი ბმული — ისიც range-ით.
  if (form && form.requestSubmit && 'FormDataEvent' in window) (function () {
    var from = document.getElementById('af-from'), to = document.getElementById('af-to'), picked = '';
    var period = JSON.parse(form.dataset.period);           // როგორც მოვიდა: range / from / to, არავალიდურიც უცვლელად
    form.addEventListener('click', function (e) {
      var a = e.target.closest('.aud-quick a');
      if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      from.value = from.defaultValue; to.value = to.defaultValue;      // ნახევრად აკრეფილი თარიღი გაგზავნას არ აჩერებს
      picked = a.dataset.range;
      form.requestSubmit();
      picked = '';
    });
    form.addEventListener('formdata', function (e) {
      // პერიოდს მხოლოდ მომხმარებელი ცვლის: სწრაფი არჩევანი — მთლიანად; ხელით შეცვლილი თარიღი — სწრაფს თიშავს, მეორე
      // თარიღი რჩება, როგორც ჩანს (არავალიდურს დამალული ველი ინახავს); შეუცვლელი — იგივე იგზავნება, რაც მოვიდა.
      var touched = from.value !== from.defaultValue || to.value !== to.defaultValue;
      if (touched && !picked) { e.formData.delete('range'); return; }
      var next = picked ? { range: picked } : period;
      ['range', 'from', 'to'].forEach(function (k) {
        e.formData.delete(k);
        if (next[k]) e.formData.append(k, next[k]);
      });
    });
  })();

  // ტექნიკური დეტალი — მთელ სიგანეზე, სტრიქონის ქვეშ
  document.addEventListener('click', function (e) {
    var b = e.target.closest('.aud-toggle');
    if (!b) return;
    var row = document.getElementById(b.getAttribute('aria-controls')), open = row.hidden;
    row.hidden = !open;
    b.setAttribute('aria-expanded', open ? 'true' : 'false');
  });

  // მომხმარებლის არჩევა ძებნით: select რჩება ფორმის ველად, ზემოდან — combobox
  document.querySelectorAll('select[data-aud-combo]').forEach(function (sel) {
    var id = sel.id, box = document.createElement('div'), input = document.createElement('input'), list = document.createElement('ul');
    var items = Array.from(sel.options).map(function (o) {
      var sub = o.dataset.sub || '';
      return { value: o.value, text: o.text, sub: sub, key: (o.text + ' ' + sub).toLowerCase() };
    });
    var shown = [], at = -1;
    box.className = 'aud-combo';
    input.type = 'text'; input.id = id; input.autocomplete = 'off'; input.spellcheck = false;
    input.placeholder = 'ყველა';
    input.title = sel.dataset.audCombo;
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false'); input.setAttribute('aria-controls', id + '-list');
    list.id = id + '-list'; list.className = 'aud-list'; list.hidden = true;
    list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'მომხმარებლები');
    sel.id = id + '-value'; sel.hidden = true; sel.dataset.nocount = '1';
    sel.parentNode.insertBefore(box, sel);
    box.append(input, list, sel);

    function label() { return sel.value ? sel.options[sel.selectedIndex].text : ''; }
    function mark(i) {
      at = i;
      Array.from(list.querySelectorAll('[role=option]')).forEach(function (li, n) {
        li.classList.toggle('at', n === i);
        if (n === i) li.scrollIntoView({ block: 'nearest' });
      });
      if (i >= 0) input.setAttribute('aria-activedescendant', id + '-o' + i); else input.removeAttribute('aria-activedescendant');
    }
    function draw(text) {
      var words = text.toLowerCase().split(/\s+/).filter(Boolean);
      shown = items.filter(function (o) { return words.every(function (w) { return o.key.indexOf(w) >= 0; }); });
      list.textContent = '';
      shown.forEach(function (o, i) {
        var li = document.createElement('li'), b = document.createElement('span');
        li.id = id + '-o' + i; li.setAttribute('role', 'option'); li.setAttribute('aria-selected', o.value === sel.value ? 'true' : 'false');
        b.textContent = o.text; li.append(b);
        if (o.sub) { var s = document.createElement('small'); s.textContent = o.sub; li.append(s); }
        list.append(li);
      });
      if (!shown.length) {
        var none = document.createElement('li');
        none.className = 'none'; none.setAttribute('role', 'presentation'); none.textContent = 'ვერ მოიძებნა'; list.append(none);
      }
      mark(words.length && shown.length ? 0 : -1);
    }
    function open(text) {
      draw(text);
      list.hidden = false; input.setAttribute('aria-expanded', 'true');
    }
    function close() {
      list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant');
      at = -1; input.value = label();                       // აურჩეველი ტექსტი არ რჩება — ჩანს ის, რაც გაიგზავნება
    }
    function pick(i) { if (shown[i]) { sel.value = shown[i].value; close(); } }

    input.value = label();
    input.addEventListener('focus', function () { input.select(); });
    input.addEventListener('click', function () { if (list.hidden) open(''); });
    input.addEventListener('input', function () {
      if (!input.value.trim()) sel.value = '';              // ველის გასუფთავება = ყველა
      open(input.value);
    });
    input.addEventListener('blur', close);
    list.addEventListener('mousedown', function (e) {        // blur-მდე
      e.preventDefault();
      var li = e.target.closest('[role=option]');
      if (li) pick(Array.prototype.indexOf.call(list.children, li));
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (list.hidden) { open(''); return; }
        if (shown.length) mark((at + (e.key === 'ArrowDown' ? 1 : at < 0 ? 0 : -1) + shown.length) % shown.length);
      } else if (e.key === 'Enter' && !list.hidden) {
        e.preventDefault();                                 // ღია სიაში Enter ირჩევს, ფორმას არ აგზავნის
        if (at >= 0) pick(at); else close();
      } else if (e.key === 'Escape' && !list.hidden) { e.preventDefault(); e.stopPropagation(); close(); }
    });
  });
})();
