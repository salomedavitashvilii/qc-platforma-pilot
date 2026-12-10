"""PR #44 regression: a signed-in QC operator can submit and commit a verdict."""
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import domain as D
from app.main import app
from app.models import QcEvent, QcItem


@pytest.mark.parametrize("verdict, expected_state", [
    (D.POSITIVE, D.CLOSED),
    (D.NEGATIVE, D.AWAITING_FIELD),
    (D.RECOMMENDATION, D.AWAITING_FIELD),
])
def test_qc_operator_send_commits_verdict(db, people, verdict, expected_state):
    op, manager, surveyor = (people[k].id for k in ("op", "mgr", "sv"))
    item = QcItem(protocol_number="9854301", cadcode="202.77.01.00.000.031",
                  operator_id=op, field_manager_id=manager, protocol_creator_id=surveyor,
                  kind=D.SYSTEMATIC, state=D.PENDING)
    db.add(item)
    db.commit()
    item_id, old_version = item.id, item.version
    path = f"/items/{item_id}"
    origin = {"origin": "http://testserver"}

    with TestClient(app, follow_redirects=False) as client:
        logged_in = client.post("/login/demo", data={"user_id": op, "role": D.QC_OPERATOR}, headers=origin)
        assert logged_in.status_code == 303
        form = client.get(path)
        assert form.status_code == 200
        version = re.search(r'name="version" value="(\d+)"', form.text)
        assert version and int(version.group(1)) == old_version
        sent = client.post(path + "/action", headers=origin, data={
            "action": "send", "version": version.group(1), "verdict": verdict,
            "qc_comment": "" if verdict == D.POSITIVE else "Synthetic QC verdict note",
        })
        assert sent.status_code == 303 and "ok=" in sent.headers["location"]

    with Session(db.get_bind()) as committed:
        saved = committed.get(QcItem, item_id)
        assert saved.state == expected_state
        assert saved.verdict == saved.original_verdict == verdict
        assert saved.checked_at is not None and saved.first_sent_at is not None
        assert saved.version == old_version + 1
        event = committed.scalars(select(QcEvent).where(QcEvent.item_id == item_id, QcEvent.action == "sent")).one()
        assert event.actor_id == op and event.actor_role == D.QC_OPERATOR
        assert event.to_state == expected_state and event.data["verdict"] == verdict
