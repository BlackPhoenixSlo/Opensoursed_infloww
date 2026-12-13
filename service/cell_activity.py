from __future__ import annotations

import contextlib
import math
import os
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import create_engine, func, select, union_all
from sqlalchemy.pool import NullPool

from audit_log import BACKGROUND_WRITES, audit_action
from db.models import Action

ACTIVITY_MARGIN_S = 5
ACTIVITY_WINDOW_S = 86_400


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=30000")
    return db


_placement: tuple[tuple[int, int] | None, list[str]] = (None, [])


def placement_data_cells() -> list[str]:
    from cell_mode import read_placement

    global _placement
    st = os.stat(os.environ["OI_CELL_MAP"])
    if _placement[0] != (st.st_mtime_ns, st.st_size):
        cells = read_placement()["cells"]
        _placement = ((st.st_mtime_ns, st.st_size), sorted(c for c, v in cells.items() if v.get("role") == "data"))
    return _placement[1]


def latest_activity(people: Iterable[int] | None = None, since: datetime | None = None):
    bg = tuple(Action.action.not_like(f"{audit_action(m, p)}%") for m, p in BACKGROUND_WRITES)
    if people is not None:
        ids = list(dict.fromkeys(int(p) for p in people))
        if 1 <= len(ids) <= 50:
            branches = []
            for eid in ids:
                q = select(Action.employee_id, Action.at).where(Action.employee_id == eid, *bg)
                if since is not None:
                    q = q.where(Action.at >= since)
                sub = q.order_by(Action.at.desc()).limit(1).subquery()
                branches.append(select(sub.c.employee_id, sub.c.at))
            return branches[0] if len(branches) == 1 else union_all(*branches)
    query = select(Action.employee_id, func.max(Action.at)).where(*bg).group_by(Action.employee_id)
    if people is None:
        query = query.where(Action.employee_id.is_not(None))
    else:
        query = query.where(Action.employee_id.in_(people))
    if since is not None:
        query = query.where(Action.at >= since)
    return query


def install_activity(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS employee_activity_reports (cell TEXT NOT NULL, employee_id INTEGER NOT NULL,"
               " last_at INTEGER NOT NULL, PRIMARY KEY (cell, employee_id))")
    db.execute("CREATE TABLE IF NOT EXISTS activity_snapshot_cells (cell TEXT PRIMARY KEY, covered_at INTEGER NOT NULL)")


def parse_activity(act: str) -> dict[int, int] | None:
    out: dict[int, int] = {}
    for part in filter(None, act.split(",")):
        eid, sep, at = part.partition(":")
        if not sep or not eid.isdigit() or not at.isdigit():
            return None
        out[int(eid)] = max(out.get(int(eid), 0), int(at))
    return out


def report_activity(path: str, cell: str, activity: dict[int, int], covered_at: int, sample_from: int) -> int:
    with contextlib.closing(connect(path)) as db:
        install_activity(db)
        db.execute("BEGIN IMMEDIATE")
        try:
            db.executemany("INSERT INTO employee_activity_reports (cell, employee_id, last_at) VALUES (?, ?, ?)"
                           " ON CONFLICT (cell, employee_id) DO UPDATE SET last_at = MAX(last_at, excluded.last_at)",
                           [(cell, e, at) for e, at in activity.items()])
            db.execute("INSERT INTO activity_snapshot_cells (cell, covered_at) VALUES (?, ?) ON CONFLICT (cell)"
                       " DO UPDATE SET covered_at = MAX(covered_at, excluded.covered_at) WHERE ? <= covered_at",
                       (cell, covered_at, sample_from))
            watermark, = db.execute("SELECT covered_at FROM activity_snapshot_cells WHERE cell = ?", (cell,)).fetchone()
            db.execute("COMMIT")
            return watermark
        except BaseException:
            db.execute("ROLLBACK")
            raise


def cell_activity(path: str, employee_ids: Iterable[int]) -> tuple[datetime, dict[int, datetime]]:
    def naive(ts: int) -> datetime:
        return datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None)

    ids = sorted(set(employee_ids))

    with contextlib.closing(connect(path)) as db:
        install_activity(db)
        covered = dict(db.execute("SELECT cell, covered_at FROM activity_snapshot_cells"))
        latest = dict(db.execute(
            f"SELECT employee_id, MAX(last_at) FROM employee_activity_reports WHERE employee_id IN"
            f" ({','.join('?' * len(ids))}) GROUP BY employee_id", ids)) if ids else {}
    cells = placement_data_cells()
    if any(c not in covered for c in cells):
        until = datetime.min
    else:
        until = naive(min(covered[c] for c in cells)) if cells else datetime.max
    return until, {e: naive(at) for e, at in latest.items()}


@lru_cache(maxsize=1)
def _activity_engine(path: str):
    return create_engine(f"sqlite:///{path}", poolclass=NullPool)


def employee_activity(path: str, sample_from: int) -> str:
    since = datetime.fromtimestamp(sample_from, timezone.utc).replace(tzinfo=None)
    with _activity_engine(path).connect() as db:
        rows = db.execute(latest_activity(since=since)).all()
    return ",".join(f"{eid}:{math.ceil(at.replace(tzinfo=timezone.utc).timestamp())}" for eid, at in rows)
