"""„დახმარება და გზამკვლევი" — როლზე მორგებული ინსტრუქციები (`/help`) და მათი PDF/ბეჭდვის ხედი (`/help/print`).

🔐 შინაარსს ირჩევს მხოლოდ სერვერი, აქტიური როლით (`current()` → `ctx.role`). URL-ში როლის პარამეტრი არ არსებობს —
   ზედმეტი პარამეტრი (`?role=admin`) იგნორირდება, სხვა როლის სექცია პასუხში საერთოდ არ ხვდება.
   ორივე გვერდი იყენებს ერთსა და იმავე `guide.guide_for()`-ს — PDF ზუსტად ვებგვერდის ტექსტია."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from .. import domain as D
from ..config import APP_DIR
from ..security import current
from ..services import guide
from .common import render

router = APIRouter()
QUERY_MAX = 100
SURVEYOR_GUIDE = APP_DIR / "guides" / "surveyor_guide.pdf"
VIDEO_DIR = APP_DIR / "guides" / "video"
VIDEO_ROLES = (D.SURVEYOR, D.FIELD_MANAGER, D.ADMIN)
GUIDE_ROLES = VIDEO_ROLES                       # ამზომველის PDF გზამკვლევი: ამზომველი, ველის მენეჯერი, ადმინი
SURVEYOR_COPY_ROLES = (D.FIELD_MANAGER, D.ADMIN)  # საკუთარ ინსტრუქციებთან ერთად — ამზომველის ილუსტრირებული (ჩაკეცილი)
VIDEO_TYPES = {".mp4": "video/mp4", ".vtt": "text/vtt; charset=utf-8"}


def video_guide():
    """ვიდეოების სია manifest.json-იდან; ნაჩვენებია მხოლოდ ის, რისი MP4 მართლა დევს; სუბტიტრები არჩევითია. ფაილები არ არის → None და ბლოკი არ ჩანს."""
    try:
        data = json.loads((VIDEO_DIR / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ready = [v for v in [data.get("full"), *data.get("videos", [])] if v and (VIDEO_DIR / (v["file"] + ".mp4")).is_file()]
    for v in ready:
        v["subtitles"] = (VIDEO_DIR / (v["file"] + ".vtt")).is_file()
    return ready or None


@router.get("/help")
def help_page(request: Request, q: str = "", ctx=Depends(current)):
    q = " ".join(q.split())[:QUERY_MAX]
    sections = guide.guide_for(ctx.role)
    found = guide.search(sections, q)                     # the table of contents and the topics use the same list
    return render(request, ctx, "help/index.html", active="help", sections=found,
                  found_n=sum(len(s.topics) for s in found), q=q, role_label=D.ROLE_LABELS.get(ctx.role, ""),
                  surveyor_pdf=ctx.role in (D.SURVEYOR, D.FIELD_MANAGER) and SURVEYOR_GUIDE.is_file(),
                  # ველის მენეჯერი და ადმინი — დამატებით ამზომველის ილუსტრირებული გზამკვლევი (ძებნის გარეშე, ჩაკეცილი)
                  surveyor_sections=guide.guide_for(D.SURVEYOR) if ctx.role in SURVEYOR_COPY_ROLES and not q else None,
                  admin_pdf=ctx.role == D.ADMIN and SURVEYOR_GUIDE.is_file(),
                  videos=video_guide() if ctx.role in VIDEO_ROLES and not q else None)


@router.get("/help/guide/surveyor.pdf")
def surveyor_guide_pdf(request: Request, download: int = 0, ctx=Depends(current)):
    """დამტკიცებული ილუსტრირებული გზამკვლევი — ამზომველის, ველის მენეჯერის და ადმინის აქტიური როლით.
    🔐 /static-ში არ დევს: ფაილი შესვლის გარეშე არ იხსნება."""
    if ctx.role not in GUIDE_ROLES:
        raise HTTPException(404, "Not Found")
    if not SURVEYOR_GUIDE.is_file():
        raise HTTPException(404, "გზამკვლევის ფაილი ჯერ განთავსებული არ არის.")
    disp = "attachment" if download else "inline"
    return FileResponse(SURVEYOR_GUIDE, media_type="application/pdf",
                        headers={"Content-Disposition": f'{disp}; filename="surveyor-guide.pdf"',
                                 "Cache-Control": "private, no-store"})


@router.get("/help/video/{name}")
def guide_video(name: str, ctx=Depends(current)):
    """ვიდეო და სუბტიტრები — მხოლოდ manifest-ში ჩამოთვლილი ფაილი, შესული ამზომველის, ველის მენეჯერის და ადმინისთვის. FileResponse Range-ს ემსახურება (გადახვევა)."""
    known = {v["file"] + e for v in video_guide() or [] for e in (".mp4", *([".vtt"] if v["subtitles"] else []))}
    if ctx.role not in VIDEO_ROLES or name not in known:
        raise HTTPException(404, "Not Found")
    return FileResponse(VIDEO_DIR / name, media_type=VIDEO_TYPES["." + name.rsplit(".", 1)[1]], headers={"Cache-Control": "private, max-age=86400"})


@router.get("/help/print")
def help_print(request: Request, ctx=Depends(current)):
    return render(request, ctx, "help/print.html", active="help", sections=guide.guide_for(ctx.role),
                  role_label=D.ROLE_LABELS.get(ctx.role, ""))
