from __future__ import annotations

import contextlib
import contextvars
import importlib
import logging
import os
import re
import threading
import types
from typing import TYPE_CHECKING, Callable

import push_decide as pd

if TYPE_CHECKING:
    import httpx

log = logging.getLogger("of-relay.push")

PROVIDERS = ("apns", "fcm")
DEFAULT_TOPICS = ("com.inflowwww.app",)
_TOKEN = {"apns": re.compile(r"[0-9a-fA-F]{64,200}"), "fcm": re.compile(r"[A-Za-z0-9_:\-]{32,1024}")}
_mods: dict[str, types.ModuleType | None] = {}
_lock = threading.Lock()
_fence: contextvars.ContextVar[Callable[[], bool] | None] = contextvars.ContextVar("push_fence", default=None)


def _parse_topics(raw: str | None) -> frozenset[str]:
    if raw is None or not raw.strip():
        return frozenset(DEFAULT_TOPICS)
    got = {t.strip() for t in raw.split(",") if t.strip()}
    bad = {t for t in got if ":" in t}
    good = frozenset(got - bad)
    if bad:
        log.warning("PUSH_NATIVE_TOPICS: ignoring %s (a topic cannot contain ':')%s", sorted(bad),
                    "" if good else "; native registration is off")
    return good


TOPICS = _parse_topics(os.environ.get("PUSH_NATIVE_TOPICS"))


def _load(name: str) -> types.ModuleType | None:
    try:
        return importlib.import_module(f"push_{name}")
    except (Exception, SystemExit) as e:
        if isinstance(e, ModuleNotFoundError) and e.name == f"push_{name}":
            log.info("push_%s not installed: %s push is off", name, name)
        else:
            log.warning("push_%s failed to import: %s push is off", name, name, exc_info=True)
        return None


def transport(name: str) -> types.ModuleType | None:
    if name not in PROVIDERS:
        return None
    if name not in _mods:
        with _lock:
            if name not in _mods:
                _mods[name] = _load(name)
    return _mods[name]


def enabled(name: str) -> bool:
    t = transport(name)
    try:
        return bool(t is not None and t.enabled())
    except Exception:
        log.debug("push_%s enabled() raised", name, exc_info=True)
        return False


def status() -> dict[str, bool]:
    return {p: enabled(p) for p in PROVIDERS}


def parse(ep: str) -> tuple[str, str, str] | None:
    if len(ep) > pd.ENDPOINT_MAX:
        return None
    parts = ep.split(":", 3)
    if len(parts) != 4 or parts[0] != "native" or parts[1] not in PROVIDERS or not parts[2] or not parts[3]:
        return None
    return parts[1], parts[2], parts[3]


def endpoint(provider: str, topic: str, token: str) -> str:
    return f"native:{provider}:{topic}:{token}"


def clean_token(provider: str, token: str) -> str | None:
    rx = _TOKEN.get(provider)
    if rx is None or not rx.fullmatch(token):
        return None
    return token.lower() if provider == "apns" else token


def fenced() -> bool:
    # Transports call this with no await before the external POST: a Rebind during a token mint must not send.
    f = _fence.get()
    return f is None or f()


async def send(provider: str, topic: str, token: str, payload: dict, urgency: str,
               client: httpx.AsyncClient, fence: Callable[[], bool] | None = None) -> tuple[int | None, str | None]:
    reset = _fence.set(fence)
    try:
        return await transport(provider).send(token, topic, payload, urgency, client)
    except Exception:
        log.warning("push_%s send raised", provider, exc_info=True)
        return None, None
    finally:
        _fence.reset(reset)


async def aclose() -> None:
    for mod in list(_mods.values()):
        close = getattr(mod, "aclose", None)
        if close is not None:
            with contextlib.suppress(Exception):
                await close()
