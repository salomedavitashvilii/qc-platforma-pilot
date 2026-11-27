"""T-058 (UI): ოქმის გვერდზე „ოქმების რაოდენობა“ და „ოქმების ნომრები“ — route context `source_protocols` (Backend,
protocol_meta.for_item, e537847 — სრული სია). სინთეზური მონაცემი."""
import datetime as dt
import re
from html import unescape

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.models import SourceProtocolNumber, SourceProtocolSet
from app.main import app
from app.services import cad_guard as G
from conftest import make_item, make_user

CAD = "202.51.12.40.001.001"


def clean(text):
    return re.sub(r"\s+,", ",", " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split()))


def client(user, role):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": user.id, "role": role},
               headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    return c


def add_set(db, cad, nums, system="REGFIELDALL"):
    now = dt.datetime(2026, 11, 25, 1, 0)
    s = SourceProtocolSet(source_system=system, cad_key=G.norm_code(cad), snapshot="synthetic.gdb", snapshot_at=now,
                          version=1, checksum="synthetic", protocol_count=len(nums), updated_at=now)
    db.add(s)
    db.flush()
    db.add_all(SourceProtocolNumber(set_id=s.id, protocol_id=n) for n in nums)
    db.commit()


@pytest.fixture()
def world(db):
    p = {k: make_user(db, f"Synthetic {k}", r, email=f"{k}@example.com")
         for k, r in [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN), ("sv", D.SURVEYOR),
                      ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)]}
    p["sv2"] = make_user(db, "Synthetic second", D.SURVEYOR)
    db.commit()
    item = make_item(db, p, protocol="251064", cad=CAD)
    item.state, item.verdict = D.AWAITING_FIELD, D.NEGATIVE          # ველზე გაგზავნილი — ყველა როლს უჩანს
    item.checked_at = item.first_sent_at = dt.datetime(2026, 11, 20, 10, 0)
    db.commit()
    return p, item


@pytest.mark.parametrize("who,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN),
                                      ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)])
def test_count_and_numbers_same_for_every_role(db, world, who, role):
    p, item = world
    add_set(db, CAD, ["250061", "251064"])
    with client(p[who], role) as c:
        r = c.get(f"/items/{item.id}")
    assert r.status_code == 200
    t = clean(r.text)
    assert "ოქმების რაოდენობა 2" in t and "ოქმების ნომრები 250061, 251064" in t
    assert 'data-copy="250061, 251064"' in r.text and "qo-cad-copy" in r.text      # კოდის კოპირება რჩება
    assert '<span class="qo-pn-n is-cur" title="მიმდინარე ოქმი">251064</span>' in r.text
    assert "qo-pn-more" not in r.text                                              # მოკლე სია — ჩაკეცვის გარეშე
    if role in D.FIELD_ROLES:
        assert "QC ოპერატორი" not in t


def full_list(html):
    return html.split('class="qo-pn-all', 1)[1].split("</ol>", 1)[0]


def test_long_list_inline_six_full_list_collapsed(db, world):
    p, item = world
    nums = [str(250000 + k) for k in range(40)] + ["251064"]
    add_set(db, CAD, nums)
    with client(p["admin"], D.ADMIN) as c:
        r = c.get(f"/items/{item.id}")
    head = r.text.split('class="qo-pn-list', 1)[1].split("</span></span>", 1)[0]
    assert head.count("qo-pn-n") == 6
    assert "სრული სია (41)" in clean(r.text)
    assert full_list(r.text).count("<li") == 41 and 'class="is-cur"' in full_list(r.text)
    assert "qo-pn-rest" not in r.text


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("sv", D.SURVEYOR)])
def test_over_200_first_200_then_plus_n_reveals_rest(db, world, who, role):
    """route context (e537847) სრულ სიას აწვდის: პირველი 200 ბადეში, დანარჩენი — „+N — დანარჩენის ჩვენება“ (იმავე უფლებით)."""
    p, item = world
    nums = [str(250000 + k) for k in range(250)]
    add_set(db, CAD, nums)
    with client(p[who], role) as c:
        r = c.get(f"/items/{item.id}")
    t = clean(r.text)
    assert "ოქმების რაოდენობა 250" in t and "სრული სია (250)" in t and "+50 — დანარჩენის ჩვენება" in t
    assert full_list(r.text).count("<li") == 200
    rest = r.text.split('class="qo-pn-rest"', 1)[1].split("</ol>", 1)[0]
    assert rest.count("<li") == 50 and ">250249<" in rest and 'start="201"' in rest
    assert f'data-copy="{", ".join(nums)}"' in r.text                          # კოპირება — მთელი სია
    assert "qo-pn-unseen" not in r.text


def test_no_source_data_hides_rows(db, world):
    p, item = world
    add_set(db, "202.51.12.40.001.999", ["250061", "250062"])      # სხვა კოდი
    add_set(db, CAD, ["250061", "251064"], system="OTHER")          # სხვა სისტემა
    with client(p["coord"], D.COORDINATOR) as c:
        r = c.get(f"/items/{item.id}")
    assert r.status_code == 200
    assert "ოქმების რაოდენობა" not in r.text and "ოქმების ნომრები" not in r.text
