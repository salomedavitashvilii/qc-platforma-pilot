# -*- coding: utf-8 -*-
"""
აპლიკაციის ქარხანა.

გაშვება:  .venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8200
API დოკუმენტაცია (IT-სთვის): http://127.0.0.1:8200/docs
"""
try:                                    # კორპორატიული სერტიფიკატი (Google OAuth, SMTP TLS)
    import truststore
    truststore.inject_into_ssl()
except ImportError:                     # pragma: no cover
    pass

import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import config
from .config import APP_DIR, API_DOCS
from .db import Base, engine, verify_database
from .routes import (admin, api, auth, distribution, distributor_import, field, google_auth, help, items, pages,
                     preqc, qc, stats)
from .routes import feedback
from .routes import preqc_review
from .routes import preqc_delete
from .routes import preqc_ingest
from .routes import legacy_review
from .routes import archive as archive_routes
from .routes import deputies as deputies_routes
from .routes import decision_change as decision_change_routes
from .routes import report_adjustments as report_adjustments_routes
from .routes import distribution_api as distribution_api_routes
from .services.preqc_ingest import ENDPOINT as PREQC_ENDPOINT, authenticate as preqc_authenticate
from .services.preqc_f2 import PATH_RE as PREQC_F2_PATH, VIEW_PATH_RE as PREQC_F2_VIEW_PATH
from .services.preqc_map import PATH_RE as PREQC_MAP_PATH
from .security import UNSAFE_METHODS, LoginRequired, same_origin, view_as_blocks
from .templating import templates
from .services import request_metrics

app = FastAPI(
    title="NAPR — ხარისხის კონტროლის ერთიანი პლატფორმა (პროტოტიპი)",
    version=__version__,
    description="განაწილება · QC შემოწმება · ველის პასუხები · Pre-QC · სტატისტიკა. "
                "ყველა მოთხოვნა როლითა და საკუთრებით იფილტრება სერვერზე.",
    # 🔒 საწარმოოში API-ს აღწერა საჯაროდ არ ჩანს (QCP_API_DOCS, config.py)
    docs_url="/docs" if API_DOCS else None,
    redoc_url="/redoc" if API_DOCS else None,
    openapi_url="/openapi.json" if API_DOCS else None,
)
verify_database()                       # PostgreSQL: მხოლოდ QCP_DATABASE_EXPECT ბაზაში
# წაშლის მოთხოვნების / არქივის ცხრილები — მხოლოდ კონტროლირებადი migration-ით (scripts/migrate_archive.py)
from .services.archive import TABLES as _ARCHIVE_TABLES  # noqa: E402
from .services.decision_change import TABLES as _DECISION_TABLES  # noqa: E402  (scripts/migrate_decision_change.py)
from .services.deputies import TABLES as _DEPUTY_TABLES  # noqa: E402  (scripts/migrate_deputies.py)
from .services.block_order import TABLES as _BLOCK_ORDER_TABLES  # noqa: E402  (scripts/migrate_operator_block_order.py)
from .services.distribution_api import TABLES as _DIST_API_TABLES  # noqa: E402  (scripts/migrate_dist_api.py)
from .services.pool import TABLES as _POOL_TABLES  # noqa: E402  (scripts/migrate_dist_pool.py)
from .services.item_revert import TABLES as _REVERT_TABLES  # noqa: E402  (scripts/migrate_item_revert.py, T-072)
from .services.mail import TABLES as _MAIL_TABLES  # noqa: E402  (scripts/migrate_mail.py, T-073)
from .services.plan_shortfall import TABLES as _SHORTFALL_TABLES  # noqa: E402  (scripts/migrate_plan_shortfall.py)
_MIGRATION_ONLY = (_ARCHIVE_TABLES + _DECISION_TABLES + _DEPUTY_TABLES + _BLOCK_ORDER_TABLES + _DIST_API_TABLES
                   + _POOL_TABLES + _REVERT_TABLES + _MAIL_TABLES + _SHORTFALL_TABLES)
Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in _MIGRATION_ONLY])

# 📊 T-040: სტატისტიკის snapshot-ების ფონური განახლება — სერვერის სიცოცხლის განმავლობაში (lifespan); გაჩერებისას
#    ნაკადი სუფთად ჩერდება. TestClient კონტექსტის გარეშე lifespan-ს არ უშვებს — ტესტები refresh_due()-ს პირდაპირ იძახებს.
import contextlib  # noqa: E402

from .services import stats_snapshots as _snap  # noqa: E402
from .services import stats_scheduler as _stats_schedule  # noqa: E402
from .services import plan_shortfall as _plan_shortfall  # noqa: E402  (21:00 — გეგმის ვერშესრულების გამოვლენა)

_base_lifespan = app.router.lifespan_context


def _warm_presence():
    """T-053: აუზის / Desktop API-ს ცხრილების cache — startup-ზე, ერთი სესიით (სხვა მოთხოვნა ჯერ არ არის). მოთხოვნისას
    ცივი cache მხოლოდ მოთხოვნის კავშირით მოწმდება; ნავიგაცია (db=None) კავშირს არ ხსნის და ამ cache-ს კითხულობს.
    შეცდომა ჩართვას არ აგდებს — მაშინ cache პირველივე db-იან შემოწმებაზე ივსება."""
    from .db import SessionLocal
    from .services import distribution_api as _S, pool as _P
    try:
        with SessionLocal() as s:
            _S.present(s)
            _P.present(s)
            s.rollback()
    except Exception as e:  # noqa: BLE001
        logging.getLogger("qcp.pool").warning("presence warm-up failed: %s", type(e).__name__)


@contextlib.asynccontextmanager
async def _lifespan(a):
    async with _base_lifespan(a) as state:
        _warm_presence()
        _snap.background.start()
        _stats_schedule.background.start()
        _plan_shortfall.background.start()
        try:
            yield state
        finally:
            _plan_shortfall.background.shutdown()
            _stats_schedule.background.shutdown()
            _snap.background.shutdown()


app.router.lifespan_context = _lifespan

app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
for r in (auth, google_auth, pages, qc, field, items, distribution, distributor_import, stats, preqc, admin, api, help):
    app.include_router(r.router)
app.include_router(preqc_ingest.router)
app.include_router(feedback.router)
app.include_router(preqc_review.router)
app.include_router(preqc_delete.router)
app.include_router(legacy_review.router)
app.include_router(archive_routes.router)
from .routes import item_revert as item_revert_routes  # noqa: E402  (T-072)
app.include_router(item_revert_routes.router)
from .routes import mail as mail_routes  # noqa: E402  (T-073)
app.include_router(mail_routes.router)
app.include_router(deputies_routes.router)
app.include_router(decision_change_routes.router)
app.include_router(report_adjustments_routes.router)
app.include_router(distribution_api_routes.router)
from .routes import pool as pool_routes  # noqa: E402
app.include_router(pool_routes.router)
from .routes import pid_import as pid_import_routes  # noqa: E402
app.include_router(pid_import_routes.router)


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    """CSRF — ყველა მდგომარეობის შემცვლელ მოთხოვნაზე, მაშინაც, თუ route-მა same_origin() დაივიწყა."""
    if request.method in UNSAFE_METHODS:
        try:
            if request.method == "POST" and request.scope["path"] == _stats_schedule.MACHINE_PATH:
                _stats_schedule.authenticate_wake(request)
            elif request.method == "POST" and request.url.path == PREQC_ENDPOINT:
                preqc_authenticate(request)
            elif request.method == "PUT" and PREQC_MAP_PATH.fullmatch(request.scope["path"]):
                # 🗺 machine-only (Bearer, no session cookie); switched off → as if the route did not exist
                if not config.PREQC_MAP:
                    raise HTTPException(404, "Not Found")
                preqc_authenticate(request)
            elif request.method == "PUT" and PREQC_F2_PATH.fullmatch(request.scope["path"]):
                # 🔐 F2 — the same machine-only rule
                if not config.PREQC_F2:
                    raise HTTPException(404, "Not Found")
                preqc_authenticate(request)
            elif request.method == "POST" and PREQC_F2_VIEW_PATH.fullmatch(request.scope["path"]) and not config.PREQC_F2:
                # 🔐 F2 view switched off → 404 for everyone, before the CSRF and login checks
                raise HTTPException(404, "Not Found")
            else:
                same_origin(request)
                if view_as_blocks(request):     # 🔐 „მომხმარებლის ხედი“ — მხოლოდ ნახვა, სერვერზე
                    raise HTTPException(403, "მომხმარებლის ხედში ცვლილება შეუძლებელია — "
                                             "დაბრუნდით ადმინისტრატორის ხედზე.")
        except HTTPException as exc:
            return await _http_error(request, exc)
    return await call_next(request)


# 🔐 Canonical-path guard. Starlette runs the middleware registered LAST as the outermost, so the order of the three
#    registrations here gives:  security_headers → CanonicalPathGuard → csrf_guard → routing / auth.
#    The guard's early 404 therefore carries the shared security headers, and it still runs before CSRF, routing, auth.
from .path_guard import CanonicalPathGuard  # noqa: E402
app.add_middleware(CanonicalPathGuard)


_perf_log = logging.getLogger("qcp.perf")
SLOW_MS = 1500
# 🗄 ერთი წლის ქეში (T-036 C3): მხოლოდ მაშინ, როცა URL-ის ?v= ამ პროცესის ASSET_V-ს ემთხვევა — deploy-ის
#    გადაფარვისას ძველი პროცესი ახალი ?v=-ით ძველ ფაილს „სამუდამოდ“ არ დააქეშირებს. vendor/* — იგივე წესით
#    (ბრიფის ვერსიონირებული ნაწილი); ?v=-ის გარეშე (მათ შორის CSS-ის @import, ფონტები) — როგორც ადრე, no-cache.
IMMUTABLE = "public, max-age=31536000, immutable"


def _static_cache_control(request: Request) -> str:
    v = request.query_params.get("v")
    return IMMUTABLE if v and v == templates.env.globals.get("ASSET_V") else "no-cache"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    t0 = time.perf_counter()
    token, m = request_metrics.start()
    try:
        resp = await call_next(request)
    finally:
        request_metrics.stop(token)      # შეცდომაზეც — context არ „ჟონავს“ შემდეგ მოთხოვნაში
    # ⏱ გვერდის სერვერული დრო (წარმადობა, 2026-11-17; T-036 — + db / sql): DevTools → Network → Timing →
    #    Server Timing; ნელი — Render-ის ლოგში. მხოლოდ მეთოდი / გზა (query string-ის გარეშე) / სტატუსი / ms /
    #    SQL-ის რაოდენობა — SQL ტექსტი, პარამეტრები, პირის მონაცემი არა.
    ms = (time.perf_counter() - t0) * 1000
    resp.headers.setdefault("Server-Timing", f'app;dur={ms:.0f}, db;dur={m.db_ms:.0f}, sql;desc="{m.sql}"')
    if ms >= SLOW_MS and not request.url.path.startswith("/static/"):
        _perf_log.warning("slow request %s %s %s %.0f ms db=%.0f ms sql=%d", request.method, request.url.path,
                          resp.status_code, ms, m.db_ms, m.sql)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path == "/preqc" or request.url.path.startswith(("/api/", "/items/", "/preqc/")):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif request.url.path.startswith("/static/"):
        # ვერსიონირებული (?v= = ASSET_V) — ერთი წელი; სხვა — ბრაუზერი ყოველთვის გადაამოწმებს (ETag → 304)
        resp.headers.setdefault("Cache-Control", _static_cache_control(request) if resp.status_code in (200, 304)
                                else "no-cache")
    return resp


@app.exception_handler(LoginRequired)
async def _login_required(request: Request, exc: LoginRequired):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "login_required"}, status_code=401)
    nxt = request.url.path if request.method == "GET" else "/"
    return RedirectResponse(f"/login?next={nxt}", status_code=303)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)  # Retry-After (503)
    titles = {403: "წვდომა შეზღუდულია", 404: "ვერ მოიძებნა"}
    return templates.TemplateResponse(
        request, "error.html",
        {"code": exc.status_code, "title": titles.get(exc.status_code, "შეცდომა"),
         "detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
