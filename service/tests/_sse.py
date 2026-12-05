import asyncio


async def next_non_ping(gen, timeout: float = 3.0) -> bytes:
    async with asyncio.timeout(timeout):
        while (raw := await anext(gen)).startswith(b": ping"):
            pass
    return raw
