from __future__ import annotations

import asyncio
import collections
import contextlib
import re
import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

from starlette.requests import Request

T = TypeVar("T")

# Best-effort order, latency wins: 1 s covers arrival skew (the app posts after the one before started), 3 s a normal ~1.3 s OF send.
GRACE_S = 1.0
WAIT_S = 3.0
_POLL_S = 0.25
_KEPT = 4096
_ROUTE = re.compile(r"/api/of/v2/chats/([^/]+)/messages")
_STATE = "send_order"


class _Turn:
    __slots__ = ("here", "seen", "left", "via", "at")

    def __init__(self) -> None:
        self.here, self.seen, self.left, self.via, self.at = 0, False, asyncio.Event(), None, None


_turns: collections.OrderedDict[tuple[str, str, str], _Turn] = collections.OrderedDict()


def _turn(account: str, target: str, op: str) -> _Turn:
    key = (account, target, op)
    if (turn := _turns.get(key)) is None:
        turn = _turns[key] = _Turn()
        while len(_turns) > _KEPT:
            _turns.popitem(last=False)
    return turn


class Order:
    __slots__ = ("account", "target", "after", "gone", "_turn", "_lock", "_wired", "_closed")

    def __init__(self, account: str, target: str, op: str | None, after: str | None) -> None:
        self.account, self.target = account, target
        self.after = after if after and after != op else None
        self.gone = asyncio.Event()
        self._lock, self._wired, self._closed = threading.Lock(), False, False
        self._turn = _turn(account, target, op) if op else None
        if self._turn is not None:
            self._turn.here += 1
            self._turn.seen, self._turn.via, self._turn.at = True, None, None
            self._turn.left.clear()

    def _leave(self, wired: bool) -> None:
        turn, self._turn = self._turn, None
        if turn is None:
            return
        turn.here -= 1
        if turn.here == 0 and wired:
            turn.left.set()
        elif turn.here == 0:
            turn.seen, turn.via = False, self.after
            woken, turn.left = turn.left, asyncio.Event()
            woken.set()

    def wire(self, fn: Callable[[], T]) -> Callable[[], T]:
        loop = asyncio.get_running_loop()

        def run() -> T:
            with self._lock:
                if self._closed:
                    raise RuntimeError("send abandoned before it went out")
                self._wired = True
                if self._turn is not None:
                    self._turn.at = time.monotonic()
            try:
                return fn()
            finally:
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(self._leave, True)
        return run

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._wired:
                return
        self._leave(False)

    async def wait(self, platform: str, account: str, deadline: float) -> None:
        import send_ops
        if self.after is None:
            return
        after, turn = self.after, _turn(self.account, self.target, self.after)
        visited = {self._turn, turn}
        start = time.monotonic()
        cap = min(deadline, start + WAIT_S)
        grace, armed = start + GRACE_S, turn.left
        while not turn.left.is_set() and not self.gone.is_set():
            if not turn.seen and turn.via is not None and (via := _turn(self.account, self.target, turn.via)) not in visited:
                after, turn, armed = turn.via, via, via.left
                visited.add(turn)
                continue
            now = time.monotonic()
            limit = cap if turn.at is None else min(cap, turn.at + WAIT_S)
            if turn.left is not armed or now >= limit:
                break
            until = limit
            if not turn.seen:
                op = send_ops.op_id(platform, account, "composer", self.target, after)
                try:
                    state = await asyncio.wait_for(asyncio.to_thread(send_ops.op_state, account, op), limit - now)
                except TimeoutError:
                    break
                if state not in (None, "claimed") or state is None and now >= grace:
                    break
                until = min(limit, grace if state is None else now + _POLL_S)
            await _first(turn.left, self.gone, until - now)
        if self.gone.is_set():
            raise send_ops.SendRefused(499, "client_gone")


async def _first(a: asyncio.Event, b: asyncio.Event, timeout: float) -> None:
    waits = [asyncio.ensure_future(a.wait()), asyncio.ensure_future(b.wait())]
    try:
        await asyncio.wait(waits, timeout=max(timeout, 0), return_when=asyncio.FIRST_COMPLETED)
    finally:
        for w in waits:
            w.cancel()


def _headers(headers: Any, query: Any) -> tuple[str, str | None, str | None]:
    return (headers.get("x-account-id") or query.get("account_id") or "",
            headers.get("x-op-id"), headers.get("x-after-op"))


def of(request: Request | None, chat_id: Any) -> Order:
    if request is None:
        return Order("", str(chat_id), None, None)
    order = getattr(request.state, _STATE, None)
    if order is None:
        account, op, after = _headers(request.headers, request.query_params)
        order = Order(account, str(chat_id), op, after)
    return order


class Track:
    # Starlette's request.is_disconnected() cannot see a drop behind the audit hook (it swaps in a body replay), so the raw receive is watched here.

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        hit = scope["type"] == "http" and scope["method"] == "POST" and _ROUTE.fullmatch(scope["path"])
        if not hit:
            return await self.app(scope, receive, send)
        req = Request(scope)
        account, op, after = _headers(req.headers, req.query_params)
        order = Order(account, str(int(hit[1])) if hit[1].isdigit() else hit[1], op, after)
        scope.setdefault("state", {})[_STATE] = order
        body_done, watcher = False, None

        async def watch() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass
            order.gone.set()

        async def recv() -> dict:
            nonlocal body_done, watcher
            if body_done:
                await order.gone.wait()
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg["type"] == "http.disconnect":
                body_done = True
                order.gone.set()
            elif not msg.get("more_body"):
                body_done = True
                watcher = asyncio.ensure_future(watch())
            return msg

        async def tagged(msg: dict) -> None:
            if msg["type"] == "http.response.start":
                msg = {**msg, "headers": [*msg.get("headers", ()), (b"x-after-op", b"1")]}
            await send(msg)

        try:
            await self.app(scope, recv, tagged)
        finally:
            if watcher is not None:
                watcher.cancel()
            order.close()
