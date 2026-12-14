from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path

log = logging.getLogger("of-relay.prebuild")
DEFAULT_STMT_TIMEOUT_S = 15.0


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
    path = Path(argv[0]).resolve()
    if not path.is_file():
        log.info("prebuild: %s missing, nothing to do", path)
        return 0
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
    try:
        catch_up_schema(
            sync_engine,
            perf=True,
            report=report,
            prebuild=True,
            stmt_timeout_s=stmt_s or None,
            deadline_at=(t0 + total_s) if total_s > 0 else None,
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
