# -*- coding: utf-8 -*-
"""არქივის HTML გვერდები (/qc/delete-requests, /qc/archive): flag off = 404; მხოლოდ QC მენეჯერი / ადმინი; ფილტრი
pending|approved|rejected|all; pending მრიცხველი; მონაცემი — ბაზიდან (იგივე, რაც JSON-ში); redirect-ები. გამოგონილი."""
import datetime as dt

import pytest
from fastapi.responses import JSONResponse

from app import config
from app import domain as D
from app.routes import archive as R
from app.services import archive as A
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login


@pytest.fixture
def ctxs(monkeypatch):
    """render → context (შაბლონი UI-ისაა; აქ მხოლოდ Backend-ის context მოწმდება)."""
    seen = {}

    def fake(request, ctx, name, **kw):
        seen.update(template=name, **kw)
        return JSONResponse({"ok": True})
    monkeypatch.setattr(R, "render", fake)
    return seen


def test_pages_off_and_roles(db, people, ctxs, monkeypatch):
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert qcm.get("/qc/delete-requests").status_code == 404 and qcm.get("/qc/archive").status_code == 404
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("coord", D.COORDINATOR)):
        c = login(people[who], role)
        assert c.get("/qc/delete-requests").status_code == 403 and c.get("/qc/archive").status_code == 403
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        assert login(people[who], role).get("/qc/archive").status_code == 200


def test_requests_page_filters_counter_real_rows_and_redirects(db, people, ctxs, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    a, b, c_ = (make_item(db, people, f"810000{n}", f"c{n}") for n in range(3))
    ra = A.request(db, a, people["op"], D.QC_OPERATOR, "მიზეზი ა")
    rb = A.request(db, b, people["op"], D.QC_OPERATOR, "მიზეზი ბ")
    rc = A.request(db, c_, people["op"], D.QC_OPERATOR, "მიზეზი გ")
    db.commit()
    A.reject(db, rb.id, people["qcm"], D.QC_MANAGER, "არ არის საჭირო")
    db.commit()
    qcm = login(people["qcm"], D.QC_MANAGER)
    expect = {"pending": {ra.id, rc.id}, "rejected": {rb.id}, "approved": set(), "all": {ra.id, rb.id, rc.id}}
    for status, ids in expect.items():
        assert qcm.get(f"/qc/delete-requests?status={status}").status_code == 200
        assert ctxs["template"] == "qc/delete_requests.html" and ctxs["status"] == status
        assert {r["id"] for r in ctxs["requests"]} == ids and ctxs["pending"] == 2
    qcm.get("/qc/delete-requests?status=bogus")
    assert ctxs["status"] == "pending"                                          # უცნობი → pending
    row = next(r for r in ctxs["requests"] if r["id"] == ra.id)
    assert row["protocol"] == "8100000" and row["reason"] == "მიზეზი ა" and isinstance(row["requested_at"], dt.datetime)
    r = qcm.post(f"/qc/delete-requests/{ra.id}/approve", headers=ORIGIN, data={"reason": "დადასტურდა"},
                 follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/qc/delete-requests?ok=")
    r = qcm.post(f"/qc/delete-requests/{rc.id}/reject", headers=ORIGIN, data={"reason": ""}, follow_redirects=False)
    assert r.headers["location"].startswith("/qc/delete-requests?ok=")          # მიზეზი არასავალდებულოა (1248228) — იგივე გვერდი
    qcm.get("/qc/archive")
    assert ctxs["template"] == "qc/archive.html"
    arc = ctxs["archive"]
    assert [x["protocol"] for x in arc] == ["8100000"] and arc[0]["reason"] == "დადასტურდა" and not arc[0]["direct"]
    assert arc[0]["request_reason"] == "მიზეზი ა" and isinstance(arc[0]["archived_at"], dt.datetime)
    j = qcm.get("/api/qc/archive").json()["archive"][0]                         # JSON — იგივე მონაცემი, ISO თარიღით
    assert j["protocol"] == "8100000" and isinstance(j["archived_at"], str)
