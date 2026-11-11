# -*- coding: utf-8 -*-
"""Admin · Pre-QC suspicious findings: the UI over the real Backend route and data (preqc_review). Synthetic data only."""
import re

import pytest

from app import domain as D
from test_preqc_access import login
from test_preqc_review import HIDDEN_A, SAME, approve, case, original, reject  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("preqc_case_refs")
PAGE = "/admin/preqc-suspicious"


def cards(html):
    return re.findall(r'<article class="card pq-sus" id="sus-([^"]+)" data-sus-status="(\w+)"', html)


def test_pending_tab_real_rows_forms_and_tab(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(PAGE).text
    found = cards(html)
    assert found and all(s == "pending" for _, s in found)
    assert f"{case}.0" in {i for i, _ in found} and f"{case}.4" not in {i for i, _ in found}     # DISABLED not listed
    assert f'action="{PAGE}/{case}.0/approve"' in html and f'action="{PAGE}/{case}.0/reject"' in html
    assert html.count('name="version" value="0"') == 2 * len(found)
    assert f'>{original(db, case, 0)}</textarea>' in html                                       # original pre-filled
    assert f'class="wtab active" href="{PAGE}"' in html                                          # Admin nav tab is live
    assert 'aria-current="page"' in html and HIDDEN_A in html                                    # evidence (official title)


def test_approve_edit_then_tabs_history_error_and_reload(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        loc = approve(c, case, 0, text="ატვირთეთ <ფოტო>").headers["location"]
        page = c.get(loc).text
        assert "notice ok" in page and f"sus-{case}.0" not in page                               # left the pending tab
        stale = c.get(approve(c, case, 0, text="მეორედ").headers["location"]).text                # double click
        assert "notice err" in stale and "უკვე გადაწყვეტილია" in stale
        done = c.get(PAGE + "?status=approved").text
        again = c.get(PAGE + "?status=approved").text                                            # survives a reload
        assert reject(c, case, 2, reason="ცრუ <b>").status_code == 303
        rej = c.get(PAGE + "?status=rejected").text
    assert cards(done) == [(f"{case}.0", "approved")] and cards(again) == cards(done)
    assert "ამზომველი ხედავს" in done and "ატვირთეთ &lt;ფოტო&gt;" in done and "<ფოტო>" not in done
    assert "ორიგინალი ტექსტი" in done and "გადაწყვეტილების ისტორია (3)" in done and "/approve" not in done
    assert people["admin"].full_name in done
    assert cards(rej) == [(f"{case}.2", "rejected")] and "ცრუ &lt;b&gt;" in rej and "უარყოფის მიზეზი" in rej
    with login(people["sv"], D.SURVEYOR) as c:
        sv = c.get(f"/preqc/validator/{item.id}").text
    assert 'data-preqc-review>ატვირთეთ &lt;ფოტო&gt;</p>' in sv                                   # surveyor card


def test_field_roles_get_no_page_and_no_tab(db, people, item, case):
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("qcm", D.QC_MANAGER)):
        with login(people[who], role) as c:
            assert c.get(PAGE).status_code == 403
            assert c.post(f"{PAGE}/{case}.0/approve", data={"version": 0, "text": "x"}, headers=SAME,
                          follow_redirects=False).status_code == 403
            assert "საეჭვო ხარვეზები" not in c.get("/").text
