"""Fast version of the full guide for /help: 3x, no subtitles, topics as chapters. The original files stay untouched.
python speedup.py --ffmpeg <ffmpeg.exe> [--crf 34]   (run after build.py, which writes the normal-speed manifest)"""
import argparse
import json
import subprocess
from pathlib import Path

SPEED = 3
DIR = Path(__file__).resolve().parents[2] / "app" / "guides" / "video"
SOURCE, FAST = "00-sruli-gzamkvlevi", "00-sruli-gzamkvlevi-3x"

a = argparse.ArgumentParser()
a.add_argument("--ffmpeg", required=True); a.add_argument("--crf", default="34")
o = a.parse_args()
subprocess.run([o.ffmpeg, "-y", "-loglevel", "error", "-i", str(DIR / f"{SOURCE}.mp4"), "-map", "0:v", "-sn", "-an", "-vf", f"setpts=PTS/{SPEED},fps=25,format=yuv420p",
                "-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-crf", o.crf, "-g", "75", "-movflags", "+faststart", str(DIR / f"{FAST}.mp4")], check=True)
path = DIR / "manifest.json"
data = json.loads(path.read_text(encoding="utf-8"))
full = data["full"]
if full["file"] == SOURCE:
    fast = dict(key="full", file=FAST, title=full["title"], description="ყველა თემა ერთ მოკლე ვიდეოში. თემაზე გადასასვლელად აირჩიეთ ნაწილი ვიდეოს ქვემოთ.",
                duration=round(full["duration"] / SPEED, 1), chapters=[dict(c, start=round(c["start"] / SPEED, 2)) for c in full["chapters"]])
    path.write_text(json.dumps(dict(full=fast, videos=[]), ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
print((DIR / f"{FAST}.mp4").stat().st_size // 1024, "KB")
