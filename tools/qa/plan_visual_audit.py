"""Visual / functional UI audit of /stats/plan ("დღიური გეგმა") on a synthetic demo database (CI only).

Screenshots go to $OUT (uploaded as a workflow artifact): desktop 1440x900 light + dark, tablet 834x1112,
mobile 390x844 light + dark; the mobile / tablet "filters and sort" block opened; the row modal (#sf-dlg) opened
on desktop and mobile in both themes; one functional save through the modal at the end.

Login: the same demo login as stats_visual_audit.py (QCP_DEMO_LOGIN=1 → POST /login/demo with a QC manager's
user_id from $DB; admin as a fallback). Theme: base.html reads localStorage 'qcp.theme' before first paint and sets
<html data-theme="...">, so an init script stores the theme before the page loads.

Exit code 1 on: page errors / console errors, the list not appearing, the modal not opening (or opening empty),
zero kinds (vacation / sick leave / day off) offered in the modal, the default sort not being date-descending,
or the save not closing the modal. Never touches Render or real data.
"""
import json
import os
import pathlib
import sqlite3
import sys
import time

from playwright.sync_api import sync_playwright

BASE = os.environ["BASE"]
OUT = pathlib.Path(os.environ["OUT"])
OUT.mkdir(parents=True, exist_ok=True)
con = sqlite3.connect(os.environ["DB"])
ZERO_KINDS = ("vacation", "sick_leave", "sick", "day_off")


def uid(role):
    row = con.execute("SELECT u.id FROM users u JOIN user_roles r ON r.user_id=u.id "
                      "WHERE r.role=? AND u.active=1 ORDER BY u.id LIMIT 1", (role,)).fetchone()
    return row and row[0]


ROLE = next((r for r in ("qc_manager", "admin") if uid(r)), None)

OVERFLOW = """() => {
  const vw = document.documentElement.clientWidth, out = [];
  document.querySelectorAll('main *').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width && r.right > vw + 1 && !el.closest('.table-wrap, dialog')) out.push((el.id || el.className || el.tagName).toString().slice(0, 60));
  });
  return { page: document.documentElement.scrollWidth - window.innerWidth, items: out.slice(0, 15) };
}"""

DLG_STATE = """() => {
  const d = document.getElementById('sf-dlg'), r = d ? d.getBoundingClientRect() : null, a = document.activeElement;
  return { open: !!(d && d.open), x: r && Math.round(r.x), y: r && Math.round(r.y), w: r && Math.round(r.width), h: r && Math.round(r.height),
           vw: window.innerWidth, vh: window.innerHeight, title: (document.getElementById('sf-dlg-h') || {}).textContent || '',
           name: (document.getElementById('sf-dlg-name') || {}).textContent || '', day: (document.getElementById('sf-dlg-day') || {}).textContent || '',
           checked: (document.getElementById('sf-dlg-checked') || {}).textContent || '', norm: (document.getElementById('sf-dlg-norm') || {}).textContent || '',
           preview: (document.getElementById('sf-dlg-prev') || {}).textContent || '', focus: a ? (a.id || a.getAttribute('data-case') || a.tagName) : null,
           reasons: d ? Array.from(d.querySelectorAll('#sf-dlg-reason option')).map((o) => o.value) : [] };
}"""

LIST_STATE = """() => ({
  theme: document.documentElement.dataset.theme || 'light',
  sort: Array.from(document.querySelectorAll('#sf-list th[data-col]')).map((th) => [th.dataset.col, th.getAttribute('aria-sort')]),
  rows: document.querySelectorAll('#sf-list tbody [data-case]').length,
  range: (document.getElementById('sf-range') || {}).textContent || '',
  badge: (document.getElementById('sf-pending') || {}).textContent || '',
  view: (document.querySelector('#sf-view [aria-pressed="true"]') || {}).dataset?.v || '',
  manual_open: !!(document.getElementById('p-manual') || {}).open,
  meta: ((document.getElementById('sf-meta') || {}).textContent || '').slice(0, 200),
})"""

report = {"role": ROLE, "errors": [], "warnings": [], "states": {}, "files": []}


def shot(page, name, full=True):
    path = OUT / f"{name}.png"
    page.screenshot(path=str(path), full_page=full)
    report["files"].append(path.name)


def el_shot(page, sel, name):
    loc = page.locator(sel)
    if loc.count() and loc.first.is_visible():
        path = OUT / f"{name}.png"
        loc.first.screenshot(path=str(path))
        report["files"].append(path.name)


def new_page(browser, width, height, theme, tag):
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(BASE + "/") else r.abort())
    ctx.add_init_script(f"try{{localStorage.setItem('qcp.theme','{theme}')}}catch(e){{}}")
    res = ctx.request.post(BASE + "/login/demo", form={"user_id": str(uid(ROLE)), "role": ROLE},
                           headers={"Origin": BASE}, max_redirects=0)
    assert res.status == 303, res.status
    page = ctx.new_page()
    page.on("pageerror", lambda e: report["errors"].append(f"{tag}: pageerror {e}"))
    page.on("console", lambda m: m.type == "error" and "favicon" not in (m.location or {}).get("url", "")
            and report["errors"].append(f"{tag}: console {m.text[:300]}"))
    return ctx, page


def open_plan(page, tag):
    """Open /stats/plan; wait for the shortfall list and for at least one row with a modal button."""
    page.goto(BASE + "/stats/plan")
    try:
        page.wait_for_selector("#sf-card:not([hidden]) #sf-list .sf-t", timeout=120000)
    except Exception:  # noqa: BLE001
        report["errors"].append(f"{tag}: shortfall list did not appear: "
                                f"{page.evaluate(LIST_STATE)}")
        return False
    # the background backfill starts ~30 s after server start and the page re-polls every 20 s
    deadline, switched = time.time() + 300, False
    while time.time() < deadline:
        if page.locator("#sf-list tbody [data-case]").count():
            break
        if not switched and time.time() > deadline - 270:
            page.locator('#sf-view [data-v="all"]').click()
            switched = True
        page.wait_for_timeout(5000)
    page.wait_for_timeout(600)
    st = page.evaluate(LIST_STATE)
    report["states"][f"{tag}-list"] = st
    if st["theme"] != page.evaluate("() => localStorage.getItem('qcp.theme')"):
        report["errors"].append(f"{tag}: theme not applied ({st['theme']})")
    if dict(st["sort"]).get("day") not in (None, "descending"):
        report["errors"].append(f"{tag}: default sort is not date-descending: {st['sort']}")
    if st["manual_open"]:
        report["errors"].append(f"{tag}: the manual adjustment section is open by default")
    if not st["rows"]:
        report["errors"].append(f"{tag}: no shortfall rows with a modal button after waiting: {st}")
        return False
    return True


def open_modal(page, tag, name):
    """Open the modal on the first visible row; screenshot; close with Escape and check focus return."""
    btn = page.locator("#sf-list tbody [data-case]").first
    btn.scroll_into_view_if_needed()
    case_id = btn.get_attribute("data-case")
    btn.click()
    try:
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
    except Exception:  # noqa: BLE001
        report["errors"].append(f"{tag}: modal did not open")
        return False
    page.wait_for_timeout(300)
    st = page.evaluate(DLG_STATE)
    if not (st["name"] and st["day"] and st["norm"]):
        report["errors"].append(f"{tag}: modal opened without case info: {st}")
    bad = [r for r in st["reasons"] if r in ZERO_KINDS]
    if bad:
        report["errors"].append(f"{tag}: zero kinds offered in the modal: {bad}")
    if "no_adjust" not in st["reasons"]:
        report["errors"].append(f"{tag}: 'no_adjust' missing from the modal reasons")
    if st["w"] and (st["x"] < 0 or st["x"] + st["w"] > st["vw"] + 1):
        report["errors"].append(f"{tag}: modal wider than the viewport: {st}")
    chip = page.locator('#sf-dlg-quick [data-q="50"]')
    if chip.is_enabled():
        chip.click()
        page.wait_for_timeout(200)
    st = page.evaluate(DLG_STATE)
    report["states"][f"{tag}-modal"] = st
    if "გეგმა" not in st["preview"]:
        report["errors"].append(f"{tag}: modal preview is empty: {st['preview']!r}")
    shot(page, name, full=False)
    page.keyboard.press("Escape")
    try:
        page.wait_for_selector("#sf-dlg:not([open])", state="attached", timeout=3000)
    except Exception:  # noqa: BLE001
        report["errors"].append(f"{tag}: Escape did not close the modal")
        return True
    page.wait_for_timeout(200)
    focus = page.evaluate("() => document.activeElement && document.activeElement.getAttribute('data-case')")
    if focus != case_id:
        report["warnings"].append(f"{tag}: focus after Escape is on {focus!r}, expected row button {case_id!r}")
    return True


def audit(browser, width, height, theme, dev):
    tag = f"{dev}-{theme}"
    ctx, page = new_page(browser, width, height, theme, tag)
    try:
        if not open_plan(page, tag):
            shot(page, f"{tag}-01-list")
            return
        shot(page, f"{tag}-01-list")
        el_shot(page, "#sf-card", f"{tag}-02-shortfall-card")
        report["states"][f"{tag}-overflow"] = page.evaluate(OVERFLOW)
        if dev in ("tab", "mob"):
            summ = page.locator(".sf-mob > summary")
            if summ.count() and summ.first.is_visible():
                summ.first.click()
                page.wait_for_timeout(300)
                el_shot(page, "#sf-card", f"{tag}-03-filters-open")
                shot(page, f"{tag}-03-filters-open-page", full=False)
                summ.first.click()
            else:
                report["errors"].append(f"{tag}: mobile filters block (.sf-mob) is not visible")
        if dev in ("desk", "mob"):
            open_modal(page, tag, f"{tag}-04-modal")
        # the manual adjustment section (collapsed by default) — opened, for the record
        man = page.locator("#p-manual > summary")
        if dev == "desk" and man.count() and man.first.is_visible():
            man.first.click()
            page.wait_for_timeout(300)
            el_shot(page, "#p-form-card", f"{tag}-05-manual-open")
    finally:
        ctx.close()


def save_check(browser):
    """One save through the modal (desktop, light): the modal closes, the list reloads, sort is kept."""
    tag = "save-desk-light"
    ctx, page = new_page(browser, 1440, 900, "light", tag)
    try:
        if not open_plan(page, tag):
            return
        page.locator('#sf-list th[data-col="checked"] .sf-sort').click()       # non-default sort must survive the save
        page.wait_for_timeout(300)
        before = page.evaluate(LIST_STATE)
        btn = page.locator("#sf-list tbody [data-case]").first
        case_id = btn.get_attribute("data-case")
        btn.click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        reasons = page.eval_on_selector("#sf-dlg-reason", "s => Array.from(s.options).map((o) => o.value)")
        pick = next((r for r in reasons if r and r != "no_adjust"), "no_adjust")
        page.select_option("#sf-dlg-reason", pick)
        if pick != "no_adjust":
            page.fill("#sf-dlg-pct", "50")
        page.wait_for_timeout(200)
        shot(page, f"{tag}-01-before-save", full=False)
        page.locator("#sf-dlg-save").click()
        try:
            page.wait_for_selector("#sf-dlg:not([open])", state="attached", timeout=20000)
        except Exception:  # noqa: BLE001
            msg = page.locator("#sf-dlg-msg").inner_text()
            report["errors"].append(f"{tag}: modal did not close after save: {msg!r}")
            shot(page, f"{tag}-02-save-failed", full=False)
            return
        page.wait_for_selector("#sf-done:not([hidden])", timeout=20000)
        page.wait_for_timeout(1500)
        after = page.evaluate(LIST_STATE)
        report["states"][tag] = {"before": before, "after": after, "case": case_id, "reason": pick,
                                 "done": page.locator("#sf-done").inner_text()}
        if dict(after["sort"]).get("checked") != dict(before["sort"]).get("checked"):
            report["errors"].append(f"{tag}: sort changed after save: {before['sort']} -> {after['sort']}")
        if after["view"] != before["view"]:
            report["errors"].append(f"{tag}: view changed after save: {before['view']} -> {after['view']}")
        try:
            if before["view"] == "pending" and before["badge"] and int(after["badge"] or 0) >= int(before["badge"]):
                report["warnings"].append(f"{tag}: pending badge did not decrease: {before['badge']} -> {after['badge']}")
        except ValueError:
            pass
        shot(page, f"{tag}-02-after-save")
    finally:
        ctx.close()


def replace_check(browser):
    """Codex QA (2026-12-11): any existing adjustment is replaced only after a separate, explicit confirmation bound to
    its current version. Scenarios: A — editing an already reviewed case; B — another manager reviews after the modal
    opened; C — another manager changes it again before the confirmation (→ confirmation asked again)."""
    tag = "replace-desk-light"
    ctx, page = new_page(browser, 1440, 900, "light", tag)
    api = BASE + "/api/stats/plan"
    hdr = {"Origin": BASE}
    CONFIRM = "ჩანაცვლების დადასტურება"

    def rows():
        return page.request.get(api + "/shortfalls").json()["rows"]

    def review_of(cid):
        r = next((x for x in rows() if x["id"] == cid), None)
        return r and r["review"]

    def other(row, pct):                       # „სხვა მენეჯერი“ — პირდაპირ API-ით
        body = {"operators": [row["operator_id"]], "date_from": row["day"], "date_to": row["day"], "reason": PICK[0],
                "pct": pct, "comment": f"other {pct}", "shortfall": row["id"]}
        pv = page.request.post(api + "/preview", data=body, headers=hdr).json()
        ok = page.request.post(api, data={**body, "version": pv["version"], **({"mode": "replace"} if pv["conflicts"] else {})},
                               headers=hdr)
        rv = review_of(row["id"])
        if ok.status != 200 or not rv or rv["pct"] != pct:
            raise RuntimeError(f"other-manager setup failed: {ok.status} {rv}")
        return rv

    def open_case(row):
        page.fill("#sf-q", row["name"])
        page.fill("#sf-from", row["day"])
        page.fill("#sf-to", row["day"])
        page.locator('#sf-view [data-v="all"]').click()
        page.wait_for_timeout(300)
        page.locator(f'#sf-list tbody [data-case="{row["id"]}"]').click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        page.select_option("#sf-dlg-reason", PICK[0])
        page.fill("#sf-dlg-pct", "50")

    def save_expect_confirm(sc, want_id, text):
        page.locator("#sf-dlg-save").click()
        page.wait_for_timeout(2500)
        msg = page.locator("#sf-dlg-msg").inner_text()
        still = page.evaluate("() => document.getElementById('sf-dlg').open")
        label = page.locator("#sf-dlg-save").inner_text().strip()
        cur = review_of(CID[0])
        if not still or label != CONFIRM or text not in msg:
            report["errors"].append(f"{tag} {sc}: no explicit-confirmation state: open={still} label={label!r} msg={msg!r}")
        if not cur or cur["adjustment_id"] != want_id:
            report["errors"].append(f"{tag} {sc}: existing adjustment replaced without confirmation: {cur}")
        shot(page, f"{tag}-{sc}-confirm", full=False)

    def confirm_expect_done(sc, old_id):
        page.locator("#sf-dlg-save").click()
        try:
            page.wait_for_selector("#sf-dlg:not([open])", state="attached", timeout=20000)
        except Exception:  # noqa: BLE001
            report["errors"].append(f"{tag} {sc}: confirmed replace did not close: {page.locator('#sf-dlg-msg').inner_text()!r}")
            return
        cur = review_of(CID[0])
        if not cur or cur["adjustment_id"] == old_id or cur["pct"] != 50:
            report["errors"].append(f"{tag} {sc}: confirmed replace not applied: {cur}")

    PICK, CID = [None], [None]
    try:
        if not open_plan(page, tag):
            return
        page.locator("#sf-list tbody [data-case]").first.click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        reasons = page.eval_on_selector("#sf-dlg-reason", "s => Array.from(s.options).map((o) => o.value)")
        PICK[0] = next((r for r in reasons if r and r != "no_adjust"), "no_adjust")
        page.keyboard.press("Escape")
        pend = [x for x in rows() if not x["review"]]
        if len(pend) < 2:
            report["errors"].append(f"{tag}: need two pending cases, have {len(pend)}")
            return
        # A — უკვე განხილული შემთხვევის რედაქტირება: პირველი „შენახვა“ replace-ს არ აგზავნის
        a = pend[0]; CID[0] = a["id"]
        rv = other(a, 75)
        page.reload(); open_plan(page, tag)
        open_case(a)
        save_expect_confirm("A", rv["adjustment_id"], CONFIRM)
        confirm_expect_done("A", rv["adjustment_id"])
        # B — Modal-ის გახსნის შემდეგ სხვამ განიხილა; C — დადასტურებამდე სხვამ ისევ შეცვალა
        b = pend[1]; CID[0] = b["id"]
        page.reload(); open_plan(page, tag)
        open_case(b)
        rv1 = other(b, 75)
        save_expect_confirm("B", rv1["adjustment_id"], "სხვა მომხმარებლის")
        rv2 = other(b, 60)
        save_expect_confirm("C", rv2["adjustment_id"], "ისევ შეიცვალა")
        confirm_expect_done("C", rv2["adjustment_id"])
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
    finally:
        ctx.close()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    try:
        if not ROLE:
            report["errors"].append("no active qc_manager or admin in the demo database")
        elif os.environ.get("ONLY") == "replace":                            # მიზნობრივი რეგრესია — სრული აუდიტის გარეშე
            replace_check(browser)
        else:
            for (w, h, dev, themes) in ((1440, 900, "desk", ("light", "dark")), (834, 1112, "tab", ("light",)),
                                        (390, 844, "mob", ("light", "dark"))):
                for theme in themes:
                    audit(browser, w, h, theme, dev)
            save_check(browser)
    finally:
        browser.close()

(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
print("files:")
for f in report["files"]:
    print("  " + f)
print(json.dumps({"role": ROLE, "errors": report["errors"], "warnings": report["warnings"],
                  "overflow": {k: v for k, v in report["states"].items() if k.endswith("overflow") and (v["page"] > 0 or v["items"])}},
                 ensure_ascii=False, indent=1))
sys.exit(1 if report["errors"] else 0)
