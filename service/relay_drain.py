from __future__ import annotations

import asyncio
import logging
import os
import time

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

import automation_executor as ax
import send_ops
from deploy_notice import _local

log = logging.getLogger(__name__)

PATH = "/_local/drain"
RELEASE_S = float(os.environ.get("RELAY_PREDRAIN_RELEASE_S", "120"))
CUT_QUIET_S = 1.0
CUT_OUT_S = 2.0
CUT_TICK_S = 0.25

_state = "idle"
_drained = False
_waited_s = 0.0
_wait: asyncio.Task | None = None
_release: asyncio.TimerHandle | None = None
_cut: asyncio.Task | None = None
_out_at: float | None = None
_routed_at = 0.0
_terminating = False


def mark_term() -> None:
    global _terminating
    _terminating = True


def terminating() -> bool:
    return _terminating


def status() -> dict:
    left = None
    if _release is not None and _state == "drained":
        left = max(0.0, round(_release.when() - asyncio.get_running_loop().time(), 1))
    return {"state": _state, "drained": _drained, "waited_s": _waited_s, "runs_inflight": ax.runs_inflight(),
            "claimed_sends": ax.sends_open(), "release_in_s": left}


def draining() -> bool:
    return _state in ("draining", "drained")


def _release_claims() -> None:
    global _state, _drained, _release
    _release = None
    if ax.resume_claiming():
        _state, _drained = "released", False
        log.warning("relay_predrain released: no stop within %.0fs, automations resume", RELEASE_S)


async def _run() -> None:
    global _state, _drained, _waited_s, _release
    try:
        _drained = await ax.wait_idle(ax.DRAIN_S)
    finally:
        _waited_s = round(ax.drain_elapsed(), 2)
        _state = "drained"
        _release = asyncio.get_running_loop().call_later(RELEASE_S, _release_claims)
    (log.info if _drained else log.warning)("relay_predrain done %s", status())


async def _with_ledger() -> dict:
    try:
        claimed = (await asyncio.to_thread(send_ops.in_flight))["claimed"]
    except Exception:
        claimed = None
    return {**status(), "ledger_claims": claimed}


async def _cut_sse() -> None:
    import events
    while draining():
        now = time.monotonic()
        if _out_at is not None and now - _out_at >= CUT_OUT_S and now - _routed_at >= CUT_QUIET_S:
            n = events.cut_streams()
            if n:
                log.warning("relay_predrain sse_cut streams=%d out_s=%.1f", n, now - _out_at)
        await asyncio.sleep(CUT_TICK_S)


async def drain() -> dict:
    global _state, _drained, _wait, _release, _cut, _out_at
    if _state == "drained" and _release is not None:
        _release.cancel()
        _release = asyncio.get_running_loop().call_later(RELEASE_S, _release_claims)
    if _state in ("idle", "released"):
        ax.stop_claiming(final=False)
        _state, _drained = "draining", False
        _wait = asyncio.create_task(_run())
        _out_at = None
        _cut = asyncio.create_task(_cut_sse())
    if _wait is not None and not _wait.done():
        await asyncio.shield(_wait)
    return status()


async def relay_drain_hook(request: Request, call_next) -> Response:
    global _out_at, _routed_at
    path = request.url.path
    if path != PATH:
        if path == "/readyz":
            resp = await call_next(request)
            # Only Caddy's health probe names oi_cell; its 503 is the mark-out, and every route re-probes within CUT_OUT_S.
            if resp.status_code == 503 and _out_at is None and draining() and "oi_cell" in request.query_params:
                _out_at = time.monotonic()
            return resp
        if path != "/livez":
            _routed_at = time.monotonic()
        return await call_next(request)
    if not _local(request):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if request.method == "POST":
        return JSONResponse(await drain())
    if request.method == "GET":
        return JSONResponse(await _with_ledger())
    return JSONResponse({"detail": "method not allowed"}, status_code=405)
