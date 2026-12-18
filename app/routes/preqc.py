# -*- coding: utf-8 -*-
"""Pre-QC: preserved demo source and received Validator results.

Admin sees every result; field roles use scoped ownership; QC roles are denied.
"""
import datetime as dt
import json
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select, false
from sqlalchemy.orm import selectinload

from .. import config
from .. import domain as D
from .. import scope
from ..services import preqc_f2, preqc_map, preqc_present, preqc_review
from ..db import get_db
from ..models import Mission, PreqcCheck, PreqcFinding, Setting, User, QcItem, PreqcValidation
from ..services.preqc_ingest import (CURRENT_ORDER, current_only, history as validation_history, link_status, link_statuses, payload_protocol,
                                     visible_validations)
from ..security import current
from ..services.preqc_demo import mission_day, schedule_for
from .common import paginate, qs, render

router = APIRouter()
STATUS_LABELS = {"pass": "მზადაა", "warn": "გასასწორებელია (რეკომენდაცია)",
                 "review": "ხელით გადასამოწმებელი", "fail": "გასასწორებელია"}


def _guard(ctx):
    if not scope.can_see_preqc(ctx):
        raise HTTPException(403, "Pre-QC \u10ee\u10d4\u10da\u10db\u10d8\u10e1\u10d0\u10ec\u10d5\u10d3\u10dd\u10db\u10d8\u10d0 \u10d0\u10d3\u10db\u10d8\u10dc\u10d8\u10e1\u10e2\u10e0\u10d0\u10e2\u10dd\u10e0\u10d8\u10e1\u10d7\u10d5\u10d8\u10e1, \u10d0\u10db\u10d6\u10dd\u10db\u10d5\u10d4\u10da\u10d8\u10e1\u10d0 \u10d3\u10d0 \u10e1\u10d0\u10d5\u10d4\u10da\u10d4 \u10db\u10d4\u10dc\u10d4\u10ef\u10d4\u10e0\u10d8\u10e1\u10d7\u10d5\u10d8\u10e1.")


def _scope(stmt, ctx):
    if ctx.role == D.ADMIN:
        return stmt
    # 🔐 `preqc_checks` is the synthetic demo table; a real result reaches field roles only through
    # visible_validations (HMAC gate). A non-demo row here is never shown to them.
    if ctx.role == D.SURVEYOR:
        return stmt.where(PreqcCheck.surveyor_id == ctx.user.id, PreqcCheck.is_demo.is_(True))
    if ctx.role == D.FIELD_MANAGER:
        return stmt.where(PreqcCheck.field_manager_id == ctx.user.id, PreqcCheck.is_demo.is_(True))
    return stmt.where(false())


@router.get("/preqc")
def preqc(request: Request, page: int = 1, ctx=Depends(current), db=Depends(get_db, scope="function")):
    _guard(ctx)
    p = {k: v for k, v in request.query_params.items() if k not in ("ok", "err")}   # შეტყობინება გვერდებს არ გაჰყვება
    missions = db.scalars(select(Mission).order_by(Mission.n)).all()
    lag_s = db.get(Setting, "preqc_lag_days")
    lag = int(lag_s.value) if lag_s else 2
    today = dt.date.today()
    cur, cur_day = mission_day(missions, today)
    demo_mission = db.get(Mission, 14)
    stmt = _scope(select(PreqcCheck), ctx)
    if p.get("surveyor", "").isdigit():
        stmt = stmt.where(PreqcCheck.surveyor_id == int(p["surveyor"]))
    if p.get("status") in STATUS_LABELS:
        stmt = stmt.where(PreqcCheck.status == p["status"])
    if p.get("day"):
        try:
            stmt = stmt.where(PreqcCheck.protocol_date == dt.date.fromisoformat(p["day"]))
        except ValueError:
            pass
    if p.get("code"):
        stmt = stmt.where(PreqcCheck.id.in_(select(PreqcFinding.check_id)
                                            .where(PreqcFinding.official_code == p["code"])))
    all_checks = db.scalars(_scope(select(PreqcCheck), ctx)
                           .options(selectinload(PreqcCheck.findings))).all()
    st = Counter(c.status for c in all_checks)
    codes = Counter(f.official_code for c in all_checks for f in c.findings if f.official_code)
    per_surv = defaultdict(Counter)
    for c in all_checks:
        per_surv[c.surveyor_id][c.status] += 1
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(per_surv)))}
    by_day = Counter(c.protocol_date for c in all_checks)
    stmt = stmt.options(selectinload(PreqcCheck.findings), selectinload(PreqcCheck.surveyor)) \
        .order_by(PreqcCheck.checked_on.desc(), PreqcCheck.id.desc())
    rows, total, page, pages = paginate(db, stmt, page, 30)
    avg = round(sum(c.score for c in all_checks) / len(all_checks)) if all_checks else None
    return render(request, ctx, "preqc/index.html", active="preqc", rows=rows, total=total,
                  page=page, pages=pages, p=p, qs=lambda **o: qs(p, **o), status=st,
                  codes=codes.most_common(10), per_surv=per_surv, names=names, avg=avg,
                  n=len(all_checks), labels=STATUS_LABELS, current=cur, cur_day=cur_day, lag=lag,
                  sched_cur=schedule_for(cur, lag, today) if cur else [],
                  sched_demo=schedule_for(demo_mission, lag, today) if demo_mission else [],
                  demo_mission=demo_mission, by_day=by_day, **_validator_context(db, ctx, p))


def _note_ok(ctx) -> bool:
    """„შენიშვნა“ ღილაკები — იგივე ჩამკეტი, რაც /notes-ის Pre-QC კონტექსტს (სერვერი შენახვისას ისევ ამოწმებს)."""
    from ..services import feedback
    return feedback.can_use(ctx) and feedback.preqc_allowed(ctx)


@router.get("/preqc/stats")
def preqc_stats_page(request: Request, date_from: str = "", date_to: str = "", surveyor: str = "", manager: str = "",
                     ctx=Depends(current), db=Depends(get_db, scope="function")):
    """რეალური Pre-QC სტატისტიკა (`preqc_validations`); 🔐 წვდომა — visible_validations(ctx)."""
    _guard(ctx)
    from ..services import preqc_stats
    f = {"date_from": date_from, "date_to": date_to, "surveyor": surveyor, "manager": manager}
    return render(request, ctx, "preqc/stats.html", active="preqc", f=f, st=preqc_stats.compute(db, ctx, f),
                  LABELS=preqc_stats.LABELS, STATUSES=preqc_stats.STATUSES)


@router.get("/preqc/{check_id}")
def preqc_detail(check_id: int, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    _guard(ctx)
    c = db.scalar(_scope(select(PreqcCheck).where(PreqcCheck.id == check_id), ctx)
                  .options(selectinload(PreqcCheck.findings), selectinload(PreqcCheck.surveyor)))
    if c is None:
        raise HTTPException(404, "შემოწმება ვერ მოიძებნა.")
    return render(request, ctx, "preqc/detail.html", active="preqc", c=c, labels=STATUS_LABELS)

TBILISI_OFFSET = dt.timedelta(hours=4)


class _Matched:
    """Read-only view: a received snapshot with the case matched at read time (not the stored item_id)."""
    def __init__(self, row, item_id, link=None):
        self._row, self.item_id, self.link = row, item_id, link

    def __getattr__(self, name):
        return getattr(self._row, name)


def _filter_rows(rows, p):
    """სექციის ფილტრი. ერთი წესი სიისთვისაც და წაშლისთვისაც (section_numbers) — რაც ჩანს, ზუსტად ის წაიშლება."""
    state, filtered = preqc_present.display_state, rows
    if p.get("v_status") in STATUS_LABELS:
        filtered = [r for r in filtered if state(r.payload) == p["v_status"]]
    if p.get("v_protocol"):
        filtered = [r for r in filtered if p["v_protocol"] in r.payload["protocol"]["protocol_number"]]
    if p.get("v_code", "").strip():
        code = p["v_code"].strip().upper()                 # შიდა ან ოფიციალური კოდი, რეგისტრის მიუხედავად
        filtered = [r for r in filtered if any(code in ((f.get("code") or "").upper(), (f.get("official_code") or "").upper())
                                               for f in r.payload["findings"])]
    if p.get("v_day"):
        try:
            day = dt.date.fromisoformat(p["v_day"])
            # checked_at ინახება UTC-ში; დღე — თბილისის დროით (UTC+4, ზამთრის/ზაფხულის გადართვის გარეშე)
            filtered = [r for r in filtered if (r.checked_at + TBILISI_OFFSET).date() == day]
        except ValueError:
            pass
    return filtered


SECTION_FILTERS = ("v_protocol", "v_status", "v_code", "v_day")


def section_filter(p):
    """(მოქმედი ფილტრი, არასწორია?). სია არასწორ სტატუსს და დღეს უგულებელყოფს; წაშლა — არა: ფილტრი „ყველად“ არ იქცევა."""
    f = {k: p[k] for k in SECTION_FILTERS if p.get(k) and (k != "v_code" or p[k].strip())}
    bad = "v_status" in f and f["v_status"] not in STATUS_LABELS
    try:
        dt.date.fromisoformat(f.get("v_day", "2026-01-01"))
    except ValueError:
        bad = True
    return f, bad


def section_numbers(db, p) -> list:
    """ოქმები, რომლებსაც Admin ამ სექციაში ამ ფილტრით ხედავს. ცარიელი ან არასწორი ფილტრი → არაფერი."""
    f, bad = section_filter(p)
    if bad or not f:
        return []
    return [r.payload["protocol"]["protocol_number"]
            for r in _filter_rows(db.scalars(select(PreqcValidation).where(current_only())).all(), f)]


def _validator_context(db, ctx, p):
    # Latest per protocol; field roles only see protocols that match exactly one authorized case at read time.
    order = CURRENT_ORDER
    latest = current_only()                     # ყველა ვალიდაციით (არა როლის ხილულით) — ძველი არასოდეს ხდება „მიმდინარე“
    if ctx.role == D.ADMIN:
        # „დაუკავშირებელი" — მიმდინარე მდგომარეობით (წაკითხვისას), არა მიღების მომენტის item_id-ით:
        # ოქმი შეიძლება მოგვიანებით იმპორტდეს. ბაზაში არაფერი იწერება.
        received = db.scalars(select(PreqcValidation).where(latest).order_by(*order)).all()
        links = link_statuses(db, [r.payload["protocol"]["protocol_number"] for r in received])
        rows = [_Matched(r, links[r.payload["protocol"]["protocol_number"]]["item_id"],
                         links[r.payload["protocol"]["protocol_number"]]) for r in received]
    else:
        # QC-ის შემთხვევა (თუ ხილულია) → /preqc/validator/{item}; QC-მდე მიღებული (ტოკენის მფლობელით) → /preqc/received/{id}
        # 🔐 საველე ხედი: დამალული (REVIEW / უარყოფილი / გათიშული) ხარვეზი payload-ში აღარ არის — სერვერზე
        received = preqc_review.for_ctx(db, ctx, db.scalars(visible_validations(ctx).where(latest).order_by(*order)).all())
        numbers = {r.payload["protocol"]["protocol_number"] for r in received}
        cases = dict(db.execute(scope.preqc_items_query(ctx).with_only_columns(QcItem.protocol_number, QcItem.id)
                                .where(QcItem.protocol_number.in_(numbers))).all()) if numbers else {}
        rows = [_Matched(r, cases.get(r.payload["protocol"]["protocol_number"])) for r in received]
    state = preqc_present.display_state                      # მთვლელი, ფილტრი და წარწერა — ერთი წესით (= Desktop)
    counts = Counter(state(row.payload) for row in rows)
    scores = [row.payload["result"]["score"] for row in rows if row.payload["result"]["score"] is not None]
    average = round(sum(scores)/len(scores)) if scores else None
    blocking = sum(row.payload["result"]["blocking"] for row in rows)
    filtered = _filter_rows(rows, p)
    total = len(filtered)
    pages = max(1, (total+29)//30)
    try:
        page = min(pages, max(1, int(p.get("v_page", 1))))
    except ValueError:
        page = 1
    return dict(validator_rows=filtered[(page-1)*30:page*30], validator_total=total,
                validator_page=page, validator_pages=pages, validator_n=len(rows),
                validator_counts=counts, validator_avg=average, validator_blocking=blocking,
                validator_filter=section_filter(p) if ctx.role == D.ADMIN else None,
                validator_received_n=db.scalar(select(func.count()).select_from(visible_validations(ctx).subquery())) if ctx.role == D.ADMIN else None,
                validator_qs=lambda **o: qs(p, **{"v_page" if k=="page" else k:v for k,v in o.items()}))


@router.get("/preqc/validator/{item_id}")
def validator_detail(item_id: int, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    _guard(ctx)
    item = db.scalar(scope.preqc_items_query(ctx).where(QcItem.id == item_id))
    if item is None:
        raise HTTPException(404, "შემოწმება ვერ მოიძებნა.")
    snapshots = preqc_review.for_ctx(db, ctx, validation_history(db, item.id, ctx))
    if not snapshots:
        raise HTTPException(404, "შემოწმება ვერ მოიძებნა.")
    return render(request, ctx, "preqc/validator_detail.html", active="preqc",
                  item=item, protocol_number=item.protocol_number, preqc_history=snapshots,
                  preqc_latest_id=snapshots[0].validation_id, preqc_selected_is_latest=True,
                  preqc_present=preqc_present.present_all(snapshots),
                  preqc_link=link_status(db, item.protocol_number) if ctx.role == D.ADMIN else None,
                  preqc_map=_map_summaries(db, ctx, snapshots), preqc_f2=_f2_summaries(db, ctx, snapshots))


def _map_summaries(db, ctx, snapshots):
    # 🗺 the snapshots are already scoped (visible_validations); None hides the map block (flag off) — no geometry on the page
    # 🔐 საველე როლი: დამალული არა-PASS ხარვეზის მქონე ვალიდაციის რუკა არ ჩანს (რუკის ბმულები ხარვეზის კოდებს ასახავს)
    if not (config.PREQC_MAP and scope.can_see_preqc(ctx)):
        return None
    if ctx.role != D.ADMIN:
        snapshots = [s for s in snapshots if not preqc_review.issue_hidden(db, s)]
    return preqc_map.summaries(db, snapshots)


def _f2_summaries(db, ctx, snapshots):
    # 🔐 F2 — Admin only; the page gets the state, never the text (the text is fetched by an audited POST)
    return preqc_f2.summaries(db, snapshots) if config.PREQC_F2 and ctx.role == D.ADMIN else None



@router.get("/preqc/received/{validation_id}")
def received_detail(validation_id: str, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    # Admin can inspect every received snapshot, including unlinked/ambiguous ones; a field role only one it may see
    # (its own / its team's, also before QC) — otherwise 404, existence not revealed.
    # Group history by the supplied protocol number without inventing a QC-case link.
    _guard(ctx)
    received = db.scalar(visible_validations(ctx).where(PreqcValidation.validation_id == validation_id))
    if received is None:
        raise HTTPException(404, "Validation not found")
    protocol = received.payload["protocol"]["protocol_number"]
    snapshots = db.scalars(visible_validations(ctx).where(
        PreqcValidation.payload["protocol"]["protocol_number"].as_string() == protocol
    ).order_by(*CURRENT_ORDER)).all()
    # The page shows preqc_history[0]: here that is the opened snapshot, not the protocol's newest one, so a newer
    # check never hides an older one's map/F2. The rest stays newest first; summaries cover every snapshot by id.
    latest_id = snapshots[0].validation_id if snapshots else validation_id
    history = preqc_review.for_ctx(db, ctx, [received] + [s for s in snapshots if s.validation_id != validation_id])
    received = history[0]
    return render(request, ctx, "preqc/validator_detail.html", active="preqc",
                  protocol_number=protocol, preqc_history=history, received=received,
                  preqc_latest_id=latest_id, preqc_selected_is_latest=latest_id == validation_id,
                  note_ok=_note_ok(ctx),
                  preqc_present=preqc_present.present_all(history),
                  preqc_link=link_status(db, protocol) if ctx.role == D.ADMIN else None,
                  preqc_map=_map_summaries(db, ctx, history),
                  preqc_f2=_f2_summaries(db, ctx, history))


@router.post("/preqc/received/{validation_id}/f2")
def received_f2(validation_id: str, request: Request, db=Depends(get_db, scope="function")):
    # 🔐 full F2 text: Admin only, explicit request (POST → same-origin CSRF check, never prefetched or cached),
    #    audited before the text leaves the server; ASCII JSON keeps NUL / unpaired surrogates intact.
    #    Switched off → 404 for everyone (anonymous included): the flag is checked before login (not Depends(current)).
    if not config.PREQC_F2:
        raise HTTPException(404, "Not Found")
    ctx = current(request)
    if ctx.role != D.ADMIN:
        raise HTTPException(403, "Administrator access required")
    doc = preqc_f2.reveal(db, ctx.user, validation_id, request)
    return Response(json.dumps(doc, ensure_ascii=True), media_type="application/json",
                    headers={"Cache-Control": "no-store"})


@router.get("/preqc/received/{validation_id}/map.json")
def received_map(validation_id: str, request: Request, db=Depends(get_db, scope="function")):
    # 🗺 read-only; Admin — any map, field roles — only a validation they may see (else 404, existence not revealed).
    #    Switched off → 404 as if the route did not exist — for everyone, anonymous visitors included,
    #    so the flag check runs before authentication (not as Depends(current)).
    if not config.PREQC_MAP:
        raise HTTPException(404, "Not Found")
    ctx = current(request)
    if not scope.can_see_preqc(ctx):
        raise HTTPException(403, "Pre-QC access required")
    if ctx.role != D.ADMIN:
        row = db.scalar(visible_validations(ctx).where(PreqcValidation.validation_id == validation_id))
        if row is None or preqc_review.issue_hidden(db, row):
            raise HTTPException(404, "Map not found")
    doc = preqc_map.read(db, validation_id)
    if doc is None:
        raise HTTPException(404, "Map not found")
    if ctx.role != D.ADMIN:
        # 🔐 ბმული ხარვეზის კოდს ატარებს — საველე როლს მხოლოდ მისთვის ხილული ხარვეზისა (UNKNOWN და დამალული — არა)
        shown = {f.get("code") for f in preqc_review.one_for_ctx(db, ctx, row).payload.get("findings") or []}
        doc["links"] = [link for link in doc["links"] if link["code"] in shown]
    return JSONResponse(doc, headers={"Cache-Control": "no-store"})
