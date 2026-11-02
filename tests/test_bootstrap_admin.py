"""პირველი ადმინისტრატორი — სინთეტიკური მონაცემი, დროებითი SQLite."""
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import User, UserRole

spec = importlib.util.spec_from_file_location("bootstrap_admin", Path(__file__).resolve().parents[1] / "scripts" / "bootstrap_admin.py")
boot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot)


def admins(db):
    return db.scalar(select(func.count(User.id)).join(UserRole).where(UserRole.role == D.ADMIN))


def test_creates_first_admin_once(db):
    assert boot.bootstrap(db, "ტესტის  ადმინი", "Admin@Example.com") == "created"
    u = db.scalar(select(User).where(User.email == "admin@example.com"))
    assert u.full_name == "ტესტის ადმინი" and u.has_role(D.ADMIN)
    assert boot.bootstrap(db, "ტესტის ადმინი", "admin@example.com") == "exists"
    assert boot.bootstrap(db, "სხვა", "other@example.com") == "admin_present"
    assert admins(db) == 1


def test_never_changes_existing_admins_or_users(db, people):
    assert boot.bootstrap(db, "ახალი", "new@example.com") == "admin_present"      # fixture has an admin
    assert db.scalar(select(User).where(User.email == "new@example.com")) is None


def test_existing_non_admin_email_is_not_promoted(db):
    db.add(User(full_name="მენეჯერი", name_key="მენეჯერი", email="mgr@example.com",
                roles=[UserRole(role=D.FIELD_MANAGER)]))
    db.commit()
    with pytest.raises(ValueError):
        boot.bootstrap(db, "მენეჯერი", "mgr@example.com")
    assert admins(db) == 0


@pytest.mark.parametrize("name,email", [("", "a@example.com"), ("სახელი", "not-an-email")])
def test_invalid_input(db, name, email):
    with pytest.raises(ValueError):
        boot.bootstrap(db, name, email)
