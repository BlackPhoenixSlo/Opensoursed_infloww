from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
import time
import weakref
from datetime import datetime, timedelta

log = logging.getLogger("of-relay.throughput")

ENABLED = os.environ.get("OI_THROUGHPUT_STATS", "1").strip().lower() not in ("0", "false", "off", "no")
MIN_S = 60
RETAIN = timedelta(days=7)
PRUNE_EVERY_S = 3600
PRUNE_BATCH = 250
RETRY_WINDOW_MIN = 15
DRAIN_S = 1.0
DRAIN_BUSY_MS = 250
_DEFAULT_BUSY_MS = 30000
MAX_KEYS = 2000


def retain_s() -> int:
    try:
        return int(os.environ.get("THROUGHPUT_RETAIN_S", str(int(RETAIN.total_seconds()))))
    except ValueError:
        return int(RETAIN.total_seconds())
HIST_K = 10
TOP = 25
OTHER = "(other)"
HOURS = {1: 5, 24: 60}

_lock = threading.Lock()
_rows: dict[tuple[int, str, str], list] = {}
_groups: dict[tuple[str, int], str] = {}
_task: asyncio.Task | None = None
_flushing: asyncio.Task | None = None
_io_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _io_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _io_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _io_locks[loop] = lock
    return lock


def group(path: str | None, depth: int = 2) -> str:
    if path is None:
        return "(unmatched)"
    g = _groups.get((path, depth))
    if g is None:
        segs = []
        for s in path.split("/")[1:]:
            if not s or s[0] == "{":
                break
            segs.append(s)
        n = depth + 2 if path.startswith(("/api/of/v2/", "/api2/v2/")) else depth
        g = ("/" + "/".join(segs[:n]))[:120]
        if len(_groups) < 4096:
            _groups[path, depth] = g
    return g


def _add(kind: str, grp: str, status: int | None, ms: float | None) -> None:
    m = int(time.time() // MIN_S)
    with _lock:
        key = (m, kind, grp)
        r = _rows.get(key)
        if r is None:
            if len(_rows) >= MAX_KEYS:
                key = (m, kind, OTHER)
                r = _rows.get(key)
            if r is None:
                r = _rows[key] = [0, 0, 0, 0, 0, {}]
        r[0] += 1
        if status is None or status >= 500:
            r[2] += 1
        elif status >= 400:
            r[1] += 1
            if status == 403:
                r[3] += 1
            elif status == 429:
                r[4] += 1
        if ms is not None:
            i = int(math.log1p(max(ms, 0.0)) * HIST_K)
            r[5][i] = r[5].get(i, 0) + 1


def inbound(path: str | None, status: int, ms: float | None) -> None:
    import relay_leader
    try:
        if not relay_leader.idle():
            _add("in", group(path), status, ms)
    except Exception:  # noqa: BLE001 — stats must never fail a request
        pass


def outbound(platform: str, path_key: str, status: int | None) -> None:
    try:
        _add("out", f"{platform} {group(path_key.partition(' ')[2] or '/', 1)}", status, None)
    except Exception:  # noqa: BLE001 — stats must never fail a platform call
        pass


def _take(before: int) -> list[tuple[tuple[int, str, str], list]]:
    with _lock:
        due = [k for k in _rows if k[0] < before]
        return [(k, _rows.pop(k)) for k in due]


def _peek(before: int) -> list[tuple[tuple[int, str, str], list]]:
    with _lock:
        return [(k, [*v[:5], dict(v[5])]) for k, v in _rows.items() if k[0] < before]


def _requeue(rows: list[tuple[tuple[int, str, str], list]]) -> int:
    oldest = int(time.time() // MIN_S) - RETRY_WINDOW_MIN
    dropped = 0
    with _lock:
        for (m, kind, grp), r in rows:
            if m < oldest:
                dropped += 1
                continue
            key = (m, kind, grp)
            cur = _rows.get(key)
            if cur is None and len(_rows) >= MAX_KEYS:
                key = (m, kind, OTHER)
                cur = _rows.get(key)
            if cur is None:
                _rows[key] = [*r[:5], dict(r[5])]
            else:
                for i in range(5):
                    cur[i] += r[i]
                for b, c in r[5].items():
                    cur[5][b] = cur[5].get(b, 0) + c
    return dropped


async def flush(before: int | None = None, *, busy_ms: int | None = None) -> int:
    from sqlalchemy import insert, text

    from db.engine import get_session
    from db.models import ThroughputMinute
    async with _io_lock():
        rows = _take(int(time.time() // MIN_S) if before is None else before)
        if not rows:
            return 0
        try:
            async with get_session() as s:
                if busy_ms is not None:
                    await s.execute(text(f"PRAGMA busy_timeout = {int(busy_ms)}"))
                try:
                    vals = [dict(minute=_dt(m), kind=kind, grp=grp, n=r[0], n4xx=r[1], n5xx=r[2], n403=r[3], n429=r[4],
                                 hist=json.dumps(r[5], separators=(",", ":")) if r[5] else None)
                            for (m, kind, grp), r in rows]
                    for i in range(0, len(vals), 50):
                        await s.execute(insert(ThroughputMinute.__table__).values(vals[i:i + 50]))
                    await s.commit()
                except BaseException:
                    await s.rollback()
                    raise
                finally:
                    if busy_ms is not None:
                        try:
                            await s.execute(text(f"PRAGMA busy_timeout = {_DEFAULT_BUSY_MS}"))
                        except Exception:  # noqa: BLE001
                            pass
        except BaseException as exc:
            dropped = _requeue(rows)
            if not isinstance(exc, Exception):
                raise
            log.exception("throughput flush failed (%d kept for retry, %d dropped)", len(rows) - dropped, dropped)
            return 0
        return len(rows)


async def drain() -> int:
    if _task is not None:
        _task.cancel()
    if _flushing is not None and not _flushing.done():
        await asyncio.shield(_flushing)
    return await flush(before=2 ** 40, busy_ms=DRAIN_BUSY_MS)


async def prune() -> int:
    from sqlalchemy import delete as sa_delete, select

    from db.engine import get_session
    from db.models import ThroughputMinute
    keep_s = retain_s()
    if keep_s <= 0:
        return 0
    cutoff = datetime.utcnow() - timedelta(seconds=keep_s)
    subq = select(ThroughputMinute.id).where(ThroughputMinute.minute < cutoff).limit(PRUNE_BATCH)
    stmt = sa_delete(ThroughputMinute).where(ThroughputMinute.id.in_(subq))
    total = 0
    while True:
        async with get_session() as s:
            n = int((await s.execute(stmt)).rowcount or 0)
            await s.commit()
        total += n
        if n < PRUNE_BATCH:
            return total
        await asyncio.sleep(0)


async def _tick() -> None:
    try:
        await flush()
    except Exception:  # noqa: BLE001 — stats must never take the relay with them
        log.exception("throughput loop failed")


async def _loop() -> None:
    global _flushing
    pruned: float | None = None
    while True:
        await asyncio.sleep(max(1.0, MIN_S - time.time() % MIN_S + 1))
        _flushing = asyncio.get_running_loop().create_task(_tick())
        await asyncio.shield(_flushing)
        if pruned is None or time.monotonic() - pruned >= PRUNE_EVERY_S:
            pruned = time.monotonic()
            try:
                await prune()
            except Exception:  # noqa: BLE001 — stats must never take the relay with them
                log.exception("throughput prune failed")


def start() -> None:
    global _task
    if ENABLED and (_task is None or _task.done()):
        _task = asyncio.get_running_loop().create_task(_loop(), name="throughput-flush")


def _pct(h: dict[int, int], q: float) -> int | None:
    n = sum(h.values())
    if not n:
        return None
    want, seen = q * n, 0
    for i in sorted(h):
        seen += h[i]
        if seen >= want:
            return round(math.expm1((i + 0.5) / HIST_K))
    return None


def _merge(h: dict[int, int], raw: dict) -> None:
    for i, c in raw.items():
        h[int(i)] = h.get(int(i), 0) + c


def _hist(raw: str | dict | None) -> dict:
    if isinstance(raw, dict):
        return raw
    h: dict[int, int] = {}
    for part in raw.split(";") if raw else ():
        _merge(h, json.loads(part))
    return h


def _dt(m: int) -> datetime:
    return datetime.utcfromtimestamp(m * MIN_S)


def _shape(hours: int, first: int, rows: list[tuple]) -> dict:
    bm, mins = HOURS[hours], hours * 60
    series = [[0, 0, {}, 0, 0, 0, 0] for _ in range(mins // bm)]
    groups: dict[tuple[str, str], list] = {}
    for bi, kind, grp, n, n4, n5, n403, n429, raw in rows:
        if kind not in ("in", "out") or not 0 <= bi < len(series):
            continue
        g = groups.setdefault((kind, grp), [0, 0, 0, 0, 0, []])
        g[0] += n
        g[1] += n4
        g[2] += n5
        g[3] += n403
        g[4] += n429
        b = series[bi]
        if kind == "in":
            h = _hist(raw)
            g[5].append(h)
            b[0] += n
            b[1] += n5
            _merge(b[2], h)
        else:
            b[3] += n
            b[4] += n403
            b[5] += n429
            b[6] += n5

    def rate(x: int, per: int = mins) -> float:
        return round(x / per, 2)

    def top(kind: str) -> list[tuple[str, list]]:
        return sorted(((grp, g) for (k, grp), g in groups.items() if k == kind), key=lambda x: -x[1][0])[:TOP]

    def total(kind: str, i: int) -> int:
        return sum(g[i] for (k, _), g in groups.items() if k == kind)

    def merged(hs: list[dict]) -> dict:
        h: dict[int, int] = {}
        for x in hs:
            _merge(h, x)
        return h

    all_in = merged([b[2] for b in series])
    routes = []
    for grp, g in top("in"):
        h = merged(g[5])
        routes.append({"group": grp, "n": g[0], "req_per_min": rate(g[0]), "err4": g[1], "err5": g[2],
                       "p50_ms": _pct(h, 0.5), "p95_ms": _pct(h, 0.95)})
    return {
        "enabled": ENABLED, "hours": hours, "bucket_minutes": bm,
        "totals": {"req_per_min": rate(total("in", 0)), "err5_per_min": rate(total("in", 2)), "err4": total("in", 1),
                   "p50_ms": _pct(all_in, 0.5), "p95_ms": _pct(all_in, 0.95),
                   "out_per_min": rate(total("out", 0)), "out_403": total("out", 3), "out_429": total("out", 4),
                   "out_fail": total("out", 2)},
        "series": [{"at": _dt(first + i * bm).isoformat() + "Z", "minutes": bm,
                    "req_per_min": rate(b[0], bm), "err5_per_min": rate(b[1], bm), "p95_ms": _pct(b[2], 0.95),
                    "out_per_min": rate(b[3], bm), "out_403": b[4], "out_429": b[5], "out_fail": b[6]}
                   for i, b in enumerate(series)],
        "routes": routes,
        "outbound": [{"group": grp, "n": g[0], "per_min": rate(g[0]), "n403": g[3], "n429": g[4], "fail": g[2]}
                     for grp, g in top("out")],
    }


async def view(hours: int, now: float | None = None) -> dict:
    from sqlalchemy import Integer, cast, func, select

    from db.engine import get_session
    from db.models import ThroughputMinute as T
    bm = HOURS[hours]
    cur = int((time.time() if now is None else now) // MIN_S)
    first = cur - hours * 60
    bucket = (cast(func.strftime("%s", T.minute), Integer) - first * MIN_S) // (bm * MIN_S)
    q = (select(bucket, T.kind, T.grp, func.sum(T.n), func.sum(T.n4xx), func.sum(T.n5xx), func.sum(T.n403),
                func.sum(T.n429), func.group_concat(T.hist, ";"))
         .where(T.minute >= _dt(first), T.minute < _dt(cur))
         .group_by(bucket, T.kind, T.grp))
    async with _io_lock():
        async with get_session() as s:
            rows = [tuple(r) for r in (await s.execute(q)).all()]
        rows += [((m - first) // bm, kind, grp, *r[:5], r[5]) for (m, kind, grp), r in _peek(cur) if m >= first]
    return await asyncio.to_thread(_shape, hours, first, rows)
