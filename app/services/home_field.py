# -*- coding: utf-8 -*-
"""
მთავარი გვერდი — საველე მენეჯრის ამზომველების სტატისტიკა (ლუკა, 2026-11-27). **ბაზის ცვლილების გარეშე.**

ორი დამოუკიდებელი ცხრილი სახეობით (სისტემური / სპორადული); თითო ამზომველზე:
  • „პასუხის მოლოდინში“ — ოქმი ამზომველზეა (AWAITING_FIELD) ხარვეზით ან რეკომენდაციით (NEGATIVE / RECOMMENDATION).
    QC-ის დაბრუნებულიც შედის (qc_return → AWAITING_FIELD); მენეჯერის დადასტურება, მენეჯერთან დაბრუნებული და
    დაზუსტება — არა.
  • „ცრუ შესწორდა“ — ოქმი (მთელი დროის, ნებისმიერ მდგომარეობაში), რომელიც კონტროლმა დააბრუნა გასასწორებლად:
      – „შესწორდა“-ზე — არსებული მთვლელი `false_fix_count > 0` (workflow.qc_return, decision_change, legacy იმპორტი);
      – „გავითვალისწინებთ“-ზე — მთვლელი არ არსებობს, ამიტომ ისტორიიდან: მოქმედი დაბრუნება = `qc_returned` ან
        `decision_changed` (to = return), რომლის `data.prev.field_response == "acknowledge"`, და რომელიც მოგვიანებით
        არ გაუქმებულა (`decision_changed`, from = return, decision_event_id = მისი id).
        ⚠ ძველ (legacy) ოქმებზე „გავითვალისწინებთ → დაბრუნდა“ ისტორიიდან ვერ დგინდება და არ ითვლება (გამოგონება — არა).
    ოქმი ერთხელ ითვლება, რამდენჯერაც არ უნდა დაბრუნებულიყო.

ოქმები — საველე მენეჯრის scope (`scope.item_filter`, მონაცვლე → ჩანაცვლებული მენეჯერი), ველზე გაგზავნილი
(`scope.field_visible`), არქივის გარეშე — იგივე, რაც `/field`-ზე. ამზომველზე მიკუთვნება: ოქმის ამზომველები
(ItemPerson surveyor); თუ ოქმს ამზომველი არ აქვს — `protocol_creator_id`. რამდენიმე ამზომველიანი ოქმი თითოეულთან ითვლება;
„სულ“ — უნიკალური ოქმები. QC-ის სახელები/როლები არსად ჩნდება — მხოლოდ ამზომველები და რიცხვები.

SQL: 3 მოთხოვნა, N+1-ის გარეშე; scope-ის ფილტრი (`item_filter` — IN union, ძვირი) მხოლოდ ერთხელ სრულდება:
  1) კანდიდატი ოქმები — scope + (მოლოდინში | false_fix_count > 0 | აქვს დაბრუნების/შეცვლის მოვლენა) + შემდგენის სახელი;
  2) ამ ოქმების დაბრუნების ისტორია („გავითვალისწინებთ“ / გაუქმება) — item_id-ით;
  3) ამ ოქმების ამზომველები სახელებით — item_id-ით.
"""
from sqlalchemy import and_, case, exists, or_, select
from sqlalchemy.orm import aliased

from .. import domain as D
from .. import scope
from ..models import ItemPerson, QcEvent, QcItem, User

KINDS = (D.SYSTEMATIC, D.SPORADIC)
RETURN_EVENTS = ("qc_returned", "decision_changed")
AWAITING_VERDICTS = (D.NEGATIVE, D.RECOMMENDATION)
CHUNK = 5000                                   # IN-ის პარამეტრები (SQLite / PostgreSQL ლიმიტზე ბევრად ნაკლები)


def _base(ctx):
    return and_(scope.item_filter(ctx), scope.field_visible(), QcItem.state != D.ARCHIVED)


def _chunks(ids):
    ids = sorted(ids)
    return [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]


def _ack_from_events(db, item_ids) -> set[int]:
    """ოქმები, რომლებსაც „გავითვალისწინებთ“-ზე მოქმედი (გაუუქმებელი) დაბრუნება აქვს."""
    data = QcEvent.data
    prev_resp = data["prev"]["field_response"].as_string()
    rows = []
    for part in _chunks(item_ids):
        rows += db.execute(
            select(QcEvent.id, QcEvent.item_id, QcEvent.action, data["to"].as_string(), data["from"].as_string(),
                   data["decision_event_id"].as_integer(), prev_resp)
            .where(QcEvent.item_id.in_(part), QcEvent.action.in_(RETURN_EVENTS),
                   or_(prev_resp == D.R_ACKNOWLEDGE,
                       and_(QcEvent.action == "decision_changed", data["from"].as_string() == "return")))
        ).all()
    undone = {ref for _id, _item, action, _to, frm, ref, _p in rows if action == "decision_changed" and frm == "return"}
    return {item for ev_id, item, action, to, _frm, _ref, prev in rows
            if prev == D.R_ACKNOWLEDGE and ev_id not in undone
            and (action == "qc_returned" or to == "return")}


def acknowledged_returns(db, ctx) -> set[int]:
    """იგივე წესი scope-ისთვის (ტესტები / დიაგნოსტიკა)."""
    ids = db.scalars(select(QcItem.id).where(_base(ctx), exists().where(
        QcEvent.item_id == QcItem.id, QcEvent.action.in_(RETURN_EVENTS)))).all()
    return _ack_from_events(db, ids)


def surveyor_stats(db, ctx):
    """{"systematic": {"rows": [...], "total": {...}}, "sporadic": {...}} — მხოლოდ საველე მენეჯრისთვის."""
    awaiting = and_(QcItem.state == D.AWAITING_FIELD, QcItem.verdict.in_(AWAITING_VERDICTS))
    has_return = exists().where(QcEvent.item_id == QcItem.id, QcEvent.action.in_(RETURN_EVENTS))
    creator = aliased(User)
    cand = db.execute(
        select(QcItem.id, QcItem.kind, QcItem.protocol_creator_id, creator.full_name,
               case((awaiting, 1), else_=0), QcItem.false_fix_count > 0, has_return)
        .outerjoin(creator, creator.id == QcItem.protocol_creator_id)
        .where(_base(ctx), or_(awaiting, QcItem.false_fix_count > 0, has_return))
    ).all()
    ack = _ack_from_events(db, [c[0] for c in cand if c[6] and not c[5]])
    items = {}                                              # id → (kind, creator_id, creator_name, aw, ff)
    for item_id, kind, cr_id, cr_name, aw, ffc, _ret in cand:
        ff = bool(ffc) or item_id in ack
        if aw or ff:
            items[item_id] = (kind, cr_id, cr_name, bool(aw), ff)
    owners = {}                                             # id → {user_id: name}
    for part in _chunks(items):
        for item_id, user_id, name in db.execute(
                select(ItemPerson.item_id, ItemPerson.user_id, User.full_name)
                .join(User, User.id == ItemPerson.user_id)
                .where(ItemPerson.item_id.in_(part), ItemPerson.kind == D.P_SURVEYOR)):
            owners.setdefault(item_id, {})[user_id] = name
    out = {k: {"rows": {}, "aw": set(), "ff": set()} for k in KINDS}
    for item_id, (kind, cr_id, cr_name, aw, ff) in items.items():
        if kind not in out:
            continue
        who = owners.get(item_id) or ({cr_id: cr_name} if cr_id else {})   # ამზომველი არ აქვს → შემდგენი
        t = out[kind]
        for user_id, name in who.items():
            r = t["rows"].setdefault(user_id, {"user_id": user_id, "name": name, "awaiting": 0, "false_fix": 0})
            r["awaiting"] += aw
            r["false_fix"] += ff
        if who and aw:
            t["aw"].add(item_id)
        if who and ff:
            t["ff"].add(item_id)
    return {k: {"rows": sorted(t["rows"].values(), key=lambda r: (-r["awaiting"], -r["false_fix"], r["name"] or "")),
                "total": {"awaiting": len(t["aw"]), "false_fix": len(t["ff"])}}
            for k, t in out.items()}
