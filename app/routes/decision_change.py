# -*- coding: utf-8 -*-
"""
QC გადაწყვეტილების შეცვლა — route-ები (services/decision_change). `QCP_DECISION_CHANGE=0` → ყველაფერი 404.

  POST /items/{id}/decision-change            QC ოპერატორი (საკუთარი ოქმი): reason [, manager_required=on]
  POST /items/{id}/decision-change/direct     QC მენეჯერი / ადმინი — საკუთარი გადაწყვეტილება: reason [, manager_required]
  POST /qc/decision-changes/{rid}/approve     QC მენეჯერი / ადმინი: comment (სურვილისამებრ) [, back]
  POST /qc/decision-changes/{rid}/reject      QC მენეჯერი / ადმინი: comment (სავალდებულო) [, back]
  GET  /api/qc/decision-changes?status=pending|approved|rejected|void|all
  GET  /api/qc/decision-changes/count         {"pending": N}
ჩაწერის ყველა მოთხოვნა — same_origin; „მომხმარებლის ხედში“ ცენტრალურად იბლოკება (main.csrf_guard).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import object_session
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import DecisionChangeRequest, QcEvent, QcItem
from ..security import require, safe_path, same_origin
from ..services import decision_change as C
from ..services import notify
from .common import redirect, render

router = APIRouter()
MANAGERS = (D.QC_MANAGER, D.ADMIN)
STATUSES = ("pending", "approved", "rejected", "void", "all")


def _on():
    if not C.enabled():
        raise HTTPException(404, "Not Found")


def _item(db, ctx, item_id):
    it = db.get(QcItem, item_id)
    if it is None or not scope.can_view(ctx, it):
        raise HTTPException(404, "ჩანაწერი ვერ მოიძებნა ან თქვენთვის ხელმისაწვდომი არ არის.")
    return it


def _notify(db, request, item, ev, user, to):
    """ველს: დადასტურება → დაბრუნება — „დაბრუნდა“; დაბრუნება → დადასტურება — „დაბრუნება გაუქმდა“. commit-ის შემდეგ."""
    if ev is None or to == C.NOFIX:                     # „გამოსწორების გარეშე“ — ველს მეილი არ ეგზავნება (ისტორიაში ჩანს)
        return None
    return notify.queue(db, item, ev, user, "qc_returned" if to == C.RETURN else "return_cancelled",
                        base_url=str(request.base_url))


def _req_label(db, r, key):
    """მოთხოვნის სიისთვის — წარწერა ოქმის ვერდიქტით და იმ ციკლის ველის პასუხით, რომელსაც მოთხოვნა ეხება."""
    item = db.get(QcItem, r.item_id)
    ev = db.get(QcEvent, r.decision_event_id) if r.decision_event_id else None
    return C.label(item, key, C.cycle_response(db, item, ev, r.from_decision)) if item is not None else C.LABELS.get(key)


def _finish(db, msg, url, ok):
    db.commit()
    if msg is not None:
        notify.deliver(db, msg)
    return redirect(url, ok=ok)


def _fail(db, url, e):
    db.rollback()
    return redirect(url, err=str(e))


@router.post("/items/{item_id}/decision-change")
async def request_change(item_id: int, request: Request, ctx=Depends(require(D.QC_OPERATOR)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    form = await request.form()
    it = _item(db, ctx, item_id)
    try:
        C.request(db, it, ctx.user, ctx.role, form.get("reason"), C._flag(form.get("manager_required")),
                  to=form.get("to"), surveyor_note=form.get("surveyor_note"))
        return _finish(db, None, f"/items/{item_id}", "გადაწყვეტილების შეცვლის მოთხოვნა გაეგზავნა QC მენეჯერს. "
                                                       "განხილვამდე ძველი გადაწყვეტილება ძალაშია.")
    except C.DecisionChangeError as e:
        return _fail(db, f"/items/{item_id}", e)


@router.post("/items/{item_id}/decision-change/direct")
async def change_direct(item_id: int, request: Request, ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    form = await request.form()
    it = _item(db, ctx, item_id)
    try:
        req, ev = C.change_directly(db, it, ctx.user, ctx.role, form.get("reason"),
                                    C._flag(form.get("manager_required")), to=form.get("to"),
                                    surveyor_note=form.get("surveyor_note"))
        msg = _notify(db, request, it, ev, ctx.user, req.to_decision)
        return _finish(db, msg, f"/items/{item_id}", f"გადაწყვეტილება შეიცვალა: {C.label(it, req.to_decision)}.")
    except C.DecisionChangeError as e:
        return _fail(db, f"/items/{item_id}", e)


@router.post("/qc/decision-changes/{rid}/{decision}")
async def decide(rid: int, decision: str, request: Request, ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    if decision not in ("approve", "reject"):
        raise HTTPException(404, "Not Found")
    form = await request.form()
    req0 = db.get(DecisionChangeRequest, rid)
    if req0 is None:
        raise HTTPException(404, "Not Found")
    back = safe_path(form.get("back"), f"/items/{req0.item_id}")
    try:
        if decision == "reject":
            C.reject(db, rid, ctx.user, ctx.role, form.get("comment"))
            return _finish(db, None, back, "მოთხოვნა უარყოფილია — გადაწყვეტილება უცვლელია.")
        req, ev = C.approve(db, rid, ctx.user, ctx.role, form.get("comment"))
        if ev is None:                                   # ოქმი აღარ შეესაბამება → ბათილი (ისტორიით)
            db.commit()
            return redirect(back, err=f"მოთხოვნა ბათილია: {req.decision_comment}")
        msg = _notify(db, request, db.get(QcItem, req.item_id), ev, ctx.user, req.to_decision)
        return _finish(db, msg, back, "დამტკიცდა — გადაწყვეტილება შეიცვალა: "
                       f"{C.label(db.get(QcItem, req.item_id), req.to_decision)}.")
    except C.DecisionChangeError as e:
        return _fail(db, back, e)


def request_json(r) -> dict:
    return {"id": r.id, "item_id": r.item_id, "protocol_number": r.item.protocol_number if r.item else None,
            "kind": r.item.kind if r.item else None,
            "from": r.from_decision, "from_label": _req_label(object_session(r), r, r.from_decision),
            "to": r.to_decision, "to_label": _req_label(object_session(r), r, r.to_decision),
            "reason": r.reason, "manager_required": bool((r.data or {}).get("manager_required")),
            "direct": bool(r.direct), "status": r.status,
            "requested_by": r.requested_by.full_name if r.requested_by else None, "requested_by_role": r.requested_by_role,
            "requested_at": r.requested_at.isoformat(timespec="minutes") if r.requested_at else None,
            "decided_by": r.decided_by.full_name if r.decided_by else None, "decided_by_role": r.decided_by_role,
            "decided_at": r.decided_at.isoformat(timespec="minutes") if r.decided_at else None,
            "decision_comment": r.decision_comment}


def request_row(r) -> dict:
    """HTML-ისთვის: იგივე, რაც request_json, თარიღები datetime-ად (`|dt`)."""
    return {**request_json(r), "requested_at": r.requested_at, "decided_at": r.decided_at,
            "cadcode": r.item.cadcode if r.item else None}


def pending_count(db) -> int:
    return db.scalar(select(func.count(DecisionChangeRequest.id))
                     .where(DecisionChangeRequest.status == "pending")) or 0


@router.get("/api/qc/decision-changes/count")
def count(ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    return {"pending": pending_count(db)}


@router.get("/api/qc/decision-changes")
def listing(status: str = "pending", ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    _on()
    status = status if status in STATUSES else "pending"
    return {"requests": [request_json(r) for r in _rows(db, status)], "pending": pending_count(db)}


def _rows(db, status):
    q = select(DecisionChangeRequest).options(selectinload(DecisionChangeRequest.item),
                                               selectinload(DecisionChangeRequest.requested_by),
                                               selectinload(DecisionChangeRequest.decided_by))
    if status != "all":
        q = q.where(DecisionChangeRequest.status == status)
    return db.scalars(q.order_by(DecisionChangeRequest.requested_at.desc(), DecisionChangeRequest.id.desc())
                      .limit(500)).all()


@router.get("/qc/decision-changes")
def decision_changes_page(request: Request, status: str = "pending", ctx=Depends(require(*MANAGERS)), db=Depends(get_db, scope="function")):
    """QC მენეჯერი / ადმინი: მოთხოვნების სია — pending | approved | rejected | void | all; იგივე მონაცემი, რაც API-ში."""
    _on()
    status = status if status in STATUSES else "pending"
    return render(request, ctx, "qc/decision_changes.html", active="requests", status=status,
                  requests=[request_row(r) for r in _rows(db, status)], pending=pending_count(db))
