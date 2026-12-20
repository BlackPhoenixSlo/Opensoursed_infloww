from __future__ import annotations

import asyncio
import contextlib
import fcntl
import glob
import json
import logging
import os
import queue
import sqlite3
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, NamedTuple

import events_decide as ed
import events_wire as ew

log = logging.getLogger("of-relay.events.ring")

SUFFIX = ".sse_ring.db"
KEEP = 8192
# The app drops its cursor after 45 s without a ping (STALE_MS), so an older ring has no reader left.
RESUME_MAX_S = 45.0
BEAT_S = 5.0
TAIL_S = 0.25
SCAN_S = 1.0
TRIM_EVERY = 512
BATCH_MAX = 256
BUSY_S = 5.0
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ring (seq INTEGER PRIMARY KEY AUTOINCREMENT, frame TEXT NOT NULL)",
)
_SET = "INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v"
_STOP, _WAKE, _ROTATE = object(), object(), object()

Rows = list[tuple[int, ew.Frame]]


class Read(NamedTuple):
    epoch: str
    floor: int
    rows: Rows
    gap: bool


def new_epoch() -> str:
    return format(time.time_ns() // 1000, "x")


# A reboot can lose the last commits (synchronous=NORMAL) and a copied data dir is another Cell's ring: neither may resume.
def home() -> str:
    try:
        boot = BOOT_ID.read_text().strip()
    except OSError:
        boot = ""
    return f"{boot}|{os.environ.get('OI_CELL_ID', '')}"


def _frame(seq: int, raw: str) -> ew.Frame:
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError(f"sse ring row {seq} is not an object")
    frame = ew.Frame(body)
    frame.json, frame.eid, frame.t = raw, None, time.monotonic()
    return frame


def _born_locked(path: str) -> int:
    tmp = f"{path}.tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.rename(tmp, path)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _state(path: str) -> str:
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return "gone"
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return "free"
    except OSError:
        return "held"
    finally:
        os.close(fd)


def _unlink(*paths: str) -> None:
    for p in paths:
        with contextlib.suppress(OSError):
            os.unlink(p)


# A relay holds the lock on its `.w<id>` file while every frame it publishes goes through the log, on `.o<id>` while it publishes outside it; a `.w` file nobody holds is a relay that left frames out, so the epoch ends.
class Store:
    def __init__(self, path: Path, deliver: Callable[..., None], failed: Callable[["Store"], None]) -> None:
        self.path = Path(path)
        self.resumed = False
        self._deliver = deliver
        self._failed = failed
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self._gate = threading.Lock()
        self._gone = False
        self._db: sqlite3.Connection | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._id = uuid.uuid4().hex[:12]
        self._in: int | None = None
        self._out: int | None = None
        self._epoch = ""
        self._seq = 0
        self._beat = 0.0
        self._scanned = 0.0
        self._dv = -1
        self._untrimmed = 0
        self._dead = False
        self.leaving: threading.Thread | None = None

    def _file(self, kind: str, who: str | None = None) -> str:
        return f"{self.path}.{kind}{who or self._id}"

    def _others(self, kind: str) -> list[str]:
        mine = self._file(kind)
        return [p for p in glob.glob(f"{glob.escape(str(self.path))}.{kind}*") if p != mine and not p.endswith(".tmp")]

    def _enter(self) -> None:
        if self._in is None:
            self._in = _born_locked(self._file("w"))
            self._out = os.open(self._file("o"), os.O_CREAT | os.O_RDWR, 0o644)

    def load(self) -> ed.Rings:
        self._enter()
        try:
            return self._load()
        except sqlite3.OperationalError:
            raise
        except (sqlite3.DatabaseError, ValueError):
            log.error("sse ring %s unreadable: starting a new one, every stream resyncs", self.path, exc_info=True)
        if self._db is not None:
            with contextlib.suppress(Exception):
                self._db.close()
        if any(_state(p) == "held" for p in self._others("w")):
            raise RuntimeError(f"sse ring {self.path} is unreadable and a sibling relay still writes it")
        _unlink(*(f"{self.path}{tail}" for tail in ("", "-wal", "-shm")))
        return self._load()

    def _load(self) -> ed.Rings:
        db = self._db = sqlite3.connect(self.path, timeout=BUSY_S, isolation_level=None, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        for stmt in _SCHEMA:
            db.execute(stmt)
        self._dv = db.execute("PRAGMA data_version").fetchone()[0]
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        try:
            left = [p for p in self._others("w") if _state(p) == "free"]
            outside = any(_state(p) == "held" for p in self._others("o"))
            meta = dict(db.execute("SELECT k, v FROM meta"))
            self.resumed = (bool(meta.get("epoch")) and meta.get("home") == home() and not left and not outside
                            and meta.get("led") == "1"
                            and 0 <= now - float(meta.get("alive_at") or 0) <= RESUME_MAX_S)
            if not self.resumed:
                db.execute("DELETE FROM ring")
                meta = {"epoch": new_epoch(), "home": home(), "floor": "0", "led": "0"}
            meta["alive_at"] = repr(now)
            db.executemany(_SET, meta.items())
            rows = db.execute("SELECT seq, frame FROM ring ORDER BY seq").fetchall()
            last = db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'ring'").fetchone()
            db.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(Exception):
                db.execute("ROLLBACK")
            raise
        self._reap(left)
        _unlink(*(p for p in self._others("o")
                  if _state(self._file("w", p.rsplit(".o", 1)[1])) == "gone" and _state(p) == "free"))
        st = ed.Rings(meta["epoch"], floor=int(meta.get("floor") or 0))
        for seq, raw in rows:
            frame = _frame(seq, raw)
            frame.eid = f"{st.epoch}.{seq}"
            st = ed.decide_ring(st, ed.Published(frame, seq))
        self._epoch, self._beat, self._scanned = st.epoch, now, time.monotonic()
        self._seq = max(st.seq, last[0] if last else 0)
        return replace(st, seq=self._seq)

    def _reap(self, left: list[str]) -> None:
        for w in left:
            o = self._file("o", w.rsplit(".w", 1)[1])
            _unlink(w, *([o] if _state(o) == "free" else []))

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._thread = threading.Thread(target=self._run, name="sse-ring", daemon=True)
        self._thread.start()

    def put(self, frame: ew.Frame) -> bool:
        with self._gate:
            if not self._gone:
                self._q.put(frame)
                return True
            try:
                self._enter()
            except OSError:
                log.error("sse ring %s: a frame published after close left no mark", self.path, exc_info=True)
            return False

    def wake(self) -> None:
        self._q.put(_WAKE)

    def lead_a_new_epoch(self) -> None:
        self._q.put(_ROTATE)

    def finish(self, timeout: float) -> None:
        self._q.put(_STOP)
        if self._thread is not None:
            self._thread.join(timeout)

    def abandon(self) -> None:
        self._dead = True
        self._q.put(_STOP)
        self.leaving = threading.Thread(target=self._go_outside, name="sse-ring-out", daemon=True)
        self.leaving.start()

    def _go_outside(self) -> None:
        with self._gate:
            if self._out is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(self._out, fcntl.LOCK_EX)
            if self._in is not None:
                os.close(self._in)
                self._in = None

    def stand_aside(self) -> None:
        try:
            self._enter()
        except OSError:
            log.error("sse ring %s: could not mark this relay as outside the ring", self.path, exc_info=True)
        self._dead = True
        self._go_outside()

    def _take(self, wait: float | None) -> tuple[list[ew.Frame], bool, bool]:
        got: list[Any] = []
        try:
            got.append(self._q.get(timeout=wait) if wait else self._q.get_nowait())
            while len(got) < BATCH_MAX and got[-1] is not _STOP:
                got.append(self._q.get_nowait())
        except queue.Empty:
            pass
        frames = [f for f in got if f is not _STOP and f is not _WAKE and f is not _ROTATE]
        return frames, bool(got) and got[-1] is _STOP, any(f is _ROTATE for f in got)

    def _run(self) -> None:
        stop = False
        while not stop:
            frames, stop, rotate = self._take(TAIL_S)
            if self._dead:
                return
            try:
                read = self._write(frames, rotate)
            except Exception:
                log.error("sse ring %s write failed", self.path, exc_info=True)
                self._tell(self._failed, self)
                return
            if self._dead:
                return
            if read.rows or read.gap:
                self._tell(self._deliver, self, read)
        while not self._closed_clean():
            try:
                frames, _, rotate = self._take(None)
                self._write(frames, rotate)
            except Exception:
                log.error("sse ring %s: last frames not written, the next boot starts a new ring", self.path, exc_info=True)
                return

    def _closed_clean(self) -> bool:
        with self._gate:
            if self._dead:
                return True
            if not self._q.empty():
                return False
            _unlink(self._file("o"), self._file("w"))
            for fd in (self._in, self._out):
                if fd is not None:
                    os.close(fd)
            self._in = self._out = None
            self._gone = True
            return True

    def _tell(self, fn: Callable, *args: Any) -> None:
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(fn, *args)  # type: ignore[union-attr]

    def _left(self) -> list[str]:
        if time.monotonic() - self._scanned < SCAN_S:
            return []
        self._scanned = time.monotonic()
        return [p for p in self._others("w") if _state(p) == "free"]

    def _write(self, frames: list[ew.Frame], rotate: bool = False) -> Read:
        db = self._db
        assert db is not None
        now = time.time()
        beat = now - self._beat >= BEAT_S
        left = self._left()
        dv = db.execute("PRAGMA data_version").fetchone()[0]
        if not frames and not beat and not left and not rotate and dv == self._dv:
            return Read(self._epoch, 0, [], False)
        own: dict[int, ew.Frame] = {}
        db.execute("BEGIN IMMEDIATE" if frames or beat or left or rotate else "BEGIN")
        try:
            if left:
                log.error("sse ring %s: a relay left without closing (%d), every stream resyncs", self.path, len(left))
            if rotate:
                db.execute(_SET, ("led", "1"))
            if left or rotate:
                db.execute("DELETE FROM ring")
                db.execute(_SET, ("epoch", new_epoch()))
            meta = dict(db.execute("SELECT k, v FROM meta WHERE k IN ('epoch', 'floor')"))
            for f in frames:
                raw = ew.frame_json(f, ed.first_key(f) or "event")
                own[db.execute("INSERT INTO ring (frame) VALUES (?)", (raw,)).lastrowid] = f
            if frames or beat:
                db.execute(_SET, ("alive_at", repr(now)))
            rows = db.execute("SELECT seq, frame FROM ring WHERE seq > ? ORDER BY seq", (self._seq,)).fetchall()
            self._untrimmed += len(frames)
            if self._untrimmed >= TRIM_EVERY and rows and rows[-1][0] > KEEP:
                self._untrimmed = 0
                floor = rows[-1][0] - KEEP
                db.execute("DELETE FROM ring WHERE seq <= ?", (floor,))
                db.execute("UPDATE meta SET v = ? WHERE k = 'floor' AND CAST(v AS INTEGER) < ?", (str(floor), floor))
            db.execute("COMMIT")
        except BaseException:
            with contextlib.suppress(Exception):
                db.execute("ROLLBACK")
            raise
        self._reap(left)
        epoch, floor = meta["epoch"], int(meta.get("floor") or 0)
        gap = epoch != self._epoch or floor > self._seq
        self._dv, self._epoch = dv, epoch
        if frames or beat:
            self._beat = now
        if rows:
            self._seq = rows[-1][0]
        return Read(epoch, floor, [(seq, own.get(seq) or _frame(seq, raw)) for seq, raw in rows], gap)
