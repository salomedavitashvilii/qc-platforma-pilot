# -*- coding: utf-8 -*-
"""
ოქმის წაშლის მოთხოვნა / არქივირება — route-ები (services/archive). `QCP_ARCHIVE=0` → ყველაფერი 404.

  POST /items/{id}/delete-request          QC ოპერატორი (საკუთარი გასავლელი), reason
  POST /items/{id}/archive                 QC მენეჯერი / ადმინი — პირდაპირ, reason (ადმინს — არასავალდ.)
  POST /qc/delete-requests/{rid}/approve   QC მენეჯერი / ადმინი, reason
  POST /qc/delete-requests/{rid}/reject    QC მენეჯერი / ადმინი, reason
  GET  /api/qc/delete-requests?status=pending|approved|rejected|all     (QC მენეჯერი / ადმინი)
  GET  /api/qc/delete-requests/count       {"pending": N} — წითელი badge
  GET  /api/qc/archive                     არქივის სია (ნახვით)
  POST /qc/archive/{id}/restore            T-071: მხოლოდ ადმინი — აღდგენა previous_state-ში, reason (არასავალდ.)
ჩაწერის ყველა მოთხოვნა — same_origin; „მომხმარებლის ხედში“ ცენტრალურად იბლოკება (main.csrf_guard).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import ItemArchive, ItemDeleteRequest, QcItem
from ..security import current, require, same_origin
from ..services import archive as A
from .common import redirect, render

router = APIRouter()
MANAGERS = (D.QC_MANAGER, D.ADMIN)


def _on():
    if not A.enabled():
        raise HTTPException(404, "Not Found")


def _item(db, ctx, item_id):
    it = db.get(QcItem, item_id)
    if it is None or not scope.can_view(ctx, it):
        raise HTTPException(404, "ჩანაწერი ვერ მოიძებნა ან თქვენთვის ხელმისაწვდომი არ არის.")
    return it


def _run(db, fn, ok_url, err_url, ok):
    try:
        fn()
        db.commit()
    except A.ArchiveError as e:
        db.rollback()
        return redirect(err_url, err=str(e))
    except Exception:
        db.rollback()
        raise
    return redirect(ok_url, ok=ok)


@router.post("/items/{item_id}/delete-request")
async def delete_request(item_id: int, request: Request, ctx=Depends(require(D.QC_OPERATOR)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    form = await request.form()
    it = _item(db, ctx, item_id)
    return _run(db, lambda: A.request(db, it, ctx.user, ctx.role, form.get("reason")),
                f"/items/{item_id}", f"/items/{item_id}", "წაშლის მოთხოვნა გაეგზავნა QC მენეჯერს.")


@router.post("/items/{item_id}/archive")
async def archive_item(item_id: int, request: Request, ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    form = await request.form()
    it = _item(db, ctx, item_id)
    back = form.get("back") or "/qc"
    back = back if back.startswith("/") and not back.startswith("//") else "/qc"
    return _run(db, lambda: A.archive_direct(db, it, ctx.user, ctx.role, form.get("reason")),
                back, f"/items/{item_id}", "ოქმი არქივირებულია.")


@router.post("/qc/delete-requests/{rid}/{decision}")
async def decide(rid: int, decision: str, request: Request, ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    if decision not in ("approve", "reject"):
        raise HTTPException(404, "Not Found")
    form = await request.form()
    back = "/qc/delete-requests"
    fn = A.approve if decision == "approve" else A.reject
    return _run(db, lambda: fn(db, rid, ctx.user, ctx.role, form.get("reason")), back, back,
                "მოთხოვნა დამტკიცდა — ოქმი არქივირებულია." if decision == "approve" else "მოთხოვნა უარყოფილია.")


@router.post("/qc/archive/{item_id}/restore")
async def restore_item(item_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    """T-071: არქივირებული ოქმის აღდგენა — მხოლოდ ადმინი, მიზეზი არასავალდებულოა (services/archive.restore)."""
    _on()
    same_origin(request)
    form = await request.form()
    back = "/qc/archive"
    return _run(db, lambda: A.restore(db, item_id, ctx.user, ctx.role, form.get("reason")), back, back,
                "ოქმი აღდგენილია — დაბრუნდა წინა მდგომარეობაში.")


@router.get("/api/qc/delete-requests/count")
def requests_count(ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    return {"pending": A.pending_count(db)}


STATUSES = ("pending", "approved", "rejected", "all")


def _requests(db, status):
    q = select(ItemDeleteRequest).options(
        selectinload(ItemDeleteRequest.item).selectinload(QcItem.operator),
        selectinload(ItemDeleteRequest.requested_by), selectinload(ItemDeleteRequest.decided_by))
    if status in ("pending", "approved", "rejected"):
        q = q.where(ItemDeleteRequest.status == status)
    return db.scalars(q.order_by(ItemDeleteRequest.requested_at.desc(), ItemDeleteRequest.id.desc()).limit(500)).all()


def _archive_rows(db):
    return db.scalars(select(ItemArchive).options(
        selectinload(ItemArchive.item), selectinload(ItemArchive.archived_by),
        selectinload(ItemArchive.request).selectinload(ItemDeleteRequest.requested_by))
        .order_by(ItemArchive.archived_at.desc()).limit(1000)).all()


def _status(status):
    return status if status in STATUSES else "pending"


@router.get("/api/qc/delete-requests")
def requests_list(status: str = "pending", ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    return {"requests": [A.request_json(r) for r in _requests(db, _status(status))], "pending": A.pending_count(db)}


@router.get("/api/qc/archive")
def archive_list(ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    return {"archive": [A.archive_json(a) for a in _archive_rows(db)]}


# ── HTML გვერდები (UI: qc/delete_requests.html, qc/archive.html) — იგივე მონაცემი, რაც JSON-ში (ბაზიდან) ──
@router.get("/qc/delete-requests")
def requests_page(request: Request, status: str = "pending", ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    """წაშლის მოთხოვნები: ფილტრი pending | approved | rejected | all; `pending` — წითელი მრიცხველი."""
    _on()
    status = _status(status)
    return render(request, ctx, "qc/delete_requests.html", active="requests", status=status,
                  requests=[A.request_row(r) for r in _requests(db, status)], pending=A.pending_count(db))


@router.get("/qc/archive")
def archive_page(request: Request, ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    """არქივირებული ოქმები — ნახვა; ადმინს (View As-ის გარეშე) — „აღდგენა“ (T-071)."""
    _on()
    return render(request, ctx, "qc/archive.html", active="archive", archive=[A.archive_row(a) for a in _archive_rows(db)],
                  can_restore=A.can_restore(ctx.role) and getattr(ctx, "viewer", None) is None)


def detail_context(db, ctx, item):
    """ოქმის გვერდისთვის (items.detail): ღილაკები / აქტიური მოთხოვნა / არქივის ინფორმაცია. გამორთულზე — None."""
    if not A.enabled():
        return None
    req = A.pending_request(db, item.id) if item.state == D.PENDING else None
    arch = db.get(ItemArchive, item.id) if item.state == D.ARCHIVED else None
    return {"can_request": A.can_request(item, ctx.user, ctx.role) and req is None,
            "can_archive": A.can_archive(item, ctx.role),
            "reason_required": ctx.role != D.ADMIN,          # T-071: ადმინს მიზეზი არ სჭირდება (UI-ის ფორმისთვის)
            "pending_request": A.request_json(req) if req is not None and ctx.role in (D.QC_OPERATOR, *MANAGERS)
            else None,
            "archived": A.archive_json(arch) if arch is not None else None}
