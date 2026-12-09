from __future__ import annotations

from fastapi import Request


async def capped_body(request: Request, cap: int) -> bytes | None:
    cl = request.headers.get("content-length")
    if cl is not None and cl.isascii() and cl.isdigit() and (len(cl) > 18 or int(cl) > cap):
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > cap:
            return None
    return bytes(buf)
