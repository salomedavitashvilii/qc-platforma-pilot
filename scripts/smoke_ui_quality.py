# -*- coding: utf-8 -*-
"""UI Quality Gate: real browser walk over every page each role can reach, on a running demo server.

It does not rely on a page list: it follows the links each role really sees, so a new page is checked automatically.
For each distinct page (ids in the address count as one) and each width and theme it checks: server errors, browser
errors, horizontal overflow, cut text, missing names on controls, missing labels on fields, touch size on phones,
heading order, contrast, broken internal links, and words that must not reach a user (None, undefined, localhost...).

    python scripts/smoke_ui_quality.py --base http://127.0.0.1:8200 --out ui-quality.json

Needs Playwright with Edge or Chromium (not in requirements.txt: a QA tool). Demo login only (QCP_DEMO_LOGIN=1).
Never point it at Production. Exit code 1 when a P0/P1 rule fails."""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from urllib.parse import urljoin, urlparse

ROLES = ("admin", "qc_operator", "qc_manager", "field_manager", "surveyor", "coordinator", "head_of_service")
WIDTHS = ((1920, 1080, False), (1440, 900, False), (1366, 768, False), (768, 1024, True), (390, 844, True), (360, 740, True))
SKIP = re.compile(r"/admin/emails/\d|/logout|/export|\.xlsx|\.csv|\.pdf|/static/|/login|/auth/|map\.json|/api/|/print|mailto:|tel:|/download")
# Words that are a bug on screen. Case-sensitive on purpose: "None" is a bug, "none" in a class name is not on screen.
BAD_TEXT = re.compile(r"\b(None|undefined|NaN|null|Traceback|TODO|FIXME|lorem)\b|\?\?\?\?|�|\{\{|\{%")
LOCAL_TEXT = re.compile(r"localhost|127\.0\.0\.1")

PAGE_CHECK = r"""() => {
  const out = {};
  const de = document.documentElement;
  out.overflow = de.scrollWidth - de.clientWidth;
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); if (r.width <= 0 || r.height <= 0 || s.visibility === 'hidden' || s.display === 'none') return false; for (let d = e.closest('details:not([open])'); d; d = d.parentElement && d.parentElement.closest('details:not([open])')) { if (!(e.closest('summary') && d.contains(e.closest('summary')) && e.closest('summary').parentElement === d)) return false; } return true; };
  const nameOf = e => (e.getAttribute('aria-label') || e.getAttribute('title') || e.innerText || e.value || (e.querySelector('img[alt]') || {}).alt || '').trim();
  out.unnamed = [...document.querySelectorAll('button, a[href], [role=button]')].filter(e => vis(e) && !nameOf(e) && !e.closest('.leaflet-container')).map(e => e.outerHTML.slice(0, 90));
  out.unlabeled = [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')].filter(e => vis(e) && !e.labels?.length && !e.getAttribute('aria-label') && !e.getAttribute('aria-labelledby')).map(e => e.outerHTML.slice(0, 90));
  out.h1 = [...document.querySelectorAll('h1')].filter(vis).length;
  let last = 0; out.headingJump = [];
  for (const h of document.querySelectorAll('main h1, main h2, main h3, main h4, main h5')) { if (!vis(h)) continue; const n = +h.tagName[1]; if (last && n > last + 1) out.headingJump.push(h.tagName + ' after H' + last + ': ' + h.innerText.slice(0, 40)); last = n; }
  out.small = [];
  if (window.matchMedia('(pointer: coarse)').matches) {
    for (const e of document.querySelectorAll('main a[href], main button, main select, main input:not([type=hidden]), main summary, header button, header a[href]')) {
      if (!vis(e) || e.closest('.leaflet-container') || e.closest('p, li, td') && e.tagName === 'A' && getComputedStyle(e).display === 'inline') continue;
      const r = e.getBoundingClientRect(); const min = (e.type === 'checkbox' || e.type === 'radio') ? 16 : 44;
      if (r.height < min - 1) out.small.push(e.tagName + ':' + (e.innerText || e.name || e.id || '').trim().slice(0, 30) + ' ' + Math.round(r.height));
    }
  }
  out.cut = [];
  for (const e of document.querySelectorAll('main *')) {
    if (!e.childNodes.length || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    if (!vis(e) || e.closest('.leaflet-container, .table-wrap, code, pre, .sr, .sr-only') || getComputedStyle(e).clip !== 'auto') continue;
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (r.right > de.clientWidth + 1) out.cut.push('past edge: ' + e.innerText.slice(0, 40));
    else if (s.overflowX !== 'visible' && s.textOverflow !== 'ellipsis' && s.webkitLineClamp === 'none' && e.scrollWidth > e.clientWidth + 1) out.cut.push('clipped: ' + e.innerText.slice(0, 40));
  }
  // A word broken into a thin column: no overflow, yet unreadable. More lines than words means a word was split.
  out.crushed = [];
  for (const e of document.querySelectorAll('main *')) {
    const nodes = [...e.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim().length >= 5);
    if (nodes.length !== 1 || !vis(e) || e.closest('.leaflet-container') || /\S{28,}/.test(nodes[0].textContent)) continue;   // a long id may wrap
    const words = nodes[0].textContent.trim().split(/\s+/).length, range = document.createRange(); range.selectNodeContents(nodes[0]);
    const lines = new Set([...range.getClientRects()].map(r => Math.round(r.top))).size;
    if (lines > words) out.crushed.push(lines + ' lines, ' + Math.round(e.getBoundingClientRect().width) + 'px: ' + nodes[0].textContent.trim().slice(0, 40));
  }
  function rgb(c) { const k = c.startsWith('color(') ? 255 : 1; const m = c.replace(/^color\(\w+/, '').match(/[\d.]+/g).map(Number); return m.length < 3 ? null : { r: m[0] * k, g: m[1] * k, b: m[2] * k, a: m[3] === undefined ? 1 : m[3] }; }
  function L(c) { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }; return .2126 * f(c.r) + .7152 * f(c.g) + .0722 * f(c.b); }
  function bgOf(e) { for (; e; e = e.parentElement) { const s = getComputedStyle(e); if (s.backgroundImage !== 'none') return null; const c = rgb(s.backgroundColor); if (c && c.a === 1) return c; if (c && c.a > 0) return null; } return { r: 255, g: 255, b: 255, a: 1 }; }
  out.contrast = []; const seen = new Set();
  for (const e of document.querySelectorAll('main *, .topbar *')) {
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) || !vis(e) || e.closest('.leaflet-container, option, [disabled]')) continue;
    const s = getComputedStyle(e), fg = rgb(s.color), bg = bgOf(e);
    if (!fg || !bg || fg.a < 1 || +s.opacity < 1) continue;
    const a = L(fg), b = L(bg), ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05), big = parseFloat(s.fontSize) >= 24;
    if (ratio < (big ? 3 : 4.5)) { const k = e.className + '|' + s.color + '|' + s.backgroundColor; if (!seen.has(k)) { seen.add(k); out.contrast.push(ratio.toFixed(2) + ' ' + e.tagName + '.' + String(e.className).slice(0, 30) + ': ' + e.innerText.slice(0, 30)); } }
  }
  out.text = document.body.innerText;
  out.links = [...document.querySelectorAll('a[href], tr[data-href]')].filter(vis).map(a => a.getAttribute('href') || a.dataset.href);
  out.title = document.title;
  out.empty_tables = [...document.querySelectorAll('table tbody')].filter(t => vis(t) && !t.rows.length).length;
  return out;
}"""


def pattern(path):
    p = urlparse(path)
    clean = re.sub(r"pqv1-[0-9a-f]+", "{vid}", re.sub(r"/\d+", "/{id}", p.path))
    keys = sorted(k.split("=")[0] for k in p.query.split("&") if k and k.split("=")[0] not in ("page", "v_page"))
    return clean + ("?" + "&".join(keys) if keys else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", default="ui-quality.json")
    ap.add_argument("--max-pages", type=int, default=120)
    ap.add_argument("--users", help="JSON file: {role: user_id}")
    ap.add_argument("--quick", action="store_true", help="only 1366 and 390")
    ap.add_argument("--extra", help="JSON file: {role: [paths]} for pages reached only through JavaScript")
    a = ap.parse_args()
    if not re.match(r"https?://(127\.0\.0\.1|localhost)", a.base):
        sys.exit("Only a local demo server: this tool logs in with demo users.")
    from playwright.sync_api import sync_playwright
    users = json.load(open(a.users, encoding="utf-8"))
    extra = json.load(open(a.extra, encoding="utf-8")) if a.extra else {}
    problems, pages = [], defaultdict(set)
    def add(rule, level, role, where, detail=""):
        problems.append(dict(rule=rule, level=level, role=role, page=where, detail=str(detail)[:200]))
    latin = Counter()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge", headless=True)
        for role in ROLES:
            if role not in users:
                continue
            cx = b.new_context(viewport=dict(width=1366, height=768))
            cx.request.post(a.base + "/login/demo", form=dict(user_id=str(users[role]), role=role, next="/"), headers=dict(origin=a.base), max_redirects=0)
            pg = cx.new_page()
            todo, done, urls = ["/"] + extra.get(role, []), set(), {}
            while todo and len(done) < a.max_pages:
                path = todo.pop(0)
                pat = pattern(path)
                if pat in done or SKIP.search(path):
                    continue
                done.add(pat)
                try:
                    r = pg.goto(a.base + path, wait_until="load", timeout=30000)
                except Exception as e:
                    add("navigation", "P1", role, pat, e); continue
                if r is None:
                    continue
                if r.status >= 500:
                    add("server_error", "P0", role, pat, r.status); continue
                if r.status in (403, 404):
                    if path != "/" and path not in extra.get(role, []):
                        add("broken_link", "P1", role, pat, r.status)
                    continue
                if "text/html" not in (r.headers.get("content-type") or ""):
                    continue
                urls[pat] = path; pages[role].add(pat)
                d = pg.evaluate(PAGE_CHECK)
                for link in d["links"]:
                    u = urlparse(urljoin(a.base + path, link))
                    if u.netloc == urlparse(a.base).netloc and u.fragment == "" or u.path:
                        q = u.path + ("?" + u.query if u.query else "")
                        if u.netloc == urlparse(a.base).netloc and pattern(q) not in done:
                            todo.append(q)
            for pat, path in urls.items():
                for w, h, touch in [x for x in WIDTHS if not a.quick or x[0] in (1366, 390)]:
                    for theme in (("light", "dark") if w in (1366, 390) else ("light",)):
                        c2 = b.new_context(viewport=dict(width=w, height=h), has_touch=touch, is_mobile=touch)
                        c2.add_cookies(cx.cookies())
                        c2.add_init_script("try{localStorage.setItem('qcp.theme','%s')}catch(e){}" % theme)
                        pg2 = c2.new_page(); errs = []
                        pg2.on("console", lambda m: errs.append(m.text) if m.type == "error" and "ERR_" not in m.text and "Failed to load" not in m.text else None)
                        pg2.on("pageerror", lambda e: errs.append(str(e)))
                        try:
                            pg2.goto(a.base + path, wait_until="load", timeout=30000)
                            pg2.add_style_tag(content="*{transition:none!important;animation:none!important}")
                        except Exception as e:
                            add("navigation", "P1", role, pat, e); c2.close(); continue
                        pg2.wait_for_timeout(200 if "/stats" in path else 40)
                        d = pg2.evaluate(PAGE_CHECK); tag = f"{w}/{theme}"
                        if errs: add("console", "P1", role, pat, f"{tag} {errs[:2]}")
                        if d["overflow"] > 0: add("overflow", "P1", role, pat, f"{tag} {d['overflow']}px")
                        for x in d["crushed"][:4]: add("crushed_text", "P1", role, pat, f"{tag} {x}")
                        for x in d["cut"][:3]: add("cut_text", "P2", role, pat, f"{tag} {x}")
                        for x in d["small"][:5]: add("touch_target", "P2", role, pat, f"{tag} {x}")
                        for x in d["contrast"][:6]: add("contrast", "P2", role, pat, f"{tag} {x}")
                        if w == 1366 and theme == "light":
                            if d["h1"] != 1: add("h1_count", "P2", role, pat, d["h1"])
                            for x in d["headingJump"][:3]: add("heading_order", "P3", role, pat, x)
                            for x in d["unnamed"][:5]: add("unnamed_control", "P1", role, pat, x)
                            for x in d["unlabeled"][:5]: add("unlabeled_field", "P1", role, pat, x)
                            m = BAD_TEXT.search(d["text"])
                            if m: add("bad_text", "P1", role, pat, m.group(0) + " … " + d["text"][max(0, m.start()-30):m.end()+30])
                            if LOCAL_TEXT.search(d["text"]): add("local_text", "P3", role, pat, "local address on screen")
                            latin.update(re.findall(r"\b[A-Za-z][A-Za-z_-]{2,}\b", d["text"]))
                        c2.close()
            cx.close()
        b.close()
    summary = Counter((x["level"], x["rule"]) for x in problems)
    report = dict(pages={k: sorted(v) for k, v in pages.items()}, unique_pages=len({x for v in pages.values() for x in v}),
                  problems=problems, summary={f"{k[0]} {k[1]}": v for k, v in sorted(summary.items())}, latin_words=latin.most_common(120))
    json.dump(report, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("pages by role:", {k: len(v) for k, v in pages.items()}, "unique:", report["unique_pages"])
    print(json.dumps(report["summary"], ensure_ascii=False, indent=0))
    sys.exit(1 if any(x["level"] in ("P0", "P1") for x in problems) else 0)


if __name__ == "__main__":
    main()
