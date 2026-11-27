"""T-046-UI — „შევსების სიჩქარე“ (ადმინის აუზი): მხოლოდ შაბლონი, სინთეზური აგრეგატით. Backend-ის `refill_stats`
ჯერ არ არსებობს → ცარიელი მდგომარეობა; მოსვლისას — KPI, ზღვრები, ტრიგერები. PID / კოდი / სახელი არ იხატება."""
import datetime as dt

from app.templating import env

TPL = "distribution/_pool_refill_stats.html"


def render(**ctx):
    return env.get_template(TPL).render(**ctx)


def stats(**kw):
    s = {"count": 200, "since": dt.datetime(2026, 11, 26, 8, 0),
         "duration_ms": {"median": 140, "p95": 410, "max": 900},
         "lock_wait_ms": {"median": 3, "p95": 25, "max": 120},
         "skipped": 1, "skipped_pct": 0.5, "open_count": 640, "assigned_count": 2100,
         "by_trigger": [{"trigger": "page_open", "count": 150, "median_ms": 120, "p95_ms": 300, "max_ms": 700, "skipped": 1},
                        {"trigger": "admin", "count": 2, "median_ms": 800, "p95_ms": 900, "max_ms": 900, "skipped": 0},
                        {"trigger": "weird", "count": 1, "median_ms": None, "p95_ms": None, "max_ms": None, "skipped": None}]}
    s.update(kw)
    return s


def test_empty_state_without_backend_data():
    for ctx in ({}, {"refill_stats": None}, {"refill_stats": {"count": 0}}):
        html = render(**ctx)
        assert 'id="p-perf"' in html and "მონაცემი ჯერ არ არის" in html
        assert "notice" not in html


def test_within_limits_shows_kpis_and_triggers():
    html = render(refill_stats=stats())
    assert "ზღვრებში" in html and "გადაჭარბებულია" not in html
    assert "ბოლო 200 შევსება" in html
    assert "გვერდის გახსნა" in html and "ადმინი" in html and "სხვა" in html     # უცნობი ტრიგერი → „სხვა“
    assert "1 500" in html.replace(" ", " ") or "1500" in html or "1,500" in html


def test_over_limits_warns_stop_growth():
    html = render(refill_stats=stats(duration_ms={"median": 1600, "p95": 2900, "max": 3200}, open_count=1001))
    assert "ზღვარი გადაჭარბებულია" in html and "ნუ გაზრდით" in html
    assert "ზრდა ჩერდება" not in html          # პანელი კონტროლს არ ასრულებს — მხოლოდ რეკომენდაცია
    assert html.count("accent-warn") >= 3


def test_backend_limits_override_defaults():
    html = render(refill_stats=stats(duration_ms={"median": 1600, "p95": 1700, "max": 1800},
                                     limits={"open_max": 3000, "median_ms": 2000, "max_ms": 4000}))
    assert "ზღვრებში" in html


def test_partial_data_does_not_crash():
    html = render(refill_stats={"count": 5, "duration_ms": {}, "lock_wait_ms": None})
    assert "მონაცემი არასრულია" in html and "notice info" in html and "—" in html
    assert "notice ok" not in html and "ზღვრებში" not in html


def test_missing_or_nonnumeric_fields_are_neutral_not_green():
    full = {"median": 140, "p95": 410, "max": 900}
    cases = [
        stats(duration_ms={"p95": 410, "max": 900}),                     # median აკლია
        stats(duration_ms={"median": 140, "p95": 410}),                  # max აკლია
        stats(open_count=None),                                          # open აკლია
        stats(duration_ms={**full, "median": "140"}),                    # არარიცხვითი
        stats(duration_ms={**full, "max": "n/a"}),
        stats(open_count="640"),
        stats(open_count=True),                                          # bool რიცხვად არ ითვლება
        stats(duration_ms={**full, "median": float("nan")}),
        stats(duration_ms="broken"),
    ]
    for s in cases:
        html = render(refill_stats=s)
        assert "მონაცემი არასრულია" in html, s
        assert "notice ok" not in html and "ზღვრებში" not in html, s
        assert "გადაჭარბებულია" not in html, s


def test_known_breach_still_warns_even_if_other_fields_missing():
    html = render(refill_stats=stats(duration_ms={"median": 2000}, open_count=None))
    assert "ზღვარი გადაჭარბებულია" in html and "notice ok" not in html


def test_nonnumeric_limits_fall_back_to_defaults():
    html = render(refill_stats=stats(limits={"open_max": "x", "median_ms": None, "max_ms": True}))
    assert "ზღვრებში" in html and "notice ok" in html


def test_pool_page_includes_panel():
    src = env.loader.get_source(env, "distribution/pool.html")[0]
    assert '{% include "distribution/_pool_refill_stats.html" %}' in src and 'href="#p-perf"' in src
