# -*- coding: utf-8 -*-
"""
პარამეტრები — გარემოს ცვლადებიდან, ნაგულისხმევი მნიშვნელობებით.

პროტოტიპი ლოკალურად მუშაობს (SQLite). საწარმოო ვერსიაში იგივე კოდი
PostgreSQL-ზე გადავა — საკმარისია `QCP_DATABASE_URL`-ის შეცვლა.
"""
import os
import secrets
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"

# 🔐 AI აგენტი რეალურ მონაცემს არ ხსნის (AGENTS.md; ლუკა, 2026-10-26). Claude Code თავის ბრძანებებს
#    CLAUDECODE=1-ით უშვებს, agent.ps1 — QCP_AGENT=1-ით. მაშინ ყველა ადგილი, რომელიც დემო ან დროებით
#    საქაღალდეში არ არის, დემოთი იცვლება — როგორც არ უნდა გაეშვას აგენტი (Task, პანელი, ტერმინალი).
AGENT = os.environ.get("CLAUDECODE") == "1" or os.environ.get("QCP_AGENT") == "1"
DEMO_DIR = ROOT.parent / "qc-demo-data"


def _inside(p: Path, base: Path) -> bool:
    a, b = (os.path.normcase(os.path.realpath(x)) for x in (p, base))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _agent_safe(p: Path, demo: Path) -> Path:
    if AGENT and not any(_inside(p, b) for b in (DEMO_DIR, Path(tempfile.gettempdir()))):
        return demo
    return p


DATA_DIR = _agent_safe(Path(os.environ.get("QCP_DATA_DIR", ROOT / "data")), DEMO_DIR)
RAW_DIR = DATA_DIR / "raw"
UPLOAD_DIR = DATA_DIR / "uploads"
SEED_DIR = APP_DIR / "seed"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

_default_db = f"sqlite:///{(DATA_DIR / 'platform.db').as_posix()}"


def _normalize_db_url(url: str) -> str:
    """Render გასცემს `postgres://` / `postgresql://`-ს; ჩვენი დრაივერი psycopg v3-ია."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _normalize_db_url(os.environ.get("QCP_DATABASE_URL", _default_db))
# PostgreSQL-ზე სავალდებულო: ბაზის სახელი, რომელშიც ცხრილების შექმნა დაშვებულია (მაგ. qcp_pilot)
DATABASE_EXPECT = os.environ.get("QCP_DATABASE_EXPECT", "").strip()
if AGENT and DATABASE_URL.startswith("sqlite:///") and \
        _agent_safe(Path(DATABASE_URL[len("sqlite:///"):]), DEMO_DIR) == DEMO_DIR:
    DATABASE_URL = _default_db


def _agent_safe_server_db(url: str) -> bool:
    """🔐 აგენტს სერვერული ბაზა მხოლოდ ლოკალური PostgreSQL-ია და მხოლოდ `qcp_test*` სახელით."""
    from sqlalchemy.engine import make_url
    try:
        u = make_url(url)
    except Exception:  # noqa: BLE001 — გაუგებარი მისამართი = დაუშვებელი
        return False
    return (u.get_backend_name() == "postgresql" and u.host in ("localhost", "127.0.0.1", "::1")
            and (u.database or "").startswith("qcp_test"))


if AGENT and not DATABASE_URL.startswith("sqlite:") and not _agent_safe_server_db(DATABASE_URL):
    DATABASE_URL = _default_db
SERVER_DB = not DATABASE_URL.startswith("sqlite:")
# 🔐 Render-ზე (Render თავად აყენებს RENDER=true) SQLite = დროებითი დისკი — deploy/გადატვირთვა მონაცემს წაშლიდა.
#    QCP_DATABASE_URL-ის გარეშე სერვერი არ ირთვება (ჩუმად SQLite-ზე გადასვლის ნაცვლად).
if os.environ.get("RENDER", "").lower() == "true" and not SERVER_DB and not AGENT:
    raise RuntimeError("Render: QCP_DATABASE_URL (PostgreSQL) is required — refusing to start on a temporary SQLite file")

# განაწილების წყარო — არსებული პროგრამის ლოკალური ბაზა (მხოლოდ კითხვა).
# საწარმოოში ეს იქნება ღამის იმპორტი GDB-დან ან სააგენტოს ბაზიდან.
DISTRIBUTOR_DB = _agent_safe(Path(os.environ.get(
    "QCP_DISTRIBUTOR_DB",
    ROOT.parent / "dzveli masalebi da saitebi" / "NAPR_Distributor" / "napr_data.sqlite")),
    DEMO_DIR / "distributor.sqlite")

# QC სამუშაო.xlsx — ძველი პერიოდი + სახელების რუკა (Reference)
QC_WORKBOOK = _agent_safe(Path(os.environ.get(
    "QCP_QC_WORKBOOK", ROOT.parents[1] / "კონტროლ;ის სტატისტიკა" / "QC სამუშაო.xlsx")),
    DEMO_DIR / "no-workbook.xlsx")


def _secret():
    """სესიის გასაღები — ერთხელ იქმნება და data/-ში ინახება."""
    env = os.environ.get("QCP_SESSION_SECRET")
    if env:
        if SERVER_DB and len(env) < 32:
            raise RuntimeError("QCP_SESSION_SECRET must be at least 32 characters")
        return env
    if SERVER_DB:                                   # Render: დისკი დროებითია — გასაღები მხოლოდ გარემოდან
        raise RuntimeError("QCP_SESSION_SECRET is required with a server database")
    f = DATA_DIR / ".session_secret"
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    s = secrets.token_hex(32)
    f.write_text(s, encoding="utf-8")
    return s


SESSION_SECRET = _secret()
SESSION_COOKIE = "qcp_session"
SESSION_HOURS = 12

# 🔒 დემო რეჟიმი: შესვლა მომხმარებლის არჩევით (Google-ის გარეშე).
# საწარმოოში — Google OIDC, მხოლოდ რეგისტრირებული ელფოსტებით. ნაგულისხმევად გამორთულია (T-023 S-01);
# ლოკალური გამშვებები (run_local.py, serve_lan.py, agent.ps1, portable) მას ცალსახად რთავენ.
DEMO_LOGIN = os.environ.get("QCP_DEMO_LOGIN", "0") == "1"
# დეველოპერული გვერდები: /docs, /redoc, /openapi.json, საცდელი დიზაინი (T-023 S-08).
# ძირითადი flag — QCP_API_DOCS (T-023). ძველი QCP_DEV_PAGES მხოლოდ fallback-ია;
# ორივეს არსებობისას QCP_API_DOCS იმარჯვებს, ამიტომ runtime მნიშვნელობა ერთია.
API_DOCS = os.environ.get("QCP_API_DOCS", os.environ.get("QCP_DEV_PAGES", "0")) == "1"
DEV_PAGES = API_DOCS
# ქსელში (LAN) ჩვენებისას — დემო შესვლა მხოლოდ ამ კოდით (run_lan.bat ყოველ გაშვებაზე ქმნის)
DEMO_PIN = os.environ.get("QCP_DEMO_PIN", "").strip()
GOOGLE_CLIENT_ID = os.environ.get("QCP_GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("QCP_GOOGLE_CLIENT_SECRET", "")
# სურვილისამებრ: მხოლოდ ერთი Google Workspace დომენი (მაგ. napr.gov.ge); ცარიელი — პირადი Gmail-იც
GOOGLE_ALLOWED_DOMAIN = os.environ.get("QCP_GOOGLE_ALLOWED_DOMAIN", "").strip().lower()

# საიტის საჯარო მისამართი (მეილის ბმულები, Google-ის redirect). ცარიელი — მოთხოვნიდან.
BASE_URL = os.environ.get("QCP_BASE_URL", "").rstrip("/")
# 🔐 ქუქები მხოლოდ HTTPS-ით: ჩართულია https მისამართზე ან სერვერულ ბაზაზე (Render);
#    ლოკალური http ტესტისთვის — QCP_COOKIE_SECURE=0 ცალსახად
COOKIE_SECURE = os.environ.get(
    "QCP_COOKIE_SECURE", "1" if BASE_URL.startswith("https://") or SERVER_DB else "0") == "1"

# 🔐 Pre-QC Validator-ის მიღებული შედეგები ველის როლებს (ამზომველი, მენეჯერი): ნაგულისხმევად — არა,
#    მხოლოდ Admin. ოქმის ნომრით მიბმა ნამდვილ მფლობელს არ ამტკიცებს (payload-ში cadcode არ არის).
PREQC_FIELD_VISIBLE = os.environ.get("QCP_PREQC_FIELD_VISIBLE", "0") == "1"
# 1 → field roles see only results with a proven owner: an HMAC ref and, if QCP_PREQC_NAME_ACCESS=1, an Admin-approved D2 name
PREQC_REQUIRE_SURVEYOR = os.environ.get("QCP_PREQC_REQUIRE_SURVEYOR", "0") == "1"
# 🔐 QC-მდე მფლობელი: Sender-ი ოქმის ამზომველის პირადი ნომრის HMAC-ს აგზავნის (`protocol.surveyor_ref`), ამ საერთო
#    საიდუმლოთი. ცარიელი → QC-მდე შედეგს მხოლოდ Admin ხედავს. პირადი ნომერი არასოდეს გადაიცემა და არ ინახება payload-ში.
PREQC_SURVEYOR_KEY = os.environ.get("QCP_PREQC_SURVEYOR_KEY", "")
# როტაცია: ძველი გასაღებები (მძიმით). მათი ანაბეჭდი ისევ იცნობა; სიიდან ამოღებული გასაღების ჩანაწერები მხოლოდ Admin-ს რჩება.
PREQC_SURVEYOR_KEYS_PREVIOUS = tuple(k.strip() for k in os.environ.get("QCP_PREQC_SURVEYOR_KEY_PREVIOUS", "").split(",") if k.strip())


PREQC_PILOT_MANAGERS_MAX = 3


def _pilot_manager_ids(raw):
    """1–3 განსხვავებული დადებითი users.id მძიმით; სხვა ნებისმიერი მნიშვნელობა (ცარიელი, დუბლი, არარიცხვითი, 0,
    ცარიელი ელემენტი, 3-ზე მეტი) → () და საველე წვდომა დახურულია."""
    parts = [p.strip() for p in raw.split(",")]
    if not raw.strip() or not all(p.isascii() and p.isdigit() for p in parts):
        return ()
    ids = [int(p) for p in parts]
    if not 1 <= len(ids) <= PREQC_PILOT_MANAGERS_MAX or len(set(ids)) != len(ids) or 0 in ids:
        return ()
    return tuple(ids)


# 🔐 Pre-QC: D2-ის სახელით წვდომა — მხოლოდ Admin-ის დადასტურებული mapping-ით (`preqc_name_mappings`), მხოლოდ პილოტის (1–3)
#    გუნდისთვის და მხოლოდ QCP_PREQC_FIELD_VISIBLE=1 + QCP_PREQC_REQUIRE_SURVEYOR=1-თან ერთად. ნაგულისხმევად გამორთულია.
PREQC_NAME_ACCESS = os.environ.get("QCP_PREQC_NAME_ACCESS", "0") == "1"
# 🔐 Pre-QC-ის პილოტი: 1–3 საველე მენეჯერის users.id. მნიშვნელობა კონფიგურაციაშია და კოდში არ იწერება.
PREQC_PILOT_MANAGER_IDS = _pilot_manager_ids(os.environ.get("QCP_PREQC_PILOT_MANAGER_IDS", ""))
# 🔐 Pre-QC (სალომე, 2026-11-16): 1 → **ამზომველი** ხედავს მხოლოდ საკუთარ შედეგს (HMAC ref ან Admin-ის დადასტურებული
#    სახელი) პილოტის გუნდის წევრობის გარეშე. სხვა ყველა შემოწმება რჩება (სახელის უნიკალურობა, სეხნია, QC შემთხვევის
#    ამზომველი, TRUSTED/REVIEW, UNKNOWN). საველე მენეჯერის გუნდის ხედი — უცვლელად, მხოლოდ პილოტის მენეჯერებს.
PREQC_ALL_SURVEYORS = os.environ.get("QCP_PREQC_ALL_SURVEYORS", "0") == "1"
# 🗺 Pre-QC რუკა (map v1): მიღება და Admin-ის წაკითხვა. ნაგულისხმევად გამორთულია → ორივე endpoint 404.
#    QCP_PREQC_MAP_SINCE — ISO დრო ზონით; რუკა მიიღება მხოლოდ ამ დროის შემდეგ შემოწმებულ ვალიდაციაზე
#    (ისტორიული backfill არ ხდება). ცარიელი/არასწორი → არცერთი რუკა არ მიიღება.
PREQC_MAP = os.environ.get("QCP_PREQC_MAP", "0") == "1"


def _utc_naive(value):
    """ISO დრო ზონით → naive UTC. ნებისმიერი უვარგისი მნიშვნელობა (ზონის გარეშე, არა-ISO, UTC-ში გადაყვანისას
    datetime-ის დიაპაზონს გარეთ, მაგ. 0001-01-01T00:00:00+04:00) → None, ანუ fail-closed: აპი ირთვება, რუკა არ მიიღება."""
    import datetime as _dt
    try:
        t = _dt.datetime.fromisoformat(value.strip().upper().replace("Z", "+00:00"))
        if t.tzinfo is None:
            return None
        return t.astimezone(_dt.timezone.utc).replace(tzinfo=None)
    except (AttributeError, ValueError, OverflowError):
        return None


PREQC_MAP_SINCE = _utc_naive(os.environ.get("QCP_PREQC_MAP_SINCE", ""))
# 🕒 ძველი Pre-QC შედეგების დამალვა — ISO დრო ზონით (მაგ. 2030-01-01T00:00:00+04:00). ამ დრომდე **შემოწმებული**
#    (`checked_at`, არა მიღების დრო) შედეგები Pre-QC ხედებში არ ჩანს; ბაზაში არაფერი იშლება და არ იცვლება.
#    არ არის / უვარგისი (მაგ. ზონის გარეშე) → ფილტრი არ მოქმედებს, ყველა შედეგი ჩანს. წვდომას არასოდეს აფართოებს.
PREQC_RESULTS_SINCE = _utc_naive(os.environ.get("QCP_PREQC_RESULTS_SINCE", ""))
# 🔐 Pre-QC F2 შენიშვნის სრული ტექსტი (f2 v1): მიღება და Admin-ის ნახვა (აუდიტით). ნაგულისხმევად გამორთულია.
#    ტექსტი პირად მონაცემს შეიცავს — რეალურ მონაცემზე ჩართვამდე შენახვისა და წვდომის პოლიტიკა უნდა შეთანხმდეს.
PREQC_F2 = os.environ.get("QCP_PREQC_F2", "0") == "1"
# T-042: Desktop-იდან განაწილების API (docs/api/distribution-v1.md). ნაგულისხმევად გამორთულია → 404.
#   ცხრილები — მხოლოდ scripts/migrate_dist_api.py-ით (ჩართული, ცხრილის გარეშე → 503).
DIST_API = os.environ.get("QCP_DIST_API", "0") == "1"
# 🔐 შემსრულებლის პირადი ნომრის შენახვა (item_person_pids / dist_pool_pids, ღია ტექსტი — docs/api/pid-storage-v1.md).
#    1 — ინახება; 0 — ახალი არ ინახება, არსებული რჩება. Production-ზე 1 — მხოლოდ სალომეს დადასტურებით.
DIST_STORE_PID = os.environ.get("QCP_DIST_STORE_PID", "0") == "1"
# T-044 — განაწილების აუზი (docs/api/distribution-pool-v1.3.md). 0 → /pool, ადმინის გვერდი, polling — 404.
DIST_POOL = os.environ.get("QCP_DIST_POOL", "0") == "1"
# T-053 — აუზის ღია ოქმების ზღვარი (Capacity GET, PUT admission, refill მონიტორინგი — pool.open_limit()).
#   არ არის → 1000. მხოლოდ მთელი 1–5000; ცარიელი / არარიცხვითი / დიაპაზონს გარეთ → გაშვება ჩერდება.
#   ლიმიტის შემცირება არსებულ ღია მარაგს არ შლის — ახალი ატვირთვა უბრალოდ ელოდება.
POOL_OPEN_MAX_DEFAULT, POOL_OPEN_MAX_RANGE = 1000, (1, 5000)


def _pool_open_max(raw: str | None) -> int:
    if raw is None:
        return POOL_OPEN_MAX_DEFAULT
    s = raw.strip()
    lo, hi = POOL_OPEN_MAX_RANGE
    if not (s.isascii() and s.isdigit()) or not lo <= int(s) <= hi:
        raise RuntimeError(f"QCP_POOL_OPEN_MAX must be a whole number {lo}-{hi} (got {raw!r}); "
                           f"unset it to use {POOL_OPEN_MAX_DEFAULT}")
    return int(s)


POOL_OPEN_MAX = _pool_open_max(os.environ.get("QCP_POOL_OPEN_MAX"))
# ოქმის წაშლის მოთხოვნა / არქივირება (services/archive) — მხოლოდ migration-ის (scripts/migrate_archive.py) შემდეგ
ARCHIVE_ENABLED = os.environ.get("QCP_ARCHIVE", "0") == "1"
# REDI — ოქმის გახსნა გარე სისტემაში (2026-11-17): მხოლოდ ბმული ახალ ჩანართში; ავტორიზაცია — REDI-ის საკუთარი ბრაუზერული
# სესია. QC Platforma REDI-ს არ მიმართავს და მისი პაროლი / cookie / ტოკენი არ ინახება. ცარიელი → ბმული არ ჩანს.
REDI_ITEM_URL = os.environ.get(
    "QCP_REDI_ITEM_URL",
    "https://api.napr.gov.ge/lr/redi?pid=101&bid=gl_wf_frames:12916&FRAME=REDI.VIEW.PAGE&MENU=VIEW&ITEM_ID=").strip()
# QC გადაწყვეტილების შეცვლა (services/decision_change) — მხოლოდ migration-ის (scripts/migrate_decision_change.py) შემდეგ
DECISION_CHANGE_ENABLED = os.environ.get("QCP_DECISION_CHANGE", "0") == "1"
PREQC_F2_SINCE = _utc_naive(os.environ.get("QCP_PREQC_F2_SINCE", ""))

# 📧 მეილი — SMTP (IT-ის საფოსტო სერვერი). ცარიელი → მეილი მხოლოდ ინახება („preview")
SMTP_HOST = os.environ.get("QCP_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("QCP_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("QCP_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("QCP_SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("QCP_SMTP_FROM", "NAPR QC <noreply@localhost>")
SMTP_STARTTLS = os.environ.get("QCP_SMTP_STARTTLS", "1") == "1"

MAX_UPLOAD_MB = 10
ALLOWED_UPLOAD_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}

TIMEZONE_LABEL = "Asia/Tbilisi"
