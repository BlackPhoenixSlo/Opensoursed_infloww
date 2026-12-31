from __future__ import annotations

import asyncio
import contextlib
import os
import re
import sqlite3
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import AsyncIterator, Literal

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, delete, event, literal, select, update
from sqlalchemy import exc as sqla_exc
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool
from sqlalchemy.util import queue as sqla_queue

from . import commit_watch

HERE = Path(__file__).resolve().parent
load_dotenv(HERE.parent / ".env", override=False)

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    f"sqlite+aiosqlite:///{HERE.parent / 'chatterly.db'}",
)


def sync_database_url(url: str | None = None) -> str:
    return (DATABASE_URL if url is None else url).replace("+aiosqlite", "").replace("+asyncpg", "")


def sidecar_path(suffix: str, url: str | None = None) -> Path | None:
    from sqlalchemy.engine import make_url

    u = sync_database_url(url)
    if not u.startswith("sqlite") or ":memory:" in u or "mode=memory" in u:
        return None
    db = make_url(u).database
    if not db:
        return None
    p = Path(db)
    side = p.with_name(f"{p.stem}{suffix}")
    if side == p:
        raise ValueError(f"sidecar {suffix!r} would overwrite the DB {p}")
    return side


def perf_db_path(url: str | None = None) -> Path | None:
    return sidecar_path(".perf_events.db", url)


PERF_DB = perf_db_path()
_perf_attach_logged = False


def attach_perf(dbapi_conn, perf_db: Path | None) -> bool:
    global _perf_attach_logged
    if perf_db is None:
        return True
    cur = dbapi_conn.cursor()
    try:
        cur.execute("ATTACH DATABASE ? AS perf", (str(perf_db),))
        cur.execute("PRAGMA perf.journal_mode=WAL")
        cur.execute("PRAGMA perf.synchronous=NORMAL")
        cur.execute("PRAGMA perf.cache_size=-64000")
        cur.execute("PRAGMA perf.mmap_size=268435456")
        return True
    except Exception:
        try:
            cur.execute("DETACH DATABASE perf")
        except Exception:
            pass
        if not _perf_attach_logged:
            import logging
            logging.getLogger("of-relay.engine").exception(
                "perf_events: %s not attached, perf reads/writes on this connection fail", perf_db)
        _perf_attach_logged = True
        return False
    finally:
        cur.close()


_read_only_engine = None


def read_only_sync_engine():
    global _read_only_engine
    if _read_only_engine is None:
        url = sync_database_url()
        sqlite = url.startswith("sqlite")
        # NullPool: callers run in asyncio.to_thread; pooled fds hit EMFILE in the relay.
        eng = create_engine(url, poolclass=NullPool, hide_parameters=True,
                            connect_args={"check_same_thread": False} if sqlite else {})
        if sqlite:
            @event.listens_for(eng, "connect")
            def _read_only(dbapi_conn, _record):   # noqa: ANN001
                attach_perf(dbapi_conn, PERF_DB)
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA query_only=1")
                cur.execute("PRAGMA busy_timeout=5000")
                cur.close()
        _read_only_engine = eng
    return _read_only_engine


_is_sqlite = DATABASE_URL.startswith("sqlite")

# Bounded pool: unbounded overflow under a request pile-up opened a thread + schema parse per session (measured 200+ connections, p95 1-6 s); SQLite has one writer anyway.
POOL_SIZE = int(os.environ.get("CHATTERLY_DB_POOL_SIZE", "8"))
SPILL_AFTER_S = float(os.environ.get("CHATTERLY_DB_SPILL_AFTER_S", "2.0"))
# Spills are capped: uncapped, a flood spilled 2,856 connections/threads with no plateau.
MAX_SPILL = int(os.environ.get("CHATTERLY_DB_MAX_SPILL", "24"))
WAIT_MAX_S = float(os.environ.get("CHATTERLY_DB_WAIT_MAX_S", "30"))


# Set only in the OF-cache writer task: it spills past the cap, since a timeout there drops inbound OF frames whose SSE already went out.
UNCAPPED: ContextVar[bool] = ContextVar("db_checkout_uncapped", default=False)


class _SpillQueuePool(AsyncAdaptedQueuePool):

    def _do_get(self):
        if self._overflow >= 0:
            try:
                return self._pool.get(True, self._timeout)
            except sqla_queue.Empty:
                pass
            if self._inc_overflow():
                self.spills += 1
            elif UNCAPPED.get():
                with self._overflow_lock:
                    self._overflow += 1
                self.uncapped += 1
            else:
                self.capped += 1
                try:
                    return self._pool.get(True, WAIT_MAX_S)
                except sqla_queue.Empty:
                    pass
                raise sqla_exc.TimeoutError(
                    f"DB pool busy: {self.size()} + {self._max_overflow} spill connections out, "
                    f"waited {self._timeout + WAIT_MAX_S:.0f} s", code="3o7r")
        else:
            try:
                return self._pool.get(False)
            except sqla_queue.Empty:
                pass
            self._inc_overflow()
        try:
            return self._create_connection()
        except BaseException:
            self._dec_overflow()
            raise

    spills = 0
    capped = 0
    uncapped = 0


_POOL_ARGS = {"poolclass": _SpillQueuePool, "pool_size": POOL_SIZE, "max_overflow": MAX_SPILL,
              "pool_timeout": SPILL_AFTER_S}
_pooled = (
    _is_sqlite
    and ":memory:" not in DATABASE_URL
    and "mode=memory" not in DATABASE_URL
    and os.environ.get("CHATTERLY_DB_NULLPOOL") != "1"
)


WAL_LIMIT_BYTES = 64 * 1024 * 1024


def _set_sqlite_pragmas(dbapi_conn, connection_record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA cache_size=-64000")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.execute("PRAGMA mmap_size=268435456")
    cur.execute("PRAGMA temp_store=MEMORY")
    cur.execute(f"PRAGMA journal_size_limit={WAL_LIMIT_BYTES}")
    cur.close()
    connection_record.info["perf"] = attach_perf(dbapi_conn, PERF_DB)


def _reattach_perf(dbapi_conn, connection_record, _proxy) -> None:
    if not connection_record.info.get("perf", True):
        connection_record.info["perf"] = attach_perf(dbapi_conn, PERF_DB)


def null_pool_sync_engine() -> Engine:
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    sync_url = sync_database_url()
    sqlite = sync_url.startswith("sqlite")
    made = create_engine(sync_url, poolclass=NullPool,
                         connect_args={"check_same_thread": False} if sqlite else {})
    if sqlite:
        event.listen(made, "connect", _set_sqlite_pragmas)
    return made


# SQLAlchemy runs PRAGMA read_uncommitted on every pool checkout reset; only connections switched to READ UNCOMMITTED need it.
def _install_fast_sqlite_isolation(sync_engine) -> None:
    dialect = sync_engine.dialect
    orig = dialect.set_isolation_level
    read_uncommitted: set[int] = set()

    def _set(dbapi_connection, level):
        cid = id(dbapi_connection)
        if level == "AUTOCOMMIT":
            dbapi_connection.isolation_level = None
            return
        if level == "SERIALIZABLE" and cid not in read_uncommitted:
            dbapi_connection.isolation_level = ""
            return
        orig(dbapi_connection, level)
        if level == "READ UNCOMMITTED":
            read_uncommitted.add(cid)
        else:
            read_uncommitted.discard(cid)

    dialect.set_isolation_level = _set

    def _on_close(dbapi_connection, _rec) -> None:
        read_uncommitted.discard(id(dbapi_connection))

    event.listen(sync_engine.pool, "close", _on_close)
    event.listen(sync_engine.pool, "close_detached", _on_close)


def _make_engine(url: str, pooled: bool) -> AsyncEngine:
    made = create_async_engine(
        url,
        echo=os.environ.get("DB_ECHO") == "1",
        # A failed statement's text carries bound values and the 500 handler stores str(exc): a 2FA seed or key would leak.
        hide_parameters=True,
        connect_args={"check_same_thread": False, "factory": commit_watch.Connection} if url.startswith("sqlite") else {},
        future=True,
        **(_POOL_ARGS if pooled else {}),
    )
    if url.startswith("sqlite"):
        _install_fast_sqlite_isolation(made.sync_engine)
        event.listen(made.sync_engine, "connect", _set_sqlite_pragmas)
        event.listen(made.sync_engine, "checkout", _reattach_perf)
    return made


engine: AsyncEngine = _make_engine(DATABASE_URL, _pooled)
from . import write_telemetry as _write_telemetry  # noqa: E402
_write_telemetry.instrument(engine)

async_session_factory = async_sessionmaker(
    engine,
    expire_on_commit=False,
    class_=AsyncSession,
)


@asynccontextmanager
async def get_session() -> AsyncIterator[AsyncSession]:
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# SQLite takes the write lock for a DELETE/UPDATE even when it matches no row; probe first so idle pruners never block writers.
async def _any_row(s: AsyncSession, model, where) -> bool:
    return (await s.execute(select(literal(1)).select_from(model).where(*where).limit(1))).first() is not None


async def delete_if_any(s: AsyncSession, model, *where) -> int:
    if not await _any_row(s, model, where):
        return 0
    return (await s.execute(delete(model).where(*where))).rowcount or 0


async def update_if_any(s: AsyncSession, model, *where, values: dict,
                        synchronize_session: Literal["auto", False] = "auto") -> int:
    if not await _any_row(s, model, where):
        return 0
    return (await s.execute(update(model).where(*where).values(**values)
                            .execution_options(synchronize_session=synchronize_session))).rowcount or 0


# Drop each only once its replacement exists, so a failed CREATE never leaves the table without both.
_RETIRED_INDEXES = {
    "ix_messages_account_fan_time": ("messages", "ix_messages_chat_seq"),
    "ix_messages_dir_created": ("messages", "ix_messages_dir_created_fan"),
    "ix_messages_automation_kind": ("messages", "ix_messages_automation_sent"),
    "ix_messages_saved_reply": ("messages", "ix_messages_script_sales"),
    "ix_tracking_clicks_link_time": ("tracking_clicks", "ix_tracking_clicks_stats"),
    "ix_chats_last_msg": ("chats", "ix_chats_account_last_msg"),
    "ix_vault_sends_media": ("vault_sends", "ix_vault_sends_stats"),
    "ix_tx_status_occurred": ("transactions", "ix_tx_uncleared"),
}


# SQLAlchemy's SQLite reflection drops expression indexes (ix_messages_ppv_queue_id), so names come from sqlite_master.
def live_index_names(sync_engine, inspector, table: str, schema: str | None = None) -> set[str]:
    if sync_engine.dialect.name != "sqlite":
        return {ix["name"] for ix in inspector.get_indexes(table, schema=schema)}
    with sync_engine.connect() as conn:
        return set(conn.exec_driver_sql(
            f"SELECT name FROM {schema + '.' if schema else ''}sqlite_master WHERE type = 'index' AND tbl_name = ?",
            (table,)).scalars())


def drop_retired_indexes(sync_engine) -> None:
    import logging
    from sqlalchemy import inspect, text

    inspector = inspect(sync_engine)
    for retired, (table, replacement) in _RETIRED_INDEXES.items():
        if not inspector.has_table(table):
            continue
        live = live_index_names(sync_engine, inspector, table)
        if retired not in live:
            continue
        if replacement not in live:
            logging.getLogger("of-relay.engine").warning(
                "keeping retired index %s: replacement %s missing", retired, replacement)
            continue
        try:
            with sync_engine.begin() as conn:
                conn.execute(text(f"DROP INDEX IF EXISTS {retired}"))
        except Exception:
            logging.getLogger("of-relay.engine").exception(
                "failed to drop retired index %s", retired)


def merge_ppv_exclude_into_dm(sync_engine) -> list[dict]:
    import logging
    from sqlalchemy import text

    out: list[dict] = []
    with sync_engine.connect() as conn:
        ppv_rows = conn.execute(text(
            "SELECT id, account_id FROM lists "
            "WHERE kind='exclude' AND name='MASSppvEXCLUDE' ORDER BY id")).all()
    for ppv_id, account_id in ppv_rows:
        with sync_engine.begin() as conn:
            dm_id = conn.execute(text(
                "SELECT id FROM lists WHERE account_id=:a AND kind='exclude' "
                "AND name='MASSdmEXCLUDE' ORDER BY id LIMIT 1"), {"a": account_id}).scalar()
            if dm_id is None:
                dm_id = conn.execute(text(
                    "INSERT INTO lists (account_id, name, kind, is_system, of_list_id) "
                    "VALUES (:a, 'MASSdmEXCLUDE', 'exclude', 1, NULL)"),
                    {"a": account_id}).lastrowid
            members = conn.execute(text(
                "SELECT COUNT(*) FROM list_members WHERE list_id=:p"), {"p": ppv_id}).scalar()
            copied = conn.execute(text(
                "INSERT OR IGNORE INTO list_members (list_id, fan_id, added_at, added_by_employee_id) "
                "SELECT :d, fan_id, added_at, added_by_employee_id FROM list_members "
                "WHERE list_id=:p"), {"d": dm_id, "p": ppv_id}).rowcount
            conn.execute(text("DELETE FROM list_members WHERE list_id=:p"), {"p": ppv_id})
            conn.execute(text("DELETE FROM lists WHERE id=:p"), {"p": ppv_id})
        out.append({"account_id": account_id, "ppv_members": int(members or 0),
                    "copied": int(copied or 0)})
        logging.getLogger("of-relay.engine").info(
            "mass-exclude merge: account=%s MASSppvEXCLUDE (%s members) folded into "
            "MASSdmEXCLUDE, %s new there", account_id, members, copied)
    return out


# Without a limit the first ANALYZE of a big table scans all of it under a read transaction; 400 is SQLite's suggested value.
_ANALYSIS_LIMIT = 400


async def optimize() -> None:
    if not _is_sqlite:
        return
    from sqlalchemy import text
    async with engine.connect() as conn:
        await conn.execute(text(f"PRAGMA analysis_limit={_ANALYSIS_LIMIT}"))
        await conn.execute(text("PRAGMA optimize"))


# journal_size_limit only shrinks the WAL when a pooled connection restarts it; raw sqlite3 writers restart it too and never shrink it. Under Litestream (Cells) this stays busy: fleet.py's truncate-page-n trims there.
def trim_wal_sync(db_path: str, limit: int = WAL_LIMIT_BYTES, tries: int = 5) -> tuple[int, int, int] | None:
    wal = db_path + "-wal"
    if not os.path.exists(wal) or os.path.getsize(wal) <= limit:
        return None
    with contextlib.closing(sqlite3.connect(db_path, timeout=0, isolation_level=None)) as db:
        db.execute("PRAGMA busy_timeout=0")
        for _ in range(tries):
            got = tuple(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
            if got[0] == 0:
                break
            time.sleep(0.2)
    return got


async def trim_wal() -> tuple[int, int, int] | None:
    if not _is_sqlite or ":memory:" in DATABASE_URL or "mode=memory" in DATABASE_URL:
        return None
    from sqlalchemy.engine import make_url
    return await asyncio.to_thread(trim_wal_sync, make_url(sync_database_url()).database)


async def init_db() -> None:
    global perf_doc_seq_index
    from sqlalchemy import create_engine, inspect, text

    sync_url = sync_database_url()
    sync_engine = create_engine(sync_url, connect_args={"timeout": 30} if _is_sqlite else {})
    if _is_sqlite:
        event.listen(sync_engine, "connect", lambda dbapi_conn, _record: attach_perf(dbapi_conn, PERF_DB))
    try:
        if _is_sqlite:
            with sync_engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL")
                conn.exec_driver_sql("PRAGMA synchronous=NORMAL")
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
                conn.commit()

        import logging as _logging
        from .models import Base, PerfEventRow
        from .schema_catchup import catch_up_schema, model_tables, perf_table
        _log = _logging.getLogger("of-relay.engine")
        inspector = inspect(sync_engine)
        has_alembic = "alembic_version" in inspector.get_table_names()
        legacy = bool(set(inspector.get_table_names()) & set(Base.metadata.tables))
        added: set[tuple[str, str]] = set()
        main_tables = model_tables(PERF_DB is not None)
        perf_on = PERF_DB is not None and perf_attached(inspector)

        if not has_alembic:
            Base.metadata.create_all(bind=sync_engine, tables=main_tables)
            with sync_engine.begin() as conn:
                conn.execute(text(
                    "CREATE TABLE IF NOT EXISTS alembic_version "
                    "(version_num VARCHAR(32) PRIMARY KEY)"
                ))
                conn.execute(text("DELETE FROM alembic_version"))
                conn.execute(text(
                    "INSERT INTO alembic_version (version_num) VALUES ('0001_initial')"
                ))
        main_perf = perf_on and "perf_events" in inspector.get_table_names()
        if perf_on:
            perf_table().metadata.create_all(bind=sync_engine)
        if has_alembic or legacy:
            added = catch_up_schema(sync_engine, perf=PERF_DB is not None)

            try:
                # One-way idempotent DATA catch-up: turns from before assistant_turns.thread_id get a legacy thread.
                from .assistant_threads import backfill_thread_ids
                with sync_engine.begin() as conn:
                    n = backfill_thread_ids(conn)
                if n:
                    _log.info("assistant thread backfill: %s turn(s) given a thread", n)
            except Exception:
                _log.exception("assistant thread backfill failed")

            if _is_sqlite:
                try:
                    # One-way idempotent DATA catch-up: MASSppvEXCLUDE folded into MASSdmEXCLUDE.
                    merge_ppv_exclude_into_dm(sync_engine)
                except Exception:
                    _log.exception("MASSppvEXCLUDE → MASSdmEXCLUDE merge failed")

            try:
                insp_tok = inspect(sync_engine)
                tbls_tok = set(insp_tok.get_table_names())
                if "owner_tokens" in tbls_tok and "agency_copy_gate" not in tbls_tok:
                    if "access" in {c["name"] for c in insp_tok.get_columns("owner_tokens")}:
                        with sync_engine.begin() as conn:
                            conn.execute(text(
                                "UPDATE owner_tokens SET revoked_at = CURRENT_TIMESTAMP "
                                "WHERE (access IS NULL OR access <> 'full') AND revoked_at IS NULL "
                                "AND (hint IS NULL OR substr(hint, 1, 6) <> 'ifw_r_')"
                            ))
            except Exception:
                _log.exception("owner_tokens legacy read-token revoke catch-up failed")

        if main_perf:
            inspector = inspect(sync_engine)
            perf_cols = {c["name"] for c in inspector.get_columns("perf_events", schema="perf")}
            if not ({c.name for c in PerfEventRow.__table__.columns} <= perf_cols
                    and perf_doc_seq_index_ok(inspector, "perf")):
                _log.error("perf_events: %s incomplete, rows keep landing in the main DB", PERF_DB.name)
            else:
                try:
                    with sync_engine.begin() as conn:
                        conn.execute(text(PERF_MAIN_DROP))
                    _log.warning("perf_events: old table dropped from the main DB, rows now land in %s", PERF_DB.name)
                except Exception:
                    _log.exception("perf_events: main table drop failed, rows keep landing in the main DB")

        inspector = inspect(sync_engine)
        perf_schema = perf_events_schema(inspector, PERF_DB is not None)
        perf_doc_seq_index = ("perf_events" in inspector.get_table_names(schema=perf_schema)
                              and perf_doc_seq_index_ok(inspector, perf_schema))

        # Both branches — one-way DATA catch-up (11-17 Twin OOM): vault_response_cache
        # wiped, vault_items.raw_json listStates cut to the hasMedia entries.
        # Marker-guarded, batched. A fresh (empty) DB only gets the marker, so its
        # second boot keeps the cache its first run filled; a populated DB with no
        # alembic stamp still compacts (W30 F15/F24).
        if _is_sqlite:
            try:
                # One-way DATA catch-up: OF listStates blobs OOM-killed the relay when a large vault opened.
                compact_vault_list_states_once(sync_engine)
            except Exception:
                import logging as _logging
                _logging.getLogger("of-relay.engine").exception("vault listStates compact failed")

        if _is_sqlite:
            try:
                adopt_legacy_ai_notes_once(sync_engine)
            except Exception:
                import logging as _logging
                _logging.getLogger("of-relay.engine").exception("legacy ai notes adopt failed")

        if _is_sqlite:
            try:
                # create_all builds no views and nothing here runs alembic.
                ensure_attribution_view(sync_engine)
            except Exception:
                import logging as _logging
                _logging.getLogger("of-relay.engine").exception(
                    "attribution view catch-up failed")

        try:
            with sync_engine.begin() as conn:
                move_versioned_settings(conn)
        except Exception:
            import logging as _logging
            _logging.getLogger("of-relay.engine").exception("settings versions move failed")

        try:
            backfill_w7_rules_once(sync_engine)
        except Exception:
            import logging as _logging
            _logging.getLogger("of-relay.engine").exception("w7 rule backfill failed")

        try:
            heal_keep_running_rules_once(sync_engine)
        except Exception:
            import logging as _logging
            _logging.getLogger("of-relay.engine").exception("keep running rules heal failed")

        try:
            backfill_offer_attempt_once(sync_engine, ("ai_decisions", "offer_attempt_at") in added)
        except Exception:
            import logging as _logging
            _logging.getLogger("of-relay.engine").exception("full ai offer attempt backfill failed")

        try:
            scrub_audit_credentials_once(sync_engine)
        except Exception:
            import logging as _logging
            _logging.getLogger("of-relay.engine").exception("audit credential scrub failed")

        try:
            stamp_funnel_owners(sync_engine)
        except Exception:
            import logging as _logging
            _logging.getLogger("of-relay.engine").exception("funnel owner backfill failed")

        if _is_sqlite:
            try:
                with sync_engine.connect() as conn:
                    conn.exec_driver_sql(f"PRAGMA analysis_limit={_ANALYSIS_LIMIT}")
                    # 0x10002 = analyze every table whose stats are missing or stale.
                    conn.exec_driver_sql("PRAGMA optimize=0x10002")
                    conn.commit()
            except Exception:
                import logging as _logging
                _logging.getLogger("of-relay.engine").exception("PRAGMA optimize at boot failed")

        # Last, so its failure skips no step above; a failure does not stop the boot (chat and SSE matter more than stats) and is retried in the background.
        if _is_sqlite and not _tx_rollup_catch_up(sync_engine):
            import asyncio
            task = asyncio.get_running_loop().create_task(_tx_rollup_retry(sync_url), name="tx-rollup-retry")
            _retry_tasks.add(task)
            task.add_done_callback(_retry_tasks.discard)
    finally:
        sync_engine.dispose()


_retry_tasks: set = set()
TX_ROLLUP_RETRY_S = (60, 900)


def _tx_rollup_catch_up(sync_engine) -> bool:
    import logging as _logging

    import tx_rollup
    try:
        tx_rollup.ensure(sync_engine)
        return True
    except Exception:
        _logging.getLogger("of-relay.engine").critical(
            "TX ROLLUP CATCH-UP FAILED: sale credit and the stats rollups may be "
            "incomplete; retrying in the background", exc_info=True)
        return False


async def _tx_rollup_retry(sync_url: str) -> None:
    import asyncio

    from sqlalchemy import create_engine

    delay, cap = TX_ROLLUP_RETRY_S
    while True:
        await asyncio.sleep(delay)
        eng = create_engine(sync_url, connect_args={"timeout": 30})
        try:
            if await asyncio.to_thread(_tx_rollup_catch_up, eng):
                return
        finally:
            eng.dispose()
        delay = min(delay * 2, cap)


_ATTR_VIEW = "per_employee_revenue_with_attribution"
_ATTR_VIEW_MIGRATION = "20261027_0100_converters_window.py"
_ATTR_VIEW_HEAD_COLS = {"tx_id", "rule", "converter_id", "converter_at"}


def ensure_attribution_view(sync_engine) -> str:
    import importlib.util

    from sqlalchemy import inspect, text

    insp = inspect(sync_engine)
    action = "created"
    if _ATTR_VIEW in insp.get_view_names():
        cols = {c["name"] for c in insp.get_columns(_ATTR_VIEW)}
        if _ATTR_VIEW_HEAD_COLS <= cols:
            return "present"
        action = "rebuilt"
    path = HERE / "migrations" / "versions" / _ATTR_VIEW_MIGRATION
    spec = importlib.util.spec_from_file_location("_attr_view_head", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    with sync_engine.begin() as conn:
        conn.execute(text(f"DROP VIEW IF EXISTS {_ATTR_VIEW}"))
        conn.execute(text(mig._NEW_VIEW_SQL))
    import logging as _logging
    _logging.getLogger("of-relay.engine").info("attribution view %s", action)
    return action


# A row here means that step already ran on this box: it never re-runs (e.g. never re-creates a rule an operator later deleted).
_DATA_MIGRATIONS_DDL = (
    "CREATE TABLE IF NOT EXISTS data_migrations "
    "(name VARCHAR(64) PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
)
_W7_RULE_BACKFILL = "20261018_w7_rule_switch"
_W7_RULE_KINDS = {
    "welcome_chatter_for_info": "Get to know fans (Reply Instant)",
    "reply_mass_funnel": "Walk mass-funnel replies (Reply Instant)",
}


def ensure_w7_rule_switches(conn, account_id: str) -> int:
    from datetime import datetime
    from sqlalchemy import text
    from automation_registry import kind_family

    created = 0
    for kind, name in _W7_RULE_KINDS.items():
        fam = kind_family(kind)
        marks = ", ".join(f":k{i}" for i in range(len(fam)))
        has = conn.execute(text(
            f"SELECT 1 FROM automation_rules WHERE account_id = :a "
            f"AND kind IN ({marks}) LIMIT 1"),
            {"a": account_id, **{f"k{i}": k for i, k in enumerate(fam)}}).first()
        if has is not None:
            continue
        conn.execute(text(
            "INSERT INTO automation_rules "
            "(account_id, name, kind, trigger_json, steps_json, is_enabled, created_at) "
            "VALUES (:a, :n, :k, '{}', '{}', :on, :now)"),
            {"a": account_id, "n": name, "k": kind, "on": True,
             "now": datetime.utcnow()})
        created += 1
    return created


# A blob written later by older code (after a rollback) lands as a version from its own updated_at, never rewriting earlier history.
def move_versioned_settings(conn) -> int:
    from sqlalchemy import bindparam, text

    from .models import SETTINGS_EPOCH, VERSIONED_SETTINGS_TABS

    tabs = {"tabs": list(VERSIONED_SETTINGS_TABS)}
    conn.execute(text(
        "INSERT INTO settings_versions (user_id, tab, effective_from, config_json, created_at) "
        "SELECT u.user_id, u.tab, CASE WHEN EXISTS (SELECT 1 FROM settings_versions v "
        "  WHERE v.user_id = u.user_id AND v.tab = u.tab) THEN u.updated_at ELSE :epoch END, "
        "u.config_json, u.updated_at FROM user_settings u WHERE u.tab IN :tabs ORDER BY u.user_id, u.tab"
    ).bindparams(bindparam("tabs", expanding=True)),
        {**tabs, "epoch": SETTINGS_EPOCH.strftime("%Y-%m-%d %H:%M:%S.%f")})
    moved = conn.execute(text("DELETE FROM user_settings WHERE tab IN :tabs")
                         .bindparams(bindparam("tabs", expanding=True)), tabs).rowcount
    return moved


def backfill_w7_rules_once(sync_engine) -> int:
    import json
    import logging
    from sqlalchemy import text

    log = logging.getLogger("of-relay.engine")
    created = 0
    with sync_engine.begin() as conn:
        conn.execute(text(_DATA_MIGRATIONS_DDL))
        done = conn.execute(text("SELECT 1 FROM data_migrations WHERE name = :n"),
                            {"n": _W7_RULE_BACKFILL}).first()
        if done is not None:
            return 0
        rows = conn.execute(text(
            "SELECT account_id, webhook_config_json FROM account_ai_config "
            "WHERE webhook_config_json IS NOT NULL")).all()
        for account_id, raw in rows:
            try:
                cfg = json.loads(raw or "{}")
            except Exception:
                continue
            if not (isinstance(cfg, dict) and cfg.get("enabled")):
                continue
            created += ensure_w7_rule_switches(conn, account_id)
        conn.execute(text("INSERT INTO data_migrations (name) VALUES (:n)"),
                     {"n": _W7_RULE_BACKFILL})
    log.info("w7_rule_backfill created=%d rule(s) for Reply-Instant accounts with no "
             "info-gather / funnel-walker rule", created)
    return created


_KEEP_RULES_HEAL = "20261121_keep_running_rules_heal"
_KEEP_RULES_HEAL_MIGRATION = "20261121_0100_keep_running_rules_heal.py"


def _data_step_once(sync_engine, marker: str, migration: str, step: str, done: str, run: bool = True) -> int:
    import importlib.util
    import logging
    from sqlalchemy import text

    with sync_engine.begin() as conn:
        conn.execute(text(_DATA_MIGRATIONS_DDL))
        if conn.execute(text("SELECT 1 FROM data_migrations WHERE name = :n"), {"n": marker}).first() is not None:
            return 0
        n = 0
        if run:
            spec = importlib.util.spec_from_file_location(
                "_data_step_" + step, HERE / "migrations" / "versions" / migration)
            mig = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mig)
            n = getattr(mig, step)(conn)
        conn.execute(text("INSERT INTO data_migrations (name) VALUES (:n)"), {"n": marker})
    logging.getLogger("of-relay.engine").info(done, n)
    return n


def heal_keep_running_rules_once(sync_engine) -> int:
    return _data_step_once(sync_engine, _KEEP_RULES_HEAL, _KEEP_RULES_HEAL_MIGRATION, "heal",
                           "keep running rules heal: %d rule(s) created or fixed")


_OFFER_ATTEMPT_BACKFILL = "20261122_full_ai_offer_attempt"
_OFFER_ATTEMPT_MIGRATION = "20261122_0100_ai_decisions_offer_attempt.py"


# Only the boot whose column catch-up added the column stamps rows: a DB that already had it holds no legacy row.
def backfill_offer_attempt_once(sync_engine, column_added: bool) -> int:
    return _data_step_once(sync_engine, _OFFER_ATTEMPT_BACKFILL, _OFFER_ATTEMPT_MIGRATION, "backfill",
                           "full ai offer attempt backfill: %d row(s) stamped", run=column_added)


_AUDIT_CREDENTIAL_SCRUB = "20261122_audit_credential_scrub"
_AUDIT_CREDENTIAL_SCRUB_MIGRATION = "20261122_0400_audit_credential_scrub.py"


def scrub_audit_credentials_once(sync_engine) -> int:
    return _data_step_once(sync_engine, _AUDIT_CREDENTIAL_SCRUB, _AUDIT_CREDENTIAL_SCRUB_MIGRATION, "scrub",
                           "audit credential scrub: %d row(s) scrubbed")


_FUNNEL_OWNER_BACKFILL = "20261216_funnel_owner_backfill"
_FUNNEL_OWNER_MIGRATION = "20261216_1210_funnel_user_id.py"

_CLAIM_SOLE_AGENCY_FUNNELS_SQL = (
    "UPDATE OR IGNORE mass_message_funnels SET user_id = (SELECT MIN(id) FROM users WHERE NOT is_admin) "
    "WHERE user_id IS NULL AND (SELECT COUNT(*) FROM users WHERE NOT is_admin) = 1"
)


def stamp_funnel_owners(sync_engine) -> int:
    import cell_mode
    from sqlalchemy import text

    if cell_mode.role() == "data":
        return 0
    n = _data_step_once(sync_engine, _FUNNEL_OWNER_BACKFILL, _FUNNEL_OWNER_MIGRATION, "backfill",
                        "funnel owner backfill: %d funnel(s) stamped")
    with sync_engine.begin() as conn:
        return n + (conn.execute(text(_CLAIM_SOLE_AGENCY_FUNNELS_SQL)).rowcount or 0)


_VAULT_LIST_STATES_COMPACT = "20261117_vault_list_states_compact"
_VAULT_COMPACT_BATCH = 200  # measured peak RSS (~111 KB rows): +160 MB at 100, +235 at 200, +290 at 500


# Batched per transaction (a kill mid-way keeps finished batches); writes raw_json only, so no derived column or updated_at moves.
def compact_vault_list_states_once(sync_engine, batch: int = _VAULT_COMPACT_BATCH) -> int:
    import json
    import logging
    from sqlalchemy import inspect, text
    from vault_mirror import compact_list_states

    log = logging.getLogger("of-relay.engine")
    with sync_engine.begin() as conn:
        conn.execute(text(_DATA_MIGRATIONS_DDL))
        if conn.execute(text("SELECT 1 FROM data_migrations WHERE name = :n"),
                        {"n": _VAULT_LIST_STATES_COMPACT}).first() is not None:
            return 0
        tables = set(inspect(conn).get_table_names())
        if "vault_response_cache" in tables:
            wiped = conn.execute(text("DELETE FROM vault_response_cache")).rowcount or 0
            log.info("vault listStates compact: %d cached vault response(s) dropped", wiped)
        has_table = "vault_items" in tables
    changed, last = 0, 0
    while has_table:
        with sync_engine.begin() as conn:
            rows = conn.execute(text(
                "SELECT rowid, raw_json FROM vault_items WHERE rowid > :r "
                "AND raw_json IS NOT NULL ORDER BY rowid LIMIT :n"),
                {"r": last, "n": batch}).all()
            if not rows:
                break
            last = rows[-1][0]
            for rid, raw in rows:
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(m, dict):
                    continue
                new = compact_list_states(m)
                if new is m:
                    continue
                conn.execute(text("UPDATE vault_items SET raw_json = :j WHERE rowid = :r"),
                             {"j": json.dumps(new, ensure_ascii=False, default=str), "r": rid})
                changed += 1
    with sync_engine.begin() as conn:
        conn.execute(text("INSERT OR IGNORE INTO data_migrations (name) VALUES (:n)"),
                     {"n": _VAULT_LIST_STATES_COMPACT})
    log.info("vault listStates compact: %d row(s) rewritten", changed)
    return changed


_LEGACY_AI_NOTES = "20261219_adopt_legacy_ai_notes"
_LEGACY_AI_NOTE_LINE = re.compile(r"^(Recent|Intr|Job|Rel|Kinks):\s*\S")


def _legacy_ai_note(notes: str, short_bio: str | None) -> bool:
    lines = [ln.strip() for ln in notes.splitlines() if ln.strip()]
    bio = (short_bio or "").strip()
    if bio and lines and not _LEGACY_AI_NOTE_LINE.match(lines[-1]) and bio.startswith(lines[-1]):
        lines = lines[:-1]
    return bool(lines) and all(_LEGACY_AI_NOTE_LINE.match(ln) for ln in lines)


def adopt_legacy_ai_notes_once(sync_engine, batch: int = 500) -> int:
    import logging
    from datetime import datetime
    from sqlalchemy import text

    with sync_engine.begin() as conn:
        conn.execute(text(_DATA_MIGRATIONS_DDL))
        if conn.execute(text("SELECT 1 FROM data_migrations WHERE name = :n"),
                        {"n": _LEGACY_AI_NOTES}).first() is not None:
            return 0
    adopted, last = 0, 0
    while True:
        with sync_engine.begin() as conn:
            rows = conn.execute(text(
                "SELECT f.rowid, f.notes, p.short_bio FROM fans f LEFT JOIN fan_profiles p "
                "ON p.account_id = f.account_id AND p.fan_id = f.fan_id "
                "WHERE f.rowid > :r AND trim(coalesce(f.notes, '')) != '' "
                "AND (f.applied_notes IS NULL OR trim(f.applied_notes) != trim(f.notes)) "
                "ORDER BY f.rowid LIMIT :n"), {"r": last, "n": batch}).all()
            if not rows:
                break
            last = rows[-1][0]
            now = datetime.utcnow()
            for rid, notes, bio in rows:
                if _legacy_ai_note(notes, bio):
                    conn.execute(text("UPDATE fans SET applied_notes = notes, applied_notes_at = :t "
                                      "WHERE rowid = :r"), {"t": now, "r": rid})
                    adopted += 1
    with sync_engine.begin() as conn:
        conn.execute(text("INSERT OR IGNORE INTO data_migrations (name) VALUES (:n)"), {"n": _LEGACY_AI_NOTES})
    logging.getLogger("of-relay.engine").info("legacy ai notes adopted: %d fan(s)", adopted)
    return adopted


# Ingest answers 503 to v2 batches while this is False: without the unique index a replayed chunk is stored twice.
perf_doc_seq_index = False
PERF_DOC_SEQ_INDEX = "ux_perf_events_doc_seq"


PERF_MAIN_DROP = "DROP TABLE main.perf_events"


def perf_attached(inspector) -> bool:
    return "perf" in inspector.get_schema_names()


def perf_events_schema(inspector, perf: bool) -> str | None:
    if not perf or "perf_events" in inspector.get_table_names() or not perf_attached(inspector):
        return None
    return "perf"


def perf_doc_seq_index_ok(inspector, schema: str | None = None) -> bool:
    return any(
        ix["name"] == PERF_DOC_SEQ_INDEX and ix.get("unique") and list(ix.get("column_names") or ()) == ["doc_id", "seq"]
        and not any(k.endswith("_where") and v is not None for k, v in (ix.get("dialect_options") or {}).items())
        for ix in inspector.get_indexes("perf_events", schema=schema))
