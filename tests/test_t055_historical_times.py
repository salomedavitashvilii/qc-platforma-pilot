# -*- coding: utf-8 -*-
"""T-055 (ვარიანტი ა) — ისტორიული დროების ჩვენება HTML-ში ჩაწერის გზის მიხედვით. ბაზა / API / ექსპორტი უცვლელია.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
from types import SimpleNamespace as NS

import pytest

from app import domain as D
from app import templating as T
from app.models import QcEvent
from app.services import time_display as TD
from conftest import make_item
from test_distribution_api import _login

UTC = dt.timezone.utc
NIGHT = dt.datetime(2026, 11, 26, 21, 30, 15, 123456)        # სერვერის now() (µs-ით) — Render-ზე UTC → 27.11 01:30
SRC = dt.datetime(2026, 3, 10, 23, 45)                       # ძველი ცხრილის თბილისის დრო (წამის სიზუსტით)


@pytest.fixture(params=["utc", "tbilisi"])
def server(request, monkeypatch):
    tz = UTC if request.param == "utc" else T.TBILISI
    monkeypatch.setattr(T, "LOCAL_TZ", tz)
    return request.param


def _platform(server):                                       # იგივე naive now() ორივე სერვერზე → სწორი თბილისის დრო
    return "27.11.2026 01:30" if server == "utc" else "26.11.2026 21:30"


def ev(action, at, data=None, actor_id=7, approx=False):
    return NS(action=action, at=at, data=data, actor_id=actor_id, approx=approx)


def item(**kw):
    base = dict(is_legacy=False, legacy_source=None, legacy_row=None, legacy_extra=None, checked_at=None, first_sent_at=None,
                field_responded_at=None, events=[])
    base.update(kw)
    return NS(**base)


# ── utc_dt: Pre-QC UTC-naive → თბილისი, სერვერის ზონის მიუხედავად ──────────────────────────────────
def test_utc_dt_independent_of_server_zone(server):
    assert T.utc_dt(dt.datetime(2026, 11, 26, 21, 30)) == "27.11.2026 01:30"              # შუაღამის გადაკვეთა
    assert T.utc_dt(dt.datetime(2026, 11, 26, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=2)))) == "26.11.2026 11:00"
    assert T.utc_dt(None) == "" and T.utc_dt(dt.date(2026, 11, 26)) == "26.11.2026"


# ── QcEvent.at ───────────────────────────────────────────────────────────────────────────────────────
def test_platform_event_converted(server):
    assert T.event_dt(ev("sent", NIGHT)) == _platform(server)
    assert T.event_dt(ev("assigned", NIGHT, actor_id=None)) == _platform(server)        # სისტემური (pool.py, now())


def test_legacy_source_date_unchanged(server):
    e = ev("legacy_history", SRC, {"import_run": 3, "row": "A:2", "date_unknown": False}, approx=True)
    assert TD.event_zone(e) == TD.SOURCE and T.event_dt(e) == "10.03.2026 23:45"


@pytest.mark.parametrize("e", [
    # legacy_write თარიღის გარეშე: at = იმპორტის now() — გამშვები მანქანის ზონით (სკრიპტი შეიძლება ლოკალურად გაეშვას)
    ev("legacy_import", NIGHT, {"import_run": 3, "date_unknown": True}, actor_id=None, approx=True),
    ev("legacy_note", NIGHT, {"import_run": 3, "date_unknown": True}, actor_id=None, approx=True),
    # Excel-ის შენიშვნა: date_unknown ყოველთვის True, at კი შეიძლება წყაროს თარიღი იყოს
    ev("legacy_history", NIGHT, {"import_run": 3, "date_unknown": True, "excel_note": "N"}, actor_id=None),
    # ძველი Google ცხრილის იმპორტი: added | assigned_at | now — რომელი, არ ჩაიწერა
    ev("legacy_import", NIGHT, {"snapshot": {"added": "x"}}, actor_id=None, approx=True),
    # ოპერატორის სკრიპტი (migrate_returned_to_manager.py)
    ev("state_migrated", NIGHT, {"migration": "returned_to_manager"}, actor_id=None),
    # ველისთვის დაფარული ასლი (legacy_privacy.field_safe) — data-ს გარეშე
    ev("legacy_history", NIGHT, None, actor_id=None, approx=True),
])
def test_uncertain_event_shown_as_is(server, e):
    assert TD.event_zone(e) == TD.UNKNOWN
    assert T.event_dt(e) == "26.11.2026 21:30"                                              # დამატებითი გადაწევის გარეშე


def test_approx_alone_is_not_evidence(server):
    # approx=False legacy მოვლენაზე ზონას არ ადასტურებს; approx=True პლატფორმის მოვლენაზე — არ აუქმებს
    assert TD.event_zone(ev("legacy_import", NIGHT, {"snapshot": {}}, approx=False)) == TD.UNKNOWN
    assert TD.event_zone(ev("comment", NIGHT, approx=True)) == TD.PLATFORM


def test_offset_value_always_converted(server):
    aware = dt.datetime(2026, 11, 26, 21, 30, tzinfo=UTC)
    assert T.event_dt(ev("state_migrated", aware)) == "27.11.2026 01:30"
    assert T.item_dt(item(is_legacy=True, legacy_source="xlsx:A", checked_at=aware), "checked_at") == "27.11.2026 01:30"


# ── QcItem.checked_at / first_sent_at / field_responded_at ────────────────────────────────────────────
@pytest.mark.parametrize("field", TD.ITEM_FIELDS)
def test_platform_item_fields_converted(server, field):
    assert T.item_dt(item(**{field: NIGHT}), field) == _platform(server)


@pytest.mark.parametrize("field", TD.ITEM_FIELDS)
def test_legacy_source_value_unchanged(server, field):
    it = item(is_legacy=True, legacy_source="xlsx:A", legacy_row=4, **{field: SRC},
              events=[ev("sent", SRC + dt.timedelta(seconds=5))])        # შემთხვევითი დამთხვევაც: წყაროს დრო µs-ის გარეშე
    assert TD.item_zone(it, field) == TD.UNKNOWN and T.item_dt(it, field) == "10.03.2026 23:45"


def test_import_machine_first_sent_not_shifted_by_nearby_comment(server):
    """Codex NO-GO eaaec55: იმპორტის მანქანის now() (sent_at_import_time) + 20 წამში ჩვეულებრივი კომენტარი → უცვლელი."""
    v = dt.datetime(2026, 11, 26, 12, 0, 0, 234567)
    it = item(is_legacy=True, legacy_source="xlsx:A", legacy_row=4, legacy_extra={"sent_at_import_time": True},
              first_sent_at=v, events=[ev("comment", v + dt.timedelta(seconds=20))])
    assert TD.item_zone(it, "first_sent_at") == TD.UNKNOWN
    assert T.item_dt(it, "first_sent_at") == "26.11.2026 12:00"


def test_legacy_value_kept_by_matching_action_stays_unchanged(server):
    # workflow `checked_at = item.checked_at or now` — ძველი მნიშვნელობა რჩება; შესაბამისი მოვლენა ახლოს — მაინც უცვლელი
    it = item(is_legacy=True, legacy_source="xlsx:A", legacy_row=4, checked_at=NIGHT,
              events=[ev("sent", NIGHT + dt.timedelta(milliseconds=40)),
                      ev("field_responded", NIGHT + dt.timedelta(seconds=1), {"response": "corrected"})])
    for f in TD.ITEM_FIELDS:
        it.__dict__[f] = NIGHT
        assert TD.item_zone(it, f) == TD.UNKNOWN and T.item_dt(it, f) == "26.11.2026 21:30", f


@pytest.mark.parametrize("action", ["", None, "mystery_action", "user_imported"])
def test_unknown_or_empty_action_unconfirmed(server, action):
    e = ev(action, NIGHT)
    assert TD.event_zone(e) == TD.UNKNOWN and T.event_dt(e) == "26.11.2026 21:30"


def test_platform_item_with_legacy_extra_not_platform(server):
    it = item(legacy_extra={"sent_at_import_time": True}, first_sent_at=NIGHT)
    assert TD.item_zone(it, "first_sent_at") == TD.UNKNOWN


def test_is_legacy_alone_is_not_evidence(server):
    # is_legacy=False, მაგრამ წყაროს მისამართი აქვს → პლატფორმის ოქმად არ ითვლება
    it = item(is_legacy=False, legacy_source="xlsx:A", legacy_row=4, checked_at=NIGHT)
    assert TD.item_zone(it, "checked_at") == TD.UNKNOWN and T.item_dt(it, "checked_at") == "26.11.2026 21:30"


def test_dates_and_empty_unchanged(server):
    assert T.zoned_dt(dt.date(2026, 3, 10), TD.PLATFORM) == "10.03.2026"
    assert T.zoned_dt(None, TD.PLATFORM) == "" and T.item_dt(item(), "checked_at") == ""


# ── გვერდი (UTC სერვერი): ოქმის ისტორია და ველები; ბაზა უცვლელი ───────────────────────────────────────
def test_item_page_utc_server(db, people, monkeypatch):
    monkeypatch.setattr(T, "LOCAL_TZ", UTC)
    it = make_item(db, people, protocol="6155001")
    it.state, it.verdict = D.AWAITING_FIELD, D.NEGATIVE
    it.checked_at = it.first_sent_at = NIGHT
    db.add_all([QcEvent(item_id=it.id, at=NIGHT, actor_id=people["op"].id, actor_role=D.QC_OPERATOR, action="sent",
                        from_state=D.PENDING, to_state=D.AWAITING_FIELD),
                QcEvent(item_id=it.id, at=SRC, approx=True, action="legacy_history",
                        data={"import_run": 1, "row": "A:2", "date_unknown": False}),
                QcEvent(item_id=it.id, at=dt.datetime(2026, 11, 20, 8, 0, 0, 5), approx=True, action="state_migrated",
                        actor_role="system", data={"migration": "returned_to_manager"})])
    db.commit()
    html = _login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert "27.11.2026 01:30" in html and "26.11.2026 21:30" not in html            # პლატფორმა: +4, შუაღამის შემდეგ
    assert "10.03.2026 23:45" in html                                                # წყაროს თბილისის დრო — უცვლელი
    assert "20.11.2026 08:00" in html                                                # სკრიპტის მოვლენა — უცვლელი
    db.refresh(it)
    assert it.checked_at == NIGHT                                                    # ბაზაში — უცვლელი
