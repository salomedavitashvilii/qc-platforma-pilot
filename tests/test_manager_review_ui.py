# -*- coding: utf-8 -*-
"""Manager Review Workflow — UI (Backend b5be3a8): ამზომველს / მენეჯერს სწორი ფორმა და ტექსტი; მენეჯერის დადასტურება /
ამზომველთან დაბრუნება (სავალდებულო მიზეზი); ამზომველი მენეჯერთან გაგზავნილ პასუხს ვეღარ ცვლის. გამოგონილი მონაცემი."""
from app import domain as D
from tests.test_decision_change import _do
from tests.test_manager_review import returned_mr
from tests.test_preqc_access import login

FIELD_FORM = 'name="action" value="field_respond"'


def page(people, who, role, it):
    return login(people[who], role).get(f"/items/{it.id}").text


def test_awaiting_field_only_surveyor_answers_manager_sees(db, people):
    it = returned_mr(db, people, "7990301")
    sv = page(people, "sv", D.SURVEYOR, it)
    assert FIELD_FORM in sv and "პასუხი ჯერ საველე მენეჯერს გადაეგზავნება დასადასტურებლად" in sv
    assert "გაგზავნის შემდეგ პასუხს ვეღარ შეცვლით" in sv
    mg = page(people, "mgr", D.FIELD_MANAGER, it)                                 # 2026-11-20: ხედავს, არ პასუხობს
    assert it.protocol_number in mg and FIELD_FORM not in mg
    assert 'value="manager_approve"' not in mg                                   # პასუხამდე — დასადასტურებელი არაფერია


def test_awaiting_manager_buttons_texts_and_surveyor_locked(db, people):
    it = returned_mr(db, people, "7990302")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_MANAGER
    mg = page(people, "mgr", D.FIELD_MANAGER, it)
    assert 'value="manager_approve"' in mg and "✓</span> პასუხის დადასტურება" in mg and "↩</span> ამზომველთან დაბრუნება" in mg   # T-070: ნიშანი aria-hidden-ში
    assert 'data-require="#c-m"' in mg and "(ამზომველთან დაბრუნებისას სავალდებულო)" in mg
    assert "„არ ვეთანხმები“ — დადასტურება" not in mg
    sv = page(people, "sv", D.SURVEYOR, it)
    assert FIELD_FORM not in sv and "მის შეცვლას ვერ შეძლებთ, სანამ მენეჯერი არ დაგიბრუნებთ" in sv


def test_disagree_keeps_existing_texts(db, people):
    it = returned_mr(db, people, "7990303")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები")
    mg = page(people, "mgr", D.FIELD_MANAGER, it)
    assert "✓</span> „არ ვეთანხმები“ — დადასტურება" in mg and "ამზომველი არ ეთანხმება კონტროლის გადაწყვეტილებას" in mg


def test_qc_roles_unchanged(db, people):
    it = returned_mr(db, people, "7990304")
    for who, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER)):
        h = page(people, who, role, it)
        assert FIELD_FORM not in h and 'value="manager_approve"' not in h, who


def _header_date(html):
    import re
    m = re.search(r'<h2>ველის პასუხი</h2>(.*?)</div>', html, re.S)
    return "muted small" in m.group(1) if m else None


def test_field_card_date_only_with_current_answer(db, people):
    import datetime as dt
    it = returned_mr(db, people, "7990305")                       # ახალი ციკლი: წინა პასუხის თარიღი რჩება, პასუხი — NULL
    assert it.field_response is None and it.field_responded_at is not None
    assert _header_date(page(people, "sv", D.SURVEYOR, it)) is False
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert _header_date(page(people, "mgr", D.FIELD_MANAGER, it)) is True
    # მიგრირებული ოქმის სიმულაცია (migrate_returned_to_manager: AWAITING_FIELD, field_response → NULL, თარიღი რჩება)
    it2 = returned_mr(db, people, "7990306")
    it2.field_responded_at = dt.datetime(2026, 9, 1, 10, 0)
    db.commit()
    h = page(people, "mgr", D.FIELD_MANAGER, it2)
    assert _header_date(h) is False
    assert "tl a-field_responded" in h                                                # ისტორიაში წინა პასუხი რჩება


def test_manager_text_new_cycle_no_answer_instead_of_surveyor(db, people):
    """2026-11-21 (UI): მენეჯერს — ახალი ციკლის ტექსტი; ძველი „ამზომველის ნაცვლად უპასუხეთ“ — არსად."""
    it = returned_mr(db, people, "7990311")
    mg = page(people, "mgr", D.FIELD_MANAGER, it)
    assert "ამ ოქმზე პასუხობს ამზომველი" in mg and "მხოლოდ თქვენი დადასტურების შემდეგ" in mg
    for who, role in (("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        html = page(people, who, role, it)
        assert "ამზომველის ნაცვლად" not in html and "დამატებით დადასტურებას არ საჭიროებს" not in html
    assert "ამ ოქმზე პასუხობს ამზომველი" not in page(people, "sv", D.SURVEYOR, it)
