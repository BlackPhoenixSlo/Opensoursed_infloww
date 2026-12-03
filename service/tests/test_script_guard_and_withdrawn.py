#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import auth
import messages as messages_api  # noqa: E402
import saved_replies_api  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Employee, MassRun, Message, SavedReply, VaultItem  # noqa: E402

AID = "acct-script-guard"
OTHER = "acct-script-guard-other"
FAN = 6160


async def _seed_account() -> None:
    async with get_session() as s:
        if await s.get(Account, AID) is None:
            s.add(Account(id=AID))


async def case_saved_replies_flag_removed_media():
    await _seed_account()
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(VaultItem(account_id=AID, media_id=101, kind="photo", created_at=now))
        s.add(VaultItem(account_id=AID, media_id=102, kind="video", created_at=now,
                        removed_at=now - timedelta(days=2)))
        s.add(SavedReply(account_id=AID, title="two pics", text="look",
                         media_json=json.dumps([{"id": 101, "type": "photo"},
                                                {"id": 102, "type": "video"},
                                                {"id": 103, "type": "photo"}])))
        s.add(SavedReply(account_id=AID, title="text only", text="hey"))

        if await s.get(Account, OTHER) is None:
            s.add(Account(id=OTHER))
        s.add(VaultItem(account_id=OTHER, media_id=101, kind="photo", created_at=now,
                        removed_at=now))

    async def flagged() -> dict[str, list[int]]:
        resp = await saved_replies_api.admin_saved_replies_list(account_id=AID)
        return {r["title"]: r["removed_media_ids"] for r in json.loads(resp.body)["list"]}

    assert await flagged() == {"two pics": [102], "text only": []}

    async with get_session() as s:
        (await s.get(VaultItem, (AID, 102))).removed_at = None
    assert await flagged() == {"two pics": [], "text only": []}


async def case_attribution_carries_our_unsends():
    await _seed_account()
    async with get_session() as s:
        for mid in (7001, 7002):
            s.add(Message(account_id=AID, fan_id=FAN, message_id=mid, direction="out",
                          body="hi", created_at=datetime.utcnow()))

    assert await messages_api.mark_unsent(AID, 7001, fan_id=FAN) == 1
    resp = await messages_api.list_message_attribution(AID, FAN, since_id=None, limit=200)
    gone, kept = resp["by_msg_id"]["7001"], resp["by_msg_id"]["7002"]
    assert gone["unsent_at"] is not None and gone["unsent_reason"] == "manual:chat", gone
    assert gone["created_at"] is not None, gone
    assert kept["unsent_at"] is None and kept["unsent_reason"] is None, kept


async def case_attribution_names_untagged_blast_copies():
    await _seed_account()
    now = datetime.utcnow()
    async with get_session() as s:
        emp = Employee(display_name="mia", user_id="agency-a", color="#123456")
        s.add(emp)
        await s.flush()
        s.add(MassRun(id=8801, account_id=AID, queue_id=51420277677, automation_kind="online_blast",
                      started_at=now))
        s.add(MassRun(id=8802, account_id=AID, queue_id=51420277678, started_by_employee_id=emp.id,
                      started_at=now))
        rows = [(8001, '{"queueId": 51420277677}', None), (8002, '{"queueId": 51420277678}', None),
                (8003, '{"queueId": 99}', None), (8004, '{"queueId": 51420277677}', emp.id)]
        for mid, raw, by in rows:
            s.add(Message(account_id=AID, fan_id=FAN, message_id=mid, direction="out", body="hey",
                          raw_json=raw, sent_by_employee_id=by, created_at=now))

    async def attribution_as(agency):
        token = auth._request_user.set(auth.AuthedUser(agency, agency, frozenset({AID})))
        try:
            return (await messages_api.list_message_attribution(AID, FAN, since_id=None, limit=200))["by_msg_id"]
        finally:
            auth._request_user.reset(token)

    other = (await attribution_as("agency-b"))["8002"]
    assert other["automation_kind"] == "send_mass_message", other
    assert other["display_name"] is other["employee_id"] is other["color"] is None, other
    got = await attribution_as("agency-a")
    assert got["8001"]["automation_kind"] == "online_blast" and got["8001"]["display_name"] is None, got["8001"]
    assert got["8002"]["automation_kind"] == "send_mass_message" and got["8002"]["display_name"] == "mia", got["8002"]
    assert got["8003"]["automation_kind"] is None and got["8003"]["display_name"] is None, got["8003"]
    assert got["8004"]["automation_kind"] is None and got["8004"]["display_name"] == "mia", got["8004"]


_harness.run()
