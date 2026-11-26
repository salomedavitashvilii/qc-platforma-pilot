# -*- coding: utf-8 -*-
"""T-046a — Codex-ის P1 მტკიცებულება (NO-GO ac03990 / be7f2ef): D-009 tie-break და D-2–D-5, P1-4, min_visible,
first_sent_at. პროდუქტის კოდი არ იცვლება. ყველა მონაცემი გამოგონილია.

ნაწილი 1 (D-009):
  (ა) test_nontie_matches_reference_any_db_order — არა-თანაბარ შემთხვევებში ახალი `_fill_one` = 57725ae-ის `_fill_one`
      ბლოკების **ნებისმიერი** რიგისთვის (57725ae-ში რიგი = DB-ის დაუზუსტებელი რიგი); RNG-ს stub ჩავარდება, თუ არჩევანი
      ერთზე მეტ კანდიდატს შორის მოხდა (ე.ი. ტოლობა არ არსებობს და შედეგი ცალსახაა).
  (ბ) test_owner_first_equal_blocks_by_block_key, test_equal_blocks_choice_depends_only_on_block_key_and_seed —
      სრულიად თანაბარ კანდიდატებში რიგი = block_key ზრდადობით, ჩასმის რიგი / ოქმის ნომრები / id-ები გავლენას არ ახდენს.
  (გ) იგივე seed + მდგომარეობა → იდენტური შედეგი (parametrize "forward" / "forward_again" / "reverse").
ნაწილი 2 — real refill / give / return DB-ზე; ტესტები 57725ae-ზეც და ახალ კოდზეც ერთნაირად გადის."""
import copy
import datetime as dt
import random
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, DistOperatorState, DistPoolRule, QcItem, Setting
from app.services import pool as P
from test_distribution_api import w  # noqa: F401  (fixture)
from test_pool import block, give_block, pool_rows, pw, upload, visible  # noqa: F401  (fixture pw)


# ═════════════════════════════ ნაწილი 1 (ა): არა-თანაბარი → reference ═════════════════════════════
def _ref_fill_one(op, need, blocks, strata, paused, prio, ratio, credit, give, max_blocks=None):
    """57725ae-ის `_fill_one` სიტყვასიტყვით ((ა) D-3 + (ბ)), DB-ის გარეშე (reference)."""
    total, picked = 0, 0
    for b in list(blocks.values()):
        if need <= 0 or (max_blocks is not None and picked >= max_blocks):
            break
        if b["open"] and b["owners"] == {op} and not P._paused(b, paused) and P._allowed(b, strata):
            r = give(None, list(b["open"]), op)
            P._apply(strata, b, r)
            credit += len(r.given) * ratio
            need -= len(r.given)
            total += len(r.given)
            picked += 1
    tried = set()
    while need > 0 and (max_blocks is None or picked < max_blocks):
        E = [b for k, b in blocks.items() if b["open"] and k not in tried and not b["owners"]
             and not P._paused(b, paused) and P._allowed(b, strata)]
        if not E:
            break
        tier = [b for b in E if P._priority(b, prio)] or [b for b in E if not P._priority(b, prio)]
        S1 = [b for b in tier if len(b["open"]) == 1 and b["total"] == 1]
        M = [b for b in tier if not (len(b["open"]) == 1 and b["total"] == 1)]
        if credit >= 100 and S1:
            b, kind = P.RNG.choice(S1), "single_paid"
        elif M:
            top = max(len(x["open"]) for x in M)
            b, kind = P.RNG.choice([x for x in M if len(x["open"]) == top]), "block"
        elif S1:
            b, kind = P.RNG.choice(S1), "single_free"
        else:
            break
        tried.add(b["block_key"])
        r = give(None, list(b["open"]), op)
        P._apply(strata, b, r)
        if not r.given:
            continue
        if kind == "single_paid":
            credit -= 100
        elif kind == "block":
            credit += len(r.given) * ratio
        else:
            credit = max(0, credit - 100)
        need -= len(r.given)
        total += len(r.given)
        picked += 1
    return total, credit


class _NoTieRNG:
    """არჩევა მხოლოდ ერთადერთ კანდიდატზე — ტოლობა რომ ყოფილიყო, ტესტი ჩავარდებოდა (არა-თანაბრობის გარანტია)."""
    def choice(self, seq):
        assert len(seq) == 1, f"tie: {[b['block_key'] if isinstance(b, dict) else b for b in seq]}"
        return seq[0]


def _nontie_blocks(rnd, op):
    """ზომები (ღია) გლობალურად განსხვავებულია; თითო tier-ში ≤ 1 ცალკეული; op-ის მიბმული ბლოკი ≤ 1 —
    ე.ი. არცერთ ბიჯზე ორი თანაბარი კანდიდატი არ არსებობს. owner-first, priority, paid single, ზომა, ფენა — ყველა ერევა."""
    blocks, nid = {}, 0
    sizes = rnd.sample(range(2, 80), rnd.randint(1, 30))
    zones = ["Z0", "Z1", "Z2"]
    specs = [("M", n) for n in sizes] + [("S", 1) for _ in range(rnd.randint(0, 1))]   # ≤ 1 ცალკეული
    rnd.shuffle(specs)
    own_left = 1
    for bi, (kind, n) in enumerate(specs):
        bk = f"202.{bi // 10:02d}.{bi % 10:02d}.01.{bi:03d}"
        zone, assigned = rnd.choice(zones), (0 if kind == "S" else rnd.choice([0, 0, 1, 3]))
        ids = list(range(nid, nid + n))
        nid += n
        mgr = rnd.choice([1, 2])
        owners = set()
        if kind == "M" and own_left and rnd.random() < 0.15:
            owners, own_left = {op}, 0
        elif kind == "M" and rnd.random() < 0.1:
            owners = {op + 1}                              # სხვისი მიბმული — (ბ)-ში არ მონაწილეობს
        b = {"block_key": bk, "zone": zone, "sector": rnd.choice([None, "S1", "S2"]), "open": ids,
             "assigned": assigned, "managers": {mgr}, "manager_id": mgr, "mission_id": None, "mission_name": None,
             "total": n + assigned, "owners": owners}
        b["stratum"] = (None, zone, mgr)
        blocks[bk] = b
    pct = {s: rnd.choice([0, 30, 50, 100, 100]) for s in sorted({b["stratum"] for b in blocks.values()}, key=repr)}
    for b in blocks.values():
        b["pct"] = pct[b["stratum"]]
    return blocks


def _give_removing(db, ids, op, *a, **k):
    return P.GiveResult([i for i in ids if i % 7 != 3], [i for i in ids if i % 7 == 3])   # P1-4: ნაწილი removed


@pytest.mark.parametrize("seed", range(300))
def test_nontie_matches_reference_any_db_order(monkeypatch, seed):
    """D-009 (ა): არა-თანაბარ შემთხვევებში არჩევანი = 57725ae, მისი ბლოკების ნებისმიერ (DB) რიგზე."""
    rnd = random.Random(7000 + seed)
    op = 1
    base = _nontie_blocks(rnd, op)
    paused = {"zone": set(), "sector": {"S2"} if seed % 4 == 0 else set(), "manager": {"2"} if seed % 9 == 0 else set()}
    prio = {"zone": {"Z1"} if seed % 2 else set(), "sector": set(), "manager": {"1"} if seed % 5 == 0 else set()}
    need, credit0, ratio = rnd.randint(1, 150), rnd.choice([0, 60, 100, 250]), rnd.choice([0, 10, 35])
    max_blocks = rnd.choice([None, None, 1])               # refill_all (D-5) — max_blocks=1
    monkeypatch.setattr(P, "RNG", _NoTieRNG())

    new_b = copy.deepcopy(base)                            # ახალი: block_key რიგი (block_facts-ის რიგი)
    new_s = P.coverage(None, new_b)
    new_picks = []
    state = SimpleNamespace(singles_credit=credit0, last_refill_at=None)
    monkeypatch.setattr(P, "_state", lambda db, o: state)
    monkeypatch.setattr(P, "give", lambda db, ids, o, *a, **k: (new_picks.append(tuple(ids)),
                                                                _give_removing(db, ids, o))[1])
    total = P._fill_one(None, op, need, new_b, new_s, paused, prio, ratio, None, None, None, max_blocks=max_blocks)

    for perm in range(4):                                  # 57725ae: რიგი = DB-ის დაუზუსტებელი რიგი → რამდენიმე პერმუტაცია
        keys = list(base)
        random.Random(seed * 31 + perm).shuffle(keys)
        ref_b = {k: copy.deepcopy(base[k]) for k in keys}
        ref_s = P.coverage(None, ref_b)
        ref_picks = []
        ref_total, ref_credit = _ref_fill_one(op, need, ref_b, ref_s, paused, prio, ratio, credit0,
                                              lambda db, ids, o: (ref_picks.append(tuple(ids)),
                                                                  _give_removing(db, ids, o))[1], max_blocks)
        assert new_picks == ref_picks, perm
        assert (total, state.singles_credit) == (ref_total, ref_credit)
        assert new_s == ref_s
        assert {k: b["open"] for k, b in new_b.items()} == {k: b["open"] for k, b in ref_b.items()}


# ═════════════════════ ნაწილი 1 (ბ)/(გ): სრულიად თანაბარი → block_key, seed → იდენტური ═════════════════════
def test_owner_first_equal_blocks_by_block_key(pw, db):
    """D-009 (ბ), D-3 ფაზა: op-ის ორი თანაბარი მიბმული ბლოკი (ზომა, ფენა, owner, prio იგივე), need = 1 →
    block_key-ით პირველი (A), თუმცა B-ს ჩანაწერები DB-ში უფრო ადრე ჩაიწერა (57725ae-ში არჩევანს DB-ის რიგი წყვეტდა)."""
    A, B = "202.99.01.01.010", "202.99.01.01.020"
    upload(pw, block(pw, B, 1, proto0=9200000) + block(pw, A, 1, proto0=9100000))
    op = pw["op"].id
    give_block(db, B, op)
    give_block(db, A, op)
    upload(pw, block(pw, B, 1, start=2, proto0=9200000) + block(pw, A, 1, start=2, proto0=9100000))
    f = P.block_facts(db)
    assert f[A]["owners"] == f[B]["owners"] == {op} and f[A]["stratum"] == f[B]["stratum"]
    assert visible(db, op) == 2                                                          # min_visible 3 → need 1
    assert P.refill(db, op)["given"] == 1
    assert [r.block_key for r in pool_rows(db, status="open")] == [B]


def _scenario(pw, db, order):
    """სამი თანაბარი ბლოკი (2 კოდი, ერთი ფენა, prio არა, owner არა). order — ჩასმის რიგი და ოქმის ნომრები."""
    keys = ["202.99.01.01.030", "202.99.01.01.010", "202.99.01.01.020"]
    if order == "reverse":
        keys = keys[::-1]
    items = []
    for i, k in enumerate(keys):
        items += block(pw, k, 2, proto0=(9500000 if order == "reverse" else 9300000) + 1000 * i)
    upload(pw, items)


@pytest.mark.parametrize("order", ["forward", "forward_again", "reverse"])
@pytest.mark.parametrize("seed", [1, 2, 3, 11, 42])
def test_equal_blocks_choice_depends_only_on_block_key_and_seed(pw, db, monkeypatch, seed, order):
    """D-009 (ბ)+(გ): თანაბარ კანდიდატებს შორის random (spec §4.5 „ტოლობისას random“) ხდება block_key-ით დალაგებულ
    სიაზე; შედეგი = f(seed, დალაგებული block_key-ები) — ჩასმის რიგი, id-ები, ოქმის ნომრები გავლენას არ ახდენს;
    იგივე seed + მდგომარეობა → იდენტური (forward / forward_again / reverse ერთსა და იმავე მოლოდინს ადარდება)."""
    _scenario(pw, db, order)
    lists = []
    real_pick = P.pick
    monkeypatch.setattr(P, "pick", lambda c, rng: (lists.append([x for x in c]), real_pick(c, rng))[1])
    monkeypatch.setattr(P, "RNG", random.Random(seed))
    assert P.refill(db, pw["op"].id)["given"] == 4                                       # need 3 → ორი ბლოკი
    got = sorted({r.block_key for r in pool_rows(db, status="assigned")})
    L = ["202.99.01.01.010", "202.99.01.01.020", "202.99.01.01.030"]
    exp_r, exp = random.Random(seed), []
    for _ in range(2):
        x = exp_r.choice(L)
        exp.append(x)
        L = [k for k in L if k != x]
    assert lists[0] == ["202.99.01.01.010", "202.99.01.01.020", "202.99.01.01.030"]
    assert lists[1] == sorted(lists[1]) and len(lists[1]) == 2
    assert got == sorted(exp)
    assert {r.block_key for r in pool_rows(db, status="open")} == set(L)


# ═════════════════════════════ ნაწილი 2: D-2–D-5, P1-4, min_visible, first_sent_at ═════════════════════════════
def _conflict(db, cadcodes):
    for i, c in enumerate(cadcodes):                       # კოდი სხვა გზით უკვე qc_items-შია (D-1)
        db.add(QcItem(protocol_number=str(7700000 + i), cadcode=c, kind=D.SPORADIC, state=D.PENDING))
    db.commit()


def _credit(db, op):
    db.expire_all()
    s = db.get(DistOperatorState, op)
    return s.singles_credit if s else None


def _set(db, **kw):
    s = db.get(Setting, P.SETTING_KEY)
    s.value = {**s.value, **kw}
    db.commit()


def test_all_removed_block_keeps_need_and_credit(pw, db):
    """P1-4: ყველა removed (უდიდესი ბლოკი) → need / credit უცვლელი; შემდეგი ბლოკი სრულად ავსებს min_visible-ს."""
    A, B = "202.99.01.01.010", "202.99.01.01.020"
    upload(pw, block(pw, A, 4, proto0=9100000) + block(pw, B, 3, proto0=9200000))
    _conflict(db, [f"{A}.{i:03d}" for i in range(1, 5)])
    op = pw["op"].id
    r = P.refill(db, op)
    assert r["given"] == 3 and r["visible"] == 3 and visible(db, op) == 3
    assert _credit(db, op) == 3 * 35                                                     # მხოლოდ B-ს given
    assert {x.status for x in pool_rows(db, block_key=A)} == {"removed"}
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_item_removed")) == 4


def test_partly_removed_block_counts_only_given(pw, db):
    """P1-4: ნაწილობრივ removed → credit / need / coverage მხოლოდ რეალური given-ით; ბლოკი არ იყოფა."""
    A, B = "202.99.01.01.010", "202.99.01.01.020"
    upload(pw, block(pw, A, 4, proto0=9100000) + block(pw, B, 2, proto0=9200000))
    _conflict(db, [f"{A}.002"])
    op = pw["op"].id
    assert P.refill(db, op)["given"] == 3                                                # need 3 = 3 given → B არა
    assert _credit(db, op) == 3 * 35
    assert {x.status for x in pool_rows(db, block_key=B)} == {"open"}
    s = next(iter(P.coverage(db).values()))
    assert (s["total"], s["given"]) == (5, 3)                                            # removed total-იდან გავიდა


def test_min_visible_fill_block_then_free_single(pw, db):
    """min_visible: უდიდესი ბლოკი (2) → ცალკეული უფასოდ (credit 70 < 100) → visible = 3; მეორედ — სწრაფი გზა."""
    upload(pw, block(pw, "202.99.01.01.010", 2, proto0=9100000) + block(pw, "202.99.01.01.020", 1, proto0=9200000))
    op = pw["op"].id
    r = P.refill(db, op)
    assert (r["given"], r["visible"], r["min_visible"]) == (3, 3, 3)
    assert _credit(db, op) == 0                                                          # 2×35 = 70 → max(0, 70−100)
    upload(pw, block(pw, "202.99.01.01.030", 2, proto0=9300000))
    assert P.refill(db, op)["given"] == 0 and len(pool_rows(db, status="open")) == 2     # visible ≥ min → არაფერი


def test_min_visible_paid_single_first_then_block(pw, db):
    """credit ≥ 100 → ჯერ ცალკეული (single_paid), მერე ბლოკი; credit = 100 − 100 + 3×35."""
    op = pw["op"].id
    db.add(DistOperatorState(operator_id=op, singles_credit=100))
    db.commit()
    upload(pw, block(pw, "202.99.01.01.010", 3, proto0=9100000) + block(pw, "202.99.01.01.020", 1, proto0=9200000))
    assert P.refill(db, op)["given"] == 4
    assert _credit(db, op) == 105


def test_min_visible_is_target_not_guarantee(pw, db):
    """D-5 / §1: შეზღუდულ აუზზე min_visible მიზანია — იცემა რაც არის, შეცდომა არა."""
    _set(db, min_visible=10)
    upload(pw, block(pw, "202.99.01.01.010", 3, proto0=9100000))
    r = P.refill(db, pw["op"].id)
    assert (r["given"], r["visible"], r["min_visible"], r["filling"]) == (3, 3, 10, False)


def test_priority_tier_beats_larger_block(pw, db):
    """§4.4: პრიორიტეტული ზონის ბლოკი (2) იცემა უფრო დიდ (5) ჩვეულებრივზე ადრე; need 3 → ორივე."""
    db.add(DistPoolRule(kind="zone", value="98", level="priority"))
    db.commit()
    upload(pw, block(pw, "202.99.01.01.010", 5, proto0=9100000) + block(pw, "202.98.01.01.010", 2, proto0=9200000))
    op = pw["op"].id
    _set(db, min_visible=2)
    assert P.refill(db, op)["given"] == 2
    assert {r.block_key for r in pool_rows(db, status="assigned")} == {"202.98.01.01.010"}


@pytest.mark.parametrize("n_sent,exp_given", [(0, 0), (2, 4), (3, 4)])
def test_first_sent_at_excluded_from_visible(pw, db, n_sent, exp_given):
    """§4.1: visible = systematic + pending + first_sent_at IS NULL. გაგზავნილი არ ითვლება → შევსება იწყება."""
    op = pw["op"].id
    for i in range(3):
        db.add(QcItem(protocol_number=str(6600000 + i), cadcode=f"202.97.01.01.001.{i + 1:03d}", kind=D.SYSTEMATIC,
                      state=D.PENDING, operator_id=op,
                      first_sent_at=dt.datetime(2026, 11, 20, 10) if i < n_sent else None))
    db.commit()
    upload(pw, block(pw, "202.99.01.01.010", 4, proto0=9100000))
    r = P.refill(db, op)
    assert r["given"] == exp_given and r["visible"] == 3 - n_sent + exp_given           # ბლოკი მთლიანად (4)


def test_d4_coverage_target_closes_stratum(pw, db):
    """D-4: default 50% → ფენის total 8, target 4; უდიდესი (5) იცემა, ფენა დაიხურა → 3-იანი არავის."""
    _set(db, min_visible=10, default_coverage_pct=50)
    upload(pw, block(pw, "202.99.01.01.010", 5, proto0=9100000) + block(pw, "202.99.01.01.020", 3, proto0=9200000))
    assert P.refill(db, pw["op"].id)["given"] == 5
    assert P.refill(db, pw["op2"].id)["given"] == 0
    s = next(iter(P.coverage(db).values()))
    assert (s["total"], s["given"], s["target"]) == (8, 5, 4)


def test_d5_refill_all_rounds_one_block_each(pw, db):
    """D-5: რაუნდები, თითო რაუნდში თითო ბლოკი, ჯერ დიდი დეფიციტი. min 10; ბლოკები 5,4,3,2 →
    რაუნდი 1: 5 და 4 (ტოლი დეფიციტი — რიგი შემთხვევითია, შედეგი სიმეტრიული), რაუნდი 2: დეფიციტი 6 → 3, 5 → 2 ⇒ 7 / 7."""
    _set(db, min_visible=10)
    items = []
    for i, n in enumerate([5, 4, 3, 2]):
        items += block(pw, f"202.99.01.01.0{i + 1}0", n, proto0=9100000 + 1000 * i)
    upload(pw, items)
    res = P.refill_all(db, pw["admin"])
    assert res == {pw["op"].id: 7, pw["op2"].id: 7}
    assert pool_rows(db, status="open") == []
    au = db.scalar(select(AuditLog).where(AuditLog.action == "pool_refill_all"))
    assert au.detail == {str(pw["op"].id): 7, str(pw["op2"].id): 7}


def test_d5_refill_all_bigger_deficit_first(pw, db):
    """D-5: op-ს უკვე 2 ჩანს (დეფიციტი 1), op2-ს 0 (დეფიციტი 3) → op2 იღებს უდიდესს (4), op — შემდეგს (3); 2 რჩება."""
    op, op2 = pw["op"].id, pw["op2"].id
    for i in range(2):
        db.add(QcItem(protocol_number=str(6600000 + i), cadcode=f"202.97.01.01.001.{i + 1:03d}", kind=D.SYSTEMATIC,
                      state=D.PENDING, operator_id=op))
    db.commit()
    items = []
    for i, n in enumerate([4, 3, 2]):
        items += block(pw, f"202.99.01.01.0{i + 1}0", n, proto0=9100000 + 1000 * i)
    upload(pw, items)
    assert P.refill_all(db, pw["admin"]) == {op2: 4, op: 3}
    assert [r.block_key for r in pool_rows(db, status="open")] == ["202.99.01.01.030"] * 2


def test_d2_sent_item_keeps_block_with_operator(pw, db):
    """D-2: first_sent_at ერთ ოქმზე → მთელი ბლოკი რჩება (why = ["sent"]); შეუხებელი ბლოკი მთლიანად ბრუნდება."""
    A, B = "202.99.01.01.010", "202.99.01.01.020"
    upload(pw, block(pw, A, 2, proto0=9100000) + block(pw, B, 2, proto0=9200000))
    op = pw["op"].id
    give_block(db, A, op)
    give_block(db, B, op)
    x = db.scalars(select(QcItem).where(QcItem.block_key == B)).first()
    x.first_sent_at = dt.datetime(2026, 11, 20, 10)
    db.commit()
    plan = {b["block_key"]: b for b in P.return_plan(db, op)["blocks"]}
    assert plan[A]["returnable"] is True and plan[B]["returnable"] is False
    assert [t["why"] for t in plan[B]["touched"]] == [["sent"]]
    assert P.return_operator(db, op, pw["admin"]) == {"returned": 2, "deleted_cancelled": 0, "kept": 2}
    assert {r.status for r in pool_rows(db, block_key=A)} == {"open"}
    assert {r.status for r in pool_rows(db, block_key=B)} == {"assigned"}


def test_d3_sent_items_release_ownership(pw, db):
    """D-3 + first_sent_at: მფლობელის ბლოკის ყველა ოქმი გაგზავნილია → ახალი კოდი აღარ არის მიბმული (op2 იღებს);
    ერთი მაინც გაუგზავნელი → მიბმულია და op2 ვერ იღებს."""
    A = "202.99.01.01.010"
    upload(pw, block(pw, A, 2, proto0=9100000))
    op, op2 = pw["op"].id, pw["op2"].id
    assert P.refill(db, op)["given"] == 2
    rows = list(db.scalars(select(QcItem).where(QcItem.block_key == A).order_by(QcItem.id)))
    rows[0].first_sent_at = dt.datetime(2026, 11, 20, 10)
    db.commit()
    upload(pw, block(pw, A, 1, start=3, proto0=9100000))
    assert P.block_facts(db)[A]["owners"] == {op}
    assert P.refill(db, op2)["given"] == 0                                               # მიბმულია op-ზე
    rows[1].first_sent_at = dt.datetime(2026, 11, 20, 11)
    db.commit()
    assert P.block_facts(db)[A]["owners"] == set()
    assert P.refill(db, op2)["given"] == 1
    assert pool_rows(db, cadcode=f"{A}.003")[0].assigned_to_id == op2
