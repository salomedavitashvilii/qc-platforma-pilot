# -*- coding: utf-8 -*-
"""
პირველი ადმინისტრატორი ცარიელ ბაზაში (production-ში დემო შესვლა გამორთულია, Google-ით კი მხოლოდ
რეგისტრირებული ელფოსტა შედის). შემდეგ ყველა სხვა მომხმარებელს ის ქმნის: ადმინისტრირება → მომხმარებლები.

    $env:QCP_DATABASE_URL    = "<qcp_pilot_app-ის URL — ეკრანზე არ იბეჭდება>"
    $env:QCP_DATABASE_EXPECT = "qcp_pilot"
    $env:QCP_ADMIN_EMAIL     = "name@example.com"     # Google ანგარიშის ზუსტი ელფოსტა
    $env:QCP_ADMIN_NAME      = "სახელი გვარი"
    python scripts\\bootstrap_admin.py

🔐 უსაფრთხოება: ცხრილებს არ ქმნის და არ შლის (ჯერ Pilot-ის პირველი deploy); თუ აქტიური ადმინი უკვე
არსებობს — არაფერს ცვლის; არსებულ მომხმარებელს როლს არ უცვლის. განმეორებით გაშვება უსაფრთხოა.
"""
import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# სესიის გასაღები სკრიპტს არ სჭირდება — მხოლოდ ამ პროცესისთვის (app.config მას სერვერულ ბაზაზე ითხოვს)
os.environ.setdefault("QCP_SESSION_SECRET", secrets.token_hex(32))

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def bootstrap(db, name: str, email: str) -> str:
    """'created' | 'exists' (ეს ელფოსტა უკვე ადმინია) | 'admin_present' (სხვა ადმინი უკვე არის)."""
    from sqlalchemy import func, select

    from app import domain as D
    from app.models import User, UserRole
    from app.security import audit
    from app.services.people import name_key

    email = email.strip().lower()
    name = " ".join(name.split())
    if not name or not EMAIL_RE.match(email):
        raise ValueError("QCP_ADMIN_NAME and a valid QCP_ADMIN_EMAIL are required")
    same = db.scalar(select(User).where(func.lower(User.email) == email))
    if same is not None and same.active and same.has_role(D.ADMIN):
        return "exists"
    admins = db.scalar(select(func.count(User.id)).join(UserRole).where(
        UserRole.role == D.ADMIN, User.active.is_(True)))
    if admins:
        return "admin_present"
    if same is not None:
        raise ValueError("this e-mail belongs to an existing non-admin user — change roles in the admin page")
    u = User(full_name=name, name_key=name_key(name), email=email, roles=[UserRole(role=D.ADMIN)])
    db.add(u)
    db.flush()
    audit(db, None, "bootstrap_admin", "user", u.id, {"email": email}, None)
    db.commit()
    return "created"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    for key in ("QCP_DATABASE_URL", "QCP_DATABASE_EXPECT", "QCP_ADMIN_EMAIL", "QCP_ADMIN_NAME"):
        if not os.environ.get(key, "").strip():
            raise SystemExit(f"{key} is not set")
    from sqlalchemy import inspect

    from app.db import SessionLocal, engine, verify_database
    verify_database()
    if not inspect(engine).has_table("users"):
        raise SystemExit("tables do not exist yet — deploy the Pilot once, then run this script")
    with SessionLocal() as db:
        result = bootstrap(db, os.environ["QCP_ADMIN_NAME"], os.environ["QCP_ADMIN_EMAIL"])
    print({"created": "  ✓ ადმინისტრატორი შეიქმნა",
           "exists": "  ✓ ეს ელფოსტა უკვე ადმინისტრატორია — არაფერი შეცვლილა",
           "admin_present": "  ✓ აქტიური ადმინისტრატორი უკვე არსებობს — არაფერი შეცვლილა"}[result])
    return 0


if __name__ == "__main__":
    sys.exit(main())
