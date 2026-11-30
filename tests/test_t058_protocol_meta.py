# -*- coding: utf-8 -*-
"""T-058 §3–4 — v1.4 protocol_numbers, წყაროს მეტამონაცემის საცავი, capability და ისტორიული backfill. გამოგონილი მონაცემი."""
import json
import uuid

import pytest
from sqlalchemy import func, select

from app.models import DistPoolItem, DistPoolUpload, QcItem, SourceProtocolNumber, SourceProtocolSet
from app.services import distribution_api as S
from app.services import pool as P
from app.services import protocol_meta as PM
from test_distribution_api import H, URL
from test_pool import block, it, pbody, pput, pw, w  # noqa: F401  (fixtures)


def v14(pw, items, uk=None, snapshot_at="2026-11-25T01:00:00+04:00"):
    b = pbody(items, uk or str(uuid.uuid4()))
    b["schema"] = PM.V14
    b["source"]["snapshot_at"] = snapshot_at
    return b


def item14(pw, cad, proto, nums):
    x = it(pw, cad, proto)
    x["protocol_numbers"], x["protocol_count"] = nums, len(nums)
    return x


def sets(db):
    db.expire_all()
    return {s.cad_key: s for s in db.scalars(select(SourceProtocolSet))}


def test_capability_and_v13_unchanged(pw, db):
    r = pw["c"].get(f"{URL}/pool/capacity", headers=H(pw))                                  # ერთადერთი capability
    assert r.status_code == 200 and r.json()["write_versions"] == ["1.3", "1.4"]
    assert pw["c"].get(f"{URL}/pool/schemas", headers=H(pw)).status_code in (404, 405)       # ცალკე მისამართი არ არის
    b13 = pbody(block(pw, "202.99.01.01.001", 2), str(uuid.uuid4()))
    first = pput(pw, b13)
    assert first.status_code == 201
    again = pput(pw, b13)                                                                    # v1.3 replay — ზუსტად იგივე
    assert again.status_code == 200 and again.json() == first.json()
    assert not sets(db)                                                                      # v1.3 → მეტამონაცემი არა


def test_capability_off_without_tables(pw, monkeypatch):
    monkeypatch.setattr(PM, "present", lambda db: False)
    assert pw["c"].get(f"{URL}/pool/capacity", headers=H(pw)).json()["write_versions"] == ["1.3"]
    r = pput(pw, v14(pw, [item14(pw, "202.99.01.01.001.001", "9000001", ["9000001"])]))
    assert r.status_code == 422 and r.json()["errors"][0]["reason"] == "unsupported"


def test_v14_accepts_full_list_over_999_and_stores(pw, db):
    nums = [str(9000000 + i) for i in range(1, 1501)]                                       # 1 500 > 999
    r = pput(pw, v14(pw, [item14(pw, "202.99.01.01.001.001", "9000001", nums)]))
    assert r.status_code == 201, r.text
    s = sets(db)["202.99.01.01.001.001"]
    assert s.protocol_count == 1500 and s.version == 1 and s.snapshot == "REGFIELDALL_test.gdb"
    assert db.scalar(select(func.count()).select_from(SourceProtocolNumber)) == 1500
    assert db.scalar(select(func.count()).select_from(QcItem)) == 0                          # QC ოქმი არ იქმნება
    assert db.scalar(select(func.count()).select_from(DistPoolItem)) == 1                    # აუზში — ერთი ელემენტი


@pytest.mark.parametrize("nums,proto,count,reason,field", [
    (["9000001", "9000001"], "9000001", 2, "type", "protocol_numbers"),                     # uniqueItems (სქემა)
    (["9000002", "9000001"], "9000001", 2, "order", "protocol_numbers"),
    (["09000001", "9000001"], "9000001", 2, "duplicate", "protocol_numbers"),               # რიცხვითად იგივე
    (["9000002", "9000003"], "9000001", 2, "not_in_protocol_numbers", "protocol_number"),
    (["9000001", "9000002"], "9000001", 3, "count_mismatch", "protocol_count"),
    (["9000001", "x1"], "9000001", 2, "pattern", "protocol_numbers"),
])
def test_v14_invalid_list_422_nothing_written(pw, db, nums, proto, count, reason, field):
    x = it(pw, "202.99.01.01.001.001", proto)
    x["protocol_numbers"], x["protocol_count"] = nums, count
    r = pput(pw, v14(pw, [x]))
    assert r.status_code == 422, r.text
    errs = r.json()["errors"]
    assert any(e["reason"] == reason and e["field"].startswith(f"items[0].{field}") for e in errs), errs
    assert db.scalar(select(func.count()).select_from(DistPoolUpload)) == 0 and not sets(db)


def test_v14_requires_protocol_numbers(pw):
    r = pput(pw, v14(pw, [it(pw, "202.99.01.01.001.001", "9000001")]))
    assert r.status_code == 422


def test_older_snapshot_never_overwrites_newer(pw, db):
    cad = "202.99.01.01.001.001"
    assert pput(pw, v14(pw, [item14(pw, cad, "9000001", ["9000001", "9000002"])],
                        snapshot_at="2026-11-26T01:00:00+04:00")).status_code == 201
    m = {"schema": "qc.distribution.protocols.backfill.v1",
         "source": {"system": "REGFIELDALL", "snapshot": "old.gdb", "snapshot_at": "2026-11-20T01:00:00+04:00"},
         "items": [{"cadcode": cad, "protocol_numbers": ["9000001"]}]}
    plan = PM.backfill_plan(db, m)
    assert plan["counts"]["older"] == 1
    res = PM.backfill_apply(db, m, plan["digest"], plan["seen_version"])
    assert res["older"] == 1 and sets(db)[cad].protocol_count == 2                           # უცვლელი


def _bf(pw, m, apply_=None):
    hdr = {"Content-Type": "application/json"}
    url = f"{URL}/protocols/backfill"
    if apply_:
        hdr.update({"X-QC-Manifest-Digest": apply_[0], "X-QC-Seen-Version": apply_[1]})
        url += "?apply=1"
    return pw["c"].post(url, content=json.dumps(m, ensure_ascii=False).encode(), headers=H(pw, **hdr))


def test_backfill_dry_run_apply_repeat_and_stale(pw, db):
    m = {"schema": "qc.distribution.protocols.backfill.v1",
         "source": {"system": "REGFIELDALL", "snapshot": "s1.gdb", "snapshot_at": "2026-11-25T01:00:00+04:00"},
         "items": [{"cadcode": "202.99.01.01.001.001", "protocol_numbers": ["1", "5", "12"]},
                   {"cadcode": "202.99.01.01.001.002", "protocol_numbers": ["7"]}]}
    d = _bf(pw, m)
    assert d.status_code == 200 and d.json()["counts"] == {"new": 2, "update": 0, "same": 0, "older": 0}
    assert not sets(db)                                                                      # dry-run არაფერს წერს
    plan = d.json()
    a = _bf(pw, m, (plan["digest"], plan["seen_version"]))
    assert a.status_code == 200 and a.json()["new"] == 2 and a.json()["processed"] == 2
    assert sets(db)["202.99.01.01.001.001"].protocol_count == 3
    stale = _bf(pw, m, (plan["digest"], plan["seen_version"]))                               # ვერსია შეიცვალა
    assert stale.status_code == 409 and stale.json()["reason"] == "stale"
    p2 = _bf(pw, m).json()                                                                   # განმეორება → no-op
    assert p2["counts"]["same"] == 2
    assert _bf(pw, m, (p2["digest"], p2["seen_version"])).json()["same"] == 2
    m["items"][0]["protocol_numbers"] = ["1", "5", "12", "40"]
    p3 = _bf(pw, m).json()
    assert p3["counts"]["update"] == 1
    _bf(pw, m, (p3["digest"], p3["seen_version"]))
    s = sets(db)["202.99.01.01.001.001"]
    assert s.protocol_count == 4 and s.version == 2


@pytest.mark.parametrize("mut,status", [
    (lambda m: m["items"][0].update(protocol_numbers=[]), 422),                              # ცარიელი — არ გადაწერს
    (lambda m: m["items"][0].update(protocol_numbers=["2", "1"]), 422),
    (lambda m: m["items"].append(dict(m["items"][0])), 422),                                  # კოდის დუბლიკატი
    (lambda m: m.update(schema="x"), 422),
    (lambda m: m["source"].update(system="OTHER"), 422),
])
def test_backfill_validation(pw, db, mut, status):
    m = {"schema": "qc.distribution.protocols.backfill.v1",
         "source": {"system": "REGFIELDALL", "snapshot": "s1.gdb", "snapshot_at": "2026-11-25T01:00:00+04:00"},
         "items": [{"cadcode": "202.99.01.01.001.001", "protocol_numbers": ["1"]}]}
    mut(m)
    assert _bf(pw, m).status_code == status and not sets(db)


def test_backfill_requires_desktop_token(pw):
    assert pw["c"].post(f"{URL}/protocols/backfill", json={}).status_code == 401


# ── ოქმის გვერდის route context (UI — UI Claude): სრული სია და რაოდენობა, ან None ───────────────────
def test_for_item_full_list_or_none(db):
    assert PM.for_item(db, "202.51.12.40.001.009") is None                                  # არ არის → None, არა 0
    s = SourceProtocolSet(source_system="REGFIELDALL", cad_key="202.51.12.40.001.009", snapshot="s.gdb",
                          version=1, checksum="x", protocol_count=250)
    db.add(s)
    db.flush()
    nums = [f"{i:07d}" for i in range(1, 251)]                                               # 250 > 200 — სრულად
    db.add_all([SourceProtocolNumber(set_id=s.id, protocol_id=n) for n in reversed(nums)])
    db.commit()
    r = PM.for_item(db, " 202.51.12.40.001.009 ")
    assert r["count"] == 250 and r["numbers"] == nums and r["numbers"][0] == "0000001"     # სრული, რიგით, ნულებით


def test_item_detail_route_still_renders(db, people):
    from app import domain as D
    from conftest import make_item
    from test_preqc_access import login
    it_ = make_item(db, people, protocol="0061000", cad="202.51.12.40.001.009")
    assert login(people["qcm"], D.QC_MANAGER).get(f"/items/{it_.id}").status_code == 200
