# -*- coding: utf-8 -*-
"""T-068a (ლუკა, 2026-12-03): ოქმების ცხრილის სვეტები „ამზომველი 1“ / „ამზომველი 2“ (+ დანარჩენები).

წესი:
  • ველის მომხმარებელი (ამზომველი, D.SURVEYOR): 1 = თვითონ მნახველი; 2 = შემდგენი, ხოლო თუ შემდგენი თვითონ
    მნახველია — დანარჩენებიდან პირველი (`position`-ის რიგით).
  • სხვა როლები (კონტროლი / მენეჯერი / ადმინი …): 1 = შემდგენი; 2 = შემდეგი ამზომველი (`position`-ის რიგით).
  • შემდგენი = ამზომველი `item_people.is_primary`-ით; თუ არ არის — ის, ვისი user_id = `protocol_creator_id`;
    თუ არც ეს (legacy) — უბრალოდ `position`-ის რიგი.
  • 3+ ამზომველი → `surveyors_extra` (სახელების სია).
  • ამზომველი ოქმზე საერთოდ არ არის მიბმული → 1 = `protocol_creator_name` (როგორც დღევანდელ სვეტში), სხვა — არა.

სახელი — `ItemPerson.display_name` (დღევანდელი სვეტის წყარო და ფორმატი). მხოლოდ კითხვა; ბაზაში არაფერი იწერება.
`people` (და `people.user`) სიის მოთხოვნაში უკვე იტვირთება (selectinload) — დამატებითი SQL არ არის.
"""
from .. import domain as D


def ordered(item, role=None, viewer_id=None) -> list[str]:
    """ოქმის ამზომველების სახელები ცხრილის რიგით (პირველი = „ამზომველი 1“)."""
    people = list(item.surveyors)                   # people — order_by position (models.QcItem.people)
    if not people:
        name = (item.protocol_creator_name or "").strip()
        return [name] if name else []
    comp = next((p for p in people if p.is_primary), None)
    if comp is None and item.protocol_creator_id is not None:
        comp = next((p for p in people if p.user_id == item.protocol_creator_id), None)
    if comp is not None:
        people.remove(comp)
        people.insert(0, comp)
    if role == D.SURVEYOR and viewer_id is not None:
        me = next((p for p in people if p.user_id == viewer_id), None)
        if me is not None:                          # მნახველი — პირველი; შემდგენი (თუ სხვაა) — მეორე
            people.remove(me)
            people.insert(0, me)
    return [p.display_name for p in people]


def mark(rows, ctx):
    """row.surveyor1 / row.surveyor2 (str | None) და row.surveyors_extra (list[str]) — შაბლონისთვის."""
    role = getattr(ctx, "role", None)
    viewer_id = getattr(getattr(ctx, "user", None), "id", None)
    for r in rows:
        names = ordered(r, role, viewer_id)
        r.surveyor1 = names[0] if names else None
        r.surveyor2 = names[1] if len(names) > 1 else None
        r.surveyors_extra = names[2:]
    return rows
