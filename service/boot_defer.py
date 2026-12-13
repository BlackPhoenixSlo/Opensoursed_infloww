from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import os
from typing import Any, Callable

log = logging.getLogger("of-relay.boot_defer")

_OFF = ("0", "false", "no", "off")
_IGNORE_PREFIXES = ("/livez", "/health", "/healthz", "/readyz", "/events", "/api/events", "/metrics")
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
_hooks: list[tuple[str, Callable[[], Any]]] = []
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


def arm(*, max_wait_s: float | None = None) -> None:
    global _armed, _released, _first_screen_seen, _in_flight, _loop, _ready, _settle_handle, _fallback_handle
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
    delay = MAX_WAIT_S if max_wait_s is None else max(0.0, max_wait_s)
    _fallback_handle = _loop.call_later(delay, release)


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
    for name, fn in hooks:
        try:
            res = fn()
            if inspect.isawaitable(res):
                task = asyncio.create_task(_run_hook(name, res), name=name)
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


def on_ready(name: str, fn: Callable[[], Any]) -> None:
    if is_pending():
        _hooks.append((name, fn))
        return
    res = fn()
    if inspect.isawaitable(res):
        task = asyncio.create_task(_run_hook(name, res), name=name)
        _hook_tasks.add(task)
        task.add_done_callback(_hook_tasks.discard)


async def run_or_defer(name: str, fn: Callable[[], Any]) -> None:
    if is_pending():
        _hooks.append((name, fn))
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


def _should_track(path: str) -> bool:
    return not path.startswith(_IGNORE_PREFIXES)


def _is_screen(path: str) -> bool:
    return path.startswith(_SCREEN_PREFIXES)


@contextlib.contextmanager
def track_request(path: str):
    global _in_flight, _first_screen_seen, _settle_handle
    if _released or not _armed or not _should_track(path):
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
        if _is_screen(path):
            _first_screen_seen = True
        if _first_screen_seen and _in_flight == 0 and _armed and not _released and _loop is not None:
            if _settle_handle is not None:
                _settle_handle.cancel()
            if SETTLE_S <= 0:
                release()
            else:
                _settle_handle = _loop.call_later(SETTLE_S, release)


class BootDeferMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if _released or not _armed or scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        with track_request(scope.get("path") or ""):
            await self.app(scope, receive, send)
