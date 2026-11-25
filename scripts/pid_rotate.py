# -*- coding: utf-8 -*-
"""T-045 — PID-ის საცავის გასაღების როტაცია (docs/api/pid-vault-v1.md §6.2). 🔐 მხოლოდ ადამიანის თანხმობით.

    python -I scripts\\pid_rotate.py --status                 # რამდენი რიგი რომელი key_id-ით (მნიშვნელობების გარეშე)
    python -I scripts\\pid_rotate.py --dry-run --kind enc     # რამდენი შეიცვლება — ბაზაში არაფერი იწერება
    python -I scripts\\pid_rotate.py --apply --kind enc|idx   # ჯგუფებად (500), თითო — ერთი ტრანზაქცია, საერთო საკეტით

enc — ძველი `enc_key_id`-ის რიგები ხელახლა იშიფრება მიმდინარე ENC გასაღებით (ახალი nonce, ახალი AAD).
idx — ძველი `idx_key_id`-ის რიგებს ანაბეჭდი ხელახლა ეთვლება (გაშიფვრით) და ხელახლა იშიფრება (AAD ანაბეჭდს შეიცავს).
ვერ გაიშიფრა (დაკარგული / არასწორი გასაღები) → რიგი უცვლელი რჩება და ითვლება `failed`-ში. გაგრძელებადია (შეწყვეტა უსაფრთხოა).
PID, ანაბეჭდი და გასაღები არასოდეს იბეჭდება."""
import argparse
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

BATCH = 500
TABLES = ("item_person_pids", "dist_pool_pids")


def _models(db):
    from sqlalchemy import inspect
    from app import models
    names = set(inspect(db.get_bind()).get_table_names())
    out = []
    if "item_person_pids" in names:
        out.append(models.ItemPersonPid)
    pool = getattr(models, "DistPoolPid", None)
    if pool is not None and "dist_pool_pids" in names:
        out.append(pool)
    if "users" in names and "pid_enc" in {c["name"] for c in inspect(db.get_bind()).get_columns("users")}:
        out.append(models.User)                                   # T-045 D — users-ის დაშიფრული ველები (AAD "users:<id>")
    return out


def _ctx(row):
    from app.services import pid_vault
    return pid_vault.user_context(row.id) if row.__tablename__ == "users" else None


def status(db) -> dict:
    """{table: {"idx": {key_id: n}, "enc": {key_id: n}}} — მხოლოდ რაოდენობები."""
    from sqlalchemy import func, select
    out = {}
    for m in _models(db):
        out[m.__tablename__] = {
            "idx": dict(db.execute(select(m.idx_key_id, func.count()).where(m.pid_enc.is_not(None))
                                   .group_by(m.idx_key_id)).all()),
            "enc": dict(db.execute(select(m.enc_key_id, func.count()).where(m.pid_enc.is_not(None))
                                   .group_by(m.enc_key_id)).all())}
    return out


def rotate(db, kind: str, apply: bool) -> dict:
    """→ {"pending", "rotated", "failed"}. apply=False — მხოლოდ თვლა."""
    from sqlalchemy import select
    from app.services import cad_guard, pid_vault
    if kind not in ("enc", "idx"):
        raise ValueError("kind must be enc or idx")
    keys = pid_vault.load_keys()                               # fail-closed: არასწორი გასაღები → VaultNotReady
    cur_id = keys["enc"][0] if kind == "enc" else keys["idx"][0]
    res = Counter(pending=0, rotated=0, failed=0)
    for m in _models(db):
        col = m.enc_key_id if kind == "enc" else m.idx_key_id
        pk = [c for c in m.__table__.primary_key.columns]
        res["pending"] += len(db.execute(select(*pk).where(col != cur_id, m.pid_enc.is_not(None))).all())
        if not apply:
            continue
        skip = set()
        while True:
            cad_guard.begin_locked(db, "pid_rotate")              # 🔐 გაცემა / დაბრუნება ამ დროს ჩანაწერს არ გადაადგილებს
            q = select(m).where(col != cur_id, m.pid_enc.is_not(None))
            rows = [r for r in db.scalars(q.limit(BATCH + len(skip))) if _key(r) not in skip][:BATCH]
            if not rows:
                db.rollback()
                break
            for r in rows:
                sealed = pid_vault.reseal({"pid_idx": r.pid_idx, "pid_enc": r.pid_enc, "enc_key_id": r.enc_key_id}, keys,
                                          _ctx(r))
                if sealed is None:
                    res["failed"] += 1
                    skip.add(_key(r))
                    continue
                for k, v in sealed.items():
                    setattr(r, k, v)
                res["rotated"] += 1
            db.commit()
    return dict(res)


def _key(row):
    return tuple(getattr(row, c.name) for c in row.__table__.primary_key.columns)


def main(argv=None):
    ap = argparse.ArgumentParser(description="T-045 PID vault key rotation (owner approval required)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--status", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    ap.add_argument("--kind", choices=("enc", "idx"))
    a = ap.parse_args(argv)
    from app.db import SessionLocal
    from app.services import pid_vault
    with SessionLocal() as db:
        if a.status:
            for t, v in status(db).items():
                print(f"{t}: idx {v['idx']} · enc {v['enc']}")
            print("vault:", pid_vault.status() or "ready")
            return 0
        if not a.kind:
            ap.error("--kind enc|idx is required")
        try:
            print(rotate(db, a.kind, apply=a.apply))
        except pid_vault.VaultNotReady as e:
            sys.exit(f"vault not ready: {e.args[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
