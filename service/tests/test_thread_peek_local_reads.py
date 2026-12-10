#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402


import automation_executor as ax  # noqa: E402
import convo_review_fetch as crf  # noqa: E402
import event_transcode_decide as td  # noqa: E402
import platforms  # noqa: E402
import restore_reconcile  # noqa: E402
from automations import _ppv_readback, full_ai_owner_io  # noqa: E402
from db.engine import get_session, read_only_sync_engine  # noqa: E402
from db.models import Account, Message, MessageMedia  # noqa: E402
from local_thread import LocalThread  # noqa: E402

AID = "acc_local_peek"
FAN, FAN_B, FAN_EMPTY, FAN_ORDER, FAN_ECHO, FAN_HUMAN = 81001, 81002, 81003, 81011, 81012, 81013
NO_THREAD = platforms.Platform("nothread", "NoThread", "nothread_session.json", None,
                               frozenset({platforms.Lack.THREAD_PEEK}), "remote_login_nothread")
T0 = datetime.utcnow().replace(microsecond=0) - timedelta(hours=1)
PPV_MEDIA = [{"id": 9001, "type": "photo", "files": {"full": {"url": "https://x/1.jpg"}}},
             {"id": 9002, "type": "photo"}]


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


class _Client:
    def __init__(self, *, thread_reads: bool = False, rows: list | None = None):
        self.thread_reads = thread_reads
        self.rows = rows or []
        self.calls: list[dict] = []

    def get_messages(self, chat_id, **kw) -> dict:
        self.calls.append(kw)
        if not self.thread_reads:
            raise AssertionError("thread read on a platform lacking THREAD_PEEK")
        return {"list": self.rows, "hasMore": False}


@contextlib.contextmanager
def _on(platform: platforms.Platform):
    saved = platforms.for_account
    platforms.for_account = lambda aid: platform
    try:
        yield
    finally:
        platforms.for_account = saved


def _msg(fan: int, mid: int, direction: str, body: str, minute: int, **kw) -> Message:
    return Message(account_id=AID, fan_id=fan, message_id=mid, direction=direction, body=body,
                   created_at=_at(minute), **kw)


async def _seed() -> None:
    async with get_session() as s:
        s.add(Account(id=AID))
        await s.flush()
        s.add_all([
            _msg(FAN, 101, "in", "hi", 1, raw_json=json.dumps({"fromUser": {"id": FAN, "name": "Fan"}})),
            _msg(FAN, 102, "out", "hey babe", 2),
            _msg(FAN, 103, "in", "send pics", 3),
            _msg(FAN, 104, "out", "for you", 4, price_cents=1500, media_count=2, media_ids="[9001, 9002]",
                 raw_json=json.dumps({"id": 104, "media": PPV_MEDIA, "isFree": False})),
            _msg(FAN, 105, "out", "newest line", 5, raw_json=json.dumps({"queueId": 777})),
            _msg(FAN, 106, "out", "unsent", 6, is_unsent=True),
            _msg(FAN, 5_000_000_000_000_001, "out", "placeholder", 7),
            _msg(FAN_B, 201, "out", "old opener", 0, automation_kind="autoreply"),
            _msg(FAN_B, 202, "in", "you there", 2),
            _msg(FAN_B, 203, "in", "hello??", 3),
            _msg(FAN_ORDER, 900, "in", "first", 1),
            _msg(FAN_ORDER, 800, "out", "second", 2),
            _msg(FAN_ORDER, 700, "in", "same second, lower id", 2),
            _msg(FAN_ECHO, 401, "out", "same line", 1),
        ])
        s.add(MessageMedia(account_id=AID, fan_id=FAN, message_id=104, media_id=9001, type="photo",
                           source_url="https://x/1.jpg"))


asyncio.run(_seed())


def _ids(page: dict) -> list[int]:
    return [m["id"] for m in page["list"]]


def case_helper_reads_newest_first_up_to_limit():
    page = LocalThread(AID).get_messages(FAN, limit=2)
    assert list(page) == ["list"] and _ids(page) == [105, 104], page


def case_helper_rows_carry_the_of_shape():
    rows = {m["id"]: m for m in LocalThread(AID).get_messages(FAN, limit=10)["list"]}
    assert sorted(rows) == [101, 102, 103, 104, 105], sorted(rows)
    assert rows[101]["fromUser"] == {"id": FAN} and rows[103]["fromUser"] == {"id": FAN}, rows[101]
    assert rows[102]["fromUser"] == {"id": AID} and rows[105]["fromUser"] == {"id": AID}, rows[102]
    ppv = rows[104]
    assert (ppv["text"], ppv["price"], ppv["mediaCount"], ppv["media"], ppv["isFree"]) == (
        "for you", 15.0, 2, PPV_MEDIA, False), ppv
    assert ppv["createdAt"] == _at(4).strftime("%Y-%m-%dT%H:%M:%S.000Z"), ppv["createdAt"]
    assert rows[105]["queueId"] == 777 and rows[102]["price"] == 0 and rows[102]["media"] == [], rows[105]
    assert ax._parse_iso(rows[102]["createdAt"]) == _at(2)


def case_helper_orders_by_time_then_id_not_id_alone():
    t = LocalThread(AID)
    assert _ids(t.get_messages(FAN_ORDER, limit=5)) == [800, 700, 900]
    assert _ids(t.get_messages(FAN_ORDER, limit=1)) == [800]


def case_helper_media_falls_back_to_the_column_and_empty_thread_is_empty():
    async def _add():
        async with get_session() as s:
            s.add(_msg(FAN_EMPTY + 1, 301, "out", "no raw", 1, media_count=1, media_ids="[42]"))
    asyncio.run(_add())
    got = LocalThread(AID).get_messages(FAN_EMPTY + 1, limit=5)["list"]
    assert [(m["id"], m["media"]) for m in got] == [(301, [{"id": 42}])], got
    assert LocalThread(AID).get_messages(FAN_EMPTY, limit=5) == {"list": []}


def case_read_only_engine_hides_bound_values():
    assert read_only_sync_engine().hide_parameters is True


async def case_full_ai_owner_io_reads_the_local_thread():
    client = _Client()
    with _on(NO_THREAD):
        human, at, his, _gone = await full_ai_owner_io._human(AID, FAN_B, _at(1), client, True)
    assert client.calls == [], client.calls
    assert (human, at) == (None, None) and his is not None and his["id"] == 203, (human, at, his)


async def case_full_ai_owner_io_sees_a_pump_stored_creator_echo_as_human():
    anchor = _at(10)
    echo = {"id": "411", "text": "typed in the app", "createdAt": (anchor + timedelta(minutes=1)).isoformat() + ".250+00:00",
            "media": [], "mediaCount": 0, "chatUserId": FAN_HUMAN, "toUser": {"id": str(FAN_HUMAN)}}
    row = td.echo_row(AID, echo, td.Echo(411, FAN_HUMAN), datetime.utcnow())
    async with get_session() as s:
        s.add(Message(**row))
    client = _Client()
    with _on(NO_THREAD):
        got = await full_ai_owner_io._human(AID, FAN_HUMAN, anchor, client, True)
    assert client.calls == [] and got == ("human", None, None, frozenset()), (client.calls, got)


async def case_ppv_readback_finds_the_ppv_locally():
    client = _Client()
    since = _at(4) - timedelta(seconds=1)
    with _on(NO_THREAD):
        plain = await _ppv_readback.sent_ppv(client, FAN, since, 1500, account_id=AID)
        media = await _ppv_readback.sent_ppv(client, FAN, since, 1500, media=[9001, 9002], account_id=AID)
    assert client.calls == [], client.calls
    assert [m.get("id") for m in (plain, media)] == [104, 104], (plain, media)


def _review(platform: platforms.Platform) -> tuple[_Client, list, dict]:
    client, hunts, stills = _Client(), [], []

    def hunt(*a, **kw):
        hunts.append(a[1])
        return {}

    def still(_client, obj, *_a):
        stills.append(obj["id"])
        return b"jpg"

    saved = crf.DB_PATH, crf.fetch_thread_media, crf.fetch_still, ax._make_client
    crf.DB_PATH, crf.fetch_thread_media, crf.fetch_still = str(_harness.DB_PATH), hunt, still
    ax._make_client = lambda aid: client
    out = Path(tempfile.mkdtemp(prefix="crf_peek_")) / "out.json"
    try:
        with _on(platform):
            assert crf.run(crf.parse_args(["--out", str(out), "--selling", "0", "--long", "50", "--breaks", "0",
                                           "--min-msgs", "1", "--delay", "0"])) == 0
    finally:
        crf.DB_PATH, crf.fetch_thread_media, crf.fetch_still, ax._make_client = saved
    return client, hunts, json.loads(out.read_text())


def case_convo_review_fetch_skips_the_thread_hunt_and_uses_stored_media():
    client, hunts, got = _review(NO_THREAD)
    assert client.calls == [] and hunts == [], (client.calls, hunts)
    assert f"{AID}:9001" in got["media"], sorted(got["media"])


def case_restore_reconcile_onlyfans_only_guard_is_the_contract_exception():
    def no_client(aid):
        raise AssertionError("restore peek built a client off OnlyFans")

    saved = restore_reconcile._path, ax._make_client
    restore_reconcile._path, ax._make_client = "/nonexistent/cell.db", no_client
    try:
        with _on(NO_THREAD):
            assert restore_reconcile.before_send(NO_THREAD.key, AID, "autoreply", str(FAN)) is None
    finally:
        restore_reconcile._path, ax._make_client = saved


async def case_onlyfans_callers_still_peek_the_client():
    client = _Client(thread_reads=True)
    with _on(platforms.ONLYFANS):
        await full_ai_owner_io._human(AID, FAN_B, _at(1), client, True)
        await _ppv_readback.sent_ppv(client, FAN, _at(0), 1500, account_id=AID)
    assert len(client.calls) == 2 and all(c.get("peek") is True for c in client.calls), client.calls
    _, hunts, _ = await asyncio.to_thread(_review, platforms.ONLYFANS)
    assert FAN in hunts, hunts


_harness.run()
