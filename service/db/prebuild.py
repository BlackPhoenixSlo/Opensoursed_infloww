from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import platform
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

log = logging.getLogger("of-relay.prebuild")
DEFAULT_STMT_TIMEOUT_S = 15.0
WARM_PY = """import sys
buf = bytearray(1 << 23)
for p in sys.argv[1:]:
    try:
        f = open(p, "rb", buffering=0)
    except OSError:
        continue
    with f:
        while f.readinto(buf):
            pass
"""


def _set_idle_io() -> None:
    if sys.platform != "linux":
        return
    nr = {"x86_64": 251, "aarch64": 30}.get(platform.machine())
    if nr is None:
        return
    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").syscall(nr, 1, 0, 3 << 13)


def _env_nonneg(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    val = float(raw)
    if val < 0:
        raise ValueError(f"{name} must be >= 0, got {val}")
    return val


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stdout)
    if len(argv) != 1:
        print("usage: python -m db.prebuild <db path>", file=sys.stderr)
        return 2
    stmt_s = _env_nonneg("OI_PREBUILD_STMT_S", DEFAULT_STMT_TIMEOUT_S)
    total_s = _env_nonneg("OI_PREBUILD_TOTAL_S", 0.0)
    with contextlib.suppress(OSError):
        os.nice(10)
    _set_idle_io()
    path = Path(argv[0]).resolve()
    if not path.is_file():
        log.info("prebuild: %s missing, nothing to do", path)
        return 0
    from .engine import perf_db_path
    from .schema_catchup import catch_up_schema, schema_sync_engine
    from .models import Base

    with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=30)) as ro:
        names = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "alembic_version" not in names and not names & set(Base.metadata.tables):
        log.info("prebuild: fresh DB, left to first boot")
        return 0

    busy_ms = min(30000, max(1000, int(stmt_s * 1000))) if stmt_s > 0 else 30000
    sync_engine = schema_sync_engine(path, busy_timeout_ms=busy_ms)
    built: list[str] = []
    failed: list[str] = []

    def report(kind: str, name: str, table: str, secs: float) -> None:
        if kind == "failed":
            failed.append(name)
            log.error("failed index %s on %s in %.2f s", name, table, secs)
            return
        built.append(name)
        log.info("built %s %s on %s in %.2f s", kind, name, table, secs)

    t0 = time.monotonic()
    warmed: set[Path] = set()

    def warm(_table: str, schema: str | None) -> None:
        db = perf_db_path(f"sqlite:///{path}") if schema == "perf" else path
        if db is None or db in warmed:
            return
        warmed.add(db)
        files = [p for p in (db, db.with_name(db.name + "-wal")) if p.is_file()]
        if total_s > 0:
            left: float | None = t0 + total_s - time.monotonic()
            if left <= 0:
                return
        else:
            left = None
        w0 = time.monotonic()
        try:
            # A child process: a second fd closed in this one would drop SQLite's POSIX locks on the DB.
            subprocess.run([sys.executable, "-c", WARM_PY, *map(str, files)], timeout=left, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("warm %s failed: %s", db.name, e)
            return
        size = 0
        for p in files:
            with contextlib.suppress(OSError):
                size += p.stat().st_size
        log.info("warmed %s (%.0f MB) in %.2f s", db.name, size / 1e6, time.monotonic() - w0)

    try:
        catch_up_schema(
            sync_engine,
            perf=True,
            report=report,
            prebuild=True,
            stmt_timeout_s=stmt_s or None,
            deadline_at=(t0 + total_s) if total_s > 0 else None,
            before_index=warm,
        )
    finally:
        sync_engine.dispose()
    secs = time.monotonic() - t0
    if failed:
        log.error("prebuild: %s failed, %s built in %.2f s", len(failed), len(built), secs)
        return 1
    if built:
        log.info("prebuild: %s built in %.2f s", len(built), secs)
    else:
        log.info("prebuild: nothing to do")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
