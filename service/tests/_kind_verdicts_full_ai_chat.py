from __future__ import annotations

import asyncio
import contextlib
import json
import os
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import select

import _harness
import fanvue_backend
import of_ws
import read_flip
import send_ops
import vault_free_content
from _kind_verdict_seeds import FAN, _jev_answers, _seed_live_turn
from automations import full_ai_live, full_ai_test, full_ai_turn
from automations.full_ai_config import DEFAULTS
from automations.full_ai_sell import Pick
from db.engine import get_session
from db.models import AccountAiConfig, AiDecision, Chat, VaultFolderItem, VaultItem

VERDICTS = {
    "fansly": {"full_ai_chat": {"shadow": "same", "live": "same",
                                "ppv": "gated:platform_lacks:tagged_users",
                                "preview_ppv": "gated:platform_lacks:message_price"}},
    "onlyfans": {"full_ai_chat": {"shadow": "same", "live": "same", "ppv": "same",
                                  "preview_ppv": "same"}},
    "fanvue": {
        "full_ai_chat": {
            "shadow": "same", "live": "same", "ppv": "same",
            "preview_ppv": "same",
        },
    },
    "privacy": {"full_ai_chat": {"shadow": "same", "live": "same", "ppv": "gated:platform_lacks:price",
                                 "preview_ppv": "gated:platform_lacks:price"}},
}

PAYLOADS = {"full_ai_chat": {"shadow": {}, "live": {}, "ppv": {}, "preview_ppv": {}}}

_OF_LIVE = ("mark_chat_read", "send_message×2", "table:ai_decisions", "table:chats", "table:fans", "table:messages")
_OF_PPV = (*_OF_LIVE, "table:vault_sends")

_FANSLY_LIVE = ("POST /message/ack", "POST /message×2", "table:ai_decisions", "table:chats", "table:fans",
                "table:messages")

_FANVUE_TEXT = ("POST /v1/chats/{uuid}/message×2", "table:ai_decisions", "table:chats", "table:fans",
                "table:messages")
_FANVUE_UNOFFERED = ("POST /v1/chats/{uuid}/message", *_FANVUE_TEXT[1:])

SAME_EFFECTS = {
    "fansly": {"full_ai_chat": {"shadow": ("table:ai_decisions",), "live": _FANSLY_LIVE}},
    "onlyfans": {"full_ai_chat": {"shadow": ("table:ai_decisions",), "live": _OF_LIVE,
                                  "ppv": _OF_PPV, "preview_ppv": _OF_PPV}},
    "fanvue": {"full_ai_chat": {"shadow": ("table:ai_decisions",), "live": _FANVUE_TEXT,
                                "ppv": _FANVUE_UNOFFERED, "preview_ppv": _FANVUE_UNOFFERED}},
    "privacy": {"full_ai_chat": {"shadow": ("table:ai_decisions",),
                                 "live": ("socket message×2", "table:ai_decisions", "table:chats",
                                          "table:fans", "table:messages", "table:send_ops")}},
}

DECLARED_WRITES = {platform: {"full_ai_chat": {
    branch: {"table:ai_decisions": "Records the refused inbound anchor for catch-up deduplication"}
    for branch in ("ppv", "preview_ppv")
}} for platform in ("fansly", "privacy")}

TYPED = {"typing_sign": True, "typing_notification": True, "typo_pct": 100}
_PICKS = {"ppv": Pick(ref=711, media=(711, 712), previews=(701,), price_cents=1500, list_cents=1500,
                      subject="any", format="photo", lane="paid", facts={}),
          "preview_ppv": Pick(ref=711, media=(711,), previews=(711,), price_cents=1500, list_cents=1500,
                              subject="any", format="photo", lane="paid", facts={})}


async def _typed_live_turn(aid: str, platform: str) -> dict:
    async with get_session() as s:
        s.add(AccountAiConfig(account_id=aid, full_ai_config_json=json.dumps({"checkpoint": {**DEFAULTS, **TYPED}})))
    return await _seed_live_turn(aid, platform)


def _offered(branch: str, **env: str):
    @contextlib.contextmanager
    def world(aid):
        real = full_ai_test.send

        def send(row, parts, pick=None, **kw):
            return real(row, parts, pick or _PICKS[branch], **kw)
        with _jev_answers(aid), patch.object(full_ai_test, "send", send), patch.dict(os.environ, env):
            yield
    return world


def _offered_turn(branch: str):
    async def seed(aid: str, platform: str) -> dict:
        folder = await vault_free_content.ensure_folder(aid)
        async with get_session() as s:
            for mid in _PICKS[branch].previews:
                s.add(VaultItem(account_id=aid, media_id=mid, kind="photo", created_at=datetime.utcnow()))
                s.add(VaultFolderItem(account_id=aid, folder_id=folder, media_id=mid))
        return await _typed_live_turn(aid, platform)
    return seed


SEEDS = {("full_ai_chat", "ppv"): _offered_turn("ppv"),
         ("full_ai_chat", "preview_ppv"): _offered_turn("preview_ppv")}

WORLDS = {("full_ai_chat", "ppv"): _offered("ppv"),
          ("full_ai_chat", "preview_ppv"): _offered("preview_ppv", OF_COTAG_ENABLED="0")}


def _fanvue_full_ai(fake, seen: list, inner=None):
    def spy(name: str, real):
        async def wrapped(*a, **k):
            seen.append((name, len(fake.calls)))
            return await real(*a, **k)

        def plain(*a, **k):
            seen.append((name, len(fake.calls)))
            return real(*a, **k)
        return wrapped if asyncio.iscoroutinefunction(real) else plain

    async def wpm(_aid):
        return 6000.0

    async def shown(_aid):
        return True

    @contextlib.contextmanager
    def world(aid):
        (fan,) = fake.creators[aid].fans
        fake.add_message(aid, fan, str(uuid.uuid4()), datetime.utcnow() - timedelta(minutes=5), from_creator=False,
                         text="hey whats up")
        pump = fanvue_backend.ws(fake.client(aid))
        of_ws.register_pump(aid, pump)
        try:
            with patch.object(full_ai_turn, "finalize_draft", spy("finalize_draft", full_ai_turn.finalize_draft)), \
                    patch.object(full_ai_turn._reply_shape, "shape_parts",
                                 spy("shape_parts", full_ai_turn._reply_shape.shape_parts)), \
                    patch.object(full_ai_turn, "apply_typo_throttle",
                                 spy("apply_typo_throttle", full_ai_turn.apply_typo_throttle)), \
                    patch.object(full_ai_live, "hold_with_typing",
                                 spy("hold_with_typing", full_ai_live.hold_with_typing)), \
                    patch.object(read_flip, "write", spy("read_flip.write", read_flip.write)), \
                    patch.object(read_flip, "after_reply", spy("read_flip.after_reply", read_flip.after_reply)), \
                    patch.object(full_ai_live, "load_typing_wpm", wpm), \
                    patch.object(full_ai_live, "load_typing_indicator", shown), \
                    patch.object(send_ops, "_path", None), \
                    (inner or _jev_answers)(aid):
                send_ops.install(f"sqlite:///{_harness.DB_PATH}")
                yield
        finally:
            of_ws.unregister_pump(aid, pump)
    return world


async def _unread_fanvue_turn(aid: str) -> dict:
    extra = await _typed_live_turn(aid, "fanvue")
    async with get_session() as s:
        s.add(Chat(account_id=aid, fan_id=int(FAN), unread_count=1))
    return extra


async def _fan_state(aid: str) -> tuple:
    async with get_session() as s:
        chat = await s.get(Chat, (aid, int(FAN)))
        rows = (await s.execute(select(AiDecision).where(AiDecision.account_id == aid))).scalars().all()
    return chat.unread_count, rows
