# -*- coding: utf-8 -*-
"""
T-063 §2: არსებული „არ დათანხმებულები“ (ახლა QC მენეჯერთან) → QC ოპერატორებზე, ახალი გზის წესით. **data** migration,
schema არ იცვლება; ოქმის ველები (state, verdict, operator_id, …) არ იცვლება — მხოლოდ მოვლენა + version.
ნაგულისხმევად **dry-run (მხოლოდ კითხვა)**; fail-closed.

    python -I scripts\\migrate_t063_disputes_to_operator.py                                 # dry-run: რაოდენობები + SHA
    python -I scripts\\migrate_t063_disputes_to_operator.py --apply --expect N --sha <SHA>  # 🔐 მხოლოდ ავტორიზაციით
    python -I scripts\\migrate_t063_disputes_to_operator.py --rollback <TAG>                # 🔐 უკან დაბრუნება

წესი (services/dispute_operator — იგივე, რაც ახალ „არ ვეთანხმები“-ზე):
  • AWAITING_QCM ოქმი გადადის ოპერატორთან, თუ: operator_id აქვს, ოპერატორი აქტიურია და QC ოპერატორის როლი აქვს
    (T-064: legacy ცალკე გამონაკლისი აღარ არის — „ყველა ოქმს ჰყავს ოპერატორი“);
  • რჩება QC მენეჯერთან (fallback, ცალკე რიცხვით): ოპერატორი არ ჰყავს / ოპერატორი არააქტიური ან როლის გარეშე / ოქმი QC მენეჯერმა
    უკვე დაუბრუნა ოპერატორს (qcm_returned_to_operator, აქტიური) / ოპერატორმა ამ დავაზე უკვე გადაწყვიტა;
  • უკვე ოპერატორთანაა (dispute_to_operator, აქტიური) → გამოტოვება (idempotent: მეორე გაშვება 0-ს ცვლის).
--apply: იგივე კლასიფიკაცია ხელახლა, ჩაკეტვით (FOR UPDATE); გადასატანთა რაოდენობა = --expect და SHA (id:version) =
  --sha, სხვაგვარად STOP. ერთი ტრანზაქცია: თითო ოქმზე version +1 (WHERE version = წაკითხული) და მოვლენა
  `dispute_to_operator` (actor NULL, actor_role „system“, data: operator_id, source, tag); ერთი audit_log. შეცდომა → ROLLBACK.
ჩაკეტვის რიგი (Codex NO-GO c2b0685): --apply და --rollback ჯერ კეტავს qc_items-ს (FOR UPDATE), მერე კითხულობს
  qc_events-ს და მხოლოდ მერე წერს (version CAS) — პარალელური ოპერატორის გადაწყვეტილება ვერ „გაიპარება“.
--rollback TAG: ამ გაშვების ოქმები, რომლებიც ჯერ ისევ ოპერატორთანაა (გადაწყვეტილება / ხელახლა შესვლა არ ყოფილა) →
  მოვლენა `dispute_operator_reverted` (+ version +1) — ოქმი ისევ QC მენეჯრის „გადასაწყვეტშია“. ისტორია არ იშლება.
  ოპერატორმა უკვე გადაწყვიტა → გამოტოვება (რაოდენობა).
კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL / QCP_PERF_DB_HOST); ტესტში — QCP_PERF_DB_URL=sqlite:///…
🔐 ეკრანზე მხოლოდ რაოდენობები და SHA — PID, სახელი, ოქმის ID არ იბეჭდება.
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
STATE = "awaiting_qcm"
ROUTE_EV, STAND_EV, FIELD_RIGHT_EV = "dispute_to_operator", "operator_dispute_stand", "operator_dispute_field_right"
REVERT_EV = "dispute_operator_reverted"
END_EVS = (STAND_EV, FIELD_RIGHT_EV, REVERT_EV)
RETURN_EV, RESUBMIT_EV, RETURN_FIELD_EV = "qcm_returned_to_operator", "operator_resubmitted", "operator_returned_to_field"
SOURCE = "T-063-redistribute"
FALLBACK = ("no_operator", "operator_inactive", "already_fallback", "returned_fallback")
CATS = {"move": "გადადის ოპერატორთან",
        "already": "უკვე ოპერატორთანაა (გამოტოვება)",
        "already_fallback": "ოპერატორთან მონიშნული, მაგრამ ოპერატორი არააქტიური / არ ჰყავს — fallback (მარკერი რჩება)",
        "returned": "QC მენეჯერმა უკვე დაუბრუნა ოპერატორს — რჩება",
        "returned_fallback": "ძველი დაბრუნება, მაგრამ ოპერატორი არააქტიური / არ ჰყავს — fallback (მარკერი რჩება)",
        "decided": "ოპერატორმა ამ დავაზე უკვე გადაწყვიტა — რჩება QC მენეჯერთან",
        "no_operator": "ოპერატორი არ ჰყავს — რჩება QC მენეჯერთან",
        "operator_inactive": "ოპერატორი არააქტიურია / როლი არ აქვს — რჩება QC მენეჯერთან"}


def connect(write=False):
    if SQLITE:
        p = os.environ["QCP_PERF_DB_URL"][len("sqlite:///"):]
        return sqlite3.connect(p if write else f"file:{p}?mode=ro", uri=not write), "?"
    import perf_indexes as P
    conn = P._connect(read_only=not write, statement_ms=120000)
    conn.autocommit = False                     # 🔐 ერთი ტრანზაქცია
    return conn, "%s"


def _guard_db(cur, write):
    if SQLITE:
        return
    cur.execute("SELECT current_database()")
    if cur.fetchone()[0] != "qcp_pilot":
        raise SystemExit("STOP: ბაზა არ არის qcp_pilot")
    if write:
        cur.execute("SET lock_timeout = '5s'")


def _reentered(e):
    return e["to"] == STATE and (e["from"] or "") != STATE


def _active_after(evs, start_actions, end_check):
    """ბოლო start_actions მოვლენა, რომლის შემდეგ end_check(e) არცერთზე არ სრულდება → (მოვლენა) ან None."""
    last = None
    for n, e in enumerate(evs):
        if e["action"] in start_actions:
            last = n
    if last is None:
        return None
    if any(end_check(e) for e in evs[last + 1:]):
        return None
    return evs[last]


def classify(cur, ph, lock=False):
    """[(row dict, კატეგორია)] — ყველა AWAITING_QCM ოქმი."""
    cur.execute(f"SELECT id, is_legacy, operator_id, version FROM qc_items WHERE state = {ph} ORDER BY id"
                + (" FOR UPDATE" if lock and not SQLITE else ""), [STATE])
    items = [dict(zip(("id", "is_legacy", "operator_id", "version"), r)) for r in cur.fetchall()]
    if not items:
        return []
    cur.execute("SELECT id, active FROM users")
    active = {r[0]: bool(r[1]) for r in cur.fetchall()}
    cur.execute("SELECT user_id FROM user_roles WHERE role = 'qc_operator'")
    ops = {r[0] for r in cur.fetchall()}
    cur.execute(f"SELECT e.item_id, e.id, e.action, e.from_state, e.to_state FROM qc_events e "
                f"JOIN qc_items i ON i.id = e.item_id WHERE i.state = {ph} ORDER BY e.item_id, e.id", [STATE])
    evs = {}
    for iid, eid, action, frm, to in cur.fetchall():
        evs.setdefault(iid, []).append({"id": eid, "action": action, "from": frm, "to": to})
    out = []
    for i in items:
        ev = evs.get(i["id"], [])
        arrival = max((n for n, e in enumerate(ev) if _reentered(e)), default=-1)
        # Codex NO-GO (50f2fe0, P2): owner (operator_id) — აქტიური QC ოპერატორი? არა → ოქმი runtime-ში QC მენეჯრის
        # „გადასამოწმებელშია“ (waiting_operator_clause აქტიურ ოპერატორს ითხოვს) → fallback-ად ითვლება; მარკერი — ხელუხლებელი
        op_ok = i["operator_id"] is not None and active.get(i["operator_id"]) and i["operator_id"] in ops
        if _active_after(ev, (ROUTE_EV,), lambda e: e["action"] in END_EVS or _reentered(e)) is not None:
            cat = "already" if op_ok else "already_fallback"
        elif _active_after(ev, (RETURN_EV,), lambda e: e["action"] in (RESUBMIT_EV, RETURN_FIELD_EV)
                           or _reentered(e)) is not None:
            cat = "returned" if op_ok else "returned_fallback"
        elif any(e["action"] in (STAND_EV, FIELD_RIGHT_EV) for e in ev[arrival + 1:]):
            cat = "decided"
        elif i["operator_id"] is None:
            cat = "no_operator"
        elif not active.get(i["operator_id"]) or i["operator_id"] not in ops:
            cat = "operator_inactive"
        else:
            cat = "move"
        out.append((i, cat))
    return out


def fingerprint(move):
    return hashlib.sha256("\n".join(f"{i['id']}:{i['version']}" for i in move).encode()).hexdigest()


def report(res):
    move = [i for i, c in res if c == "move"]
    print(f"AWAITING_QCM (არ დათანხმებული): {len(res)}")
    for code, label in CATS.items():
        print(f"  {label}: {sum(1 for _i, c in res if c == code)}")
    fb = sum(1 for _i, c in res if c in FALLBACK)          # ოპერატორმა უკვე გადაწყვიტა („decided“) — fallback არ არის
    print(f"  fallback (ოპერატორის გარეშე / არააქტიური — მოსალოდნელია 0): {fb}")     # T-064 §5
    fp = fingerprint(move)
    print(f"SHA-256 (გადასატანი: id:version): {fp}")
    return move, fp


def dry_run():
    conn, ph = connect()
    try:
        cur = conn.cursor()
        _guard_db(cur, False)
        move, fp = report(classify(cur, ph))
        print(f"DRY-RUN — ბაზაში არაფერი შეცვლილა. ჩაწერა: --apply --expect {len(move)} --sha {fp}")
        conn.rollback()
    finally:
        conn.close()


def _json_ph(ph):
    return ph if SQLITE else "CAST(%s AS JSON)"


def apply(expect, sha):
    conn, ph = connect(write=True)
    try:
        cur = conn.cursor()
        _guard_db(cur, True)
        move, fp = report(classify(cur, ph, lock=True))
        if len(move) != expect or fp != sha:
            raise SystemExit("STOP: dry-run-ის შემდეგ მონაცემი შეიცვალა (რაოდენობა / SHA) — არაფერი შეცვლილა.")
        if not move:
            raise SystemExit("STOP: გადასატანი ოქმი არ არის.")
        tag = fp[:16]
        now = dt.datetime.now()
        for i in move:
            cur.execute(f"UPDATE qc_items SET version = version + 1 WHERE id = {ph} AND state = {ph} AND version = {ph}",
                        [i["id"], STATE, i["version"]])
            if cur.rowcount != 1:
                raise RuntimeError("ოქმი შეიცვალა ჩაწერისას — ROLLBACK")
            cur.execute(f"INSERT INTO qc_events (item_id, at, actor_id, actor_role, action, from_state, to_state, "
                        f"comment, data, approx) VALUES ({ph}, {ph}, NULL, {ph}, {ph}, {ph}, {ph}, NULL, "
                        f"{_json_ph(ph)}, {ph})",
                        [i["id"], now, "system", ROUTE_EV, STATE, STATE,
                         json.dumps({"operator_id": i["operator_id"], "source": SOURCE, "tag": tag}), False])
        cur.execute(f"INSERT INTO audit_log (at, actor_id, action, entity, entity_id, detail) VALUES "
                    f"({ph}, NULL, 'dispute_redistributed', 'qc_item', NULL, {_json_ph(ph)})",
                    [now, json.dumps({"migration": SOURCE, "tag": tag, "count": len(move), "sha256": fp,
                                      "ids": [i["id"] for i in move]})])
        # შემოწმება COMMIT-მდე: ყველა გადატანილი ახლა ოპერატორთანაა
        after = {i["id"]: c for i, c in classify(cur, ph)}
        if any(after.get(i["id"]) != "already" for i in move):
            raise RuntimeError("შემოწმება ვერ გაიარა — ROLLBACK")
        conn.commit()
        print(f"შესრულდა: {len(move)} ოქმი → QC ოპერატორთან. TAG (rollback-ისთვის): {tag}")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def rollback(tag):
    conn, ph = connect(write=True)
    try:
        cur = conn.cursor()
        _guard_db(cur, True)
        cur.execute(f"SELECT e.id, e.item_id, e.data FROM qc_events e WHERE e.action = {ph} ORDER BY e.id", [ROUTE_EV])
        mine = []
        for eid, iid, d in cur.fetchall():
            d = json.loads(d) if isinstance(d, str) else (d or {})
            if d.get("tag") == tag and d.get("source") == SOURCE:
                mine.append((eid, iid))
        if not mine:
            raise SystemExit("STOP: ამ TAG-ით გაშვება ვერ მოიძებნა.")
        done, skipped = [], 0
        now = dt.datetime.now()
        for eid, iid in mine:
            # 🔐 Codex NO-GO (c2b0685, P1): ჯერ ოქმის ჩაკეტვა (FOR UPDATE), მერე მიმდინარე მოვლენების წაკითხვა — ასე
            # პარალელურად დაკომიტებული ოპერატორის გადაწყვეტილება (workflow: UPDATE qc_items … version) აუცილებლად ჩანს
            # (READ COMMITTED: lock-ის შემდეგი SELECT ხედავს დაკომიტებულს); ჩაწერა — მხოლოდ ჩაკეტილ version-ზე (CAS).
            cur.execute(f"SELECT state, version FROM qc_items WHERE id = {ph}" + ("" if SQLITE else " FOR UPDATE"),
                        [iid])
            row = cur.fetchone()
            cur.execute(f"SELECT action, from_state, to_state FROM qc_events WHERE item_id = {ph} AND id > {ph}",
                        [iid, eid])
            later = [{"action": a, "from": f, "to": t} for a, f, t in cur.fetchall()]
            if row is None or row[0] != STATE or any(e["action"] in END_EVS or _reentered(e) for e in later):
                skipped += 1                             # ოპერატორმა უკვე გადაწყვიტა / ოქმი შეიცვალა — არ ვეხებით
                continue
            cur.execute(f"UPDATE qc_items SET version = version + 1 WHERE id = {ph} AND state = {ph} AND version = {ph}",
                        [iid, STATE, row[1]])
            if cur.rowcount != 1:
                skipped += 1
                continue
            cur.execute(f"INSERT INTO qc_events (item_id, at, actor_id, actor_role, action, from_state, to_state, "
                        f"comment, data, approx) VALUES ({ph}, {ph}, NULL, {ph}, {ph}, {ph}, {ph}, NULL, "
                        f"{_json_ph(ph)}, {ph})",
                        [iid, now, "system", REVERT_EV, STATE, STATE,
                         json.dumps({"tag": tag, "route_event_id": eid}), False])
            done.append(iid)
        cur.execute(f"INSERT INTO audit_log (at, actor_id, action, entity, entity_id, detail) VALUES "
                    f"({ph}, NULL, 'dispute_redistribution_reverted', 'qc_item', NULL, {_json_ph(ph)})",
                    [now, json.dumps({"tag": tag, "reverted": done, "skipped": skipped})])
        conn.commit()
        print(f"დაბრუნდა QC მენეჯერთან: {len(done)}; გამოტოვდა (ოპერატორმა უკვე გადაწყვიტა / შეიცვალა): {skipped}")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="T-063: AWAITING_QCM disputes -> QC operator (dry-run by default)")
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
