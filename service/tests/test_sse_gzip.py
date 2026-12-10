#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import zlib  # noqa: E402
from unittest.mock import patch  # noqa: E402

import events_wire as ew  # noqa: E402
import sse_gzip  # noqa: E402

client = _harness.make_client()


def case_accepts_gzip_parsing():
    assert sse_gzip.accepts_gzip("gzip") is True
    assert sse_gzip.accepts_gzip("deflate, br, gzip") is True
    assert sse_gzip.accepts_gzip("gzip;q=0.8, br;q=1.0") is True
    assert sse_gzip.accepts_gzip("GZIP") is True
    assert sse_gzip.accepts_gzip("gzip;q=0") is False
    assert sse_gzip.accepts_gzip("gzip;q=0.0") is False
    assert sse_gzip.accepts_gzip("identity") is False
    assert sse_gzip.accepts_gzip("br, deflate") is False
    assert sse_gzip.accepts_gzip("") is False
    assert sse_gzip.accepts_gzip(None) is False
    assert sse_gzip.accepts_gzip("gzip;q=bad") is False


async def case_gzip_stream_flushes_every_frame_immediately():
    frames = [
        b": connected\n\n",
        *(f'event: api2_chat_message\ndata: {json.dumps({"id": i, "text": "hello world " * 20})}\n\n'.encode()
          for i in range(6)),
    ]

    async def src():
        for f in frames:
            yield f

    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    wire_total = 0
    raw_total = sum(len(f) for f in frames)
    gen = sse_gzip.gzip_stream(src())
    for expected in frames:
        chunk = await gen.__anext__()
        wire_total += len(chunk)
        plain = dec.decompress(chunk)
        assert plain == expected, (plain, expected)
    tail = b""
    async for rest in gen:
        wire_total += len(rest)
        tail += dec.decompress(rest)
    tail += dec.flush()
    assert tail == b""
    assert wire_total < raw_total * 0.35, (wire_total, raw_total)


async def case_gzip_stream_handles_early_disconnect():
    async def src():
        yield b": connected\n\n"
        await asyncio.sleep(10)
        yield b"event: ping\ndata: {}\n\n"

    gen = sse_gzip.gzip_stream(src())
    first = await gen.__anext__()
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    assert dec.decompress(first) == b": connected\n\n"
    await gen.aclose()


async def case_gzip_stream_takes_str_frames_like_sse_stream_yields():
    async def src():
        yield ": connected\n\n"
        yield b"event: ping\ndata: {}\n\n"

    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    got = b"".join([dec.decompress(c) async for c in sse_gzip.gzip_stream(src())]) + dec.flush()
    assert got == b": connected\n\nevent: ping\ndata: {}\n\n", got


def case_events_route_negotiates_gzip_without_double_compress():
    r = client.post("/auth/register", json={"username": "ssegzip_owner", "password": "test-password-123"})
    assert r.status_code < 300, r.text

    async def fake_stream(*_a, **_kw):
        yield b": connected\n\n"
        yield ew.ping(1700000000.0, {"1": 111}, {"1": 2})

    import server
    with patch.object(server, "sse_stream", side_effect=fake_stream):
        r_gz = client.get("/events?scope=all&lease=1", headers={"Accept-Encoding": "gzip, deflate, br"})
        assert r_gz.status_code == 200, r_gz.status_code
        assert r_gz.headers.get("content-encoding") == "gzip", dict(r_gz.headers)
        assert "accept-encoding" in (r_gz.headers.get("vary") or "").lower(), dict(r_gz.headers)
        assert ": connected\n\n" in r_gz.text and "event: ping" in r_gz.text, r_gz.text

        r_plain = client.get("/events?scope=all&lease=1", headers={"Accept-Encoding": "identity"})
        assert r_plain.status_code == 200, r_plain.status_code
        assert r_plain.headers.get("content-encoding") is None, dict(r_plain.headers)
        assert ": connected\n\n" in r_plain.text and "event: ping" in r_plain.text, r_plain.text


_harness.run()
