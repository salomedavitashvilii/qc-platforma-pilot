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
    """Codex QA (2026-12-11) — Modal state machine. The page's own HTTP requests are recorded (and held when needed);
    an apply with mode=replace is allowed ONLY right after a click on „ჩანაცვლების დადასტურება“ for the current
    version. 8 scenarios: 1 existing adjustment; 2 reviewed by another manager meanwhile; 3 changed again before the
    confirmation; 4 old save finishing after a new modal opened; 5 overlapping previews; 6 fast double click;
    7 close + reopen during an in-flight request; 8 late preview response started before the confirmation."""
    tag = "replace"
    ctx, page = new_page(browser, 1440, 900, "light", tag)
    api = BASE + "/api/stats/plan"
    hdr = {"Origin": BASE}
    CONFIRM, SAVE = "ჩანაცვლების დადასტურება", "შენახვა"
    log, held, HOLD = [], [], {"preview": False, "apply": False}
    allowed = [0]                                  # დადასტურების დაჭერების რაოდენობა (replace-ის ზედა ზღვარი)

    def on_request(r):
        if r.method == "POST" and r.url.split("?")[0] in (api, api + "/preview"):
            log.append(("preview" if r.url.split("?")[0].endswith("/preview") else "apply", r.post_data_json or {}))
    page.on("request", on_request)

    def router(route):
        kind = "preview" if route.request.url.split("?")[0].endswith("/preview") else "apply"
        if route.request.method == "POST" and HOLD[kind]:
            held.append(route)
        else:
            route.continue_()
    page.route(lambda u: u.split("?")[0] in (api, api + "/preview"), router)

    def release():
        while held:
            held.pop(0).continue_()
        page.wait_for_timeout(1500)

    def wait_held(n=1):
        for _ in range(100):
            if len(held) >= n:
                return True
            page.wait_for_timeout(100)
        return False

    def n(kind, replace=None):
        return sum(1 for k, b in log if k == kind and (replace is None or (b.get("mode") == "replace") == replace))

    def rows():
        return page.request.get(api + "/shortfalls").json()["rows"]

    def review_of(cid):
        r = next((x for x in rows() if x["id"] == cid), None)
        return r and r["review"]

    def other(row, pct):                           # „სხვა მენეჯერი“ — ცალკე API კონტექსტით (გვერდის მოთხოვნებში არ ჩანს)
        body = {"operators": [row["operator_id"]], "date_from": row["day"], "date_to": row["day"], "reason": PICK[0],
                "pct": pct, "comment": f"other {pct}", "shortfall": row["id"]}
        pv = page.request.post(api + "/preview", data=body, headers=hdr).json()
        ok = page.request.post(api, data={**body, "version": pv["version"], **({"mode": "replace"} if pv["conflicts"] else {})},
                               headers=hdr)
        rv = review_of(row["id"])
        if ok.status != 200 or not rv or rv["pct"] != pct:
            raise RuntimeError(f"other-manager setup failed: {ok.status} {rv}")
        return rv

    def modal():
        return page.evaluate("""() => { const d = document.getElementById('sf-dlg'), b = document.getElementById('sf-dlg-save');
            return { open: d.open, label: b.textContent.trim(), disabled: b.disabled,
                     msg: document.getElementById('sf-dlg-msg').textContent, name: document.getElementById('sf-dlg-name').textContent }; }""")

    def open_case(row):
        if modal()["open"]:
            page.keyboard.press("Escape")
        page.fill("#sf-q", row["name"])
        page.fill("#sf-from", row["day"])
        page.fill("#sf-to", row["day"])
        page.locator('#sf-view [data-v="all"]').click()
        page.wait_for_timeout(400)
        page.locator(f'#sf-list tbody [data-case="{row["id"]}"]').click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        page.select_option("#sf-dlg-reason", PICK[0])
        page.fill("#sf-dlg-pct", "50")

    def click(label_expected=None):
        m = modal()
        if m["label"] == CONFIRM and not m["disabled"]:
            allowed[0] += 1
        page.locator("#sf-dlg-save").click()

    def err(sc, text, extra=None):
        report["errors"].append(f"{tag} {sc}: {text} {extra if extra is not None else ''}".strip())

    def expect_confirm(sc, cid, want_id):
        page.wait_for_timeout(2000)
        m, cur = modal(), review_of(cid)
        if not m["open"] or m["label"] != CONFIRM or m["disabled"]:
            err(sc, "expected confirmation state", m)
        if not cur or cur["adjustment_id"] != want_id:
            err(sc, "existing adjustment replaced without confirmation", cur)

    def expect_closed_applied(sc, cid, old_id):
        try:
            page.wait_for_selector("#sf-dlg:not([open])", state="attached", timeout=20000)
        except Exception:  # noqa: BLE001
            err(sc, "did not close", modal())
            return
        cur = review_of(cid)
        if not cur or cur["adjustment_id"] == old_id or cur["pct"] != 50:
            err(sc, "save not applied", cur)

    PICK = [None]
    try:
        if not open_plan(page, tag):
            return
        page.locator("#sf-list tbody [data-case]").first.click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        reasons = page.eval_on_selector("#sf-dlg-reason", "s => Array.from(s.options).map((o) => o.value)")
        PICK[0] = next((r for r in reasons if r and r != "no_adjust"), "no_adjust")
        page.keyboard.press("Escape")
        pend = [x for x in rows() if not x["review"]]
        if len(pend) < 12:
            err("setup", f"need 12 pending cases, have {len(pend)}")
            return
        A, B, C, D_, E, F, G, H = pend[:8]

        # 1 — უკვე არსებული კორექტირება
        rv = other(A, 75)
        open_case(A); click(); expect_confirm("1", A["id"], rv["adjustment_id"])
        click(); expect_closed_applied("1", A["id"], rv["adjustment_id"])
        # 2 — Modal-ის გახსნის შემდეგ სხვამ განიხილა; 3 — დადასტურებამდე ისევ შეცვალა
        open_case(B); rv1 = other(B, 75); click(); expect_confirm("2", B["id"], rv1["adjustment_id"])
        rv2 = other(B, 60); click(); expect_confirm("3", B["id"], rv2["adjustment_id"])
        if "ისევ შეიცვალა" not in modal()["msg"]:
            err("3", "no re-confirmation message", modal())
        click(); expect_closed_applied("3", B["id"], rv2["adjustment_id"])
        # 4 / 7 — ძველი შენახვა სრულდება ახალი Modal-ის გახსნის შემდეგ (იგივე და სხვა შემთხვევა)
        open_case(C); HOLD["apply"] = True; click()
        if not wait_held():
            err("4", "apply was not sent")
        page.keyboard.press("Escape")
        open_case(C)                                                     # 7: ხელახლა გახსნა მიმდინარე მოთხოვნის დროს
        HOLD["apply"] = False; release()
        m = modal()
        if not m["open"] or m["label"] != SAVE or m["disabled"] or m["msg"]:
            err("4/7", "old save changed the new modal", m)
        before = n("apply", True)
        click(); expect_confirm("7", C["id"], review_of(C["id"])["adjustment_id"])   # ძველმა შენახვამ განიხილა → დადასტურება
        if n("apply", True) != before:
            err("7", "replace sent without confirmation after reopen")
        page.keyboard.press("Escape")
        open_case(D_); HOLD["apply"] = True; click(); wait_held()
        page.keyboard.press("Escape"); open_case(E)                      # 4: სხვა შემთხვევის ახალი Modal
        HOLD["apply"] = False; release()
        m = modal()
        if not m["open"] or m["label"] != SAVE or m["disabled"] or m["msg"] or m["name"] != E["name"]:
            err("4", "old save (other case) changed the new modal", m)
        # 5 — გადაფარული Preview: ძველი სესიის Preview + ახალი სესიის Preview, შუალედში სხვამ განიხილა
        HOLD["preview"] = True; click(); wait_held(1)
        page.keyboard.press("Escape"); open_case(E); click(); wait_held(2)
        rvE = other(E, 75)
        HOLD["preview"] = False; release()
        expect_confirm("5", E["id"], rvE["adjustment_id"])
        page.keyboard.press("Escape")
        # 6 — სწრაფი ორმაგი დაჭერა (ჩვეულებრივი შენახვა): ერთი Preview, ერთი შენახვა, replace არა
        p0, a0 = n("preview"), n("apply")
        open_case(F); page.locator("#sf-dlg-save").dblclick()
        expect_closed_applied("6", F["id"], None)
        if n("preview") - p0 != 1 or n("apply") - a0 != 1:
            err("6", f"double click sent {n('preview') - p0} previews / {n('apply') - a0} applies")
        # 8 — დადასტურებამდე დაწყებული Preview-ის დაგვიანებული პასუხი (ვერსია ამასობაში შეიცვალა)
        rvH = other(H, 75)
        open_case(H); click(); expect_confirm("8", H["id"], rvH["adjustment_id"])
        HOLD["preview"] = True; click(); wait_held()
        page.locator("#sf-dlg-save").click(force=True)                   # busy (disabled) — იგნორირდება
        rvH2 = other(H, 60)
        HOLD["preview"] = False; release()
        expect_confirm("8", H["id"], rvH2["adjustment_id"])
        page.keyboard.press("Escape")

        # 9–12 — Cancellation Race (Codex QA): dialog დახურულია, close event ჯერ არ დამუშავებულა (აქ — საერთოდ არ
        # დამუშავდება: stopImmediatePropagation), Preview მერე ბრუნდება → ჩაწერის მოთხოვნა 0.
        SUPPRESS = """() => document.getElementById('sf-dlg').addEventListener('close',
            (e) => e.stopImmediatePropagation(), { capture: true, once: true })"""
        I, J, K, L = pend[8:12]

        def cancelled(sc, cid, how, want_review=None):
            a0 = n("apply")
            HOLD["preview"] = True; click()
            if not wait_held():
                err(sc, "preview was not sent")
            page.evaluate(SUPPRESS)
            how()
            if modal()["open"]:
                err(sc, "dialog still open after cancel")
            HOLD["preview"] = False; release()
            cur = review_of(cid)
            if n("apply") != a0:
                err(sc, f"write request sent after cancel: {n('apply') - a0}")
            if (cur and cur.get("adjustment_id")) != want_review:
                err(sc, "review changed after cancel", cur)

        open_case(I)                                                     # 9: Save, პროგრამული close() (closeDlg-ის გარეშე)
        cancelled("9 save/close()", I["id"], lambda: page.evaluate("() => document.getElementById('sf-dlg').close()"))
        rvJ = other(J, 75)                                               # 10: replace (დადასტურება), Esc
        open_case(J); click(); expect_confirm("10", J["id"], rvJ["adjustment_id"])
        cancelled("10 replace/Esc", J["id"], lambda: page.keyboard.press("Escape"), rvJ["adjustment_id"])
        open_case(K)                                                     # 11: Save, „გაუქმება“
        cancelled("11 save/cancel-btn", K["id"], lambda: page.locator("#sf-dlg .btn[data-dlg-close]").click())
        open_case(L); page.keyboard.press("Escape"); open_case(L)        # 12: დაგვიანებული close event ახალ Modal-ს არ აუქმებს
        page.evaluate("() => document.getElementById('sf-dlg').dispatchEvent(new Event('close'))")
        a0 = n("apply"); click()
        expect_closed_applied("12", L["id"], None)
        if n("apply") - a0 != 1:
            err("12", f"save after a late close event sent {n('apply') - a0} applies")

        # საერთო: replace — მხოლოდ დადასტურების დაჭერის შემდეგ (1 და 3 — თითო)
        reps = n("apply", True)
        if reps != 2 or reps > allowed[0]:
            err("all", f"replace requests {reps}, confirmation clicks {allowed[0]}, expected exactly 2", log)
        report["states"]["replace-log"] = [k + (":replace" if b.get("mode") == "replace" else "") for k, b in log]
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
    finally:
        ctx.close()


def fetch_now(route):
    """route.fetch() with a retry of the harness's own connection (ECONNRESET on a reused local keep-alive socket)."""
    for i in range(3):
        try:
            return route.fetch()
        except Exception as exc:  # noqa: BLE001
            if "ECONNRESET" not in str(exc) or i == 2:
                raise
            time.sleep(0.3)


def stale_check(browser):
    """Codex QA (2026-12-11) — Stale Response Race. Responses are fetched from the server at once (route.fetch) but
    delivered to the page later, in a chosen order — so a late response really carries older server state.
    1 two successful Saves, responses reversed; 2 two overlapping list refreshes; 3 tab / filter change during a Save;
    4 late old history + badge responses; 5 one refresh fails (500), the other succeeds (+ 5b: the only list refresh
    fails — the last good rows stay); 6 after every scenario the UI (history groups, revoke ids, badge) equals the
    server's actual data, read separately through the API."""
    tag = "stale"
    ctx, page = new_page(browser, 1440, 900, "light", tag)
    api = BASE + "/api/stats/plan"
    HOLD, held = {"apply": False, "state": False, "list": False}, []

    def router(route):
        rq = route.request
        kind = {("POST", api): "apply", ("GET", api): "state", ("GET", api + "/shortfalls"): "list"}.get(
            (rq.method, rq.url.split("?")[0]))
        if kind and HOLD[kind]:
            held.append((kind, route, fetch_now(route)))             # სერვერი ახლავე ამუშავებს — პასუხი გვერდს მოგვიანებით
        else:
            route.continue_()
    page.route(lambda u: u.split("?")[0] in (api, api + "/shortfalls"), router)

    def err(sc, text, extra=None):
        report["errors"].append(f"{tag} {sc}: {text} {extra if extra is not None else ''}".strip())

    FAILS = [0]                                                   # 5 / 5b — განზრახ 500 (console-ში მოსალოდნელი)

    def wait_held(kinds):                                          # kinds: {"state": 1, "list": 1, ...} — სულ მცირე
        for _ in range(150):
            if all(sum(1 for k, _, _ in held if k == kd) >= c for kd, c in kinds.items()):
                return True
            page.wait_for_timeout(100)
        return False

    def give(kind, which, fail=False):                            # which: 0 — უძველესი, -1 — უახლესი
        items = [h for h in held if h[0] == kind]
        if not items:
            raise RuntimeError(f"nothing held: {kind}")
        h = items[which]
        held.remove(h)
        if fail:
            FAILS[0] += 1
            h[1].fulfill(status=500, json={"error": "stale-test failure"})
        else:
            h[1].fulfill(response=h[2])
        page.wait_for_timeout(700)

    def flush():
        for k in HOLD:
            HOLD[k] = False
        while held:
            give(held[-1][0], -1)

    def ui():
        return page.evaluate("""() => ({ count: parseInt(document.getElementById('p-count').textContent, 10),
            rv: Array.from(document.querySelectorAll('#p-list [data-rv]')).map((b) => +b.dataset.rv).sort((a, b) => a - b),
            badge: document.getElementById('sf-pending').textContent.trim(), all: document.getElementById('p-all').checked,
            q: document.getElementById('p-q').value, meta: document.getElementById('sf-meta').textContent,
            rows: document.querySelectorAll('#sf-list tbody [data-case]').length,
            empty: !!document.querySelector('#sf-list .empty') })""")

    def truth(sc):                                                 # 6 — UI = სერვერის აქტუალური მონაცემი
        page.wait_for_timeout(1500)
        if held:
            err(sc, "responses still held", [k for k, _, _ in held])
        gs = {}
        for e in page.request.get(api).json()["entries"]:
            gs.setdefault(e["group"], []).append(e)
        act = sorted(g for g, it in gs.items() if any(not i.get("revoked_at") for i in it))
        pend = page.request.get(api + "/shortfalls").json()["pending"]
        u = ui()
        want = len(gs) if u["all"] else len(act)
        if u["q"] or u["count"] != want or u["rv"] != act or u["badge"] != str(pend):
            err(sc, "UI differs from the server", {"ui": {k: u[k] for k in ("count", "badge", "q")}, "server_groups": want,
                                                   "server_pending": pend, "rv_missing": sorted(set(act) - set(u["rv"])),
                                                   "rv_extra": sorted(set(u["rv"]) - set(act))})
        report["states"][f"stale-{sc}"] = {"groups": u["count"], "badge": u["badge"]}
        return u

    def rows():
        return page.request.get(api + "/shortfalls").json()["rows"]

    def open_case(row):
        if page.evaluate("() => document.getElementById('sf-dlg').open"):
            page.keyboard.press("Escape")
        page.fill("#sf-q", row["name"])
        page.fill("#sf-from", row["day"])
        page.fill("#sf-to", row["day"])
        page.locator('#sf-view [data-v="all"]').click()
        page.wait_for_timeout(400)
        page.locator(f'#sf-list tbody [data-case="{row["id"]}"]').click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        page.select_option("#sf-dlg-reason", PICK[0])
        page.fill("#sf-dlg-pct", "50")

    def save():
        page.locator("#sf-dlg-save").click()

    def closed():
        try:
            page.wait_for_selector("#sf-dlg:not([open])", state="attached", timeout=20000)
            return True
        except Exception:  # noqa: BLE001
            return False

    PICK = [None]
    try:
        if not open_plan(page, tag):
            return
        page.locator("#sf-list tbody [data-case]").first.click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        reasons = page.eval_on_selector("#sf-dlg-reason", "s => Array.from(s.options).map((o) => o.value)")
        PICK[0] = next((r for r in reasons if r and r != "no_adjust"), "no_adjust")
        page.keyboard.press("Escape")
        pend = [x for x in rows() if not x["review"]]
        if len(pend) < 9:
            err("setup", f"need 9 pending cases, have {len(pend)}")
            return
        A, B, C, D_, E, F, G, H = pend[:8]
        n0 = truth("0")["count"]

        # 1 — ორი წარმატებული Save, პასუხები შებრუნებული რიგით (A: ძველი პასუხი — B-ს გარეშე)
        HOLD["apply"] = True
        open_case(A); save()
        if not wait_held({"apply": 1}):
            err("1", "apply A was not sent")
        page.keyboard.press("Escape")
        open_case(B); save()
        if not wait_held({"apply": 2}):
            err("1", "apply B was not sent")
        HOLD.update(apply=False, state=True, list=True)
        give("apply", -1)                                            # B — ჯერ
        c1 = ui()["count"]
        give("apply", 0)                                             # A — მერე (შიგთავსში B არ არის)
        c2 = ui()["count"]
        if c1 != n0 + 2 or c2 != c1:
            err("1", f"history count before {n0}, after B {c1}, after late A {c2} (expected {n0 + 2} both)")
        wait_held({"state": 2, "list": 2})
        give("state", -1); give("list", -1); give("state", 0); give("list", 0)   # 2 — ახალი სია ჯერ, ძველი მერე
        HOLD.update(state=False, list=False); flush()
        truth("1-2")

        # 2 / 4 — ძველი ისტორიისა და ბეჯის დაგვიანებული პასუხები: C-ის განახლება (D-ს გარეშე) ბრუნდება D-ს შემდეგ
        HOLD.update(state=True, list=True)
        open_case(C); save()
        if not wait_held({"state": 1, "list": 1}):
            err("4", "refresh after C was not sent")
        closed()
        open_case(D_); save()
        if not wait_held({"state": 2, "list": 2}):
            err("4", "refresh after D was not sent")
        closed()
        u1 = ui()
        give("state", -1); give("list", -1)
        u2 = ui()
        give("state", 0); give("list", 0)                            # მოძველებული (D-ს გარეშე)
        u3 = ui()
        HOLD.update(state=False, list=False); flush()
        if not (u1["count"] == u2["count"] == u3["count"] == c2 + 2) or u3["badge"] != u2["badge"] or u3["rv"] != u2["rv"]:
            err("4", "late old history / badge changed the UI", {"after_D": u1["count"], "fresh": u2["count"],
                                                                 "late_old": u3["count"], "badge": [u2["badge"], u3["badge"]]})
        truth("4")

        # 5 — ერთი განახლება ჩავარდა (ძველი, 500), მეორე წარმატებული
        HOLD.update(state=True, list=True)
        open_case(E); save(); wait_held({"state": 1, "list": 1}); closed()
        open_case(F); save(); wait_held({"state": 2, "list": 2}); closed()
        give("state", -1); give("list", -1)
        give("state", 0, fail=True); give("list", 0, fail=True)
        HOLD.update(state=False, list=False); flush()
        u = truth("5")
        if u["empty"] or "ვერ განახლდა" in u["meta"]:
            err("5", "a stale failed refresh reached the UI", {"meta": u["meta"], "empty": u["empty"]})
        # 5b — ერთადერთი სიის განახლება ჩავარდა: ბოლო მიღებული სტრიქონები რჩება, ისტორია — ჩაწერის პასუხიდან
        HOLD.update(state=True, list=True)
        open_case(G); save(); wait_held({"state": 1, "list": 1}); closed()
        HOLD.update(state=False, list=False)                         # 3ef07fd-ის retry (1 წმ-ში) აღარ დაიჭიროს
        give("state", 0, fail=True); give("list", 0, fail=True)
        u = ui()
        sync = page.evaluate("() => { const n = document.getElementById('p-sync'); return n && !n.hidden ? n.textContent : ''; }")
        if u["empty"] or not u["rows"] or not sync or u["count"] != c2 + 5:
            err("5b", "failed list refresh lost the last good data / no notice",
                {**{k: u[k] for k in ("rows", "empty", "count")}, "notice": sync})
        page.wait_for_timeout(3000)                                  # 3ef07fd: სია ავტომატურად აღდგება (retry)
        truth("5b")

        # 3 — Save-ის მიმდინარეობისას ჩანართისა და ფილტრის შეცვლა (Modal დაიხურა, ჩაწერა გაგზავნილია)
        HOLD["apply"] = True
        open_case(H); save()
        if not wait_held({"apply": 1}):
            err("3", "apply H was not sent")
        page.keyboard.press("Escape")
        page.locator('#sf-view [data-v="pending"]').click()
        page.fill("#sf-from", "")
        page.wait_for_timeout(300)
        before = page.locator(f'#sf-list tbody [data-case="{H["id"]}"]').count()
        HOLD["apply"] = False; flush()
        page.wait_for_timeout(1500)
        st = page.evaluate("""() => ({ tab: (document.querySelector('#sf-view [aria-pressed="true"]') || { dataset: {} }).dataset.v || null,
            q: document.getElementById('sf-q').value, from: document.getElementById('sf-from').value,
            to: document.getElementById('sf-to').value })""")
        after = page.locator(f'#sf-list tbody [data-case="{H["id"]}"]').count()
        if st["tab"] != "pending" or st["q"] != H["name"] or st["from"] or st["to"] != H["day"]:
            err("3", "tab / filter not kept after the save", st)
        if after:
            err("3", f"saved case still listed as pending (before {before}, after {after})")
        truth("3")
        if truth("6")["count"] != c2 + 6:
            err("6", f"history groups {ui()['count']}, expected {c2 + 6}")
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
    finally:
        ctx.close()
        exp = [e for e in report["errors"] if e.startswith(f"{tag}: console Failed to load resource") and "500" in e]
        if len(exp) == FAILS[0]:                                   # ზუსტად განზრახ ჩავარდნების რაოდენობა — შეცდომა არაა
            for e in exp:
                report["errors"].remove(e)
            report["states"]["stale-expected-500"] = FAILS[0]


def recover_check(browser):
    """Codex QA (2026-12-11) — Recovery Failure. Injected GET failures (route.fulfill 5xx / route.abort) after real,
    successful writes. 1 history 503 → auto recovery; 2a list fails, 2b badge (/count) fails → recovery; 3 history + list +
    badge fail together; 4 timeout + network error; 5 every retry fails (Retry-After + backoff timing, bounded attempts) →
    failure notice → manual refresh; 6 a new Save during an ongoing retry (no extra retry chains); 7 a stale retry response
    delivered after a newer write; 8 final UI = server data and duplicated writes = 0."""
    tag = "recover"
    ctx, page = new_page(browser, 1440, 900, "light", tag)
    api = BASE + "/api/stats/plan"
    KIND = {("POST", api): "apply", ("GET", api): "state", ("GET", api + "/shortfalls"): "list",
            ("GET", api + "/shortfalls/count"): "count"}
    PLAN, HOLDN, held, log, FAILS, SAVES = {"state": [], "list": [], "count": []}, {"state": 0}, [], [], [0], [0]

    def router(route):
        rq = route.request
        kind = KIND.get((rq.method, rq.url.split("?")[0]))
        if kind:
            log.append((kind, time.time()))
        if kind in PLAN and PLAN[kind]:
            act = PLAN[kind].pop(0)
            FAILS[0] += 1
            if act in ("timedout", "failed"):
                route.abort(act)
            elif isinstance(act, tuple):
                route.fulfill(status=act[0], headers={"Retry-After": act[1]}, json={"error": "recover-test"})
            else:
                route.fulfill(status=act, json={"error": "recover-test"})
        elif kind == "state" and HOLDN["state"]:
            HOLDN["state"] -= 1
            held.append((route, fetch_now(route)))
        else:
            route.continue_()
    page.route(lambda u: u.split("?")[0] in (api, api + "/shortfalls", api + "/shortfalls/count"), router)

    def err(sc, text, extra=None):
        report["errors"].append(f"{tag} {sc}: {text} {extra if extra is not None else ''}".strip())

    def cnt(kind, since=0):
        return sum(1 for k, _ in log[since:] if k == kind)

    def times(kind, since=0):
        return [t for k, t in log[since:] if k == kind]

    def ui():
        return page.evaluate("""() => { const n = document.getElementById('p-sync');
            return { count: parseInt(document.getElementById('p-count').textContent, 10),
            rv: Array.from(document.querySelectorAll('#p-list [data-rv]')).map((b) => +b.dataset.rv).sort((a, b) => a - b),
            badge: document.getElementById('sf-pending').textContent.trim(), all: document.getElementById('p-all').checked,
            sync: n && !n.hidden ? n.textContent.trim() : '', btn: !!(n && !n.hidden && n.querySelector('[data-sync]')) }; }""")

    def server():
        gs = {}
        for e in page.request.get(api).json()["entries"]:
            gs.setdefault(e["group"], []).append(e)
        act = sorted(g for g, it in gs.items() if any(not i.get("revoked_at") for i in it))
        return {"groups": len(gs), "act": act, "pending": page.request.get(api + "/shortfalls").json()["pending"]}

    def diff(u, s):
        want = s["groups"] if u["all"] else len(s["act"])
        bad = {}
        if u["count"] != want:
            bad["groups"] = [u["count"], want]
        if u["rv"] != s["act"]:
            bad["rv"] = {"missing": sorted(set(s["act"]) - set(u["rv"])), "extra": sorted(set(u["rv"]) - set(s["act"]))}
        if u["badge"] != str(s["pending"]):
            bad["badge"] = [u["badge"], s["pending"]]
        return bad

    def settle(sc, secs=25):                                       # 8 — UI = სერვერი, ხარვეზის შეტყობინება დამალულია
        end, s = time.time() + secs, server()
        while True:
            u = ui()
            bad = diff(u, s)
            if not bad and not u["sync"]:
                report["states"][f"recover-{sc}"] = {"groups": u["count"], "badge": u["badge"]}
                return u
            if time.time() > end:
                err(sc, "UI did not recover to the server state", {"diff": bad, "notice": u["sync"]})
                return u
            page.wait_for_timeout(500)

    def rows():
        return page.request.get(api + "/shortfalls").json()["rows"]

    def save(row):                                                 # ერთი წარმატებული ჩაწერა Modal-ით
        if page.evaluate("() => document.getElementById('sf-dlg').open"):
            page.keyboard.press("Escape")
        page.fill("#sf-q", row["name"])
        page.fill("#sf-from", row["day"])
        page.fill("#sf-to", row["day"])
        page.locator('#sf-view [data-v="all"]').click()
        page.wait_for_timeout(300)
        page.locator(f'#sf-list tbody [data-case="{row["id"]}"]').click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        page.select_option("#sf-dlg-reason", PICK[0])
        page.fill("#sf-dlg-pct", "50")
        page.locator("#sf-dlg-save").click()
        SAVES[0] += 1
        try:
            page.wait_for_selector("#sf-dlg:not([open])", state="attached", timeout=20000)
        except Exception:  # noqa: BLE001
            err("save", f"modal did not close for case {row['id']}")

    def quiet(sc, kind, secs=9):                                   # ტაიმერი / ჯაჭვი აღარ რჩება — ახალი მოთხოვნა არ ჩნდება
        n = cnt(kind)
        page.wait_for_timeout(secs * 1000)
        if cnt(kind) != n:
            err(sc, f"{cnt(kind) - n} more {kind} request(s) after recovery (uncontrolled retry)")

    PICK = [None]
    try:
        if not open_plan(page, tag):
            return
        page.locator("#sf-list tbody [data-case]").first.click()
        page.wait_for_selector("#sf-dlg[open]", timeout=5000)
        reasons = page.eval_on_selector("#sf-dlg-reason", "s => Array.from(s.options).map((o) => o.value)")
        PICK[0] = next((r for r in reasons if r and r != "no_adjust"), "no_adjust")
        page.keyboard.press("Escape")
        pend = [x for x in rows() if not x["review"]]
        if len(pend) < 10:
            err("setup", f"need 10 pending cases, have {len(pend)}")
            return
        A, B, C, D_, E, F, G, H, I, J = pend[:10]
        settle("0")

        # 1 — ისტორიის 503 → ავტომატური აღდგენა (ზუსტად ერთი განმეორება)
        m = len(log); PLAN["state"] = [503]
        save(A); settle("1")
        if cnt("state", m) != 2:
            err("1", f"history GETs {cnt('state', m)}, expected 2 (503 + one retry)")
        # 2a — სია ჩავარდა (2×), ბეჯი /count-ით ახლდება; 2b — /count ჩავარდა, სია წარმატებულია
        m = len(log); PLAN["list"] = [503, 503]
        save(B); settle("2a")
        if cnt("list", m) != 3:
            err("2a", f"list GETs {cnt('list', m)}, expected 3")
        m = len(log); PLAN["count"] = [503, 503, 503, 503]
        save(C); settle("2b")
        if cnt("count", m) > 2:
            err("2b", f"badge GETs {cnt('count', m)} — the successful list should end the badge retries")
        PLAN["count"] = []
        # 3 — სამივე ერთად
        m = len(log); PLAN.update(state=[503], list=[502], count=[504])
        save(D_); settle("3")
        if (cnt("state", m), cnt("list", m)) != (2, 2):
            err("3", f"history / list GETs {cnt('state', m)} / {cnt('list', m)}, expected 2 / 2")
        # 4 — timeout და ქსელის შეცდომა
        m = len(log); PLAN.update(state=["timedout"], list=["failed"], count=["failed"])
        save(E); settle("4")
        if (cnt("state", m), cnt("list", m)) != (2, 2):
            err("4", f"history / list GETs {cnt('state', m)} / {cnt('list', m)}, expected 2 / 2")
        PLAN["count"] = []
        # 5 — ყველა ცდა ჩავარდა: Retry-After 3 წმ, მერე 2 / 4 წმ; ზუსტად 4 ცდა; შეტყობინება + ხელით აღდგენა
        m = len(log); PLAN.update(state=[(503, "3"), 503, 503, 503], list=[503] * 4, count=[503] * 4)
        save(F)
        end = time.time() + 20
        while time.time() < end and "ვერ განახლდა" not in ui()["sync"]:
            page.wait_for_timeout(500)
        u = ui()
        if "ვერ განახლდა" not in u["sync"] or not u["btn"]:
            err("5", "no exhausted-refresh notice with a manual button", u["sync"])
        ts = times("state", m)
        gaps = [round(b - a, 1) for a, b in zip(ts, ts[1:])]
        report["states"]["recover-5-gaps"] = gaps
        if len(ts) != 4 or len(gaps) != 3 or gaps[0] < 2.7 or gaps[1] < 1.7 or gaps[2] < 3.7:
            err("5", f"history attempts {len(ts)}, gaps {gaps} (expected 4 attempts, ≥3 s Retry-After, then ≥2 s, ≥4 s)")
        if cnt("list", m) != 4:
            err("5", f"list attempts {cnt('list', m)}, expected 4")
        quiet("5", "state", 6)
        PLAN.update(state=[], list=[], count=[])
        m = len(log)
        page.locator("#p-sync [data-sync]").click()
        settle("5-manual")
        if cnt("state", m) != 1 or cnt("list", m) != 1:
            err("5", f"manual refresh sent {cnt('state', m)} history / {cnt('list', m)} list GETs, expected 1 / 1")
        # 6 — ახალი Save მიმდინარე retry-ის დროს: ძველი ჯაჭვი უქმდება, retry-ები არ მრავლდება
        m = len(log); PLAN["state"] = [503, 503]
        save(G)
        save(H)
        settle("6")
        if cnt("state", m) > 4:
            err("6", f"history GETs {cnt('state', m)} for two writes with 2 failures (expected ≤ 4)")
        quiet("6", "state")
        # 7 — მოძველებული retry-ის პასუხი: I-ის განმეორებითი GET (I-მდე) ბრუნდება J-ის ჩაწერის შემდეგ
        PLAN["state"] = [503]; HOLDN["state"] = 1
        save(I)
        end = time.time() + 10
        while time.time() < end and not held:
            page.wait_for_timeout(200)
        if not held:
            err("7", "the retry GET was not captured")
        save(J)
        u1 = settle("7-new")
        for route, resp in held:
            route.fulfill(response=resp)
        held.clear()
        page.wait_for_timeout(1500)
        u2 = settle("7")
        if u2["count"] != u1["count"] or u2["rv"] != u1["rv"]:
            err("7", "a stale retry response overwrote newer history", {"before": u1["count"], "after": u2["count"]})
        # 8 — დუბლირებული ჩაწერა = 0
        if cnt("apply") != SAVES[0]:
            err("8", f"{cnt('apply')} write requests for {SAVES[0]} saves (duplicates)")
        report["states"]["recover-requests"] = {k: cnt(k) for k in ("apply", "state", "list", "count")}
    except Exception as exc:  # noqa: BLE001
        report["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
    finally:
        ctx.close()
        exp = [e for e in report["errors"] if e.startswith(f"{tag}: console Failed to load resource")]
        if len(exp) <= FAILS[0]:                                   # განზრახ ჩავარდნები (5xx / abort) — შეცდომა არაა
            for e in exp:
                report["errors"].remove(e)
            report["states"]["recover-expected-failures"] = [len(exp), FAILS[0]]


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    try:
        if not ROLE:
            report["errors"].append("no active qc_manager or admin in the demo database")
        elif os.environ.get("ONLY") == "replace":                            # მიზნობრივი რეგრესია — სრული აუდიტის გარეშე
            replace_check(browser)
            stale_check(browser)
            recover_check(browser)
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
