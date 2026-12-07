# -*- coding: utf-8 -*-
"""T-068b (სალომე, 2026-12-03): ოქმების სიებში ოქმის ნომრის ნაცვლად საკადასტრო კოდი (ლურჯი ბმული) + სახეობა
(„სპორ.“ / „სისტ.“); სტრიქონის სხვა ნიშნები და „არ დათანხმებულის“ ღილაკის სვეტი — არა; ოქმის ნომერი — მხოლოდ ოქმის
გვერდზე. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from tests._list_rows import listed
from tests.conftest import make_item
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import disagree


def cell(html, item_id):
    m = re.search(r'data-id="%d"[^>]*>\s*<td[^>]*>(.*?)</td>' % item_id, html, re.S)
    assert m, f"სტრიქონი {item_id} არ ჩანს"
    return m.group(1)


def test_lists_show_cadcode_link_and_kind_not_protocol(db, people):
    it = disagree(db, people, proto="7681001")
    sp = disagree(db, people, proto="7681002")
    sp.kind = D.SPORADIC
    db.commit()
    for who, role, url in (("op", D.QC_OPERATOR, "/qc?tab=all"), ("qcm", D.QC_MANAGER, "/qc?tab=all"),
                           ("qcm", D.QC_MANAGER, "/qc/disagreements?sub=all"), ("op", D.QC_OPERATOR, "/qc/disagreements?sub=all")):
        html = login(people[who], role).get(url).text
        assert listed(html, "7681001") and listed(html, "7681002"), url
        assert ">7681001<" not in html and ">7681002<" not in html and "ოქმი 7681001" not in html, url
        first = cell(html, it.id)
        assert f'class="cad-link"' in first and f">{it.cadcode}</a>" in first, url
        assert "სისტ.</span>" in first and "სპორ.</span>" in cell(html, sp.id), url
        # T-070 #A1/#5: „ოპერატორთან“ ახლა სტატუსის / „ვისთანაას“ ტექსტია — აქ მოწმდება, რომ ნიშანი (tag) არ ბრუნდება
        for tag in ('class="tag tag-warn"', "-ე ჯერ<", ">შენიშვნა<", "ოპერატორთანაა<", "ძველი ცხრილიდან<"):
            assert tag not in html, (url, tag)
        if "disagreements" in url:
            # T-073: „შეტყობინებების“ dialog (ღილაკით „ხელახლა ცდა“) გვერდის შიგთავსის (<main>) გარეთაა — სიის ღილაკი მოწმდება <main>-ში
            main = html[html.index("<main"):html.index("</main>")]
            assert "გადაწყვეტილების მიღება →" not in html and "btn btn-secondary btn-sm" not in main, url
    d = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert "7681001" in d                                                     # ნომერი — ოქმის გვერდზე


def test_field_list_shows_cadcode_link(db, people):
    it = make_item(db, people, protocol="7681011", cad="202.51.12.40.011.001")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="გამოგონილი")
    html = login(people["sv"], D.SURVEYOR).get("/field?tab=systematic").text
    assert listed(html, "7681011") and ">7681011<" not in html
    first = cell(html, it.id)
    assert 'class="cad-link"' in first and f">{it.cadcode}</a>" in first and "სისტ.</span>" in first
    assert 'data-peek="/items/%d"' % it.id in first                          # სწრაფი ნახვა რჩება
