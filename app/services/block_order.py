# -*- coding: utf-8 -*-
"""
QC ოპერატორის „გასავლელის“ ბლოკების **გაყინული რიგი** (2026-11-20, სალომე).

  • თითო ოპერატორს — საკუთარი რიგი: ცხრილი `operator_block_order` (operator_id, block_key) → rank.
  • ბლოკი რიგში ერთხელ შედის — პირველად, როცა ოპერატორს მასში გასავლელი ოქმი გამოუჩნდება. შემდეგ rank აღარ იცვლება:
    ოქმების გავლა, გვერდის განახლება, ხელახალი შესვლა, restart / deploy რიგს ვერ ცვლის. ჩანაწერი არ იშლება — ბლოკი,
    რომელიც დროებით დაცარიელდა და მერე ისევ შეივსო, ძველ ადგილს ინარჩუნებს.
  • ახალი ბლოკები (ახალი განაწილება / გადანაწილება) ემატება **ბოლოში**, არსებულების შემდეგ; ერთდროულად გამოჩენილ
    ახლებს შორის — გასავლელი ოქმების რაოდენობით ↓, თანაბარზე ბლოკის კოდით ↑ (სეგმენტები რიცხვით). პირველ ჩართვაზე
    ყველა არსებული ბლოკი ასე ლაგდება — ანუ ზუსტად ისე, როგორც ოპერატორი ახლა ხედავს (b934016).
  • ერთდროული მოთხოვნები: INSERT … ON CONFLICT DO NOTHING (unique operator_id + block_key), მერე ხელახლა იკითხება —
    ყველა ერთსა და იმავე rank-ს ხედავს. ჩაწერა — ცალკე მოკლე ტრანზაქციით (მოთხოვნის ტრანზაქციას არ ეხება).
  • „მომხმარებლის ხედი“ (ადმინი) — არაფერი იწერება; ახალ ბლოკებს დროებითი rank იმავე წესით.
  • ცხრილი მხოლოდ migration-ით იქმნება (scripts/migrate_operator_block_order.py). მის გარეშე, ან ჩაწერის შეცდომისას —
    რიგი იგივეა, რაც დღემდე (ზომით ↓ ყოველ ჯერზე); გვერდი არ ვარდება.
"""
import logging

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from ..models import OperatorBlockOrder as OBO
from .sporadic import cad_key

TABLES = ("operator_block_order",)
log = logging.getLogger(__name__)
_PRESENT = set()


def present(db) -> bool:
    """ცხრილი არსებობს? დადებითი პასუხი ინახება; უარყოფითი — ყოველ ჯერზე მოწმდება (migration-ის შემდეგ restart არ სჭირდება)."""
    bind = db.get_bind()
    key = str(bind.url)
    if key in _PRESENT:
        return True
    if inspect(bind).has_table(TABLES[0]):
        _PRESENT.add(key)
        return True
    return False


def _new_order(sizes, blocks):
    return sorted(blocks, key=lambda b: (-sizes.get(b, 0), cad_key(b)))


def _insert(db, operator_id, add, sizes):
    bind = db.get_bind()
    if bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    rows = [{"operator_id": operator_id, "block_key": b, "rank": r, "initial_count": int(sizes.get(b, 0))}
            for b, r in add.items()]
    stmt = insert(OBO).values(rows).on_conflict_do_nothing(index_elements=["operator_id", "block_key"])
    with Session(bind=bind) as s:
        s.execute(stmt)
        s.commit()


def _read(db, operator_id):
    return dict(db.execute(select(OBO.block_key, OBO.rank).where(OBO.operator_id == operator_id)).all())


def ranks(db, operator_id, sizes, write=True) -> dict:
    """{ბლოკი: rank} ოპერატორის ყველა ბლოკისთვის, სადაც ახლა გასავლელი აქვს. sizes — {ბლოკი: გასავლელი რაოდენობა}.
    ახალ ბლოკებს rank ენიჭება (და write=True-ზე ინახება) არსებულების შემდეგ."""
    blocks = [b for b, n in sizes.items() if n]
    known = {}
    try:
        if present(db):
            known = _read(db, operator_id)
    except Exception:                                   # ცხრილის წაკითხვა ვერ მოხერხდა — დღევანდელი რიგი
        log.exception("operator_block_order read failed")
        known = {}
    new = _new_order(sizes, [b for b in blocks if b not in known])
    if not new:
        return known
    start = max(known.values(), default=0) + 1
    add = {b: start + n for n, b in enumerate(new)}
    if write:
        try:
            if present(db):
                _insert(db, operator_id, add, sizes)
                return _read(db, operator_id)
        except Exception:                               # მაგ. ბაზა მხოლოდ კითხვაზეა — რიგი დროებითია, გვერდი არ ვარდება
            log.exception("operator_block_order write failed")
    return {**known, **add}
