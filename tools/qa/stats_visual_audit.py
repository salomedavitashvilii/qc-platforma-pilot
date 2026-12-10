"""Visual / functional UI audit of /stats and /stats/plan on a synthetic demo database (CI only).

Screenshots go to $OUT (uploaded as a workflow artifact). Prints a JSON report of every chart container:
whether it is visible, has an ECharts instance and has non-empty series. Never touches Render or real data.
"""
import json
import os
import pathlib
import sqlite3
import sys

from playwright.sync_api import sync_playwright

BASE = os.environ["BASE"]
OUT = pathlib.Path(os.environ["OUT"])
OUT.mkdir(parents=True, exist_ok=True)
con = sqlite3.connect(os.environ["DB"])


def uid(role):
    row = con.execute("SELECT u.id FROM users u JOIN user_roles r ON r.user_id=u.id "
                      "WHERE r.role=? AND u.active=1 ORDER BY u.id LIMIT 1", (role,)).fetchone()
    return row and row[0]


CHART_STATE = """() => Array.from(document.querySelectorAll('#stats-root .chart')).map((el) => {
  const vis = el.getClientRects().length > 0 && el.offsetWidth > 0;
  const inst = window.echarts && echarts.getInstanceByDom(el);
  let n = 0; try { const o = inst && inst.getOption(); n = o ? (o.series || []).reduce((a, s) => a + ((s.data || []).length || (s.type === 'map' ? 1 : 0)), 0) : 0; } catch (e) {}
  const empty = !!el.querySelector('.ins-empty');
  return { id: el.id, vis, inst: !!inst, points: n, empty, w: el.offsetWidth, h: el.offsetHeight };
})"""

OVERFLOW = """() => {
  const vw = document.documentElement.clientWidth, out = [];
  document.querySelectorAll('#stats-root *, main *').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width && r.right > vw + 1 && !el.closest('.table-wrap, .chart-scroll, .codes-scroll, .ins-scroll, [style*=overflow]')) out.push((el.id || el.className || el.tagName).toString().slice(0, 60));
  });
  return { page: document.documentElement.scrollWidth - window.innerWidth, items: out.slice(0, 15) };
}"""

report = {"errors": [], "states": {}}


def shot(page, name, full=True):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=full)


def settle(page, ms=900):
    page.wait_for_timeout(ms)


def click(page, sel):
    loc = page.locator(sel)
    if loc.count() and loc.first.is_visible() and loc.first.is_enabled():
        loc.first.click()
        settle(page, 700)
        return True
    return False


def audit_stats(browser, role, width, height, theme, tag):
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(BASE + "/") else r.abort())
    ctx.add_init_script(f"try{{localStorage.setItem('qcp.theme','{theme}')}}catch(e){{}}")
    res = ctx.request.post(BASE + "/login/demo", form={"user_id": str(uid(role)), "role": role},
                           headers={"Origin": BASE}, max_redirects=0)
    assert res.status == 303, res.status
    page = ctx.new_page()
    page.on("pageerror", lambda e: report["errors"].append(f"{tag}: {e}"))
    reqs = []
    page.on("request", lambda r: reqs.append(r.url))
    page.goto(BASE + "/stats")
    page.wait_for_selector("#kpis .kpi", timeout=60000)
    settle(page, 1500)
    report["states"][f"{tag}-default"] = page.evaluate(CHART_STATE)
    shot(page, f"{tag}-01-default")
    # cached path: leave and come back through a link (no F5) — charts must draw without a manual refresh
    page.goto(BASE + "/")
    page.goto(BASE + "/stats")
    page.wait_for_selector("#kpis .kpi", timeout=60000)
    settle(page, 1500)
    report["states"][f"{tag}-cached"] = page.evaluate(CHART_STATE)
    # expand everything
    click(page, '.sec-layout [data-l="open"]')
    settle(page, 1500)
    report["states"][f"{tag}-expanded"] = page.evaluate(CHART_STATE)
    report["states"][f"{tag}-overflow"] = page.evaluate(OVERFLOW)
    shot(page, f"{tag}-02-expanded")
    if role in ("admin", "qc_manager"):
        for sel, name in (("#ops-tabs [data-pane=dec]", "dec-week"), ("#dec-by [data-v=day]", "dec-day"),
                          ("#dec-by [data-v=month]", "dec-month"), ("#dec-nav [data-pn=prev]", "dec-month-prev"),
                          ("#dec-by [data-v=week]", "dec-week2"), ("#dec-nav [data-pn=prev]", "dec-week-prev"),
                          ("#dec-view [data-v=table]", "dec-table")):
            if click(page, sel):
                page.locator("#ops-sec").screenshot(path=str(OUT / f"{tag}-ops-{name}.png"))
        click(page, "#ops-tabs [data-pane=ops]")
        for m in ("dist", "mix", "passed", "defect_rate", "daily_avg", "adj_daily_avg", "plan_pct"):
            page.select_option("#opv-metric", m)
            settle(page, 600)
            if m in ("dist", "defect_rate", "plan_pct"):
                page.locator("#ops-sec").screenshot(path=str(OUT / f"{tag}-ops-metric-{m}.png"))
        click(page, "#opv-view [data-v=table]")
        page.locator("#ops-sec").screenshot(path=str(OUT / f"{tag}-ops-table.png"))
        click(page, "#opv-view [data-v=chart]")
        for sel, name in (("#rep-view [data-v=sum]", "rep-daily-sum"), ("#rep-view [data-v=table]", "rep-daily-table"),
                          ("#rep-type [data-rep=weekly]", "rep-weekly-table"), ("#rep-view [data-v=sum]", "rep-weekly-sum"),
                          ("#rep-type [data-rep=daily]", "rep-daily-sum2"), ("#rep-nav [data-pn=prev]", "rep-daily-prevweek"),
                          ("#rep-view [data-v=table]", "rep-daily-prevweek-table"), ("#rep-nav [data-pn=cur]", "rep-daily-current-table")):
            if click(page, sel):
                settle(page, 1200)
                page.locator("#reports").screenshot(path=str(OUT / f"{tag}-{name}.png"))
        if page.locator("#rep-unit").is_visible():
            page.select_option("#rep-unit", "month")
            settle(page, 1500)
            page.locator("#reports").screenshot(path=str(OUT / f"{tag}-rep-month.png"))
            report["states"][f"{tag}-rep-month-label"] = page.locator("#rep-nav .pn-label").inner_text()
        report["states"][f"{tag}-rep"] = page.evaluate(CHART_STATE)
        click(page, "#rep-type [data-rep=daily]")
        for v in ("sum", "day", "week"):
            if click(page, f"#chk-view [data-v={v}]"):
                page.locator("#chk-ans").screenshot(path=str(OUT / f"{tag}-chk-{v}.png"))
        # section period: only /api/stats/checked-answers, the top filters (URL) and /api/stats stay untouched
        url0, n0 = page.url, len(reqs)
        if click(page, "#chk-view [data-v=day]") and click(page, "#chk-nav [data-pn=prev]"):
            settle(page, 1500)
            page.locator("#chk-ans").screenshot(path=str(OUT / f"{tag}-chk-day-prev.png"))
            report["states"][f"{tag}-chk-prev"] = {"label": page.locator("#chk-nav .pn-label").inner_text(),
                                                    "table": page.locator("#chk-table").inner_text()[:160]}
            if page.locator("#chk-unit").is_visible():
                page.select_option("#chk-unit", "month")
                settle(page, 1500)
                page.locator("#chk-ans").screenshot(path=str(OUT / f"{tag}-chk-month-day.png"))
                click(page, "#chk-view [data-v=week]")
                page.locator("#chk-ans").screenshot(path=str(OUT / f"{tag}-chk-month-week.png"))
                click(page, "#chk-view [data-v=sum]")
                settle(page, 800)
                page.locator("#chk-ans").screenshot(path=str(OUT / f"{tag}-chk-month-sum.png"))
                report["states"][f"{tag}-chk-month"] = {"label": page.locator("#chk-nav .pn-label").inner_text(),
                                                         "kpis": page.locator("#chk-kpis").inner_text()[:160]}
                report["states"][f"{tag}-chk-month-charts"] = page.evaluate(CHART_STATE)
            if page.locator("#chk-unit").is_visible():         # non-empty: the whole demo history as a range
                page.select_option("#chk-unit", "range")
                page.fill("#chk-from", "2025-01-01")
                page.fill("#chk-to", "2026-12-31")
                click(page, "#chk-nav [data-pn=apply]")
                settle(page, 2000)
                for v in ("day", "week", "sum"):
                    click(page, f"#chk-view [data-v={v}]")
                    settle(page, 600)
                    page.locator("#chk-ans").screenshot(path=str(OUT / f"{tag}-chk-range-{v}.png"))
                report["states"][f"{tag}-chk-range"] = {"label": page.locator("#chk-nav .pn-label").inner_text(),
                                                         "kpis": page.locator("#chk-kpis").inner_text()[:200],
                                                         "day": page.locator("#chk-table").inner_text()[:300]}
                report["states"][f"{tag}-chk-range-charts"] = page.evaluate(CHART_STATE)
                page.select_option("#chk-unit", "week")
                settle(page, 1200)
            click(page, "#chk-nav [data-pn=cur]")
            settle(page, 800)
            new = reqs[n0:]
            report["states"][f"{tag}-chk-requests"] = {"api": [u.replace(BASE, "") for u in new if "/api/" in u]}
            if page.url != url0:
                report["errors"].append(f"{tag}: section period changed the page URL {url0} -> {page.url}")
            if any("/api/stats?" in u for u in new):
                report["errors"].append(f"{tag}: section period requested the full /api/stats")
            if not any("/api/stats/checked-answers" in u for u in new):
                report["errors"].append(f"{tag}: section period made no /api/stats/checked-answers request")
        click(page, "#chk-view [data-v=sum]")
        for pane in ("err", "ff"):
            if click(page, f"#rs-tabs [data-pane={pane}]"):
                page.locator("#restricted-sec").screenshot(path=str(OUT / f"{tag}-rs-{pane}.png"))
        report["states"][f"{tag}-tabs"] = page.evaluate(CHART_STATE)
    # collapse all → default layout
    click(page, '.sec-layout [data-l="close"]')
    shot(page, f"{tag}-03-collapsed")
    click(page, '.sec-layout [data-l="reset"]')
    settle(page, 1200)
    report["states"][f"{tag}-reset"] = page.evaluate(CHART_STATE)
    # plan adjustment page
    if role in ("admin", "qc_manager"):
        page.goto(BASE + "/stats/plan")
        settle(page, 1500)
        shot(page, f"{tag}-plan")
        report["states"][f"{tag}-plan-overflow"] = page.evaluate(OVERFLOW)
    ctx.close()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    try:
        for role in ("admin", "qc_operator", "field_manager"):
            if not uid(role):
                continue
            for (w, h, dev) in ((1440, 900, "desk"), (820, 1180, "tab"), (390, 844, "mob")):
                for theme in (("light", "dark") if role == "admin" else ("light",)):
                    if role != "admin" and dev == "tab":
                        continue
                    audit_stats(browser, role, w, h, theme, f"{role}-{dev}-{theme}")
    finally:
        browser.close()

# failures: a visible chart container without a drawn chart
bad = []
for k, rows in report["states"].items():
    if isinstance(rows, list):
        for r in rows:
            if r["vis"] and not r["empty"] and (not r["inst"] or not r["points"]):
                bad.append(f"{k}: {r}")
report["undrawn_visible_charts"] = bad
(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({"errors": report["errors"], "undrawn": bad,
                  "overflow": {k: v for k, v in report["states"].items() if k.endswith("overflow") and (v["page"] > 0 or v["items"])}},
                 ensure_ascii=False, indent=1))
sys.exit(1 if report["errors"] or bad else 0)
