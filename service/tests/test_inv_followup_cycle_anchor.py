import _harness

_harness.bootstrap()

import tempfile
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import update
import accounts
import automation_executor as ax
import llm_client
import send_ops
from automations import send_followup
from db.engine import get_session
from db.models import Account, Fan, FollowupState, Message


class _FakeClient:
    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self._next_id = 9_000_000_000_000

    def send_message(self, chat_id, text, *, media_files=None, **kw) -> dict:
        self._next_id += 1
        self.sent.append((int(chat_id), text))
        return {"id": self._next_id, "text": text, "createdAt": "2026-06-04T12:00:00+00:00"}

    def get_user(self, user_id) -> dict:
        return {"id": int(user_id), "subscribedOn": True}


async def case_followup_noncell_dm_ledger_uses_distinct_cycle_anchors():
    aid, fid = "acc_inv_fu_ledger", 9201
    send_ops.install(f"sqlite:///{tempfile.mkdtemp()}/ops.db")
    accounts.upsert_account(aid, platform="onlyfans", nickname=aid)
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        s.add(Fan(account_id=aid, fan_id=fid, of_display_name="Bob", lifetime_spend_cents=500))
        s.add(Message(account_id=aid, fan_id=fid, message_id=1, direction="out", body="hi",
                      created_at=datetime.utcnow() - timedelta(hours=48)))
        await s.commit()
    assert not send_ops.cells()
    fake = _FakeClient()
    orig_make = ax._make_client
    orig_chat = llm_client.chat
    orig_automated = send_ops.automated
    orig_dm_ledger = send_ops._dm_ledger
    anchors: list[str] = []

    async def _capture(account, kind, target, anchor, *args, **kw):
        anchors.append(str(anchor))
        return await orig_automated(account, kind, target, anchor, *args, **kw)

    async def _fake_chat(**kw):
        return SimpleNamespace(content="hey you, been thinking about you today")

    ax._make_client = lambda account_id: fake
    llm_client.chat = _fake_chat
    send_ops.automated = _capture
    send_ops._dm_ledger = lambda account, kind: True
    try:
        res1 = await ax.run_once(aid, "send_followup", payload={"with_image": False})
        assert res1.get("followups_sent") == 1, res1
        assert len(fake.sent) == 1, fake.sent
        async with get_session() as s:
            st = await s.get(FollowupState, (aid, fid))
            st.phase = "active"
            st.cycle = 2
            st.silence_started_at = datetime.utcnow() - timedelta(hours=48)
            st.messages_sent = "{}"
            st.cooldown_until = None
            await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fid)
                            .values(created_at=datetime.utcnow() - timedelta(hours=48)))
            await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid)
                            .values(automation_paused_until=None))
            await s.commit()
        await ax.release_fan_lease(aid, fid)
        res2 = await ax.run_once(aid, "send_followup", payload={"with_image": False})
        assert res2.get("followups_sent") == 1, res2
    finally:
        ax._make_client = orig_make
        llm_client.chat = orig_chat
        send_ops.automated = orig_automated
        send_ops._dm_ledger = orig_dm_ledger
    assert anchors == ["1:1", "2:1"], anchors
    assert len(fake.sent) == 2, (anchors, fake.sent)


_harness.run()
