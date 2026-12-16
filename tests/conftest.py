# -*- coding: utf-8 -*-
"""ტესტები ცალკე, დროებით ბაზაზე მუშაობს — data/platform.db-ს არ ეხება."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="qcp-test-")
os.environ["QCP_DATA_DIR"] = _TMP


def _local_test_pg(raw: str) -> str | None:
    """🔐 PostgreSQL-ზე ტესტები მხოლოდ ლოკალურ, `qcp_test*` სახელის მქონე ბაზაზე (CI-ის service container)."""
    from sqlalchemy.engine import make_url
    u = make_url(raw)
    if u.get_backend_name() == "postgresql" and u.host in ("localhost", "127.0.0.1", "::1") \
            and (u.database or "").startswith("qcp_test"):
        return u.database
    return None


# QCP_TEST_FULL_PG=1 + QCP_TEST_DATABASE_URL → მთელი კომპლექტი PostgreSQL-ზე; სხვა შემთხვევაში — დროებითი SQLite
_PG_DB = _local_test_pg(os.environ.get("QCP_TEST_DATABASE_URL", "")) \
    if os.environ.get("QCP_TEST_FULL_PG") == "1" else None
if os.environ.get("QCP_TEST_FULL_PG") == "1" and not _PG_DB:
    raise RuntimeError("QCP_TEST_FULL_PG=1 requires a local qcp_test* QCP_TEST_DATABASE_URL")
if _PG_DB:
    os.environ["QCP_DATABASE_URL"] = os.environ["QCP_TEST_DATABASE_URL"]
    os.environ["QCP_DATABASE_EXPECT"] = _PG_DB
    os.environ.setdefault("QCP_SESSION_SECRET", "ci-only-session-secret-" + "0" * 32)
    os.environ["QCP_COOKIE_SECURE"] = "0"   # TestClient — http://testserver
else:
    os.environ["QCP_DATABASE_URL"] = f"sqlite:///{Path(_TMP, 'test.db').as_posix()}"
os.environ["QCP_DEMO_LOGIN"] = "1"          # ტესტები დემო შესვლით შედიან (საწარმოოში ნაგულისხმევად გამორთულია)
os.environ["QCP_API_DOCS"] = "1"
# Pre-QC ველის როლებისთვის — ძველი ტესტები ჩართულ რეჟიმს ამოწმებს; ნაგულისხმევი (გამორთული) რეჟიმი —
# tests/test_preqc_admin_only.py
os.environ["QCP_PREQC_FIELD_VISIBLE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import domain as D  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.models import ItemPerson, QcItem, Setting, User, UserRole  # noqa: E402
from app.security import Ctx  # noqa: E402
from app.services.people import name_key  # noqa: E402

# PostgreSQL: app.main-ის იმპორტისას create_all migration-only მშობელს (dist_api_tokens) ტოვებს, შვილს
# (dist_pool_restore_grants) — არა → FK შეცდომა ცარიელ სატესტო ბაზაზე. სრული სქემა იქმნება მანამდე, მხოლოდ ლოკალურ qcp_test*-ზე.
if _PG_DB:
    assert _local_test_pg(engine.url.render_as_string(hide_password=False)) == _PG_DB, \
        "tests run only on a local qcp_test* PostgreSQL database"
    Base.metadata.create_all(engine)


@pytest.fixture()
def db():
    # 🔐 drop_all მხოლოდ დროებით SQLite-ზე ან ლოკალურ qcp_test* PostgreSQL-ზე — Render-ზე არასოდეს
    if _PG_DB:
        assert _local_test_pg(engine.url.render_as_string(hide_password=False)) == _PG_DB, \
            "tests run only on a local qcp_test* PostgreSQL database"
    else:
        assert engine.url.get_backend_name() == "sqlite" and Path(engine.url.database).parent == Path(_TMP), \
            "tests run only on a temporary SQLite database"
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    s.add(Setting(key="allowed_responses", value=D.DEFAULT_ALLOWED_RESPONSES))
    s.commit()
    yield s
    s.close()


def make_user(db, name, *roles, email=None):
    u = User(full_name=name, name_key=name_key(name), email=email)
    for r in roles:
        u.roles.append(UserRole(role=r))
    db.add(u)
    db.flush()
    return u


@pytest.fixture()
def people(db):
    p = {
        "op": make_user(db, "ოპერატორი ერთი", D.QC_OPERATOR),
        "op2": make_user(db, "ოპერატორი ორი", D.QC_OPERATOR),
        "qcm": make_user(db, "QC მენეჯერი", D.QC_MANAGER),
        "mgr": make_user(db, "საველე მენეჯერი", D.FIELD_MANAGER, email="mgr@example.com"),
        "mgr2": make_user(db, "სხვა მენეჯერი", D.FIELD_MANAGER, email="mgr2@example.com"),
        "sv": make_user(db, "ამზომველი F", D.SURVEYOR),
        "sv2": make_user(db, "ამზომველი G", D.SURVEYOR),
        "other": make_user(db, "სხვა ამზომველი", D.SURVEYOR),
        "coord": make_user(db, "კოორდინატორი", D.COORDINATOR),
        "head": make_user(db, "სამსახურის უფროსი", D.HEAD_OF_SERVICE),
        "admin": make_user(db, "ადმინი", D.ADMIN),
    }
    db.commit()
    return p


def ctx(user, role):
    return Ctx(user, role)


def make_item(db, people, protocol="6100001", cad="202.51.12.40.001.001", managers=("mgr",),
              surveyors=("sv", "sv2")):
    i = QcItem(protocol_number=protocol, cadcode=cad, kind=D.SYSTEMATIC,
               operator_id=people["op"].id, field_manager_id=people[managers[0]].id,
               protocol_creator_id=people[surveyors[0]].id, state=D.PENDING)
    i.people = [ItemPerson(kind=D.P_SURVEYOR, user_id=people[s].id, position=n, is_primary=n == 0)
                for n, s in enumerate(surveyors)] + \
               [ItemPerson(kind=D.P_MANAGER, user_id=people[m].id, position=n, is_primary=n == 0)
                for n, m in enumerate(managers)]
    db.add(i)
    db.commit()
    return i


@pytest.fixture()
def preqc_case_refs(db, people, monkeypatch):
    """For suites about Pre-QC pages, not identity: mgr and mgr2 are the pilot, and a validation received for a QC case
    carries its surveyors' refs, as the Sender will send them. The access gate itself is the real one."""
    from app import config
    from app.models import Team, TeamMember
    from app.services import preqc_identity, preqc_ingest
    key = "synthetic-test-key-" + "k" * 24
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", True)
    monkeypatch.setattr(preqc_ingest, "PREQC_REQUIRE_SURVEYOR", True)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", key)
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", (people["mgr"].id, people["mgr2"].id))
    for n, name in enumerate(("sv", "sv2", "other", "mgr", "mgr2")):
        people[name].personal_id = f"{n + 1:011d}"
    db.commit()
    real = preqc_identity.payload_refs

    def with_case(protocol):
        out = set(real(protocol))
        with SessionLocal() as s:
            for item in s.query(QcItem).filter(QcItem.protocol_number == protocol["protocol_number"]):
                members = [x.user_id for x in item.people if x.kind == D.P_SURVEYOR and x.user_id]
                out |= {preqc_identity.surveyor_ref(s.get(User, m).personal_id, key) for m in members if s.get(User, m).personal_id}
                team = s.query(Team).filter(Team.manager_id == item.field_manager_id).first()
                if team is None and item.field_manager_id:
                    team = Team(name="შემთხვევის გუნდი", manager_id=item.field_manager_id, active=True)
                    s.add(team)
                    s.flush()
                known = {m.user_id for m in team.members} if team else set()
                if team:
                    s.add_all(TeamMember(team_id=team.id, user_id=m) for m in members if m not in known)
            if s.new:
                s.commit()
        return sorted(out)

    monkeypatch.setattr(preqc_identity, "payload_refs", with_case)


@pytest.fixture()
def item(db, people):
    return make_item(db, people)


@pytest.fixture()
def trust_all_preqc_rules(monkeypatch):
    """ძველი წვდომის/UI ტესტებისთვის (REVIEW პოლიტიკამდე დაწერილი): ყველა წესი TRUSTED ყოველთვის — ამ ტესტების მიზანი
    წვდომის კარიბჭეა და არა REVIEW ფილტრი. REVIEW-ს ცალკე ამოწმებს tests/test_preqc_review.py."""
    from app.services import preqc_review
    monkeypatch.setattr(preqc_review, "rule_of",
                        lambda table, code: {"tier": preqc_review.TRUSTED, "since": preqc_review.EPOCH, "source": "test"})


@pytest.fixture()
def preqc_kept_history(monkeypatch):
    """2026-12-16-მდე მიღებული მონაცემი: ერთ ოქმზე რამდენიმე შენახული შედეგი (მაშინ ახალი ძველს არ შლიდა). Production-ში
    ასეთი ოქმები რჩება, სანამ ახალი შედეგი არ მოვა — ამიტომ გვერდები „წინა შემოწმებებს“ ისევ სწორად უნდა აჩვენებდეს.
    ჩანაცვლების წესს ამოწმებს tests/test_preqc_replace_delete.py და tests/test_preqc_latest.py (ამ fixture-ის გარეშე)."""
    import datetime as _dt
    from app.services import preqc_delete
    monkeypatch.setattr(preqc_delete, "older_results", lambda *a: ([], None))
    monkeypatch.setattr(preqc_delete, "FUTURE_MAX", _dt.timedelta(days=36500))


def inflight_return(db, item, qcm_user, reason):
    """T-064: `qcm_return_to_operator` მოქმედება მოხსნილია. ძველი (in-flight) დაბრუნების მონაცემი — ისე, როგორც მას
    ძველი მოქმედება წერდა: QC-ის შიდა მოვლენა + audit + version+1 (ოპერატორის ნაკადის ტესტებისთვის)."""
    import datetime as _dt
    from app.models import AuditLog, QcEvent
    db.refresh(item)
    db.add(QcEvent(item_id=item.id, at=_dt.datetime.now(), actor_id=qcm_user.id, actor_role=D.QC_MANAGER,
                   action="qcm_returned_to_operator", from_state=item.state, to_state=item.state,
                   comment=reason, data={"operator_id": item.operator_id}))
    db.add(AuditLog(actor_id=qcm_user.id, action="qcm_returned_to_operator", entity="qc_item", entity_id=item.id,
                    detail={"operator_id": item.operator_id, "reason": reason}))
    item.version += 1
    db.commit()
    db.refresh(item)
