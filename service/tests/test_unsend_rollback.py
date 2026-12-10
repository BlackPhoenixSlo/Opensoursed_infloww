#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import random  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

from _full_ai_fixtures import _msg  # noqa: E402
from _full_ai_live_helpers import load_settled, seed_live  # noqa: E402
import automation_executor as ax  # noqa: E402
import llm_client  # noqa: E402
from automations import _openers, full_ai_look, wcfi_bot, wcfi_unsend  # noqa: E402
from automations.fan_state import fan_state, put_fan_state  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AiDecision, Fan, FanProfile, Message, SkipList, VaultSend  # noqa: E402
from messages_unsent import mark_unsent  # noqa: E402

NOW = datetime.utcnow
_GEN = datetime(2026, 7, 26, 12, 0, 0)


def _ref(locked, kind="offer", over=None):
    return {"ref": f"v:{locked[0]}", "subject": "lingerie", "format": "photo", "lane": "chat", "kind": kind,
            **({"over": over} if over is not None else {})}


async def _offer_row(aid, fan, *, key, price, locked, omid, route_row="sell", ago=20, outcome=None, over=None):
    parts = [{"text": "here u go", "message_id": omid,
              "ppv": {"ref": f"v:{locked[0]}", "price_cents": price, "media": locked, "previews": []}}]
    async with get_session() as s:
        s.add(AiDecision(
            account_id=aid, fan_id=fan, mode="live", trigger_kind="inbound", trigger_key=str(key),
            route="sell_now", heat=1, route_row=route_row, question_version="v", status="sent",
            created_at=NOW() - timedelta(minutes=ago),
            jev_json=json.dumps({"state": {"fan_new_messages": ["show me"]}}),
            reply_json=json.dumps({"parts": parts}), offer_message_id=omid, outcome=outcome,
            outcome_at=NOW() - timedelta(minutes=ago - 1) if outcome else None,
            offer_price_cents=price, offer_list_cents=price or 1000,
            offer_media_json=json.dumps({"locked": locked, "previews": []}),
            offer_item_ref=json.dumps(_ref(locked, over=over))))
        s.add(VaultSend(account_id=aid, fan_id=fan, media_id=locked[0], message_id=omid, price_cents=price,
                        sent_at=NOW() - timedelta(minutes=ago)))
    await _msg(aid, fan, omid, "out", "here u go", NOW() - timedelta(minutes=ago), automation_kind="full_ai_chat",
               price_cents=price, is_paid=outcome == "bought")
    async with get_session() as s:
        return (await s.execute(select(AiDecision.id).where(
            AiDecision.account_id == aid, AiDecision.fan_id == fan, AiDecision.trigger_key == str(key)))).scalar_one()


async def _gate(aid, fan, media):
    look = full_ai_look.Look(aid, fan, (NOW(), 0), None, None,
                             {"text": "x", "ppv": {"media": media, "previews": [], "price_cents": 900}}, 0, 0)
    look.facts["offer_valid"] = await full_ai_look._offer_facts(look)
    return full_ai_look.offer_valid(look)


async def case_full_ai_unsent_offer_leaves_facts():
    aid, fan = "ur_fa_offer", 801
    await seed_live(aid, {"sell_spacing": True})
    await _offer_row(aid, fan, key=8010, price=1800, locked=[711], omid=8011, ago=30)
    await _offer_row(aid, fan, key=8012, price=0, locked=[712], omid=8013, route_row="chat_tease", ago=25)
    await _msg(aid, fan, 8014, "in", "so what now", NOW() - timedelta(minutes=20))
    lv = await load_settled(aid, fan)
    assert lv.offer is not None and lv.offer_piece is not None, lv
    assert {711, 712} <= lv.sent and 712 in lv.owned, (lv.sent, lv.owned)
    assert lv.state["pieces_this_sitting"] == 1, lv.state
    assert await _gate(aid, fan, [712]) == "owned"

    assert await mark_unsent(aid, 8011, fan) == 1 and await mark_unsent(aid, 8013, fan) == 1
    await _msg(aid, fan, 8015, "in", "hello?", NOW() - timedelta(minutes=10))
    lv = await load_settled(aid, fan)
    assert lv.offer is None and lv.offer_piece is None and lv.state["pending_offer"] == "none", lv.state
    assert not ({711, 712} & lv.sent) and 712 not in lv.owned, (lv.sent, lv.owned)
    assert lv.state["pieces_this_sitting"] == 0, lv.state
    assert await _gate(aid, fan, [712]) is None


async def case_full_ai_bought_offer_stays():
    aid, fan = "ur_fa_bought", 802
    await seed_live(aid, {})
    await _offer_row(aid, fan, key=8020, price=1500, locked=[721], omid=8021, outcome="bought")
    await mark_unsent(aid, 8021, fan)
    await _msg(aid, fan, 8022, "in", "thx", NOW() - timedelta(minutes=5))
    lv = await load_settled(aid, fan)
    assert 721 in lv.owned and 721 in lv.sent, (lv.owned, lv.sent)


async def case_full_ai_unsent_haggle_keeps_original_closed():
    aid, fan = "ur_fa_haggle", 808
    await seed_live(aid, {})
    orig = await _offer_row(aid, fan, key=8080, price=2000, locked=[781], omid=8081, ago=30)
    await _offer_row(aid, fan, key=8082, price=1500, locked=[781], omid=8083, ago=20, over=orig)
    await _msg(aid, fan, 8084, "in", "hmm", NOW() - timedelta(minutes=15))
    lv = await load_settled(aid, fan)
    assert lv.offer is not None and lv.offer.price_cents == 1500, lv.offer

    assert await mark_unsent(aid, 8083, fan) == 1
    await _msg(aid, fan, 8085, "in", "hello?", NOW() - timedelta(minutes=5))
    lv = await load_settled(aid, fan)
    assert lv.offer is None and lv.state["pending_offer"] == "none", (lv.offer, lv.state)
    assert 781 in lv.sent, lv.sent


async def case_full_ai_unsent_tease_is_not_pending():
    aid, fan = "ur_fa_tease", 807
    await seed_live(aid, {})
    at = NOW() - timedelta(minutes=10)
    async with get_session() as s:
        s.add(AiDecision(
            account_id=aid, fan_id=fan, mode="live", trigger_kind="inbound", trigger_key="8070", route="tease",
            heat=1, route_row="tease", question_version="v", status="sent", created_at=at,
            jev_json=json.dumps({"state": {"fan_new_messages": ["u got pics?"]}}),
            reply_json=json.dumps({"parts": [{"text": "maybe", "message_id": 8071},
                                             {"text": "if ur good", "message_id": 8072}]}),
            offer_list_cents=1500, offer_media_json=json.dumps({"locked": [771], "previews": [701]}),
            offer_item_ref=json.dumps(_ref([771], kind="tease"))))
    await _msg(aid, fan, 8071, "out", "maybe", at, automation_kind="full_ai_chat")
    await _msg(aid, fan, 8072, "out", "if ur good", at, automation_kind="full_ai_chat")
    await _msg(aid, fan, 8073, "in", "so what now", NOW() - timedelta(minutes=5))
    lv = await load_settled(aid, fan)
    assert lv.tease is not None and lv.state["pending_offer"] == "maybe if ur good", lv.state

    assert await mark_unsent(aid, 8071, fan) == 1 and await mark_unsent(aid, 8072, fan) == 1
    await _msg(aid, fan, 8074, "in", "hello?", NOW() - timedelta(minutes=1))
    lv = await load_settled(aid, fan)
    assert lv.tease is None and lv.state["pending_offer"] == "none", lv.state


def _fake_wcfi(reply: str):
    class _OF:
        def __init__(self):
            self.sent = []

        def send_message(self, chat_id, text, **kw):
            self.sent.append((int(chat_id), text))
            return {"id": 9_100_000_000_000 + len(self.sent), "text": text,
                    "createdAt": "2026-07-26T12:30:00+00:00"}

        def set_fan_custom_name(self, *a, **k): return {"success": True}
        def set_fan_note(self, *a, **k): return {"success": True}
        def mark_chat_read(self, *a, **k): return {"success": True}
        def me(self, *a, **k): return {"id": 1}

    of, prompts = _OF(), []

    async def _chat(**kw):
        prompts.append(kw.get("messages"))
        return SimpleNamespace(content=reply, call_id=1)

    ax._make_client = lambda account_id: of
    llm_client.chat = _chat
    return of, prompts


_KNOWN = dict(his_age="31", home_country="Canada", home_city="Calgary", occupation="welder", real_name="Jack",
              recent_events='["started a new job"]', likes_boobs=True)


async def _seed_wcfi(aid, fid, *, profile=None, **fan_kw):
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add(Fan(account_id=aid, fan_id=fid, **{**_KNOWN, **fan_kw}))
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000, direction="in", body="hey you",
                      created_at=_GEN))
        if profile is not None:
            s.add(FanProfile(account_id=aid, fan_id=fid, message_count_at_gen=0, total_spend_at_gen_cents=0,
                             notes_applied_successfully=False, last_generated_at=_GEN, **profile))


async def _unsend_ours_and_dm(aid, fid):
    async with get_session() as s:
        ours = (await s.execute(select(Message.message_id).where(
            Message.account_id == aid, Message.fan_id == fid, Message.direction == "out"))).scalars().all()
    assert ours, "our bubble never landed as a messages row"
    for mid in ours:
        await mark_unsent(aid, mid, fid)
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fid)
                        .values(automation_paused_until=None))
        s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 1000 + 1, direction="in",
                      body="hey you there", created_at=_GEN + timedelta(hours=1)))


async def case_welcome_unsent_ask_is_asked_again():
    from automation_executor import run_once
    aid, fid = "ur_w_ask", 803
    await _seed_wcfi(aid, fid, hobbies=None)
    keep = random.random
    random.random = lambda: 0.99
    try:
        _fake_wcfi("so what do u do for fun?")
        res = await run_once(aid, "welcome_chatter_for_info", payload={})
        assert res["replies_sent"] == 1, res
        async with get_session() as s:
            f = await s.get(Fan, (aid, fid))
            assert json.loads(f.questions_asked) == ["hobbies"], f.questions_asked
        await _unsend_ours_and_dm(aid, fid)
        _of, prompts = _fake_wcfi("so what do u do for fun?")
        res = await run_once(aid, "welcome_chatter_for_info", payload={})
    finally:
        random.random = keep
    assert res["replies_sent"] == 1 and res["newly_skiplisted"] == 0, res
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert json.loads(f.questions_asked) == ["hobbies"], f.questions_asked
        assert await s.get(SkipList, (aid, fid)) is None


async def case_welcome_unsent_opener_is_reusable():
    from automation_executor import run_once
    aid, fid = "ur_w_opener", 804
    await _seed_wcfi(aid, fid, hobbies="welding", profile={"q1": "hows the welding apprenticeship going?"})
    _fake_wcfi("so hows the welding going")
    res = await run_once(aid, "welcome_chatter_for_info", payload={})
    assert res["replies_sent"] == 1, res
    await _unsend_ours_and_dm(aid, fid)
    _of, prompts = _fake_wcfi("so hows the welding going")
    res = await run_once(aid, "welcome_chatter_for_info", payload={})
    assert res["replies_sent"] == 1 and res["newly_skiplisted"] == 0, res
    system = "\n".join(m["content"] for m in prompts[-1] if m["role"] == "system")
    assert "welding apprenticeship" in system, "the unsent opener was not offered again"
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
        assert fan_state(f, _openers.STATE_KEY).get("used") == ["q1"], fan_state(f, _openers.STATE_KEY)


def case_welcome_heal_rolls_back_normal_arm_delivery():
    f = Fan(account_id="ur_w_bot", fan_id=805, questions_asked=json.dumps(["age", "hobbies"]))
    put_fan_state(f, wcfi_bot.STATE_KEY, {"arm": wcfi_bot.NORMAL, "sent_at": "x", "msg_ids": ["11", "12"]})
    put_fan_state(f, _openers.STATE_KEY, {"gen": "", "used": ["q1", "tease1"], "classes_done": ["q", "tease"]})
    put_fan_state(f, wcfi_unsend.STATE_KEY, {"asked": {"hobbies": ["11", "12"], "age": ["10"]},
                                             "opener": {"tease1": ["11", "12"]}})
    wcfi_unsend.heal(f, {11})
    assert not wcfi_bot.pending(f) and json.loads(f.questions_asked) == ["age", "hobbies"], "partial unsend kept"
    wcfi_unsend.heal(f, {11, 12})
    assert wcfi_bot.pending(f), wcfi_bot.state_of(f)
    assert json.loads(f.questions_asked) == ["age"], f.questions_asked
    st = fan_state(f, _openers.STATE_KEY)
    assert st["used"] == ["q1"] and st["classes_done"] == ["q"], st
    g = Fan(account_id="ur_w_bot", fan_id=806)
    put_fan_state(g, wcfi_bot.STATE_KEY, {"arm": wcfi_bot.BOT, "sent_at": "x", "msg_ids": ["13"]})
    wcfi_unsend.heal(g, {13})
    assert wcfi_bot.state_of(g)["sent_at"] == "x", "the bot joke arm is not rolled back"


def case_welcome_heal_renumbers_the_surviving_ask():
    f = Fan(account_id="ur_w_two", fan_id=809, questions_asked=json.dumps(["age", "hobbies", "hobbies:2"]))
    put_fan_state(f, wcfi_unsend.STATE_KEY, {"asked": {"age": ["5"], "hobbies": ["10"], "hobbies:2": ["20"]},
                                             "opener": {}})
    assert wcfi_unsend.heal(f, {10})
    assert json.loads(f.questions_asked) == ["age", "hobbies"], f.questions_asked
    assert fan_state(f, wcfi_unsend.STATE_KEY)["asked"] == {"age": ["5"], "hobbies": ["20"]}
    assert not wcfi_unsend.heal(f, {10})


async def case_welcome_heal_is_persisted():
    aid, fid = "ur_w_persist", 810
    async with get_session() as s:
        s.add(Account(id=aid))
        f = Fan(account_id=aid, fan_id=fid, questions_asked=json.dumps(["hobbies"]))
        put_fan_state(f, wcfi_unsend.STATE_KEY, {"asked": {"hobbies": ["8101"]}, "opener": {}})
        s.add(f)
        s.add(Message(account_id=aid, fan_id=fid, message_id=8101, direction="out", body="what u do for fun?",
                      created_at=_GEN, is_unsent=True))
    async with get_session() as s:
        f = await s.get(Fan, (aid, fid))
    await wcfi_unsend.heal_fans(aid, {fid: f})
    assert json.loads(f.questions_asked) == [], f.questions_asked
    async with get_session() as s:
        db = await s.get(Fan, (aid, fid))
        assert json.loads(db.questions_asked) == [], db.questions_asked
        assert fan_state(db, wcfi_unsend.STATE_KEY)["asked"] == {}, db.custom_fields


async def case_welcome_record_merges_fresh_state_and_skips_gif():
    from automations import welcome_chatter_for_info as wc
    from automations.wcfi_settings import DEFAULTS
    aid, fid = "ur_w_merge", 811
    async with get_session() as s:
        s.add(Account(id=aid))
        f = Fan(account_id=aid, fan_id=fid, questions_asked=json.dumps(["age"]))
        put_fan_state(f, wcfi_unsend.STATE_KEY, {"asked": {"age": ["5"]}, "opener": {}})
        s.add(f)

    async def _no_refresh(*a, **k):
        return False
    keep, wc._maybe_refresh_profile = wc._maybe_refresh_profile, _no_refresh
    t = SimpleNamespace(cfg=SimpleNamespace(account_id=aid, settings=DEFAULTS), c=SimpleNamespace(fan_id=fid, fan_msg_n=0),
                        f=Fan(account_id=aid, fan_id=fid), profile=None, now=NOW(), sent_ids={101, 102},
                        gif_ids={102}, out=SimpleNamespace(replies_sent=0))
    try:
        await wc._turn_bookkeep(t, [0], ["hobbies"], {"age"}, SimpleNamespace(slot="q1"), planned=["x"])
    finally:
        wc._maybe_refresh_profile = keep
    async with get_session() as s:
        db = await s.get(Fan, (aid, fid))
    assert json.loads(db.questions_asked) == ["age", "hobbies"], db.questions_asked
    assert fan_state(db, wcfi_unsend.STATE_KEY) == {"asked": {"age": ["5"], "hobbies": ["101"]},
                                                    "opener": {"q1": ["101"]}}, db.custom_fields
    assert fan_state(db, _openers.STATE_KEY)["used"] == ["q1"], db.custom_fields


async def case_welcome_normal_delivery_with_gif_rolls_back_on_text_unsend():
    from automations import welcome_chatter_for_info as wc
    from automations.wcfi_settings import DEFAULTS
    aid, fid = "ur_w_gif", 812
    arm = {"arm": wcfi_bot.NORMAL, "at": "x", "anchor": "1"}
    async with get_session() as s:
        s.add(Account(id=aid))
        f = Fan(account_id=aid, fan_id=fid)
        put_fan_state(f, wcfi_bot.STATE_KEY, arm)
        s.add(f)
        for mid, body in ((121, "heyy"), (122, "")):
            s.add(Message(account_id=aid, fan_id=fid, message_id=mid, direction="out", body=body, created_at=_GEN))

    async def _no_refresh(*a, **k):
        return False
    mem = Fan(account_id=aid, fan_id=fid)
    put_fan_state(mem, wcfi_bot.STATE_KEY, arm)
    keep, wc._maybe_refresh_profile = wc._maybe_refresh_profile, _no_refresh
    t = SimpleNamespace(cfg=SimpleNamespace(account_id=aid, settings=DEFAULTS), c=SimpleNamespace(fan_id=fid, fan_msg_n=0),
                        f=mem, profile=None, now=NOW(), sent_ids={121, 122}, gif_ids={122},
                        out=SimpleNamespace(replies_sent=0))
    try:
        await wc._turn_bookkeep(t, [0], [], set(), None, planned=["x"])
    finally:
        wc._maybe_refresh_profile = keep
    async with get_session() as s:
        await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == 121)
                        .values(is_unsent=True))
        f = await s.get(Fan, (aid, fid))
    assert not wcfi_bot.pending(f), wcfi_bot.state_of(f)
    await wcfi_unsend.heal_fans(aid, {fid: f})
    assert wcfi_bot.pending(f), wcfi_bot.state_of(f)
    async with get_session() as s:
        assert wcfi_bot.pending(await s.get(Fan, (aid, fid)))


async def case_welcome_undeliver_clears_only_the_delivery():
    f = Fan(account_id="ur_w_und", fan_id=813)
    put_fan_state(f, wcfi_bot.STATE_KEY, {"arm": wcfi_bot.NORMAL, "sent_at": "x", "msg_ids": ["5"], "done_at": "y",
                                          "photo_verdicts": ["ok"]})
    wcfi_bot.undeliver(f)
    st = wcfi_bot.state_of(f)
    assert (st["sent_at"], st["msg_ids"], st["done_at"], st["photo_verdicts"]) == (None, None, "y", ["ok"]), st


_harness.run()
