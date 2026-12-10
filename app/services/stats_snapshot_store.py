"""Durable statistics facts and atomic publication on PostgreSQL."""
from sqlalchemy import text

CONTROL = "qcp_stats"
SLOTS = ("qcp_stats_a", "qcp_stats_b")
LOCK_NS = 7317
WRITER = 0

# Column lists are static application SQL. The aliases preserve the existing metric queries.
ITEM_COLUMNS = (
    "id", "both_right", "cadcode", "checked_at", "close_reason", "dispute_count",
    "false_fix_count", "field_manager_id", "field_responded_at", "field_response",
    "first_sent_at", "is_legacy", "kind", "operator_id", "original_verdict",
    "protocol_number", "protocol_creator_id", "qc_error", "return_count", "sent_at",
    "state", "verdict", "zone",
)
FACTS = {
    "qc_items": (
        ", ".join(ITEM_COLUMNS)
        + ", json_build_object('sent_at_import_time', legacy_extra->'sent_at_import_time') AS legacy_extra",
        "WHERE state <> 'archived'",
        ("(id)", "(operator_id)", "(checked_at)", "(first_sent_at)", "(field_manager_id)",
         "(protocol_creator_id)", "(protocol_number)", "(cadcode varchar_pattern_ops)"),
    ),
    "qc_events": (
        "id, item_id, at, actor_id, actor_role, action, "
        "json_build_object('from', CASE WHEN action='reassigned' THEN data->'from' END, "
        "'to', CASE WHEN action='decision_changed' THEN data->'to' END, "
        "'verdict', data->'verdict', 'date_unknown', data->'date_unknown', "
        "'code_decisions', CASE WHEN action IN ('qcm_stand','qcm_field_right','qcm_both_right') "
        "THEN data->'code_decisions' END, 'decision_event_id', "
        "CASE WHEN action='decision_changed' THEN data->'decision_event_id' END) AS data, "
        "NULL::text AS comment, NULL::varchar(24) AS from_state, "
        "NULL::varchar(24) AS to_state, approx",
        "",
        ("(id)", "(item_id)", "(action, item_id)", "(at)"),
    ),
    "item_people": ("item_id, kind, user_id", "", ("(item_id, kind)", "(user_id, kind)")),
    "qc_item_codes": ("item_id, code", "", ("(item_id)", "(code)")),
    "qc_reviews": ("item_id, marks, source", "", ("(item_id)",)),
    "report_adjustments": (
        "id, operator_id, day, kind, delta, obligation_pct, created_at, created_by_id, "
        "revoked_at, revoked_by_id, NULL::text AS note",
        "WHERE revoked_at IS NULL", ("(operator_id, day)",),
    ),
    "defect_codes": (
        "code, name, \"group\", severity, page, description, sort, active", "", ("(code)",),
    ),
}
DECISIONS = "decision_change_requests"
HIDDEN = "qc_event_hidden"
REQUIRED = (*FACTS, DECISIONS, HIDDEN, "default_payloads")


def migration_sql():
    yield f"CREATE SCHEMA IF NOT EXISTS {CONTROL}"
    yield f"""CREATE TABLE IF NOT EXISTS {CONTROL}.refresh_state (
        singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
        slot smallint CHECK (slot IN (0, 1)),
        generation bigint NOT NULL DEFAULT 0,
        cutoff_at timestamptz,
        last_successful_refresh_at timestamptz,
        covered_slot_at timestamptz,
        manual_requested_at timestamptz,
        failed_at timestamptz,
        retry_at timestamptz,
        failure_category text
    )"""
    yield f"INSERT INTO {CONTROL}.refresh_state (singleton) VALUES (true) ON CONFLICT DO NOTHING"
    for schema in SLOTS:
        yield f"CREATE SCHEMA IF NOT EXISTS {schema}"
        for name, (columns, _, indexes) in FACTS.items():
            yield f"CREATE TABLE IF NOT EXISTS {schema}.{name} AS SELECT {columns} FROM public.{name} WITH NO DATA"
            for number, keys in enumerate(indexes):
                yield f"CREATE INDEX IF NOT EXISTS ix_{name}_{number} ON {schema}.{name} {keys}"
        yield f"""CREATE TABLE IF NOT EXISTS {schema}.{DECISIONS} (
            id integer, decision_event_id integer, to_decision varchar(24), item_id integer, status varchar(20)
        )"""
        yield f"CREATE TABLE IF NOT EXISTS {schema}.{HIDDEN} (event_id integer PRIMARY KEY)"
        yield f"""CREATE TABLE IF NOT EXISTS {schema}.default_payloads (
            endpoint text NOT NULL, role text NOT NULL, body jsonb NOT NULL, PRIMARY KEY (endpoint, role)
        )"""


def configured(db):
    return db.get_bind().dialect.name == "postgresql" and db.scalar(
        text("SELECT to_regclass('qcp_stats.refresh_state') IS NOT NULL")
    )


def state(db, *, lock=False):
    suffix = " FOR UPDATE NOWAIT" if lock else ""
    return db.execute(text(f"SELECT * FROM {CONTROL}.refresh_state WHERE singleton{suffix}")).mappings().one()


def writer_lock(db, *, shared=False):
    func = "pg_try_advisory_xact_lock_shared" if shared else "pg_try_advisory_xact_lock"
    return db.scalar(text(f"SELECT {func}(:namespace, :key)"), {"namespace": LOCK_NS, "key": WRITER})


def filter_lock(db):
    return db.scalar(text("SELECT pg_try_advisory_xact_lock(:namespace, 3)"), {"namespace": LOCK_NS})


def writer_running(db):
    return db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND classid = CAST(:namespace AS oid) AND objid = 0 AND objsubid = 2 AND mode = 'ExclusiveLock')
    """), {"namespace": LOCK_NS})


def slot_lock(db, slot, *, shared):
    func = "pg_try_advisory_xact_lock_shared" if shared else "pg_try_advisory_xact_lock"
    return db.scalar(text(f"SELECT {func}(:namespace, :key)"), {"namespace": LOCK_NS, "key": slot + 1})


def set_search_path(db, slot):
    schema = SLOTS[slot]
    relations = [schema + "." + name for name in REQUIRED]
    present = db.scalar(text("SELECT bool_and(to_regclass(name) IS NOT NULL) FROM unnest(CAST(:names AS text[])) AS t(name)"),
                        {"names": relations})
    if not present:
        raise RuntimeError("Incomplete statistics snapshot schema")
    db.execute(text(f"SET LOCAL search_path TO pg_catalog, {schema}, public, pg_temp"))
    # The ORM's existing hide rule must use the frozen visibility table without
    # putting its presence into the process cache for ordinary public queries.
    db.info["hid_tx"] = True


def pin(db):
    """READ COMMITTED recheck prevents pinning a slot that has since been recycled."""
    published = state(db)
    for _ in range(3):
        slot = published["slot"]
        if slot is None:
            return None
        if not slot_lock(db, slot, shared=True):
            return None
        current = state(db)
        if current["generation"] == published["generation"]:
            set_search_path(db, slot)
            return current
        published = current
    return None


def stage(db, slot):
    schema = SLOTS[slot]
    if not slot_lock(db, slot, shared=False):
        raise SnapshotBusy()
    db.execute(text(f"TRUNCATE {', '.join(schema + '.' + name for name in REQUIRED)}"))
    for name, (columns, where, _) in FACTS.items():
        db.execute(text(f"INSERT INTO {schema}.{name} SELECT {columns} FROM public.{name} {where}"))
    if db.scalar(text("SELECT to_regclass('public.decision_change_requests') IS NOT NULL")):
        db.execute(text(f"""INSERT INTO {schema}.{DECISIONS}
            SELECT id, decision_event_id, to_decision, item_id, status
            FROM public.{DECISIONS} WHERE status = 'approved'"""))
    if db.scalar(text("SELECT to_regclass('public.qc_event_hidden') IS NOT NULL")):
        db.execute(text(f"INSERT INTO {schema}.{HIDDEN} SELECT event_id FROM public.{HIDDEN}"))
    for name in (*FACTS, DECISIONS, HIDDEN):
        db.execute(text(f"ANALYZE {schema}.{name}"))


class SnapshotBusy(Exception):
    """The older slot still has an active reader."""


class SnapshotTooLarge(Exception):
    """The staging build exceeded its relation footprint budget."""


def footprint(db):
    """Exact PostgreSQL relation bytes at this point, excluding WAL and sort spill."""
    return db.execute(text("""
        SELECT n.nspname, sum(pg_table_size(c.oid))::bigint, sum(pg_indexes_size(c.oid))::bigint
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname IN ('qcp_stats', 'qcp_stats_a', 'qcp_stats_b') AND c.relkind = 'r'
        GROUP BY n.nspname
    """)).all()


def default_payload(db, slot, endpoint, role):
    return db.scalar(text(f"SELECT body FROM {SLOTS[slot]}.default_payloads WHERE endpoint=:ep AND role=:role"),
                     {"ep": endpoint, "role": role})


def put_payload(db, slot, endpoint, role, body):
    db.execute(text(f"INSERT INTO {SLOTS[slot]}.default_payloads VALUES (:ep, :role, CAST(:body AS jsonb))"),
               {"ep": endpoint, "role": role, "body": body})
