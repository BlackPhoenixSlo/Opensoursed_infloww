from __future__ import annotations

import contextlib
import logging
import time
from pathlib import Path

from sqlalchemy import Engine, MetaData, create_engine, event, inspect, text
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateIndex

from .engine import (
    _RETIRED_INDEXES,
    PERF_DOC_SEQ_INDEX,
    attach_perf,
    drop_retired_indexes,
    live_index_names,
    perf_attached,
    perf_db_path,
    perf_doc_seq_index_ok,
    perf_events_schema,
)

_log = logging.getLogger("of-relay.engine")

PREBUILD_SKIP_COLUMNS = frozenset({("ai_decisions", "offer_attempt_at")})
PREBUILD_SKIP_INDEXES = frozenset({"uq_promo_keep_one", "uq_grok_daily_cost_house"})
PREBUILD_YIELD_S = 1.0
PREBUILD_YIELD_AFTER_S = 0.25

PROMO_KEPT_DEDUPE = (
    "UPDATE promo_campaigns SET auto_reactivate = 0, keep_warning = 'kept_duplicate', "
    "keep_warning_at = CURRENT_TIMESTAMP WHERE auto_reactivate = 1 AND id <> ("
    "SELECT k.id FROM promo_campaigns k WHERE k.account_id = promo_campaigns.account_id "
    "AND k.auto_reactivate = 1 ORDER BY COALESCE(k.keep_ticked_at, k.created_at) DESC, k.id DESC LIMIT 1)")
# Lowest id kept, except the table's newest row: SQLite reuses max(id)+1, which a reader's id cursor would skip.
PERF_DOC_SEQ_DEDUPE = (
    "DELETE FROM perf_events WHERE doc_id IS NOT NULL AND seq IS NOT NULL AND id NOT IN ("
    "SELECT CASE WHEN MAX(id) = (SELECT MAX(id) FROM perf_events) THEN MAX(id) ELSE MIN(id) END "
    "FROM perf_events WHERE doc_id IS NOT NULL AND seq IS NOT NULL GROUP BY doc_id, seq)")


def funnel_name_globally_unique(insp) -> bool:
    if any(list(uc.get("column_names") or []) == ["name"]
           for uc in insp.get_unique_constraints("mass_message_funnels")):
        return True
    return any(ix.get("unique") and list(ix.get("column_names") or []) == ["name"]
               and ix.get("name") != "uq_mass_message_funnels_global_name"
               for ix in insp.get_indexes("mass_message_funnels"))


def model_tables(perf: bool) -> list:
    from .models import Base
    return [t for t in Base.metadata.sorted_tables if not perf or t.name != "perf_events"]


def perf_table():
    from .models import PerfEventRow
    return PerfEventRow.__table__.to_metadata(MetaData(), schema="perf")


def schema_sync_engine(db_path: Path, *, busy_timeout_ms: int = 30000) -> Engine:
    url = f"sqlite:///{db_path}"
    perf_db = perf_db_path(url)
    timeout_s = max(1.0, busy_timeout_ms / 1000.0)
    eng = create_engine(url, poolclass=NullPool, connect_args={"timeout": timeout_s})

    @event.listens_for(eng, "connect")
    def _on_connect(dbapi_conn, _record) -> None:   # noqa: ANN001
        dbapi_conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        if not attach_perf(dbapi_conn, perf_db):
            raise RuntimeError(f"perf sidecar {perf_db} not attached")
    return eng


def _statement_end(stmt_timeout_s: float | None, deadline_at: float | None) -> float | None:
    ends = [e for e in (
        time.monotonic() + stmt_timeout_s if stmt_timeout_s is not None else None,
        deadline_at,
    ) if e is not None]
    return min(ends) if ends else None


@contextlib.contextmanager
def _sqlite_deadline(conn, end: float | None):
    if end is None:
        yield
        return
    if time.monotonic() >= end:
        raise TimeoutError("prebuild deadline exceeded")
    raw = getattr(conn.connection, "driver_connection", None) or getattr(conn.connection, "connection", None)
    if raw is None or not hasattr(raw, "set_progress_handler"):
        yield
        return
    raw.set_progress_handler(lambda: 1 if time.monotonic() >= end else 0, 10000)
    try:
        yield
    finally:
        raw.set_progress_handler(None, 0)


def _yield_writers(deadline_at: float | None, yield_s: float) -> None:
    if yield_s <= 0:
        return
    pause = min(yield_s, max(0.0, deadline_at - time.monotonic())) if deadline_at is not None else yield_s
    if pause > 0:
        time.sleep(pause)


def _sqlite_meta(sync_engine, perf: bool):
    tables: dict[str | None, set[str]] = {None: set()}
    cols: dict[tuple[str | None, str], set[str]] = {}
    indexes: dict[tuple[str | None, str], set[str]] = {}
    with sync_engine.connect() as conn:
        dbs = {r[1] for r in conn.exec_driver_sql("PRAGMA database_list")}
        for sch in ((None, "perf") if perf and "perf" in dbs else (None,)):
            pref, arg = (f"{sch}.", f", '{sch}'") if sch else ("", "")
            tables[sch] = set()
            for kind, name, tbl in conn.exec_driver_sql(
                f"SELECT type, name, tbl_name FROM {pref}sqlite_master WHERE type IN ('table', 'index')"
            ):
                (tables[sch] if kind == "table" else indexes.setdefault((sch, tbl), set())).add(name)
            for tbl, cname in conn.exec_driver_sql(
                f"SELECT m.name, p.name FROM {pref}sqlite_master m "
                f"JOIN pragma_table_info(m.name{arg}) p WHERE m.type = 'table'"
            ):
                cols.setdefault((sch, tbl), set()).add(cname)
    return tables, cols, indexes


def catch_up_schema(sync_engine, *, perf: bool, report=None, prebuild: bool = False,
                    stmt_timeout_s: float | None = None, deadline_at: float | None = None,
                    before_index=None, yield_s: float = PREBUILD_YIELD_S,
                    yield_after_s: float = PREBUILD_YIELD_AFTER_S) -> set[tuple[str, str]]:
    from .models import GrokDailyCost, PerfEventRow

    def built(kind: str, name: str, table: str, t0: float) -> None:
        if report is not None:
            report(kind, name, table, time.monotonic() - t0)

    need_yield = False

    def maybe_yield() -> None:
        nonlocal need_yield
        if prebuild and need_yield:
            _yield_writers(deadline_at, yield_s)
            need_yield = False

    sq = _sqlite_meta(sync_engine, perf) if sync_engine.dialect.name == "sqlite" else None
    inspector = None if sq else inspect(sync_engine)
    t_names = (lambda s=None: sq[0].get(s, ())) if sq else (lambda s=None: inspector.get_table_names(schema=s))
    schema_tables = [(t, None) for t in model_tables(perf)]
    if perf and (("perf" in sq[0]) if sq else perf_attached(inspector)):
        schema_tables.append((perf_table(), "perf"))
        if "perf_events" in t_names():
            schema_tables.append((PerfEventRow.__table__, None))
    added: set[tuple[str, str]] = set()

    created_tbl = False
    for table_obj, schema in schema_tables:
        if table_obj.name in t_names(schema):
            continue
        if deadline_at is not None and time.monotonic() >= deadline_at:
            built("failed", table_obj.name, table_obj.name, time.monotonic())
            return added
        t0 = time.monotonic()
        table_obj.metadata.create_all(bind=sync_engine, tables=[table_obj])
        created_tbl = True
        built("table", table_obj.name, table_obj.name, t0)
    if sq:
        sq = _sqlite_meta(sync_engine, perf) if created_tbl else sq
    else:
        inspector = inspect(sync_engine)
    # alembic upgrade is never run: only additive nullable (or defaulted) columns and indexes land here; create_all skips existing tables.
    for table_obj, schema in schema_tables:
        table_name = table_obj.name
        if table_name not in t_names(schema):
            continue
        live_cols = sq[1].get((schema, table_name), ()) if sq else {
            c["name"] for c in inspector.get_columns(table_name, schema=schema)}
        for col in table_obj.columns:
            if col.name in live_cols:
                continue
            if prebuild and (table_name, col.name) in PREBUILD_SKIP_COLUMNS:
                continue
            # A NOT NULL column with no default would need a backfill: skipped.
            if not col.nullable and col.server_default is None:
                continue
            col_type = col.type.compile(dialect=sync_engine.dialect)
            default_clause = ""
            if col.server_default is not None:
                sd_text = getattr(col.server_default, "arg", None)
                if sd_text is not None:
                    default_clause = f" DEFAULT {sd_text}"
            null_clause = "" if col.nullable else " NOT NULL"
            maybe_yield()
            t0 = time.monotonic()
            end = _statement_end(stmt_timeout_s, deadline_at)
            with sync_engine.begin() as conn, _sqlite_deadline(conn, end):
                conn.execute(text(
                    f"ALTER TABLE {table_obj.fullname} "
                    f"ADD COLUMN {col.name} {col_type}{default_clause}{null_clause}"
                ))
            if prebuild and time.monotonic() - t0 >= yield_after_s:
                need_yield = True
            added.add((table_name, col.name))
            built("column", col.name, table_name, t0)

    if not prebuild:
        inspector = inspect(sync_engine)
        mutated = False
        # A legacy Creator with several Kept campaigns keeps its last ticked one, or the unique index cannot build.
        if "promo_campaigns" in t_names() and "uq_promo_keep_one" not in (
                sq[2].get((None, "promo_campaigns"), ()) if sq else {ix["name"] for ix in inspector.get_indexes("promo_campaigns")}):
            try:
                with sync_engine.begin() as conn:
                    n = conn.execute(text(PROMO_KEPT_DEDUPE)).rowcount
                if n:
                    _log.warning("promo_keep_dedupe: %s duplicate Kept campaign(s) unticked", n)
            except Exception:
                _log.exception("promo_keep_dedupe failed")
        if "grok_daily_cost" in t_names() and "uq_grok_daily_cost_house" not in (
                sq[2].get((None, "grok_daily_cost"), ()) if sq else {ix["name"] for ix in inspector.get_indexes("grok_daily_cost")}):
            try:
                with sync_engine.begin() as conn:
                    if sync_engine.dialect.name == "sqlite":
                        conn.exec_driver_sql("BEGIN IMMEDIATE")
                    dups = conn.execute(text(
                        "SELECT day, provider, SUM(cost_cents), SUM(call_count), MAX(is_capped), MAX(updated_at) "
                        "FROM grok_daily_cost WHERE account_id IS NULL "
                        "GROUP BY day, provider HAVING COUNT(*) > 1"
                    )).fetchall()
                    for day, provider, cost_cents, call_count, is_capped, updated_at in dups:
                        conn.execute(
                            text("DELETE FROM grok_daily_cost WHERE account_id IS NULL AND day = :d AND provider = :p"),
                            {"d": day, "p": provider},
                        )
                        conn.execute(
                            text(
                                "INSERT INTO grok_daily_cost "
                                "(day, account_id, provider, cost_cents, call_count, is_capped, updated_at) "
                                "VALUES (:d, NULL, :p, :c, :n, :cap, :u)"
                            ),
                            {"d": day, "p": provider, "c": cost_cents, "n": call_count,
                             "cap": is_capped, "u": updated_at},
                        )
                    conn.execute(CreateIndex(next(
                        ix for ix in GrokDailyCost.__table__.indexes if ix.name == "uq_grok_daily_cost_house"),
                        if_not_exists=True))
                mutated = True
                if dups:
                    _log.warning("grok_house_dedupe: merged %s duplicate house (day, provider) bucket(s)", len(dups))
            except Exception:
                _log.exception("grok_house_dedupe failed")
        if (sync_engine.dialect.name == "sqlite" and "mass_message_funnels" in t_names()
                and funnel_name_globally_unique(inspector)):
            mutated = True
            try:
                with sync_engine.connect() as conn:
                    conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
                    conn.commit()
                    try:
                        with conn.begin():
                            conn.exec_driver_sql("BEGIN IMMEDIATE")
                            conn.execute(text(
                                "CREATE TABLE _mass_message_funnels_new ("
                                "id INTEGER NOT NULL PRIMARY KEY, "
                                "user_id VARCHAR REFERENCES users (id) ON DELETE CASCADE, "
                                "name VARCHAR NOT NULL, "
                                "description TEXT, "
                                "opening_message TEXT NOT NULL, "
                                "vault_folder VARCHAR, "
                                "media_indices TEXT NOT NULL, "
                                "opening_vault_folder VARCHAR, "
                                "opening_media_indices TEXT, "
                                "steps_json TEXT NOT NULL, "
                                "created_at DATETIME NOT NULL, "
                                "updated_at DATETIME NOT NULL, "
                                "CONSTRAINT uq_mass_message_funnels_user_name UNIQUE (user_id, name))"
                            ))
                            conn.execute(text(
                                "INSERT INTO _mass_message_funnels_new "
                                "(id, user_id, name, description, opening_message, vault_folder, media_indices, "
                                "opening_vault_folder, opening_media_indices, steps_json, created_at, updated_at) "
                                "SELECT id, user_id, name, description, opening_message, vault_folder, media_indices, "
                                "opening_vault_folder, opening_media_indices, steps_json, created_at, updated_at "
                                "FROM mass_message_funnels"
                            ))
                            conn.execute(text("DROP TABLE mass_message_funnels"))
                            conn.execute(text("ALTER TABLE _mass_message_funnels_new RENAME TO mass_message_funnels"))
                    finally:
                        conn.exec_driver_sql("PRAGMA foreign_keys = ON")
                        conn.commit()
                inspector = inspect(sync_engine)
            except Exception:
                _log.exception("funnel_owner_catchup failed")
        if "login_sessions" in t_names() and "ip" in (
                sq[1].get((None, "login_sessions"), ()) if sq else {c["name"] for c in inspector.get_columns("login_sessions")}):
            try:
                with sync_engine.begin() as conn:
                    conn.execute(text("ALTER TABLE login_sessions DROP COLUMN ip"))
                _log.warning("login_sessions_drop_ip: raw ip column dropped")
                mutated = True
            except Exception:
                _log.exception("login_sessions_drop_ip failed")
            inspector = inspect(sync_engine)
        perf_schema = (None if not perf or "perf_events" in t_names() or "perf" not in sq[0] else "perf") if sq else perf_events_schema(inspector, perf)
        if ("perf_events" in t_names(perf_schema)
                and not perf_doc_seq_index_ok(inspector, perf_schema)):
            mutated = True
            try:
                if any(ix["name"] == PERF_DOC_SEQ_INDEX for ix in inspector.get_indexes("perf_events", schema=perf_schema)):
                    with sync_engine.begin() as conn:
                        conn.execute(text(f"DROP INDEX {perf_schema + '.' if perf_schema else ''}{PERF_DOC_SEQ_INDEX}"))
                    _log.warning("perf_doc_seq_index: wrong shape, dropped for rebuild")
                with sync_engine.begin() as conn:
                    n = conn.execute(text(PERF_DOC_SEQ_DEDUPE)).rowcount
                if n and n > 0:
                    _log.warning("perf_doc_seq_dedupe: %s duplicate (doc_id, seq) row(s) deleted", n)
            except Exception:
                _log.exception("perf_doc_seq_dedupe failed")
            inspector = inspect(sync_engine)
        if sq and mutated:
            sq = _sqlite_meta(sync_engine, perf)
    for table_obj, schema in schema_tables:
        table_name = table_obj.name
        if table_name not in t_names(schema):
            continue
        live = sq[2].get((schema, table_name), ()) if sq else live_index_names(sync_engine, inspector, table_name, schema)
        for ix in table_obj.indexes:
            if ix.name in live:
                continue
            if prebuild and ix.name in PREBUILD_SKIP_INDEXES:
                continue
            maybe_yield()
            if before_index is not None:
                before_index(table_name, schema)
            t0 = time.monotonic()
            end = _statement_end(stmt_timeout_s, deadline_at)
            try:
                with sync_engine.begin() as conn, _sqlite_deadline(conn, end):
                    conn.execute(CreateIndex(ix, if_not_exists=True))
                _log.info("created missing index %s on %s", ix.name, table_name)
            except Exception:
                _log.exception("failed to create missing index %s on %s", ix.name, table_name)
                if prebuild:
                    need_yield = True
                built("failed", ix.name, table_name, t0)
                if deadline_at is not None and time.monotonic() >= deadline_at:
                    return added
                continue
            if prebuild and time.monotonic() - t0 >= yield_after_s:
                need_yield = True
            built("index", ix.name, table_name, t0)
    if not prebuild and (not sq or any(r in sq[2].get((None, t), ()) for r, (t, _) in _RETIRED_INDEXES.items())):
        drop_retired_indexes(sync_engine)
    return added
