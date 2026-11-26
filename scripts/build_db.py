# -*- coding: utf-8 -*-
"""
პროტოტიპის ბაზის აწყობა ნულიდან:

  1. სქემა (ცხრილები)
  2. ცნობარები — ხარვეზის კოდები, მივლინებები, პარამეტრები
  3. ადამიანები და გუნდები — Field Group + კონტროლის ცხრილის ოპერატორები
  4. ძველი კონტროლის ცხრილის გადმოტანა (data/raw/control — fetch_sheets.py)
  5. Pre-QC — სადემონსტრაციო გუნდი და ფიქსირებული შედეგები

გაშვება:  .venv\\Scripts\\python.exe scripts\\build_db.py
⚠️ data/platform.db თავიდან იქმნება — პროტოტიპში შეტანილი ცვლილებები იკარგება.

🔐 T-043 (QA P1, 2026-11-25): სკრიპტი უარს ამბობს **ნებისმიერ** წაშლამდე / ჩაწერამდე, თუ:
   • ბაზა SQLite არ არის (PostgreSQL / სერვერული);
   • RENDER=true;
   • ბაზის ფაილი ზუსტად DATA_DIR/platform.db არ არის (სხვა ფაილი არ წაიშლება / არ შეივსება);
   • სამიზნე ბაზაში უკვე არის ოქმები (qc_items) — ან მისი წაკითხვა ვერ მოხერხდა.
   გადაფარვის (force) მექანიზმი არ არსებობს.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

import os  # noqa: E402
import sqlite3  # noqa: E402
import urllib.parse  # noqa: E402

from app import config  # noqa: E402
from app.config import DATA_DIR  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app import models  # noqa: E402,F401
from app.services import legacy_import, preqc_demo, seed  # noqa: E402


def refuse_reason(db_url=None, render=None, data_dir=None) -> str | None:
    """None — აწყობა დასაშვებია; სხვა შემთხვევაში უარის მიზეზი. მხოლოდ კითხვა (ფაილი — read-only)."""
    db_url = config.DATABASE_URL if db_url is None else db_url
    render = os.environ.get("RENDER", "") if render is None else render
    db_file = Path(DATA_DIR if data_dir is None else data_dir) / "platform.db"
    if not db_url.startswith("sqlite:///"):
        return "refused: the database is not SQLite (PostgreSQL / server database)"
    if str(render).strip().lower() == "true":
        return "refused: RENDER=true"
    try:
        if Path(db_url[len("sqlite:///"):]).resolve() != db_file.resolve():
            return "refused: the configured database file is not DATA_DIR/platform.db"
    except OSError:
        return "refused: the database path cannot be resolved"
    if not db_file.exists():
        return None
    uri = "file:" + urllib.parse.quote(str(db_file).replace("\\", "/")) + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='qc_items'").fetchone()
            n = con.execute("SELECT count(*) FROM qc_items").fetchone()[0] if has else 0
        finally:
            con.close()
    except sqlite3.Error:
        return "refused: the existing database cannot be read (fail closed)"
    if n:
        return f"refused: the target database already contains {n} items (qc_items)"
    return None


def main():
    why = refuse_reason()                     # 🔐 ნებისმიერ წაშლამდე / ჩაწერამდე
    if why:
        sys.exit(why)
    t0 = time.time()
    db_file = DATA_DIR / "platform.db"
    engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_file) + suffix)
        if p.exists():
            p.unlink()
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed.seed_reference(db)
        print("✓ ცნობარები")
        seed.seed_people(db)
        db.commit()
        print("✓ ადამიანები და გუნდები:", db.query(models.User).count(), "მომხმარებელი,",
              db.query(models.Team).count(), "გუნდი")
        rep = legacy_import.import_control(db)
        db.commit()
        print("✓ ძველი ცხრილი:", json.dumps({k: rep[k] for k in (
            "source_rows", "records", "unique_items", "duplicates", "states", "verdicts",
            "planner_links", "unmatched_planner_names", "aliases_loaded", "surveyors_from_regfieldall",
            "duplicates_sporadic_kept", "legacy_review_marks")}, ensure_ascii=False))
        demo = preqc_demo.build_demo(db)
        db.commit()
        print("✓ Pre-QC (დემო):", demo)
    finally:
        db.close()
    print(f"მზადაა — {time.time() - t0:.1f} წმ → {db_file}")


if __name__ == "__main__":
    main()
