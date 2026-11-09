# -*- coding: utf-8 -*-
"""
Distributor-ის ერთი იმპორტის გაუქმება — ბრძანების ხაზიდან (იგივე ლოგიკა, რაც ადმინის გვერდზე:
`app/services/import_rollback.py`). ბრაუზერში: განაწილება → იმპორტი → იმპორტის # → „იმპორტის გაუქმება“.

  python scripts/import_rollback.py --run 1                                 # მხოლოდ ჩვენება
  python scripts/import_rollback.py --run 1 --apply --expect N --plan HASH  # წაშლა (N და HASH — ჩვენებიდან)
  ... --include-touched                                                     # ის ოქმებიც, რომლებზეც იმუშავეს

🔐 რეალურ ბაზაზე უშვებს ადამიანი; აგენტი — მხოლოდ დემოზე (`app/config.py`).
"""
import argparse
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
# სესიებს სკრიპტი არ იყენებს; config.py კი სერვერის ბაზასთან გასაღებს ითხოვს — ერთჯერადი, არსად ინახება.
os.environ.setdefault("QCP_SESSION_SECRET", secrets.token_urlsafe(48))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import DATABASE_URL  # noqa: E402
from app.services import import_rollback as R  # noqa: E402


def _target(url: str) -> str:
    u = make_url(url)
    return f"SQLite: {u.database}" if u.drivername.startswith("sqlite") else f"{u.drivername}: {u.host or ''}/{u.database or ''}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Distributor-ის იმპორტის გაუქმება")
    ap.add_argument("--run", type=int, required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect", type=int)
    ap.add_argument("--plan", default="")
    ap.add_argument("--include-touched", action="store_true")
    a = ap.parse_args(argv)
    print(f"ბაზა: {_target(DATABASE_URL)}")
    from app.db import verify_database
    verify_database()
    with Session(create_engine(DATABASE_URL, future=True)) as db:
        try:
            pl = R.plan(db, a.run, a.include_touched)
        except R.RollbackError as e:
            print(f"✗ {e}")
            return 2
        run = pl["run"]
        print(f"იმპორტი #{run.id}: {run.at:%d.%m.%Y %H:%M} · {(run.source or {}).get('filename', '—')}")
        print(f"ოქმი: {len(pl['items'])} · წაიშლება: {len(pl['delete_ids'])} · რჩება (იმუშავეს): {len(pl['keep'])}")
        print("სხვა იმპორტები (უცვლელი რჩება): " + (", ".join(f"#{k} — {v}" for k, v in pl["others"].items()) or "—"))
        for r in pl["items"]:
            if r.id in pl["busy"]:
                print(f"  ⚠ {r.protocol_number}: " + "; ".join(pl["busy"][r.id]))
        if pl["shared"]:
            print("✗ სხვა იმპორტის ნიშნიანი ოქმები: " + ", ".join(pl["shared"]))
        if not a.apply:
            flag = " --include-touched" if a.include_touched else ""
            print(f"\nარაფერი წაშლილა. წასაშლელად: --run {a.run}{flag} --apply --expect {len(pl['delete_ids'])} --plan {pl['hash']}")
            return 0
        try:
            res = R.execute(db, a.run, None, include_touched=a.include_touched, expected_hash=a.plan,
                            expected_count=a.expect if a.expect is not None else -1)
        except R.RollbackError as e:
            print(f"✗ {e}")
            return 3
        print(f"✓ წაიშალა {res['deleted']} ოქმი; რჩება {res['kept']}; იმპორტის ჩანაწერი "
              + ("წაიშალა." if res["run_removed"] else "რჩება."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
