// Targeted drawer races. Node's VM runs the application code with a synthetic DOM and deferred HTTP replies.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const app = fs.readFileSync(path.join(__dirname, '..', '..', 'app', 'static', 'js', 'app.js'), 'utf8');
const drawer = app.slice(app.indexOf('  const esc = function (s)'), app.indexOf('  function drawZoneMap(el)'));
const page = 'https://synthetic.example/field?tab=disagree';
const flush = () => new Promise((resolve) => setImmediate(resolve));

function scene() {
  const listeners = {}, requests = [], pages = new Map();
  let panel, buttons, retry;
  const node = () => ({
    attrs: {}, dataset: {}, value: '', classList: { add() {}, replace() {} },
    isConnected: true, offsetParent: {},
    setAttribute(k, v) { this.attrs[k] = v; },
    getAttribute(k) { return this.attrs[k]; },
    contains() { return false; }, querySelector() { return null; },
    querySelectorAll() { return []; }, focus() {}, getClientRects() { return [1]; },
    closest() { return null; },
    cloneNode() { return Object.assign(node(), { value: this.value, dataset: { ...this.dataset } }); },
  });
  const results = node(), tabs = node(), nav = node();
  nav.attrs.href = '/field';
  Object.defineProperty(results, 'innerHTML', {
    get() { return this.html; },
    set(html) {
      this.html = html;
      (buttons || []).forEach((b) => { b.isConnected = false; b.offsetParent = null; });
      buttons = html.split(',').filter(Boolean).map((id) => {
        const b = node();
        b.dataset.peek = '/items/' + id;
        b.closest = (s) => s === 'tr' ? { querySelector: () => ({ getAttribute: () => b.dataset.peek + '?back=%2Ffield%3Ftab%3Ddisagree' }) } : null;
        return b;
      });
    },
  });
  results.innerHTML = '1,2,3,4';
  results.before = (n) => { retry = n; };
  tabs.innerHTML = nav.innerHTML = '4';
  const document = {
    activeElement: node(),
    body: { append(_scrim, d) { panel = d; } },
    addEventListener(k, fn) { (listeners[k] ||= []).push(fn); },
    getElementById(k) { return k === 'results' ? results : node(); },
    querySelector(k) { return k === '.wtabs' ? tabs : null; },
    querySelectorAll(k) { return k === '[data-peek]' ? buttons : k === '.nav-item[href]' ? [nav] : []; },
    createElement(tag) {
      const d = node();
      d.handlers = {};
      d.addEventListener = (k, fn) => { d.handlers[k] = fn; };
      d.remove = () => { if (retry === d) retry = null; };
      if (tag === 'div') {
        const b = node();
        b.addEventListener = (_event, fn) => { b.click = fn; };
        d.querySelector = () => b;
      }
      if (tag === 'aside') {
        Object.defineProperty(d, 'innerHTML', { set(html) {
          const head = node(), body = node(), foot = node(), link = node(), actions = [];
          const order = [link];
          link.attrs.href = /<div class="drawer-foot"><a[^>]*href="([^"]+)"/.exec(html)[1];
          body.before = (n) => { retry = n; };
          link.after = (b) => { order.splice(order.indexOf(link) + 1, 0, b); actions.push(b); };
          link.before = (...nodes) => { order.splice(order.indexOf(link), 0, ...nodes); actions.push(...nodes); };
          d.actionOrder = order;
          foot.querySelector = () => link;
          foot.querySelectorAll = () => actions;
          d.form = null;
          d.head = head;
          d.body = body;
          d.actions = actions;
          d.querySelector = (q) => ({ '.drawer-head .grow': head, '.drawer-body': body, '.drawer-foot': foot }[q] || node());
        } });
        d.insertBefore = (form) => { d.form = form; };
      }
      return d;
    },
  };
  function fetch(url, options) {
    return new Promise((resolve) => {
      requests.push({
        url, method: options.method || 'GET', body: options.body?.data,
        reply(parsed, status = 200, finalUrl = url) {
          const key = String(pages.size);
          pages.set(key, parsed);
          resolve({ ok: status < 400, status, url: finalUrl, text: () => Promise.resolve(key) });
        },
      });
    });
  }
  const context = {
    document, window: {}, location: { href: page, pathname: '/field', search: '?tab=disagree' },
    fetch, URL, URLSearchParams, CSS: { escape: String }, setTimeout() {},
    FormData: class {
      constructor(form) { this.data = Object.fromEntries([...form.innerHTML.matchAll(/name="([^"]+)" value="([^"]*)"/g)].map((m) => [m[1], m[2]])); }
      set(key, value) { this.data[key] = value; }
    },
    DOMParser: class { parseFromString(key) { return pages.get(key); } },
  };
  vm.runInNewContext(drawer, context);
  const click = (selector, target) => listeners.click[0]({
    target: { closest: (s) => s === selector ? target : null }, preventDefault() {}, stopPropagation() {},
  });
  function card(id, label = 'Synthetic ' + id, editable = true) {
    const form = node(), approve = node(), reject = node();
    form.attrs.action = '/items/' + id + '/action';
    approve.value = 'manager_approve';
    reject.value = 'manager_reject';
    form.querySelector = (q) => ({
      'button[value="manager_approve"]': approve, 'button[value="manager_reject"]': reject, 'input[name="version"]': { value: '3' },
    }[q] || null);
    return {
      querySelector: (q) => q === '.page-head' ? { querySelector: (s) => s === 'h1' ? { childNodes: [{ textContent: label }] } : null } : null,
      querySelectorAll: (q) => editable && q.startsWith('form') ? [form] : [],
    };
  }
  const list = (ids) => ({
    getElementById: () => ({ innerHTML: ids.join(',') }), querySelector: () => ({ innerHTML: String(ids.length) }),
  });
  const request = (url, method = 'GET', at = -1) => requests.filter((r) => r.url === url && r.method === method).at(at);
  return {
    page, request, requests, list, card, panel: () => panel,
    state: () => [results.innerHTML, tabs.innerHTML, nav.innerHTML], retry: () => retry,
    open(id) { click('[data-peek]', buttons.find((b) => b.dataset.peek === '/items/' + id)); },
    close() { click('[data-dclose]', {}); },
    move(step) { click('[data-dmove]', { dataset: { dmove: String(step) } }); },
    save() { panel.form.handlers.submit({ preventDefault() {}, submitter: panel.actions.find((b) => b.value === 'manager_approve') }); },
    async openCard(id) { this.open(id); request('/items/' + id).reply(card(id)); await flush(); },
  };
}

test('a late peek response cannot overwrite another operation or reopen a closed drawer', async () => {
  const h = scene();
  h.open(1);
  const older = h.request('/items/1');
  await h.openCard(2);
  older.reply(null, 503);
  await flush();
  assert.ok(!h.panel().body.innerHTML.includes('503'));

  h.open(1);
  const sameItem = h.request('/items/1');
  h.close();
  await h.openCard(1);
  sameItem.reply(h.card(1, 'Superseded operation'));
  await flush();
  assert.ok(h.panel().head.innerHTML.includes('Synthetic 1'));
  h.open(3);
  h.close();
  h.request('/items/3').reply(h.card(3));
  await flush();
  assert.equal(h.panel().form, null);
});

test('late list replies cannot roll back current rows or counters and retry is GET-only', async () => {
  const h = scene();
  await h.openCard(1);
  h.save();
  h.request('/items/1/action', 'POST').reply(null, 200, h.page + '&ok=A');
  await flush();
  const older = h.request(h.page);
  await h.openCard(2);
  h.save();
  h.request('/items/2/action', 'POST').reply(null, 200, h.page + '&ok=B');
  await flush();
  h.request(h.page).reply(h.list([3, 4]));
  await flush();
  older.reply(h.list([2, 3, 4]));
  await flush();
  assert.deepEqual(h.state(), ['3,4', '2', '2']);

  await h.openCard(3);
  h.save();
  h.request('/items/3/action', 'POST').reply(null, 200, h.page + '&ok=C');
  await flush();
  h.request(h.page).reply(null, 503);
  await flush();
  assert.deepEqual(h.state(), ['3,4', '2', '2']);
  assert.ok(h.retry());
  h.retry().querySelector('button').click();
  h.request(h.page).reply(h.list([4]));
  await flush();
  assert.deepEqual(h.state(), ['4', '1', '1']);
  assert.equal(h.retry(), null);
  assert.equal(h.requests.filter((r) => r.method === 'POST').length, 3);
});

test('arrow navigation follows current item IDs and the gap left by a removed item', async () => {
  const h = scene();
  await h.openCard(1);
  h.save();
  await h.openCard(2);
  h.request('/items/1/action', 'POST').reply(null, 200, h.page + '&ok=A');
  await flush();
  h.request(h.page).reply(h.list([2, 3, 4]));
  await flush();
  h.move(1);
  assert.equal(h.requests.at(-1).url, '/items/3');
  h.request('/items/3').reply(h.card(3));
  await flush();
  h.move(-1);
  assert.equal(h.requests.at(-1).url, '/items/2');
  h.request('/items/2').reply(h.card(2));
  await flush();
  h.save();
  h.request('/items/2/action', 'POST').reply(null, 200, h.page + '&ok=B');
  await flush();
  h.request(h.page).reply(h.list([3, 4]));
  await flush();
  h.request('/items/2').reply(h.card(2, 'Synthetic 2', false));
  await flush();
  h.move(1);
  assert.equal(h.requests.at(-1).url, '/items/3');
});

test('quick actions match the footer order, approve without a comment and link back to the full card', async () => {
  const h = scene();
  await h.openCard(1);
  const pane = h.panel();
  const [approve, back, open] = pane.actionOrder;
  assert.equal(approve.value, 'manager_approve');
  assert.equal(back.href, '/items/1?back=%2Ffield%3Ftab%3Ddisagree#c-m');
  assert.equal(open.getAttribute('href'), '/items/1?back=%2Ffield%3Ftab%3Ddisagree');
  assert.equal(h.requests.filter((r) => r.method === 'POST').length, 0);
  h.save();
  assert.deepEqual(h.request('/items/1/action', 'POST').body, { version: '3', action: 'manager_approve' });

  const focusCode = app.slice(app.indexOf('  if (location.hash'), app.indexOf('  // ── ჩეკბოქსი'));
  const calls = [];
  const comment = { focus: (o) => calls.push(o.preventScroll), scrollIntoView: (o) => calls.push(o.block) };
  vm.runInNewContext(focusCode, {
    location: { hash: new URL(back.href, page).hash },
    document: { getElementById: (id) => id === 'c-m' ? comment : null },
  });
  assert.deepEqual(calls, [true, 'center']);
});
