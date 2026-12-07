# -*- coding: utf-8 -*-
"""ერთი შემთხვევის ბარათი (ოქმი + საკადასტრო კოდი): ინფორმაცია, მოქმედებები, ისტორია."""
import json
import secrets
from collections import defaultdict
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import StaleDataError

from .. import domain as D
from .. import scope
from ..config import APP_DIR, UPLOAD_DIR
from ..db import get_db
from ..models import (Attachment, DefectCode, EmailMessage, ItemPerson, QcEvent, QcItem, QcItemCode, QcReview,
                      User, UserRole)
from ..security import current, safe_path, same_origin
from ..services import repeat_codes
from ..services import response_history
from ..templating import item_dt
from ..services import anon, change_requests, decision_change, legacy_privacy, notify, operator_return, qc_notes
from ..services import dispute_operator, manager_note
from ..services.listfilter import team_members
from ..services import edit_changes
from ..services import item_revert
from ..workflow import (MAX_SURVEYORS, ConflictError, DuplicateError, WorkflowError, allowed_responses, apply,
                        available_actions, discard_new_files, is_item_manager, is_primary_manager,
                        keep_new_files, pending_request, qcm_submit, returned_draft)
from .common import per_page, redirect, render
from . import archive as archive_routes
from .qc import (DISPUTES_URL, dispute_back_url, dispute_successors, next_dispute, next_dispute_in_list, next_pending,
                 next_returned, returned_list_url,
                 section_kind, todo_url)

router = APIRouter()

_ZONES = {}
NOTIFY_ACTIONS = ("qc_returned", "qcm_stand", "qcm_field_right", "qcm_both_right", "comment",
                  "operator_returned_to_field", "operator_dispute_field_right")       # T-063 (✉ — მონიშვნით)


def zone_names():
    if not _ZONES:
        d = json.loads((APP_DIR / "static" / "geo" / "names.json").read_text(encoding="utf-8"))
        _ZONES.update(d.get("zones", {}))
    return _ZONES


def _load(db, item_id, ctx):
    item = db.scalar(select(QcItem).where(QcItem.id == item_id).options(
        selectinload(QcItem.codes), selectinload(QcItem.operator), selectinload(QcItem.field_manager),
        selectinload(QcItem.people).selectinload(ItemPerson.user),
        selectinload(QcItem.protocol_creator)))
    if item is None or not scope.can_view(ctx, item):
        raise HTTPException(404, "ჩანაწერი ვერ მოიძებნა ან თქვენთვის ხელმისაწვდომი არ არის.")
    return item


@router.get("/items/{item_id}")
def detail(item_id: int, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    return _detail(request, ctx, db, item_id)


def _is_disputes(back) -> bool:
    return (back or "").split("?", 1)[0] == DISPUTES_URL


def _detail(request, ctx, db, item_id, back=None, queue=None, status_code=200, **extra):
    """ოქმის გვერდი. back / queue — POST-ის ხელახალ ჩვენებაზე (RESTORE_ACTIONS) ფორმიდან, სხვა დროს — query-დან."""
    item = _load(db, item_id, ctx)
    events = db.scalars(select(QcEvent).where(QcEvent.item_id == item.id)
                        .options(selectinload(QcEvent.actor)).order_by(QcEvent.id)).all()
    if ctx.role == D.ADMIN and item_revert.ready(db):          # FIX2 P2-6: flag და T-072-ის ცხრილები
        # T-072: ადმინს — სრული ისტორია; დამალული ნაბიჯი e.hidden (UI — ბაცად), e.revertible — წრეზე დაჭერა შეიძლება
        tl = item_revert.timeline_flags(db, item)
        events = db.scalars(select(QcEvent).where(QcEvent.item_id == item.id).options(selectinload(QcEvent.actor))
                            .order_by(QcEvent.id).execution_options(include_hidden=True)).all()
        for e in events:
            f = tl["flags"].get(e.id, {})
            e.hidden, e.revertible = f.get("hidden", False), f.get("revertible", False)
            e.revert_reason = f.get("reason")                  # FIX1 P1-2: რატომ ვერ ბრუნდება (PID_BLOCK) — წრის title
    atts = defaultdict(list)
    for a in db.scalars(select(Attachment).where(Attachment.item_id == item.id)):
        atts[a.event_id].append(a)
    if ctx.role in D.FIELD_ROLES:
        hidden = [e for e in events if e.action in scope.QC_INTERNAL_EVENTS]
        events = [e for e in events if e.action not in scope.QC_INTERNAL_EVENTS]
        sent = next((e for e in events if e.action == "sent"), None)
        for e in hidden:                      # გაგზავნამდე ატვირთული ფოტო გაგზავნასთან ჩანს
            moved = atts.pop(e.id, [])
            if moved and sent is not None:
                atts[sent.id].extend(moved)
    events = legacy_privacy.events_for(ctx.role, events, db, item)   # 🔐 ისტორიული ოპერატორი ველს არ ეგზავნება
    acts = available_actions(db, item, ctx.user, ctx.role)
    catalog = db.scalars(select(DefectCode).where(DefectCode.active.is_(True))
                         .order_by(DefectCode.sort)).all()
    # კონტროლი ველისთვის ანონიმურია (T-015) — ოპერატორი და გადანაწილება ველს არ გადაეცემა
    show_operator = ctx.role not in D.FIELD_ROLES
    surveyor_options, operators, manager_options = [], [], []
    if "save_review" in acts or "edit" in acts or "set_surveyors" in acts:
        have = {p.user_id for p in item.surveyors}
        # ოქმის მენეჯერ(ებ)ის გუნდი — რეალური წევრობით (team_members), არა სახელით; ერთი დამატებითი მოთხოვნა
        mgr_ids = {item.field_manager_id, *(p.user_id for p in item.managers)} - {None}
        team = set(db.scalars(team_members(mgr_ids))) if mgr_ids else set()
        surveyor_options = [(i, n, i in team) for i, n in db.execute(
            select(User.id, User.full_name).join(UserRole)
            .where(UserRole.role.in_([D.SURVEYOR, D.FIELD_MANAGER]), User.active.is_(True))
            .group_by(User.id, User.full_name)
            .order_by(User.full_name)).all() if i not in have]
    if "reassign" in acts and show_operator:
        operators = db.execute(select(User.id, User.full_name).join(UserRole)
                               .where(UserRole.role == D.QC_OPERATOR, User.active.is_(True))
                               .order_by(User.full_name)).all()
    if "assign_manager" in acts:
        manager_options = db.execute(select(User.id, User.full_name).join(UserRole)
                                     .where(UserRole.role == D.FIELD_MANAGER, User.active.is_(True))
                                     .order_by(User.full_name)).all()
    emails = defaultdict(list)
    if ctx.role in D.QC_ROLES:
        ev_by_time = {e.id: e for e in events}
        for m in db.scalars(select(EmailMessage).where(EmailMessage.item_id == item.id)
                            .options(selectinload(EmailMessage.to_user))):
            # მეილი იმ მოვლენასთან ჩანს, რომლის შემდეგაც შეიქმნა
            ev = max((e for e in ev_by_time.values() if e.at <= m.created_at), key=lambda e: e.id,
                     default=None)
            if ev is not None:
                emails[ev.id].append(m)
    qc_role = ctx.role in (D.QC_OPERATOR, D.QC_MANAGER)
    back = safe_path(back if back is not None else request.query_params.get("back"), "/qc" if qc_role else "/field")
    # ხედი (ფერები, მენიუ) — საიდანაც მოვიდა: QC სიიდან თუ ველის სიიდან
    view = "qc" if (qc_role or back.startswith("/qc")) else "field"
    if ctx.role in D.FIELD_ROLES:
        view = "field"
    queue = (queue if queue is not None else request.query_params.get("queue") == "1") and item.state == D.PENDING
    next_id = next_pending(db, ctx, item.id, section_kind(db, back, item.id))         if ctx.role == D.QC_OPERATOR and queue else None
    # დაბრუნებული პასუხის გადამოწმება (AWAITING_QC): შემდეგზე გადასვლა გადაწყვეტილების გარეშე (2026-11-18) — მხოლოდ QC მხარე
    skip_url = (f"/qc/returned/next?after={item.id}&back={quote(returned_list_url(back), safe='')}"
                if ctx.role in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN) and item.state == D.AWAITING_QC else None)
    # T-068a R13: „შემდეგი ოქმი“ არ დათანხმებულის გვერდზე — back-ის სიის მდგომარეობით და იმავე რიგით (qc.next_dispute_in_list)
    nxt = next_dispute_in_list(db, ctx, item.id, back, per_page(request, ctx)) if _is_disputes(back) else None
    next_url = f"/items/{nxt[0]}?back={quote(nxt[1], safe='')}" if nxt else None
    review = db.get(QcReview, item.id) if (ctx.role in (D.QC_MANAGER, D.ADMIN) or
                                           (ctx.role == D.QC_OPERATOR)) else None
    if review is not None:
        db.refresh(review, ["reviewer"])
    cc_only = (ctx.role == D.FIELD_MANAGER and is_item_manager(item, ctx.user)
               and not is_primary_manager(item, ctx.user))
    active = "disputes" if back.startswith("/qc/disagreements") else \
        "requests" if back.startswith(("/qc/requests", "/qc/delete-requests", "/qc/decision-changes")) else view
    qcm_card = ctx.role == D.QC_MANAGER and bool(item.dispute_count or item.state == D.AWAITING_QCM)
    dc_ctx = decision_change.detail_context(db, ctx, item)
    from ..services import protocol_meta                  # T-058: კოდის ყველა ოქმი (წყაროს მეტამონაცემი, READ-ONLY)
    return render(request, ctx, "items/detail.html", active=active, view=view,
        source_protocols=protocol_meta.for_item(db, item.cadcode),
        item=legacy_privacy.item_for(ctx.role, db, item), events=events, atts=atts, acts=acts, emails=emails,
        responses=allowed_responses(db, item.verdict) if item.verdict else [],
        manager_responses=allowed_responses(db, item.verdict) if item.verdict else [],
        responder=db.get(User, item.field_responder_id) if item.field_responder_id else None,
        # 🔐 2026-11-20: ღია მოთხოვნის ტექსტი (განმარტება QC მენეჯერისთვის) — მხოლოდ QC როლებს, ველს არა
        pending_req=pending_request(db, item) if ctx.role in D.QC_ROLES else None, review=review, cc_only=cc_only,
        catalog=catalog, catalog_map={c.code: c for c in catalog}, surveyor_options=surveyor_options,
        sv_max=MAX_SURVEYORS, rdraft=returned_draft(db, item) if "save_returned" in acts else None, edit_diffs=edit_changes.for_events(db, ctx.role, item, events),
        operators=operators, manager_options=manager_options, queue=queue, next_id=next_id, skip_url=skip_url,
        show_operator=show_operator,
        legacy_label=legacy_privacy.source_label(ctx.role, item),
        once=secrets.token_urlsafe(24),       # კომენტარის ფორმის ერთჯერადი token (T-019)
        zone_name=zone_names().get(item.zone or "", ""),
        recent_notes=qc_notes.recent_notes(db, ctx) if ctx.role == D.QC_OPERATOR else None,
        # განმეორებითი რეკომენდაცია (2026-11-18): {კოდი: რაოდენობა ≥ 3} — ფორმაში, კოდის არჩევისას (გაგზავნამდე)
        rec_repeat=repeat_codes.recommendation_repeat_map(db, item)
        if ctx.role == D.QC_OPERATOR and ('save_review' in acts or 'send' in acts or 'edit' in acts) else {},
        # QC მენეჯერი, „არ დათანხმებული“ ოქმი: საკუთარი კომენტარები ყველა ოქმიდან (რუკის ნაცვლად; ბოლო 5 თითო ფილტრზე)
        qcm_history=qc_notes.qcm_recent(db, ctx) if qcm_card else None,
        qcm_counts=qc_notes.qcm_counts(db, ctx) if qcm_card else None,
        show_false_fix=scope.can_see_false_fix(ctx),
        show_qc_error=scope.can_see_restricted_stats(ctx), back=back, back_url=back, next_url=next_url,
        # „განმეორებითი ხარვეზი“ — UI-დან ამოღებულია (2026-11-18); services/repeat_codes უცვლელია, აქ აღარ ითვლება
        # სპორადული: ამზომველი იმპორტისას ვერ მოიძებნა — ფაილის სახელი (მხოლოდ QC მხარეს); ამზომველს ოპერატორი ირჩევს
        archive=archive_routes.detail_context(db, ctx, item),   # წაშლის მოთხოვნა / არქივი (QCP_ARCHIVE)
        # QC გადაწყვეტილების შეცვლა (QCP_DECISION_CHANGE; services/decision_change.detail_context — UI კონტრაქტი)
        decision_change=dc_ctx,
        # „წინა პასუხები / რეაგირების ისტორია“ (services/response_history, 2026-11-20) — მხოლოდ ჩვენება
        response_history=response_history.history(db, ctx, item),
        # „არ დათანხმებული“ → QC ოპერატორთან დაბრუნება (services/operator_return.detail_context — UI კონტრაქტი)
        operator_return=operator_return.detail_context(db, ctx, item),
        # T-063: „არ ვეთანხმები“ ჯერ QC ოპერატორთან (services/dispute_operator.detail_context — UI კონტრაქტი)
        dispute_op=dispute_operator.detail_context(db, ctx, item),
        # T-063 §4: „მენეჯერის შენიშვნა“ ოპერატორისთვის (services/manager_note; ველს — None)
        manager_note=manager_note.for_detail(db, ctx, item),
        # QC ოპერატორის ერთიანი ბარათი „გადაწყვეტილების შეცვლის მოთხოვნა“ (services/change_requests, 2026-11-19)
        change_card=change_requests.operator_card(db, ctx, item, acts, dc_ctx),
        unresolved_surveyor=({"file_name": (item.sporadic_meta or {}).get("file_surveyor"),
                              "assigned": bool(item.surveyors)}
                             if ctx.role in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN)
                             and item.kind == D.SPORADIC and (item.sporadic_meta or {}).get("surveyor_unresolved")
                             else None),
        status_code=status_code, **extra)


# გაგზავნა სტატუსის გარეშე (2026-11-17): ამ მოქმედებების შეცდომაზე (WorkflowError) გადამისამართება აღარ ხდება — ოქმის
# გვერდი იმავე მისამართზე ხელახლა იხატება (200) შეცდომით და შევსებული ველებით (form_restore), რომ დაწერილი კომენტარი
# და უკვე არჩეული სტატუსები არ დაიკარგოს. ბაზაში არაფერი იწერება (rollback). ატვირთული ფაილი ვერ აღდგება — თავიდან.
RESTORE_ACTIONS = ("send", "qcm_codes", "qcm_submit")   # qcm_submit — QC მენეჯრის ერთიანი ფორმა (2026-11-19)
RESTORE_SKIP = ("version", "once", "action", "files", "back", "go_next")


def form_restore(form, data) -> dict:
    """ფორმის ტექსტური ველები შაბლონისთვის: {ველი: მნიშვნელობა}; მრავლობითი (surveyors, marks) — სიად. ფაილი — არა."""
    out = {k: v for k, v in data.items() if k not in RESTORE_SKIP and isinstance(v, str)}
    for k in ("surveyors", "marks"):
        if k in data:
            out[k] = [str(x) for x in form.getlist(k)]
    return out


def restorable(db, item_id, ctx, act) -> bool:
    """ხელახალი ჩვენება მხოლოდ შევსების შეცდომაზე: მოქმედება ამ როლს ამ მდგომარეობაში ნებადართული აქვს. უფლების
    ნაკლებობა / მოძველებული ფორმა — როგორც ადრე (გადამისამართება შეცდომით)."""
    item = _load(db, item_id, ctx)
    need = "qcm_stand" if act == "qcm_codes" else act
    return need in available_actions(db, item, ctx.user, ctx.role)


def missing_codes(db, item_id, data) -> list[str]:
    """ხარვეზის კოდები, რომლებზეც სტატუსი (code__<კოდი>) არ არის არჩეული — UI-ში მოსანიშნად (რამდენიმე ხარვეზი ერთად)."""
    from ..workflow import CODE_DECISIONS
    codes = db.scalars(select(QcItemCode.code).where(QcItemCode.item_id == item_id).order_by(QcItemCode.code)).all()
    return [c for c in codes if data.get(f"code__{c}") not in CODE_DECISIONS]


MESSAGES = {
    "save_review": "შენახულია (ჯერ არ გაგზავნილა).", "send": "გაიგზავნა.",
    "edit": "ცვლილება შენახულია.", "set_surveyors": "ამზომველები შეიცვალა.", "change_verdict": "სტატუსი შეიცვალა.",
    "request_verdict_change": "მოთხოვნა გაეგზავნა QC მენეჯერს.",
    "approve_verdict_change": "სტატუსის შეცვლა დადასტურდა.",
    "reject_verdict_change": "მოთხოვნა უარყოფილია.",
    "field_respond": "პასუხი გაიგზავნა.",
    "manager_approve": "„არ ვეთანხმები“ დადასტურდა — გადაეგზავნა QC მენეჯერს.",
    "manager_reject": "დაუბრუნდა ამზომველს.", "manager_respond": "პასუხი გაიგზავნა.",
    "qcm_stand": "ახსნა გაიგზავნა ველზე.",
    "operator_return_to_field": "ოქმი დაუბრუნდა ამზომველს შენიშვნით.",
    "qcm_field_right": "ველი მართალია — ოქმი დადებითით დაიხურა, აღირიცხა ოპერატორის შეცდომა.",
    "qcm_both_right": "ორივე მართალია — ოქმი დადებითით დაიხურა.",
    "qc_confirm": "დადასტურებულია — შემთხვევა დაიხურა.",
    "qc_return": "დაბრუნებულია.", "resolve_clarification": "სტატუსი მიენიჭა.",
    "qc_close_no_fix": "დაიხურა გამოსწორების გარეშე.",
    "save_returned": "შენახულია (გადამოწმება ჯერ არ დასრულებულა).",
    "qcm_submit": "გადაწყვეტილება და შეფასება გაიგზავნა.",
    "clarify_again": "კითხვა გაიგზავნა.", "reassign": "გადანაწილდა.",
    "assign_manager": "მენეჯერი მიეწერა.", "review": "შეფასება შენახულია.",
    "comment": "კომენტარი დაემატა.",
    "operator_note_to_qcm": "კომენტარი QC მენეჯერს დაემატა.",
    "operator_dispute_stand": "ხარვეზი რჩება — ოქმი გადაეცა QC მენეჯერს.",
    "operator_dispute_field_right": "ველი მართალია — ოქმი დადებითით დაიხურა, აღირიცხა QC შეცდომა.",
    "edit_return_note": "დაბრუნების შენიშვნა შეიცვალა.",
}
# ველის როლით QC-ის როლი არ ჩანს (T-031) — მხოლოდ ის, რაც ველს შეიძლება გამოუჩნდეს და განსხვავდება
FIELD_MESSAGES = {
    "manager_approve": "„არ ვეთანხმები“ დადასტურდა — გადაეგზავნა ხარისხის კონტროლს.",
}


# T-042 QA P1-01 (2026-11-25): ოქმი პარალელურად წაიშალა (Desktop run-ის გაუქმება) — QC ჩაწერა უარყოფილია,
# არაფერი ინახება. პასუხი — არსებული QC conflict მექანიზმი (303 + შეტყობინება), ოქმის სიაზე (ოქმის გვერდი აღარ არის).
GONE_MSG = "ოქმი წაიშალა (განაწილება გაუქმდა) — ცვლილება არ შეინახა."


def _item_gone(db, item_id) -> bool:
    """ბაზიდან, ახლა (identity map-ის გარეშე)."""
    return db.scalar(select(QcItem.id).where(QcItem.id == item_id)) is None


def _gone(ctx, back, item_id):
    if back.startswith(f"/items/{item_id}"):
        back = "/field" if ctx.role in D.FIELD_ROLES else "/qc"
    return redirect(back, err=GONE_MSG)


@router.post("/items/{item_id}/action")
async def action(item_id: int, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    same_origin(request)
    item = _load(db, item_id, ctx)
    form = await request.form()
    data = {k: form.get(k) for k in form.keys() if k not in ("files", "surveyors", "marks")}
    if "surveyors_present" in form:
        data["surveyors"] = [x for x in form.getlist("surveyors") if str(x).strip()]
    data["marks"] = form.getlist("marks")
    files = [f for f in form.getlist("files") if getattr(f, "filename", "")]
    act = data.get("action", "")
    if act == "qcm_return_to_operator":         # T-064: მოქმედება მოხსნილია (ლუკა, 2026-12-02)
        raise HTTPException(403, "ოპერატორთან ხელახლა დაბრუნება აღარ გამოიყენება.")
    back = safe_path(data.get("back"), f"/items/{item_id}")
    msg, wanted = None, False
    unsent = item.first_sent_at is None
    # T-068c (Codex NO-GO 91bae21, P2): „შემდეგი“ — გადაწყვეტილებამდე აღებული რიგით (ზუსტი ანკერი; ოქმი მერე სიიდან გადის)
    succ = (dispute_successors(db, ctx, item.id, back, per_page(request, ctx))
            if act == "qcm_submit" and ctx.role in D.QC_ROLES and _is_disputes(back) else None)
    try:
        if act == "qcm_submit":                # QC მენეჯერის ერთიანი ფორმა — ორივე ნაწილი ერთ ტრანზაქციაში
            if files:
                raise WorkflowError("ამ ფორმას ფაილი არ ერთვის.")
            data["marks"] = form.getlist("marks")
            ev = qcm_submit(db, item, ctx.user, ctx.role, data)
        else:
            ev = apply(db, item, ctx.user, ctx.role, act, data, files)
        if act == "qcm_codes":                  # კოდების მიხედვით → შედეგი ძველი მოქმედებაა (qcm_stand / qcm_field_right)
            act = ev.action
        if ctx.role in D.QC_ROLES and (ev.action == "return_note_edited"      # T-047: ყოველთვის (ველს)
                                       or (str(data.get("notify")) == "on" and ev.action in NOTIFY_ACTIONS)):
            wanted = True
            msg = notify.queue(db, item, ev, ctx.user, ev.action, base_url=str(request.base_url))
        db.commit()
        if unsent and item.first_sent_at is not None:         # T-044 §5 — პირველი გაგზავნის შემდეგ, ცალკე ტრანზაქცია
            from .pool import after_send
            after_send(db, ctx)
    except DuplicateError as e:                # იგივე ფორმა მეორედ — ახალი მოვლენა/მეილი არ არის
        db.rollback()
        discard_new_files(db)
        return redirect(f"/items/{item_id}", ok=str(e))
    except ConflictError as e:
        db.rollback()
        discard_new_files(db)
        if _item_gone(db, item_id):             # ვერსიის CAS 0 მწკრივზე — ოქმი წაიშალა
            return _gone(ctx, back, item_id)
        db.refresh(item)
        if act == "field_respond" and item.field_response and item.field_responded_at:
            who = db.get(User, item.field_responder_id) if item.field_responder_id else None
            name = anon.actor_name(ctx.role, who, D.SURVEYOR) if who else "სხვამ"   # ველის პასუხი (🔐 P1)
            return redirect(f"/items/{item_id}", err=(
                f"ამ ოქმზე პასუხი უკვე გაგზავნა {name}"
                f" ({item_dt(item, 'field_responded_at')}) — ერთ კოდზე ერთი პასუხი იგზავნება. "
                "შეგიძლიათ კომენტარი დაამატოთ."))
        return redirect(f"/items/{item_id}", err=str(e))
    except WorkflowError as e:
        db.rollback()
        discard_new_files(db)
        db.expire_all()
        if act in RESTORE_ACTIONS and restorable(db, item_id, ctx, act):
            return _detail(request, ctx, db, item_id, back=back, queue=bool(data.get("go_next")), status_code=200,
                           err=str(e), form_restore=form_restore(form, data), form_restore_action=act,
                           form_restore_missing=missing_codes(db, item_id, data) if act == "qcm_codes" else [])
        return redirect(f"/items/{item_id}?back={quote(back)}", err=str(e))
    except (IntegrityError, StaleDataError):
        db.rollback()
        discard_new_files(db)
        if _item_gone(db, item_id):             # FK / UPDATE წაშლილ ოქმზე (მაგ. კომენტარი) — კონტროლირებადი უარი
            return _gone(ctx, back, item_id)
        raise                                   # 🔐 სხვა DB შეცდომა არ იმალება
    except Exception:
        db.rollback()
        discard_new_files(db)
        raise
    keep_new_files(db)
    notice = ""
    if msg is not None:                         # გაგზავნა — მხოლოდ წარმატებული commit-ის შემდეგ
        notify.deliver(db, msg)
        notice = (" ✉ მეილი გაიგზავნა." if msg.status == "sent" else
                  " ✉ მეილი მომზადდა (SMTP ჯერ არ არის — ჩანს ადმინისტრირება → მეილები)."
                  if msg.status == "preview" else
                  " ✉ მეილი ვერ გაიგზავნა (ჩანს ადმინისტრირება → მეილები)." if msg.status == "failed"
                  else " ✉ მენეჯერს ელფოსტა არ აქვს რეგისტრირებული.")
    elif wanted:                                # დასაშვები ადრესატი არ არის — მოქმედება მაინც სრულდება (T-030)
        notice = " ✉ წერილი არ შეიქმნა — ოქმს საველე მენეჯერი არ ჰყავს."
    ok =MESSAGES.get(act, "შესრულდა.") + notice
    if act in ("save_review", "send") and ctx.role == D.QC_OPERATOR:      # განმეორებითი რეკომენდაცია (2026-11-18)
        from ..services import repeat_codes
        db.refresh(item)
        ok += repeat_codes.recommendation_warning(db, item)
    if act in ("send", "save_review") and data.get("go_next") and ctx.role == D.QC_OPERATOR:
        k = section_kind(db, back, item.id)            # იგივე განყოფილება (სისტემური / სპორადული), 2026-11-17
        nid = next_pending(db, ctx, item.id, k)
        if nid:
            return redirect(f"/items/{nid}?back={quote(todo_url(k), safe='')}&queue=1",
                            ok=ok + " გაიხსნა შემდეგი ოქმი.")
    if act in ("qc_confirm", "qc_return", "qc_close_no_fix") and ctx.role in D.QC_ROLES:
        # დაბრუნებულის გადამოწმება („შესწორდა“ / „არ შესწორდა“) წარმატებით → შემდეგი დაბრუნებული ოქმი („უკან მობრუნებული“-ს
        # რიგი და აქტიური ფილტრები); აღარ დარჩა → სიაში. შეცდომა ზემოთ ბრუნდება ოქმზე (2026-11-17)
        lst = returned_list_url(back)
        nid = next_returned(db, ctx, item.id, lst, wrap=True)
        if nid:
            return redirect(f"/items/{nid}?back={quote(lst)}", ok=ok + " გაიხსნა შემდეგი ოქმი.")
        return redirect(lst, ok=ok + " დაბრუნებული ოქმი აღარ დარჩა.")
    if ctx.role in D.FIELD_ROLES and act in FIELD_MESSAGES:     # T-031: ველს QC-ის როლი არ უჩანს
        ok = FIELD_MESSAGES[act] + notice
    if act == "qcm_submit" and ctx.role in D.QC_ROLES:             # შემდეგი „არ დათანხმებული“ (სიის რიგით)
        # T-068a R13 / T-068c: სიიდან მოსულს — იმავე ქვე-ჩანართით / ფილტრებით / რიგით (გადაწყვეტილებამდე აღებული
        # მომდევნოებიდან პირველი, ვინც ახლაც სიაშია). ფილტრიანი სიის ბოლოს — იმავე (დადასტურებულ) სიაზე, არა ზოგადზე.
        lst = dispute_back_url(db, ctx, back) if _is_disputes(back) else None
        if lst is not None:
            nxt = next_dispute_in_list(db, ctx, item.id, back, per_page(request, ctx), after=succ)
            if nxt:
                return redirect(f"/items/{nxt[0]}?back={quote(nxt[1], safe='')}", ok=ok + " გაიხსნა შემდეგი ოქმი.")
            return redirect(lst, ok=ok + " ამ სიაში არ დათანხმებული ოქმი აღარ დარჩა.")
        nid = next_dispute(db, ctx, item.id)
        if nid:
            return redirect(f"/items/{nid}?back={quote('/qc/disagreements')}", ok=ok + " გაიხსნა შემდეგი ოქმი.")
        return redirect("/qc/disagreements", ok=ok + " არ დათანხმებული ოქმი აღარ დარჩა.")
    if act in ("send", "qc_confirm", "qcm_field_right", "qcm_both_right", "qcm_stand") and data.get("back"):
        return redirect(back, ok=ok)
    if _is_disputes(back):                      # T-068a R13: ოქმზე დარჩენისას სიის მდგომარეობა („შემდეგი“ / „უკან“) არ იკარგება
        return redirect(f"/items/{item_id}?back={quote(back, safe='')}", ok=ok)
    return redirect(f"/items/{item_id}", ok=ok)


@router.get("/attachments/{att_id}")
def attachment(att_id: int, ctx=Depends(current), db=Depends(get_db, scope="function")):
    a = db.get(Attachment, att_id)
    if a is None:
        raise HTTPException(404, "ფაილი ვერ მოიძებნა.")
    _load(db, a.item_id, ctx)                       # ხილვადობის შემოწმება
    path = UPLOAD_DIR / str(a.item_id) / a.stored_name
    if not path.exists():
        raise HTTPException(404, "ფაილი ვერ მოიძებნა.")
    return FileResponse(path, media_type=a.content_type, filename=a.filename,
                        content_disposition_type="inline")
