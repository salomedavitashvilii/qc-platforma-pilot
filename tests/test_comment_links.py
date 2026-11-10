"""QC comment links: http(s) URLs become clickable only on display; the stored text is never changed. Synthetic data."""
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import QcItem
from app.templating import linkify
from conftest import make_item

A, B = "https://drive.google.com/file/d/SYNTHETIC_1/view?usp=sharing&x=1", "http://example.com/a(b)"


def test_several_links_rest_of_text_unchanged_and_safe():
    text = f'ნახეთ: {A}, ასევე ({B}).\n<script>alert(1)</script> javascript:alert(1) "x" https://'
    html = str(linkify(text))
    assert html.count('target="_blank" rel="noopener noreferrer"') == 2
    assert f'href="{A.replace("&", "&amp;")}"' in html and f'href="{B}"' in html          # & escaped, (b) kept
    assert "</a>, ასევე (" in html and "</a>).\n" in html                                 # trailing , ) . stay text
    assert "<script>" not in html and "&lt;script&gt;" in html and "&#34;x&#34;" in html
    assert 'href="javascript' not in html and html.endswith("https://")                   # bare scheme is not a link
    assert linkify(None) == "" and str(linkify("ბმულის გარეშე")) == "ბმულის გარეშე"


def test_quotes_cannot_break_out_of_the_attribute():
    html = str(linkify('https://example.com/"onmouseover="alert(1) https://example.com/<b>'))
    assert 'onmouseover="' not in html and "<b>" not in html


def test_existing_comment_is_shown_as_link_and_stored_text_untouched(db, people):
    item = make_item(db, people)
    item.qc_comment = f"ხარვეზი, ფოტო: {A}"
    item.verdict, item.state = D.NEGATIVE, D.AWAITING_FIELD
    db.commit()
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": people["admin"].id, "role": D.ADMIN},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    html = c.get(f"/items/{item.id}").text
    assert f'<a class="text-link" href="{A.replace("&", "&amp;")}" target="_blank" rel="noopener noreferrer">' in html
    db.expire_all()
    assert db.get(QcItem, item.id).qc_comment == f"ხარვეზი, ფოტო: {A}"
