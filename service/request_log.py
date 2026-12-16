from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import time
from contextlib import suppress
from urllib.parse import unquote_plus

import cell_stats
from boot_defer import PROBE_PATHS
import throughput
from auth import get_request_user
from chatters import get_request_chatter
from of_client import READ_TIMING
from request_priority import request_priority

log = logging.getLogger("of-relay")
_SKIP = frozenset({*PROBE_PATHS, "/health"})
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")

_QUERY_BYTES = 8192
_QUERY_FIELDS = 64
_QUERY_LOG_CHARS = 128
_SAFETY_KEYS = {
    key: re.compile(rb"(?:^|&)" + b"".join(f"(?:{c}|%{ord(c):02x})".encode() for c in key) + rb"(?==|&|$)")
    for key in ("bust", "refresh")
}


def _new_rid() -> str:
    while (rid := secrets.token_hex(5)).isdigit():
        pass
    return rid


def _clean(raw: bytes | None, cap: int = 64) -> str:
    return _UNSAFE.sub("", (raw or b"").decode("latin-1"))[:cap]


def _query_keys(raw: bytes | None) -> str:
    if not raw:
        return "-"
    prefix = raw[:_QUERY_BYTES]
    truncated = len(raw) > len(prefix)
    if truncated:
        prefix = prefix.rpartition(b"&")[0]
    fields = prefix.split(b"&", _QUERY_FIELDS)
    truncated |= len(fields) > _QUERY_FIELDS
    keys = set()
    for field in fields[:_QUERY_FIELDS]:
        key = unquote_plus(field.partition(b"=")[0].decode("latin-1"))
        clean = _UNSAFE.sub("", key)[:32]
        if clean:
            keys.add(clean)
    if truncated:
        keys.update(key for key, pattern in _SAFETY_KEYS.items() if pattern.search(raw))
    ordered = sorted(keys & _SAFETY_KEYS.keys())
    size = sum(len(key) + 1 for key in ordered)
    for key in sorted(keys - _SAFETY_KEYS.keys()):
        if size + len(key) + 2 > _QUERY_LOG_CHARS:
            truncated = True
            break
        ordered.append(key)
        size += len(key) + 1
    return ",".join(sorted(ordered) + (["!"] if truncated else [])) or "-"


def _slow_ms() -> float:
    try:
        return float(os.environ.get("CHATTERLY_SLOW_REQ_MS", "1000"))
    except ValueError:
        return 1000.0


def _server_timing(t: dict, total_ms: int) -> bytes | None:
    ms = lambda k: int(t.get(k, 0.0) * 1000)  # noqa: E731
    try:
        up, calls = max(0, ms("call_s") - ms("signed_wait_s")), int(max(t.get("of_calls", 0), t.get("up_calls", 0)))
        db = f", db;dur={ms('db_s')}" if "db_s" in t else ""
    except (TypeError, ValueError, OverflowError):
        return None
    return (f"up;dur={up}, upn;dur={calls}, lane;dur={ms('lane_wait_s')}, sign;dur={ms('signed_wait_s')}{db}"
            f", total;dur={total_ms}").encode()


class RequestLog:
    def __init__(self, app, redact=lambda path: path):
        self.app, self.redact = app, redact

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in _SKIP:
            return await self.app(scope, receive, send)
        hdrs = dict(scope["headers"])
        rid = _clean(hdrs.get(b"x-request-id")) or _new_rid()
        scope.setdefault("state", {})["request_id"] = rid
        t0, done, status, stream, gone = time.perf_counter(), None, None, False, False
        timing: dict = {}
        timing_token = READ_TIMING.set(timing)

        async def send_wrap(msg):
            nonlocal done, status, stream
            if msg["type"] == "http.response.start":
                status = msg["status"]
                stream = any(k.lower() == b"content-type" and v.startswith(b"text/event-stream")
                             for k, v in msg.get("headers", ()))
                st = None if stream else _server_timing(timing, int((time.perf_counter() - t0) * 1000))
                added = [(b"x-request-id", rid.encode())] + ([(b"server-timing", st)] if st else [])
                msg = {**msg, "headers": [*msg.get("headers", ()), *added]}
            elif msg["type"] == "http.response.body" and not msg.get("more_body", False):
                done = time.perf_counter()
            await send(msg)

        async def receive_wrap():
            nonlocal gone
            msg = await receive()
            gone = gone or msg["type"] == "http.disconnect"
            return msg

        exc_gone = False
        try:
            await self.app(scope, receive_wrap, send_wrap)
        except asyncio.CancelledError:
            exc_gone = gone
            raise
        except RuntimeError as exc:
            exc_gone = gone and str(exc) == "No response returned."
            raise
        finally:
            READ_TIMING.reset(timing_token)
            if status is None:
                status = 499 if (exc_gone or scope.get("state", {}).get("client_gone")) else 500
            ms = ((done or time.perf_counter()) - t0) * 1000
            route = scope.get("route")
            path = getattr(route, "path_format", None) or getattr(route, "path", None)
            if throughput.ENABLED:
                throughput.inbound(path, status, None if stream else ms)
            if cell_stats.ENABLED and route is not None and not stream:
                path = path or self.redact(scope["path"])
                cell_stats.route(f"{scope['method']} {path}", ms)
            user, chatter = get_request_user(), get_request_chatter()
            with suppress(Exception):
                path = path or self.redact(scope["path"])
                params = scope.get("path_params") or {}
                extra = {"user": user and user.id, "chatter": chatter and chatter.id,
                         "acct": _clean(str(params.get("account_id") or params.get("aid") or "").encode())
                         or _clean(hdrs.get(b"x-account-id")),
                         "stream": stream and "1",
                         "pri": request_priority(scope["path"], (hdrs.get(b"x-priority") or b"").decode("latin-1"))
                         == "background" and "bg"}
                tail = "".join(f" {k}={v}" for k, v in extra.items() if v)
                level = logging.WARNING if not stream and ms > _slow_ms() else logging.INFO
                log.log(level, "req id=%s method=%s path=%s status=%s ms=%.1f%s q=%s",
                        rid, scope["method"], path, status, ms, tail, _query_keys(scope.get("query_string")))
