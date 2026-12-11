# -*- coding: utf-8 -*-
"""სტატისტიკა — როლის მიხედვით განსხვავებული განყოფილებები, ერთიანი გამოთვლით."""
import copy
import datetime as dt
import io
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from .. import domain as D
from .. import scope
from ..config import DEV_PAGES
from ..db import get_db
from ..models import DefectCode, Mission
from ..security import cache_scope, current
from ..services.heavy import heavy, stats_slot
from ..services import code_decisions as CD
from ..services import operator_stats as OS
from ..services import report_adjustments as RA
from ..services import stat_reports as SR
from ..services import stats as S
from ..services import stats_scheduler as SCHEDULE
from ..services import stats_snapshots as SNAP
from .common import render
from .items import zone_names
from .report_adjustments import PLAN_PAGE

router = APIRouter()

SECTIONS = {
    # კოორდინატორი — ოპერატორების ცხრილი და შეზღუდული სტატისტიკა (2026-11-11, სალომე; ადრე T-015 — არა)
    D.COORDINATOR: ["kpi", "trend", "operators", "managers", "surveyors", "codes", "zones", "restricted"],
    # სამსახურის უფროსი — ოპერატორების ცხრილი და შეზღუდული სტატისტიკა (2026-11-18, სალომე — გაფართოებული წვდომა)
    D.HEAD_OF_SERVICE: ["kpi", "trend", "operators", "managers", "surveyors", "codes", "zones", "restricted"],
    D.ADMIN: ["kpi", "trend", "operators", "managers", "surveyors", "codes", "zones", "restricted"],
    D.QC_MANAGER: ["kpi", "trend", "operators", "managers", "codes", "zones", "restricted"],
    D.QC_OPERATOR: ["kpi", "trend", "operators", "codes", "zones"],
    D.FIELD_MANAGER: ["kpi", "trend", "surveyors", "codes", "zones", "restricted"],
    D.SURVEYOR: ["kpi", "trend", "codes", "zones"],
}


def compute(db, ctx, f):
    with CD.request_cache(db):                       # QC მენეჯერის გადაწყვეტილებები — ერთხელ მთელ გამოთვლაზე
        return _compute(db, ctx, f)


def _compute(db, ctx, f):
    sec = [s for s in SECTIONS.get(ctx.role, ["kpi"])
           if s != "operators" or scope.can_see_operator_stats(ctx)]
    out = {"role": ctx.role, "sections": sec, "source": f.get("source", S.SOURCE_ALL)}
    if "kpi" in sec:
        out["kpi"] = S.kpi(db, ctx, f)
    if "trend" in sec:
        days = S.decision_days(db, ctx, f)
        out["trend"] = S.trend(db, ctx, f, days=days)
        out["trend_daily"] = S.trend(db, ctx, f, by="day", days=days)
        out["trend_monthly"] = S.trend(db, ctx, f, by="month", days=days)
        out["decisions_undated"] = S.undated_decisions(db, ctx, f)
    if "operators" in sec:
        out["operators"] = S.by_operator(db, ctx, f)
        out["operators_range"] = {"date_from": S._day(f.get("date_from")), "date_to": S._day(f.get("date_to")),
                                  "backlog_as_of": S.stats_today().isoformat()}
    if "managers" in sec:
        out["managers"] = S.by_manager(db, ctx, f)
        out["teams"] = S.teams(db, ctx, f, managers=out["managers"])     # მენეჯერი → ამზომველი (ოქმის მიხედვით)
    if "surveyors" in sec:
        out["surveyors"] = S.by_surveyor(db, ctx, f)
    if "codes" in sec:
        out["codes"] = S.codes(db, ctx, f)
        out["code_catalog"] = S.code_catalog(db)        # ცნობარი ცხრილისთვის (ნულოვანი კოდებიც)
    if "zones" in sec:
        out["zones"] = S.zones(db, ctx, f, zone_names())
    if "restricted" in sec:
        out["restricted"] = S.restricted(db, ctx, f)
    from ..services import checked_answers as CA          # T-063 §5 — მხოლოდ QC მენეჯერი / ადმინი
    if CA.allowed(ctx):
        out["checked_answers"] = CA.for_filters(db, f, ctx)
    if OS.allowed(ctx):          # ოპერატორების შედარება / რეპორტები — QC მენეჯერი, ადმინი, კოორდინატორი, სამსახურის უფროსი
        tb = S.trend_by_operator(db, ctx, f)
        out["trend_by_operator"] = tb["operators"]
        out["trend_by_operator_range"] = {"date_from": tb["date_from"], "date_to": tb["date_to"]}
        # URL უკვე შეიცავს მიმდინარე ფილტრებს (UI მას პირდაპირ იყენებს — Excel = ეკრანის ჭრილი)
        params = [(k, v) for k, v in f.items() if k != "operators" and v not in (None, "", [])]
        params += [("operator", o) for o in f.get("operators") or []]
        query = urlencode(params)
        out["report_exports"] = {k: f"/stats/reports/{k}.xlsx" + (f"?{query}" if query else "") for k in SR.KINDS}
    return out


def _plan_pending(db) -> int:
    """„დღიური გეგმის“ მრიცხველი: განსახილველი შემთხვევები (ერთი COUNT; plan_shortfall). სრულ სტატისტიკას არ ითვლის."""
    from ..services import plan_shortfall as SF
    return SF.badge_count(db)


@router.get("/stats")
def stats_page(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    opts = S.filter_options(db, ctx)
    missions = db.scalars(select(Mission).order_by(Mission.n)).all()
    codes = db.scalars(select(DefectCode).order_by(DefectCode.sort)).all()
    groups = sorted({c.group for c in codes if c.severity != "pending"})
    surveyors = []
    if ctx.role == D.FIELD_MANAGER:
        surveyors = [(u.id, u.full_name) for u in S.team_surveyors(db, ctx.user.id)]
    return render(request, ctx, "stats/index.html", active="stats", opts=opts, missions=missions,
                  codes=codes, groups=groups, surveyors=surveyors,
                  restricted=scope.can_see_qc_error_stats(ctx),
                  false_fix=scope.can_see_false_fix_stats(ctx), today=dt.date.today(),
                  cache_scope=cache_scope(request, ctx),      # Session Cache-ის ნიშანი (security.cache_scope)
                  plan_page_url=PLAN_PAGE if ctx.role in RA.MANAGERS else None,
                  plan_pending=_plan_pending(db) if ctx.role in RA.MANAGERS else 0,   # „დღიური გეგმა“ — მრიცხველი
                  report_allowed=SR.allowed(ctx))             # „რეპორტი“ — ერთიანი XLSX (full_report_xlsx)


@router.get("/stats/tabler-preview")
def stats_tabler_preview(request: Request, ctx=Depends(current)):
    """საცდელი დიზაინი (Tabler). ძველ /stats გვერდს არ ცვლის; იგივე /api/stats მონაცემი."""
    if not DEV_PAGES:                       # დეველოპერული გვერდი — საწარმოოში არ არსებობს
        raise HTTPException(404, "ვერ მოიძებნა")
    return render(request, ctx, "stats/tabler_preview.html")


# ── T-040: snapshot-ები (services/stats_snapshots) ─────────────────────────────────────────────────────────────
# JSON endpoint-ები — async: ავტორიზაცია (`current`) — როგორც ადრე, ყოველ მოთხოვნაზე; მერე მზა შედეგი (≤ 10 წთ) ან
# ერთი გამოთვლა გასაღებზე (single-flight). მომლოდინე DB კავშირს / threadpool-ს / heavy slot-ს არ იკავებს.
# slot (heavy._slots) — მხოლოდ გამოთვლის ნაკადში, იგივე WAIT_S → 503 + Retry-After.
SNAP.register("stats", lambda db, ctx, f, extra: compute(db, ctx, f))
SNAP.register("operators", lambda db, ctx, f, extra: OS.series(db, ctx, f, extra[0]))
SNAP.register("reports", lambda db, ctx, f, extra: SR.build(db, ctx, f, extra[0]))


def _checked_answers(db, ctx, f, extra):
    from ..services import checked_answers as CA
    return CA.for_filters(db, f, ctx)


SNAP.register("checked", _checked_answers)


def _by(by) -> str:
    return by if by in OS.BY else "week"           # OS.series-ის იგივე ნორმალიზაცია — ერთი გასაღები


async def _snapshot(response: Response, endpoint, ctx, f, extra=()):
    if SCHEDULE.enabled():
        data, how = await run_in_threadpool(SCHEDULE.get, endpoint, ctx, f, extra)
        response.headers["X-Stats-Snapshot"] = how
        response.headers["Cache-Control"] = "no-store"
        return data
    e, how = await SNAP.get(endpoint, ctx, f, extra)
    response.headers["X-Stats-Snapshot"] = how     # hit | miss | joined | bypass (დიაგნოსტიკა; მონაცემი არა)
    response.headers["Cache-Control"] = "no-store"
    return SNAP.with_computed_at(e)


@router.get("/api/stats")
async def stats_api(request: Request, response: Response, ctx=Depends(current)):
    f = S.parse_filters(request.query_params)
    return await _snapshot(response, "stats", ctx, f)


@router.get("/api/stats/checked-answers")
async def checked_answers_api(request: Request, response: Response, ctx=Depends(current)):
    """შემოწმებული პასუხები სექციის საკუთარი პერიოდით (date_from / date_to + ზედა ფილტრები): მხოლოდ ეს გამოთვლა,
    გამოქვეყნებულ snapshot-ზე (გეგმურ რეჟიმში) ან heavy-slot-ით — მთლიანი სტატისტიკა თავიდან არ ითვლება; შედეგი
    ინახება გასაღებით (როლი, ფილტრები, პერიოდი). უფლება — იგივე, რაც /api/stats-ის checked_answers ველზე."""
    from ..services import checked_answers as CA
    if not CA.allowed(ctx):
        raise HTTPException(403, "ამ სტატისტიკაზე წვდომა თქვენს როლს არ აქვს.")
    f = S.parse_filters(request.query_params)
    return await _snapshot(response, "checked", ctx, f)


@router.get("/api/stats/refresh-state")
def stats_refresh_state(response: Response, ctx=Depends(current)):
    response.headers["Cache-Control"] = "no-store"
    return SCHEDULE.refresh_state(ctx)


@router.post("/api/stats/refresh", status_code=202)
def stats_refresh(response: Response, ctx=Depends(current)):
    response.headers["Cache-Control"] = "no-store"
    return SCHEDULE.request_manual(ctx)


@router.post(SCHEDULE.MACHINE_PATH, status_code=202)
def stats_scheduled_wake(request: Request, response: Response):
    SCHEDULE.authenticate_wake(request)
    SCHEDULE.background.wake.set()
    response.headers["Cache-Control"] = "no-store"
    return {"accepted": True}


@router.get("/api/stats/operators")
async def operators_api(request: Request, response: Response, by: str = "week", ctx=Depends(current)):
    """QC ოპერატორების სვეტოვანი შედარება (services/operator_stats — მეტრიკების განმარტება). QC მენეჯერი, ადმინი,
    კოორდინატორი, სამსახურის უფროსი; სხვა როლი → 403."""
    if not OS.allowed(ctx):
        raise HTTPException(403, "ამ სტატისტიკაზე წვდომა თქვენს როლს არ აქვს.")
    return await _snapshot(response, "operators", ctx, S.parse_filters(request.query_params), (_by(by),))


def _report_filters(request):
    f = S.parse_filters(request.query_params)
    f["since"] = (request.query_params.get("since") or "").strip()      # „სულ“ / საშუალოს დასაწყისი (მაგ. 1 ივლისი)
    return f


@router.get("/api/stats/reports/{kind}")
async def report_api(kind: str, request: Request, response: Response, ctx=Depends(current)):
    """რეპორტი A/B/C JSON-ად (UI-ის გადახედვისთვის) — იგივე მონაცემი, რაც Excel-ში (services/stat_reports)."""
    if not SR.allowed(ctx):
        raise HTTPException(403, "ამ სტატისტიკაზე წვდომა თქვენს როლს არ აქვს.")
    if kind not in SR.KINDS:
        raise HTTPException(404, "უცნობი რეპორტი.")
    return await _snapshot(response, "reports", ctx, _report_filters(request), (kind,))


def _cached_or(endpoint, ctx, f, extra, db, fn):
    """Excel: მზა snapshot მხოლოდ ზუსტად იმავე გასაღებზე (endpoint, მნახველი, ფილტრები, პარამეტრები, დღე) —
    ასლი; სხვა შემთხვევაში fn() — არსებული heavy() ქცევა, შედეგი ინახება (იგივე სემანტიკა)."""
    if SCHEDULE.enabled():
        with SCHEDULE.published_view(db):
            return fn()
    if not SNAP.cacheable(ctx):                     # scope-ით შეზღუდული როლი — ყოველთვის პირდაპირ (როგორც ადრე)
        with heavy(db):
            return fn()
    k = SNAP.key(endpoint, ctx, f, extra)
    hit = SNAP.peek_payload(k)
    if hit is not None:
        return hit
    gen = SNAP.generation()
    with heavy(db):
        data = fn()
    SNAP.store(k, data, gen)
    return copy.deepcopy(data)


@router.get("/stats/report.xlsx", dependencies=[Depends(stats_slot)])
def report_xlsx_alias(request: Request, type: str = "daily", ctx=Depends(current), db=Depends(get_db, scope="function")):
    """UI-ის შემოთავაზებული ფორმა (`?type=daily|weekly|decisions`) — იგივე რეპორტი."""
    return report_xlsx(type, request, ctx, db)


@router.get("/stats/reports/{kind}.xlsx", dependencies=[Depends(stats_slot)])
def report_xlsx(kind: str, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    if not SR.allowed(ctx):
        raise HTTPException(403, "ამ სტატისტიკაზე წვდომა თქვენს როლს არ აქვს.")
    if kind not in SR.KINDS:
        raise HTTPException(404, "უცნობი რეპორტი.")
    f = _report_filters(request)
    data = _cached_or("reports", ctx, f, (kind,), db, lambda: SR.build(db, ctx, f, kind))
    buf = io.BytesIO()
    SR.workbook(data).save(buf)
    buf.seek(0)
    name = f"{kind}_{data['date_from']}_{data['date_to']}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{name}"',
                                      "Cache-Control": "no-store"})


@router.get("/stats/full-report.xlsx", dependencies=[Depends(stats_slot)])
def full_report_xlsx(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    """ერთიანი რეპორტი (2026-11-18): ერთი XLSX, სამი ფურცელი — services/stat_reports.full_report. ნაგულისხმევი:
    მიმდინარე კვირა (ორშ–პარ), ბოლო 4 კვირა, „სულ“ 1 ივლისიდან, წყარო — ყველა. გადამოწმებისთვის: date_to, since,
    source (new | legacy | all). უფლება — იგივე, რაც A/B/C რეპორტებზე (QC მენეჯერი, ადმინი, კოორდინატორი, უფროსი)."""
    if not SR.allowed(ctx):
        raise HTTPException(403, "რეპორტზე წვდომა თქვენს როლს არ აქვს.")
    q = request.query_params
    f = S.parse_filters(q)                      # „ფილტრები“ (2026-11-18): იგივე ფილტრები და უფლებები, რაც /stats-ში
    f["since"] = (q.get("since") or "").strip()
    guard = SCHEDULE.published_view if SCHEDULE.enabled() else heavy
    with guard(db):
        rep = SR.full_report(db, ctx, f, source=(q.get("source") or "").strip() or None)
    buf = io.BytesIO()
    SR.full_workbook(rep).save(buf)
    buf.seek(0)
    name = f"QC-report_{rep['date_from']}_{rep['date_to']}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{name}"',
                                      "Cache-Control": "no-store"})


@router.get("/stats/export.xlsx", dependencies=[Depends(stats_slot)])
def stats_export(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    f = S.parse_filters(request.query_params)
    by = _by(request.query_params.get("by") or "week")
    comparison = None
    if SCHEDULE.enabled():
        with SCHEDULE.published_view(db):
            data = compute(db, ctx, f)
            if OS.allowed(ctx):
                comparison = OS.series(db, ctx, f, by)
    else:
        data = _cached_or("stats", ctx, f, (), db, lambda: compute(db, ctx, f))
    wb = Workbook()
    ws = wb.active
    ws.title = "ჯამური"
    k = data.get("kpi", {})
    # იგივე KPI, რაც /stats-ის ეკრანზე (2026-11-11): დაზუსტება და პასუხის დრო სტატისტიკაში აღარ არის
    labels = [("systematic", "შემოწმებული (სისტემური)"), ("sporadic", "შემოწმებული (სპორადული)"),
              ("checked", "შემოწმებული (სულ)"), ("pending", "გასავლელი"), ("positive", "დადებითი"),
              ("negative", "უარყოფითი"), ("recommendation", "რეკომენდაცია"),
              ("defect_rate", "უარყოფითი გადაწყვეტილებების %"), ("critical_rate", "კრიტიკული %"),
              ("corrected", "გასწორდა"), ("corrected_rate", "გასწორდა %"),
              ("in_field", "ველის გასავლელი ოქმები"), ("awaiting_qc", "QC დასადასტურებელი ოქმები")]
    ws.append(["მაჩვენებელი", "მნიშვნელობა"])
    for key, lbl in labels:
        if key == "pending" and not scope.can_see_pending(ctx):     # იგივე წესი, რაც kpi()-ში
            continue
        ws.append([lbl, k.get(key)])
    tables = {"operators": ("ოპერატორები", "name"), "managers": ("მენეჯერები", "name"),
              "surveyors": ("ამზომველები", "name"), "zones": ("ზონები", "name")}
    cols = ["checked", "positive", "negative", "recommendation", "defect_rate", "critical_rate",
            "corrected", "corrected_rate", "in_field", "awaiting_qc", "disputed"]
    heads = ["შემოწმებული", "დადებითი", "უარყოფითი", "რეკომენდაცია", "უარყოფითი გადაწყვეტილებების %", "კრიტიკული %",
             "გასწორდა", "გასწორდა %", "ველზე ღია", "გადასამოწმებელი", "დავა"]
    for key, (title, name) in tables.items():
        if key not in data:
            continue
        w = wb.create_sheet(title)
        w.append(["სახელი"] + heads)
        for r in data[key]:
            w.append([r.get(name)] + [r.get(c) for c in cols])
    if "codes" in data:
        w = wb.create_sheet("კოდები")
        w.append(["რიგი", "კოდი", "დასახელება", "ჯგუფი", "სიმძიმე", "რაოდენობა (უარყოფით ოქმებში)", "წილი %",
                  "რეკომენდაციაში"])
        for i, c in enumerate([c for c in data["codes"] if c["count"]], 1):
            w.append([i, c["code"], c["name"], c["group"], c["severity"], c["count"], c["share"], c["recommendation"]])
    if OS.allowed(ctx):          # ოპერატორების შედარება — იგივე ფილტრები და იგივე რიცხვები, რაც /api/stats/operators
        sr = comparison
        if sr is None:
            sr = (SNAP.peek_payload(SNAP.key("operators", ctx, f, (by,))) if SNAP.cacheable(ctx) else None) \
                or OS.series(db, ctx, f, by)
        w = wb.create_sheet("ოპერატორები (შედარება)")
        columns = ("passed", "checked", "negative", "negative_rate", "defects", "rechecked", "daily_avg")
        w.append(["ოპერატორი"] + [f'{OS.METRICS[m]["label"]} ({OS.METRICS[m]["unit"]})' for m in columns]
                 + ["აქტიური დღეები"])
        for o in sr["operators"]:
            t = o["totals"]
            w.append([o["name"]] + [t.get(m) for m in columns] + [t.get("active_days")])
        w.append([])
        w.append([f'პერიოდი: {sr["date_from"]} — {sr["date_to"]} ({sr["calendar_days"]} კალენდარული დღე); '
                  f'წყარო: {sr["source"]}; ოპერატორი ვერ დადგინდა: {sr["unassigned"]["passed"]} გავლილი'])
    for sh in wb.worksheets:
        for c in sh[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F4E78")
        sh.column_dimensions["A"].width = 32
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition":
                                      f'attachment; filename="statistika_{dt.date.today()}.xlsx"'})
