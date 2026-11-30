# -*- coding: utf-8 -*-
"""T-053-POOL-PERFORMANCE-FIX — pid_store.owners_by_pid: ერთი JOIN (ადრე 1 + N SQL, lazy user_roles).
ეკვივალენტობა ძველ იმპლემენტაციასთან, SQL-ის რაოდენობა (~300 PID მომხმარებელი) და refill-ის SQL ცვლილებამდე / შემდეგ.
ყველა გაზომვა ახალ სესიაში (როგორც Production-ის მოთხოვნაში: roles ჩატვირთული არ არის). გამოგონილი მონაცემი."""
import uuid
from collections import defaultdict

import pytest
from sqlalchemy import event, select

from app import domain as D
from app.db import SessionLocal, engine
from app.models import User
from app.services import pid_store
from app.services import pool as P
from conftest import make_user
from test_distribution_api import perf
from test_pool import it, pbody, pput, pw, w  # noqa: F401  (fixtures)


def owners_by_pid_before(db) -> dict:
    """f304115-ის იმპლემენტაცია, სიტყვასიტყვით (ეტალონი)."""
    owners = defaultdict(set)
    for u in db.scalars(select(User).where(User.active.is_(True), User.personal_id.is_not(None))):
        p = pid_store.normalize(u.personal_id)
        if p and u.has_role(D.SURVEYOR, D.FIELD_MANAGER):
            owners[p].add(u.id)
    return {p: next(iter(ids)) for p, ids in owners.items() if len(ids) == 1}


class SqlCount:
    def __enter__(self):
        self.n = 0
        event.listen(engine, "before_cursor_execute", self._on)
        return self

    def _on(self, *a):
        self.n += 1

    def __exit__(self, *exc):
        event.remove(engine, "before_cursor_execute", self._on)


def _user(db, name, pid, *roles, active=True):
    u = make_user(db, name, *roles)
    u.personal_id, u.active = pid, active
    return u


def test_equivalence_edge_cases(db):
    sv, fm, op = D.SURVEYOR, D.FIELD_MANAGER, D.QC_OPERATOR
    a = _user(db, "ა ერთი", "01000000001", sv)                                    # ერთადერთი → მფლობელი
    _user(db, "ბ არააქტიური", "01000000002", sv, active=False)                    # არააქტიური → არა
    _user(db, "გ ოპერატორი", "01000000003", op)                                   # შეუსაბამო როლი → არა
    two = _user(db, "დ ორი როლი", "01000000004", sv, fm)                          # ორი როლი → ერთხელ
    _user(db, "ე დუბლი 1", "01000000005", sv)
    _user(db, "ე დუბლი 2", "01000000005", fm)                                     # დუბლიკატი → არცერთი
    act = _user(db, "ვ აქტიური", "01000000006", sv)
    _user(db, "ვ არააქტიური", "01000000006", sv, active=False)                    # მეორე არააქტიურია → აქტიური
    own = _user(db, "ზ ამზომველი", "01000000007", sv)
    _user(db, "ზ ოპერატორი", "01000000007", op)                                   # მეორე სხვა როლით → ამზომველი
    nrm = _user(db, "თ ჰარეებით", " 0100 000 0009 ", fm)                          # normalize → 01000000009
    _user(db, "ი ნორმ. დუბლი 1", "0100000001 0", sv)
    _user(db, "ი ნორმ. დუბლი 2", "01000000010", sv)                               # normalize-ის შემდეგ დუბლი → არა
    _user(db, "კ მოკლე", "12345", sv)                                             # არავალიდური → არა
    _user(db, "ლ ასოები", "abc", sv)
    nine = _user(db, "მ ცხრა", "123456789", sv)                                   # 9 ციფრი — ვალიდური
    _user(db, "ნ როლის გარეშე", "01000000011")                                    # როლი არ აქვს → არა
    _user(db, "ო ცარიელი", None, sv)
    db.commit()
    want = {"01000000001": a.id, "01000000004": two.id, "01000000006": act.id, "01000000007": own.id,
            "01000000009": nrm.id, "123456789": nine.id}
    with SessionLocal() as s_old, SessionLocal() as s_new:
        old, new = owners_by_pid_before(s_old), pid_store.owners_by_pid(s_new)
    assert old == want                                                             # ეტალონი = მოსალოდნელი
    assert new == old                                                              # ახალი = ძველი


def test_same_session_identity_map_with_loaded_roles_matches(db):
    """იგივე სესია, roles უკვე ჩატვირთული, ცვლილებები შენახული — შედეგი იგივეა.
    შენიშვნა: SessionLocal autoflush=False. flush-ის გარეშე შეცვლილ User-ზე ძველი ფუნქცია WHERE-ს ბაზით ამოწმებდა, მნიშვნელობას
    კი მეხსიერებიდან კითხულობდა (არათანმიმდევრული); ახალი — ბაზის მდგომარეობას. გამომძახებლები (_refill_locked, refill_all,
    give) owners_by_pid-ს მხოლოდ begin_locked-ის შემდეგ იძახებენ, რომელიც ცვლილებების მქონე სესიას უარყოფს — ეს ვერ ხდება."""
    u = _user(db, "პ ამზომველი", "02000000001", D.SURVEYOR)
    v = _user(db, "ჟ ამზომველი", "02000000002", D.SURVEYOR)
    db.commit()
    assert {r.role for r in u.roles} == {D.SURVEYOR}                               # roles ჩატვირთულია
    v.active, u.personal_id = False, "02000000003"
    db.commit()
    assert pid_store.owners_by_pid(db) == owners_by_pid_before(db) == {"02000000003": u.id}


def test_call_sites_run_on_a_clean_session(db):
    """begin_locked ცვლილებების მქონე სესიას უარყოფს — owners_by_pid-ის გამომძახებლებთან pending User არ არსებობს."""
    from app.services import cad_guard as G
    u = _user(db, "რ ამზომველი", "02000000004", D.SURVEYOR)
    db.commit()
    u.personal_id = "02000000005"
    with pytest.raises(RuntimeError, match="pending changes"):
        G.begin_locked(db, "test")
    db.rollback()


def _many(db, n, prefix="77"):
    for i in range(n):
        _user(db, f"ბენჩ ამზომველი {i:03d}", f"{prefix}{i:09d}", D.SURVEYOR if i % 3 else D.FIELD_MANAGER)
    db.commit()


def test_owners_by_pid_is_one_statement_for_300_users(db):
    _many(db, 300)
    with SessionLocal() as s_old, SqlCount() as c_old:
        old = owners_by_pid_before(s_old)
    with SessionLocal() as s_new, SqlCount() as c_new:
        new = pid_store.owners_by_pid(s_new)
    assert len(new) == 300 and new == old
    assert c_new.n <= 2, c_new.n                                                   # მიზანი: ≤ 2 (ფაქტობრივად 1)
    assert c_old.n >= 301                                                          # ეტალონი: 1 + N
    print(f"\nowners_by_pid SQL: before={c_old.n} after={c_new.n}")


def _refill_sql(op_id):
    with SessionLocal() as s, SqlCount() as c:
        r = P.refill(s, op_id, trigger="first_send", wait_s=2.0)
    return c.n, r


def test_refill_sql_count_before_after_and_same_result(pw, db, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    _many(db, 300)
    for base, proto0 in (("202.99.01.01.001", 9_000_000), ("202.99.01.01.002", 9_100_000)):  # ორი ეკვივალენტური ბლოკი
        items = [it(pw, f"{base}.{i:03d}", str(proto0 + i), performers=[perf("ამზომველი ა", "00000000001")])
                 for i in range(1, 4)]
        assert pput(pw, pbody(items, str(uuid.uuid4()))).status_code == 201
    db.commit()
    monkeypatch.setattr(pid_store, "owners_by_pid", owners_by_pid_before)          # ცვლილებამდე
    n_before, r_before = _refill_sql(pw["op"].id)
    monkeypatch.undo()
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    n_after, r_after = _refill_sql(pw["op2"].id)                                   # ცვლილების შემდეგ
    assert r_before["given"] == r_after["given"] == 3 and not r_before["filling"] and not r_after["filling"]
    assert n_before - n_after >= 300, (n_before, n_after)                          # N+1 მოიხსნა
    print(f"\nrefill SQL (300 PID users, 1 block of 3): before={n_before} after={n_after}")
