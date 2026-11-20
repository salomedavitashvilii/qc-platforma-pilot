# -*- coding: utf-8 -*-
"""მონაცვლეობები — მენიუ და გვერდი (2026-11-19): ბმული „მონაცვლეობები“ („მართვა და ანალიზი“) — ადმინს, QC მენეჯერს,
საველე მენეჯერს; სხვა როლებს და მონაცვლის რეჟიმში — არა; გვერდი: ფორმა / მოქმედი / დასრულებული, უფლებები უცვლელი."""
import datetime as dt

from app import domain as D
from app.models import Team, TeamMember
from app.services import deputies as DP
from tests.test_workflow_2026_11 import ORIGIN, login

LINK = 'href="/deputies"'


def test_menu_link_only_for_managers_and_admin(db, people):
    for who, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("mgr", D.FIELD_MANAGER)):
        assert LINK in login(people[who], role).get("/").text, who
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)):
        assert LINK not in login(people[who], role).get("/").text, who


def test_page_sections_and_deputy_mode_hides_link(db, people):
    t = Team(name="გუნდი", manager_id=people["mgr"].id, kind="field", active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=people["sv"].id))
    db.commit()
    now = dt.datetime.now()
    DP.create(db, people["mgr"], D.FIELD_MANAGER, D.FIELD_MANAGER, people["mgr"].id, people["sv"].id,
              now - dt.timedelta(hours=1), now + dt.timedelta(days=3))
    db.commit()
    html = login(people["mgr"], D.FIELD_MANAGER).get("/deputies").text
    assert "ახალი მონაცვლე" in html and "მოქმედი და მომავალი" in html and 'class="chip c-green">მოქმედი' in html
    assert 'name="starts_at" required' in html and 'name="ends_at" required' in html and "მაქს. 30 დღე" in html
    a = login(people["admin"], D.ADMIN).get("/deputies").text
    # 2026-11-20: ერთი ფორმა, ადმინი ტიპს ირჩევს (fac0613) — ორივე ტიპი გამიჯნულია fieldset-ებით
    assert a.count('class="dp-form"') == 1 and a.count('name="kind"') == 2 and a.count('class="dp-kindset"') == 2
    s = login(people["sv"], D.SURVEYOR)
    s.post("/role", data={"role": D.FIELD_MANAGER}, headers=ORIGIN)
    page = s.get("/").text
    assert LINK not in page and "(მონაცვლე)" in page                                      # მონაცვლის რეჟიმში ბმული — არა
    assert 'class="dp-form"' not in s.get("/deputies").text                                # და ფორმა — არა
