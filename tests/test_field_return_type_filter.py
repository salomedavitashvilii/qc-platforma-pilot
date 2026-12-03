# -*- coding: utf-8 -*-
"""2026-11-20: „ველის შემთხვევები“ — „დაბრუნების ტიპი“ (rtype) სისტემური / სპორადული ჩანართებზე. მხოლოდ კითხვა;
უფლებები — იგივე; სხვა ფილტრებთან, pagination-თან და URL-თან ერთად. გამოგონილი მონაცემი."""
import datetime as dt
import re

from app import domain as D
from app.models import QcEvent
from app.routes.field import MIGRATION_TAG
from conftest import make_item
from tests.test_preqc_access import login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

NOW = dt.datetime(2026, 11, 20, 10, 0)


def item(db, people, proto, mr, tag=None, reverted=False, managers=("mgr",)):
    i = make_item(db, people, protocol=proto, cad=f"202.51.12.40.{proto[-3:]}.001", managers=managers)
    i.state, i.verdict, i.manager_required = D.AWAITING_FIELD, D.NEGATIVE, mr
    i.first_sent_at = i.sent_at = NOW
    if tag:
        db.add(QcEvent(item_id=i.id, at=NOW, actor_role="system", action="state_migrated",
                       from_state=D.RETURNED_TO_MANAGER, to_state=D.AWAITING_FIELD,
                       data={"migration": "returned_to_manager", "tag": tag, "prev": {}}))
    if reverted:
        db.add(QcEvent(item_id=i.id, at=NOW, actor_role="system", action="state_migration_reverted",
                       data={"tag": tag}))
    db.commit()
    return i


def protos(html):
    return {p for p in row_protos(html) if p.startswith("79")}


def seed(db, people):
    item(db, people, "7990001", True)                                   # მენეჯერის ჩართულობით
    item(db, people, "7990002", False)                                  # ჩვეულებრივი
    item(db, people, "7990003", True, tag=MIGRATION_TAG)                # მიგრირებული
    item(db, people, "7990004", True, tag="0000000000000000")           # სხვა tag — არა
    item(db, people, "7990005", True, tag=MIGRATION_TAG, reverted=True)  # უკან დაბრუნებული — არა
    item(db, people, "7990006", True, tag=MIGRATION_TAG, managers=("mgr2",))   # სხვა გუნდის — mgr-ს არ უჩანს


def test_each_return_type(db, people):
    seed(db, people)
    c = login(people["mgr"], D.FIELD_MANAGER)
    get = lambda q: protos(c.get(f"/field?tab=systematic{q}").text)
    assert get("") == {"7990001", "7990002", "7990003", "7990004", "7990005"}
    assert get("&rtype=manager") == {"7990001", "7990003", "7990004", "7990005"}
    assert get("&rtype=plain") == {"7990002"}
    assert get("&rtype=migrated") == {"7990003"}
    assert get("&rtype=bogus") == get("")                                 # უცნობი → ყველა


def test_visibility_unchanged_and_combines_with_filters(db, people):
    seed(db, people)
    assert protos(login(people["mgr2"], D.FIELD_MANAGER).get("/field?tab=systematic&rtype=migrated").text) == {"7990006"}
    assert protos(login(people["other"], D.SURVEYOR).get("/field?tab=systematic&rtype=migrated").text) == set()
    c = login(people["mgr"], D.FIELD_MANAGER)
    assert protos(c.get("/field?tab=systematic&rtype=manager&protocol=7990003").text) == {"7990003"}
    assert protos(c.get("/field?tab=systematic&rtype=plain&protocol=7990003").text) == set()
    assert protos(c.get("/field?tab=sporadic&rtype=migrated").text) == set()   # სპორადული — kind-ის ფილტრი რჩება


def test_pagination_total_and_url_kept(db, people):
    for n in range(25):                                                   # 13 manager_required + 12 ჩვეულებრივი
        item(db, people, f"79901{n:02d}", n % 2 == 0)
    c = login(people["mgr"], D.FIELD_MANAGER)
    r1 = c.get("/field?tab=systematic&rtype=manager&per=10").text
    r3 = c.get("/field?tab=systematic&rtype=manager&per=10&page=2").text
    assert "13 შემთხვევა" in r1 and "12 შემთხვევა" in c.get("/field?tab=systematic&rtype=plain").text
    assert len(protos(r1)) == 10 and len(protos(r3)) == 3 and not protos(r1) & protos(r3)
    assert all(int(p[-2:]) % 2 == 0 for p in protos(r1) | protos(r3))
    assert "rtype=manager" in r1 and 'value="manager" selected' in r1      # pager / ბმული ინარჩუნებს არჩევანს
