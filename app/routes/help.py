"""„დახმარება და გზამკვლევი" — როლზე მორგებული ინსტრუქციები (`/help`) და მათი PDF/ბეჭდვის ხედი (`/help/print`).

🔐 შინაარსს ირჩევს მხოლოდ სერვერი, აქტიური როლით (`current()` → `ctx.role`). URL-ში როლის პარამეტრი არ არსებობს —
   ზედმეტი პარამეტრი (`?role=admin`) იგნორირდება, სხვა როლის სექცია პასუხში საერთოდ არ ხვდება.
   ორივე გვერდი იყენებს ერთსა და იმავე `guide.guide_for()`-ს — PDF ზუსტად ვებგვერდის ტექსტია."""
from fastapi import APIRouter, Depends, Request

from .. import domain as D
from ..security import current
from ..services import guide
from .common import render

router = APIRouter()
QUERY_MAX = 100


@router.get("/help")
def help_page(request: Request, q: str = "", ctx=Depends(current)):
    q = " ".join(q.split())[:QUERY_MAX]
    sections = guide.guide_for(ctx.role)
    found = guide.search(sections, q)                     # the table of contents and the topics use the same list
    return render(request, ctx, "help/index.html", active="help", sections=found,
                  found_n=sum(len(s.topics) for s in found), q=q, role_label=D.ROLE_LABELS.get(ctx.role, ""))


@router.get("/help/print")
def help_print(request: Request, ctx=Depends(current)):
    return render(request, ctx, "help/print.html", active="help", sections=guide.guide_for(ctx.role),
                  role_label=D.ROLE_LABELS.get(ctx.role, ""))
