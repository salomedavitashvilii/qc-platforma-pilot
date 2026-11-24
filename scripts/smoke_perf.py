"""T-036 reproducible, synthetic-only HTTP/SQL baseline (no external server).

Build once with scripts/build_demo_db.py --items 45000 --out <temporary-dir>.
Run: python scripts/smoke_perf.py --data-dir <temporary-dir> --output report.md
Every worker benchmarks a fresh snapshot; the source demo is never modified.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
REPEATS = 5


def checked_demo(path: Path):
    """Reject non-temporary/linked/unmarked data before opening application DBs."""
    from scripts import build_demo_db as demo

    path = demo.check_target(path)
    if not path.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise ValueError("Only a generated demo in the temporary directory is allowed")
    marker = demo.read_marker(path / demo.DB_NAME)
    if marker is None or marker.get("items") != 45000:
        raise ValueError("Expected build_demo_db.py marker for exactly 45000 items")
    return path, marker


def readonly(path):
    return sqlite3.connect("file:" + quote(path.as_posix()) + "?mode=ro", uri=True)


def fixture_info(path, marker):
    with closing(readonly(path / "platform.db")) as db:
        count = db.execute("SELECT count(*) FROM qc_items").fetchone()[0]
        states = dict(db.execute("SELECT state, count(*) FROM qc_items GROUP BY state"))
    if count != 45000:
        raise ValueError(f"Actual item count is {count}, expected 45000")
    with (path / "platform.db").open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"marker": marker, "items": count, "states": states, "sha256": digest}


def isolate(source, target):
    """Copy only verified synthetic artifacts, then replace inherited app settings."""
    from scripts import build_demo_db as demo

    with closing(readonly(source / demo.DB_NAME)) as src, closing(sqlite3.connect(target / demo.DB_NAME)) as dst:
        src.backup(dst)
    for name in (demo.SOURCE_NAME, demo.SPORADIC_NAME):
        if (source / name).is_file():
            shutil.copyfile(source / name, target / name)
    for key in list(os.environ):
        if key.startswith("QCP_"):
            del os.environ[key]
    demo.isolate_env(target)
    os.environ.update(QCP_AGENT="1", QCP_DEMO_LOGIN="1", QCP_API_DOCS="1",
                      QCP_ARCHIVE="0", QCP_DECISION_CHANGE="0", QCP_WRITES_PAUSED="0",
                      QCP_PREQC_FIELD_VISIBLE="0", QCP_PREQC_PILOT_MVP="0")


class SqlMeter:
    """All SQLAlchemy engines, including auth and block-order auxiliary pool."""
    def __init__(self):
        self.count = 0

    def statement(self, *args):
        self.count += 1


def worker(mode, marker):
    from fastapi.testclient import TestClient
    from sqlalchemy import event, select
    from sqlalchemy.engine import Engine
    from app import domain as D
    from app.db import SessionLocal, engine
    from app.main import app
    from app.models import QcItem, User, UserRole

    roles = (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN, D.FIELD_MANAGER)
    with SessionLocal() as db:
        people = {role: db.scalar(select(User.id).join(UserRole).where(
            UserRole.role == role, User.active.is_(True)).order_by(User.id).limit(1)) for role in roles}
        item = db.scalar(select(QcItem.id).where(QcItem.operator_id == people[D.QC_OPERATOR],
                         QcItem.state == D.AWAITING_QC).order_by(QcItem.id).limit(1))
        admin_proto = db.scalar(select(QcItem.protocol_number).order_by(QcItem.id).limit(1))
        field_proto = db.scalar(select(QcItem.protocol_number).where(
            QcItem.field_manager_id == people[D.FIELD_MANAGER], QcItem.kind == D.SYSTEMATIC,
            QcItem.state == D.AWAITING_FIELD).order_by(QcItem.id).limit(1))
    if not all(people.values()) or item is None or field_proto is None:
        raise ValueError("Demo does not contain the required users/items")
    clients = {}
    for role in roles:
        client = clients[role] = TestClient(app)
        r = client.post("/login/demo", data={"user_id": people[role], "role": role},
                        headers={"origin": "http://testserver"}, follow_redirects=False)
        if r.status_code != 303 or not client.cookies:
            raise RuntimeError(f"Synthetic login failed: {role}, {r.status_code}")
    end = dt.date.fromisoformat(marker["today"])
    dates = urlencode({"date_from": (end - dt.timedelta(days=120)).isoformat(), "date_to": end.isoformat()})
    meter = SqlMeter()
    event.listen(Engine, "before_cursor_execute", meter.statement)

    def request(role, path, htmx=False):
        meter.count = 0
        start = time.perf_counter_ns()
        r = clients[role].get(path, headers={"HX-Request": "true"} if htmx else {}, follow_redirects=False)
        body = r.content
        ms = (time.perf_counter_ns() - start) / 1_000_000
        if r.status_code != 200 or not body:
            raise RuntimeError(f"{role} {path}: HTTP {r.status_code}")
        return {"ms": round(ms, 3), "sql": meter.count}

    def row(label, role, path, htmx=False, paired=False):
        return {"scenario": label, "role": role, "path": path, "htmx": htmx,
                "samples": [request(role, path, htmx)] if paired else []}

    try:
        if mode == "stats":
            path = "/api/stats?" + dates
            rows = [row("stats_api_first", D.ADMIN, path, paired=True),
                    row("stats_api_second", D.ADMIN, path, paired=True)]
        else:
            rows = [row("operator_home", D.QC_OPERATOR, "/"),
                    row("operator_queue", D.QC_OPERATOR, "/qc"),
                    row("operator_detail", D.QC_OPERATOR, f"/items/{item}"),
                    row("qcm_all", D.QC_MANAGER, "/qc?tab=all"),
                    row("admin_all", D.ADMIN, "/qc?tab=all"),
                    row("admin_htmx_search", D.ADMIN, "/qc?" + urlencode({"tab": "all", "protocol": admin_proto}), True),
                    row("manager_field", D.FIELD_MANAGER, "/field"),
                    row("manager_htmx_search", D.FIELD_MANAGER, "/field?" + urlencode({"protocol": field_proto}), True),
                    row("stats_page", D.ADMIN, "/stats?" + dates)]
            for r in rows:
                request(r["role"], r["path"], r["htmx"])  # one untimed warm-up
                r["samples"] = [request(r["role"], r["path"], r["htmx"]) for _ in range(REPEATS)]
        return rows
    finally:
        event.remove(Engine, "before_cursor_execute", meter.statement)
        for c in clients.values():
            c.close()
        # Windows cannot remove a worker snapshot while either pool holds its file.
        from app.services import block_order
        for auxiliary in block_order._AUX.values():
            auxiliary.dispose()
        engine.dispose()


def render_report(info, rows):
    lines = ["# T-036 synthetic performance baseline", "",
             f"- Code SHA: `{info['sha']}`; tracked changes: `{info['dirty']}`.",
             f"- Benchmark script SHA256: `{info.get('script_sha256', 'not recorded')}`.",
             f"- Fixture: {info['fixture']['items']} items; SHA256 `{info['fixture']['sha256']}`.",
             f"- Generator marker: `{json.dumps(info['fixture']['marker'], sort_keys=True)}`.",
             f"- Environment: {info['system']}; Python {platform.python_version()}; {info['versions']}.",
             f"- Measured at: {dt.datetime.now(dt.timezone.utc).isoformat()}.", "",
             "## Method", "",
             "Local FastAPI TestClient, sequential requests; includes middleware, SQL, rendering and full response body. "
             "Excludes process startup, login, browser/assets and network. SQL counts statement executions across ALL "
             "SQLAlchemy engines, including auth and the auxiliary pool; no SQL text or names are recorded.", "",
             "Each worker uses a fresh SQLite backup of the verified synthetic fixture. The nine page scenarios have "
             "one untimed warm-up followed by five measured requests. Stats API has five independent fresh-process "
             "pairs: first request then immediate second request in the same authenticated session. OS disk cache is "
             "not flushed; 'first' means first application request, not cold physical disk. Browser Session Cache is not tested.", "",
             "Stats dates are explicit and fixed relative to the generator date (120 days through demo today). "
             "Use the SAME source fixture, machine, flags, scenario order and script for before/after comparisons; run "
             "without competing tests/servers. Timings are local SQLite diagnostics, not Production PostgreSQL predictions.", "",
             "Flags: QCP_AGENT=1, QCP_DEMO_LOGIN=1, QCP_API_DOCS=1; archive, decision change, write pause and field PreQC visibility OFF. "
             "Inherited QCP settings are replaced. No real credentials or data are used.", "",
             "| Scenario | Role | Request | Median ms | Median SQL | 5 times (ms) | 5 SQL counts |",
             "|---|---|---|---:|---:|---|---|"]
    for row in rows:
        times = [x["ms"] for x in row["samples"]]
        sql = [x["sql"] for x in row["samples"]]
        lines.append(f"| {row['scenario']} | {row['role']} | `{row['path']}`"
                     f"{' (HTMX)' if row['htmx'] else ''} | {statistics.median(times):.3f} | "
                     f"{statistics.median(sql):g} | {', '.join(map(str, times))} | {', '.join(map(str, sql))} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", choices=("pages", "stats"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    source, marker = checked_demo(args.data_dir)
    if args.worker:
        with tempfile.TemporaryDirectory(prefix="qcp-perf-worker-") as temp:
            isolate(source, Path(temp))
            print(json.dumps(worker(args.worker, marker)))
        return 0
    if args.output is None:
        parser.error("--output is required")
    fixture = fixture_info(source, marker)
    rows = []
    for mode in ["pages"] + ["stats"] * REPEATS:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--data-dir", str(source), "--worker", mode],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        if r.returncode:
            raise RuntimeError(f"{mode} worker failed:\n{r.stderr[-2500:]}")
        measured = json.loads(r.stdout)
        if mode == "pages":
            rows.extend(measured)
        elif not any(x["scenario"] == "stats_api_first" for x in rows):
            rows.extend(measured)
        else:
            for target, new in zip(rows[-2:], measured):
                target["samples"].extend(new["samples"])
    if fixture_info(source, marker) != fixture:
        raise RuntimeError("Source synthetic fixture changed during the benchmark")
    info = {"fixture": fixture,
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "dirty": bool(subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT)),
            "system": f"{platform.system()} {platform.machine()}, {os.cpu_count()} logical CPUs",
            "versions": ", ".join(f"{p}={importlib.metadata.version(p)}" for p in ("fastapi", "sqlalchemy", "httpx"))}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_report(info, rows), encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
