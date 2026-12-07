# -*- coding: utf-8 -*-
r"""
T-073 „შეტყობინებები“ — ღირებულება PostgreSQL-ზე, Production-ის ზომის **სინთეტიკურ** მონაცემზე (მხოლოდ ლოკალური qcp_test*).

    $env:QCP_BENCH_DATABASE_URL = "postgresql+psycopg://qcp_app@127.0.0.1:55433/qcp_test_<...>"
    python -I scripts\bench_t073_mail.py --items 56000 --out bench.json

🔐 ბაზას **თავიდან ქმნის** (drop_all / create_all) — მხოლოდ 127.0.0.1 / localhost და სახელი `qcp_test*`, სხვა → უარი.
მონაცემი გამოგონილია: სახელები „ბენჩი N“, ოქმები 8xxxxxxx, PID არ იქმნება.

ზომავს (ms, თითო 5-ჯერ; cold = პირველი, warm = მედიანა):
  • letters() — თითო როლის ტიპური მომხმარებელი (ამზომველი, საველე მენეჯერი, ოპერატორი, QC მენეჯერი, ადმინი, კოორდინატორი);
  • badge() ქეშის გარეშე;
  • fm_stats (ერთი მენეჯერი), qcm_stats, ensure_slots (ყველა ადრესატი, ერთი დრო).
"""
import argparse
import datetime as dt
import json
import os
import random
import statistics
import sys
import time
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def guard(url):
    p = urlsplit(url.replace("postgresql+psycopg://", "postgresql://"))
    if p.hostname not in ("127.0.0.1", "localhost") or not (p.path.lstrip("/") or "").startswith("qcp_test"):
        sys.exit("refused: only a local qcp_test* PostgreSQL database")
    return url


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", type=int, default=56000)
    ap.add_argument("--events-per-item", type=float, default=5.0)
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--seed", type=int, default=73)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    url = guard(os.environ.get("QCP_BENCH_DATABASE_URL", ""))
    os.environ["QCP_DATABASE_URL"] = url
    os.environ["QCP_MAIL"] = "1"
    os.environ.setdefault("QCP_SESSION_SECRET", "bench-only-" + "0" * 32)

    from sqlalchemy import func, insert, select, text

    from app import domain as D
    from app.db import Base, SessionLocal, engine
    from app import models as Mo
    from app.security import Ctx
    from app.services import item_revert, item_undo, mail as M  # noqa: F401  (hook-ები — როგორც სერვერზე)

    rnd = random.Random(a.seed)
    t0 = time.time()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    now = dt.datetime.now()
    with engine.begin() as c:
        uid = [0]

        def users(n, role, prefix):
            rows = []
            for _ in range(n):
                uid[0] += 1
                rows.append({"id": uid[0], "full_name": f"{prefix} {uid[0]}", "name_key": f"bench{uid[0]}",
                             "email": f"bench{uid[0]}@example.com", "active": True, "is_demo": True, "source": "bench"})
            c.execute(insert(Mo.User), rows)
            c.execute(insert(Mo.UserRole), [{"user_id": r["id"], "role": role} for r in rows])
            return [r["id"] for r in rows]
        ops = users(60, D.QC_OPERATOR, "ბენჩი ოპერატორი")
        qcms = users(8, D.QC_MANAGER, "ბენჩი QC მენეჯერი")
        admins = users(2, D.ADMIN, "ბენჩი ადმინი")
        coords = users(2, D.COORDINATOR, "ბენჩი კოორდინატორი")
        fms = users(60, D.FIELD_MANAGER, "ბენჩი მენეჯერი")
        svs = users(1200, D.SURVEYOR, "ბენჩი ამზომველი")
        teams = []
        for k, fm in enumerate(fms):
            teams.append({"id": k + 1, "name": f"ბენჩი გუნდი {k + 1:02d}", "kind": "field", "manager_id": fm,
                          "active": True})
        c.execute(insert(Mo.Team), teams)
        team_of = {s: (i % len(fms)) for i, s in enumerate(svs)}
        c.execute(insert(Mo.TeamMember), [{"team_id": t + 1, "user_id": s, "source": "bench"} for s, t in team_of.items()])
        states = ([D.CLOSED] * 55 + [D.AWAITING_FIELD] * 15 + [D.PENDING] * 12 + [D.AWAITING_QC] * 8
                  + [D.AWAITING_MANAGER] * 6 + [D.AWAITING_QCM] * 4)
        items, people, events = [], [], []
        eid = 0
        for i in range(1, a.items + 1):
            sv = rnd.choice(svs)
            fm = fms[team_of[sv]]
            st = rnd.choice(states)
            created = now - dt.timedelta(days=rnd.random() * a.days)
            kind = D.SPORADIC if rnd.random() < 0.2 else D.SYSTEMATIC
            sent = None if st == D.PENDING else created + dt.timedelta(hours=2)
            items.append({"id": i, "protocol_number": str(80_000_000 + i), "cadcode": f"888.{i % 90:02d}.{i:06d}",
                          "kind": kind, "state": st, "operator_id": rnd.choice(ops), "field_manager_id": fm,
                          "protocol_creator_id": sv, "first_sent_at": sent, "sent_at": sent,
                          "manager_required": st == D.AWAITING_MANAGER and rnd.random() < 0.5,
                          "created_at": created, "updated_at": created, "version": 1})
            people.append({"item_id": i, "kind": D.P_SURVEYOR, "user_id": sv, "position": 0, "is_primary": True,
                           "source": "auto"})
            people.append({"item_id": i, "kind": D.P_MANAGER, "user_id": fm, "position": 0, "is_primary": True,
                           "source": "auto"})
            n_ev = max(1, int(rnd.gauss(a.events_per_item, 1.5)))
            at = created
            for k in range(n_ev):
                eid += 1
                at = at + dt.timedelta(hours=rnd.randint(1, 60))
                act, role, actor, to = rnd.choice((
                    ("sent", D.QC_OPERATOR, None, D.AWAITING_FIELD), ("field_responded", D.SURVEYOR, sv, D.AWAITING_QC),
                    ("manager_rejected", D.FIELD_MANAGER, fm, D.AWAITING_FIELD), ("comment", D.SURVEYOR, sv, st),
                    ("qc_returned", D.QC_OPERATOR, None, D.AWAITING_FIELD), ("review_saved", D.QC_OPERATOR, None, st),
                    ("manager_approved", D.FIELD_MANAGER, fm, D.AWAITING_QC)))
                events.append({"id": eid, "item_id": i, "at": min(at, now), "actor_id": actor or items[-1]["operator_id"],
                               "actor_role": role, "action": act, "to_state": to, "comment": "ბენჩი"})
            if len(items) >= 5000:
                c.execute(insert(Mo.QcItem), items)
                c.execute(insert(Mo.ItemPerson), people)
                c.execute(insert(Mo.QcEvent), events)
                items, people, events = [], [], []
        if items:
            c.execute(insert(Mo.QcItem), items)
            c.execute(insert(Mo.ItemPerson), people)
            c.execute(insert(Mo.QcEvent), events)
        c.execute(insert(Mo.FeedbackNote), [{"author_id": rnd.choice(svs), "author_role": D.SURVEYOR, "section": "qc",
                                            "kind": "idea", "text": "ბენჩი", "created_at": now - dt.timedelta(days=k % 40)}
                                           for k in range(300)])
        c.execute(insert(Mo.DistPoolUpload), [{"upload_key": f"bench-{k}", "idempotency_key": f"b{k}", "item_count": 25,
                                              "created_at": now - dt.timedelta(days=k % 40)} for k in range(120)])
        for t in ("qc_items", "qc_events", "item_people", "users", "user_roles", "team_members"):
            c.execute(text(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), (SELECT max(id) FROM {t}))")
                      if t not in ("user_roles",) else text("SELECT 1"))
    with engine.connect() as c:
        c.execute(text("ANALYZE"))
        c.commit()
    gen_s = time.time() - t0

    def timed(fn, n=5):
        out = []
        for _ in range(n):
            t = time.perf_counter()
            r = fn()
            out.append((time.perf_counter() - t) * 1000)
        return {"cold_ms": round(out[0], 1), "warm_ms": round(statistics.median(out[1:]), 1)}, r

    db = SessionLocal()
    res = {"items": a.items, "events": db.scalar(select(func.count()).select_from(Mo.QcEvent)),
           "events_30d": db.scalar(select(func.count()).select_from(Mo.QcEvent)
                                   .where(Mo.QcEvent.at >= now - dt.timedelta(days=30))),
           "generate_s": round(gen_s, 1), "pg": db.scalar(text("SHOW server_version")), "letters": {}, "badge": {}}

    def busiest(col, ids):
        return db.scalar(select(col).where(col.in_(ids)).group_by(col).order_by(func.count().desc()).limit(1))
    sample = {D.SURVEYOR: busiest(Mo.QcItem.protocol_creator_id, svs), D.FIELD_MANAGER: busiest(Mo.QcItem.field_manager_id, fms),
              D.QC_OPERATOR: busiest(Mo.QcItem.operator_id, ops), D.QC_MANAGER: qcms[0], D.ADMIN: admins[0],
              D.COORDINATOR: coords[0]}
    for role, u in sample.items():
        ctx = Ctx(db.get(Mo.User, u), role)
        t, ls = timed(lambda: M.letters(db, ctx))
        res["letters"][role] = {**t, "letters": len(ls)}
        M.invalidate()
        tb, _ = timed(lambda: (M.invalidate(), M.badge(db, ctx))[1])
        res["badge"][role] = tb
        db.rollback()
    res["fm_stats"], _ = timed(lambda: M.fm_stats(db, db.get(Mo.User, sample[D.FIELD_MANAGER])))
    res["qcm_stats"], _ = timed(lambda: M.qcm_stats(db))
    M.reset_cache()
    t = time.perf_counter()
    made = M.ensure_slots(db, dt.datetime(2026, 12, 7, 9, 1, tzinfo=M.TBILISI))
    res["ensure_slots"] = {"ms": round((time.perf_counter() - t) * 1000, 1), "letters_made": made}
    t = time.perf_counter()
    res["ensure_slots_again"] = {"ms": round((time.perf_counter() - t) * 1000 + 0, 1),
                                 "letters_made": M.ensure_slots(db, dt.datetime(2026, 12, 7, 9, 2, tzinfo=M.TBILISI))}
    db.close()
    s = json.dumps(res, ensure_ascii=False, indent=1)
    print(s)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(s)


if __name__ == "__main__":
    main()
