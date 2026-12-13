#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from types import SimpleNamespace  # noqa: E402

import automation_executor as ax  # noqa: E402
import llm_client  # noqa: E402
import relay_cache  # noqa: E402
from automation_executor import run_once  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account  # noqa: E402


class _CountingOF:
    def __init__(self, subs: list[dict], *, of_welcome_on: bool = False):
        self.user_id = "999"
        self._subs = subs
        self._of_welcome_on = of_welcome_on
        self.calls: dict[str, int] = {}
        self.sent: list[tuple[int, str, list]] = []
        self._next_id = 9_100_000_000_000

    def _hit(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def notifications(self, *, limit: int = 10, offset: int = 0, type=None, **kw) -> dict:
        self._hit("notifications")
        return {
            "list": [{"user": dict(s)} for s in self._subs[offset:offset + limit]],
            "hasMore": offset + limit < len(self._subs),
        }

    def my_settings(self) -> dict:
        self._hit("my_settings")
        return {"replyOnSubscribe": self._of_welcome_on}

    def message_templates(self) -> dict:
        self._hit("message_templates")
        if not self._of_welcome_on:
            return {"list": []}
        return {"list": [{"template": "reply_on_subscribe", "text": "<p>welcome!</p>", "mediaCount": 0}]}

    def vault_lists(self, **kw) -> dict:
        self._hit("vault_lists")
        return {"list": [{"id": 77, "name": "Bot"}]}

    def vault_media(self, *, list_id=None, **kw) -> dict:
        self._hit("vault_media")
        if list_id != 77:
            return {"list": []}
        return {"list": [{"id": 501}, {"id": 502}, {"id": 503}, {"id": 504}, {"id": 505}, {"id": 506}]}

    def send_message(self, chat_id, text, *, media_files=None, **kw) -> dict:
        self._hit("send_message")
        self._next_id += 1
        self.sent.append((int(chat_id), text, list(media_files or [])))
        return {"id": self._next_id, "text": f"<p>{text}</p>", "createdAt": "2026-12-12T12:00:00+00:00"}


async def _seed_account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


def _patch_llm() -> None:
    async def _fake_chat(**kw):
        return SimpleNamespace(content="heyy so happy you're here")

    llm_client.chat = _fake_chat  # type: ignore[attr-defined]


async def case_idle_ticks_skip_vault_and_of_welcome_reads():
    aid = "nau_sw_idle"
    await _seed_account(aid)
    relay_cache.invalidate_account(aid)
    fake = _CountingOF([], of_welcome_on=True)
    ax._make_client = lambda _: fake  # type: ignore[attr-defined]
    _patch_llm()

    for _ in range(5):
        res = await run_once(aid, "send_welcome",
                             payload={"with_image": True, "after_of_welcome": True, "follow_back": False})
        assert res["welcomes_sent"] == 0, res

    assert fake.calls.get("vault_lists", 0) == 0, fake.calls
    assert fake.calls.get("vault_media", 0) == 0, fake.calls
    assert fake.calls.get("my_settings", 0) == 0, fake.calls
    assert fake.calls.get("message_templates", 0) == 0, fake.calls
    assert fake.calls.get("notifications", 0) == 5, fake.calls


async def case_five_min_scripted_run_skips_idle_vault_and_of_settings():
    aid = "nau_sw_5m"
    await _seed_account(aid)
    relay_cache.invalidate_account(aid)
    sub1 = {"id": 70001, "name": "Sam", "username": "sam70001"}
    fake = _CountingOF([sub1], of_welcome_on=False)
    ax._make_client = lambda _: fake  # type: ignore[attr-defined]
    _patch_llm()

    payload = {"with_image": True, "after_of_welcome": True, "follow_back": False, "human_pace": False}
    r1 = await run_once(aid, "send_welcome", payload=payload)
    assert r1["welcomes_sent"] == 1 and r1["image_attached"] == 1, r1
    assert len(fake.sent) >= 1 and fake.sent[0][0] == 70001 and len(fake.sent[0][2]) == 1, fake.sent

    for _ in range(4):
        r = await run_once(aid, "send_welcome", payload=payload)
        assert r["welcomes_sent"] == 0, r

    read_calls = sum(v for k, v in fake.calls.items() if k != "send_message")
    assert fake.calls.get("my_settings", 0) == 1, fake.calls
    assert fake.calls.get("vault_lists", 0) == 1, fake.calls
    assert fake.calls.get("vault_media", 0) == 1, fake.calls
    assert fake.calls.get("notifications", 0) == 5, fake.calls
    assert read_calls == 8, fake.calls


async def case_after_of_welcome_reads_fresh_on_each_admitted_run():
    aid = "nau_sw_after_of_fresh"
    await _seed_account(aid)
    relay_cache.invalidate_account(aid)
    relay_cache.put("my_settings", aid, (), {"replyOnSubscribe": True}, ttl_seconds=300.0)
    fake = _CountingOF([], of_welcome_on=True)
    ax._make_client = lambda _: fake  # type: ignore[attr-defined]
    _patch_llm()

    payload = {"with_image": True, "after_of_welcome": True, "follow_back": False, "human_pace": False}
    for i, toggle in enumerate((True, False, True)):
        fake._of_welcome_on = toggle
        fake._subs = [{"id": 72000 + i, "name": f"Sub{i}", "username": f"sub{i}"}]
        res = await run_once(aid, "send_welcome", payload=payload)
        assert res["of_welcome_on"] is toggle, (toggle, res)
        assert res["after_of_welcome_fans"] == (1 if toggle else 0), (toggle, res)
        assert res["welcomes_sent"] == (0 if toggle else 1), (toggle, res)

    assert fake.calls.get("my_settings", 0) == 3, fake.calls
    assert fake.calls.get("message_templates", 0) == 2, fake.calls
    assert fake.calls.get("vault_lists", 0) == 1 and fake.calls.get("vault_media", 0) == 1, fake.calls


async def case_notifications_always_read_fresh_even_when_chatter_cache_warm():
    aid = "nau_sw_fresh_notifs"
    await _seed_account(aid)
    relay_cache.invalidate_account(aid)
    sub_new = {"id": 71002, "name": "Fresh", "username": "fresh71002"}
    fake = _CountingOF([sub_new], of_welcome_on=False)
    ax._make_client = lambda _: fake  # type: ignore[attr-defined]
    _patch_llm()

    relay_cache.put(
        "notifications", aid, (50, 0, "subscribed"),
        {"list": [], "hasMore": False}, ttl_seconds=30.0,
    )
    payload = {"with_image": True, "follow_back": False, "human_pace": False}
    r1 = await run_once(aid, "send_welcome", payload=payload)
    assert r1["welcomes_sent"] == 1 and fake.calls.get("notifications", 0) == 1, (r1, fake.calls)


_harness.run(
    case_idle_ticks_skip_vault_and_of_welcome_reads,
    case_five_min_scripted_run_skips_idle_vault_and_of_settings,
    case_after_of_welcome_reads_fresh_on_each_admitted_run,
    case_notifications_always_read_fresh_even_when_chatter_cache_warm,
)