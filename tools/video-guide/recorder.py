"""Records one scenario from the real QC Platforma UI in Edge, on the synthetic demo server only.

The browser's own screencast (CDP) gives timestamped JPEG frames; subtitles are stamped while the scenario runs, so they cannot drift.
The overlay adds only a pointer, a ring and title cards. Every click and every typed character is a real one on the real page."""
import base64
import json
import time
from pathlib import Path

WIDTH, HEIGHT = 1920, 1080
READ_CPS = 13.0       # Georgian characters per second a viewer can comfortably read
MIN_CUE = 2.8

OVERLAY = r"""
(() => {
  const css = `
  ::-webkit-scrollbar{display:none}
  html{scroll-behavior:auto}
  #vg-cursor{position:fixed;left:0;top:0;width:30px;height:30px;z-index:2147483646;pointer-events:none;transition:transform .75s cubic-bezier(.45,.05,.3,1);filter:drop-shadow(0 2px 3px rgba(0,0,0,.45))}
  #vg-click{position:fixed;width:44px;height:44px;margin:-22px 0 0 -22px;border-radius:50%;border:3px solid #2f6fed;z-index:2147483645;pointer-events:none;opacity:0}
  #vg-click.on{animation:vgc .55s ease-out}
  @keyframes vgc{0%{opacity:.9;transform:scale(.4)}100%{opacity:0;transform:scale(1.5)}}
  .vg-ring{position:fixed;z-index:2147483640;pointer-events:none;border-radius:10px;box-shadow:0 0 0 3px #2f6fed,0 0 0 9px rgba(47,111,237,.20);opacity:0;transition:opacity .35s}
  .vg-ring.on{opacity:1}
  #vg-title{position:fixed;inset:0;z-index:2147483647;display:flex;flex-direction:column;justify-content:center;padding:0 200px;background:#f4f1ea;color:#16202c;opacity:0;pointer-events:none;transition:opacity .5s;font-family:'Noto Sans Georgian',sans-serif}
  #vg-title.on{opacity:1}
  #vg-title .k{font-size:30px;font-weight:600;color:#8a6a2b;margin-bottom:18px}
  #vg-title .h{font-family:'Noto Serif Georgian',serif;font-size:82px;font-weight:600;line-height:1.2}
  #vg-title .s{font-size:34px;color:#4a5563;margin-top:26px;max-width:1400px;line-height:1.45}
  html.vg-zoom{overflow:clip;transition:transform .8s cubic-bezier(.45,.05,.3,1)}
  html.vg-login #groups,html.vg-login .divider,html.vg-login .field:has(#usearch){display:none!important}
  `;
  function mount() {
    if (document.getElementById('vg-cursor')) return;
    const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
    if (location.pathname === '/login') document.documentElement.classList.add('vg-login');
    const c = document.createElement('div'); c.id = 'vg-cursor';
    c.innerHTML = '<svg width="30" height="30" viewBox="0 0 24 24"><path d="M4 2l16 11-7 1.4L9.6 21z" fill="#16202c" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    const k = document.createElement('div'); k.id = 'vg-click';
    const t = document.createElement('div'); t.id = 'vg-title'; t.innerHTML = '<div class="k"></div><div class="h"></div><div class="s"></div>';
    document.body.append(c, k, t);
  }
  window.__vg = {
    mount,
    place(x, y, animate) { mount(); const c = document.getElementById('vg-cursor'); if (!animate) c.style.transition = 'none'; c.style.transform = `translate(${x}px,${y}px)`; if (!animate) { c.offsetHeight; c.style.transition = ''; } },
    click(x, y) { const k = document.getElementById('vg-click'); k.style.left = x + 'px'; k.style.top = y + 'px'; k.classList.remove('on'); k.offsetWidth; k.classList.add('on'); },
    ring(rects, pad) { this.clear(); rects.forEach(r => { if (!r[2]) return;
      const d = document.createElement('div'); d.className = 'vg-ring'; d.style.cssText = `left:${r[0] - pad}px;top:${r[1] - pad}px;width:${r[2] + 2 * pad}px;height:${r[3] + 2 * pad}px`; document.body.appendChild(d); requestAnimationFrame(() => d.classList.add('on')); }); },
    clear() { document.querySelectorAll('.vg-ring').forEach(e => e.remove()); },
    title(k, h, s, on) { mount(); const t = document.getElementById('vg-title'); if (on) { t.querySelector('.k').textContent = k; t.querySelector('.h').textContent = h; t.querySelector('.s').textContent = s; } t.classList.toggle('on', on); },
    zoom(r, scale) { const h = document.documentElement; h.classList.add('vg-zoom'); h.style.transformOrigin = `${r[0] + r[2] / 2}px ${r[1] + r[3] / 2 + scrollY}px`; h.style.transform = `scale(${scale})`; },
    unzoom() { document.documentElement.style.transform = ''; },
  };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', mount); else mount();
})();
"""
RECTS = "els => els.slice(0, 8).map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })"


class Rec:
    def __init__(self, browser, base, frames_dir: Path, meta):
        self.base, self.meta, self.dir = base, meta, frames_dir
        frames_dir.mkdir(parents=True, exist_ok=True)
        self.cx = browser.new_context(viewport=dict(width=WIDTH, height=HEIGHT), bypass_csp=True, locale="ka-GE", timezone_id="Asia/Tbilisi")
        self.cx.add_init_script(OVERLAY)
        self.pg = self.cx.new_page()
        self.errors = []
        self.pg.on("pageerror", lambda e: self.errors.append(str(e)))
        self.frames, self.cues, self.chapters = [], [], []
        self.t0 = None
        self.cue = None
        self.x, self.y = WIDTH * 0.7, HEIGHT * 0.55
        self.cdp = self.cx.new_cdp_session(self.pg)
        self.cdp.on("Page.screencastFrame", self._frame)

    # ── capture ──
    def _frame(self, ev):
        ts = ev["metadata"]["timestamp"]
        path = self.dir / f"f{len(self.frames):06d}.jpg"
        path.write_bytes(base64.b64decode(ev["data"]))
        self.frames.append((ts, path.name))
        self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})

    def start(self):
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": WIDTH, "maxHeight": HEIGHT, "everyNthFrame": 1})
        self.wait(.25)

    def wait(self, secs):
        self.pg.wait_for_timeout(int(secs * 1000))

    def now(self):
        return time.time() - self.t0 if self.t0 else 0.0

    # ── text ──
    def title(self, kicker, head, sub="", secs=3.4):
        self.flush()
        self.pg.evaluate("a => window.__vg.title(a[0], a[1], a[2], true)", [kicker, head, sub])
        if self.t0 is None:             # the first frame of the video (its poster) is the finished title card
            self.wait(.6)
            self.t0 = time.time()
        self.wait(secs)
        self.pg.evaluate("window.__vg.title('', '', '', false)")
        self.wait(.6)

    def chapter(self, name):
        self.flush()
        self.chapters.append(dict(title=name, start=round(self.now(), 2)))

    def say(self, text):
        self.flush()
        self.cue = dict(text=text, start=self.now(), secs=max(MIN_CUE, len(text) / READ_CPS))

    def flush(self):
        if not self.cue:
            return
        left = self.cue["start"] + self.cue["secs"] - self.now()
        if left > 0:
            self.wait(left)
        self.cue["end"] = self.now()
        self.cues.append(self.cue)
        self.cue = None

    # ── page ──
    def goto(self, url):
        self.pg.goto(self.base + url)
        self.pg.wait_for_load_state("networkidle")
        self.pg.evaluate("a => window.__vg.place(a[0], a[1], false)", [self.x, self.y])
        self.wait(.35)

    def settle(self):
        self.pg.wait_for_load_state("networkidle")
        self.pg.evaluate("a => window.__vg.place(a[0], a[1], false)", [self.x, self.y])
        self.wait(.3)

    def login(self):
        """The real Google sign-in is shown only as its button; the demo session is opened server side, off camera."""
        r = self.cx.request.post(self.base + "/login/demo", form=dict(user_id=str(self.meta["user"]), role="surveyor", next="/"),
                                 headers=dict(origin=self.base), max_redirects=0)
        assert r.status == 303, r.status

    def _box(self, sel):
        loc = self.pg.locator(sel).first
        loc.wait_for(state="visible", timeout=10000)
        return loc

    def scroll(self, sel, block="center"):
        self._box(sel).evaluate("(e, b) => e.scrollIntoView({behavior:'smooth', block:b})", block)
        self.wait(.9)

    def scroll_top(self):
        self.pg.evaluate("scrollTo({top:0,behavior:'smooth'})")
        self.wait(.9)

    def move(self, sel):
        b = self._box(sel).bounding_box()
        self.x, self.y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.pg.evaluate("a => window.__vg.place(a[0], a[1], true)", [self.x, self.y])
        self.wait(.85)

    def click(self, sel, nav=False):
        self.move(sel)
        self.pg.evaluate("a => window.__vg.click(a[0], a[1])", [self.x, self.y])
        self.wait(.2)
        self.pg.locator(sel).first.click()
        if nav:
            self.settle()
        else:
            self.wait(.35)

    def type(self, sel, text):
        self.click(sel)
        self.pg.locator(sel).first.press_sequentially(text, delay=42)
        self.wait(.3)

    def ring(self, sel, pad=6):
        rects = self.pg.locator(sel).evaluate_all(RECTS)
        self.pg.evaluate("a => window.__vg.ring(a[0], a[1])", [rects, pad])
        self.wait(.45)

    def clear(self):
        self.pg.evaluate("window.__vg.clear()")

    def zoom(self, sel, scale=1.35):
        self.pg.evaluate("a => window.__vg.zoom(a[0], a[1])", [self.pg.locator(sel).evaluate_all(RECTS)[0], scale])
        self.wait(1.0)

    def unzoom(self):
        self.pg.evaluate("window.__vg.unzoom()")
        self.wait(.95)

    def finish(self, tail=0.8):
        self.flush()
        self.clear()
        self.wait(tail)
        t_end = time.time()
        self.cdp.send("Page.stopScreencast")
        self.wait(.2)
        out = dict(t0=self.t0, t_end=t_end, frames=self.frames, cues=self.cues, chapters=self.chapters, errors=self.errors)
        (self.dir / "take.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        self.cx.close()
        return out
