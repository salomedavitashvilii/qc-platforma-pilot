# -*- coding: utf-8 -*-
"""ბაზასთან კავშირი (SQLAlchemy 2). SQLite — პროტოტიპი; PostgreSQL — საწარმოო."""
import os

from fastapi import Request
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_EXPECT, DATABASE_URL

_is_sqlite = DATABASE_URL.startswith("sqlite")

if _is_sqlite:
    _engine_args = {"connect_args": {"check_same_thread": False, "timeout": 30}}
else:
    # PostgreSQL სერვერი სხვა პროექტებთან საერთოა (Render) — კავშირები მცირე და შემოწმებული
    _engine_args = {"pool_size": int(os.environ.get("QCP_DB_POOL_SIZE", "3")),
                    "max_overflow": int(os.environ.get("QCP_DB_MAX_OVERFLOW", "2")),
                    "pool_pre_ping": True, "pool_recycle": 300,
                    "connect_args": {"application_name": "qcp-pilot"}}

engine = create_engine(DATABASE_URL, future=True, **_engine_args)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _rec):
        # WAL — რამდენიმე მომხმარებელი ერთდროულად კითხულობს, ჩაწერისას არ იბლოკება
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


class Base(DeclarativeBase):
    pass


def verify_database() -> None:
    """🔐 PostgreSQL: ცხრილების შექმნამდე — მხოლოდ QCP_DATABASE_EXPECT ბაზაში და არა superuser-ით.

    საერთო სერვერზე სხვა პროექტების ბაზებია (preqc, hotel_pp); შეცდომით მითითებული მისამართი
    `create_all`-ს მათ ბაზაში გაუშვებდა. გაურკვევლობისას სერვერი არ ირთვება."""
    if _is_sqlite:
        return
    if not DATABASE_EXPECT:
        raise RuntimeError("PostgreSQL: QCP_DATABASE_EXPECT is required (expected database name)")
    with engine.connect() as conn:
        name, superuser = conn.execute(text(
            "SELECT current_database(), (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)")).one()
    if name != DATABASE_EXPECT:
        raise RuntimeError("PostgreSQL: connected database does not match QCP_DATABASE_EXPECT")
    if superuser:
        raise RuntimeError("PostgreSQL: the application must not connect as a superuser")


def get_db(request: Request):
    """მოთხოვნის ერთი სესია. 2026-11-24: მარშრუტებში — Depends(get_db, scope="function"): სესია (და კავშირი)
    endpoint-ის დასრულებისთანავე იხურება და pool-ს უბრუნდება — არა კლიენტისთვის პასუხის გაგზავნის შემდეგ
    (FastAPI-ის ნაგულისხმევი request scope ნელ კავშირზე კავშირს წამობით იკავებდა). შაბლონი endpoint-შივე იხატება
    (TemplateResponse), Excel — წინასწარ BytesIO-ში, ფაილი — დისკიდან. request.state.db — იმავე სესიით კითხულობს მენიუს მრიცხველები (templating.nav_counts),
    რომ გვერდი მეორე კავშირს არ იკავებდეს (2026-11-18, pool-ის ამოწურვა)."""
    db = SessionLocal()
    request.state.db = db
    try:
        yield db
    finally:
        request.state.db = None
        db.close()
