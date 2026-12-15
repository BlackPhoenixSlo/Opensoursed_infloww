import _harness
_harness.bootstrap()

import asyncio
import json
import itertools
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from contextlib import nullcontext

from sqlalchemy import delete, select

import dm_rate
import vault_free_content as free
import vault_jev_rules
import vault_scripts
from automations import full_ai_ppv, full_ai_sell as sell, full_ai_test, full_ai_turn as turn
from automations.full_ai_config import DEFAULTS
from automations.full_ai_decide import Decision
from db.engine import get_session
from db.models import Account, AiDecision, VaultFolder, VaultFolderItem, VaultItem, VaultSend

A, B = "free-approval-a", "free-approval-b"


async def case_seed():
    fields = {"description": "portrait in a blue jacket", "people_count": 1,
              "partner_visible": False, "clothing_state": "dressed", "acts": ["posing"],
              "penetration": "none", "explicitness": "sfw", "underwear_visible": False,
              "vulva_vis": "covered", "breasts_vis": "covered", "anus_vis": "not_in_frame",
              "over_vulva": "jeans", "over_breasts": "jacket"}
    async with get_session() as s:
        s.add_all([Account(id=A), Account(id=B)])
        await s.flush()
        for m, lane in [(1, "$10"), (2, "$100"), (3, None)]:
            data = {**fields, vault_jev_rules.JEV_KEY: {
                "v": vault_jev_rules.VERSION, "status": "ok", "lane5": lane, "kind": "photo", "state": {},
                "breasts_bare": "n", "crotch_bare": "n", "penetration": "n", "tags": {}}}
            s.add(VaultItem(account_id=A, media_id=m, kind="photo", created_at=datetime.utcnow(),
                            ai_fields_json=json.dumps(data) if lane else None,
                            suggested_price_cents=10000))
        s.add(VaultItem(account_id=B, media_id=900, kind="photo", created_at=datetime.utcnow()))
        impostor = VaultFolder(account_id=A, name=free.NAME, created_by="operator")
        s.add(impostor)
        await s.flush()
        s.add(VaultFolderItem(account_id=A, folder_id=impostor.id, media_id=1))


async def selection(*, apology=False, sent=(), paid_include=()):
    facts = SimpleNamespace(account_id=A, fan_id=7, anchor_key="approval-test", mode="test",
        scene_now=None, tease=None, offer_piece=None, owned=set(), sent=set(sent),
        state={"fan_new_messages": []}, config={**DEFAULTS, "sell_on": True,
        "folders": {"include": list(paid_include), "exclude": []}, "sell_nearest": "off"}, pick=None)
    decision = Decision("make_right" if apology else "sell_now", 2,
                        "complains_now" if apology else "chat_tease", frozenset())
    with patch.object(sell.vault_dupes, "find_duplicates", AsyncMock(return_value={"clusters": []})), \
         patch.object(vault_scripts, "_fingerprints", AsyncMock(return_value={})), \
         patch.object(sell, "shoots_for", AsyncMock(return_value=[])), \
         patch.object(turn, "_tease_price", AsyncMock(return_value=0)), \
         patch.object(turn, "tease_turn", lambda *args: not apology):
        await turn._sell(facts, decision, {})
    return facts.pick


async def case_no_approval_means_no_free_attachment():
    for apology in (False, True):
        got = await selection(apology=apology)
        assert isinstance(got, sell.Refusal), (apology, got)


async def approve(*ids):
    folder = await free.ensure_folder(A)
    async with get_session() as s:
        await s.execute(delete(VaultFolderItem).where(VaultFolderItem.account_id == A,
                                                     VaultFolderItem.folder_id == folder))
        s.add_all(VaultFolderItem(account_id=A, folder_id=folder, media_id=m) for m in ids)
    return folder


async def case_folder_identity_and_scope():
    ids = await asyncio.gather(*(free.ensure_folder(A) for _ in range(4)))
    assert len(set(ids)) == 1
    assert await free.approved_ids(A) == set()
    folder = await approve(2, 900)
    assert await free.approved_ids(A) == {2}
    assert await free.approved_ids(B) == set()
    async with get_session() as s:
        row = await s.get(VaultFolder, folder)
        assert row.created_by == free.CREATED_BY


async def case_agency_can_approve_expensive_or_unanalysed_photos():
    for mid in (2, 3):
        await approve(mid)
        for apology in (False, True):
            got = await selection(apology=apology, paid_include=["of:paid-folder"])
            assert isinstance(got, sell.Pick), got
            assert got.media == (mid,) and got.price_cents == 0, got
            assert not got.previews
        assert isinstance(await selection(apology=True, sent={mid}), sell.Refusal)
    await approve()
    assert isinstance(await selection(), sell.Refusal)
    async with get_session() as s:
        assert (await s.get(VaultItem, (A, 2))).suggested_price_cents == 10000


def case_free_pool_keeps_exclusions_and_duplicate_ownership():
    rows = [{"media_id": 1, "kind": "photo", "refs": {"of:blocked"}, "fields": {}},
            {"media_id": 2, "kind": "photo", "refs": {"of:blocked"}, "fields": {},
             "free_approved": True, "folder_cents": 10000, "folder_final": True}]
    pool = sell.free_pool(rows, [[1, 2]], [], {})
    assert [r["media_id"] for r in pool] == [2], "an unapproved duplicate cannot replace the approved copy"
    assert pool[0]["folder_cents"] is None and not pool[0]["folder_final"]
    assert rows[1]["folder_cents"] == 10000, "free selection cannot edit the saved paid valuation"
    assert isinstance(sell.free_pool(rows, [[1, 2]], [1], {}), sell.Refusal)
    assert isinstance(sell.free_pool(rows, [], [], {"exclude": ["of:blocked"]}), sell.Refusal)


class FakeClient:
    account_id = A
    ids = itertools.count(1234)

    def __init__(self):
        self.calls = []

    def send_message(self, fan, text, **kwargs):
        self.calls.append(kwargs)
        return {"id": next(self.ids), "text": text}


async def send(*, price=0, previews=(), revoke=False, unreadable=False):
    pick = sell.Pick(ref=2, media=(2,), previews=tuple(previews), price_cents=price,
                     list_cents=price, subject="anything", format="photo", lane="free", facts={})
    row = dict(account_id=A, fan_id=7, mode="live", trigger_kind="inbound",
               trigger_key=str(datetime.utcnow()), route="sell_now", heat=2, route_row="sell",
               question_version="test", reply_json={}, jev_json={})
    full_ai_test.send(row, ["Here is the photo"], pick)
    ppv = row["reply_json"]["parts"][-1]["ppv"]
    async with get_session() as s:
        obj = AiDecision(**{**row, "status": "sending", "reply_json": json.dumps(row["reply_json"]),
                            "jev_json": "{}"})
        s.add(obj)
        await s.flush()
        rid = obj.id
    client = FakeClient()
    async def paced(*args, **kwargs):
        if revoke:
            await approve()
    with patch.object(dm_rate, "turn", paced), \
         patch.object(full_ai_ppv, "write_outbound_attribution", AsyncMock()), \
         patch.object(full_ai_ppv, "sent_ppv", AsyncMock(side_effect=AssertionError("no readback"))):
        if unreadable:
            with patch.object(free, "approved_ids", AsyncMock(side_effect=RuntimeError("DB unavailable"))):
                outcome = await full_ai_ppv.send_priced(client, row_id=rid, account_id=A, fan_id=7,
                                                       text="Here is the photo", ppv=ppv, send_purpose="gated",
                                                   min_gap_s=0.0)
        else:
            outcome = await full_ai_ppv.send_priced(client, row_id=rid, account_id=A, fan_id=7,
                                                   text="Here is the photo", ppv=ppv, send_purpose="gated",
                                                   min_gap_s=0.0)
    async with get_session() as s:
        row = await s.get(AiDecision, rid)
    return outcome, client.calls, row


async def case_dispatch_rechecks_after_wait_and_fails_closed():
    for kwargs in ({}, {"revoke": True}, {"unreadable": True}, {"price": 1000, "previews": [3], "revoke": True}):
        await approve(2, 3) if kwargs else await approve()
        outcome, calls, row = await send(**kwargs)
        assert outcome.outcome == full_ai_ppv.CLEAR and outcome.dropped == "free_content_unapproved", outcome
        assert calls == [] and row.offer_item_ref is None and row.offer_message_id is None
    async with get_session() as s:
        assert not (await s.execute(select(VaultSend).where(VaultSend.account_id == A))).first()


async def case_approved_free_and_paid_with_or_without_preview():
    await approve(2, 3)
    outcome, calls, _ = await send()
    assert outcome.outcome == full_ai_ppv.SENT and calls == [{"media_files": [2]}]
    outcome, calls, _ = await send(price=1000, previews=[3])
    assert outcome.outcome == full_ai_ppv.SENT and calls == [{"price": 10, "media_files": [2, 3], "previews": [3]}]
    await approve()
    outcome, calls, _ = await send(price=1000)
    assert outcome.outcome == full_ai_ppv.SENT and calls[0]["price"] == 10


async def case_transport_wait_and_retry_recheck_actual_payload():
    import of_client
    import account_health
    for retry in (False, True):
        await approve(2)
        loop = asyncio.get_running_loop()
        wire_calls = []
        client = of_client.OFClient.__new__(of_client.OFClient)
        client.account_id, client.proxy_label, client.proxy_url = A, None, None
        client.timeout_s = 1
        client._signed_headers = lambda url: {}
        client._ensure_x_hash = lambda **kw: None
        client._signed_slot = nullcontext
        client._proxy_ip = lambda: "test"

        def wire(*args, **kwargs):
            wire_calls.append(kwargs["json"])
            raise ConnectionError("simulated connection refusal; no message created")

        def retrying(fn, **kwargs):
            if retry:
                try:
                    fn()
                except ConnectionError:
                    pass
            asyncio.run_coroutine_threadsafe(approve(), loop).result()
            return fn()

        client.http = SimpleNamespace(request=wire)
        client._proxy_retry = retrying
        with patch.object(account_health, "refuses_writes", return_value=False), free.sending(A):
            try:
                await asyncio.to_thread(client._http_call, "POST", "https://onlyfans.com/api2/v2/chats/7/messages",
                    json_body={"price": 0, "mediaFiles": [2], "previews": []})
            except free.UnapprovedFreeContent:
                pass
            else:
                raise AssertionError("revoked media reached the transport")
        assert len(wire_calls) == int(retry), wire_calls
        assert of_client.OUTBOUND_WRITE_GUARD.get() is None, "guard cannot leak into a manual send"


async def case_send_ops_ledger_marks_unapproved_refused_not_uncertain():
    import send_ops
    assert send_ops.pre_wire(free.UnapprovedFreeContent())
    assert send_ops.surely_unsent(free.UnapprovedFreeContent())
    await approve()
    with patch.object(send_ops, "ledger_on", return_value=True):
        outcome, calls, row = await send()
    assert outcome.outcome == full_ai_ppv.CLEAR and outcome.dropped == "free_content_unapproved", outcome
    assert calls == [] and row.offer_item_ref is None and row.offer_message_id is None


if __name__ == "__main__":
    _harness.run()
