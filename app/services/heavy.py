# -*- coding: utf-8 -*-
"""
მძიმე სტატისტიკის მოთხოვნების დაცვა (2026-11-18, Production-ის გათიშვა: `QueuePool limit of size 3 overflow 2 reached`).

მიზეზი: /api/stats და /api/stats/operators (სტატისტიკის გვერდი ორივეს ერთად უშვებს) PostgreSQL-ზე ათეულობით წამი
გრძელდებოდა და კავშირს მთელი ამ დროის განმავლობაში იკავებდა; pool = 5 კავშირი → რამდენიმე მომხმარებლით ყველა კავშირი
დაკავდა, დანარჩენი გვერდები 30 წამს ელოდა და 500-ით მთავრდებოდა.

`heavy(db)`:
  • ერთ პროცესში ერთდროულად მაქსიმუმ QCP_STATS_CONCURRENCY (ნაგულისხმევად 2) მძიმე მოთხოვნა — დანარჩენი ელოდება;
  • ლოდინისას მოთხოვნის კავშირი pool-ს უბრუნდება (rollback) — სხვა გვერდები არ ჩერდება;
  • ლოდინი > QCP_STATS_WAIT_S (45 წმ) → 503 „სტატისტიკა დატვირთულია“, საიტი კი მუშაობს;
  • PostgreSQL: SET LOCAL statement_timeout = QCP_STATS_STATEMENT_MS (120 000 მწმ) — მხოლოდ ამ ტრანზაქციაზე;
    გადაჭარბება → 503 და კავშირი თავისუფლდება;
  • ბოლოს rollback — კავშირი მაშინვე ბრუნდება (მოთხოვნა მხოლოდ კითხულობს).
სტატისტიკის შედეგი, უფლებები და ფილტრები არ იცვლება.
"""
import contextlib
import os
import threading

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

CONCURRENCY = max(1, int(os.environ.get("QCP_STATS_CONCURRENCY", "2")))
WAIT_S = float(os.environ.get("QCP_STATS_WAIT_S", "45"))
STATEMENT_MS = max(1000, int(os.environ.get("QCP_STATS_STATEMENT_MS", "120000")))
BUSY = "სტატისტიკა ახლა დატვირთულია — სცადეთ ცოტა ხანში."
_slots = threading.BoundedSemaphore(CONCURRENCY)


def _timed_out(e) -> bool:
    return "statement timeout" in str(getattr(e, "orig", e)).lower()


@contextlib.contextmanager
def heavy(db):
    db.rollback()                                   # ლოდინისას კავშირი pool-ს უბრუნდება
    if not _slots.acquire(timeout=WAIT_S):
        raise HTTPException(503, BUSY)
    try:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text(f"SET LOCAL statement_timeout = {STATEMENT_MS}"))
        try:
            yield
        except DBAPIError as e:
            if _timed_out(e):
                raise HTTPException(503, BUSY) from None
            raise
    finally:
        try:
            db.rollback()                           # კავშირი მაშინვე თავისუფლდება
        finally:
            _slots.release()
