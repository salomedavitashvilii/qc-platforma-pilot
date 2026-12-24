# -*- coding: utf-8 -*-
"""
ოქმის „წინა პასუხები / რეაგირების ისტორია“ (2026-11-20) — **მხოლოდ ჩვენება**, ბაზაში არაფერი იწერება.

მიმდინარე პასუხი (item.field_response) აქ არ შედის — ის არსებულ ბარათშია; ძველი პასუხი ახალ პასუხად არ იწერება.
წყაროები (მხოლოდ რეალურად შენახული მონაცემი):
  • ველის პასუხი წინა ციკლში — მოვლენები field_responded / manager_responded (data.response, კომენტარი, ავტორი, დრო);
  • QC-ის ხელახალი დაბრუნება — qc_returned (კომენტარი = დაბრუნების ტექსტი) და decision_changed → დაბრუნება;
  • RETURNED_TO_MANAGER-ის მიგრაცია — state_migrated.data.prev (პასუხი / კომენტარი / ავტორი / დრო მიგრაციამდე);
  • ისტორიული Excel-ის ოქმი — QC-ის დაბრუნების ტექსტი (returned_comment), თუ ამ ოქმს qc_returned მოვლენა არ აქვს
    (თარიღი Excel-ში არ არის — „თარიღი უცნობია“).
🔐 QC-ის ავტორი ველს — D.QC_ANON_LABEL (services/anon; QC მენეჯერის როლით — „სახელი · QC მენეჯერი“); QC-ის შიდა ტექსტი (მოთხოვნები, შიდა მოვლენები) — არ შედის.
"""
import datetime as dt

from sqlalchemy import select

from .. import domain as D
from ..models import QcEvent, User
from . import anon, legacy_privacy

FIELD_EVENTS = ("field_responded", "manager_responded")


def _when(v):
    if isinstance(v, dt.datetime):
        return v
    try:
        return dt.datetime.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def history(db, ctx, item) -> list[dict]:
    """[{"kind": "response" | "qc_return", "at", "response", "label", "comment", "author", "source"}], ძველიდან
    ახლისკენ. მიმდინარე (ჯერ ძალაში მყოფი) პასუხი — არა."""
    evs = db.scalars(select(QcEvent).where(QcEvent.item_id == item.id).order_by(QcEvent.id)).all()
    users = {}

    def name(uid, role=None):
        if uid is None:
            return None
        if uid not in users:
            users[uid] = db.get(User, uid)
        u = users[uid]
        return anon.actor_label(ctx.role, u, role) if u else None

    out = []
    last_resp_ev = None
    for e in evs:
        d = e.data or {}
        if e.action in FIELD_EVENTS and d.get("response"):
            last_resp_ev = len(out)
            out.append({"kind": "response", "at": e.at, "response": d["response"],
                        "label": D.RESPONSE_LABELS.get(d["response"], d["response"]), "comment": e.comment,
                        "author": name(e.actor_id, e.actor_role), "source": "event"})
        elif e.action == "qc_returned" or (e.action == "decision_changed" and d.get("to") == "return"):
            out.append({"kind": "qc_return", "at": e.at, "response": None, "label": "QC-მ ხარვეზი კვლავ დააფიქსირა",
                        # HOTFIX 2026-12-09: პირდაპირი დაბრუნების მიზეზი ნეიტრალური წარწერის ნაცვლად (ველს — დაფარული)
                        "comment": legacy_privacy.direct_return_reason(db, e) or e.comment, "author": name(e.actor_id, e.actor_role), "source": "event"})
        elif e.action == "state_migrated":
            prev = d.get("prev") or {}
            if prev.get("field_response"):
                out.append({"kind": "response", "at": _when(prev.get("field_responded_at")),
                            "response": prev["field_response"],
                            "label": D.RESPONSE_LABELS.get(prev["field_response"], prev["field_response"]),
                            # ველის პასუხია — ავტორი ამზომველია, მისი დღევანდელი (QC/ადმინის) როლის მიუხედავად (🔐 P1)
                            "comment": prev.get("field_comment"),
                            "author": name(prev.get("field_responder_id"), D.SURVEYOR),
                            "source": "migration"})
    if item.is_legacy and item.returned_comment and not any(x["kind"] == "qc_return" and x["source"] == "event"
                                                            for x in out):
        mig = [n for n, x in enumerate(out) if x["source"] == "migration"]   # Excel: პასუხი → დაბრუნება
        out.insert(mig[0] + 1 if mig else 0, {"kind": "qc_return", "at": None, "response": None,
                       "label": "QC-მ ხარვეზი კვლავ დააფიქსირა (ისტორიული ცხრილი)", "comment": item.returned_comment,
                       "author": D.QC_ANON_LABEL if ctx.role in D.FIELD_ROLES else None, "source": "legacy"})
    # 🔐 ველის როლი: QC ოპერატორის / მენეჯრის / ადმინის სახელი და ფურცელი ტექსტში — დაფარული, ყველა ოქმზე (ერთიანი
    # მექანიზმი: legacy_privacy.field_mask — HOTFIX PR #41). QC-ის ხედი — უცვლელი.
    if legacy_privacy.hides(ctx.role):
        mask = legacy_privacy.field_mask(ctx.role, db, getattr(item, "_item", item))
        for x in out:
            if item.is_legacy or x["kind"] == "qc_return":    # ახალ ოქმზე — მხოლოდ დაბრუნების ტექსტი
                x["comment"] = mask(x["comment"])
    # მიმდინარე პასუხი — არსებულ ბარათშია; აქ მხოლოდ წინა
    if item.field_response and last_resp_ev is not None and out[last_resp_ev]["response"] == item.field_response \
            and not any(x["kind"] == "qc_return" for x in out[last_resp_ev + 1:]):
        out.pop(last_resp_ev)
    return out
