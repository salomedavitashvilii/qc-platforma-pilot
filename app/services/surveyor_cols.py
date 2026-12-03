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


def ordered(item, role=None, viewer_id=None, viewer_name=None) -> list[str]:
    """ოქმის ამზომველების სახელები ცხრილის რიგით (პირველი = „ამზომველი 1“).
    T-068e (Codex NO-GO e43c6d9, P2): ამზომველი-მნახველი ოქმს `protocol_creator_id`-ითაც ხედავს (scope.item_filter), მაშინაც,
    როცა item_people-ში არ არის — მაშინ 1 = თვითონ (`viewer_name`, მნახველის იდენტობიდან, დამატებითი SQL-ის გარეშე),
    2 = ჩვეულებრივი რიგის პირველი სხვა მონაწილე, დანარჩენი — extra. წესი: ამზომველი-მნახველი → 1 = თვითონ."""
    me_surveyor = role == D.SURVEYOR and viewer_id is not None
    creator_only = me_surveyor and item.protocol_creator_id == viewer_id and bool(viewer_name)         and not any(p.user_id == viewer_id for p in item.surveyors)
    people = list(item.surveyors)                   # people — order_by position (models.QcItem.people)
    if not people:
        if creator_only:
            return [viewer_name]
        name = (item.protocol_creator_name or "").strip()
        return [name] if name else []
    comp = next((p for p in people if p.is_primary), None)
    if comp is None and item.protocol_creator_id is not None:
        comp = next((p for p in people if p.user_id == item.protocol_creator_id), None)
    if comp is not None:
        people.remove(comp)
        people.insert(0, comp)
    if creator_only:                                # მნახველი (შემდგენი, მონაწილეებში არ არის) — პირველი
        return [viewer_name] + [p.display_name for p in people]
    if me_surveyor:
        me = next((p for p in people if p.user_id == viewer_id), None)
        if me is not None:                          # მნახველი — პირველი; შემდგენი (თუ სხვაა) — მეორე
            people.remove(me)
            people.insert(0, me)
    return [p.display_name for p in people]


def mark(rows, ctx):
    """row.surveyor1 / row.surveyor2 (str | None) და row.surveyors_extra (list[str]) — შაბლონისთვის."""
    role = getattr(ctx, "role", None)
    user = getattr(ctx, "user", None)
    viewer_id, viewer_name = getattr(user, "id", None), getattr(user, "full_name", None)
    for r in rows:
        names = ordered(r, role, viewer_id, viewer_name)
        r.surveyor1 = names[0] if names else None
        r.surveyor2 = names[1] if len(names) > 1 else None
        r.surveyors_extra = names[2:]
    return rows
