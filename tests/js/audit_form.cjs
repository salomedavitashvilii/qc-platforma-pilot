// Runs the real app/static/js/audit.js on the real form markup (a JSON tree from tests/test_audit_form_js.py), without a browser.
// stdin: {tree, actions} → stdout: {sent: [[name, value], …] | null, href: string | null, seen: {…}}
'use strict';
const fs = require('fs'), path = require('path'), vm = require('vm');
const { tree, actions } = JSON.parse(fs.readFileSync(0, 'utf8'));

const camel = (s) => s.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
const kebab = (s) => s.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase());

class El {
  constructor(tag, attrs = {}) {
    Object.assign(this, { tag, attrs: { ...attrs }, children: [], parentNode: null, on: {}, own: '', live: null, badInput: false });
    this.dataset = new Proxy({}, {
      get: (_, k) => this.attrs['data-' + kebab(String(k))],
      set: (_, k, v) => { this.attrs['data-' + kebab(String(k))] = String(v); return true; },
    });
    this.classList = { toggle: (c, want) => {
      const set = new Set(this.className.split(/\s+/).filter(Boolean));
      if (want) set.add(c); else set.delete(c);
      this.className = [...set].join(' ');
    } };
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  get id() { return this.attrs.id || ''; } set id(v) { this.attrs.id = v; }
  get className() { return this.attrs.class || ''; } set className(v) { this.attrs.class = v; }
  get type() { return this.attrs.type || ''; } set type(v) { this.attrs.type = v; }
  get hidden() { return 'hidden' in this.attrs; } set hidden(v) { if (v) this.attrs.hidden = ''; else delete this.attrs.hidden; }
  get text() { return this.textContent.trim(); }
  get textContent() { return this.own + this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this.children = []; this.own = String(v); }
  get options() { return this.all().filter((e) => e.tag === 'option'); }
  get selectedIndex() { return this.options.indexOf(this.live || this.options.find((o) => 'selected' in o.attrs) || this.options[0]); }
  get defaultValue() { return this.attrs.value || ''; }
  clean(v) {                                                   // the value a browser keeps for this type
    if (this.type === 'date') return /^\d{4}-\d{2}-\d{2}$/.test(v) && !isNaN(Date.parse(v)) ? v : '';
    return this.type === 'hidden' ? v : v.replace(/[\r\n]/g, '');
  }
  get value() {
    if (this.tag === 'select') return this.options[this.selectedIndex].value;
    if (this.tag === 'option') return 'value' in this.attrs ? this.attrs.value : this.text;
    return this.live === null ? this.clean(this.defaultValue) : this.live;
  }
  set value(v) {
    if (this.tag === 'select') { const o = this.options.find((x) => x.value === v); if (!o) throw new Error('no option ' + v); this.live = o; } else {
      this.live = this.clean(String(v)); this.badInput = false;
    }
  }
  append(...els) { els.forEach((e) => this.insertBefore(e, null)); }
  insertBefore(e, ref) {
    if (e.parentNode) e.parentNode.children.splice(e.parentNode.children.indexOf(e), 1);
    e.parentNode = this;
    this.children.splice(ref ? this.children.indexOf(ref) : this.children.length, 0, e);
  }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  is(sel) {                                                    // „tag.class[attr=value]“, descendants by a space
    const parts = sel.trim().split(/\s+/), last = parts.pop();
    const ok = (last.match(/[.#]?[\w-]+|\[[^\]]+\]/g) || []).every((p) => {
      if (p[0] === '.') return this.className.split(/\s+/).includes(p.slice(1));
      if (p[0] === '#') return this.id === p.slice(1);
      if (p[0] === '[') { const [k, v] = p.slice(1, -1).split('='); return k in this.attrs && (v === undefined || this.attrs[k] === v); }
      return this.tag === p;
    });
    return ok && (!parts.length || !!(this.parentNode && this.parentNode.closest(parts.join(' '))));
  }
  closest(sel) { let e = this; while (e && !e.is(sel)) e = e.parentNode; return e; }
  querySelectorAll(sel) { return this.all().filter((e) => e.is(sel)); }
  addEventListener(type, fn) { (this.on[type] = this.on[type] || []).push(fn); }
  fire(type, more = {}) {
    const e = { type, target: this, defaultPrevented: false, stopped: false, preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this.stopped = true; }, ...more };
    for (let n = this; n && !e.stopped; n = n.parentNode) (n.on[type] || []).forEach((fn) => fn(e));
    return e;
  }
  select() {} scrollIntoView() {}
  requestSubmit() {
    const controls = this.all().filter((e) => ['input', 'select'].includes(e.tag) && e.attrs.name);
    if (controls.some((e) => e.badInput)) return;              // native validation stops a half-typed date
    const formData = new FormData();
    controls.forEach((e) => formData.append(e.attrs.name, e.value));
    this.fire('formdata', { formData });
    out.sent = [...formData.entries()];
  }
}

const out = { sent: null, href: null, seen: {} };
const build = (n) => { const e = new El(n.tag, n.attrs); e.own = n.text || ''; n.children.forEach((c) => e.append(build(c))); return e; };
const root = new El('#document'); root.append(build(tree));
const byId = (id) => root.all().find((e) => e.id === id) || null;
const document = { getElementById: byId, createElement: (t) => new El(t), querySelectorAll: (s) => root.querySelectorAll(s),
  addEventListener: (t, fn) => root.addEventListener(t, fn) };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../app/static/js/audit.js'), 'utf8'),
  { document, window: { FormDataEvent: function () {} } });

const form = byId('aud-form');
const ACT = {
  set: (id, v) => { byId(id).value = v; },                     // a date or text typed, an option chosen
  half: (id) => { const e = byId(id); e.live = ''; e.badInput = true; },
  quick: (key) => {
    const a = root.querySelectorAll('.aud-quick a').find((x) => x.dataset.range === key), e = a.fire('click');
    if (!e.defaultPrevented) out.href = a.attrs.href;
  },
  submit: () => form.requestSubmit(),
  focus: (id) => { byId(id).fire('focus'); byId(id).fire('click'); },
  type: (id, v) => { byId(id).value = v; byId(id).fire('input'); },
  key: (id, key) => { byId(id).fire('keydown', { key }); },
  blur: (id) => { byId(id).fire('blur'); },
  mouse: (id, text) => { byId(id + '-list').querySelectorAll('[role=option]').find((o) => o.textContent.includes(text)).fire('mousedown'); },
};
actions.forEach(([name, ...args]) => ACT[name](...args));
['af-from', 'af-to', 'af-q', 'af-user'].forEach((id) => { out.seen[id] = byId(id).value; });
process.stdout.write(JSON.stringify(out));
