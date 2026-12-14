#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy import event as sa_event, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import automation_executor as ax  # noqa: E402
import permission_cache  # noqa: E402
import read_cache  # noqa: E402
from automations import (  # noqa: E402
    _clock,
    _language,
    _model_pick,
    _style_flags,
    _typing_hold,
    _wordfilter,
    autoreply,
    full_ai_live,
    full_ai_owner_io,
    full_ai_turn,
)
from db.engine import engine, get_session  # noqa: E402
from db.models import AccountAiConfig, AutomationRule, SensitiveWord  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER_A = IDS["agency_a_owner"]
AID_A = IDS["creator_a"]
AID_B = IDS["creator_b"]
for _aid in (AID_A, AID_B):
    account_registry.upsert_account(_aid, nickname=f"n{_aid}")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _selects(substr: str | None = None) -> list[str]:
    out = [q for q in _sql if q.lstrip().upper().startswith("SELECT")]
    if substr is not None:
        sub = substr.lower()
        out = [q for q in out if sub in q.lower()]
    return out


def _writes() -> list[str]:
    return [
        q for q in _sql
        if q.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN IMMEDIATE"))
    ]


def case_materialize_due_rules_bulk_queries_and_no_write_when_nothing_due():
    now = datetime.utcnow().replace(microsecond=0)
    kinds = [
        "scrape_chats", "autoreply", "full_ai_chat", "welcome_chatter_for_info",
        "auto_follow", "auto_stories", "purchase_followup", "reply_mass_funnel",
        "send_followup", "send_welcome", "nudge_online", "promo_reactivate",
    ]

    async def _seed_configs():
        async with get_session() as s:
            for aid in (AID_A, AID_B):
                s.add(AccountAiConfig(
                    account_id=aid, utc_offset=-300, timezone="America/New_York",
                    daily_cost_cap_cents=5000, language="en",
                    webhook_config_json=json.dumps({"typing_wpm": 40, "typing_indicator": True}),
                    autoreply_config_json=json.dumps({"enabled": True}),
                    style_config_json=json.dumps({"autoreply": True}),
                    full_ai_config_json=json.dumps({"enabled": True, "mode": "live"}),
                ))

    async def _local_hour():
        off = await ax._account_clock(AID_A, {}, now)
        return ((now.hour * 60 + now.minute + int(off or 0)) // 60) % 24

    async def _seed():
        await _seed_configs()
        h = await _local_hour()
        band = json.dumps([(h + 2) % 24, (h + 3) % 24])
        async with get_session() as s:
            for aid in (AID_A, AID_B):
                for idx, kind in enumerate(kinds):
                    trig = {"every_seconds": 600}
                    if idx % 4 == 0:
                        trig["max_runs"] = 50
                    if kind == "full_ai_chat":
                        trig["mode"] = "live"
                    qh = band if idx % 3 == 0 else None
                    s.add(AutomationRule(
                        account_id=aid, name=f"r-{aid}-{kind}", kind=kind,
                        trigger_json=json.dumps(trig), steps_json="{}",
                        is_enabled=True, quiet_hours_json=qh, created_at=now,
                    ))

    asyncio.run(_seed())
    permission_cache.invalidate()
    read_cache.invalidate_all()

    _sql.clear()
    enq1 = asyncio.run(ax._materialize_due_rules())
    sel1 = _selects()
    assert enq1 >= 20, f"expected >=20 rules enqueued, got {enq1}"
    assert len(sel1) <= 10, f"expected bulk reads (<=10 SELECTs) for 24 rules, got {len(sel1)}: {sel1[:6]}"

    _sql.clear()
    enq2 = asyncio.run(ax._materialize_due_rules())
    sel2 = _selects()
    wr2 = _writes()
    assert enq2 == 0, f"expected 0 rules enqueued while busy, got {enq2}"
    assert len(wr2) == 0, f"expected 0 writes when nothing due, got {wr2}"
    assert len(sel2) <= 4, f"expected <=4 SELECTs on warm busy tick, got {len(sel2)}: {sel2}"


def case_ai_config_and_sensitive_words_cached_and_writer_invalidated():
    async def _seed_words():
        async with get_session() as s:
            s.add(SensitiveWord(agency_user_id=OWNER_A, word="forbidden1", word_key="forbidden1"))

    asyncio.run(_seed_words())
    read_cache.invalidate_all()

    async def _read_all():
        await _typing_hold.load_typing_wpm(AID_A)
        await _typing_hold.load_typing_indicator(AID_A)
        await _style_flags.load_style_flags(AID_A)
        await _style_flags.load_typo_flags(AID_A)
        await _style_flags.load_nonnative_flags(AID_A)
        await _style_flags.load_spacing_flags(AID_A)
        await _style_flags.load_consistency_flags(AID_A)
        await _style_flags.load_factground_flag(AID_A)
        await _style_flags.load_painful_texting_flag(AID_A)
        await _style_flags.load_voice_blocks(AID_A)
        await _style_flags.load_fan_address(AID_A)
        await _style_flags.load_strip_emojis(AID_A)
        lang = await _language.load_account_language(AID_A)
        await _clock.load_clock_tz(AID_A)
        await _model_pick.resolve_model(AID_A, "welcome")
        await autoreply._load_config(AID_A)
        await full_ai_turn.stored_config(AID_A)
        w1 = await _wordfilter.load_sensitive_words(AID_A)
        w2 = await _wordfilter.load_sensitive_words(AID_A)
        w3 = await _wordfilter.load_sensitive_words(AID_A)
        return lang, w1, w2, w3

    _sql.clear()
    lang, w1, w2, w3 = asyncio.run(_read_all())
    assert lang == "en" and "forbidden1" in w1 and w1 == w2 == w3
    ai_sels = _selects("account_ai_config")
    sw_sels = _selects("sensitive_words")
    assert len(ai_sels) == 1, f"expected 1 account_ai_config SELECT across 17 loaders, got {len(ai_sels)}"
    assert len(sw_sels) == 1, f"expected 1 sensitive_words SELECT across 3 calls, got {len(sw_sels)}"

    async def _mutate():
        async with get_session() as s:
            await s.execute(
                update(AccountAiConfig).where(AccountAiConfig.account_id == AID_A).values(language="es")
            )
            s.add(SensitiveWord(agency_user_id=OWNER_A, word="forbidden2", word_key="forbidden2"))

    asyncio.run(_mutate())
    assert asyncio.run(_language.load_account_language(AID_A)) == "es", "account_ai_config cache stale after write"
    assert "forbidden2" in asyncio.run(_wordfilter.load_sensitive_words(AID_A)), "sensitive_words cache stale after write"


def case_full_ai_live_rule_cached_and_fresh():
    permission_cache.invalidate()
    _sql.clear()
    assert asyncio.run(full_ai_owner_io.off_reason(AID_A)) is None
    assert asyncio.run(full_ai_owner_io.off_reason(AID_A)) is None
    assert asyncio.run(full_ai_live.live_rule(AID_A)) is not None
    rule_sels = _selects("automation_rules")
    assert len(rule_sels) == 1, f"expected 1 automation_rules SELECT across off_reason+live_rule, got {len(rule_sels)}"

    async def _disable_full_ai():
        async with get_session() as s:
            await s.execute(
                update(AutomationRule)
                .where(AutomationRule.account_id == AID_A, AutomationRule.kind == "full_ai_chat")
                .values(is_enabled=False)
            )

    asyncio.run(_disable_full_ai())
    assert asyncio.run(full_ai_live.live_rule(AID_A)) is None
    assert asyncio.run(full_ai_owner_io.off_reason(AID_A)) == "off_rule"


def case_record_hold_notes_zero_writes_when_already_noted():
    hold = SimpleNamespace(id="hold-nsq-1", why="cell maintenance")
    notes = {AID_A: ("autoreply", hold)}
    asyncio.run(ax._record_hold_notes(notes))

    _sql.clear()
    asyncio.run(ax._record_hold_notes(notes))
    wr = _writes()
    assert len(wr) == 0, f"expected 0 writes when hold note already exists, got {wr}"


_harness.run()
