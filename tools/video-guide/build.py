"""Records the scenarios on the demo server and renders MP4 + WebVTT + manifest.
python build.py --ffmpeg <ffmpeg.exe> --out <dir> [--only qc,notes] [--port 8350] [--work <dir>]   (Playwright + Microsoft Edge)"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.stdout.reconfigure(encoding="utf-8")
from playwright.sync_api import sync_playwright  # noqa: E402

import recorder  # noqa: E402
import scenarios  # noqa: E402

VIDEOS = [("intro", "01-gacnoba", "შესვლა და პლატფორმის გაცნობა", "შესვლა, მთავარი გვერდი და მენიუ."),
          ("qc", "02-qc-oqmebi", "QC ოქმები და ხარვეზები", "სია, ოქმის ბარათი, პასუხის გაგზავნა და შედეგის გადამოწმება."),
          ("preqc", "03-preqc", "Pre-QC შემოწმებები", "შედეგის წაკითხვა და შენიშვნა შემოწმებასა ან წესზე. საპილოტე ფუნქციაა."),
          ("notes", "04-shenishvnebi", "შენიშვნები და იდეები", "თემა, კონტექსტი, ძებნა, გაგზავნა და საკუთარი შენიშვნების ისტორია."),
          ("help", "05-daxmareba", "დახმარება და გზამკვლევი", "ტექსტური ინსტრუქცია, PDF და ვიდეოები.")]
FULL = "00-sruli-gzamkvlevi"


def stamp(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def wrap(text, width=62):
    """At most two lines; the break falls on a space near the middle."""
    if len(text) <= width:
        return text
    mid, spaces = len(text) // 2, [i for i, c in enumerate(text) if c == " "]
    cut = min(spaces, key=lambda i: abs(i - mid))
    return text[:cut] + "\n" + text[cut + 1:]


def vtt(cues):
    out = ["WEBVTT", ""]
    for n, c in enumerate(cues, 1):
        out += [str(n), f"{stamp(c['start'])} --> {stamp(c['end'])}", wrap(c["text"]), ""]
    return "\n".join(out)


def render(ffmpeg, take, frames_dir, vtt_path, out_mp4):
    t0, end = take["t0"], take["t_end"]
    frames = [f for f in take["frames"]]
    first = max((i for i, f in enumerate(frames) if f[0] <= t0), default=0)
    frames = frames[first:]
    lines = ["ffconcat version 1.0"]
    for i, (ts, name) in enumerate(frames):
        nxt = frames[i + 1][0] if i + 1 < len(frames) else end
        begin = max(ts, t0)
        lines += [f"file '{(frames_dir / name).as_posix()}'", f"duration {max(nxt - begin, 0.001):.4f}"]
    lines.append(f"file '{(frames_dir / frames[-1][1]).as_posix()}'")
    listing = frames_dir / "list.ffconcat"
    listing.write_text("\n".join(lines), encoding="utf-8")
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(vtt_path),
                    "-map", "0:v", "-map", "1:s", "-vf", "fps=25,scale=out_range=tv,format=yuv420p", "-colorspace", "bt709", "-color_range", "tv", "-c:v", "libx264", "-profile:v", "high", "-preset", "slow",
                    "-crf", "27", "-g", "250", "-c:s", "mov_text", "-metadata:s:s:0", "language=kat", "-movflags", "+faststart", str(out_mp4)], check=True)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--ffmpeg", required=True); a.add_argument("--out", required=True); a.add_argument("--only", default="")
    a.add_argument("--port", type=int, default=8350); a.add_argument("--work", default="")
    o = a.parse_args()
    out = Path(o.out); out.mkdir(parents=True, exist_ok=True)
    work = Path(o.work or tempfile.mkdtemp(prefix="qcp-video-frames-"))
    meta = json.loads((HERE / ".demo-meta.json").read_text(encoding="utf-8"))
    base = f"http://127.0.0.1:{o.port}"
    wanted = set(filter(None, o.only.split(",")))
    manifest_path = out / "manifest.json"
    known = {v["key"]: v for v in json.loads(manifest_path.read_text(encoding="utf-8"))["videos"]} if manifest_path.exists() else {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        for key, name, title, desc in VIDEOS:
            if wanted and key not in wanted:
                continue
            print("recording", key, flush=True)
            frames = work / f"{key}-{int(time.time())}"
            rec = recorder.Rec(browser, base, frames, meta)
            getattr(scenarios, key)(rec)
            take = rec.finish()
            if take["errors"]:
                raise SystemExit(f"{key}: page errors {take['errors'][:2]}")
            text = vtt(take["cues"])
            (out / f"{name}.vtt").write_text(text, encoding="utf-8", newline="\n")
            render(o.ffmpeg, take, frames, out / f"{name}.vtt", out / f"{name}.mp4")
            known[key] = dict(key=key, file=name, title=title, description=desc, duration=round(take["t_end"] - take["t0"], 1), chapters=take["chapters"],
                              narration=[c["text"] for c in take["cues"]], cues=take["cues"])
            print(key, known[key]["duration"], "s", (out / f"{name}.mp4").stat().st_size // 1024, "KB", flush=True)
            # the next scenario (help) films the page with the videos finished so far
            manifest_path.write_text(json.dumps(dict(full=None, videos=[known[v[0]] for v in VIDEOS if v[0] in known]), ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        browser.close()
    videos = [known[v[0]] for v in VIDEOS if v[0] in known]
    if len(videos) == len(VIDEOS):
        joined, offset, chapters = [], 0.0, []
        listing = work / "full.ffconcat"
        listing.write_text("ffconcat version 1.0\n" + "\n".join(f"file '{(out / (v['file'] + '.mp4')).as_posix()}'" for v in videos), encoding="utf-8")
        for v in videos:
            chapters.append(dict(title=v["title"], start=round(offset, 2)))
            joined += [dict(c, start=c["start"] + offset, end=c["end"] + offset) for c in v["cues"]]
            offset += v["duration"]
        (out / f"{FULL}.vtt").write_text(vtt(joined), encoding="utf-8", newline="\n")
        subprocess.run([o.ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(out / f"{FULL}.vtt"), "-map", "0:v", "-map", "1:s",
                        "-c:v", "copy", "-c:s", "mov_text", "-metadata:s:s:0", "language=kat", "-movflags", "+faststart", str(out / f"{FULL}.mp4")], check=True)
        full = dict(key="full", file=FULL, title="სრული ვიდეოგზამკვლევი", description="ყველა თემა ერთ ვიდეოში.", duration=round(offset, 1), chapters=chapters)
    else:
        full = None
    manifest_path.write_text(json.dumps(dict(full=full, videos=videos), ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    (out / "narration.md").write_text("# ქართული ნარაციის ტექსტი\n\n" + "\n\n".join(f"## {v['title']}\n\n" + "\n".join(f"- {t}" for t in v["narration"]) for v in videos) + "\n", encoding="utf-8", newline="\n")
    print("done", work)


if __name__ == "__main__":
    main()
