# -*- coding: utf-8 -*-
"""T-042 v1.2 (P1-02) — სხეულის ლიმიტი 24 MiB, ადრეული 413, ნაკადის ლიმიტი, ერთი აქტიური run (503 + Retry-After),
guard-ის გათავისუფლება, UTF-8. ASGI-ის დონეზე (საკუთარი receive) ჩანს, რამდენჯერ წაიკითხა სერვერმა სხეული.
მხოლოდ გამოგონილი მონაცემი."""
import asyncio
import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import ItemPerson, QcItem
from app.services import distribution_api as S
from test_distribution_api import EX, RK, RK2, H, URL, body, counts, item, perf, put, w  # noqa: F401

LIMIT = 25_165_824


def raw_utf8(b, size=None):
    """UTF-8 (ensure_ascii=False); size → ბოლოში ჰარეებით ზუსტად ამ ზომამდე (JSON-ით ვალიდური, ჰეში იგივე)."""
    raw = json.dumps(b, ensure_ascii=False).encode("utf-8")
    if size is not None:
        assert len(raw) <= size
        raw += b" " * (size - len(raw))
    return raw


def hdr(w, b, extra=None):
    h = H(w, **{"Content-Type": "application/json", "Idempotency-Key": S.canonical_key(b)})
    h.update(extra or {})
    return h


def guard_free():
    ok = S.run_guard.acquire(blocking=False)
    if ok:
        S.run_guard.release()
    return ok


# ── ASGI: საკუთარი receive (სხეულის წაკითხვის დათვლა / დაბლოკვა / გაწყვეტა) ─────────────
def asgi_put(w, rk, headers, chunks, block=None, disconnect_after=None):
    """→ {"status", "headers", "reads"}. chunks — ბაიტების სია; block — threading.Event: პირველი ნაწილის შემდეგ ელოდება;
    disconnect_after — ამდენი ნაწილის შემდეგ http.disconnect."""
    out = {"reads": 0, "status": None, "headers": {}}

    async def run():
        sent = {"i": 0}

        async def receive():
            i = sent["i"]
            sent["i"] += 1
            if disconnect_after is not None and i >= disconnect_after:
                return {"type": "http.disconnect"}
            if i == 1 and block is not None:
                await asyncio.to_thread(block.wait, 30)
            out["reads"] += 1
            if i < len(chunks):
                return {"type": "http.request", "body": chunks[i], "more_body": i < len(chunks) - 1}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(m):
            if m["type"] == "http.response.start":
                out["status"] = m["status"]
                out["headers"] = {k.decode().lower(): v.decode() for k, v in m["headers"]}
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT", "scheme": "http",
                 "path": f"{URL}/runs/{rk}", "raw_path": f"{URL}/runs/{rk}".encode(), "query_string": b"",
                 "root_path": "", "headers": [(k.lower().encode(), str(v).encode()) for k, v in headers.items()],
                 "client": ("127.0.0.1", 50000), "server": ("testserver", 80), "state": {}}
        await app(scope, receive, send)
    asyncio.run(run())
    return out


# ── 24 MiB: საზღვარი ────────────────────────────────────────────────────
def test_body_exactly_24mib_accepted_one_byte_more_413(w, db):
    b = body(w, [item(w, "202.94.01.01.001.001", "9400001", performers=[perf("ამზომველი ა", "00000000001")])])
    r = w["c"].put(f"{URL}/runs/{RK}", content=raw_utf8(b, LIMIT), headers=hdr(w, b))
    assert r.status_code == 201, r.text[:200]
    before = counts(db)
    b2 = body(w, [item(w, "202.94.01.01.001.002", "9400002")], rk=RK2)
    r = w["c"].put(f"{URL}/runs/{RK2}", content=raw_utf8(b2, LIMIT + 1), headers=hdr(w, b2))
    assert r.status_code == 413 and r.json() == {"error": "too_large"}
    assert counts(db) == before and guard_free()


def test_early_413_from_content_length_without_reading_body(w, db):
    b = body(w, [item(w, "202.94.01.01.001.001", "9400001")])
    h = hdr(w, b, {"Content-Length": str(LIMIT + 1)})
    r = asgi_put(w, RK, h, [b"{" + b" " * 1000])
    assert r["status"] == 413 and r["reads"] == 0                     # სხეული საერთოდ არ წაკითხულა
    assert counts(db)["qc_items"] == 0 and guard_free()


def test_stream_without_content_length_over_limit_413(w, db):
    b = body(w, [item(w, "202.94.01.01.001.001", "9400001")])
    chunk = b" " * (1024 * 1024)

    def gen():                                                       # Transfer-Encoding: chunked, Content-Length-ის გარეშე
        yield raw_utf8(b)
        for _ in range(25):
            yield chunk
    r = w["c"].put(f"{URL}/runs/{RK}", content=gen(), headers=hdr(w, b))
    assert r.status_code == 413
    # ტყუილი (პატარა) Content-Length + დიდი ნაკადი — ნაკადის ლიმიტი მაინც მოქმედებს
    r = asgi_put(w, RK, hdr(w, b, {"Content-Length": "10"}), [raw_utf8(b)] + [chunk] * 25)
    assert r["status"] == 413 and r["reads"] <= 26
    assert counts(db)["qc_items"] == 0 and guard_free()


def test_schema_valid_but_over_24mib_is_413_db_unchanged(w, db):
    big = [item(w, f"202.94.02.{i // 100:02d}.{i % 100:03d}.001", str(9410000 + i), author="ა" * 200,
                performers=[perf("ა" * 199 + str(j)) for j in range(10)]) for i in range(3200)]
    b = body(w, big)
    errs = list(S._validator("run.request").iter_errors(b))
    assert errs == []                                                 # schema-ით ვალიდურია
    raw = raw_utf8(b)
    assert len(raw) > LIMIT
    before = counts(db)
    r = w["c"].put(f"{URL}/runs/{RK}", content=raw, headers=hdr(w, b))
    assert r.status_code == 413 and counts(db) == before and guard_free()


# ── ერთი აქტიური run: 503 + Retry-After, სხვა endpoint-ები — თავისუფალი ──────────────
def test_concurrent_run_second_gets_503_then_safe_retry(w, db):
    b1 = body(w, [item(w, "202.94.03.01.001.001", "9420001")])
    b2 = body(w, [item(w, "202.94.03.01.001.002", "9420002")], rk=RK2)
    raw1 = raw_utf8(b1)
    gate, res = threading.Event(), {}
    t = threading.Thread(target=lambda: res.update(a=asgi_put(w, RK, hdr(w, b1, {"Content-Length": str(len(raw1))}),
                                                              [raw1[:10], raw1[10:]], block=gate)))
    t.start()
    for _ in range(100):                                             # A სხეულს კითხულობს (guard დაკავებულია)
        if not guard_free():
            break
        threading.Event().wait(0.02)
    assert not guard_free()
    c = w["c"]
    r = c.put(f"{URL}/runs/{RK2}", content=raw_utf8(b2), headers=hdr(w, b2))
    assert r.status_code == 503 and r.json() == {"error": "unavailable", "reason": "busy"}
    assert r.headers["retry-after"] == str(S.RETRY_AFTER_S) and r.headers["cache-control"] == "no-store"
    assert c.get(f"{URL}/context", headers=H(w)).status_code == 200   # სხვა endpoint-ები არ იბლოკება
    assert c.post(f"{URL}/lookup", json={"cadcodes": [], "protocol_numbers": []}, headers=H(w)).status_code == 200
    assert c.get("/login").status_code == 200
    assert counts(db)["qc_items"] == 0
    gate.set()
    t.join(30)
    assert res["a"]["status"] == 201 and guard_free()
    r = c.put(f"{URL}/runs/{RK2}", content=raw_utf8(b2), headers=hdr(w, b2))      # იგივე run_key / Idempotency-Key
    assert r.status_code == 201
    r2 = c.put(f"{URL}/runs/{RK2}", content=raw_utf8(b2), headers=hdr(w, b2))
    assert r2.status_code == 200 and r2.json() == r.json()


def test_guard_released_after_every_outcome(w, db, monkeypatch):
    c = w["c"]
    ok = body(w, [item(w, "202.94.04.01.001.001", "9430001")])
    cases = [
        ("bad json", b"{not json", hdr(w, ok)),
        ("schema", raw_utf8({**ok, "schema": "x"}), hdr(w, {**ok, "schema": "x"})),
        ("idempotency", raw_utf8(ok), hdr(w, ok, {"Idempotency-Key": "0" * 64})),
        ("decided_by", raw_utf8({**ok, "decided_by": "qcm@example.com"}), hdr(w, {**ok, "decided_by": "qcm@example.com"})),
        ("stream 413", raw_utf8(ok, LIMIT) + b" ", {**hdr(w, ok)}),
    ]
    for label, raw, h in cases:
        r = c.put(f"{URL}/runs/{RK}", content=raw, headers=h)
        assert r.status_code in (403, 413, 422), (label, r.status_code)
        assert guard_free(), label
    assert c.put(f"{URL}/runs/{RK}", content=raw_utf8(ok), headers=hdr(w, ok)).status_code == 201
    dup = body(w, [item(w, "202.94.04.01.001.001", "9430009")], rk=RK2)          # 409 (კოდი არსებობს)
    assert c.put(f"{URL}/runs/{RK2}", content=raw_utf8(dup), headers=hdr(w, dup)).status_code == 409
    assert guard_free()

    def boom(*a, **k):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(S, "put_run", boom)                         # მოულოდნელი შეცდომა → 500, guard თავისუფალია
    with pytest.raises(RuntimeError):
        c.put(f"{URL}/runs/{RK2}", content=raw_utf8(dup), headers=hdr(w, dup))
    assert guard_free()
    monkeypatch.undo()
    raw = raw_utf8(dup)                                               # კავშირის გაწყვეტა სხეულის შუაში
    r = asgi_put(w, RK2, hdr(w, dup, {"Content-Length": str(len(raw))}), [raw[:20], raw[20:]], disconnect_after=1)
    assert guard_free()


# ── 5000 რეალისტური ოქმი, 4 შემსრულებელი, HTTP, UTF-8 ─────────────────────────────
def test_5000_realistic_items_http_utf8(w, db):
    from conftest import make_user
    from app import domain as D
    svs = [make_user(db, f"ამზომველი რ{i}", D.SURVEYOR) for i in range(200)]
    for k, u in enumerate(svs):          # D-013 (T-058): მოწოდებული PID უნდა ემთხვეოდეს — სინთეზური, იგივე რაც performers[0]
        u.personal_id = f"{k:011d}"
    db.commit()
    items = [item(w, f"202.93.{i // 1000:02d}.{(i // 100) % 10:02d}.{i % 100:03d}.001", str(9300000 + i),
                  author=svs[i % 200].full_name,
                  performers=[perf(svs[(i + j) % 200].full_name, f"{(i + j) % 200:011d}" if j == 0 else None)
                              for j in range(4)]) for i in range(5000)]
    b = body(w, items)
    raw = raw_utf8(b)
    assert len(raw) < LIMIT
    r = w["c"].put(f"{URL}/runs/{RK}", content=raw, headers=hdr(w, b))
    assert r.status_code == 201 and r.json()["created"] == 5000
    db.expire_all()
    it = db.get(QcItem, r.json()["items"][0]["item_id"])
    assert it.protocol_creator_name == "ამზომველი რ0"
    names = [p.user_id for p in sorted(it.surveyors, key=lambda p: p.position)]
    assert names == [svs[j].id for j in range(4)]


def test_utf8_georgian_http_roundtrip(w, db):
    b = body(w, [item(w, "202.94.05.01.001.001", "9440001", author="ამზომველი ა", field_status="დასრულებულია",
                      performers=[perf("ამზომველი ა", "00000000001"), perf("ახალი ქართველი ამზომველი")])])
    raw = raw_utf8(b)
    assert "ამზომველი".encode("utf-8") in raw and b"\\u10" not in raw     # მართლა UTF-8 და არა \uXXXX
    r = w["c"].put(f"{URL}/runs/{RK}", content=raw, headers=hdr(w, {**b}))
    assert r.status_code == 201
    it = db.get(QcItem, r.json()["items"][0]["item_id"])
    assert it.field_status == "დასრულებულია" and it.protocol_creator_name == "ამზომველი ა"
    assert db.scalar(select(ItemPerson.name).where(ItemPerson.item_id == it.id, ItemPerson.user_id.is_(None))) \
        == "ახალი ქართველი ამზომველი"
    # იგივე ობიექტი, escape-ით გაგზავნილი → იგივე Idempotency-Key → 200
    r2 = w["c"].put(f"{URL}/runs/{RK}", content=json.dumps(b).encode("ascii"), headers=hdr(w, b))
    assert r2.status_code == 200 and r2.json() == r.json()


# ── Idempotency-Key fixture-ები და role ────────────────────────────────────
def test_hash_fixtures_unchanged_and_v1_2_example():
    old = json.loads((EX / "run.request.json").read_text(encoding="utf-8"))
    assert S.canonical_key(old) == (EX / "run.request.idempotency-key.txt").read_text(encoding="ascii").strip() \
        == "18b47c688a27c45027914c550a6f5ba43133b3f05ed6cdda4b207633dc107c2b"
    new = json.loads((EX / "run.request.v1_2.json").read_text(encoding="utf-8"))
    assert S.canonical_key(new) == (EX / "run.request.v1_2.idempotency-key.txt").read_text(encoding="ascii").strip()
    assert list(S._validator("run.request").iter_errors(new)) == []
    assert list(S._validator("run.request").iter_errors(old))           # ძველი role (ქართული ტექსტი) v1.2-ს ვეღარ გადის


def test_role_code_format(w):
    for bad in ("საველე სამუშაოების შესრულებაზე უფლებამოსილი პირი", "Field", "x" * 33, "", "1abc"):
        b = body(w, [item(w, "202.94.06.01.001.001", "9450001", performers=[perf("ამზომველი ა")])])
        b["items"][0]["performers"][0]["role"] = bad
        r = put(w, b)
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "items[0].performers[0].role", bad


def test_worker_warning():
    assert S.worker_warning({"QCP_DIST_API": "1", "WEB_CONCURRENCY": "3"}, [])
    assert S.worker_warning({"QCP_DIST_API": "1", "WEB_CONCURRENCY": "1"}, []) is None
    assert S.worker_warning({"QCP_DIST_API": "0", "WEB_CONCURRENCY": "3"}, []) is None
    assert S.worker_warning({"QCP_DIST_API": "1"}, ["uvicorn", "app.main:app", "--workers", "4"])


def test_worker_status_always_logged_without_unverified_count():
    assert S.worker_status({"QCP_DIST_API": "0"}, []) is None                     # API გამორთულია — ხაზი არ არის
    risk, text = S.worker_status({"QCP_DIST_API": "1"}, ["uvicorn", "app.main:app"])
    assert risk is False and "no multi-worker setting detected" in text
    assert "WEB_CONCURRENCY=unset" in text and "--workers=not visible" in text
    assert "cannot be verified" in text and "Render startup log" in text
    import re
    assert not re.search(r"\b(worker count|workers?)\s*[:=]\s*1\b", text)        # დაუდასტურებელი „1“ — არა
    risk, text = S.worker_status({"QCP_DIST_API": "1", "WEB_CONCURRENCY": "2"}, ["x", "--workers=3"])
    assert risk is True and "RISK" in text and "WEB_CONCURRENCY=2" in text and "--workers=3" in text


def test_worker_status_logged_at_startup(monkeypatch, caplog):
    import importlib
    import logging
    monkeypatch.setenv("QCP_DIST_API", "1")
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    caplog.set_level(logging.WARNING, logger="qcp.distribution_api")
    importlib.reload(S)
    try:
        assert any("T-042 workers:" in r.getMessage() for r in caplog.records)
    finally:
        monkeypatch.delenv("QCP_DIST_API")
        importlib.reload(S)


def test_unknown_role_code_rejected(w, db):
    before = counts(db)
    for bad in ("field_manager", "surveyor", "field_executor2", "FIELD_EXECUTOR"):
        b = body(w, [item(w, "202.94.07.01.001.001", "9460001", performers=[perf("ამზომველი ა")])])
        b["items"][0]["performers"][0]["role"] = bad
        r = put(w, b)
        assert r.status_code == 422, bad
        e = r.json()["errors"][0]
        assert (e["field"], e["reason"]) == ("items[0].performers[0].role", "type") and bad not in r.text
    assert counts(db) == before
    b = body(w, [item(w, "202.94.07.01.001.001", "9460001", performers=[perf("ამზომველი ა")])])
    assert b["items"][0]["performers"][0]["role"] == "field_executor" and put(w, b).status_code == 201
