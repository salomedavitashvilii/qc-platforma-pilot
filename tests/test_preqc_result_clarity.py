"""Pre-QC result page: what the Validator says stays visible but is never presented as more than it is.
Synthetic data only."""
from pathlib import Path

import pytest

from app import domain as D
from app.templating import tbilisi_dt
from conftest import make_item
from test_preqc_access import login
from test_preqc_ui_marks import BLOCK_MARK, UNLINKED_MARK, UNLINKED_PROTOCOL, payload, receive_all, validator_rows
from test_preqc_ingest import sent_case

SCOPE_MARK = 'class="tag pq-score-scope"'
NOT_GOOD = "ამ ოქმზე 100/100 კარგ შედეგს არ ნიშნავს"
ALWAYS = "ქულა მხოლოდ Validator-ის შეწონილ შიდა წესებს ასახავს"


def finding(code, severity, official_code=None, official_title=None, critical=False, advisory=False):
    return dict(code=code, severity=severity, critical=critical, advisory=advisory,
                official_code=official_code, official_title=official_title)


def detail(people, p):
    with login(people["admin"], D.ADMIN) as c:
        return c.get("/preqc/received/" + p["validation_id"]).text


def snapshot(n=1, status="fail", score=100, blocking=True, counts=(1, 0, 0), findings=None, gis="partial", f2=True):
    p = payload(n, UNLINKED_PROTOCOL, status, score, blocking, counts)
    p["findings"] = [finding("REPORT_FIELD", "fail", "PRC-01", "განმეორებითი აზომვა", critical=True)] if findings is None else findings
    p["gis"] = dict(status=gis, fail_codes=[], warn_codes=["GIS_OVERLAP"], unknown_codes=["GIS_GAP"])
    p["f2"] = dict(present=f2)
    return p


@pytest.mark.parametrize("status,score,blocking,misleading", [
    ("fail", 100, True, True),
    ("fail", 100, False, True),
    ("warn", 100, True, True),
    ("fail", 99, True, False),
    ("fail", 40, True, False),
    ("pass", 100, False, False),
    ("warn", 100, False, False),
])
def test_top_score_next_to_fail_is_shown_with_the_right_explanation(db, people, status, score, blocking, misleading):
    p = snapshot(status=status, score=score, blocking=blocking)
    receive_all(db, p)
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    row = rows[UNLINKED_PROTOCOL]
    html = detail(people, p)
    assert f"{score}/100" in row and f"{score}/100" in html
    assert (SCOPE_MARK in row) is misleading and (SCOPE_MARK in html) is misleading
    assert (NOT_GOOD in html) is misleading and NOT_GOOD not in row
    assert ALWAYS in html and ALWAYS not in row
    assert "ქულა მოწმდება" not in html and "ქულა მოწმდება" not in row


def test_blocking_is_named_as_validators_and_separate_from_official_decision(db, people):
    p = snapshot()
    receive_all(db, p)
    html = detail(people, p)
    assert BLOCK_MARK in html and "Validator-ის ბლოკირება" in html
    assert "ოფიციალური QC გადაწყვეტილება</dt>" in html
    assert "ოფიციალურ QC შეფასებას არ ცვლის" in html


def test_blocking_lists_critical_fail_rules_only(db, people):
    p = snapshot(counts=(3, 1, 0), findings=[finding("REPORT_FIELD", "fail", "PRC-01", "განმეორებითი აზომვა", critical=True),
                                             finding("F2_RULE", "fail", critical=True),
                                             finding("PHOTO_TAG", "fail"),
                                             finding("GIS_OVERLAP", "warn", critical=True)])
    receive_all(db, p)
    html = detail(people, p)
    rules = html.split("ბლოკირების წესები (კრიტიკული FAIL):", 1)[1].split("</div>", 1)[0]
    assert "<code>PRC-01</code>" in rules and "Validator-ის წესი REPORT_FIELD" in rules and "<code>F2_RULE</code>" in rules
    assert "PHOTO_TAG" not in rules and "GIS_OVERLAP" not in rules
    assert "Validator-ის Hard Gate" in html and "ოფიციალურ QC პროცესს არ ცვლის და არ აჩერებს" in html
    assert "ავტომატურად არ აჩერებს" not in html


def test_blocking_rules_absent_without_blocking(db, people):
    p = snapshot(status="warn", score=82, blocking=False, counts=(0, 1, 0), findings=[finding("GIS_OVERLAP", "warn")])
    receive_all(db, p)
    html = detail(people, p)
    assert "ბლოკირების წესები (კრიტიკული FAIL):" not in html and "Validator-ის Hard Gate" not in html


@pytest.mark.parametrize("cases,text", [
    (1, "ოქმის ნომრით ემთხვევა"),
    (2, "ამ ნომრით 2 შემთხვევაა — ავტომატურად არ მიება, საჭიროა ხელით დადასტურება"),
    (0, "ამ ნომრით ოქმი QC-ში იმპორტირებული არ არის"),
])
def test_detail_uses_contract_link_text(db, people, cases, text):
    for n in range(cases):
        make_item(db, people, protocol=UNLINKED_PROTOCOL, cad=f"synthetic-case-{n}")
    p = snapshot()
    receive_all(db, p)
    html = detail(people, p)
    assert text in html
    assert ("დაუკავშირებელი ოქმი." in html) is (cases != 1)
    assert ("ხელით დადასტურებული არ არის" in html) is (cases == 1)


def test_official_code_and_internal_rule_are_labelled_separately(db, people):
    p = snapshot(counts=(2, 0, 0), findings=[finding("REPORT_FIELD", "fail", "PRC-01", "განმეორებითი აზომვა"),
                                             finding("F2_SIGNATURE", "fail")])
    receive_all(db, p)
    html = detail(people, p)
    mapped, bare = html.split('data-preqc-outcome="fail"')[1:3]
    assert '<span class="code">PRC-01</span>' in mapped and '<span class="pq-rule">REPORT_FIELD</span>' in mapped
    assert "არ არის მიკუთვნებული" not in mapped
    assert "არ არის მიკუთვნებული" in bare and '<span class="pq-rule">F2_SIGNATURE</span>' in bare
    assert 'class="code">F2_SIGNATURE' not in bare                 # internal rule never looks like an official code


@pytest.mark.parametrize("raw,label", [("partial", "ნაწილობრივ შემოწმდა"), ("unavailable", "ვერ შემოწმდა (GIS მიუწვდომელი)"),
                                       ("not_run", "არ ჩატარებულა"), ("checked", "შემოწმებულია")])
def test_gis_status_is_georgian_only(db, people, raw, label):
    p = snapshot(gis=raw)
    receive_all(db, p)
    html = detail(people, p)
    gis = html.split("GIS შემოწმება</dt>", 1)[1].split("</dd>", 1)[0]
    assert label in gis and f"({raw})" not in gis and raw not in gis
    assert "<code>GIS_OVERLAP</code>" in gis and "<code>GIS_GAP</code>" in gis


@pytest.mark.parametrize("present,label", [(True, "არსებობს"), (False, "არ არის")])
def test_f2_presence_does_not_claim_correctness(db, people, present, label):
    p = snapshot(f2=present)
    receive_all(db, p)
    f2 = detail(people, p).split("F2 შენიშვნა</dt>", 1)[1].split("</dd>", 1)[0]
    assert label in f2 and "შინაარსი და ხარისხი აქ არ ფასდება" in f2 and ">კი<" not in f2


def test_unlinked_banner_follows_read_time_link_not_stored_one(db, people):
    p = snapshot()
    receive_all(db, p)
    html = detail(people, p)
    assert UNLINKED_MARK in html and "დაუკავშირებელი ოქმი." in html and "იმპორტირებული არ არის" in html
    make_item(db, people, protocol=UNLINKED_PROTOCOL, cad="synthetic-late-case")      # stored item_id stays empty
    html = detail(people, p)
    assert "დაუკავშირებელი ოქმი." not in html and UNLINKED_MARK not in html


def test_list_gives_short_reason_from_read_time_link(db, people):
    missing, shared = snapshot(1), snapshot(2)
    shared["protocol"]["protocol_number"] = "9999994"
    make_item(db, people, protocol="9999994", cad="synthetic-shared-a")
    make_item(db, people, protocol="9999994", cad="synthetic-shared-b")
    receive_all(db, missing, shared)
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    assert "ამ ნომრით ოქმი QC-ში იმპორტირებული არ არის" in rows[UNLINKED_PROTOCOL]
    assert "ამ ნომრით 2 შემთხვევაა" in rows["9999994"]
    make_item(db, people, protocol=UNLINKED_PROTOCOL, cad="synthetic-late-case")
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    assert UNLINKED_MARK not in rows[UNLINKED_PROTOCOL] and "იმპორტირებული არ არის" not in rows[UNLINKED_PROTOCOL]


def test_menu_and_page_use_the_new_name(db, people):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/preqc").text
    assert "Pre-QC შემოწმებები" in html and "Pre-QC ხარვეზები" not in html


def test_filter_labels_match_backend_contract(db, people):
    with login(people["admin"], D.ADMIN) as c:
        form = c.get("/preqc").text.split('class="filter-form"', 1)[1].split("</form>", 1)[0]
    assert "შემოწმების დღე (თბილისის დროით)" in form and "UTC" not in form
    assert "ასოების ზომას მნიშვნელობა არ აქვს" in form


def test_pass_results_fold_but_failures_stay_open(db, people):
    p = snapshot(findings=[finding("REPORT_FIELD", "fail", "PRC-01", "განმეორებითი აზომვა"), finding("RULE_OK", "pass")])
    receive_all(db, p)
    html = detail(people, p)
    folded = html.split('<details class="edit-box pq-group">', 1)
    assert 'data-preqc-outcome="fail"' in folded[0] and 'data-preqc-outcome="pass"' in folded[1]
    assert "RULE_OK" in folded[1]


def test_count_mismatch_is_reported_not_hidden(db, people):
    mismatch, match = snapshot(1, counts=(3, 0, 0)), snapshot(2, counts=(1, 0, 0))
    match["protocol"]["protocol_number"] = "9999993"
    receive_all(db, mismatch, match)
    assert "ჩამონათვალს არ ემთხვევა" in detail(people, mismatch)
    assert "ჩამონათვალს არ ემთხვევა" not in detail(people, match)


def test_technical_data_is_for_admin_only(db, people, item):
    sent_case(db, item)
    p = payload(1, item.protocol_number, "warn", 82, False, (1, 1, 1))
    receive_all(db, p)
    assert "ტექნიკური მონაცემები" in detail(people, p) and p["validation_id"] in detail(people, p)
    with login(people["mgr"]) as c:
        response = c.get(f"/preqc/validator/{item.id}")
    if response.status_code == 200:                     # Admin-only default on integration answers 404
        assert "ტექნიკური მონაცემები" not in response.text and p["validation_id"] not in response.text
        assert p["source"]["source_id"] not in response.text


@pytest.mark.parametrize("raw,shown", [
    ("2026-11-03T02:30:00+04:00", "03.11.2026 02:30"),
    ("2026-11-02T22:30:00Z", "03.11.2026 02:30"),
    ("2026-11-02T22:30:00z", "03.11.2026 02:30"),
    ("2026-11-03T00:30:00+02:00", "03.11.2026 02:30"),
    ("not-a-date", "not-a-date"),
])
def test_time_is_shown_in_tbilisi(raw, shown):
    assert tbilisi_dt(raw) == shown


def test_list_shows_readable_time_and_keeps_machine_value(db, people):
    p = snapshot()
    receive_all(db, p)
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    assert ">03.11.2026 10:15</time>" in rows[UNLINKED_PROTOCOL]
    assert f'datetime="{p["checked_at"]}"' in rows[UNLINKED_PROTOCOL]


def test_official_defect_card_keeps_its_layout(db, people):
    template = (Path(__file__).parents[1] / "app/templates/items/_defect.html").read_text(encoding="utf-8")
    official = template.split("{%- else -%}", 1)[1]
    assert "sev-{{ severity_class }}" in official and "pq-" not in official and "Validator" not in official


def test_phone_filter_uses_the_shared_toggle():
    static = Path(__file__).parents[1] / "app/static"
    assert ".filter-form > .filters" in (static / "js/app.js").read_text(encoding="utf-8")
    assert ".filter-form > .filters:not(.open) { display: none; }" in (static / "css/app.css").read_text(encoding="utf-8")
