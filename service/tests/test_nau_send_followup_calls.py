#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import automation_executor as ax  # noqa: E402
from automation_executor import run_once  # noqa: E402
import llm_client  # noqa: E402
import relay_cache  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message  # noqa: E402


class _CountingOF:
    def __init__(self, *, vault: bool = True):
        self.user_id = "999"
        self.vault = vault
        self.sent: list[tuple[int, str, list]] = []
        self.vault_lists_calls = 0
        self.vault_media_calls = 0
        self._next_id = 9_100_000_000

    def vault_lists(self, **kw) -> dict:
        self.vault_lists_calls += 1
        if not self.vault:
            return {"list": []}
        return {"list": [{"id": 77, "name": "Bot"}]}

    def vault_media(self, *, list_id=None, **kw) -> dict:
        self.vault_media_calls += 1
        if not self.vault or list_id != 77:
            return {"list": []}
        return {"list": [{"id": 501 + i} for i in range(6)]}

    def send_message(self, chat_id, text, *, media_files=None, **kw) -> dict:
        self._next_id += 1
        self.sent.append((int(chat_id), text, list(media_files or [])))
        return {"id": self._next_id, "text": f"<p>{text}</p>", "createdAt": "2026-06-04T12:00:00+00:00"}


async def _patch_llm() -> None:
    async def _fake_chat(**kw):
        return SimpleNamespace(content="hey babe been thinking of you")

    async def _has_key(*a, **kw):
        return True

    llm_client.chat = _fake_chat  # type: ignore[attr-defined]
    llm_client.llm_key_available = _has_key  # type: ignore[attr-defined]


async def _seed_fans(aid: str, count: int, base_fid: int) -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        for i in range(count):
            fid = base_fid + i
            s.add(Fan(account_id=aid, fan_id=fid, of_display_name=f"Fan{i}",
                      lifetime_spend_cents=500, subscription_status="active"))
            s.add(Message(account_id=aid, fan_id=fid, message_id=base_fid * 10 + i,
                          direction="out", body="hi", created_at=now - timedelta(hours=30)))


async def case_hoists_bot_folder_vault_lookup_across_eligible_fans():
    relay_cache._cache.clear()
    await _patch_llm()
    aid = "nau_fu_hoist"
    await _seed_fans(aid, 10, 71000)
    fake = _CountingOF(vault=True)
    make_calls = 0

    def _make(_a):
        nonlocal make_calls
        make_calls += 1
        return fake

    ax._make_client = _make  # type: ignore[attr-defined]

    res = await run_once(aid, "send_followup", payload={"with_image": True, "limit": 20})
    assert res["followups_sent"] == 10 and res["image_attached"] == 10, res
    assert len(fake.sent) == 10 and all(len(m) == 1 and 501 <= m[0] <= 506 for _, _, m in fake.sent)
    assert fake.vault_lists_calls == 1, f"expected 1 vault_lists call, got {fake.vault_lists_calls}"
    assert fake.vault_media_calls == 1, f"expected 1 vault_media call, got {fake.vault_media_calls}"
    assert make_calls == 10, f"expected per-fan pooled client lookup, got {make_calls}"


async def case_reuses_shared_bot_folder_cache_across_runs():
    relay_cache._cache.clear()
    await _patch_llm()
    aid = "nau_fu_shared"
    await _seed_fans(aid, 3, 72000)
    relay_cache.put("bot_folder_photos", aid, (), [601, 602, 603, 604, 605, 606], ttl_seconds=300.0)
    fake = _CountingOF(vault=True)
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    res = await run_once(aid, "send_followup", payload={"with_image": True, "limit": 10})
    assert res["followups_sent"] == 3 and res["image_attached"] == 3, res
    assert all(len(m) == 1 and 601 <= m[0] <= 606 for _, _, m in fake.sent), fake.sent
    assert fake.vault_lists_calls == 0 and fake.vault_media_calls == 0, (
        fake.vault_lists_calls, fake.vault_media_calls)


async def case_missing_bot_folder_checked_once_per_run():
    relay_cache._cache.clear()
    await _patch_llm()
    aid = "nau_fu_empty"
    await _seed_fans(aid, 5, 73000)
    fake = _CountingOF(vault=False)
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    res = await run_once(aid, "send_followup", payload={"with_image": True, "limit": 10})
    assert res["followups_sent"] == 5 and res["image_attached"] == 0, res
    assert fake.vault_lists_calls == 1, f"expected 1 vault_lists call, got {fake.vault_lists_calls}"
    assert fake.vault_media_calls == 0, fake.vault_media_calls


async def case_reacquires_replaced_client_and_invalidates_bot_folder_on_rejection():
    from of_client import OFAPIError
    import vault_cache

    relay_cache._cache.clear()
    await _patch_llm()
    aid = "nau_fu_rotate_and_reject"
    await _seed_fans(aid, 2, 74000)

    relay_cache.put("bot_folder_photos", aid, (), [801], ttl_seconds=300.0)
    relay_cache.put("vault_folder_photos", aid, (77,), [(801, "https://cdn/801.jpg")], ttl_seconds=300.0)
    await vault_cache.invalidate(aid)
    assert relay_cache.peek_fresh("bot_folder_photos", aid, ()) is None
    assert relay_cache.peek_fresh("vault_folder_photos", aid, (77,)) is None

    relay_cache.put("bot_folder_photos", aid, (), [901], ttl_seconds=300.0)
    c1 = _CountingOF(vault=True)
    c2 = _CountingOF(vault=True)

    orig_send = c1.send_message
    def _reject_901(chat_id, text, *, media_files=None, **kw):
        if media_files and 901 in media_files:
            raise OFAPIError(
                "400 Invalid media file",
                response=SimpleNamespace(status_code=400, json=lambda: {"errors": {"mediaFiles": ["invalid"]}}),
            )
        return orig_send(chat_id, text, media_files=media_files, **kw)
    c1.send_message = _reject_901

    clients = [c1, c2]
    ax._make_client = lambda _a: clients.pop(0) if len(clients) > 1 else clients[0]  # type: ignore[attr-defined]

    res = await run_once(aid, "send_followup", payload={"with_image": True, "limit": 10})
    assert res["followups_sent"] == 2 and res["image_attached"] == 1, res
    assert len(c1.sent) == 1 and c1.sent[0][2] == [], c1.sent
    assert len(c2.sent) == 1 and len(c2.sent[0][2]) == 1 and 501 <= c2.sent[0][2][0] <= 506, c2.sent
    assert c2.vault_lists_calls == 1 and c2.vault_media_calls == 1

    relay_cache._cache.clear()
    aid_fence = "nau_fu_fence_and_transient"
    await _seed_fans(aid_fence, 2, 75000)
    flaky = _CountingOF(vault=True)
    orig_lists = flaky.vault_lists

    def _flaky_lists(**kw):
        flaky.vault_lists_calls += 1
        if flaky.vault_lists_calls == 1:
            raise RuntimeError("transient 502")
        if flaky.vault_lists_calls == 2:
            vault_cache.mark_stale(aid_fence)
        return {"list": [{"id": 77, "name": "Bot"}]}

    flaky.vault_lists = _flaky_lists
    ax._make_client = lambda _a: flaky  # type: ignore[attr-defined]
    res2 = await run_once(aid_fence, "send_followup", payload={"with_image": True, "limit": 10})
    assert res2["followups_sent"] == 2 and res2["image_attached"] == 1, res2
    assert flaky.vault_lists_calls == 3, flaky.vault_lists_calls
    assert relay_cache.peek_fresh("bot_folder_photos", aid_fence, ()) is not None

    from automations.welcome_compose import _bot_folder_media_id
    aid_err = "nau_fu_fallback_nocache"
    relay_cache._cache.clear()

    class _FallbackOF:
        def vault_lists(self, **kw):
            return {"list": [{"id": 1, "name": "bot"}, {"id": 2, "name": "welcome"}]}

        def vault_media(self, *, list_id=None, **kw):
            if list_id == 1:
                raise RuntimeError("transient bot read")
            return {"list": [{"id": 888}]}

    assert _bot_folder_media_id(_FallbackOF(), 10, account_id=aid_err) == 888
    assert relay_cache.peek_fresh("bot_folder_photos", aid_err, ()) is None


if __name__ == "__main__":
    _harness.run(
        case_hoists_bot_folder_vault_lookup_across_eligible_fans,
        case_reuses_shared_bot_folder_cache_across_runs,
        case_missing_bot_folder_checked_once_per_run,
        case_reacquires_replaced_client_and_invalidates_bot_folder_on_rejection,
    )
