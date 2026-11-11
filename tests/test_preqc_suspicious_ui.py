"""Admin · Pre-QC suspicious findings — UI only, rendered with the agreed context (the Backend route is separate).
Mock data is test-only and synthetic."""
import datetime as dt

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app import domain as D
from app.routes.common import render
from app.security import Ctx
from app.templating import env

T = dt.datetime(2026, 11, 10, 12, 0)


def row(i, status="pending", **kw):
    r = {"id": i, "version": 3, "status": status, "protocol_number": f"71000{i}", "cadcode": None, "checked_at": T,
         "item_id": None, "code": "DOC_001", "official_code": "DOC-01", "severity": "fail", "title": "დოკუმენტი აკლია",
         "original_text": "ორიგინალი <b>ტექსტი</b>", "edited_text": None, "final_text": None,
         "evidence": [{"label": "ფაილი", "value": "scan.pdf", "url": None}], "decided_by": None, "decided_at": None,
         "reason": None, "history": [{"action": "created", "at": T, "by": None, "text": None, "reason": None}]}
    r.update(kw)
    return r


def page(people, status, rows, counts=None):
    app = FastAPI()

    @app.get("/admin/preqc-suspicious")
    def suspicious(request: Request):
        return render(request, Ctx(people["admin"], D.ADMIN), "admin/preqc_suspicious.html", active="admin", status=status,
                      counts=counts or {"pending": 2, "approved": 1, "rejected": 0}, rows=rows, page=1, pages=1,
                      total=len(rows), qs="")
    return TestClient(app).get(f"/admin/preqc-suspicious?status={status}").text


def test_pending_cards_have_independent_safe_forms(db, people):
    html = page(people, "pending", [row(1), row(2, edited_text="შესწორებული", evidence=[])])
    assert html.count('action="/admin/preqc-suspicious/1/approve"') == 1 and 'action="/admin/preqc-suspicious/2/reject"' in html
    assert html.count("data-once") == 4 and html.count('name="version" value="3"') == 4
    assert "<b>ტექსტი</b>" not in html and "&lt;b&gt;ტექსტი&lt;/b&gt;" in html                 # escaped everywhere
    assert ">შესწორებული</textarea>" in html                                                   # edited text pre-filled
    assert "მტკიცებულება შედეგს არ მოჰყვა" in html and "scan.pdf" in html
    assert 'aria-current="page"' in html and "განსახილველი <span class=\"cnt\">2</span>" in html
    assert 'href="/admin/preqc-suspicious"' in html                                            # Admin nav tab


def test_decided_cards_show_text_history_and_no_forms(db, people):
    hist = [{"action": "created", "at": T, "by": None, "text": None, "reason": None},
            {"action": "approved", "at": T, "by": "ადმინი", "text": "საბოლოო", "reason": None}]
    html = page(people, "approved", [row(5, "approved", edited_text="საბოლოო", final_text="საბოლოო", decided_by="ადმინი",
                                         decided_at=T, history=hist)])
    assert "/approve" not in html and "/reject" not in html and "<textarea" not in html
    assert "ამზომველი ხედავს" in html and "გადაწყვეტილების ისტორია (2)" in html and "ორიგინალი ტექსტი" in html
    assert "განსახილველი საეჭვო ხარვეზი არ არის" in page(people, "pending", [])
    assert "უარყოფილი ხარვეზი ჯერ არ არის" in page(people, "rejected", [])


def test_surveyor_card_shows_the_approved_text_only_when_set():
    card = env.from_string('{% from "items/_defect.html" import defect_card %}{{ defect_card("DOC-01", "t", "FAIL", outcome="fail", '
                           'internal_code="DOC_001", item=item) }}')
    item = {"index": 0, "title": "დოკუმენტი", "title_source": "catalog", "category": {"label": "დოკ."}, "official": None}
    assert "data-preqc-review" not in card.render(item=item)
    html = card.render(item={**item, "review_text": "გთხოვთ <ატვირთოთ> სკანი"})
    assert "data-preqc-review>გთხოვთ &lt;ატვირთოთ&gt; სკანი</p>" in html
