"""Pre-QC criteria in the rendered page: 41 stored PASS show as the Validator's 40, nothing is merged or lost, X and Y
stay apart, internal ids stay with Admin. Backend's data is covered by test_preqc_criteria_parity. Synthetic data only."""
import re

from app import domain as D
from app.services import preqc_present as P
from test_preqc_access import login
from test_preqc_criteria_parity import X, Y, protocol_6178868_like, two  # noqa: F401 — fixtures
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import token  # noqa: F401 — fixture
import pytest

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

PASS_CARD = 'data-preqc-outcome="pass"'


def main_part(html):
    """The opened check only: the history list starts after it."""
    return html.split('id="pq-history"')[0]


def admin_page(people, path):
    with login(people["admin"], D.ADMIN) as c:
        r = c.get(path)
    assert r.status_code == 200
    return r.text


def test_forty_one_passes_render_as_forty_criteria(db, people, item, two):  # noqa: F811
    html = main_part(admin_page(people, f"/preqc/received/{X}"))
    assert html.count(PASS_CARD) == 40 and "წარმატებით შემოწმდა 40" in html
    tally = re.search(r'<span class="pq-tally-n">40</span>', html)
    assert tally is not None


def test_titles_and_categories_come_from_the_catalogue(db, people, item, two):  # noqa: F811
    html = main_part(admin_page(people, f"/preqc/received/{X}"))
    first_pass = next(f for f in protocol_6178868_like() if f["severity"] == "pass")
    title, _ = P.title(first_pass["code"], "pass")
    assert title in html and P.category(first_pass["code"])["label"] in html
    assert "შემოწმება გავლილია" not in html


def test_hidden_records_stay_in_the_technical_part_with_their_reason(db, people, item, two):  # noqa: F811
    html = main_part(admin_page(people, f"/preqc/received/{X}"))
    hidden = html.split(f'id="pq-hidden-{X}"')[1].split("</ul>")[0]
    assert "GIS_CORNER" in hidden and "PASS-ის დროს Validator-ში არ ჩანს" in hidden
    assert "TRANSACTION_SCOPE" in hidden and "კონტექსტური ჩანაწერია" in hidden


def test_every_finding_keeps_its_own_uid(db, people, item, two):  # noqa: F811
    html = main_part(admin_page(people, f"/preqc/received/{X}"))
    cards = re.findall(r'data-preqc-index="\d+" data-preqc-uid="([^"]+)"', html)
    assert len(cards) == len(set(cards)) and all(u.startswith(X + "#") for u in cards)


def test_x_and_y_show_only_their_own_criteria(db, people, item, two):  # noqa: F811
    x, y = main_part(admin_page(people, f"/preqc/received/{X}")), main_part(admin_page(people, f"/preqc/received/{Y}"))
    assert f'data-preqc-uid="{Y}#' not in x and f'data-preqc-uid="{X}#' not in y
    assert x.count(PASS_CARD) == 40 and y.count(PASS_CARD) != 40


def test_other_roles_get_no_internal_ids_or_technical_list(db, people, item, two):  # noqa: F811
    sent_case(db, item)
    with field_client(people) as c:
        r = c.get(f"/preqc/validator/{item.id}")
    assert r.status_code == 200
    for hidden in (X, Y, "data-preqc-uid", "pq-hidden-", "TRANSACTION_SCOPE"):
        assert hidden not in r.text
