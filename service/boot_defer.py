from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
import logging
import os
from typing import Any, Callable

log = logging.getLogger("of-relay.boot_defer")

_OFF = ("0", "false", "no", "off")
PROBE_PATHS = ("/livez", "/readyz")
_IGNORE_PREFIXES = (*PROBE_PATHS, "/health", "/healthz", "/events", "/api/events", "/metrics")
_SCREEN_PREFIXES = (
    "/admin/screens/",
    "/admin/chats/",
    "/admin/messages",
    "/api/of/v2/chats",
    "/api/of/v2/messages",
    "/admin/accounts",
    "/admin/vault",
    "/admin/stats",
)

ENABLED = os.environ.get("BOOT_DEFER_BG", "1").strip().lower() not in _OFF
MAX_WAIT_S = max(0.0, float(os.environ.get("BOOT_DEFER_MAX_S", "2.0")))
SETTLE_S = max(0.0, float(os.environ.get("BOOT_DEFER_SETTLE_S", "0.05")))

_armed = False
_released = True
_first_screen_seen = False
_in_flight = 0
_loop: asyncio.AbstractEventLoop | None = None
_ready: asyncio.Event | None = None
_settle_handle: asyncio.TimerHandle | None = None
_fallback_handle: asyncio.TimerHandle | None = None
_hooks: list[tuple[str, contextvars.Context, Callable[[], Any]]] = []
_hook_tasks: set[asyncio.Task] = set()


def enabled() -> bool:
    return ENABLED


def is_pending() -> bool:
    if not _armed or _released or _loop is None or _loop.is_closed():
        return False
    try:
        return asyncio.get_running_loop() is _loop
    except RuntimeError:
        return False


def arm() -> None:
    global _armed, _released, _first_screen_seen, _in_flight, _loop, _ready
    _cancel_handles()
    _hooks.clear()
    _first_screen_seen = False
    _in_flight = 0
    _loop = asyncio.get_running_loop()
    _ready = asyncio.Event()
    if not enabled():
        _armed = False
        _released = True
        _ready.set()
        return
    _armed = True
    _released = False


def start_clock() -> None:
    global _fallback_handle
    if _armed and not _released and _loop is not None and _fallback_handle is None:
        _fallback_handle = _loop.call_later(MAX_WAIT_S, release)


def release() -> None:
    global _released
    if _released:
        return
    _released = True
    _cancel_handles()
    if _ready is not None:
        _ready.set()
    hooks = list(_hooks)
    _hooks.clear()
    for name, ctx, fn in hooks:
        try:
            res = ctx.run(fn)
            if inspect.isawaitable(res):
                task = asyncio.create_task(_run_hook(name, res), name=name, context=ctx)
                _hook_tasks.add(task)
                task.add_done_callback(_hook_tasks.discard)
        except Exception:
            log.exception("deferred boot hook %s failed", name)


async def _run_hook(name: str, aw: Any) -> None:
    try:
        await aw
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("deferred boot hook %s failed", name)


def _deferred(name: str, fn: Callable[[], Any]) -> bool:
    if not is_pending():
        return False
    _hooks.append((name, contextvars.copy_context(), fn))
    return True


def on_ready(name: str, fn: Callable[[], Any]) -> None:
    if _deferred(name, fn):
        return
    res = fn()
    if inspect.isawaitable(res):
        task = asyncio.create_task(_run_hook(name, res), name=name)
        _hook_tasks.add(task)
        task.add_done_callback(_hook_tasks.discard)


async def run_or_defer(name: str, fn: Callable[[], Any]) -> None:
    if _deferred(name, fn):
        return
    res = fn()
    if inspect.isawaitable(res):
        await res


async def wait_ready() -> None:
    if not _armed or _released or _ready is None:
        return
    if _loop is not asyncio.get_running_loop():
        return
    await _ready.wait()


async def after_ready(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    await wait_ready()
    res = fn(*args, **kwargs)
    if inspect.isawaitable(res):
        return await res
    return res


def _cancel_handles() -> None:
    global _settle_handle, _fallback_handle
    if _settle_handle is not None:
        _settle_handle.cancel()
        _settle_handle = None
    if _fallback_handle is not None:
        _fallback_handle.cancel()
        _fallback_handle = None


async def stop() -> None:
    global _armed, _released, _in_flight, _first_screen_seen, _ready, _loop
    _cancel_handles()
    _hooks.clear()
    _armed = False
    _released = True
    _in_flight = 0
    _first_screen_seen = False
    _ready = None
    _loop = None
    tasks = list(_hook_tasks)
    for t in tasks:
        if not t.done():
            t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _hook_tasks.clear()


@contextlib.contextmanager
def track_request(path: str):
    global _in_flight, _first_screen_seen, _settle_handle
    if _released or not _armed or path.startswith(_IGNORE_PREFIXES):
        yield
        return
    _in_flight += 1
    if _settle_handle is not None:
        _settle_handle.cancel()
        _settle_handle = None
    try:
        yield
    finally:
        _in_flight = max(0, _in_flight - 1)
        if path.startswith(_SCREEN_PREFIXES):
            _first_screen_seen = True
        if _first_screen_seen and _in_flight == 0 and _armed and not _released and _loop is not None:
            if _settle_handle is not None:
                _settle_handle.cancel()
            if SETTLE_S <= 0:
                release()
            else:
                _settle_handle = _loop.call_later(SETTLE_S, release)
