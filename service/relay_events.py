from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import create_engine, delete, insert
from sqlalchemy.pool import NullPool

from db.engine import sync_database_url
from db.models import RelayEvent

log = logging.getLogger("of-relay.relay_events")

RETAIN = timedelta(days=30)
WRITE_CAP_S = 3
STOP_WAIT_S = 1

_term_at: datetime | None = None


def mark_term(at: datetime | None = None) -> None:
    global _term_at
    _term_at = at or datetime.utcnow()


def _write(kind: str, at: datetime, deadline_at: datetime | None) -> None:
    url = sync_database_url()
    eng = create_engine(url, poolclass=NullPool,
                        connect_args={"timeout": WRITE_CAP_S} if url.startswith("sqlite") else {})
    try:
        with eng.begin() as c:
            c.execute(insert(RelayEvent).values(at=at, kind=kind, deadline_at=deadline_at))
            if kind == "boot":
                c.execute(delete(RelayEvent).where(RelayEvent.at < at - RETAIN))
    except Exception as e:  # noqa: BLE001
        log.warning("relay_events %s row not written: %s", kind, type(e).__name__)
    finally:
        eng.dispose()


def start(kind: str, at: datetime | None = None, deadline_at: datetime | None = None) -> threading.Thread | None:
    try:
        t = threading.Thread(target=_write, args=(kind, at or datetime.utcnow(), deadline_at),
                             name=f"relay-events-{kind}", daemon=True)
        t.start()
        return t
    except Exception as e:  # noqa: BLE001
        log.warning("relay_events %s row not started: %s", kind, type(e).__name__)
        return None


async def record(kind: str, at: datetime | None = None, deadline_at: datetime | None = None,
                 wait_s: float = WRITE_CAP_S) -> None:
    t = start(kind, at, deadline_at)
    if t is None:
        return
    try:
        await asyncio.wait_for(asyncio.to_thread(t.join, wait_s), wait_s)
    except Exception as e:  # noqa: BLE001
        log.warning("relay_events %s wait ended: %s", kind, type(e).__name__)


async def record_stop() -> None:
    await record("stop", at=_term_at, wait_s=STOP_WAIT_S)
