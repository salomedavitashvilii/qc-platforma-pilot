"""Quick view (drawer) footer screenshots for the field manager — CI only, synthetic demo database.

/field?tab=disagree → first row's eye button → drawer with the manager actions. Desktop 1440x900 and mobile 390x844,
light and dark. Saves the drawer and its footer, prints footer geometry (two rows; confirm / return same size).
If the demo has no "disagree" case for an active field manager, one synthetic demo item is switched to that state
(CI copy of the synthetic database only). Never touches Render or real data."""
import json
import os
import pathlib
import sqlite3
import sys

from playwright.sync_api import sync_playwright

BASE, OUT, DB = os.environ["BASE"], pathlib.Path(os.environ["OUT"]), os.environ["DB"]
OUT.mkdir(parents=True, exist_ok=True)
con = sqlite3.connect(DB)
FM = ("SELECT i.field_manager_id FROM qc_items i JOIN user_roles r ON r.user_id=i.field_manager_id AND r.role='field_manager' "
      "JOIN users u ON u.id=i.field_manager_id AND u.active=1 WHERE i.state=? {extra} GROUP BY 1 ORDER BY count(*) DESC LIMIT 1")
row = con.execute(FM.format(extra="AND COALESCE(i.manager_required,0)=0"), ("awaiting_manager",)).fetchone()
seeded = None
if not row:
    row = con.execute(FM.format(extra=""), ("awaiting_field",)).fetchone()
    it = con.execute("SELECT id FROM qc_items WHERE state='awaiting_field' AND field_manager_id=? ORDER BY id LIMIT 1", row).fetchone()
    con.execute("UPDATE qc_items SET state='awaiting_manager', field_response='disagree', manager_required=0 WHERE id=?", it)
    con.commit()
    seeded = it[0]
FM_ID = row[0]
report = {"field_manager": FM_ID, "seeded_item": seeded, "errors": [], "shots": {}}

GEO = """() => { const f = document.querySelector('.drawer-foot'), g = (s) => { const e = f && f.querySelector(s);
  if (!e) return null; const r = e.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), t: e.textContent.trim() }; };
  return { acts: !!(f && f.classList.contains('has-acts')), open: g('.qa-open'), nav: g('.drawer-nav'), ok: g('.qa-ok'), back: g('.qa-back'),
           foot: f && Math.round(f.getBoundingClientRect().height), vw: innerWidth,
           wrapped: f ? Array.from(f.querySelectorAll('.btn')).filter((b) => b.scrollWidth > b.clientWidth + 1 || b.getBoundingClientRect().height > 46).map((b) => b.textContent.trim()) : [] }; }"""

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for w, h, dev in ((1440, 900, "desk"), (390, 844, "mob")):
        for theme in ("light", "dark"):
            tag = f"{dev}-{theme}"
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if dev == "mob" else 1)
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(BASE + "/") else r.abort())
            ctx.add_init_script(f"try{{localStorage.setItem('qcp.theme','{theme}')}}catch(e){{}}")
            res = ctx.request.post(BASE + "/login/demo", form={"user_id": str(FM_ID), "role": "field_manager"},
                                   headers={"Origin": BASE}, max_redirects=0)
            page = ctx.new_page()
            page.on("pageerror", lambda e, t=tag: report["errors"].append(f"{t}: pageerror {e}"))
            try:
                assert res.status == 303, res.status
                page.goto(BASE + "/field?tab=disagree")
                btn = page.locator("#results [data-peek]:visible").first
                btn.click()
                page.wait_for_selector(".drawer-foot.has-acts", timeout=20000)
                page.wait_for_timeout(600)
                geo = page.evaluate(GEO)
                report["shots"][tag] = geo
                page.locator(".drawer").screenshot(path=str(OUT / f"drawer-{tag}.png"))
                page.locator(".drawer-foot").screenshot(path=str(OUT / f"foot-{tag}.png"))
                ok, op, nav = geo["ok"], geo["open"], geo["nav"]
                if geo["back"]:
                    report["errors"].append(f"{tag}: return-to-surveyor still in the drawer")
                if geo["wrapped"]:
                    report["errors"].append(f"{tag}: label wraps / overflows: {geo['wrapped']}")
                if not (op["x"] < ok["x"] < nav["x"]) or op["w"] <= ok["w"]:
                    report["errors"].append(f"{tag}: order / size not open card > confirm > nav {op} {ok} {nav}")
                if dev == "desk" and not (op["y"] == ok["y"] == nav["y"] and op["h"] == ok["h"] == nav["h"]):
                    report["errors"].append(f"{tag}: not one equal-height row {op} {ok} {nav}")
                order = page.evaluate("() => Array.from(document.querySelectorAll('.drawer-foot a, .drawer-foot button')).map((e) => e.className)")
                report["shots"][tag]["dom_order"] = order
            except Exception as exc:  # noqa: BLE001
                report["errors"].append(f"{tag}: {type(exc).__name__}: {exc}")
                page.screenshot(path=str(OUT / f"fail-{tag}.png"))
            ctx.close()
    browser.close()
print(json.dumps(report, ensure_ascii=False, indent=1))
(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
sys.exit(1 if report["errors"] else 0)
