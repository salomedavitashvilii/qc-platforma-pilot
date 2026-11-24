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
  • ერთდროული მოთხოვნები (Codex NO-GO, 2026-11-20): rank-ის წაკითხვა + ახალი ბლოკების დამატება — ერთ ტრანზაქციაში,
    PostgreSQL-ზე ოპერატორის advisory lock-ით (_assign); ბაზის unique (operator_id, block_key) და (operator_id, rank) —
    ერთ rank-ს ორი ბლოკი ვერ მიიღებს. ჩაწერა — ცალკე მოკლე ტრანზაქციით (მოთხოვნის ტრანზაქციას არ ეხება).
  • „მომხმარებლის ხედი“ (ადმინი) — არაფერი იწერება; ახალ ბლოკებს დროებითი rank იმავე წესით.
  • ცხრილი მხოლოდ migration-ით იქმნება (scripts/migrate_operator_block_order.py). მის გარეშე, ან ჩაწერის შეცდომისას —
    რიგი იგივეა, რაც დღემდე (ზომით ↓ ყოველ ჯერზე); გვერდი არ ვარდება.
"""
import logging
import threading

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
    if inspect(db.connection()).has_table(TABLES[0]):          # მოთხოვნის კავშირით — ახალი checkout-ის გარეშე
        _PRESENT.add(key)
        return True
    return False


# ⚡ 2026-11-24 (QueuePool 3 + 2 ამოწურვა): ახალი ბლოკის rank იწერება საკუთარ ტრანზაქციაში, მაგრამ **ცალკე, პატარა
#    pool-ით** (1 კავშირი, ლოდინი ≤ AUX_TIMEOUT წმ). ადრე — იმავე pool-იდან მეორე კავშირი, სანამ მოთხოვნას პირველი
#    ეკავა: რამდენიმე ოპერატორის ერთდროული პირველი გახსნა pool-ს ჩიხში აგდებდა (ყველა 30 წმ ელოდა). ლოდინის
#    ამოწურვისას — ჩაწერა გამოტოვდება, რიგი დროებითია (იგივე წესით) და შემდეგ მოთხოვნაზე ჩაიწერება. საერთო სესიაში
#    commit არ ხდება; advisory lock, unique და rank-ის წესი — უცვლელი.
AUX_TIMEOUT = 3
_AUX = {}
_AUX_LOCK = threading.Lock()       # Codex QA (2026-11-24): ერთდროული პირველი გამოძახება — ერთი engine (არა N)


def _aux_engine(bind):
    """დამხმარე engine — ერთი თითო ბაზაზე და worker-პროცესზე: pool 1 კავშირი, overflow 0, ლოდინი ≤ AUX_TIMEOUT."""
    key = bind.url.render_as_string(hide_password=False)
    eng = _AUX.get(key)
    if eng is not None:
        return eng
    with _AUX_LOCK:
        eng = _AUX.get(key)                      # ორმაგი შემოწმება lock-ის ქვეშ
        if eng is None:
            from sqlalchemy import create_engine
            args = {"pool_size": 1, "max_overflow": 0, "pool_timeout": AUX_TIMEOUT, "pool_pre_ping": True}
            if bind.dialect.name == "sqlite":
                args["connect_args"] = {"check_same_thread": False, "timeout": 30}
            else:
                args["connect_args"] = {"application_name": "qcp-pilot-block-order"}
            eng = _AUX[key] = create_engine(bind.url, **args)
    return eng


LOCK_NS = 7302                       # pg_advisory_xact_lock(LOCK_NS, operator_id) — ოპერატორის rank-ების სერიალიზაცია
ATTEMPTS = 3


def _new_order(sizes, blocks):
    return sorted(blocks, key=lambda b: (-sizes.get(b, 0), cad_key(b)))


def _read(db, operator_id):
    return dict(db.execute(select(OBO.block_key, OBO.rank).where(OBO.operator_id == operator_id)).all())


def _assign(db, operator_id, sizes, blocks):
    """ახალი ბლოკების rank — **ერთ ტრანზაქციაში**: PostgreSQL-ზე ჯერ ოპერატორის advisory lock (ერთი ოპერატორის
    პარალელური მოთხოვნები რიგში დგება, სხვა ოპერატორები — არა), მერე lock-ის ქვეშ ხელახლა იკითხება არსებული rank-ები,
    ემატება max + 1…; commit lock-ს ხსნის. ბაზის unique (operator_id, rank) და (operator_id, block_key) — ორი ბლოკი
    ერთ rank-ს ვერ მიიღებს არც lock-ის გარეშე (SQLite): კონფლიქტი → DO NOTHING, გამოტოვებული ბლოკი — შემდეგ ცდაზე."""
    from sqlalchemy import text
    bind = db.get_bind()
    pg = bind.dialect.name == "postgresql"
    if pg:
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    with Session(bind=_aux_engine(bind)) as s:
        with s.begin():
            if pg:
                s.execute(text("SELECT pg_advisory_xact_lock(:ns, :op)"), {"ns": LOCK_NS, "op": int(operator_id)})
            known = _read(s, operator_id)
            new = _new_order(sizes, [b for b in blocks if b not in known])
            if new:
                start = max(known.values(), default=0) + 1
                rows = [{"operator_id": operator_id, "block_key": b, "rank": start + n,
                         "initial_count": int(sizes.get(b, 0))} for n, b in enumerate(new)]
                s.execute(insert(OBO).values(rows).on_conflict_do_nothing())


def ranks(db, operator_id, sizes, write=True) -> dict:
    """{ბლოკი: rank} ოპერატორის ყველა ბლოკისთვის, სადაც ახლა გასავლელი აქვს. sizes — {ბლოკი: გასავლელი რაოდენობა}.
    ახალ ბლოკებს rank ენიჭება (და write=True-ზე ინახება — _assign) არსებულების შემდეგ."""
    blocks = [b for b, n in sizes.items() if n]
    known = {}
    try:
        if present(db):
            known = _read(db, operator_id)
    except Exception:                                   # ცხრილის წაკითხვა ვერ მოხერხდა — დღევანდელი რიგი
        log.exception("operator_block_order read failed")
        known = {}
    if all(b in known for b in blocks):
        return known
    if write:
        try:
            if present(db):
                for _ in range(ATTEMPTS):
                    _assign(db, operator_id, sizes, blocks)
                    known = _read(db, operator_id)
                    if all(b in known for b in blocks):
                        return known
        except Exception as e:                          # მაგ. ბაზა მხოლოდ კითხვაზეა / დამხმარე კავშირი დაკავებულია —
            if type(e).__name__ == "TimeoutError":      # რიგი დროებითია, გვერდი არ ვარდება
                log.warning("operator_block_order: დამხმარე კავშირი დაკავებულია — rank შემდეგ მოთხოვნაზე")
            else:
                log.exception("operator_block_order write failed")
    # ჩაწერის გარეშე (მომხმარებლის ხედი / ცხრილი არ არის / შეცდომა) — დროებითი rank-ები იმავე წესით, არსებულების შემდეგ
    new = _new_order(sizes, [b for b in blocks if b not in known])
    start = max(known.values(), default=0) + 1
    return {**known, **{b: start + n for n, b in enumerate(new)}}
