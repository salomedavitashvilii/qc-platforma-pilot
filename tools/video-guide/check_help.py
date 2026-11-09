import json, sys
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.stdout.reconfigure(encoding="utf-8")
meta = json.loads((Path(__file__).resolve().parent / ".demo-meta.json").read_text(encoding="utf-8"))
B = "http://127.0.0.1:8350"; ok = bad = 0
def check(n, c, x=""):
    global ok, bad; ok += bool(c); bad += not c; print(("PASS " if c else "FAIL ") + n + (f" -> {x}" if not c else ""), flush=True)
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    for w, h, touch in ((1366, 800, False), (360, 640, True)):
        cx = b.new_context(viewport=dict(width=w, height=h), has_touch=touch, is_mobile=touch)
        cx.request.post(B + "/login/demo", form=dict(user_id=str(meta["user"]), role="surveyor", next="/"), headers=dict(origin=B), max_redirects=0)
        pg = cx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("response", lambda r: errs.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        pg.goto(B + "/help"); pg.wait_for_selector("[data-hv]"); pg.wait_for_timeout(500)
        src = pg.locator("[data-hv-player]").get_attribute("src")
        check(f"{w}: 3x file is the one opened", src.endswith("00-sruli-gzamkvlevi-3x.mp4"), src)
        r = pg.evaluate("""async () => { const v = document.querySelector('[data-hv-player]'); v.muted = true; await v.play(); await new Promise(r => setTimeout(r, 1500)); v.pause();
          return {t: v.currentTime, d: v.duration, w: v.videoWidth, tracks: v.textTracks.length, err: v.error && v.error.message}; }""")
        check(f"{w}: plays, 1080p, no subtitle track", r["t"] > .4 and r["w"] == 1920 and r["tracks"] == 0 and not r["err"] and 135 < r["d"] < 145, r)
        ch = pg.locator("[data-hv-seek]")
        check(f"{w}: five topics", ch.count() == 5, ch.count())
        for i in (1, 4):
            target = float(ch.nth(i).get_attribute("data-hv-seek")); ch.nth(i).click(); pg.wait_for_timeout(1000)
            at = pg.evaluate("(()=>{const v=document.querySelector('[data-hv-player]');v.pause();return v.currentTime})()")
            check(f"{w}: topic {i} jumps", target - .5 <= at <= target + 3, (target, at))
        check(f"{w}: guides remain", pg.locator('a[href="/help/guide/surveyor.pdf"]').count() >= 1 and pg.locator("img[src*='/static/img/guide/']").count() >= 18 and pg.locator(".guide-search").count() == 1)
        check(f"{w}: no overflow", pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 0)
        check(f"{w}: no error", not errs, errs[:3]); cx.close()
    b.close()
print(f"RESULT {ok} PASS, {bad} FAIL")
