from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from ipaddress import ip_address

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

PATH = "/_local/deploy-notice"
KIND = "deploy_notice"
LINGER_S = 600

_notice: dict | None = None


def _local(request: Request) -> bool:
    try:
        loopback = request.client is not None and ip_address(request.client.host).is_loopback
    except ValueError:
        loopback = False
    return loopback and not any(k.startswith("x-forwarded-") or k in ("forwarded", "via") for k in request.headers)


def announce(in_s: float, now: float | None = None) -> dict:
    global _notice
    import events
    now = time.time() if now is None else now
    _notice = {"deadline_ts": now + in_s, "set_at": now, "linger_s": LINGER_S}
    events.publish({KIND: dict(_notice), "__relay_notice": events.ed.RELAY_NOTICE})
    return _notice


def frame(now: float | None = None) -> dict | None:
    n = _notice
    if n is None or (time.time() if now is None else now) > n["deadline_ts"] + LINGER_S:
        return None
    return {KIND: dict(n)}


async def deploy_notice_hook(request: Request, call_next) -> Response:
    if request.url.path != PATH or request.method != "POST":
        return await call_next(request)
    if not _local(request):
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    try:
        in_s = float(json.loads(await request.body() or b"{}").get("in_s", 60))
    except (ValueError, AttributeError, TypeError, OverflowError):
        return JSONResponse({"detail": "in_s must be a number"}, status_code=422)
    if not 0 <= in_s <= 3600:
        return JSONResponse({"detail": "in_s must be 0..3600"}, status_code=422)
    notice = announce(in_s)
    import relay_events
    utc = lambda ts: datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None)
    await relay_events.record("notice", at=utc(notice["set_at"]), deadline_at=utc(notice["deadline_ts"]))
    return JSONResponse(notice)
