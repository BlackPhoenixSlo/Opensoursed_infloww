#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

_harness.bootstrap()

from types import MappingProxyType, SimpleNamespace  # noqa: E402

from account_config_api import _ConfigBody, get_account_config, put_account_config  # noqa: E402
from automations._fan_notes import substitute_placeholders, template_fan_name  # noqa: E402
from automations.names import clean_name, fan_address, resolve_fan_name  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountAiConfig, Fan  # noqa: E402
from fans import FanUpdateBody, get_fan, update_fan  # noqa: E402


def case_plan_table():
    rows = [
        ({"of_display_name": "🔥Mike✨"}, "Mike", "emoji edges stripped"),
        ({"of_display_name": "~*Jake*~"}, "Jake", "symbol edges stripped"),
        ({"of_display_name": "garrett baydala"}, "garrett", "first word"),
        ({"of_display_name": "J@ke", "generated_nickname": "Sam/Leeds"}, "Sam", "inner junk -> next"),
        ({"of_display_name": "USA 🔥"}, "", "cleaned token is a place"),
        ({"of_display_name": "USA 🔥", "real_name": "Ben"}, "Ben", "place display -> next"),
        ({"of_display_name": "José"}, "José", "accented"),
        ({"of_display_name": "Дима"}, "Дима", "cyrillic"),
        ({"custom_nickname": "Test qqwe"}, "Test", "nickname first word"),
        ({"custom_nickname": "mike"}, "mike", "nickname lowercase kept"),
        ({"custom_nickname": "T-man"}, "T-man", "inner hyphen kept"),
        ({"custom_nickname": "Garrett", "real_name": "Mike"}, "Garrett", "nickname beats real_name"),
        ({"nickname_for_bot": "Mike 🔥", "custom_nickname": "Bob"}, "Mike 🔥", "bot as typed"),
        ({"nickname_for_bot": "  T-man  "}, "T-man", "bot trimmed only"),
        ({"custom_nickname": "Tobi/Berlin,DE/30/Eng"}, "Tobi", "structured label"),
        ({"custom_nickname": "T-man/Berlin"}, "T-man", "structured inner hyphen kept"),
        ({"custom_nickname": "J@ke/Berlin"}, "", "structured inner junk rejected"),
        ({"custom_nickname": "J@ke/Berlin", "of_display_name": "Kai"}, "Kai", "structured inner junk -> next"),
        ({"nickname_for_bot": "Mike &amp; Joe"}, "Mike &amp; Joe", "bot not unescaped"),
        ({"generated_nickname": "Vancouver,Canada/39"}, "", "location label"),
        ({"generated_nickname": "Vancouver,Canada/39", "of_display_name": "Kai"}, "Kai",
         "location label -> next"),
        ({"of_display_name": "Mr Smith"}, "", "title word rejected"),
        ({"of_display_name": "Mr Smith", "real_name": "Tom"}, "Tom", "title word -> next"),
        ({"custom_nickname": "Sparky10"}, "Sparky", "hand-typed handle digits dropped"),
        ({"of_display_name": "Sparky10"}, "", "display handle rejected"),
        ({"of_display_name": "Lopez 2000"}, "", "display with a digit is a handle"),
        ({"of_display_name": "@brandon"}, "", "display @handle rejected"),
        ({"custom_nickname": "Powell River,Canada", "of_display_name": "Clyde"}, "Clyde",
         "comma label is structured, not typed"),
        ({"custom_nickname": "VIP Bryce", "of_display_name": "Bryce"}, "Bryce", "VIP tag skipped"),
    ]
    for fan, exp, label in rows:
        got = resolve_fan_name(fan)
        assert got == exp, f"resolve_fan_name[{label}]: got {got!r}, expected {exp!r}"
    orm = Fan(account_id="a", fan_id=1, nickname_for_bot="Bear", real_name="Mike")
    assert resolve_fan_name(orm) == "Bear"


def case_clean_name():
    rows = [("", ""), ("A", ""), ("x" * 21, ""), ("O'Neil", "O'Neil"), ("Big Mike", ""),
            ("(Dave)", "Dave"), ("Chris&amp;Char", "Chris"), ("😈😈", "")]
    for raw, exp in rows:
        got = clean_name(raw)
        assert got == exp, f"clean_name({raw!r}): got {got!r}, expected {exp!r}"


def case_fan_address():
    rows = [
        (None, "babe"),
        ({}, "babe"),
        ({"voice": "him"}, "boy"),
        ({"voice": "her", "default_fan_name": "  handsome "}, "handsome"),
        ({"voice": "him", "default_fan_name": ""}, "boy"),
        (MappingProxyType({"default_fan_name": "love"}), "love"),
        (SimpleNamespace(voice=None, default_fan_name="hun"), "hun"),
    ]
    for cfg, exp in rows:
        got = fan_address(cfg)
        assert got == exp, f"fan_address({cfg!r}): got {got!r}, expected {exp!r}"


def case_template_fan_name():
    def fan(**kw):
        base = {"real_name": None, "is_name_real": False, "fan_chosen_nickname": None,
                "nickname_for_bot": None}
        return SimpleNamespace(**{**base, **kw})
    rows = [
        (fan(), None),
        (fan(nickname_for_bot="T-man", real_name="Mike Ross", is_name_real=True), "T-man"),
        (fan(real_name="Mike Ross", is_name_real=True), "Mike"),
        (fan(real_name="Mike", fan_chosen_nickname="Daddy"), "Daddy"),
    ]
    for f, exp in rows:
        assert template_fan_name(f) == exp, (f, template_fan_name(f), exp)
    assert substitute_placeholders("hey {name}", None, fallback="handsome") == "hey handsome"
    assert substitute_placeholders("hey {name}", None, name="T-man", fallback="x") == "hey T-man"
    assert substitute_placeholders("hallo {Name} aus {CITY}", None, name="Tobi") == "hallo Tobi aus"
    assert substitute_placeholders("hey {name}", None, name=r"A\1") == r"hey A\1"


async def _seed(aid: str, *fan_ids: int) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        await s.flush()
        for fid in fan_ids:
            s.add(Fan(account_id=aid, fan_id=fid))
        await s.commit()


async def case_patch_rule_and_script_name():
    aid = "bn_patch"
    await _seed(aid, 1, 2)
    row = await get_fan(aid, 1)
    assert row["script_name"] == "babe" and row["nickname_for_bot"] is None, row

    row = await update_fan(aid, 1, FanUpdateBody(nickname_for_bot="  T-man "))
    assert (row["nickname_for_bot"], row["custom_nickname"], row["script_name"]) == \
        ("T-man", "T-man", "T-man"), row

    row = await update_fan(aid, 1, FanUpdateBody(nickname_for_bot="Bear"))
    assert (row["custom_nickname"], row["script_name"]) == ("T-man", "Bear"), row

    row = await update_fan(aid, 1, FanUpdateBody(nickname_for_bot=""))
    assert (row["nickname_for_bot"], row["custom_nickname"], row["script_name"]) == \
        (None, "T-man", "T-man"), row

    row = await update_fan(aid, 1, FanUpdateBody(custom_nickname=None))
    assert row["custom_nickname"] is None and row["nickname_for_bot"] is None, row

    row = await update_fan(aid, 2, FanUpdateBody(nickname_for_bot="Kai", custom_nickname="Bob"))
    assert (row["custom_nickname"], row["script_name"]) == ("Bob", "Kai"), row


async def case_script_name_uses_creator_default():
    aid = "bn_default"
    await _seed(aid, 5)
    async with get_session() as s:
        s.add(AccountAiConfig(account_id=aid, voice="him"))
        await s.commit()
    assert (await get_fan(aid, 5))["script_name"] == "boy"
    await put_account_config(_ConfigBody(account_id=aid, config={"default_fan_name": " handsome "}))
    resp = await get_account_config(account_id=aid)
    assert resp["config"]["default_fan_name"] == "handsome", resp["config"]
    assert resp["fan_address_default"] == "boy", resp["fan_address_default"]
    assert (await get_fan(aid, 5))["script_name"] == "handsome"
    await put_account_config(_ConfigBody(account_id=aid, config={"persona": "x"}))
    assert (await get_account_config(account_id=aid))["config"]["default_fan_name"] == "handsome"
    await put_account_config(_ConfigBody(account_id=aid, config={"default_fan_name": ""}))
    assert (await get_account_config(account_id=aid))["config"]["default_fan_name"] is None


async def case_followup_never_labels_the_address_a_name():
    import llm_client
    from automations import send_followup

    assert send_followup._compose_user(1, "T-man", 5.0, "boy").startswith("Fan first name: T-man\n")
    nameless = send_followup._compose_user(1, "", 5.0, "boy")
    assert "Fan first name" not in nameless and "Fan name: unknown, call him boy" in nameless, nameless

    seen: list[list[dict]] = []

    class _Res:
        content = "hey"

    async def _fake_chat(*a, messages, **k):
        seen.append(messages)
        return _Res()

    aid = "bn_followup"
    await _seed(aid, 1, 2)
    async with get_session() as s:
        s.add(AccountAiConfig(account_id=aid, voice="him", default_fan_name="handsome"))
        f1 = await s.get(Fan, (aid, 1))
        f1.custom_nickname, f1.of_display_name = "T-man/Berlin", "Bob"
        f2 = await s.get(Fan, (aid, 2))
        f2.of_username = "u12345"
        await s.commit()
    orig = llm_client.chat
    llm_client.chat = _fake_chat
    try:
        await send_followup.preview_compose(aid, fan_id=1)
        await send_followup.preview_compose(aid, fan_id=2)
    finally:
        llm_client.chat = orig
    (sys1, user1), (sys2, user2) = ([m["content"] for m in msgs] for msgs in seen)
    assert "name/handle is T-man." in sys1 and user1.startswith("Fan first name: T-man\n"), (sys1, user1)
    assert "name/handle" not in sys2 and "u12345" not in sys2 + user2, (sys2, user2)
    assert "Fan name: unknown, call him handsome" in user2, user2


_harness.run()
