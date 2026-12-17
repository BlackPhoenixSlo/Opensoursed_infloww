#!/usr/bin/env python3
from __future__ import annotations

import _harness

import contextlib  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select  # noqa: E402

import inbound_describe  # noqa: E402
import llm_client  # noqa: E402
from automations import _bubbles, _router_jev as router, full_ai_photo  # noqa: E402
from automations._jev import MEDIA_ONLY  # noqa: E402
from db.engine import get_session, init_db  # noqa: E402
from db.models import Message  # noqa: E402

AID = "acct_refusal_test"
T0 = datetime(2026, 12, 1, 12, 0)
PHOTO_RAW = json.dumps({"media": [{"type": "photo", "files": {"full": {"url": "https://cdn.example/refused.jpg"}}}]})
DESC = "a mirror selfie at the gym, grey tank top"
REFUSAL = "I can't assist with that."


async def _seed(fan_id: int, mid: int, *, body: str = "", media_count: int = 1, raw_json: str | None = PHOTO_RAW,
                mins: int = 0) -> None:
    await init_db()
    async with get_session() as s:
        s.add(Message(account_id=AID, fan_id=fan_id, message_id=mid, direction="in", body=body,
                      media_count=media_count, raw_json=raw_json, created_at=T0 + timedelta(minutes=mins)))


async def _load_msg(fan_id: int, mid: int) -> Message:
    async with get_session() as s:
        return (await s.execute(select(Message).where(
            Message.account_id == AID, Message.fan_id == fan_id, Message.message_id == mid))).scalar_one()


async def _load_turn(fan_id: int) -> list[Message]:
    async with get_session() as s:
        return list((await s.execute(select(Message).where(
            Message.account_id == AID, Message.fan_id == fan_id)
            .order_by(Message.created_at, Message.message_id))).scalars().all())


@contextlib.contextmanager
def _mock_vision(chat_fn, *, download_fn=None):
    llm_calls: list[str] = []
    downloads: list[list[str]] = []
    saved = (llm_client.chat, inbound_describe.key_available, inbound_describe.download_frames,
             inbound_describe.shrink_data_url)

    async def chat(**kw):
        llm_calls.append(kw["model"])
        return await chat_fn(**kw)

    async def key_ok(_aid):
        return True

    async def download(_client, urls):
        downloads.append(list(urls))
        if download_fn is not None:
            return await download_fn(urls)
        return ["data:image/jpeg;base64,AAAA" for _ in urls]

    llm_client.chat = chat  # type: ignore[assignment]
    inbound_describe.key_available = key_ok  # type: ignore[assignment]
    inbound_describe.download_frames = download  # type: ignore[assignment]
    inbound_describe.shrink_data_url = lambda u, e=0: u  # type: ignore[assignment]
    try:
        yield llm_calls, downloads
    finally:
        (llm_client.chat, inbound_describe.key_available, inbound_describe.download_frames,
         inbound_describe.shrink_data_url) = saved


async def case_refusal_persisted_skips_repeat_describe():
    fan_id, mid = 9101, 910101
    await _seed(fan_id, mid)

    async def refuse(**_kw):
        return SimpleNamespace(content=REFUSAL, call_id=1)

    with _mock_vision(refuse) as (llm_calls, downloads):
        results = [await inbound_describe.describe_message(AID, mid, object()) for _ in range(5)]

    assert results == [(None, None)] * 5, results
    assert len(downloads) == 1, f"expected 1 download across 5 sightings, got {len(downloads)}"
    assert len(llm_calls) == len(inbound_describe._MODELS), (
        f"expected {len(inbound_describe._MODELS)} model calls on 1st sighting and 0 on 4 repeats, got {len(llm_calls)}")

    msg = await _load_msg(fan_id, mid)
    assert msg.image_desc == "", repr(msg.image_desc)
    assert _bubbles._history_text("in", "", msg.image_desc) == ""
    router.read_photos([msg], True)
    assert router.line_text(msg) == MEDIA_ONLY, router.line_text(msg)


async def case_full_ai_photo_repeat_turn_skips_refused():
    fan_id, mid = 9102, 910201
    await _seed(fan_id, mid)

    async def refuse(**_kw):
        return SimpleNamespace(content=REFUSAL, call_id=1)

    with _mock_vision(refuse) as (llm_calls, downloads):
        turn1 = await _load_turn(fan_id)
        rec1 = await full_ai_photo.describe_turn(AID, turn1, object())
        await _seed(fan_id, mid + 1, body="did u see it", media_count=0, raw_json=None, mins=1)
        recs = [await full_ai_photo.describe_turn(AID, await _load_turn(fan_id), object()) for _ in range(4)]

    assert rec1["outcome"] == "none", rec1
    assert all(r == {"outcome": "none", "model": None, "ms": None} for r in recs), recs
    assert len(downloads) == 1, downloads
    assert len(llm_calls) == len(inbound_describe._MODELS), llm_calls


async def case_transient_errors_not_persisted():
    fan_id, mid_err, mid_dl, mid_half = 9103, 910301, 910302, 910303
    await _seed(fan_id, mid_err)
    await _seed(fan_id, mid_dl, mins=1)
    await _seed(fan_id, mid_half, mins=2)

    async def boom(**_kw):
        raise llm_client.LLMError("502")

    async def ok(**_kw):
        return SimpleNamespace(content=DESC, call_id=2)

    async def half_err(**kw):
        if kw["model"] == inbound_describe._MODELS[0]:
            return SimpleNamespace(content=REFUSAL, call_id=3)
        raise llm_client.LLMError("503")

    async def empty_dl(_urls):
        return []

    with _mock_vision(boom) as (c1, _):
        assert await inbound_describe.describe_message(AID, mid_err, object()) == (None, None)
    assert (await _load_msg(fan_id, mid_err)).image_desc is None
    assert len(c1) == 1

    with _mock_vision(ok) as (c2, _):
        got = await inbound_describe.describe_message(AID, mid_err, object())
    assert got == (DESC, inbound_describe._MODELS[0]) and len(c2) == 1

    with _mock_vision(ok, download_fn=empty_dl) as (c3, _):
        assert await inbound_describe.describe_message(AID, mid_dl, object()) == (None, None)
    assert (await _load_msg(fan_id, mid_dl)).image_desc is None and c3 == []

    with _mock_vision(half_err) as (c4, _):
        assert await inbound_describe.describe_message(AID, mid_half, object()) == (None, None)
    assert (await _load_msg(fan_id, mid_half)).image_desc is None and len(c4) == 2


async def case_normal_description_unchanged():
    fan_id, mid = 9104, 910401
    await _seed(fan_id, mid)

    async def escalate_ok(**kw):
        if kw["model"] == inbound_describe._MODELS[0]:
            return SimpleNamespace(content=REFUSAL, call_id=4)
        return SimpleNamespace(content=DESC, call_id=5)

    with _mock_vision(escalate_ok) as (llm_calls, downloads):
        first = await inbound_describe.describe_message(AID, mid, object())
        again = await inbound_describe.describe_message(AID, mid, object())

    assert first == (DESC, inbound_describe._MODELS[1]), first
    assert again == (DESC, None), again
    assert len(downloads) == 1 and len(llm_calls) == 2


async def case_empty_replies_from_every_model_are_not_persisted_as_a_refusal():
    fan_id, mid = 9105, 910501
    await _seed(fan_id, mid)

    async def empty(**_kw):
        return SimpleNamespace(content="", call_id=6)

    with _mock_vision(empty) as (llm_calls, _):
        assert await inbound_describe.describe_message(AID, mid, object()) == (None, None)
    assert (await _load_msg(fan_id, mid)).image_desc is None
    assert len(llm_calls) == len(inbound_describe._MODELS), llm_calls


if __name__ == "__main__":
    _harness.run()
