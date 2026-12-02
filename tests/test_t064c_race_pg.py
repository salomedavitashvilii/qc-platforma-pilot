# -*- coding: utf-8 -*-
"""T-064c (Codex QA gap @50f2fe0): ოპერატორი და QC მენეჯერი ერთდროულად წყვეტენ ოპერატორთან მყოფ „არ ვეთანხმები“-ს —
PostgreSQL-ზე, ორი სესიით, ერთი და იგივე version-ით (ორივე რიგით). გამარჯვებული — პირველი COMMIT; დამარცხებული ელოდება
row lock-ს და იღებს **მხოლოდ ConflictError**-ს, მისი არაფერი იწერება. 🔐 ლოკალური qcp_test* ბაზა, იზოლირებული schema;
PostgreSQL მიუწვდომელია → skip. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import os
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import domain as D
from app.models import Base, QcEvent, QcItem, Setting, User, UserRole
from app.services import dispute_operator as DO
from app.workflow import ConflictError, apply


@pytest.fixture
def pg():
    raw = os.environ.get("QCP_TEST_DATABASE_URL", "")
    if not raw:
        pytest.skip("PostgreSQL not checked: QCP_TEST_DATABASE_URL is not configured")
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or url.host not in ("localhost", "127.0.0.1", "::1") \
            or not (url.database or "").startswith("qcp_test"):
        pytest.skip("PostgreSQL not checked: only a local qcp_test* database is allowed")
    schema = "qa_t064c_" + uuid.uuid4().hex[:12]
    engine = create_engine(raw, connect_args={"options": "-c lock_timeout=20000"})
    try:
        with engine.begin() as c:
            c.execute(text(f'CREATE SCHEMA "{schema}"'))
    except Exception as e:                                       # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable ({type(e).__name__})")
    binding = engine.execution_options(schema_translate_map={None: schema})
    try:
        Base.metadata.create_all(binding)
        with Session(binding) as s:
            s.add(Setting(key="allowed_responses", value=D.DEFAULT_ALLOWED_RESPONSES))
            users = {}
            for key, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("mgr", D.FIELD_MANAGER)):
                u = User(full_name=f"T064c {key}", name_key=f"t064c-{key}", active=True)
                u.roles.append(UserRole(role=role))
                s.add(u)
                users[key] = u
            s.flush()
            it = QcItem(protocol_number="7631301", cadcode="202.51.12.40.931.001", kind=D.SYSTEMATIC,
                        operator_id=users["op"].id, field_manager_id=users["mgr"].id, state=D.AWAITING_QCM,
                        verdict=D.NEGATIVE, first_sent_at=dt.datetime.now(), checked_at=dt.datetime.now(),
                        dispute_count=1)
            s.add(it)
            s.flush()
            s.add(QcEvent(item_id=it.id, actor_id=users["mgr"].id, actor_role=D.FIELD_MANAGER,
                          action="manager_approved", from_state=D.AWAITING_MANAGER, to_state=D.AWAITING_QCM))
            s.add(QcEvent(item_id=it.id, actor_id=users["mgr"].id, actor_role=D.FIELD_MANAGER, action=DO.ROUTE_EV,
                          from_state=D.AWAITING_QCM, to_state=D.AWAITING_QCM, data={"operator_id": users["op"].id}))
            s.commit()
            ids = {k: u.id for k, u in users.items()}
            yield {"binding": binding, "item": it.id, **ids}
    finally:
        with engine.begin() as c:
            c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


STEPS = {"operator": ("op", D.QC_OPERATOR, DO.FIELD_RIGHT_ACT, {}),
         "manager": ("qcm", D.QC_MANAGER, "qcm_stand", {"comment": "ხარვეზი რჩება — გამოგონილი"})}


def _act(s, pg, who, item, v):
    key, role, action, form = STEPS[who]
    return apply(s, item, s.get(User, pg[key]), role, action, {"version": v, **form})


@pytest.mark.parametrize("winner", ["operator", "manager"])
def test_two_sessions_same_version_one_wins_loser_gets_conflict(pg, winner):
    loser = "manager" if winner == "operator" else "operator"
    a, b = Session(pg["binding"]), Session(pg["binding"])
    try:
        ia, ib = a.get(QcItem, pg["item"]), b.get(QcItem, pg["item"])   # ორივემ ერთი და იგივე version წაიკითხა
        v = ia.version
        assert ib.version == v and DO.waiting(a, ia) and DO.waiting(b, ib)
        _act(a, pg, winner, ia, v)                                     # A: version CAS → row lock, ჯერ COMMIT-ის გარეშე
        a.flush()
        err = []

        def run():
            try:
                _act(b, pg, loser, ib, v)                              # B: იგივე version — row lock-ზე ელოდება
                b.commit()
            except BaseException as e:                                 # noqa: BLE001
                b.rollback()
                err.append(e)
        t = threading.Thread(target=run)
        t.start()
        time.sleep(1.5)
        assert t.is_alive(), "loser did not wait for the winner's row lock"
        a.commit()
        t.join(30)
        assert not t.is_alive()
        assert len(err) == 1 and type(err[0]) is ConflictError, err     # მხოლოდ ConflictError
    finally:
        a.close()
        b.close()
    with Session(pg["binding"]) as s:
        cur = s.get(QcItem, pg["item"])
        assert cur.version == v + 1                                    # მხოლოდ გამარჯვებულის +1
        assert cur.state == (D.CLOSED if winner == "operator" else D.AWAITING_FIELD)
        acts = list(s.scalars(select(QcEvent.action).where(QcEvent.item_id == pg["item"])))
        lost = DO.FIELD_RIGHT_EV if loser == "operator" else "qcm_stand"
        assert lost not in acts                                        # დამარცხებულის მოვლენა — არა
