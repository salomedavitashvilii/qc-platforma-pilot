"""PASS card on the page: the check's own title and category and code in view, the official defect name only in its details.
Synthetic data only."""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from app.services.preqc_present import present

ROOT = Path(__file__).parents[1]
NAME = "სინთეტიკური ოფიციალური ხარვეზის დასახელება"


def card(severity):
    finding = dict(code="SIG_001", severity=severity, critical=False, advisory=False, official_code="DOC-04", official_title=NAME)
    item = present("pqv1-test", {"findings": [finding]})["items"][0]
    env = Environment(loader=FileSystemLoader(ROOT / "app/templates"), autoescape=True)
    macro = env.get_template("items/_defect.html").module.defect_card
    return str(macro("DOC-04", NAME, "x", outcome=severity, internal_code="SIG_001", item=item)), item


def test_pass_meta_line_holds_category_and_code_but_not_the_defect_name():
    html, item = card("pass")
    meta = html.split('class="pq-pass-meta"', 1)[1].split("</div>", 1)[0]
    assert item["category"]["label"] in meta and "DOC-04" in meta and NAME not in meta
    assert NAME not in html.split("<details", 1)[0]


def test_pass_name_lives_in_the_closed_details_with_its_label():
    html, item = card("pass")
    details = html.split("<details", 1)[1].split("</details>", 1)[0]
    assert " open" not in details.split(">", 1)[0]
    assert NAME in details and item["official"]["label"] in details


def test_every_other_status_shows_its_own_label():
    for severity in ("fail", "warn", "unknown"):
        html, item = card(severity)
        assert item["official"]["label"] in html.split('class="pq-code-row"', 1)[1].split("</span>", 1)[0]
