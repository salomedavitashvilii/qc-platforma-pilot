# -*- coding: utf-8 -*-
"""
შესვლა, სესია და უფლებები.

  • სესია სერვერის მხარეს ინახება (`sessions` ცხრილი); cookie-ში მხოლოდ
    ხელმოწერილი sid დევს — გასვლა ან მომხმარებლის გათიშვა მაშინვე მოქმედებს.
  • ყოველი გვერდი/API აქტიურ როლს სერვერზე ამოწმებს; ინტერფეისში დამალვა
    უსაფრთხოება არ არის.
  • მდგომარეობის შემცვლელ მოთხოვნებზე — იგივე წყაროს შემოწმება (CSRF).

🔒 პროტოტიპში შესვლა მომხმარებლის არჩევით ხდება (დემო რეჟიმი). საწარმოოში
   იგივე სესიის მექანიზმი Google OIDC-ის შემდეგ ირთვება — მხოლოდ იმ
   ელფოსტებისთვის, რომლებიც ადმინმა დაარეგისტრირა.
"""
import datetime as dt
import hashlib
import hmac
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from itsdangerous import BadSignature, URLSafeSerializer

from . import domain as D
from .config import BASE_URL, SESSION_COOKIE, SESSION_HOURS, SESSION_SECRET
from .db import SessionLocal
from .models import AuditLog, Session, User

_signer = URLSafeSerializer(SESSION_SECRET, salt="qcp-session")


class LoginRequired(Exception):
    pass


def create_session(db, user: User, request: Request, role: str | None = None) -> str:
    sid = secrets.token_urlsafe(32)
    role = role if role in user.role_set else _default_role(user)
    db.add(Session(sid=sid, user_id=user.id, active_role=role,
                   expires_at=dt.datetime.now() + dt.timedelta(hours=SESSION_HOURS),
                   ip=request.client.host if request.client else None,
                   user_agent=(request.headers.get("user-agent") or "")[:300]))
    audit(db, user, "login", "user", user.id, {"role": role}, request)
    db.commit()
    return _signer.dumps(sid)


def _default_role(user: User):
    order = (D.ADMIN, D.QC_MANAGER, D.QC_OPERATOR, D.COORDINATOR, D.FIELD_MANAGER, D.SURVEYOR)
    for r in order:
        if r in user.role_set:
            return r
    return None


def read_session(request: Request, db=None):
    """(session, user) ან (None, None). DB სესია მოთხოვნის ბოლოს იხურება. `db` — გამომძახებლის სესია (ერთი
    checkout-ისთვის; security.current); მის გარეშე — საკუთარი, დახურვით (როგორც ადრე)."""
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None, None
    try:
        sid = _signer.loads(raw)
    except BadSignature:
        return None, None
    own = db is None
    db = SessionLocal() if own else db
    try:
        s = db.get(Session, sid)
        if s is None or s.revoked_at or s.expires_at < dt.datetime.now():
            return None, None
        u = db.get(User, s.user_id)
        if u is None or not u.active:
            return None, None
        _ = u.role_set
        db.expunge_all()
        return s, u
    finally:
        if own:
            db.close()


def revoke(db, request: Request):
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return
    try:
        sid = _signer.loads(raw)
    except BadSignature:
        return
    s = db.get(Session, sid)
    if s and not s.revoked_at:
        s.revoked_at = dt.datetime.now()
        db.commit()


def switch_role(db, request: Request, role: str):
    raw = request.cookies.get(SESSION_COOKIE)
    sid = _signer.loads(raw)
    s = db.get(Session, sid)
    u = db.get(User, s.user_id)
    from .services import deputies
    if role not in u.role_set and deputies.acting(db, u, role) is None:     # მონაცვლეობით — მხოლოდ მოქმედ პერიოდში
        raise HTTPException(403, "ეს როლი თქვენ არ გაქვთ.")
    s.active_role = role
    audit(db, u, "role_switch", "user", u.id, {"role": role}, request)
    db.commit()


class Ctx:
    """მიმდინარე მომხმარებელი + აქტიური როლი (ყოველ მოთხოვნაზე ბაზიდან).
    `viewer` — ადმინი „მომხმარებლის ხედში“ (მხოლოდ ნახვა); მაშინ `user`/`role` ნახვადი მომხმარებლისაა."""

    def __init__(self, user: User, role: str, viewer: User | None = None, deputy_for: User | None = None):
        self.user = user
        self.role = role
        self.viewer = viewer
        self.deputy_for = deputy_for          # მონაცვლის რეჟიმი: ვის ანაცვლებს (services/deputies); user — რეალური

    @property
    def is_admin(self):
        return self.role == D.ADMIN

    def can(self, *roles):
        return self.role in roles


CACHE_SCOPE_VERSION = "1"


def cache_scope(request: Request, ctx: Ctx, purpose: str = "stats") -> str:
    """ბრაუზერის (ჩანართის) cache-ის გასაღების ნიშანი (2026-11-17, სტატისტიკის Session Cache): HMAC-SHA256 სერვერის
    საიდუმლოთი — სესია (sid), ნამდვილი (შესული) მომხმარებელი, აქტიური მომხმარებელი, როლი, „მომხმარებლის ხედის“ ადმინი,
    დანიშნულება. ნიშნიდან sid ან სხვა საიდუმლო ვერ აღდგება. იცვლება: შესვლა / გასვლა (ახალი sid), როლის შეცვლა, View As
    ჩართვა / გამორთვა / სხვა მომხმარებელი. სესიის გარეშე — ცარიელი სტრიქონი (cache არ გამოიყენება)."""
    # ბაზის გარეშე (2026-11-18, pool-ის ამოწურვა): სესიის ვალიდურობა იმავე მოთხოვნაში `current`-მა უკვე შეამოწმა;
    # sid — ხელმოწერილი cookie-დან; ნამდვილი მომხმარებელი — View As-ში viewer (= სესიის მომხმარებელი), სხვაგან ctx.user.
    # მნიშვნელობები იგივეა, რაც read_session-ით — ნიშანი არ იცვლება (Session Cache არ ნულდება).
    raw = request.cookies.get(SESSION_COOKIE)
    try:
        sid = _signer.loads(raw) if raw else None
    except BadSignature:
        sid = None
    if not sid or getattr(ctx, "user", None) is None:
        return ""
    viewer_u = getattr(ctx, "viewer", None)
    real_id = viewer_u.id if viewer_u is not None else ctx.user.id
    viewer = viewer_u.id if viewer_u is not None else ""
    msg = "|".join(map(str, (CACHE_SCOPE_VERSION, purpose, sid, real_id, ctx.user.id, ctx.role, viewer)))
    return hmac.new(SESSION_SECRET.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def real_current(request: Request) -> Ctx:
    """ნამდვილი შესული მომხმარებელი — „მომხმარებლის ხედის“ გარეშე."""
    s, u = read_session(request)
    if u is None:
        raise LoginRequired()
    role = s.active_role if s.active_role in u.role_set else _default_role(u)
    return Ctx(u, role)


def _deputy(s, u, db=None):
    """მონაცვლის რეჟიმი (services/deputies): სესიის როლი მენეჯერისაა, მომხმარებელს ის საკუთარი არ აქვს, მაგრამ
    ახლა მოქმედი მონაცვლეობა აქვს → (როლი, მენეჯერი). ყოველ მოთხოვნაზე ბაზიდან — ვადა / გაუქმება მაშინვე მოქმედებს."""
    if s.active_role in u.role_set or s.active_role not in (D.FIELD_MANAGER, D.QC_MANAGER):
        return None
    from .services import deputies
    own = db is None
    db = SessionLocal() if own else db
    try:
        a = deputies.acting(db, u, s.active_role)
        if a is None:
            return None
        p = db.get(User, a.principal_id)
        _ = p.role_set
        db.expunge_all()
        return s.active_role, p
    finally:
        if own:
            db.close()


def current(request: Request) -> Ctx:
    # ⚡ 2026-11-24 (QueuePool 3 + 2): სესია / მონაცვლე / View As — ერთი DB სესიით (ადრე — 1–3 ცალკე checkout);
    #    წესები და შემოწმებები — უცვლელი
    db = SessionLocal()
    try:
        s, u = read_session(request, db)
        if u is None:
            raise LoginRequired()
        dep = _deputy(s, u, db)
        if dep is not None:                   # მონაცვლე: რეალური მომხმარებელი რჩება (ავტორი), scope — მენეჯრის
            if dep[0] == D.FIELD_MANAGER:
                u.acting_for_id = dep[1].id   # scope.item_filter / workflow.is_primary_manager — მენეჯრის ოქმები
            return Ctx(u, dep[0], deputy_for=dep[1])
        role = s.active_role if s.active_role in u.role_set else _default_role(u)
        target = _view_as_target(request, s, u, role, db)
    finally:
        db.close()
    if target is not None:
        request.state.viewer_role = role      # templating.viewer_role — შაბლონში ხელახალი read_session-ის გარეშე
        return Ctx(target[0], target[1], viewer=u)
    return Ctx(u, role)


# ── „მომხმარებლის ხედი“ (View As) — მხოლოდ ნახვა ─────────────────────────
# 🔐 რეალური impersonation არ არის: სესია, ანგარიში და ავტორიზაცია ადმინისაა. ცალკე ხელმოწერილი cookie
#    ადმინის სესიაზეა მიბმული (sid-ის ანაბეჭდი) და მოქმედებს, სანამ ადმინის როლი აქტიურია. ჩაწერის ყველა
#    მოთხოვნა (POST/PUT/PATCH/DELETE) ამ რეჟიმში იბლოკება ცენტრალურად — main.csrf_guard → view_as_blocks().
VIEW_AS_COOKIE = "qcp_view_as"
# ვის შეუძლია „მომხმარებლის ხედი“ (2026-11-20: + QC მენეჯერი). ადმინის ხედი არავისთვის (_view_as_target).
VIEW_AS_VIEWERS = (D.ADMIN, D.QC_MANAGER)
VIEW_AS_ALLOWED_PATHS = ("/view-as/stop", "/logout")
_view_as_signer = URLSafeSerializer(SESSION_SECRET, salt="qcp-view-as")


def _sid_tag(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()[:24]


def view_as_token(request: Request, user_id: int, role: str, viewer_role: str = D.ADMIN) -> str:
    s, _ = read_session(request)
    return _view_as_signer.dumps({"s": _sid_tag(s.sid), "u": user_id, "r": role, "v": viewer_role})


def _view_as_target(request: Request, s, u, role, db=None):
    raw = request.cookies.get(VIEW_AS_COOKIE)
    if not raw or s is None or role not in VIEW_AS_VIEWERS:
        return None
    try:
        data = _view_as_signer.loads(raw)
    except BadSignature:
        return None
    if not isinstance(data, dict) or data.get("s") != _sid_tag(s.sid):
        return None
    # ტოკენი მნახველის როლზეა მიბმული (ძველი, „v“-ს გარეშე — მხოლოდ ადმინისა): როლის შეცვლისას ხედი წყდება
    if data.get("v", D.ADMIN) != role:
        return None
    own = db is None
    db = SessionLocal() if own else db
    try:
        t = db.get(User, data.get("u"))
        if t is None or not t.active or data.get("r") == D.ADMIN or data.get("r") not in t.role_set:
            return None
        db.expunge_all()
        return t, data["r"]
    finally:
        if own:
            db.close()


def view_as_blocks(request: Request) -> bool:
    """True — ადმინი „მომხმარებლის ხედშია“ და მოთხოვნა ჩაწერისაა (გარდა გამოსვლისა)."""
    if request.method not in UNSAFE_METHODS or request.url.path in VIEW_AS_ALLOWED_PATHS:
        return False
    if VIEW_AS_COOKIE not in request.cookies:
        return False
    s, u = read_session(request)
    if u is None:
        return False
    role = s.active_role if s.active_role in u.role_set else _default_role(u)
    return _view_as_target(request, s, u, role) is not None


def require(*roles):
    """FastAPI dependency: აქტიური როლი უნდა იყოს ჩამოთვლილთაგან."""
    def dep(request: Request) -> Ctx:
        ctx = current(request)
        if roles and ctx.role not in roles:
            raise HTTPException(403, "ამ გვერდზე წვდომა თქვენს როლს არ აქვს.")
        return ctx
    return dep


UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def safe_path(url, default: str = "/") -> str:
    """გადამისამართება მხოლოდ იმავე საიტის გზაზე (T-023 S-02): `/…` — არა `//host`, `\\`, სქემა ან საკონტროლო სიმბოლო."""
    u = str(url or "")
    if not u.startswith("/") or u.startswith("//") or any(ch == "\\" or ord(ch) < 32 or ord(ch) == 127 for ch in u):
        return default
    return u


def _origin(value: str, *, allow_path=False):
    """Strict HTTP(S) origin tuple; do not let urlsplit silently strip controls."""
    if not value or any(ord(ch) <= 32 or ord(ch) == 127 for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        if not allow_path and (parsed.path or parsed.query or parsed.fragment):
            return None
        port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
        return parsed.scheme, parsed.hostname.lower(), port
    except ValueError:
        return None


def same_origin(request: Request):
    """Central Fetch-Metadata + strict Origin/Referer policy (no body parsing).

    Cookie-bearing unsafe requests require source proof. QCP_BASE_URL is the
    authoritative public origin when configured; raw forwarded headers are not
    trusted here. Cookie-less CLI/demo login retains its existing compatibility;
    supplied source headers and browser Fetch Metadata are always checked.
    """
    message = "მოთხოვნის წყარო ვერ დადასტურდა — განაახლეთ გვერდი და სცადეთ ხელახლა."
    for name in ("origin", "referer", "host", "sec-fetch-site"):
        if len(request.headers.getlist(name)) > 1:
            raise HTTPException(403, message)
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site not in ("same-origin", "none"):
        raise HTTPException(403, message)
    # Presence matters: an empty/opaque Origin must never fall back to Referer.
    if "origin" in request.headers:
        source = _origin(request.headers["origin"])
    elif "referer" in request.headers:
        source = _origin(request.headers["referer"], allow_path=True)
    else:
        if SESSION_COOKIE in request.cookies:
            raise HTTPException(403, message)
        return
    expected = _origin(BASE_URL or str(request.url), allow_path=True)
    if source is None or expected is None or source != expected:
        raise HTTPException(403, message)


def audit(db, user, action, entity=None, entity_id=None, detail=None, request=None):
    db.add(AuditLog(actor_id=user.id if user else None, action=action, entity=entity,
                    entity_id=entity_id, detail=detail,
                    ip=request.client.host if request is not None and request.client else None))
