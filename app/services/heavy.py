# -*- coding: utf-8 -*-
"""
მძიმე სტატისტიკის მოთხოვნების დაცვა (2026-11-18, Production-ის გათიშვა: `QueuePool limit of size 3 overflow 2 reached`).

მიზეზი: /api/stats და /api/stats/operators (სტატისტიკის გვერდი ორივეს ერთად უშვებს) PostgreSQL-ზე ათეულობით წამი
გრძელდებოდა და კავშირს მთელი ამ დროის განმავლობაში იკავებდა; pool = 5 კავშირი → რამდენიმე მომხმარებლით ყველა კავშირი
დაკავდა, დანარჩენი გვერდები 30 წამს ელოდა და 500-ით მთავრდებოდა.

`heavy(db)`:
  • ერთ პროცესში ერთდროულად მაქსიმუმ QCP_STATS_CONCURRENCY (ნაგულისხმევად 2) მძიმე მოთხოვნა — დანარჩენი ელოდება
    `stats_slot`-ში (async, event loop-ზე: threadpool-ის worker-ს და DB კავშირს არ იკავებს — QA 2026-11-18);
  • ლოდინი > QCP_STATS_WAIT_S (45 წმ) → 503 „სტატისტიკა დატვირთულია“ + Retry-After, საიტი კი მუშაობს;
  • pool timeout (კავშირი ვერ მივიღეთ) → 503 + Retry-After;
  • PostgreSQL: SET LOCAL statement_timeout = QCP_STATS_STATEMENT_MS (120 000 მწმ) — მხოლოდ ამ ტრანზაქციაზე;
    გადაჭარბება (SQLSTATE 57014) → 503 + Retry-After და კავშირი თავისუფლდება; სხვა შეცდომა არ იმალება;
  • ბოლოს rollback — კავშირი მაშინვე ბრუნდება (მოთხოვნა მხოლოდ კითხულობს).
სტატისტიკის შედეგი, უფლებები და ფილტრები არ იცვლება.
"""
import asyncio
import contextlib
import os
import threading
import time

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout

CONCURRENCY = max(1, int(os.environ.get("QCP_STATS_CONCURRENCY", "2")))
WAIT_S = float(os.environ.get("QCP_STATS_WAIT_S", "45"))
STATEMENT_MS = max(1000, int(os.environ.get("QCP_STATS_STATEMENT_MS", "120000")))
RETRY_AFTER_S = 15
POLL_S = 0.05
BUSY = "სტატისტიკა ახლა დატვირთულია — სცადეთ ცოტა ხანში."
QUERY_CANCELED = "57014"            # PostgreSQL SQLSTATE: statement_timeout / pg_cancel_backend
_slots = threading.BoundedSemaphore(CONCURRENCY)


def _busy():
    return HTTPException(503, BUSY, headers={"Retry-After": str(RETRY_AFTER_S)})


def _canceled(e) -> bool:
    """მოთხოვნის გაუქმება (statement_timeout): SQLSTATE 57014 — ენისგან დამოუკიდებლად; ტექსტი — მხოლოდ სარეზერვოდ."""
    orig = getattr(e, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return code == QUERY_CANCELED or "statement timeout" in str(orig if orig is not None else e).lower()


async def stats_slot():
    """FastAPI-ის route-level dependency (`dependencies=[Depends(stats_slot)]` — სხვა dependency-ებზე და DB-ზე ადრე).
    ლოდინი event loop-ზეა (`await asyncio.sleep`) — საერთო threadpool-ის worker-ი და DB კავშირი არ იკავებს;
    > WAIT_S → 503 + Retry-After. slot თავისუფლდება პასუხის შემდეგ, შეცდომის შემთხვევაშიც."""
    deadline = time.monotonic() + WAIT_S
    while not _slots.acquire(blocking=False):
        if time.monotonic() >= deadline:
            raise _busy()
        await asyncio.sleep(POLL_S)
    try:
        yield
    finally:
        _slots.release()


@contextlib.contextmanager
def heavy(db):
    """მძიმე მოთხოვნის ტრანზაქცია: PostgreSQL-ზე SET LOCAL statement_timeout; pool timeout (კავშირი ვერ მივიღეთ) და
    მოთხოვნის გაუქმება → 503 + Retry-After; ნებისმიერი სხვა შეცდომა — უცვლელად ზემოთ; ბოლოს rollback (კავშირი ბრუნდება)."""
    try:
        db.rollback()
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text(f"SET LOCAL statement_timeout = {STATEMENT_MS}"))
        yield
    except PoolTimeout:
        raise _busy() from None
    except DBAPIError as e:
        if _canceled(e):
            raise _busy() from None
        raise
    finally:
        db.rollback()                               # კავშირი მაშინვე თავისუფლდება
