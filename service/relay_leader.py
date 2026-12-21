from __future__ import annotations

import asyncio
import atexit
import fcntl
import logging
import os
import socket
import sys
import threading
from typing import Awaitable, Callable

import relay_drain
import send_ops

log = logging.getLogger("relay-leader")

FILE = "relay-leader.lock"

_leader = False
_fd: int | None = None
_task: asyncio.Task | None = None
_stopping = False
STARTUP_FAILURE = 3
DRAIN_POLL_S = 0.5
RETRY_S = 0.5
RETRY_MAX_S = 60.0


def enabled() -> bool:
    return os.environ.get("RELAY_LEADER_LOCK", "1") != "0"


def idle_follower() -> bool:
    return os.environ.get("RELAY_IDLE_FOLLOWER", "0") == "1"  ##ae_only


def is_leader() -> bool:
    return _leader


def idle() -> bool:
    return idle_follower() and not _leader


def stopping() -> bool:
    return _stopping or send_ops.terminating()


def is_follower() -> bool:
    return _task is not None and not _leader and _fd is None


def lock_path(sync_url: str) -> str | None:
    if not enabled() or not sync_url.startswith("sqlite:///"):
        return None
    db = os.path.abspath(sync_url.split("sqlite:///", 1)[1])
    name = os.path.basename(db)
    lock_file = FILE if name == "chatterly.db" else f"relay-leader-{name}.lock"
    return os.path.join(os.path.dirname(db), lock_file)


def lead_now() -> None:
    global _leader
    _leader = True


def _who() -> str:
    return f"pid={os.getpid()} host={socket.gethostname()} boot_id={send_ops.BOOT_ID}"


def _leaving() -> bool:
    return relay_drain.draining() or send_ops.terminating()


def _wait(path: str, loop: asyncio.AbstractEventLoop, fut: asyncio.Future) -> None:
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
    except BaseException as e:
        def fail(e=e):
            if not fut.done():
                fut.set_exception(e)
        try:
            loop.call_soon_threadsafe(fail)
        except RuntimeError:
            pass
        return

    def hand() -> None:
        if fut.done():
            os.close(fd)
        else:
            fut.set_result(fd)
    try:
        loop.call_soon_threadsafe(hand)
    except RuntimeError:
        os.close(fd)


async def _acquire(path: str) -> int | None:
    loop = asyncio.get_running_loop()
    delay = RETRY_S
    failed = False
    while True:
        if send_ops.terminating():
            return None
        if relay_drain.draining():
            await asyncio.sleep(DRAIN_POLL_S)
            continue
        fut = loop.create_future()
        threading.Thread(target=_wait, args=(path, loop, fut), name="relay-leader-lock", daemon=True).start()
        try:
            fd = await fut
        except Exception:
            (log.warning if failed else log.critical)(
                "relay_leader lock %s unusable, retrying in %.1fs %s", path, delay, _who(), exc_info=not failed)
            failed = True
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX_S)
            continue
        if not _leaving():
            return fd
        os.close(fd)
        log.info("relay_leader released at once (draining or terminating) %s", _who())


async def _lead(path: str, on_acquire: Callable[[], Awaitable[None]]) -> None:
    global _fd
    fd = await _acquire(path)
    if fd is None:
        return
    _fd = fd
    log.info("relay_leader acquired %s", _who())
    try:
        await on_acquire()
    except BaseException:
        if stopping():
            raise
        log.critical("relay_leader takeover failed, exiting with the lock held %s", _who(), exc_info=True)
        for h in logging.getLogger().handlers + log.handlers:
            h.flush()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(STARTUP_FAILURE)
    lead_now()


def start(path: str, on_acquire: Callable[[], Awaitable[None]]) -> None:
    global _task
    log.info("relay_leader waiting for %s %s", path, _who())
    _task = asyncio.create_task(_lead(path, on_acquire), name="relay-leader")


def stop() -> None:
    global _stopping
    _stopping = True
    if _task is not None and not _task.done() and not _leader and _fd is None:
        _task.cancel()


@atexit.register
def _released() -> None:
    if _fd is not None:
        log.info("relay_leader released %s", _who())

