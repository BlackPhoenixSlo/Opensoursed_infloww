#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import select, update  # noqa: E402

import dm_rate  # noqa: E402
import send_ops  # noqa: E402
from automation_executor import run_once  # noqa: E402
from automations import pic_rating, wcfi_bundle, wcfi_offers as wo, wcfi_sell as sell  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations.fan_state import fan_state, put_fan_state  # noqa: E402
from automations.wcfi_settings import DEFAULTS, Settings, validate  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message, ScheduledJob, SkipList  # noqa: E402
from automations import wcfi_caption  # noqa: E402
from _gc_fixtures import _add_msgs, _enable_welcome, _patch_llm, _seed_account, _seed_fan, _use_fake  # noqa: E402

patch.object(wcfi_caption, "facts_head", lambda f, fan_id: None).start()

STANDARD = {"closing_ppv_text": "standard gift", "closing_ppv_media_ids": [501, 502],
            "closing_ppv_price_cents": 1000}
LATER = datetime(2030, 1, 1)


async def _seed_done(aid: str, fan_id: int) -> None:
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
    await _seed_account(aid)
    await _enable_welcome(aid)
    await _seed_fan(aid, fan_id)
    await _add_msgs(aid, fan_id, [("in", "i really love feet")])
    async with get_session() as s:
        f = await s.get(Fan, (aid, fan_id))
        for k, v in {"real_name": "Jack", "his_age": "31", "home_city": "Austin", "home_country": "USA",
                     "hobbies": "hiking", "occupation": "engineer", "likes_boobs": True,
                     "recent_events": '["a trip"]', "fetishes": "feet"}.items():
            setattr(f, k, v)
        f.questions_asked = json.dumps(
            ["name", "age", "location", "country_from_city", "city", "job", "hobbies", "boobs_ass", "recent_events"])


async def _close(aid: str, payload: dict, *, on_turn=None, status: str | None = "ok"):
    fake = _use_fake()
    _patch_llm()
    real_turn = dm_rate.turn

    async def turn(account_id, *a, **kw):
        if on_turn is not None:
            await on_turn(fake)
        return await real_turn(account_id, *a, **kw)
    with patch.object(dm_rate, "turn", turn):
        res = await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, **payload,
                                                                    "tuning": {"old_fan_warmup": 0, **payload.get("tuning", {})}})
    assert status is None or res["status"] == status, res
    return res, fake


async def _record(aid: str, fan_id: int) -> dict:
    async with get_session() as s:
        return fan_state(await s.get(Fan, (aid, fan_id)), wo.STATE_KEY)


async def _skipped(aid: str, fan_id: int) -> str | None:
    async with get_session() as s:
        row = await s.get(SkipList, (aid, fan_id))
    return None if row is None else row.reason


async def _jobs(aid: str) -> list[dict]:
    async with get_session() as s:
        return [json.loads(j) for j in (await s.execute(select(ScheduledJob.payload_json).where(
            ScheduledJob.account_id == aid, ScheduledJob.kind == wc._PURPOSE))).scalars()]


def _plan(fan_id: int, **tuning):
    t = type("T", (), {})()
    t.cfg = type("C", (), {"settings": Settings.from_steps({"tuning": tuning})})()
    t.c = type("Cand", (), {"fan_id": fan_id})()
    return sell.plan(t, object())


def case_settings_default_on_and_validate():
    assert (DEFAULTS.sell_on, DEFAULTS.personal_caption_on) == (True, True)
    assert (DEFAULTS.sell_min, DEFAULTS.sell_max, DEFAULTS.sell_pct) == (2, 7, 100)
    j = DEFAULTS.to_json()
    assert (j["sell_on"], j["personal_caption_on"], j["sell_min"], j["sell_max"], j["sell_pct"]) == (
        True, True, 2, 7, 100), j
    assert Settings.from_steps({"tuning": j}) == DEFAULTS and validate(j) == {}
    assert validate({"sell_min": 5, "sell_max": 3}) == {"sell_min": "must not be above sell_max"}
    assert validate({"sell_min": 8}) == {"sell_min": "must not be above sell_max"}
    assert set(validate({"sell_min": 0, "sell_max": 99, "sell_pct": 101, "sell_on": "yes",
                         "personal_caption_on": 1})) == {
        "sell_min", "sell_max", "sell_pct", "sell_on", "personal_caption_on"}
    s = Settings.from_steps({"tuning": {"sell_min": 0, "sell_max": 99, "sell_pct": 300}})
    assert (s.sell_min, s.sell_max, s.sell_pct) == (1, len(sell.LINES), 100), s
    s = Settings.from_steps({"tuning": {"sell_min": 6, "sell_max": 3}})
    assert s.sell_min <= s.sell_max == 3, s


def case_arm_and_count_seeded_per_fan():
    fans = range(1, 401)
    assert all(_plan(f).arm == sell.SELL for f in fans)
    assert all(_plan(f, sell_pct=0).arm == sell.CONTROL and not _plan(f, sell_pct=0).lines for f in fans)
    assert all(_plan(f, sell_on=False).arm == sell.OFF and not _plan(f, sell_on=False).lines for f in fans)
    half = [_plan(f, sell_pct=50).arm for f in fans]
    assert half == [_plan(f, sell_pct=50).arm for f in fans]
    assert 140 < half.count(sell.SELL) < 260, half.count(sell.SELL)
    assert all(_plan(f, sell_pct=80).arm == sell.SELL for f, a in zip(fans, half) if a == sell.SELL)
    assert all(sell.arm_for(f, 50) == a for f, a in zip(fans, half))
    from automations import wcfi_bot
    assert [sell.arm_for(f, 50) == sell.SELL for f in fans] != [wcfi_bot.arm_for(f, 50) == wcfi_bot.BOT for f in fans]
    ns = [len(_plan(f).lines) for f in fans]
    assert min(ns) == 2 and max(ns) == 7 and ns == [len(_plan(f).lines) for f in fans], (min(ns), max(ns))
    assert all(2 <= len(_plan(f, sell_min=2, sell_max=3).lines) <= 3 for f in fans)
    for f in fans:
        lines = _plan(f).lines
        assert len(set(lines)) == len(lines) and set(lines) <= set(sell.LINES), lines


def case_close_record_and_tally_carry_the_sell_arm():
    rec = wo.close_record(offer=None, price_cents=1000, msg_id=7, at=datetime(2026, 1, 1),
                          sell_arm="sell", sell_n=4, close_reason="info", close_msg_n=10)
    assert (rec["sell_arm"], rec["sell_n"], rec["sell_sent"], rec["sell_stop"]) == ("sell", 4, 0, None), rec
    got = wo.record(1, {**rec, "sell_sent": 2, "sell_stop": "paid"})
    assert (got["sell_arm"], got["sell_n"], got["sell_sent"], got["sell_stop"]) == ("sell", 4, 2, "paid"), got
    ctl = wo.close_record(offer=None, price_cents=1000, msg_id=8, at=datetime(2026, 1, 1), sell_arm="control",
                          close_reason="info", close_msg_n=10)
    assert (ctl["sell_n"], ctl["sell_sent"], ctl["sell_stop"]) == (0, 0, None), ctl
    old = {k: v for k, v in rec.items() if k not in ("sell_arm", "sell_n", "sell_sent", "sell_stop")}
    got = wo.record(2, old)
    assert (got["sell_arm"], got["sell_n"], got["sell_sent"], got["sell_stop"]) == ("off", 0, 0, None), got
    assert wo.record(3, {**rec, "sell_arm": "bogus"})["sell_arm"] == "off"
    recs = [wo.record(1, {**rec, "msg_id": 1}), wo.record(2, {**rec, "msg_id": 2, "sell_arm": "control"}),
            wo.record(3, {**old, "msg_id": 3})]
    got = {g["key"]: (g["sent"], g["bought"]) for g in wo.tally(recs, {(1, 1)})["sell_arms"]}
    assert got == {"sell": (1, 1), "control": (1, 0), "off": (1, 0)}, got
    assert wo.tally([], set())["sell_arms"] == []


def case_template_lines_are_in_the_prompt_docs():
    docs = (Path(__file__).resolve().parents[2] / "docs" / "prompts" / "new" / "current-repo.md").read_text()
    assert all(line in docs for line in sell.LINES), [ln for ln in sell.LINES if ln not in docs]
    post = (Path(__file__).resolve().parents[2] / "docs" / "prompts" / "post-processing.md").read_text()
    assert "wcfi_sell" in post


async def case_standard_close_sends_the_sell_bubbles_through_the_chain():
    aid, fan = "acc_sell1", 9101
    await _seed_done(aid, fan)
    res, fake = await _close(aid, {})
    ppv, *bubbles = fake.sent
    assert ppv[2]["price"] == 10.0 and ppv[1] == "standard gift", fake.sent
    rec = await _record(aid, fan)
    assert rec["sell_arm"] == "sell" and 2 <= rec["sell_n"] <= 7, rec
    assert len(bubbles) == rec["sell_n"] == rec["sell_sent"] and rec["sell_stop"] is None, (bubbles, rec)
    assert rec["sell_started_at"], rec
    assert all(not kw for _, _, kw in bubbles) and all(text for _, text, _ in bubbles), bubbles
    assert res["closing_ppvs_sent"] == 1, res
    assert await _skipped(aid, fan) == "info"
    async with get_session() as s:
        kinds = (await s.execute(select(Message.automation_kind).where(
            Message.account_id == aid, Message.fan_id == fan, Message.direction == "out"))).scalars().all()
    assert len(kinds) == 1 + len(bubbles) and set(kinds) == {wc._PURPOSE}, kinds


async def case_bundle_close_gets_the_bubbles_too():
    aid, fan = "acc_sell2", 9102
    await _seed_done(aid, fan)
    bundle = wc._ClosingPPV("a lil something\n\n3 pics + 1 vid", [701, 702, 703, 704], 9500, "feet", "test",
                            (3, 1))

    async def closing_for(_t):
        return bundle

    async def eligible(*_a, **_k):
        return True
    with patch.object(wc, "_closing_for", closing_for), patch.object(wcfi_bundle, "still_eligible", eligible):
        _, fake = await _close(aid, {"closing_offers": [{"label": "feet", "ref": "vf:7"}]})
    rec = await _record(aid, fan)
    assert rec["arm"] == "bundle" and rec["sell_arm"] == "sell", rec
    assert len(fake.sent) == 1 + rec["sell_n"] and fake.sent[0][2]["price"] == 95.0, fake.sent


async def case_cutoff_close_gets_the_bubbles_too():
    aid, fan = "acc_sell3", 9103
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])
    _, fake = await _close(aid, {})
    rec = await _record(aid, fan)
    assert len(fake.sent) == 1 + rec["sell_n"] == 1 + rec["sell_sent"], (fake.sent, rec)
    assert await _skipped(aid, fan) == "too_long"


async def case_control_and_off_arms_send_no_bubbles():
    for aid, fan, tuning, arm in (("acc_sell4", 9104, {"sell_pct": 0}, "control"),
                                  ("acc_sell5", 9105, {"sell_on": False}, "off")):
        await _seed_done(aid, fan)
        _, fake = await _close(aid, {"tuning": tuning})
        rec = await _record(aid, fan)
        assert len(fake.sent) == 1 and rec["sell_arm"] == arm and rec["sell_n"] == 0, (fake.sent, rec)
        assert (rec["sell_sent"], rec["sell_stop"]) == (0, None), rec
        assert "sell_started_at" not in rec, rec


async def case_no_bubbles_without_a_fresh_send():
    aid, fan = "acc_sell6", 9106
    await _seed_done(aid, fan)
    _, fake = await _close(aid, {"dry_run": True})
    assert fake.sent == [], fake.sent
    aid, fan = "acc_sell7", 9107
    await _seed_done(aid, fan)

    async def owners(_aid, _media, _price, fans):
        return set(fans)
    with patch.object(wc.extras, "owners", owners):
        _, fake = await _close(aid, {})
    assert fake.sent == [], fake.sent


async def case_flagged_fan_gets_no_bubbles():
    aid, fan = "acc_sell8", 9108
    await _seed_done(aid, fan)
    real = wc._after_close

    async def after_close(t, reason):
        t.f.tags = json.dumps([pic_rating.FLAG_TAG])
        put_fan_state(t.f, pic_rating.STATE_KEY, {"done_reason": pic_rating.FLAGGED_MINOR})
        return await real(t, reason)
    with patch.object(wc, "_after_close", after_close):
        _, fake = await _close(aid, {})
    assert len(fake.sent) == 1, fake.sent
    assert "sell_started_at" not in await _record(aid, fan)


async def case_fan_reply_mid_sell_stops_and_requeues():
    aid, fan = "acc_sell9", 9109
    await _seed_done(aid, fan)

    async def on_turn(fake):
        if len(fake.sent) == 2:
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 1000 + 50, direction="in",
                              body="wait what is it", created_at=LATER))
    res, fake = await _close(aid, {}, on_turn=on_turn)
    rec = await _record(aid, fan)
    assert len(fake.sent) == 2 and rec["sell_sent"] == 1 and rec["sell_stop"] == "double_text", (fake.sent, rec)
    jobs = await _jobs(aid)
    assert [j["only_fan_ids"] for j in jobs] == [[fan]], jobs
    assert await _skipped(aid, fan) == "info"
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fan)
                        .values(automation_paused_until=None))
    res2, again = await _close(aid, {"only_fan_ids": [fan]})
    assert again.sent == [], again.sent
    assert await _skipped(aid, fan) == "info", (res2, await _record(aid, fan))


async def case_fan_reply_mid_sell_at_the_cutoff_keeps_the_skip():
    aid, fan = "acc_sell15", 9115
    send_ops.install(f"sqlite:///{_harness.DB_PATH}")
    await _seed_account(aid)
    await _seed_fan(aid, fan)
    await _add_msgs(aid, fan, [("in", f"feet pics? {i}") for i in range(10)])

    async def on_turn(fake):
        if len(fake.sent) == 2:
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 1000 + 50, direction="in",
                              body="wait what", created_at=LATER))
    _, fake = await _close(aid, {}, on_turn=on_turn)
    rec = await _record(aid, fan)
    assert len(fake.sent) == 2 and rec["sell_sent"] == 1 and rec["sell_stop"] == "double_text", (fake.sent, rec)
    assert await _skipped(aid, fan) == "too_long"
    assert [j["only_fan_ids"] for j in await _jobs(aid)] == [[fan]]


async def case_refusal_mid_sell_records_the_reason_and_keeps_bookkeeping():
    aid, fan = "acc_sell16", 9116
    await _seed_done(aid, fan)
    real = send_ops.automated_sync

    def refuse(account_id, kind, fan_id, anchor, fn, *a, part=0, **kw):
        if str(anchor).startswith("sell:") and part == 1:
            raise send_ops.SendRefused(409, "fan_held")
        return real(account_id, kind, fan_id, anchor, fn, *a, part=part, **kw)
    with patch.object(send_ops, "automated_sync", refuse):
        res, fake = await _close(aid, {"tuning": {"sell_min": 4, "sell_max": 4}})
    rec = await _record(aid, fan)
    assert len(fake.sent) == 2 and rec["sell_sent"] == 1 and rec["sell_stop"] == "fan_held", (fake.sent, rec)
    assert await _skipped(aid, fan) == "info"
    assert res["closing_ppvs_sent"] == 1 and res["replies_sent"] == 1, res


async def case_kill_mid_sell_never_resends_after_restart():
    from _send_kill import Killed, let_time_pass, restart
    aid, fan = "acc_sell17", 9117
    await _seed_done(aid, fan)
    fake = _use_fake()
    _patch_llm()
    real = type(fake).send_message

    def send(self, chat_id, text, **kw):
        if len(self.sent) == 2:
            raise Killed()
        return real(self, chat_id, text, **kw)
    with patch.object(type(fake), "send_message", send):
        try:
            await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "tuning": {"sell_min": 4, "sell_max": 4}})
        except Killed:
            pass
        else:
            raise AssertionError("kill did not escape")
    assert len(fake.sent) == 2 and await _skipped(aid, fan) == "info", fake.sent
    await restart(aid)
    let_time_pass(aid)
    async with get_session() as s:
        await s.execute(SkipList.__table__.delete().where(SkipList.account_id == aid, SkipList.fan_id == fan))
    _, again = await _close(aid, {"only_fan_ids": [fan], "tuning": {"sell_min": 4, "sell_max": 4}})
    assert again.sent == [], again.sent


async def case_operator_write_mid_sell_stops_without_requeue():
    aid, fan = "acc_sell10", 9110
    await _seed_done(aid, fan)

    async def on_turn(fake):
        if len(fake.sent) == 3:
            async with get_session() as s:
                s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 1000 + 51, direction="out",
                              body="hey its me", created_at=LATER))
    _, fake = await _close(aid, {"tuning": {"sell_min": 4, "sell_max": 4}}, on_turn=on_turn)
    rec = await _record(aid, fan)
    assert len(fake.sent) == 3 and rec["sell_sent"] == 2 and rec["sell_stop"] == "operator_replied", (fake.sent, rec)
    assert await _jobs(aid) == []


async def case_paid_mid_sell_stops_with_rate_off():
    aid, fan = "acc_sell11", 9111
    await _seed_done(aid, fan)

    async def on_turn(fake):
        if len(fake.sent) == 2:
            async with get_session() as s:
                await s.execute(update(Message).where(Message.account_id == aid,
                                                      Message.message_id == fake._next_id - 1)
                                .values(is_paid=True))
    _, fake = await _close(aid, {"tuning": {"rate_pic": False, "sell_min": 5, "sell_max": 5}}, on_turn=on_turn)
    rec = await _record(aid, fan)
    assert len(fake.sent) == 2 and rec["sell_sent"] == 1 and rec["sell_stop"] == "paid", (fake.sent, rec)
    assert await _skipped(aid, fan) == "info" and await _jobs(aid) == []


async def case_own_ppv_row_does_not_stop_the_bubbles():
    aid, fan = "acc_sell12", 9112
    await _seed_done(aid, fan)

    async def on_turn(fake):
        if len(fake.sent) == 1:
            async with get_session() as s:
                await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fan,
                                                      Message.message_id == fake._next_id)
                                .values(automation_kind=None, created_at=LATER))
    _, fake = await _close(aid, {}, on_turn=on_turn)
    rec = await _record(aid, fan)
    assert len(fake.sent) == 1 + rec["sell_n"] and rec["sell_stop"] is None, (fake.sent, rec)


async def case_banned_line_drops_only_that_line():
    aid, fan = "acc_sell13", 9113
    await _seed_done(aid, fan)
    lines = ("first line here", "this one is nervous", "last line here")

    async def banned(_aid):
        return ["nervous"], "mask"
    with patch.object(sell, "LINES", lines), patch.object(wc, "load_banned_words", banned):
        _, fake = await _close(aid, {"tuning": {"sell_min": 3, "sell_max": 3}})
    texts = [t for _, t, _ in fake.sent[1:]]
    assert fake.sent[0][1] == "standard gift" and len(texts) == 2, fake.sent
    assert all("nervous" not in t for t in texts), texts
    rec = await _record(aid, fan)
    assert rec["sell_n"] == 3 and rec["sell_sent"] == 2, rec


async def case_chain_leak_drops_line_then_typo_throttle():
    lines = ("first line here", "leaky line", "last line here")
    real_finalize = sell.finalize_draft
    for i, typo_on in enumerate((True, False)):
        aid, fan = f"acc_sell15{i}", 9150 + i
        await _seed_done(aid, fan)
        typo_calls: list[list[str]] = []

        async def finalize(text, **kw):
            return (text, ["leak"]) if text == "leaky line" else await real_finalize(text, **kw)

        async def typo(_aid, _fan, parts, _rng, **kw):
            typo_calls.append(list(parts))
            return [p.upper() for p in parts]

        async def flags(_aid, on=typo_on):
            return {wc._PURPOSE: on}
        with patch.object(sell, "LINES", lines), patch.object(sell, "finalize_draft", finalize), \
                patch.object(sell, "apply_typo_throttle", typo), patch.object(wc, "load_typo_flags", flags):
            _, fake = await _close(aid, {"tuning": {"sell_min": 3, "sell_max": 3}})
        texts = [t for _, t, _ in fake.sent[1:]]
        kept = sorted(t for t in lines if t != "leaky line")
        assert fake.sent[0][1] == "standard gift", (typo_on, fake.sent)
        if typo_on:
            assert len(typo_calls) == 1 and sorted(typo_calls[0]) == kept, typo_calls
            assert sorted(texts) == [t.upper() for t in kept], texts
        else:
            assert typo_calls == [] and sorted(texts) == kept, (typo_calls, texts)
        assert (await _record(aid, fan))["sell_sent"] == 2


async def case_requeue_never_resends_the_sell():
    aid, fan = "acc_sell14", 9114
    await _seed_done(aid, fan)
    _, fake = await _close(aid, {})
    n = len(fake.sent)
    async with get_session() as s:
        await s.execute(update(Fan).where(Fan.account_id == aid, Fan.fan_id == fan).values(
            automation_paused_until=None))
        await s.execute(SkipList.__table__.delete().where(SkipList.account_id == aid, SkipList.fan_id == fan))
    await _add_msgs(aid, fan, [("in", "hmm")], base=60, at=LATER)
    _, again = await _close(aid, {"only_fan_ids": [fan]})
    assert again.sent == [], again.sent
    assert (await _record(aid, fan))["sell_sent"] == n - 1


async def _set_paid(aid: str, msg_id: int) -> None:
    async with get_session() as s:
        await s.execute(update(Message).where(Message.account_id == aid, Message.message_id == msg_id)
                        .values(is_paid=True))


async def case_minor_flag_or_disclosure_mid_sell_stops():
    aid, fan = "acc_sell18", 9118

    async def flag(_fake):
        async with get_session() as s:
            f = await s.get(Fan, (aid, fan))
            f.tags = json.dumps([pic_rating.FLAG_TAG])
            put_fan_state(f, pic_rating.STATE_KEY, {"done_reason": pic_rating.FLAGGED_MINOR})

    async def says_17(_fake):
        async with get_session() as s:
            await s.execute(update(Message).where(Message.account_id == aid, Message.fan_id == fan,
                                                  Message.direction == "in").values(body="im 17 btw"))
    async def age_16(_fake):
        async with get_session() as s:
            (await s.get(Fan, (aid, fan))).his_age = "16"

    async def said_16_earlier(_fake):
        await _add_msgs(aid, fan, [("in", "im 16"), ("out", "aw ok")], base=900, at=datetime(2026, 6, 4, 11, 0))
    for i, mutate in enumerate((flag, says_17, age_16, said_16_earlier)):
        aid, fan = f"acc_sell18{i}", 9180 + i
        await _seed_done(aid, fan)

        async def on_turn(fake, mutate=mutate):
            if len(fake.sent) == 2:
                await mutate(fake)
        _, fake = await _close(aid, {"tuning": {"sell_min": 4, "sell_max": 4}}, on_turn=on_turn)
        rec = await _record(aid, fan)
        assert len(fake.sent) == 2 and rec["sell_sent"] == 1 and rec["sell_stop"] == "minor", (i, fake.sent, rec)


async def case_ledger_replay_of_the_close_arms_no_sell():
    aid, fan = "acc_sell19", 9119
    await _seed_done(aid, fan)
    real = send_ops.dispatch

    def dispatch(platform, account, op, kind, target, dig, send_fn, **kw):
        if kind == wc._CLOSING_KIND:
            return send_ops.Sent({"id": 919001, "text": "standard gift"}, True)
        return real(platform, account, op, kind, target, dig, send_fn, **kw)
    def cells():
        return sys._getframe(1).f_code.co_name == "_send_closing_ppv"
    with patch.object(send_ops, "cells", cells), patch.object(send_ops, "dispatch", dispatch):
        _, fake = await _close(aid, {})
    rec = await _record(aid, fan)
    assert fake.sent == [] and rec["msg_id"] == 919001, (fake.sent, rec)
    assert rec["sell_stop"] == "replay" and rec["sell_sent"] == 0 and "sell_started_at" not in rec, rec
    assert await _skipped(aid, fan) == "info"


async def case_paid_during_hold_or_bump_stops_bubble_one():
    real_hold = wc.hold_with_typing
    for i, where in enumerate(("hold", "bump")):
        aid, fan = f"acc_sell20{i}", 9200 + i
        await _seed_done(aid, fan)
        fake = _use_fake()
        _patch_llm()
        cut_seen: list[bool] = []

        async def hold(account_id, fan_id, seconds, *, cut=None, where=where, fake=fake, aid=aid, **kw):
            if where == "hold" and len(fake.sent) == 1 and cut is not None:
                await _set_paid(aid, fake._next_id)
                for _ in range(200):
                    if cut():
                        cut_seen.append(True)
                        return
                    await asyncio.sleep(0.01)
                raise AssertionError("hold was not cut by the paid stop")
            return await real_hold(account_id, fan_id, seconds, cut=cut, **kw)
        real_bump = wc._bump_attempt

        async def bump(account_id, fan_id, now, where=where, fake=fake, aid=aid):
            if where == "bump" and len(fake.sent) == 1:
                await _set_paid(aid, fake._next_id)
            return await real_bump(account_id, fan_id, now)
        with patch.object(wc, "hold_with_typing", hold), patch.object(wc, "_bump_attempt", bump):
            await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "tuning": {"rate_pic": False}})
        rec = await _record(aid, fan)
        assert len(fake.sent) == 1 and rec["sell_sent"] == 0 and rec["sell_stop"] == "paid", (where, fake.sent, rec)
        assert cut_seen == ([True] if where == "hold" else []), (where, cut_seen)


async def case_unconfirmed_middle_bubble_stops_the_sequence():
    aid, fan = "acc_sell21", 9121
    await _seed_done(aid, fan)
    fake = _use_fake()
    _patch_llm()
    real = type(fake).send_message

    def send(self, chat_id, text, **kw):
        res = real(self, chat_id, text, **kw)
        return {"text": text} if len(self.sent) == 3 else res
    with patch.object(type(fake), "send_message", send):
        await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "tuning": {"sell_min": 5, "sell_max": 5}})
    rec = await _record(aid, fan)
    assert len(fake.sent) == 3 and rec["sell_sent"] == 1 and rec["sell_stop"] == "no_id", (fake.sent, rec)


async def case_hard_kill_after_a_confirmed_bubble_keeps_the_count():
    from _send_kill import Killed
    aid, fan = "acc_sell22", 9122
    await _seed_done(aid, fan)
    fake = _use_fake()
    _patch_llm()
    real = type(fake).send_message
    real_stamp = sell._stamp

    def send(self, chat_id, text, **kw):
        if len(self.sent) == 2:
            raise Killed()
        return real(self, chat_id, text, **kw)

    async def no_finally(t, patch_, **kw):
        if "sell_stop" in patch_:
            return False
        return await real_stamp(t, patch_, **kw)
    with patch.object(type(fake), "send_message", send), patch.object(sell, "_stamp", no_finally):
        try:
            await run_once(aid, "welcome_chatter_for_info", payload={**STANDARD, "tuning": {"sell_min": 4, "sell_max": 4}})
        except Killed:
            pass
    rec = await _record(aid, fan)
    assert len(fake.sent) == 2 and rec["sell_sent"] == 1, (fake.sent, rec)


if __name__ == "__main__":
    _harness.run()
