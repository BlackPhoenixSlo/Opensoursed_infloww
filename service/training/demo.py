from __future__ import annotations

import os
from contextvars import ContextVar

MSG_CAP = 8
LIMIT_DETAIL = f"Demo limit: {MSG_CAP} messages per practice chat. The full version has no limit."

_granted: ContextVar[bool | None] = ContextVar("training_full_version", default=None)


def use(granted) -> None:
    _granted.set(granted if isinstance(granted, bool) else None)


def global_on() -> bool:
    return os.environ.get("TRAINING_DEMO", "0").strip().lower() not in ("0", "off", "false", "no")


def on() -> bool:
    g = _granted.get()
    return g is False or (global_on() and g is not True)


def info() -> dict:
    return {"on": on(), "msg_cap": MSG_CAP if on() else None}
