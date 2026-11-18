# -*- coding: utf-8 -*-
"""განმეორებითი რეკომენდაცია (2026-11-18): ამზომველი + კოდი, ≥ 3 უკვე გაგზავნილი რეკომენდაცია → შენახვის / გაგზავნის
შეტყობინებაში გაფრთხილება „უარყოფითი უნდა გაფორმდეს“. სხვა ამზომველი / სხვა კოდი / უარყოფითი — არ ითვლება; გლობალური
ბანერი — არა. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
from urllib.parse import parse_qs, urlsplit

from app import domain as D
from app.models import DefectCode, QcItemCode
from app.services import repeat_codes as RC
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login


def prior(db, people, n, code="GEO-01", verdict=D.RECOMMENDATION, surveyors=("sv",)):
    it = make_item(db, people, f"66100{n:02d}", f"r{n}", surveyors=surveyors)
    it.verdict, it.first_sent_at, it.state = verdict, dt.datetime(2026, 11, 1), D.CLOSED
    db.add(QcItemCode(item_id=it.id, code=code))
    db.commit()


def save(db, people, cur, verdict=D.RECOMMENDATION, codes="GEO-01"):
    r = login(people["op"], D.QC_OPERATOR).post(
        f"/items/{cur.id}/action", headers=ORIGIN, follow_redirects=False,
        data={"action": "save_review", "version": cur.version, "verdict": verdict, "qc_comment": "შენიშვნა",
              "codes": codes})
    return parse_qs(urlsplit(r.headers["location"]).query).get("ok", [""])[0]


def setup(db):
    for c in ("GEO-01", "GEO-02"):
        db.add(DefectCode(code=c, name=c, group="g", severity="Minor"))
    db.commit()


def test_three_prior_recommendations_same_surveyor_same_code_warns(db, people):
    setup(db)
    for n in range(3):
        prior(db, people, n)
    cur = make_item(db, people, "6610099", "r99", surveyors=("sv",))
    msg = save(db, people, cur)
    assert "უარყოფითი ხარვეზი" in msg and "GEO-01 — 3" in msg
    hits = RC.recommendation_repeats(db, cur)
    assert hits == [{"surveyor_id": people["sv"].id, "code": "GEO-01", "count": 3}]


def test_two_prior_other_surveyor_other_code_and_negative_do_not_count(db, people):
    setup(db)
    prior(db, people, 0)
    prior(db, people, 1)                                               # 2 — ზღვარს ქვემოთ
    prior(db, people, 2, surveyors=("sv2",))                           # სხვა ამზომველი
    prior(db, people, 3, code="GEO-02")                                # სხვა კოდი
    prior(db, people, 4, verdict=D.NEGATIVE)                           # უარყოფითი — რეკომენდაცია არ არის
    cur = make_item(db, people, "6610098", "r98", surveyors=("sv",))
    assert "უარყოფითი ხარვეზი" not in save(db, people, cur)
    assert RC.recommendation_repeats(db, cur) == []


def test_only_on_recommendation_verdict_and_no_global_banner(db, people):
    setup(db)
    for n in range(3):
        prior(db, people, n)
    cur = make_item(db, people, "6610097", "r97", surveyors=("sv",))
    assert "უარყოფითი ხარვეზი" not in save(db, people, cur, verdict=D.NEGATIVE)     # უარყოფითის შენახვისას — არა
    page = login(people["op"], D.QC_OPERATOR).get(f"/items/{cur.id}").text
    assert "უარყოფითი ხარვეზი" not in page                                           # გვერდზე ბანერი არ ჩნდება


def test_form_gets_code_map_before_sending_only_for_operator(db, people):
    """გაგზავნამდე: ფორმას გადაეცემა {კოდი: რაოდენობა ≥ 3} (მხოლოდ ამ ოქმის ამზომველი); app.js კოდის არჩევისას აჩვენებს."""
    import json
    import re
    setup(db)
    for n in range(3):
        prior(db, people, n)
    prior(db, people, 7, code="GEO-02")                                # 1 — ზღვარს ქვემოთ
    cur = make_item(db, people, "6610096", "r96", surveyors=("sv",))
    r = login(people["op"], D.QC_OPERATOR).get(f"/items/{cur.id}")
    assert r.context["rec_repeat"] == {"GEO-01": 3}
    m = re.search(r"data-rec-repeat='([^']*)'", r.text)
    assert m and json.loads(m.group(1)) == {"GEO-01": 3} and 'id="rec-repeat-warn"' in r.text
    assert login(people["qcm"], D.QC_MANAGER).get(f"/items/{cur.id}").context["rec_repeat"] == {}
