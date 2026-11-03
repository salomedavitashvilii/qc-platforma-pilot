"""„დახმარება და გზამკვლევი": role-specific content chosen on the server, no other role's content (also via URL),
search, the PDF/print view sharing the same source, navigation, and that every quoted UI label really exists."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.services import guide
from test_preqc_access import login

ROLES = [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER),
         ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE), ("admin", D.ADMIN)]
ROOT = Path(__file__).parents[1]


def titles(role):
    return {t.title for s in guide.guide_for(role) for t in s.topics} | {s.title for s in guide.guide_for(role)}


def anchors(role):
    """Structural ids of every section and topic of a role — unique, unlike short titles inside sentences."""
    return {f'id="s-{s.key}"' for s in guide.guide_for(role)} | \
        {f'id="t-{s.key}-{t.key}"' for s in guide.guide_for(role) for t in s.topics}


def body(html):
    """Only the guide itself (not the menu, whose labels overlap with topic titles)."""
    return html.split('<div class="guide-layout">', 1)[1] if '<div class="guide-layout">' in html \
        else html.split('<div class="guide-print">', 1)[1]


def foreign(role):
    """Sections/topics that exist for some other role but never for this one."""
    return set().union(*(anchors(r) for _, r in ROLES if r != role)) - anchors(role)


@pytest.mark.parametrize("key,role", ROLES)
@pytest.mark.parametrize("path", ["/help", "/help/print"])
def test_each_role_sees_its_own_guide_only(db, people, key, role, path):
    with login(people[key], role) as c:
        r = c.get(path)
    assert r.status_code == 200
    html = body(r.text)
    assert D.ROLE_LABELS[role] in r.text
    for t in titles(role):
        assert t in html, (role, t)
    for a in anchors(role):
        assert a in html, (role, a)
    for a in foreign(role):
        assert a not in html, (role, a)
    for s in guide.guide_for(role):                       # every step of the role, verbatim (escaped by Jinja)
        for t in s.topics:
            for st in t.steps:
                assert st.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") in html


@pytest.mark.parametrize("key,role", [k for k in ROLES if k[1] != D.ADMIN])
def test_url_parameters_cannot_switch_the_role(db, people, key, role):
    with login(people[key], role) as c:
        plain = body(c.get("/help").text)
        for qs in ("?role=admin", "?role=qc_manager&section=admin", "?ctx=admin"):
            assert body(c.get("/help" + qs).text) == plain
        assert c.get("/help/admin").status_code == 404
        assert "Pre-QC ტოკენები" not in body(c.get("/help/print?role=admin").text)


def test_admin_topics_exist_only_for_admin():
    admin_only = {"მომხმარებლები და როლები", "ადმინისტრირების გვერდები", "Pre-QC შედეგები (Admin)"}
    assert admin_only <= titles(D.ADMIN)
    for _, role in ROLES:
        if role != D.ADMIN:
            assert not (admin_only & titles(role)), role


@pytest.mark.parametrize("key,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)])
def test_field_roles_get_the_neutral_qc_wording(db, people, key, role):
    """T-031: the field sees „ხარისხის კონტროლი“, never the internal QC-manager role."""
    with login(people[key], role) as c:
        html = body(c.get("/help").text)
    assert "კონტროლის მენეჯერ" not in html and "QC მენეჯერ" not in html and "ოპერატორის შეცდომ" not in html


def test_unknown_role_gets_only_the_common_sections():
    assert [s.key for s in guide.guide_for("nobody")] == ["start", "help"]


# ── search ────────────────────────────────────────────────────────────────────
def test_search_filters_topics_case_insensitively(db, people):
    with login(people["op"], D.QC_OPERATOR) as c:
        html = c.get("/help", params={"q": "  PDF  "}).text
        assert "ნაპოვნია" in html and "ამ გზამკვლევით სარგებლობა" in body(html)
        assert "ველის პასუხის გადამოწმება" not in body(html).split("<nav", 1)[0] + body(html).split("</nav>", 1)[1]
        none = c.get("/help", params={"q": "ზზზზზ-არარსებული"}).text
        assert "ვერაფერი მოიძებნა" in none and "ძებნის გასუფთავება" in none


def test_search_never_reaches_other_roles():
    sv = guide.search(guide.guide_for(D.SURVEYOR), "ტოკენ")
    assert sv == ()
    assert guide.search(guide.guide_for(D.ADMIN), "ტოკენ")


def test_search_query_is_escaped_and_bounded(db, people):
    with login(people["sv"], D.SURVEYOR) as c:
        html = c.get("/help", params={"q": "<script>alert(1)</script>" + "ა" * 300}).text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "ა" * 101 not in html


# ── navigation, print view, access ────────────────────────────────────────────
@pytest.mark.parametrize("key,role", ROLES)
def test_menu_has_help_for_every_role(db, people, key, role):
    with login(people[key], role) as c:
        html = c.get("/help").text
    assert 'href="/help" class="nav-item active" aria-current="page"' in html


def test_print_view_offers_pdf_and_uses_the_same_content(db, people):
    with login(people["mgr"], D.FIELD_MANAGER) as c:
        page, pdf = c.get("/help").text, c.get("/help/print").text
    assert 'onclick="window.print()"' in pdf and "Save as PDF" in pdf and 'href="/help/print"' in page
    steps = [st for s in guide.guide_for(D.FIELD_MANAGER) for t in s.topics for st in t.steps]
    for st in steps:                                      # the same text, rendered by the same macro
        esc = st.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        assert esc in page and esc in pdf


def test_anonymous_is_sent_to_login():
    with TestClient(app) as anon:
        for path in ("/help", "/help/print"):
            r = anon.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"].startswith("/login")


# ── the guide quotes only labels that exist ───────────────────────────────────
NOT_UI = {"Save as PDF", "PDF-ად შენახვა", "კომენტარი", "დაბრუნება", "PDF"}   # browser dialog / search examples
# Rendered from a Jinja conditional in items/detail.html: ✓ {{ 'გასწორდა' if NEGATIVE else 'გათვალისწინებულია' }} — დადასტურება (M)
DYNAMIC = {"✓ გასწორდა — დადასტურება (M)", "✓ გათვალისწინებულია — დადასტურება (M)"}


def test_every_quoted_label_exists_in_the_application():
    corpus = "\n".join(p.read_text(encoding="utf-8") for p in
                       [*ROOT.glob("app/templates/**/*.html"), ROOT / "app/domain.py", ROOT / "app/templating.py",
                        *ROOT.glob("app/routes/*.py")]
                       if "help" not in p.parts and p.name != "help.py")
    quoted = set()
    for role in D.ROLES:
        for s in guide.guide_for(role):
            for t in s.topics:
                for text in (*t.steps, t.note):
                    quoted |= set(re.findall(r"„([^“]+)“", text))
    missing = sorted(q for q in quoted - NOT_UI - DYNAMIC if q.strip("✓↩✗?▶ ") not in corpus and q not in corpus)
    assert missing == []
    assert "'გასწორდა' if item.verdict == D.NEGATIVE else 'გათვალისწინებულია' }} — დადასტურება (M)" in corpus
