from __future__ import annotations

import contextlib
from datetime import datetime

import send_ops
from db.engine import get_session
from db.models import Message

_ids = iter(range(7_600_000_000, 8_000_000_000))

@contextlib.contextmanager
def _at_hold(module, n: int, act):
    real, calls = module.hold_with_typing, [0]

    async def _hold(*a, **k):
        calls[0] += 1
        if calls[0] == n:
            await act()
        return await real(*a, **k)
    module.hold_with_typing = _hold
    try:
        yield calls
    finally:
        module.hold_with_typing = real


@contextlib.contextmanager
def _anchors():
    real, seen = send_ops.automated_sync, []

    def _sync(account_id, kind, fan_id, anchor, send, *, part=0, **kw):
        seen.append((anchor, part))
        return real(account_id, kind, fan_id, anchor, send, part=part, **kw)
    send_ops.automated_sync = _sync
    try:
        yield seen
    finally:
        send_ops.automated_sync = real


@contextlib.contextmanager
def _slow_typing(module, text: str, seconds: float = 30.0):
    real = module.typing_delay_seconds
    module.typing_delay_seconds = lambda t, wpm: seconds if t == text else 0.0
    try:
        yield
    finally:
        module.typing_delay_seconds = real



async def _msg(aid: str, fan_id: int, at: datetime, body: str, direction: str, **kw) -> None:
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan_id, message_id=next(_ids), direction=direction,
                      body=body, created_at=at, **kw))


async def _out(aid: str, fan_id: int, at: datetime, body: str, **kw) -> None:
    await _msg(aid, fan_id, at, body, "out", **kw)


def _fan_says(aid: str, fan_id: int, body: str = "wait what"):
    async def act():
        await _msg(aid, fan_id, datetime.utcnow(), body, "in")
    return act
