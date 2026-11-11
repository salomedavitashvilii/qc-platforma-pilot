# -*- coding: utf-8 -*-
"""კოდების მიხედვით QC მენეჯერის გადაწყვეტილება სტატისტიკაში. მხოლოდ გამოგონილი მონაცემი.
- უარყოფილი კოდი „დადასტურებული ხარვეზების“ სტატისტიკაში არ ითვლება (კოდების განაწილება, კრიტიკული);
- შერეული → ოპერატორის ნაწილობრივი შეცდომა ცალკე; „ველი მართალია“ და „შეცდომა სულ“ უცვლელია;
- ბოლო გადაწყვეტილება ერთიანი → არაფერი გამოირიცხება; qc_item_codes და ისტორია არ იცვლება."""
from app import domain as D
from app.models import DefectCode, QcItem, QcItemCode
from app.security import Ctx
from app.services import stats as S
from test_preqc_access import login
from test_qcm_code_decisions import disputed, post, qcm_events


def codes_count(db, people):
    return {r["code"]: r["count"] for r in S.codes(db, Ctx(people["qcm"], D.QC_MANAGER), {}) if r["count"]}


def restricted_row(db, people):
    rows = S.restricted(db, Ctx(people["qcm"], D.QC_MANAGER), {})["qc_errors"]
    return next(r for r in rows if r["id"] == people["op"].id)


def decide(db, people, iid, **codes):
    extra = {"confirm_field_right": "on"} if all(v == "field_right" for v in codes.values()) else {}
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = post(c, db, iid, action="qcm_codes", comment="ახსნა", **{f"code__{k}": v for k, v in codes.items()}, **extra)
    assert "ok=" in r.headers["location"], r.headers["location"]


def test_rejected_code_leaves_code_stats_and_partial_error_is_separate(db, people):
    a = disputed(db, people, "7900001", codes=["ATR-04", "SLR-03"])
    disputed(db, people, "7900002", codes=["ATR-04", "SLR-03"])
    assert codes_count(db, people) == {"ATR-04": 2, "SLR-03": 2}
    before = restricted_row(db, people)
    decide(db, people, a, **{"SLR-03": "field_right", "ATR-04": "stand"})
    assert codes_count(db, people) == {"ATR-04": 2, "SLR-03": 1}                 # SLR-03 of item a not counted
    r = restricted_row(db, people)
    assert r["qc_partial_errors"] == 1 and r["qc_errors"] == before["qc_errors"] == 0
    assert r["errors_total"] == before["errors_total"]                           # whole item is not an operator error
    db.expire_all()
    assert sorted(c.code for c in db.get(QcItem, a).codes) == ["ATR-04", "SLR-03"]   # original codes kept


def test_all_rejected_is_the_old_operator_error_not_partial(db, people):
    a = disputed(db, people, "7900003", codes=["ATR-04", "SLR-03"])
    decide(db, people, a, **{"SLR-03": "field_right", "ATR-04": "field_right"})
    r = restricted_row(db, people)
    assert r["qc_errors"] == 1 and r["qc_partial_errors"] == 0
    assert codes_count(db, people) == {}                                          # positive item: no defect counted


def test_critical_counts_only_confirmed_codes(db, people):
    db.add_all([DefectCode(code="SLR-03", name="x", group="g", severity="Critical"),
                DefectCode(code="SLR-02", name="y", group="g", severity="Major")])
    db.commit()
    a = disputed(db, people, "7900004", codes=["SLR-02", "SLR-03"])
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    assert S.kpi(db, ctx, {})["critical"] == 1
    decide(db, people, a, **{"SLR-03": "field_right", "SLR-02": "stand"})
    k = S.kpi(db, ctx, {})
    assert k["critical"] == 0 and k["negative"] == 1                              # still a defect (SLR-02), not critical


def test_a_later_unified_decision_restores_the_codes(db, people):
    a = disputed(db, people, "7900005", codes=["ATR-04", "SLR-03"])
    decide(db, people, a, **{"SLR-03": "field_right", "ATR-04": "stand"})
    assert codes_count(db, people) == {"ATR-04": 1}
    db.expire_all()
    i = db.get(QcItem, a)
    i.state = D.AWAITING_QCM                                                      # a new dispute round (synthetic)
    db.commit()
    with login(people["qcm"], D.QC_MANAGER) as c:
        assert "ok=" in post(c, db, a, action="qcm_stand", comment="მთლიანი ხარვეზი რჩება").headers["location"]
    assert codes_count(db, people) == {"ATR-04": 1, "SLR-03": 1}
    assert restricted_row(db, people)["qc_partial_errors"] == 0
    assert [e.action for e in qcm_events(db, a)] == ["qcm_stand", "qcm_stand"]    # history keeps both rounds


def test_old_records_are_counted_as_before(db, people):
    disputed(db, people, "7900006", codes=["ATR-04"])
    db.add(QcItemCode(item_id=disputed(db, people, "7900007", codes=[]), code="SLR-03", source="legacy"))
    db.commit()
    assert codes_count(db, people) == {"ATR-04": 1, "SLR-03": 1}
    assert restricted_row(db, people)["qc_partial_errors"] == 0


def test_code_group_and_severity_filters_skip_rejected_codes(db, people):
    """Codex QA P1 (f8ba8fe): code=SLR-03 ფილტრი უარყოფის შემდეგ checked=1-ს აბრუნებდა."""
    db.add_all([DefectCode(code="SLR-03", name="x", group="g-slr", severity="Critical"),
                DefectCode(code="ATR-04", name="y", group="g-atr", severity="Major")])
    db.commit()
    a = disputed(db, people, "7900008", codes=["ATR-04", "SLR-03"])
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    checked = lambda **flt: S.kpi(db, ctx, flt)["checked"]
    rejected = {"code": "SLR-03"}, {"group": "g-slr"}, {"severity": "Critical"}
    kept = {"code": "ATR-04"}, {"group": "g-atr"}, {"severity": "Major"}
    assert [checked(**x) for x in rejected + kept] == [1] * 6
    decide(db, people, a, **{"SLR-03": "field_right", "ATR-04": "stand"})
    assert [checked(**x) for x in rejected] == [0, 0, 0]
    assert [checked(**x) for x in kept] == [1, 1, 1] and checked() == 1
    assert codes_count(db, people) == {"ATR-04": 1}
    restored = decide_unified_again(db, people, a)
    assert [checked(**x) for x in rejected] == [1, 1, 1] and restored


def decide_unified_again(db, people, iid):
    db.expire_all()
    db.get(QcItem, iid).state = D.AWAITING_QCM                                    # a new dispute round (synthetic)
    db.commit()
    with login(people["qcm"], D.QC_MANAGER) as c:
        return "ok=" in post(c, db, iid, action="qcm_stand", comment="მთლიანი ხარვეზი რჩება").headers["location"]
