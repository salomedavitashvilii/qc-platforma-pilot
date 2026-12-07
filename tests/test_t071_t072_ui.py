# -*- coding: utf-8 -*-
"""ერთიანი დემო (D-017, 2026-12-07), UI ნაწილი:
T-071 follow-up — ოქმის გვერდზე ადმინის არქივის ფორმა მიზეზის გარეშე („არასავალდებულო“); QC მენეჯერი / ოპერატორი — უცვლელი.
T-072 UI — ადმინის ისტორია: დამალული ნაბიჯი ბაცად („დამალული“), დაბრუნებადი ნაბიჯის წრე → დადასტურება →
POST /items/{id}/revert (event_id + version). Backend-ის დროშები (e.hidden / e.revertible) აქ ჩანაცვლებულია — ლოგიკა Backend-ის
ტესტებშია (test_t072_item_revert.py). მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

import pytest

from app import config
from app import domain as D
from app.models import QcEvent
from app.services import item_revert as R
from tests.conftest import make_item
from tests.test_preqc_access import login


# ── T-071 follow-up ────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def archive_on(monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)


def arch_form(html):
    m = re.search(r'<form class="arch-pop".*?</form>', html, re.S)
    assert m, "არქივის ფორმა არ ჩანს"
    return m.group(0)


def test_admin_archive_reason_is_optional(db, people, archive_on):
    it = make_item(db, people, protocol="7710001")
    db.commit()
    form = arch_form(login(people["admin"], D.ADMIN).get(f"/items/{it.id}").text)
    assert "(არასავალდებულო)" in form and "(სავალდებულო)" not in form
    assert '<textarea id="arch-reason" name="reason" maxlength="1000"' in form            # required — არა


@pytest.mark.parametrize("who, role", [("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)])
def test_qcm_and_operator_reason_stays_required(db, people, archive_on, who, role):
    it = make_item(db, people, protocol="7710002")
    db.commit()
    form = arch_form(login(people[who], role).get(f"/items/{it.id}").text)
    assert "(სავალდებულო)" in form and "არასავალდებულო" not in form
    assert '<textarea id="arch-reason" name="reason" required maxlength="1000"' in form


# ── T-072 UI ───────────────────────────────────────────────────────────────────────────────────────────────
def history(db, people, protocol):
    it = make_item(db, people, protocol=protocol)
    evs = []
    for n, (action, role) in enumerate((("sent", D.QC_OPERATOR), ("field_responded", D.SURVEYOR),
                                        ("manager_rejected", D.FIELD_MANAGER))):
        e = QcEvent(item_id=it.id, at=dt.datetime(2026, 12, 1, 10 + n), actor_role=role, action=action)
        db.add(e)
        evs.append(e)
    db.commit()
    return it, [e.id for e in evs]


def tl(html, action):
    m = re.search(r'<li class="tl a-%s[^"]*">.*?</li>' % action, html, re.S)
    assert m, f"ისტორიაში {action} არ ჩანს"
    return m.group(0)


@pytest.fixture
def revert_flags(monkeypatch):
    """T-072 ჩართული; დროშები: sent — დაბრუნებადი, field_responded — დამალული და დაბრუნებადი, manager_rejected — მიმდინარე."""
    monkeypatch.setattr(R, "ENABLED", True)

    def use(ids):
        sent, resp, rej = ids
        flags = {sent: {"hidden": False, "revertible": True}, resp: {"hidden": True, "revertible": True},
                 rej: {"hidden": False, "revertible": False}}
        monkeypatch.setattr(R, "timeline_flags", lambda db, item: {"flags": flags, "events": []})
    return use


def test_admin_timeline_hidden_step_faded_and_dot_reverts(db, people, revert_flags):
    it, ids = history(db, people, "7720001")
    revert_flags(ids)
    html = login(people["admin"], D.ADMIN).get(f"/items/{it.id}").text
    sent, resp, rej = tl(html, "sent"), tl(html, "field_responded"), tl(html, "manager_rejected")
    assert 'class="tl a-sent is-revertible"' in sent and "is-hidden" not in sent
    assert f'<form class="tl-revert" method="post" action="/items/{it.id}/revert">' in sent
    assert f'name="event_id" value="{ids[0]}"' in sent and f'name="version" value="{it.version}"' in sent
    assert 'data-confirm="დავაბრუნო ამ ეტაპზე?&#10;&#10;გაფრთხილება: უკვე გაგზავნილ მეილებს და იმას, რაც ველმა უკვე ნახა' in sent
    assert 'aria-label="ამ ეტაპზე დაბრუნება: ' in sent
    assert "is-hidden" in resp and "is-revertible" in resp and '<span class="tag tl-hidden-tag">დამალული</span>' in resp
    assert "tl-revert" not in rej and '<span class="dot"></span>' in rej          # მიმდინარე ეტაპი — არა


def test_other_roles_and_flag_off_have_no_revert_controls(db, people, revert_flags, monkeypatch):
    it, ids = history(db, people, "7720002")
    revert_flags(ids)
    qcm = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert "tl-revert" not in qcm and "is-hidden" not in qcm and "tl-hidden-tag" not in qcm
    monkeypatch.setattr(R, "ENABLED", False)
    admin = login(people["admin"], D.ADMIN).get(f"/items/{it.id}").text
    assert "tl-revert" not in admin and "is-hidden" not in admin
