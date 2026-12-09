# -*- coding: utf-8 -*-
"""Jinja2 შაბლონები და ქართული ფორმატირების დამხმარეები."""
import datetime as dt
from contextlib import contextmanager
import json
import re

from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from . import __version__
from . import domain as D
from .config import API_DOCS, APP_DIR
from .services import time_display

templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
env = templates.env


def _asset_version():
    """?v= CSS/JS-ზე — სტატიკური ფაილების ბოლო ცვლილების დრო: დიზაინის განახლების შემდეგ
    ბრაუზერი ძველ ფაილს მეხსიერებიდან აღარ იღებს (პროგრამის ვერსია ამ დროს არ იცვლება)."""
    newest = max((p.stat().st_mtime_ns for p in (APP_DIR / "static").rglob("*") if p.is_file()), default=0)
    return f"{__version__}.{newest // 10**9:x}"

MONTHS = ["იანვ.", "თებ.", "მარტი", "აპრ.", "მაისი", "ივნ.", "ივლ.", "აგვ.", "სექტ.", "ოქტ.", "ნოემ.", "დეკ."]


def fmt_dt(v, with_time=True):
    if not v:
        return ""
    if isinstance(v, str):
        try:
            v = dt.datetime.fromisoformat(v.replace("Z", "")[:19])
        except ValueError:
            return v
    if isinstance(v, dt.datetime):
        return v.strftime("%d.%m.%Y %H:%M") if with_time else v.strftime("%d.%m.%Y")
    if isinstance(v, dt.date):
        return v.strftime("%d.%m.%Y")
    return str(v)


def fmt_date(v):
    return fmt_dt(v, with_time=False)


TBILISI = dt.timezone(dt.timedelta(hours=4))    # საქართველოში საათი არ გადადის


def tbilisi_dt(v):
    """ISO-8601 დროის ნიშნული ოფსეტით → თბილისის დრო; გაუგებარი მნიშვნელობა უცვლელად რჩება."""
    try:
        parsed = dt.datetime.fromisoformat(str(v).upper().replace("Z", "+00:00"))
    except ValueError:
        return v
    if parsed.tzinfo is None:
        return v
    return parsed.astimezone(TBILISI).strftime("%d.%m.%Y %H:%M")


LOCAL_TZ = None                                  # None = სერვერის სისტემური ზონა; მხოლოდ ტესტებისთვის


def local_dt(v):
    """T-052: სერვერის დრო → თბილისის დრო (ბაზაში არაფერი იცვლება). naive = სერვერის ლოკალური დრო
    (`datetime.now()`; Render — UTC, ლოკალური Windows — თბილისი, ამიტომ ორჯერ არ იწევა), aware → გადაყვანა.
    თარიღი / სტრიქონი / ცარიელი — როგორც `fmt_dt`."""
    if not isinstance(v, dt.datetime):
        return fmt_dt(v)
    if v.tzinfo is None:
        v = v.replace(tzinfo=LOCAL_TZ) if LOCAL_TZ is not None else v.astimezone()
    return v.astimezone(TBILISI).strftime("%d.%m.%Y %H:%M")


def utc_dt(v):
    """T-055: დადასტურებული UTC-naive დრო (Pre-QC: `preqc_ingest` ინახავს UTC-ს tzinfo-ს გარეშე) → თბილისის დრო,
    სერვერის ზონის მიუხედავად. ოფსეტიანი → გადაყვანა; თარიღი / სტრიქონი / ცარიელი — როგორც `fmt_dt`."""
    if not isinstance(v, dt.datetime):
        return fmt_dt(v)
    if v.tzinfo is None:
        v = v.replace(tzinfo=dt.timezone.utc)
    return v.astimezone(TBILISI).strftime("%d.%m.%Y %H:%M")


def zoned_dt(v, zone):
    """T-055: ჩაწერის გზით დადასტურებული წყარო → ჩვენება. PLATFORM (სერვერის `now()`) → `local_dt`; ოფსეტიანი →
    არსებული გადაყვანა; წყაროს თბილისის დრო და გაურკვეველი → უცვლელი (`fmt_dt`)."""
    if isinstance(v, dt.datetime) and (v.tzinfo is not None or zone == time_display.PLATFORM):
        return local_dt(v)
    return fmt_dt(v)


def event_dt(e):
    """QcEvent.at — `time_display.event_zone`-ის მიხედვით."""
    return zoned_dt(getattr(e, "at", None), time_display.event_zone(e)) if e is not None else ""


def item_dt(item, field):
    """QcItem.checked_at / first_sent_at / field_responded_at — `time_display.item_zone`-ის მიხედვით."""
    return zoned_dt(getattr(item, field, None), time_display.item_zone(item, field)) if item is not None else ""


def num(v):
    if v is None:
        return "—"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return v
    if n.is_integer():
        return f"{int(n):,}".replace(",", " ")
    return f"{n:,.1f}".replace(",", " ")


def mask_pid(v):
    s = str(v or "")
    return ("•" * max(0, len(s) - 4) + s[-4:]) if s else ""


def ago(v):
    if not v:
        return ""
    d = dt.datetime.now() - v
    if d.days > 0:
        return f"{d.days} დღის წინ"
    h = d.seconds // 3600
    if h:
        return f"{h} სთ-ის წინ"
    m = max(1, d.seconds // 60)
    return f"{m} წთ-ის წინ"


# კომენტარის ტექსტში http(s) ბმული → დაკლიკებადი, მხოლოდ ჩვენებისას (ბაზაში ტექსტი არ იცვლება — ძველ კომენტარებზეც მუშაობს).
# 🔐 ტექსტი ჯერ escape-დება; ბმულად ხდება მხოლოდ http:// ან https://-ით დაწყებული ნაწილი (javascript:, data: და სხვ. — არა).
_URL_RE = re.compile(r"https?://[^\s<>\"'`«»„“”]+", re.IGNORECASE)
_URL_TRAIL = ".,;:!?)]}…"


def linkify(text):
    if not text:
        return ""
    s, out, pos = str(text), [], 0
    for m in _URL_RE.finditer(s):
        url = m.group(0)
        while url and url[-1] in _URL_TRAIL:                 # წინადადების ბოლო წერტილი/მძიმე ბმულს არ ეკუთვნის
            if url[-1] == ")" and url.count("(") >= url.count(")"):
                break                                        # (…) ბმულის შიგნით — რჩება
            url = url[:-1]
        if url.lower() in ("http://", "https://"):
            continue
        out.append(escape(s[pos:m.start()]))
        out.append(Markup('<a class="text-link" href="{0}" target="_blank" rel="noopener noreferrer">{0}</a>').format(url))
        pos = m.start() + len(url)
    out.append(escape(s[pos:]))
    return Markup("").join(out)


_QUOTE_PREFIX = "> "                                          # ციტატა = ხაზი „> “-ით (უბრალო ტექსტი, მიგრაციის გარეშე)


def _is_quote(line):
    return line.startswith(_QUOTE_PREFIX) or line == ">"


def qc_text(text):
    """QC კომენტარი: linkify + „> “-ით დაწყებული ხაზები → ციტატის ბლოკი (span.cq). ტექსტი ყოველთვის escape-დება;
    შენახული მნიშვნელობა არ იცვლება — მხოლოდ ჩვენება. ციტატის გარეშე = ზუსტად linkify."""
    if not text:
        return ""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not any(_is_quote(x) for x in lines):
        return linkify(text)
    groups = []                                              # [(is_quote, [lines])]
    for x in lines:
        q = _is_quote(x)
        if groups and groups[-1][0] == q:
            groups[-1][1].append(x)
        else:
            groups.append((q, [x]))
    out = []
    for q, ls in groups:
        if q:
            body = "\n".join(x[len(_QUOTE_PREFIX):] if x != ">" else "" for x in ls)
            out.append(Markup('<span class="cq">') + linkify(body) + Markup("</span>"))
        else:
            body = "\n".join(ls).strip("\n")                 # ბლოკის გარშემო ცარიელი ხაზი — CSS-ის დაშორებაა
            if body:
                out.append(linkify(body))
    return Markup("").join(out)


def has_route(request, name):
    """Is a route with this endpoint name registered? (a nav tab appears only once its Backend route exists)."""
    from starlette.routing import NoMatchFound
    try:
        request.app.url_path_for(name)
        return True
    except NoMatchFound:
        return False


def tojson_attr(v):
    return Markup(json.dumps(v, ensure_ascii=False).replace("<", "\\u003c"))


def block_split(rows):
    """განაწილების გადახედვა → ბლოკების ჭრილი (მხოლოდ ჩვენება; ალგორითმს არ ცვლის). ბლოკი = საკადასტრო კოდი
    ბოლო ნაწილის გარეშე (`algo.block_key`). აბრუნებს {"blocks": [...], "split": N, "ops": [...]}; „გაყოფილი“ —
    ბლოკი, რომლის ოქმები რამდენიმე ოპერატორს ერგო."""
    from collections import Counter, defaultdict
    from .services.distribution.algo import block_key
    by = defaultdict(Counter)
    for r in rows or ():
        by[block_key(r.get("cadcode"))][r.get("operator") or "—"] += 1
    blocks = sorted(({"block": b or "—", "n": sum(c.values()), "ops": c.most_common()} for b, c in by.items()),
                    key=lambda x: (-len(x["ops"]), -x["n"], x["block"]))
    ops = Counter()
    for b in blocks:
        for o, n in b["ops"]:
            ops[o] += 1
    return {"blocks": blocks, "split": sum(1 for b in blocks if len(b["ops"]) > 1),
            "ops": sorted(ops.items())}


def deputy_roles(ctx, request=None):
    """როლის გადამრთველი: მენეჯერის როლები, რომლებიც მომხმარებელს ახლა მონაცვლეობით აქვს (საკუთარის გარეშე).
    მოთხოვნის სესიით (request.state.db — pool-ის დაცვა: გვერდი ერთ კავშირს იკავებს); მის გარეშე — ცალკე, დახურვით."""
    if ctx is None or ctx.viewer is not None:
        return []
    from .services import deputies
    if not any(r in ctx.user.role_set for r in deputies.DEPUTY_ROLE.values()):
        return []
    db = getattr(getattr(request, "state", None), "db", None)
    if db is not None:
        return [r for r in deputies.offered_roles(db, ctx.user) if r not in ctx.user.role_set]
    from .db import SessionLocal
    db = SessionLocal()
    try:
        return [r for r in deputies.offered_roles(db, ctx.user) if r not in ctx.user.role_set]
    finally:
        db.close()


env.filters.update(dt=fmt_dt, date=fmt_date, tbilisi_dt=tbilisi_dt, local_dt=local_dt, utc_dt=utc_dt, event_dt=event_dt, num=num, mask_pid=mask_pid, ago=ago,
                   tojson_attr=tojson_attr, linkify=linkify, qc_text=qc_text, block_split=block_split)
env.globals.update(
    deputy_roles=deputy_roles,
    D=D, API_DOCS=API_DOCS, VERSION=__version__, ASSET_V=_asset_version(),
    ROLE_LABELS=D.ROLE_LABELS, ROLE_SHORT=D.ROLE_SHORT,
    VERDICT_LABELS=D.VERDICT_LABELS, STATE_LABELS=D.STATE_LABELS,
    RESPONSE_LABELS=D.RESPONSE_LABELS, CLOSE_REASON_LABELS=D.CLOSE_REASON_LABELS,
    KIND_LABELS=D.KIND_LABELS, EVENT_LABELS=D.EVENT_LABELS, COLOR_LABELS=D.COLOR_LABELS,
    operator_color=D.operator_color, field_color=D.field_color,
    SEVERITY_LABELS=D.SEVERITY_LABELS, now=dt.datetime.now,
    QCM_DECISION_LABELS=D.QCM_DECISION_LABELS, MARK_LABELS=D.MARK_LABELS,
    RESPONSE_STYLE=D.RESPONSE_STYLE, RESPONSE_ICONS=D.RESPONSE_ICONS,
    EMAIL_STATUS={"preview": "მომზადებული (SMTP არ არის)", "sent": "გაგზავნილი",
                  "failed": "ვერ გაიგზავნა", "no_address": "ელფოსტა არ აქვს"},
    PREQC_STATUS={"fail": "საჭიროა გასწორება", "warn": "გაფრთხილება", "review": "ხელით გადასამოწმებელი",
                  "pass": "წესრიგშია", "unknown": "ვერ შემოწმდა"},
)


def nav_items(role):
    """მთავარი მენიუ — როლის მიხედვით (სერვერი მაინც ამოწმებს ყოველ გვერდზე)."""
    items = [("/", "მთავარი", "home")]
    if role in (D.SURVEYOR, D.FIELD_MANAGER, D.ADMIN):              # Pre-QC: Admin and field roles.
        items.append(("/preqc", "Pre-QC შემოწმებები", "preqc"))
    if role in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN):
        items.append(("/qc", "ხარისხის კონტროლი", "qc"))
    if role in (D.SURVEYOR, D.FIELD_MANAGER, D.ADMIN):
        items.append(("/field", "შემოწმებული ოქმები", "field"))
    if role == D.COORDINATOR:
        items.append(("/checked", "გავლილი ოქმები", "checked"))
    # T-063c (ლუკა, 2026-12-02): QC ოპერატორს მენიუში „არ დათანხმებულები“ აღარ აქვს — „/qc → არ დათანხმებული“ ჩანართი;
    # „ხელახლა გასავლელის“ ბმული იქვეა (qc/list.html). /qc/disagreements პირდაპირ მისამართზე რჩება (Backend).
    if role in (D.QC_MANAGER, D.ADMIN):
        items.append(("/qc/disagreements", "არ დათანხმებულები", "disputes"))
        from . import config as _cfg                          # ოქმის არქივი (QCP_ARCHIVE) — გამორთულზე არაფერი ჩანს
        if getattr(_cfg, "ARCHIVE_ENABLED", False):
            items.append(("/qc/archive", "არქივი", "archive"))
        items.append(("/qc/requests", "სტატუსის მოთხოვნები", "requests"))
        items.append(("/distribution", "განაწილება", "distribution"))
    if role in D.ROLES:
        items.append(("/notes", "შენიშვნები და იდეები", "notes"))
    items.append(("/stats", "სტატისტიკა", "stats"))
    if role in (D.ADMIN, D.QC_MANAGER, D.FIELD_MANAGER):          # მონაცვლეობები (/deputies; უფლება — სერვერზე)
        items.append(("/deputies", "მონაცვლეობები", "deputies"))
    if role == D.QC_MANAGER:                                      # მომხმარებლის ხედი (View As, 2026-11-21) — მხოლოდ ნახვა;
        items.append(("/admin/view-as", "მომხმარებლის ხედი", "admin"))   # ადმინს — „ადმინისტრირების“ ჩანართში
    if role == D.ADMIN:
        items.append(("/admin", "ადმინისტრირება", "admin"))
    items.append(("/help", "დახმარება", "help"))                  # ყველა როლს — შინაარსი აქტიური როლით
    items.append(("/about", "სისტემის შესახებ", "about"))
    return items


def dist_subnav(ctx):
    """T-051: „განაწილების“ ჩანართები ერთ ადგილას (მხოლოდ ნავიგაცია — უფლებას სერვერი ამოწმებს ყოველ გვერდზე).
    არსებული 4 ჩანართი უცვლელია; ადმინს ემატება აუზი (`/distribution/pool`: require(ADMIN) + pool.enabled() + ცხრილები)
    და Desktop-ის განაწილება (`/admin/desktop-runs`: require(ADMIN) + ცხრილები) — იგივე პირობებით, რითაც გვერდი იხსნება.
    View As: ctx.role = ნანახი როლი ⇒ ჩანს ზუსტად ის, რასაც ის როლი ხედავს."""
    items = [("/distribution", "სისტემური", "system"), ("/distribution/sporadic", "სპორადული", "sporadic"),
             ("/distribution/unsorted", "დაუჯგუფებელი", "unsorted"), ("/distribution/import", "იმპორტი", "import")]
    if getattr(ctx, "role", None) != D.ADMIN:
        return items
    try:
        from .services import pool as _P
        if _P.enabled() and _P.present():
            items.append(("/distribution/pool", "აუზი", "pool"))
    except Exception:                                              # noqa: BLE001 — ნავიგაცია გვერდს არ აგდებს
        pass
    try:
        from .services import distribution_api as _S
        if _S.present():
            items.append(("/admin/desktop-runs", "Desktop განაწილება", "desktop"))
    except Exception:                                              # noqa: BLE001
        pass
    return items


def _request_db(request):
    """მოთხოვნის სესია (db.get_db → request.state.db) ან None."""
    st = getattr(request, "state", None)
    return getattr(st, "db", None) if st is not None else None


@contextmanager
def _session(request):
    """მოთხოვნის არსებული სესია (ახალი კავშირი არ იხსნება) ან — მის გარეშე — დროებითი, როგორც ადრე."""
    db = _request_db(request)
    if db is not None:
        yield db
        return
    from .db import SessionLocal
    with SessionLocal() as s:
        yield s


def request_counts(ctx, request=None):
    """„სტატუსის მოთხოვნები“ (ერთი მენიუს პუნქტი, 2026-11-18): განყოფილებები და განსახილველის რაოდენობა — QC მენეჯერსა და
    ადმინს (სამივეზე მათ შეუძლიათ გადაწყვეტა). გამორთული ფუნქციის განყოფილება არ ჩანს. ჯამი = განყოფილებების ჯამი."""
    role = getattr(ctx, "role", None)
    if role not in (D.QC_MANAGER, D.ADMIN):
        return {"sections": [], "total": 0}
    from sqlalchemy import func, select

    from . import config as _cfg
    from .models import VerdictRequest
    secs = []
    try:
        with _session(request) as db:
            secs.append({"key": "status", "label": "სტატუსის მოთხოვნები", "href": "/qc/requests",
                         "count": db.scalar(select(func.count(VerdictRequest.id))
                                            .where(VerdictRequest.status == "pending")) or 0})
            if getattr(_cfg, "ARCHIVE_ENABLED", False):
                from .services import archive as _A
                secs.append({"key": "delete", "label": "წაშლის მოთხოვნები", "href": "/qc/delete-requests",
                             "count": _A.pending_count(db)})
            if getattr(_cfg, "DECISION_CHANGE_ENABLED", False):
                from .routes.decision_change import pending_count as _dc_pending
                secs.append({"key": "decision", "label": "გადაწყვეტილების შეცვლა", "href": "/qc/decision-changes",
                             "count": _dc_pending(db)})
    except Exception:                       # მრიცხველი დამხმარეა — მისი შეცდომა გვერდს არ აჩერებს
        secs = [{**s_, "count": 0} for s_ in secs] or             [{"key": "status", "label": "სტატუსის მოთხოვნები", "href": "/qc/requests", "count": 0}]
    return {"sections": secs, "total": sum(s_["count"] for s_ in secs)}


# ── Backend-ის კონტრაქტი — შეცვლის მოთხოვნის ორი განმარტება და „QC ოპერატორთან დაბრუნება“ (b78a9e0, 2026-11-20) ────────
#   A — ორივე მოთხოვნა (request_verdict_change, /items/{id}/decision-change): „განმარტება QC მენეჯერისთვის“ = comment /
#       reason (შიდა), „განმარტება ამზომველისთვის“ = surveyor_note (ველს უჩანს მხოლოდ დამტკიცებისას — Backend).
#   B — workflow `qcm_return_to_operator` (მხოლოდ QC მენეჯერი) / `operator_return_to_field` (ოპერატორი → ამზომველი); მდგომარეობა —
#       services/operator_return (detail_context → `operator_return`; /qc/disagreements — sub=returned, returned_total,
#       returned_ids; badge — returned_count).
def _surveyor_note(req, request=None):
    """„განმარტება ამზომველისთვის“ QC მენეჯრის ხედისთვის: DecisionChangeRequest.data / verdict_change_requested-ის data."""
    from sqlalchemy.orm import object_session

    from .models import DecisionChangeRequest, VerdictRequest
    if isinstance(req, dict):                                  # /qc/decision-changes-ის მწკრივი (request_row)
        if "surveyor_note" in req:
            return req["surveyor_note"]
        with _session(request) as db:
            r = db.get(DecisionChangeRequest, req.get("id")) if req.get("id") else None
            return (r.data or {}).get("surveyor_note") if r is not None else None
    if isinstance(req, DecisionChangeRequest):
        return (req.data or {}).get("surveyor_note")
    if isinstance(req, VerdictRequest):
        from .workflow import _verdict_surveyor_note
        db = object_session(req)
        return _verdict_surveyor_note(db, req.item, req) if db is not None else None
    return None


def return_note(item, request=None, role=None):
    """HOTFIX (2026-12-09): ოქმის ბარათზე „რა დარჩა გასასწორებელი“.
    • ჩვეულებრივ — item.returned_comment (უცვლელად).
    • ცარიელია და მიმდინარე დაბრუნება QC მენეჯრის / ადმინის **პირდაპირი** შეცვლით მოხდა (ფორმა: „მიზეზი ველს ჩაუვა,
      როგორც დაბრუნების შენიშვნა“), ამზომველის ცალკე განმარტების გარეშე → ამ შეცვლის მიზეზი. notes_v2-ის შემდეგ ველს
      მხოლოდ surveyor_note ჩადიოდა, პირდაპირ ფორმას კი ასეთი ველი არ აქვს → ამზომველი მიზეზს ვერ ხედავდა.
      მიმდინარე = ბოლო გადაწყვეტილების მოვლენა სწორედ ეს decision_changed (to=return).
    • 🔐 ოპერატორის მოთხოვნის გზა (direct = False) — reason შიდაა და არ ჩანს; ავტორი არ ჩანს. ბაზა არ იცვლება.
    • 🔐 QA P1 (რაუნდი 2): ველის როლს (ამზომველი / საველე მენეჯერი) ტექსტში იფარება QC ოპერატორის, QC მენეჯრისა და
      ადმინის სახელები — ყველა ოქმზე, ორივე წყაროზე (returned_comment და ისტორიიდან ამოღებული მიზეზი); არსებული
      მექანიზმი legacy_privacy.masker → „ხარისხის კონტროლი“. ამ ოქმის საკუთარი ამზომველი (ორმაგი როლი) არ იფარება
      (legacy_privacy.own_surveyors). ხარვეზის შინაარსი სრულად ჩანს; QC / ადმინს — უცვლელად.
    • QA P2 (რაუნდი 2): დაბრუნების ციკლი დასრულებულია (ოქმი დახურულია / არქივშია — დადასტურება, „ველი მართალია“,
      „ორივე მართალია“, დახურვა გამოსწორების გარეშე) → მიმდინარე შენიშვნა არ ჩანს — ორივე წყაროზე. ისტორია უცვლელია."""
    if item is None:
        return None
    try:
        from .services import legacy_privacy as LP
        raw = getattr(item, "_item", item)  # FieldItem → ORM ოქმი
        if raw.state in (D.CLOSED, D.ARCHIVED):
            return None                     # P2 — ციკლი დასრულებულია
        if item.returned_comment and not LP.hides(role):
            return item.returned_comment
        with _session(request) as db:
            text = item.returned_comment or _direct_return_reason(db, raw)
            if text and LP.hides(role):
                text = LP.masker(_qc_staff_names(db, raw))(text)      # P1
            return text
    except Exception:                       # დამხმარეა — შეცდომისას არაფერი ჩანს (არც დაუფარავი ტექსტი)
        return None


def _direct_return_reason(db, raw):
    """მიმდინარე დაბრუნება = ბოლო გადაწყვეტილების მოვლენა decision_changed (to=return), პირდაპირი (direct, approved)
    შეცვლა surveyor_note-ის გარეშე → მისი მიზეზი; სხვა შემთხვევაში None."""
    from sqlalchemy import select

    from .models import DecisionChangeRequest, QcEvent
    from .services import decision_change as C
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == raw.id, QcEvent.action.in_(C.DECISION_EVENTS))
                   .order_by(QcEvent.id.desc()).limit(1))
    data = (ev.data or {}) if ev is not None else {}
    if ev is None or ev.action != "decision_changed" or data.get("to") != C.RETURN:
        return None
    req = db.get(DecisionChangeRequest, data["request_id"]) if data.get("request_id") else None
    if (req is None or not req.direct or req.status != "approved" or req.to_decision != C.RETURN
            or (req.data or {}).get("surveyor_note")):
        return None
    return (req.reason or "").strip() or None


def _qc_staff_names(db, raw):
    """🔐 QC ოპერატორები (+ ისტორიული ფურცლის სახელი) — legacy_privacy.operator_names; + QC მენეჯრები და ადმინები.
    ამ ოქმის საკუთარი ამზომველი (ორმაგი როლი) — გამონაკლისი, როგორც operator_names-ში."""
    from sqlalchemy import select

    from .models import User, UserRole
    from .services import legacy_privacy as LP
    names = LP.operator_names(db, raw)
    staff = {n.strip() for n in db.scalars(select(User.full_name).join(UserRole, UserRole.user_id == User.id)
                                           .where(UserRole.role.in_((D.QC_MANAGER, D.ADMIN)))) if n and n.strip()}
    return names | (staff - LP.own_surveyors(raw, staff))


def _returned_count(db, ctx):
    from .services import operator_return
    return operator_return.returned_count(db, ctx)


def _dispute_count(db, ctx):
    from .services import dispute_operator
    return dispute_operator.count_for_operator(db, ctx.user.id) if getattr(ctx, "role", None) == D.QC_OPERATOR else 0


UI_CONTRACT = {
    "cr_surveyor_field": "surveyor_note",              # POST ველი ორივე მოთხოვნაში
    "cr_surveyor_note": _surveyor_note,                # fn(req, request) -> str | None
    "qcm_return_action": "qcm_return_to_operator",     # available_actions — მხოლოდ QC მენეჯერს
    "rework_count": _returned_count,                   # fn(db, ctx) -> int — ოპერატორის აქტიური დაბრუნებული
    "dispute_count": _dispute_count,                   # fn(db, ctx) -> int — T-063: ოპერატორის საწყისი „არ ვეთანხმები“
}


def ui_contract(key):
    return UI_CONTRACT.get(key)


def cr_notes(req, request=None):
    """მოთხოვნის ორი განმარტება QC მენეჯრის ხედისთვის: qcm — VerdictRequest.comment / DecisionChangeRequest.reason,
    surveyor — surveyor_note ან None."""
    if req is None:
        return {"qcm": None, "surveyor": None}
    if isinstance(req, dict):                                  # route-ის მწკრივი (decision_change.request_row)
        qcm = req["comment"] if "comment" in req else req.get("reason")
    else:
        qcm = getattr(req, "comment", None) if hasattr(req, "comment") else getattr(req, "reason", None)
    fn = UI_CONTRACT.get("cr_surveyor_note")
    try:
        sv = fn(req, request) if fn else None
    except Exception:                       # დამხმარეა — შეცდომა გვერდს არ აჩერებს
        sv = None
    return {"qcm": qcm, "surveyor": sv}


def rework_count(ctx, request=None) -> int:
    """QC ოპერატორის „ხელახლა გასავლელი“ — მისთვის დაბრუნებული, დაუსრულებელი ოქმები (operator_return.returned_count)."""
    fn = UI_CONTRACT.get("rework_count")
    if fn is None or getattr(ctx, "role", None) != D.QC_OPERATOR:
        return 0
    try:
        with _session(request) as db:
            return int(fn(db, ctx) or 0)
    except Exception:
        return 0


OPERATOR_RACE_MSG = "ოპერატორმა ამ დროს უკვე გადაწყვიტა — განაახლეთ გვერდი."


def friendly_err(err, ctx, item=None, request=None):
    """T-064 / T-064d (Codex P3): ვერსიის კონფლიქტი QC მენეჯერთან / ადმინთან → „ოპერატორმა ამ დროს უკვე გადაწყვიტა“
    **მხოლოდ** მაშინ, როცა ოქმის ბოლო ვერსიის ცვლილება ოპერატორის დავის გადაწყვეტილებაა მიმდინარე ეპიზოდში
    (dispute_operator.last_operator_decision — ბოლო dispute_to_operator, AWAITING_QCM-ში ბოლო შესვლის შემდეგ) და მის
    შემდეგ ვერსიის შემცვლელი სხვა მოვლენა არ არის. სხვა შემთხვევაში err უცვლელია (ზოგადი ტექსტი). მხოლოდ ჩვენება."""
    if not err or item is None or getattr(ctx, "role", None) not in (D.QC_MANAGER, D.ADMIN):
        return err
    try:
        from sqlalchemy import func, select

        from .models import QcEvent
        from .services import dispute_operator as DO
        from .workflow import CONFLICT_MSG, NO_VERSION
        if err != CONFLICT_MSG:
            return err
        with _session(request) as db:
            dec = DO.last_operator_decision(db, item)
            if dec is None:
                return err
            later = db.scalar(select(func.count(QcEvent.id)).where(
                QcEvent.item_id == item.id, QcEvent.id > dec.id,
                QcEvent.action.not_in(tuple(NO_VERSION) + (DO.NOTE_EV,)))) or 0
            return err if later else OPERATOR_RACE_MSG
    except Exception:                       # დამხმარეა — შეცდომა გვერდს არ აჩერებს, ზოგადი ტექსტი რჩება
        return err


def nav_counts(ctx, request=None):
    """მენიუს მრიცხველები — მხოლოდ წაკითხვა, იგივე პირობებით, რაც გვერდებზე: „არ დათანხმებულები“ (QC მენეჯერი) და
    „სტატუსის მოთხოვნები“ = სამი განყოფილების ჯამი (request_counts; QC მენეჯერი / ადმინი). სხვა როლს — {}."""
    role = getattr(ctx, "role", None)
    if role == D.QC_OPERATOR:               # „ხელახლა გასავლელი“ — მხოლოდ სამუშაო (Backend-ის კონტრაქტით), არა View Mode
        n = rework_count(ctx, request)
        return {"qc": n} if n else {}        # T-063c: „არ დათანხმებულები“ მენიუში აღარ აქვს — badge „ხარისხის კონტროლზე“
    if role not in (D.QC_MANAGER, D.ADMIN):
        return {}
    from sqlalchemy import func, select

    from . import scope
    from .models import QcItem
    out = {"requests": request_counts(ctx, request)["total"]}
    if role == D.QC_MANAGER:
        try:
            with _session(request) as db:
                # QCM-RETURNED-SV (2026-12-01): ოპერატორთან დაბრუნებული (მოლოდინში) „გადასაწყვეტში“ არ ითვლება —
                # იგივე წესი, რაც მთავარ გვერდზე და /qc/disagreements-ზე (services/operator_return.to_decide_clause)
                from .services import operator_return
                out["disputes"] = db.scalar(select(func.count(QcItem.id)).where(
                    scope.item_filter(ctx), operator_return.to_decide_clause())) or 0
        except Exception:
            pass
    return out


_PROTOCOL_RE = re.compile(r"\d{4,12}")


def redi_url(protocol_number) -> str | None:
    """REDI-ში ოქმის ბმული: საბაზო მისამართი + ოქმის ნომერი (მხოლოდ ციფრები; სხვა შემთხვევაში — None, ბმული არ ჩანს)."""
    from urllib.parse import quote
    from . import config as _cfg
    p = str(protocol_number or "").strip()
    if not _cfg.REDI_ITEM_URL or not _PROTOCOL_RE.fullmatch(p):
        return None
    return _cfg.REDI_ITEM_URL + quote(p, safe="")


env.globals["redi_url"] = redi_url
env.globals["item_dt"] = item_dt
env.globals["nav_items"] = nav_items
env.globals["dist_subnav"] = dist_subnav
env.globals["nav_counts"] = nav_counts


def viewer_role(request):
    """„მომხმარებლის ხედში“ — მნახველის (რეალური სესიის) აქტიური როლი: ადმინი ან QC მენეჯერი (security.current-ის წესით)."""
    v = getattr(getattr(request, "state", None), "viewer_role", None)
    if v:                                   # security.current-მა უკვე დაადგინა (მეორე DB კავშირის გარეშე)
        return v
    from .security import _default_role, read_session
    try:
        s, u = read_session(request)
    except Exception:
        return None
    if s is None or u is None:
        return None
    return s.active_role if s.active_role in u.role_set else _default_role(u)


env.globals["viewer_role"] = viewer_role
env.globals["ui_contract"] = ui_contract
env.globals["cr_notes"] = cr_notes
env.globals["return_note"] = return_note
env.globals["rework_count"] = rework_count
env.globals["friendly_err"] = friendly_err
env.globals["request_counts"] = request_counts
env.globals["has_route"] = has_route


def mail_enabled() -> bool:
    """T-073: კონვერტი / „შეტყობინებები“ — მხოლოდ QCP_MAIL=1-ზე (services/mail.ENABLED)."""
    from .services import mail
    return mail.enabled()


env.globals["mail_enabled"] = mail_enabled
from .workflow import UPLOADS_ENABLED as _UPLOADS  # noqa: E402
from .workflow import CLARIFICATION_ENABLED as _CLAR, VERDICT_CHOICES as _VCH  # noqa: E402
env.globals["UPLOADS_ENABLED"] = _UPLOADS
env.globals["CLARIFICATION_ENABLED"] = _CLAR       # ⏸ დროებით False — „დაზუსტება“ ახალ არჩევაში არ ჩანს
env.globals["VERDICT_CHOICES"] = _VCH
