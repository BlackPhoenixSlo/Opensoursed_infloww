from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import automation_executor as ax
import llm_client
from db.engine import get_session
from db.models import (
    Account, AutomationRule, Fan, Message, Transaction, VaultItem,
)


_T0 = datetime(2026, 6, 4, 12, 0, 0)



class FakeOF:

    def __init__(self, folders: dict | None = None):
        self.sent: list[tuple[int, str, dict]] = []
        self.folders = folders or {}
        self._next_id = 9_000_000_000_000

    def send_message(self, chat_id, text, **kw) -> dict:
        self._next_id += 1
        self.sent.append((int(chat_id), text, kw))
        return {"id": self._next_id, "text": f"<p>{text}</p>",
                "createdAt": "2026-06-04T12:30:00+00:00"}

    def vault_lists(self, view="main", limit=100) -> dict:
        return {"list": [{"id": f["id"], "name": name}
                         for name, f in self.folders.items()]}

    def vault_media(self, list_id, type="all", limit=100) -> dict:
        for f in self.folders.values():
            if int(f["id"]) == int(list_id):
                return {"list": list(f["media"])}
        return {"list": []}

    def set_fan_custom_name(self, user_id, name) -> dict:
        return {"success": True}

    def set_fan_note(self, user_id, note) -> dict:
        return {"success": True}

    def mark_chat_read(self, chat_id) -> dict:
        return {"success": True}

    def get_user(self, user_id) -> dict:
        return {"id": int(user_id), "subscribedOn": True}


def _use_fake(folders: dict | None = None) -> FakeOF:
    fake = FakeOF(folders)
    ax._make_client = lambda account_id: fake  # type: ignore[attr-defined]
    return fake


def _patch_llm(reply: str = "heyy what are you up to tonight? 😏", caption: str = "") -> None:
    from automations.wcfi_caption import CHAT_PURPOSE

    async def _fake_chat(**kw):
        return SimpleNamespace(content=caption if kw.get("purpose") == CHAT_PURPOSE else reply, call_id=1)
    llm_client.chat = _fake_chat  # type: ignore[attr-defined]



async def _seed_account(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def _enable_welcome(aid: str) -> None:
    async with get_session() as s:
        if not await ax.enabled_rule_id(aid, "welcome_chatter_for_info"):
            s.add(AutomationRule(account_id=aid, name="Welcome", kind="welcome_chatter_for_info",
                                 trigger_json="{}", steps_json="{}"))


async def _seed_fan(aid: str, fan_id: int) -> None:
    async with get_session() as s:
        if await s.get(Fan, (aid, fan_id)) is None:
            s.add(Fan(account_id=aid, fan_id=fan_id))


async def _add_msgs(aid: str, fan_id: int, msgs: list[tuple[str, str]],
                    *, base: int = 0, at: datetime | None = None) -> None:
    start = at or _T0
    async with get_session() as s:
        for i, (direction, body) in enumerate(msgs):
            s.add(Message(
                account_id=aid, fan_id=fan_id, message_id=fan_id * 1000 + base + i,
                direction=direction, body=body,
                created_at=start + timedelta(minutes=i),
            ))


async def _seed_tx(aid: str, fan_id: int, kind: str, *, cents: int = 2000,
                   status: str = "pending") -> None:
    async with get_session() as s:
        s.add(Transaction(account_id=aid, fan_id=fan_id, kind=kind,
                          amount_cents=cents, currency="USD",
                          occurred_at=_T0 - timedelta(hours=1),
                          status=status, source="ledger"))


async def _seed_photos(aid: str, ids: list[int], *, kind: str = "photo") -> None:
    async with get_session() as s:
        for mid in ids:
            if await s.get(VaultItem, (aid, mid)) is None:
                s.add(VaultItem(account_id=aid, media_id=mid, kind=kind,
                                tags="[]", send_count=0,
                                created_at=datetime.utcnow()))


_FOLDER = {"closers": {"id": 77, "media": [
    {"id": 501, "type": "photo"}, {"id": 502, "type": "photo"},
    {"id": 503, "type": "photo"}, {"id": 504, "type": "video"},
]}}
