#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402

_harness.bootstrap()

import json  # noqa: E402
import time  # noqa: E402

import events  # noqa: E402
import events_wire as ew  # noqa: E402

DM = {"api2_chat_message": {"id": 7}, "__account_id": "11"}
AGENCY = {"agency_notifications": {"unread": 2}, "__agency": "owner:5"}
NOTICE = {"deploy_notice": {"v": "x"}, "__relay_notice": events.ed.RELAY_NOTICE}


def _wire(sub) -> list[dict]:
    got = []
    while not sub.q.empty():
        item = sub.q.get_nowait()
        frames = list(item) if isinstance(item, events._Batch) else [item]
        got.append(json.loads(ew.sse_out(frames).decode().split("data: ", 1)[1]))
    return got


def _assert_now(frame: dict) -> None:
    st = frame["__st"]
    assert isinstance(st, int) and not isinstance(st, bool), frame
    assert abs(st - time.time() * 1000) <= 1000, (st, time.time() * 1000)


async def _fanned(event: dict, scope: str, accounts, agencies) -> dict:
    sub = events._register(scope, accounts, agencies)
    try:
        assert events._fanout(dict(event)) == 1
        got = _wire(sub)
        assert len(got) == 1, got
        return got[0]
    finally:
        await events.unsubscribe(scope, sub.q)


async def case_account_frame_carries_integer_send_ms():
    got = await _fanned(DM, "all", frozenset({"11"}), frozenset())
    _assert_now(got)
    assert {k: v for k, v in got.items() if k != "__st"} == DM, got
    assert next(iter(got)) == "api2_chat_message"


async def case_agency_frame_carries_send_ms():
    got = await _fanned(AGENCY, "all", frozenset({"11"}), frozenset({"owner:5"}))
    _assert_now(got)
    assert {k: v for k, v in got.items() if k != "__st"} == AGENCY, got


async def case_broadcast_frame_carries_send_ms():
    got = await _fanned(NOTICE, "all", frozenset({"11"}), frozenset())
    _assert_now(got)
    assert {k: v for k, v in got.items() if k != "__st"} == {"deploy_notice": {"v": "x"}}, got


class _Req:
    headers: dict = {}

    async def is_disconnected(self) -> bool:
        return False


def _data(raw: bytes) -> dict:
    return json.loads(raw.decode().split("data: ", 1)[1].split("\n", 1)[0])


async def case_reconnect_notice_heartbeat_and_resync_carry_send_ms():
    import deploy_notice
    events._ring = events.ed.Rings(events._EPOCH)
    deploy_notice.announce(60)
    gen = events.sse_stream(_Req(), "all", accounts=frozenset({"11"}), agencies=frozenset(),
                            last_event_id="not-an-id")
    try:
        connected = await gen.__anext__()
        assert connected.startswith(ew.CONNECTED), connected
        notice = _data(connected[len(ew.CONNECTED):])
        assert "deploy_notice" in notice, notice
        _assert_now(notice)
        resync = await gen.__anext__()
        assert resync.startswith(b"event: resync\n"), resync
        _assert_now(_data(resync))
        assert (await gen.__anext__()).startswith(b"event: ping\n"), "the head"
        beat = await gen.__anext__()
        assert beat.startswith(b": ping\n\nevent: ping\n"), beat
        _assert_now(_data(beat))
    finally:
        await gen.aclose()
        deploy_notice._notice = None


_harness.run()
