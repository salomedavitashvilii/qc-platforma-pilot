# -*- coding: utf-8 -*-
"""
ისტორიული RETURNED_TO_MANAGER ოქმები → AWAITING_FIELD (Manager Review Workflow, 2026-11-19). **data** migration,
schema არ იცვლება. ნაგულისხმევად **dry-run (მხოლოდ კითხვა)**; fail-closed.

    python -I scripts\\migrate_returned_to_manager.py                                  # dry-run: კატეგორიები + SHA
    python -I scripts\\migrate_returned_to_manager.py --apply --expect N --sha <SHA>     # 🔐 მხოლოდ თანხმობით
    python -I scripts\\migrate_returned_to_manager.py --rollback <TAG>                   # 🔐 უკან დაბრუნება

წესები (სალომე, 2026-11-19):
  • გადადის მხოლოდ „უსაფრთხო“ ოქმი; გამონაკლისი რჩება RETURNED_TO_MANAGER-ში და ID-ით ჩამოითვლება:
      mr_false (manager_required = false), no_manager / manager_bad (პასუხისმგებელი მენეჯერი არ არის / არააქტიური /
      როლის გარეშე), no_surveyor (ამზომველი ანგარიშით მიბმული არ არის), pending_request (ღია მოთხოვნა),
      history_mismatch (ახალი ოქმი, რომლის ბოლო მდგომარეობის ცვლილება ამ მდგომარეობაში არ მიიყვანა).
  • ისტორიული ოქმი და ძველი field_response — გამონაკლისი არ არის: ახალ ციკლში გადადის (field_response → NULL,
    როგორც QC-ის დაბრუნებისას), ძველი პასუხი / კომენტარი / ავტორი / თარიღი — მოვლენაში state_migrated (სრულად).
  • --apply: იგივე კლასიფიკაცია ხელახლა, ჩაკეტვით (FOR UPDATE); უსაფრთხოთა რაოდენობა = --expect და SHA
    (id:version:updated_at) = --sha, სხვაგვარად STOP (dry-run-ის შემდეგ რამე შეიცვალა). ერთი ტრანზაქცია:
    state → awaiting_field, manager_required → true, field_response → NULL, manager_visa_comment → NULL,
    version +1, updated_at; თითო ოქმზე
    მოვლენა state_migrated (data: tag + ყველა წინა მნიშვნელობა); ერთი audit_log. შეცდომა → ROLLBACK.
    შემდეგ — შემოწმება: შეცვლილ ოქმებზე სხვა ველი უცვლელია.
  • idempotent: WHERE state = 'returned_to_manager' — მეორე გაშვება 0-ს ცვლის.
  • --rollback TAG: ამ მიგრაციის ოქმები, რომლებიც მას შემდეგ არ შეცვლილა (version = მიგრაციის შემდეგი, state =
    awaiting_field) → წინა state / manager_required / field_response; მოვლენა state_migration_reverted; შეცვლილი —
    არა (ID-ით ჩამოითვლება).
კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL / QCP_PERF_DB_HOST); ტესტში — QCP_PERF_DB_URL=sqlite:///…
ეკრანზე მხოლოდ რაოდენობები და ID-ები.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
SQLITE = os.environ.get("QCP_PERF_DB_URL", "").startswith("sqlite:///")
STATE, TARGET = "returned_to_manager", "awaiting_field"
COLS = ("id", "is_legacy", "manager_required", "field_response", "field_comment", "field_responder_id",
        "field_responded_at", "field_manager_id", "protocol_creator_id", "version", "updated_at",
        "manager_visa_comment")
REASONS = {"mr_false": "manager_required = false", "no_manager": "პასუხისმგებელი საველე მენეჯერი არ ჰყავს",
           "manager_bad": "მენეჯერი არააქტიურია / როლი აღარ აქვს",
           "no_surveyor": "ამზომველი ანგარიშით არ არის მიბმული",
           "pending_request": "ღია მოთხოვნა (გადაწყვეტილების / სტატუსის შეცვლა / წაშლა)",
           "history_mismatch": "ისტორია შეუსაბამოა (ბოლო ცვლილება ამ მდგომარეობაში არ მიიყვანა)"}


def connect(write=False):
    if SQLITE:
        p = os.environ["QCP_PERF_DB_URL"][len("sqlite:///"):]
        return sqlite3.connect(p if write else f"file:{p}?mode=ro", uri=not write), "?"
    import perf_indexes as P
    conn = P._connect(read_only=not write, statement_ms=120000)
    conn.autocommit = False                     # 🔐 _connect(read_only=False) autocommit-ით ბრუნდება — აქ ერთი ტრანზაქცია
    return conn, "%s"


def _iso(v):
    return v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else v


def classify(cur, ph, lock=False):
    """[(row dict, [მიზეზები])] — ყველა RETURNED_TO_MANAGER ოქმი; მიზეზების გარეშე = უსაფრთხო."""
    cur.execute(f"SELECT {', '.join(COLS)} FROM qc_items WHERE state = {ph} ORDER BY id"
                + (" FOR UPDATE" if lock and not SQLITE else ""), [STATE])
    items = [dict(zip(COLS, r)) for r in cur.fetchall()]
    if not items:
        return []
    ids = [i["id"] for i in items]
    q = ",".join([ph] * len(ids))
    cur.execute("SELECT id, active FROM users")
    active = {r[0]: bool(r[1]) for r in cur.fetchall()}
    cur.execute("SELECT user_id FROM user_roles WHERE role = 'field_manager'")
    fm = {r[0] for r in cur.fetchall()}
    cur.execute(f"SELECT DISTINCT item_id FROM item_people WHERE kind = 'surveyor' AND user_id IS NOT NULL "
                f"AND item_id IN ({q})", ids)
    sv = {r[0] for r in cur.fetchall()}
    cur.execute(f"SELECT item_id, to_state FROM qc_events WHERE item_id IN ({q}) AND from_state IS NOT NULL "
                f"AND to_state IS NOT NULL AND from_state <> to_state ORDER BY item_id, id", ids)
    last = {}
    for iid, to in cur.fetchall():
        last[iid] = to
    pend = set()
    for t in ("decision_change_requests", "verdict_requests", "item_delete_requests"):
        try:
            cur.execute(f"SELECT DISTINCT item_id FROM {t} WHERE status = 'pending' AND item_id IN ({q})", ids)
            pend |= {r[0] for r in cur.fetchall()}
        except Exception:                        # ცხრილი არ არსებობს (მიგრაციამდე) — fail-closed: შეცდომა
            raise SystemExit(f"STOP: {t} ვერ შემოწმდა — არაფერი შეცვლილა.")
    out = []
    for i in items:
        r = []
        if not i["manager_required"]:
            r.append("mr_false")
        if i["field_manager_id"] is None:
            r.append("no_manager")
        elif not active.get(i["field_manager_id"]) or i["field_manager_id"] not in fm:
            r.append("manager_bad")
        if i["id"] not in sv and not i["protocol_creator_id"]:
            r.append("no_surveyor")
        if i["id"] in pend:
            r.append("pending_request")
        if not i["is_legacy"] and last.get(i["id"]) != STATE:
            r.append("history_mismatch")
        out.append((i, r))
    return out


def fingerprint(safe):
    return hashlib.sha256("\n".join(f"{i['id']}:{i['version']}:{_iso(i['updated_at'])}" for i in safe)
                          .encode()).hexdigest()


def report(res):
    safe = [i for i, r in res if not r]
    exc = [(i, r) for i, r in res if r]
    print(f"RETURNED_TO_MANAGER: {len(res)}   უსაფრთხო (გადავა): {len(safe)}   გამონაკლისი (რჩება): {len(exc)}")
    print(f"  მათ შორის ისტორიული (უსაფრთხო): {sum(1 for i in safe if i['is_legacy'])};  "
          f"ძველი field_response — ახალ ციკლში, მოვლენაში ინახება: {sum(1 for i in safe if i['field_response'])}")
    for code, label in REASONS.items():
        sel = [i["id"] for i, r in exc if code in r]
        if sel:
            print(f"  ⚠ {label}: {len(sel)}  (ID: {', '.join(map(str, sel[:30]))}{' …' if len(sel) > 30 else ''})")
    fp = fingerprint(safe)
    print(f"SHA-256 (უსაფრთხო: id:version:updated_at): {fp}")
    return safe, fp


def dry_run():
    conn, ph = connect()
    try:
        cur = conn.cursor()
        if not SQLITE:
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != "qcp_pilot":
                sys.exit("STOP: ბაზა არ არის qcp_pilot")
        safe, fp = report(classify(cur, ph))
        print(f"DRY-RUN — ბაზაში არაფერი შეცვლილა. ჩაწერა: --apply --expect {len(safe)} --sha {fp}")
        conn.rollback()
    finally:
        conn.close()


def apply(expect, sha):
    conn, ph = connect(write=True)
    try:
        cur = conn.cursor()
        if not SQLITE:
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != "qcp_pilot":
                raise SystemExit("STOP: ბაზა არ არის qcp_pilot")
            cur.execute("SET lock_timeout = '5s'")
        res = classify(cur, ph, lock=True)
        safe, fp = report(res)
        if len(safe) != expect or fp != sha:
            raise SystemExit("STOP: dry-run-ის შემდეგ მონაცემი შეიცვალა (რაოდენობა / SHA) — არაფერი შეცვლილა.")
        if not safe:
            raise SystemExit("STOP: გადასაყვანი ოქმი არ არის.")
        tag = fp[:16]
        now = dt.datetime.now()
        for i in safe:
            cur.execute(f"UPDATE qc_items SET state = {ph}, manager_required = {ph}, field_response = NULL, "
                        f"manager_visa_comment = NULL, version = version + 1, updated_at = {ph} "
                        f"WHERE id = {ph} AND state = {ph} AND version = {ph}",
                        [TARGET, True, now, i["id"], STATE, i["version"]])
            if cur.rowcount != 1:
                raise RuntimeError(f"ოქმი {i['id']} შეიცვალა ჩაწერისას — ROLLBACK")
            prev = {k: _iso(i[k]) for k in ("manager_required", "field_response", "field_comment",
                                            "field_responder_id", "field_responded_at", "manager_visa_comment",
                                            "version")}
            cur.execute(f"INSERT INTO qc_events (item_id, at, actor_id, actor_role, action, from_state, to_state, "
                        f"comment, data, approx) VALUES ({ph}, {ph}, NULL, {ph}, 'state_migrated', {ph}, {ph}, NULL, "
                        f"{ph if SQLITE else 'CAST(%s AS JSON)'}, {ph})",
                        [i["id"], now, "system", STATE, TARGET,
                         json.dumps({"migration": "returned_to_manager", "tag": tag, "prev": prev}), False])
        cur.execute(f"INSERT INTO audit_log (at, actor_id, action, entity, entity_id, detail) VALUES "
                    f"({ph}, NULL, 'state_migration', 'qc_item', NULL, {ph if SQLITE else 'CAST(%s AS JSON)'})",
                    [now, json.dumps({"migration": "returned_to_manager", "tag": tag, "count": len(safe),
                                      "sha256": fp, "ids": [i["id"] for i in safe]})])
        # შემოწმება COMMIT-მდე: სხვა ველები უცვლელია
        q = ",".join([ph] * len(safe))
        cur.execute(f"SELECT id, state, manager_required, field_response, field_comment, field_responder_id, "
                    f"field_manager_id, protocol_creator_id, version, manager_visa_comment FROM qc_items "
                    f"WHERE id IN ({q})", [i["id"] for i in safe])
        after = {r[0]: r for r in cur.fetchall()}
        for i in safe:
            a = after[i["id"]]
            if (a[1], bool(a[2]), a[3], a[4], a[5], a[6], a[7], a[8], a[9]) != (
                    TARGET, True, None, i["field_comment"], i["field_responder_id"], i["field_manager_id"],
                    i["protocol_creator_id"], i["version"] + 1, None):
                raise RuntimeError(f"შემოწმება ვერ გაიარა ოქმზე {i['id']} — ROLLBACK")
        conn.commit()
        print(f"შესრულდა: {len(safe)} ოქმი → {TARGET}. TAG (rollback-ისთვის): {tag}")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def rollback(tag):
    conn, ph = connect(write=True)
    try:
        cur = conn.cursor()
        if not SQLITE:
            cur.execute("SELECT current_database()")          # 🔐 2026-11-20: rollback-იც — მხოლოდ qcp_pilot
            if cur.fetchone()[0] != "qcp_pilot":
                raise SystemExit("STOP: ბაზა არ არის qcp_pilot")
            cur.execute("SET lock_timeout = '5s'")
        cur.execute(f"SELECT e.item_id, e.data FROM qc_events e WHERE e.action = 'state_migrated' ORDER BY e.id")
        mine = []
        for iid, d in cur.fetchall():
            d = json.loads(d) if isinstance(d, str) else (d or {})
            if d.get("tag") == tag:
                mine.append((iid, d["prev"]))
        if not mine:
            raise SystemExit("STOP: ამ TAG-ით მიგრაცია ვერ მოიძებნა.")
        done, skipped = [], []
        now = dt.datetime.now()
        for iid, prev in mine:
            cur.execute(f"UPDATE qc_items SET state = {ph}, manager_required = {ph}, field_response = {ph}, "
                        f"manager_visa_comment = {ph}, version = version + 1, updated_at = {ph} "
                        f"WHERE id = {ph} AND state = {ph} AND version = {ph}",
                        [STATE, bool(prev["manager_required"]), prev["field_response"],
                         prev.get("manager_visa_comment"), now, iid, TARGET, prev["version"] + 1])
            if cur.rowcount != 1:
                skipped.append(iid)                     # მიგრაციის შემდეგ შეიცვალა — არ ვეხებით
                continue
            cur.execute(f"INSERT INTO qc_events (item_id, at, actor_id, actor_role, action, from_state, to_state, "
                        f"comment, data, approx) VALUES ({ph}, {ph}, NULL, {ph}, 'state_migration_reverted', {ph}, "
                        f"{ph}, NULL, {ph if SQLITE else 'CAST(%s AS JSON)'}, {ph})",
                        [iid, now, "system", TARGET, STATE, json.dumps({"tag": tag}), False])
            done.append(iid)
        cur.execute(f"INSERT INTO audit_log (at, actor_id, action, entity, entity_id, detail) VALUES "
                    f"({ph}, NULL, 'state_migration_reverted', 'qc_item', NULL, {ph if SQLITE else 'CAST(%s AS JSON)'})",
                    [now, json.dumps({"tag": tag, "reverted": done, "skipped": skipped})])
        conn.commit()
        print(f"დაბრუნდა: {len(done)}; გამოტოვდა (მიგრაციის შემდეგ შეიცვალა): {len(skipped)} {skipped[:30]}")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="RETURNED_TO_MANAGER -> AWAITING_FIELD (dry-run by default)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect", type=int)
    ap.add_argument("--sha")
    ap.add_argument("--rollback", metavar="TAG")
    a = ap.parse_args()
    if a.rollback:
        rollback(a.rollback)
    elif a.apply:
        if a.expect is None or not a.sha:
            sys.exit("--apply-ს სჭირდება --expect და --sha (dry-run-იდან)")
        apply(a.expect, a.sha)
    else:
        dry_run()
