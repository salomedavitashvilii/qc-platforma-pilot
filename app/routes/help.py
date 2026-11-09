"""„დახმარება და გზამკვლევი" — როლზე მორგებული ინსტრუქციები (`/help`) და მათი PDF/ბეჭდვის ხედი (`/help/print`).

🔐 შინაარსს ირჩევს მხოლოდ სერვერი, აქტიური როლით (`current()` → `ctx.role`). URL-ში როლის პარამეტრი არ არსებობს —
   ზედმეტი პარამეტრი (`?role=admin`) იგნორირდება, სხვა როლის სექცია პასუხში საერთოდ არ ხვდება.
   ორივე გვერდი იყენებს ერთსა და იმავე `guide.guide_for()`-ს — PDF ზუსტად ვებგვერდის ტექსტია."""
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


@router.get("/help")
def help_page(request: Request, q: str = "", ctx=Depends(current)):
    q = " ".join(q.split())[:QUERY_MAX]
    sections = guide.guide_for(ctx.role)
    found = guide.search(sections, q)                     # the table of contents and the topics use the same list
    return render(request, ctx, "help/index.html", active="help", sections=found,
                  found_n=sum(len(s.topics) for s in found), q=q, role_label=D.ROLE_LABELS.get(ctx.role, ""),
                  surveyor_pdf=ctx.role == D.SURVEYOR and SURVEYOR_GUIDE.is_file(),
                  # ადმინი — დამატებით ამზომველის ილუსტრირებული გზამკვლევი (ძებნის გარეშე, ჩაკეცილი)
                  surveyor_sections=guide.guide_for(D.SURVEYOR) if ctx.role == D.ADMIN and not q else None,
                  admin_pdf=ctx.role == D.ADMIN and SURVEYOR_GUIDE.is_file())


@router.get("/help/guide/surveyor.pdf")
def surveyor_guide_pdf(request: Request, download: int = 0, ctx=Depends(current)):
    """დამტკიცებული ილუსტრირებული გზამკვლევი — მხოლოდ ამზომველის აქტიური როლით (ადმინი — „მომხმარებლის ხედით“).
    🔐 /static-ში არ დევს: ფაილი შესვლის გარეშე არ იხსნება."""
    if ctx.role not in (D.SURVEYOR, D.ADMIN):
        raise HTTPException(404, "Not Found")
    if not SURVEYOR_GUIDE.is_file():
        raise HTTPException(404, "გზამკვლევის ფაილი ჯერ განთავსებული არ არის.")
    disp = "attachment" if download else "inline"
    return FileResponse(SURVEYOR_GUIDE, media_type="application/pdf",
                        headers={"Content-Disposition": f'{disp}; filename="surveyor-guide.pdf"',
                                 "Cache-Control": "private, no-store"})


@router.get("/help/print")
def help_print(request: Request, ctx=Depends(current)):
    return render(request, ctx, "help/print.html", active="help", sections=guide.guide_for(ctx.role),
                  role_label=D.ROLE_LABELS.get(ctx.role, ""))
