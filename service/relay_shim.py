from __future__ import annotations

import copy
import functools
import inspect
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from typing import Any


class ListGone(LookupError):
    pass


class BroadcastPreparationFailed(Exception):
    pass


class LiveCheckRefused(PermissionError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


RAISE = object()
marker_calls: ContextVar[list[str] | None] = ContextVar("marker_calls", default=None)


def _record_marker_call(name: str) -> None:
    calls = marker_calls.get()
    if calls is not None:
        calls.append(name)


def _check_returns(returns: Any) -> None:
    if returns is RAISE:
        return
    if callable(returns):
        raise TypeError(f"marker returns= must be a plain value, not callable {returns!r}")
    if isinstance(returns, Mapping) and returns.get("success"):
        raise TypeError(f"marker returns= must not report a success: {returns!r}")


def refusing_marker(attr: str, refuse: Callable[[str, str], Exception], log_fn: Callable[..., Any], label: str,
                    phrase: str, *, reason_prefix: str | None = None):
    logged: set[str] = set()

    def marker(reason: str, returns: Any = RAISE):
        _check_returns(returns)

        def decorate(fn):
            @functools.wraps(fn)
            def wrapper(*_args: Any, **_kwargs: Any) -> Any:
                _record_marker_call(fn.__name__)
                if fn.__name__ not in logged:
                    logged.add(fn.__name__)
                    log_fn("%s: %s %s — %s", label, fn.__name__, phrase, reason)
                if returns is RAISE:
                    raise refuse(fn.__name__, reason)
                return copy.deepcopy(returns)
            setattr(wrapper, attr, reason)
            if reason_prefix is not None:
                wrapper.refusal_reason = f"{reason_prefix}{fn.__name__}"
            return wrapper
        return decorate
    marker.__name__ = marker.__qualname__ = attr
    return marker


def outbound_guard() -> Callable[[Any], Any]:
    from of_client import _guard_outbound

    return _guard_outbound


def plain_text(text: Any) -> Any:
    from of_rich_text import has_html, of_plain

    return of_plain(text) if has_html(text) else text


def outbound_text(text: Any) -> Any:
    return plain_text(outbound_guard()(text))


def vault_id(item: Any) -> int | None:
    v = item.get("id") if isinstance(item, Mapping) else item
    if isinstance(v, str) and v.isascii() and v.isdigit():
        v = int(v)
    return v if type(v) is int and v > 0 else None


def media_vault_id(media: Any) -> int | None:
    return (vault_id(media.get("vaultMediaId")) or vault_id(media)) if isinstance(media, Mapping) else None


def platform_live_check(reason: str, *, fan: str | None = None):
    def decorate(fn):
        bind = inspect.signature(fn).bind if fan else None

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            _record_marker_call(fn.__name__)
            if bind is not None:
                from side_effect_gate import live_check

                fan_id = bind(*args, **kwargs).arguments[fan]
                if refused := live_check(args[0].account_id, fn.__name__, frozenset({str(fan_id)})):
                    raise LiveCheckRefused(refused)
            return fn(*args, **kwargs)
        wrapper.platform_live_check = reason
        return wrapper
    return decorate
