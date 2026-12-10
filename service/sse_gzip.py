from __future__ import annotations

import zlib
from collections.abc import AsyncIterator


def accepts_gzip(header: str | None) -> bool:
    if not header:
        return False
    for part in header.split(","):
        tokens = [t.strip().lower() for t in part.split(";") if t.strip()]
        if not tokens or tokens[0] != "gzip":
            continue
        q = 1.0
        for param in tokens[1:]:
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        if q > 0:
            return True
    return False


async def gzip_stream(body: AsyncIterator[bytes | str], level: int = 6) -> AsyncIterator[bytes]:
    comp = zlib.compressobj(level, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    async for chunk in body:
        if not chunk:
            continue
        if isinstance(chunk, str):
            chunk = chunk.encode()
        out = comp.compress(chunk) + comp.flush(zlib.Z_SYNC_FLUSH)
        if out:
            yield out
    tail = comp.flush(zlib.Z_FINISH)
    if tail:
        yield tail
