#!/usr/bin/env python3
from __future__ import annotations

import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702

import _harness  # noqa: F401  # MUST be first — binds a throwaway DB (prod-fallback guard)

import asyncio
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

_harness.bootstrap()

from db.engine import init_db  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
_IX = "ix_relay_events_at"
_COL = "deadline_at"


def _sql(*stmts: str) -> None:
    c = sqlite3.connect(str(_harness.DB_PATH), timeout=30)
    try:
        for stmt in stmts:
            c.execute(stmt)
        c.commit()
    finally:
        c.close()


def _schema() -> tuple[set[str], set[str]]:
    c = sqlite3.connect(f"file:{_harness.DB_PATH}?mode=ro", uri=True)
    try:
        ix = {r[1] for r in c.execute("pragma index_list(relay_events)")}
        cols = {r[1] for r in c.execute("pragma table_info(relay_events)")}
        return ix, cols
    finally:
        c.close()


def _strip() -> None:
    _sql(f"DROP INDEX IF EXISTS {_IX}")
    if _COL in _schema()[1]:
        _sql(f"ALTER TABLE relay_events DROP COLUMN {_COL}")


def _inproc(path: Path, extra_env: dict[str, str] | None = None) -> tuple[int, str]:
    from db import prebuild

    loggers = [logging.getLogger(n) for n in ("of-relay.prebuild", "of-relay.engine", "of-relay.schema_catchup")]
    cap = _Capture()
    saved_levels = [lg.level for lg in loggers]
    for lg in loggers:
        lg.addHandler(cap)
        lg.setLevel(logging.INFO)
    saved = {k: os.environ.get(k) for k in (extra_env or {})}
    try:
        for k, v in (extra_env or {}).items():
            os.environ[k] = v
        rc = prebuild.main([str(path)])
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for lg, lvl in zip(loggers, saved_levels):
            lg.removeHandler(cap)
            lg.setLevel(lvl)
    return rc, "\n".join(cap.lines)


def _cli(path: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    other = Path(tempfile.gettempdir()) / f"prebuild_other_{uuid.uuid4().hex}.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{other}", **(extra_env or {})}
    out = subprocess.run([sys.executable, "-m", "db.prebuild", str(path)], cwd=SERVICE, env=env,
                         capture_output=True, text=True, timeout=120)
    assert not list(other.parent.glob(f"{other.stem}*")), "CLI touched the env's DB, not its argument"
    return out


def test_builds_missing_index_and_column_then_nothing_to_do() -> None:
    _strip()
    out = _cli(_harness.DB_PATH)
    log = out.stdout + out.stderr
    assert out.returncode == 0, log
    assert re.search(rf"built index {_IX} on relay_events in \d+(\.\d+)? s", log), log
    assert re.search(rf"built column {_COL} on relay_events in \d+(\.\d+)? s", log), log
    assert re.search(r"prebuild: 2 built in \d+(\.\d+)? s", log), log
    warmed = re.findall(rf"warmed {re.escape(_harness.DB_PATH.name)} \(\d+ MB\) in \d+\.\d+ s", log)
    assert len(warmed) == 1 and log.index(warmed[0]) < log.index(f"built index {_IX}"), log
    ix, cols = _schema()
    assert _IX in ix and _COL in cols, (ix, cols)

    again = _cli(_harness.DB_PATH)
    log = again.stdout + again.stderr
    assert again.returncode == 0, log
    assert "prebuild: nothing to do" in log and "built " not in log and "warmed " not in log, log


def test_missing_db_exits_zero_and_creates_nothing() -> None:
    missing = Path(tempfile.gettempdir()) / f"prebuild_missing_{uuid.uuid4().hex}.db"
    rc, log = _inproc(missing)
    assert rc == 0, log
    assert not missing.exists()
    assert not list(missing.parent.glob(f"{missing.stem}*")), list(missing.parent.glob(f"{missing.stem}*"))


def test_fresh_db_left_untouched() -> None:
    fresh = Path(tempfile.gettempdir()) / f"prebuild_fresh_{uuid.uuid4().hex}.db"
    try:
        sqlite3.connect(fresh).close()
        rc, log = _inproc(fresh)
        assert rc == 0, log
        c = sqlite3.connect(fresh)
        try:
            assert c.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
        finally:
            c.close()
    finally:
        _harness.cleanup_db(fresh)


def test_concurrent_writer_never_locked() -> None:
    _sql("DELETE FROM relay_events")
    c = sqlite3.connect(str(_harness.DB_PATH), timeout=30)
    try:
        c.executemany("INSERT INTO relay_events (at, kind) VALUES (?, 'notice')",
                      ((f"2026-01-01 00:00:{i % 60:02d}",) for i in range(60_000)))
        c.commit()
    finally:
        c.close()
    _strip()
    stop = threading.Event()
    errors: list[str] = []
    wrote = [0]

    def writer() -> None:
        w = sqlite3.connect(str(_harness.DB_PATH), timeout=30, isolation_level=None)
        try:
            w.execute("PRAGMA busy_timeout=30000")
            while not stop.is_set():
                try:
                    w.execute("INSERT INTO relay_events (at, kind) VALUES (datetime('now'), 'boot')")
                    wrote[0] += 1
                except sqlite3.OperationalError as e:
                    errors.append(str(e))
                time.sleep(0.002)
        finally:
            w.close()

    t = threading.Thread(target=writer)
    t.start()
    try:
        out = _cli(_harness.DB_PATH)
    finally:
        stop.set()
        t.join()
    assert out.returncode == 0, out.stdout + out.stderr
    assert not errors, errors[:3]
    assert wrote[0] > 0
    ix, cols = _schema()
    assert _IX in ix and _COL in cols, (ix, cols)
    _sql("DELETE FROM relay_events")


def test_failed_index_exits_nonzero() -> None:
    ix = "ix_bio_custom_domains_live"
    _sql(f"DROP INDEX IF EXISTS {ix}", "DELETE FROM bio_custom_domains",
         "INSERT INTO bio_custom_domains (id, profile_id, domain, status) VALUES ('d1', 'p1', 'dup.test', 'live')",
         "INSERT INTO bio_custom_domains (id, profile_id, domain, status) VALUES ('d2', 'p2', 'dup.test', 'live')")
    try:
        rc, log = _inproc(_harness.DB_PATH)
        assert rc != 0, log
        assert re.search(rf"failed index {ix} on bio_custom_domains in \d+(\.\d+)? s", log), log
        assert re.search(r"prebuild: 1 failed, \d+ built in", log), log
        assert "nothing to do" not in log, log
    finally:
        _sql("DELETE FROM bio_custom_domains")
    assert _inproc(_harness.DB_PATH)[0] == 0


def test_cli_mutates_no_engine_globals() -> None:
    from db import prebuild
    eng = sys.modules["db.engine"]

    copy = Path(tempfile.gettempdir()) / f"prebuild_copy_{uuid.uuid4().hex}.db"
    src, dst = sqlite3.connect(str(_harness.DB_PATH)), sqlite3.connect(str(copy))
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    before = {k: v for k, v in vars(eng).items() if not callable(v) and not k.startswith("__")}
    env = os.environ.get("DATABASE_URL")
    try:
        assert prebuild.main([str(copy)]) == 0
        after = {k: v for k, v in vars(eng).items() if not callable(v) and not k.startswith("__")}
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) is not after.get(k))
        assert not changed, changed
        assert os.environ.get("DATABASE_URL") == env
        assert eng.perf_db_path(f"sqlite:///{copy}").is_file()
    finally:
        _harness.cleanup_db(copy)


def test_failed_perf_attach_exits_nonzero() -> None:
    copy = Path(tempfile.gettempdir()) / f"prebuild_noperf_{uuid.uuid4().hex}.db"
    src, dst = sqlite3.connect(str(_harness.DB_PATH)), sqlite3.connect(str(copy))
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    perf = _harness.perf_path(copy)
    perf.mkdir()
    try:
        out = _cli(copy)
        log = out.stdout + out.stderr
        assert out.returncode != 0, log
        assert "nothing to do" not in log and "not attached" in log, log
    finally:
        perf.rmdir()
        _harness.cleanup_db(copy)


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def test_startup_after_prebuild_creates_no_index() -> None:
    _strip()
    assert _inproc(_harness.DB_PATH)[0] == 0
    log = logging.getLogger("of-relay.engine")
    cap, level = _Capture(), log.level
    log.addHandler(cap)
    log.setLevel(logging.INFO)
    try:
        asyncio.run(init_db())
    finally:
        log.removeHandler(cap)
        log.setLevel(level)
    assert not [m for m in cap.lines if "created missing index" in m], cap.lines


def test_prebuild_preserves_offer_attempt_backfill_and_skips_destructive_steps() -> None:
    _sql(
        "DELETE FROM data_migrations WHERE name = '20261122_full_ai_offer_attempt'",
        "DELETE FROM ai_decisions",
        "ALTER TABLE ai_decisions DROP COLUMN offer_attempt_at",
        "INSERT INTO ai_decisions (account_id, fan_id, mode, trigger_kind, trigger_key, route, heat, route_row, "
        "question_version, status, offer_price_cents, created_at) "
        "VALUES ('a1', 1001, 'live', 'fan_msg', 'tk1', 'offer', 5, 'r1', 'v1', 'sending', 1500, '2026-11-20 10:00:00')",
        "CREATE INDEX IF NOT EXISTS ix_messages_account_fan_time ON messages (account_id, fan_id, created_at)",
    )
    try:
        rc, log = _inproc(_harness.DB_PATH)
        assert rc == 0, log
        c = sqlite3.connect(f"file:{_harness.DB_PATH}?mode=ro", uri=True)
        try:
            cols = {r[1] for r in c.execute("pragma table_info(ai_decisions)")}
            ixs = {r[1] for r in c.execute("pragma index_list(messages)")}
        finally:
            c.close()
        assert "offer_attempt_at" not in cols, "prebuild must leave offer_attempt_at to startup backfill"
        assert "ix_messages_account_fan_time" in ixs, "prebuild must not drop retired indexes beside old relay"
        asyncio.run(init_db())
        c = sqlite3.connect(f"file:{_harness.DB_PATH}?mode=ro", uri=True)
        try:
            row = c.execute("SELECT offer_attempt_at, created_at FROM ai_decisions WHERE account_id='a1'").fetchone()
            ixs_after = {r[1] for r in c.execute("pragma index_list(messages)")}
        finally:
            c.close()
        assert row is not None and row[0] == row[1], row
        assert "ix_messages_account_fan_time" not in ixs_after, "startup must still drop retired indexes"
    finally:
        _sql("DELETE FROM ai_decisions WHERE account_id = 'a1'")


def test_prebuild_interrupts_over_budget_index_build() -> None:
    _sql("DELETE FROM relay_events")
    c = sqlite3.connect(str(_harness.DB_PATH), timeout=30)
    try:
        c.executemany("INSERT INTO relay_events (at, kind) VALUES (?, 'notice')",
                      ((f"2026-01-01 00:00:{i % 60:02d}",) for i in range(40_000)))
        c.commit()
    finally:
        c.close()
    _sql(f"DROP INDEX IF EXISTS {_IX}")
    try:
        rc, log = _inproc(_harness.DB_PATH, extra_env={"OI_PREBUILD_STMT_S": "0.0001"})
        assert rc == 1, log
        assert f"failed index {_IX}" in log, log
        assert _IX not in _schema()[0]
    finally:
        _sql("DELETE FROM relay_events")
        assert _inproc(_harness.DB_PATH)[0] == 0


def test_prebuild_index_cap_stays_under_the_live_relays_write_wait() -> None:
    from db import prebuild
    assert prebuild.DEFAULT_STMT_TIMEOUT_S == 15.0 and prebuild.DEFAULT_STMT_TIMEOUT_S < 30


def test_prebuild_yields_between_consecutive_index_builds() -> None:
    from db import schema_catchup

    assert schema_catchup.PREBUILD_YIELD_S >= 1.0
    ixs = ("ix_runs_account_started", "ix_runs_kind_started")
    _sql(*(f"DROP INDEX IF EXISTS {ix}" for ix in ixs))
    eng = schema_catchup.schema_sync_engine(_harness.DB_PATH, busy_timeout_ms=5000)
    events: list[tuple[str, float]] = []
    stop = threading.Event()
    errors: list[str] = []
    write_ts: list[float] = []

    def writer() -> None:
        w = sqlite3.connect(str(_harness.DB_PATH), timeout=5, isolation_level=None)
        try:
            w.execute("PRAGMA busy_timeout=5000")
            while not stop.is_set():
                try:
                    w.execute("INSERT INTO relay_events (at, kind) VALUES (datetime('now'), 'boot')")
                    write_ts.append(time.monotonic())
                except sqlite3.OperationalError as e:
                    errors.append(str(e))
                time.sleep(0.01)
        finally:
            w.close()

    t = threading.Thread(target=writer)
    t.start()
    try:
        schema_catchup.catch_up_schema(
            eng,
            perf=True,
            prebuild=True,
            report=lambda kind, name, _tbl, _s: events.append((f"done:{name}", time.monotonic())) if name in ixs else None,
            before_index=lambda tbl, _sch: events.append((f"before:{tbl}", time.monotonic())) if tbl == "automation_runs" else None,
            yield_s=0.35,
            yield_after_s=0.0,
        )
    finally:
        stop.set()
        t.join()
        eng.dispose()
        _sql("DELETE FROM relay_events")

    assert not errors, errors[:3]
    done_ix = [i for i, (tag, _) in enumerate(events) if tag.startswith("done:")]
    assert len(done_ix) == 2, events
    t_after_first = events[done_ix[0]][1]
    before_second = [ts for tag, ts in events[done_ix[0] + 1:done_ix[1]] if tag.startswith("before:")]
    assert len(before_second) == 1, events
    gap = before_second[0] - t_after_first
    assert gap >= 0.30, f"expected writer yield >=0.30s, got {gap:.3f}s"
    assert any(t_after_first < ts < before_second[0] for ts in write_ts), "concurrent writer did not commit during yield"


def test_prebuild_sets_idle_io_priority_on_linux() -> None:
    import platform
    if sys.platform != "linux" or platform.machine() not in ("x86_64", "aarch64"):
        return
    get_nr = 252 if platform.machine() == "x86_64" else 31
    probe = (
        "import ctypes, subprocess, sys; from db import prebuild; prebuild._set_idle_io(); "
        f"c = ctypes.CDLL('libc.so.6'); print(c.syscall({get_nr}, 1, 0) >> 13); "
        f"subprocess.run([sys.executable, '-c', \"import ctypes; print(ctypes.CDLL('libc.so.6').syscall({get_nr}, 1, 0) >> 13)\"], check=True)"
    )
    out = subprocess.run([sys.executable, "-c", probe], cwd=SERVICE, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.strip().splitlines() == ["3", "3"], out.stdout


def test_prebuild_skips_house_unique_index_then_boot_builds_it() -> None:
    day = "2026-12-18"
    _sql(
        "DROP INDEX IF EXISTS uq_grok_daily_cost_house",
        f"DELETE FROM grok_daily_cost WHERE day = '{day}'",
        "INSERT INTO grok_daily_cost (day, account_id, provider, cost_cents, call_count, is_capped, updated_at) "
        f"VALUES ('{day}', NULL, 'chat', 300, 2, 0, '2026-12-18 10:00:00'), "
        f"('{day}', NULL, 'chat', 400, 3, 0, '2026-12-18 11:00:00')",
    )
    try:
        rc, log = _inproc(_harness.DB_PATH)
        assert rc == 0, log
        c = sqlite3.connect(f"file:{_harness.DB_PATH}?mode=ro", uri=True)
        try:
            ixs = {r[1] for r in c.execute("pragma index_list(grok_daily_cost)")}
        finally:
            c.close()
        assert "uq_grok_daily_cost_house" not in ixs, ixs

        asyncio.run(init_db())
        c = sqlite3.connect(f"file:{_harness.DB_PATH}?mode=ro", uri=True)
        try:
            ixs_after = {r[1] for r in c.execute("pragma index_list(grok_daily_cost)")}
            rows = c.execute(
                "SELECT cost_cents, call_count FROM grok_daily_cost WHERE day = ? AND account_id IS NULL AND provider = 'chat'",
                (day,),
            ).fetchall()
        finally:
            c.close()
        assert "uq_grok_daily_cost_house" in ixs_after, ixs_after
        assert rows == [(700, 5)], rows
    finally:
        _sql(f"DELETE FROM grok_daily_cost WHERE day = '{day}'")


def main() -> int:
    cases = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for case in cases:
        case()
        print(f"ok  {case.__name__}")
    print(f"{len(cases)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
