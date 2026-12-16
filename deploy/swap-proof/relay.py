import asyncio
import contextvars
import json
import logging
import os
import re
import runpy
import signal
import socket
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

runpy.run_path("/src/scripts/demo-shots/net_guard.py")

# server.py's basicConfig is a no-op once root has handlers; the file outlives the -next copies' `docker rm`.
fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
root = logging.getLogger()
root.setLevel(logging.INFO)
for h in (logging.StreamHandler(sys.stderr),
          logging.FileHandler(f"/sp/logs/relay-{socket.gethostname()}-{int(time.time())}-{os.getpid()}.log")):
    h.setFormatter(fmt)
    root.addHandler(h)

GATED = contextvars.ContextVar("sp_gated", default=False)
_tick_log = logging.getLogger("sp")
_last_tick: dict[str, float] = {}
_real_sleep = asyncio.sleep
_real_wait_for = asyncio.wait_for


def _tick() -> None:
    task = asyncio.current_task()
    if task is None:
        return
    name = task.get_name()
    if re.fullmatch(r"Task-\d+", name):
        name = getattr(task.get_coro(), "__qualname__", name)
    now = time.monotonic()
    if now - _last_tick.get(name, -1e9) < 0.25:
        return
    _last_tick[name] = now
    boot = getattr(sys.modules.get("send_ops"), "BOOT_ID", "-")
    _tick_log.info("sp_tick boot_id=%s gated=%d task=%s", boot, GATED.get(), name.replace(" ", "_"))


async def _sleep(delay, result=None):
    r = await _real_sleep(delay, result)
    if delay and delay > 0:
        _tick()
    return r


async def _wait_for(fut, timeout):
    try:
        r = await _real_wait_for(fut, timeout)
    except asyncio.TimeoutError:
        if timeout and timeout > 0:
            _tick()
        raise
    if timeout and timeout > 0:
        _tick()
    return r


asyncio.sleep = _sleep
asyncio.wait_for = _wait_for

os.chdir("/app")
sys.path.insert(0, "/app/service")
import server  # noqa: E402
import automation_executor  # noqa: E402
import relay_leader  # noqa: E402
import send_ops  # noqa: E402

_real_drain = automation_executor._drain_due_jobs_once


async def _tracked_drain():
    _tick()
    return await _real_drain()


automation_executor._drain_due_jobs_once = _tracked_drain

_real_start = relay_leader.start


def _start(path, on_acquire):
    async def gated() -> None:
        ctx = contextvars.copy_context()
        ctx.run(GATED.set, True)
        await asyncio.create_task(on_acquire(), name="sp-leader-takeover", context=ctx)
    _real_start(path, gated)


relay_leader.start = _start


@server.app.on_event("startup")
async def _mark_sigterm() -> None:
    prev = signal.getsignal(signal.SIGTERM)
    marker = f"/sp/logs/sigterm-{send_ops.BOOT_ID}"

    def on_term(sig, frame):
        os.close(os.open(marker, os.O_CREAT | os.O_WRONLY, 0o644))
        if callable(prev):
            prev(sig, frame)
    signal.signal(signal.SIGTERM, on_term)


async def app(scope, receive, send):
    if scope["type"] == "http" and scope["path"] == "/_sp/boot":
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": json.dumps({"boot_id": send_ops.BOOT_ID}).encode()})
        return
    await server.app(scope, receive, send)


sys.path.append("/src/scripts/demo-shots")
import privacy_backend  # noqa: E402
import privacy_creator  # noqa: E402
import privacy_ws  # noqa: E402
from privacy_client import PrivacySession  # noqa: E402
from privacy_shim import PrivacyShimClient  # noqa: E402

STUB = os.environ["SP_STUB"]
_client = PrivacyShimClient(PrivacySession(dict(privacy_creator.SESSION)), http=privacy_creator.ReplayHttp("relay"),
                            check_send_route=lambda: None)
_real_get = privacy_backend.get_client
privacy_backend.get_client = lambda aid: _client if aid == privacy_creator.ACCOUNT else _real_get(aid)


def _post(message: dict) -> None:
    req = urllib.request.Request(f"{STUB}/send", data=json.dumps({"content": message["content"]}).encode(),
                                 headers={"content-type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=600).read()


async def _send_once(self, proxy_url, room_id, users, message, budget, before_emit):
    with budget.attempt(before_emit=before_emit):
        await asyncio.to_thread(_post, message)
    return {**message, "senderId": users[0], "sentAt": datetime.now(timezone.utc).isoformat()}


async def _no_socket(self):
    await asyncio.Event().wait()
    yield


privacy_ws.PrivacyWebSocket._send_message_once = _send_once
# The stub has no socket; the pump would spin on a Privacy socket that ends at once.
privacy_ws.PrivacyWebSocket.events = _no_socket

import uvicorn  # noqa: E402

uvicorn.run(app, host="0.0.0.0", port=8787, loop="asyncio",
            timeout_graceful_shutdown=int(os.environ.get("UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN", "35")))
