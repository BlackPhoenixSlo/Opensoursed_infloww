#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first — binds a throwaway temp DB (PROD-fallback footgun)

import ast  # noqa: E402
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import get_args  # noqa: E402

from automations import wcfi_decide as d  # noqa: E402
from automations.wcfi_decide import Ask, ClosePpv, FanSnapshot, RateSnap, RateStep, Skip, decide  # noqa: E402

OK = FanSnapshot(listed=False, graduation_listed=False, mid_funnel=False, forced=False, his_turn=True,
                 handoff=False, has_fan_row=True, paused=False, muted_creator=False,
                 promo_spam=False, content_payer=False, gather_done=False,
                 fan_msg_n=3, max_fan_messages=10, closing_due=False)

ALL = [
    ({"listed": True}, Skip("listed")),
    ({"mid_funnel": True}, Skip("mid_funnel")),
    ({"his_turn": False}, Skip("not_turn")),
    ({"paused": True}, Skip("paused")),
    ({"muted_creator": True}, Skip("muted")),
    ({"promo_spam": True}, Skip("spam")),
    ({"content_payer": True}, Skip("spent")),
    ({"fan_msg_n": 10}, Skip("too_long")),
]


def case_one_row_per_reason() -> None:
    rows = [(kw, want) for kw, want in ALL] + [
        ({"fan_msg_n": 10, "closing_due": True}, ClosePpv("too_long", 10)),
        ({"fan_msg_n": 50, "gather_done": True}, Ask()),
        ({"fan_msg_n": 9}, Ask()),
        ({}, Ask()),
    ]
    for kw, want in rows:
        got = decide(replace(OK, **kw))
        assert got == want, (kw, got, want)
    assert decide(replace(OK, promo_spam=True)).durable is False
    assert {r.reason for _, r in ALL if r.durable} == {"spent", "too_long"}


def case_old_fan_warmup_before_closing_ppv() -> None:
    past = replace(OK, fan_msg_n=40, closing_due=True, warmup=2)
    rows = [
        ({"replies": 0}, Ask()),
        ({"replies": 1}, Ask()),
        ({"replies": 2}, ClosePpv("too_long", 10)),
        ({"replies": 0, "content_ask": True}, ClosePpv("too_long", 10)),
        ({"replies": 0, "warmup": 0}, ClosePpv("too_long", 10)),
        ({"replies": 0, "closing_due": False}, Skip("too_long")),
    ]
    for kw, want in rows:
        got = decide(replace(past, **kw))
        assert got == want, (kw, got, want)


def case_precedence() -> None:
    tripped: dict = {}
    for kw, _ in ALL:
        tripped.update(kw)
    for kw, want in ALL:
        got = decide(replace(OK, **tripped))
        assert got == want, (sorted(tripped), got, want)
        for k in kw:
            tripped[k] = getattr(OK, k)
    assert decide(replace(OK, **tripped)) == Ask(), tripped


def case_forced_bypasses_only_soft_gates() -> None:
    hard = [({"listed": True}, "listed"), ({"his_turn": False}, "not_turn"),
            ({"paused": True}, "paused"), ({"muted_creator": True}, "muted")]
    for kw, reason in hard:
        assert decide(replace(OK, forced=True, **kw)) == Skip(reason), kw
    soft = [{"mid_funnel": True}, {"promo_spam": True}, {"content_payer": True},
            {"fan_msg_n": 10}, {"fan_msg_n": 10, "closing_due": True}]
    for kw in soft:
        assert decide(replace(OK, forced=True, **kw)) == Ask(), kw


def case_no_fan_row_skips_the_row_gates() -> None:
    for kw in ({"promo_spam": True}, {"content_payer": True}, {"fan_msg_n": 10}):
        assert decide(replace(OK, has_fan_row=False, **kw)) == Ask(), kw


def case_handoff_opens_the_turn_gate() -> None:
    assert decide(replace(OK, his_turn=False, handoff=True)) == Ask(handoff_admitted=True)
    assert decide(replace(OK, his_turn=False, handoff=True, listed=True)) == Skip("listed")
    assert decide(replace(OK, his_turn=False, handoff=True, paused=True)) == Skip("paused", True)


def case_handoff_admitted_per_reason() -> None:
    rows = [
        ({"listed": True}, "listed", False),
        ({"mid_funnel": True}, "mid_funnel", False),
        ({"paused": True}, "paused", True),
        ({"muted_creator": True}, "muted", True),
        ({"promo_spam": True}, "spam", True),
        ({"content_payer": True}, "spent", True),
        ({"fan_msg_n": 10}, "too_long", True),
        ({"fan_msg_n": 10, "closing_due": True}, ClosePpv, True),
        ({}, Ask, True),
        ({"forced": True, "mid_funnel": True}, Ask, True),
    ]
    for kw, want, adm in rows:
        v = decide(replace(OK, his_turn=False, handoff=True, **kw))
        assert (v.reason if isinstance(v, Skip) else type(v)) == want, (kw, v)
        assert v.handoff_admitted is adm, (kw, v)
    for kw, want in ALL:
        assert decide(replace(OK, **kw)).handoff_admitted is False, kw
    assert decide(replace(OK, his_turn=False)) == Skip("not_turn")


def case_stat_covers_every_reason() -> None:
    reasons = set(get_args(d.Reason))
    assert set(d.STAT) == reasons, set(d.STAT) ^ reasons
    assert d.DURABLE <= reasons
    assert {r.reason for _, r in ALL} == reasons
    assert set(d.STAT.values()) | {"turn_handoffs"} == set(d.COUNTERS)
    assert all(d.STAT[r] == "newly_skiplisted" for r in d.DURABLE)


def case_asked_topics() -> None:
    from types import SimpleNamespace as F
    rows = [
        (None, set()), ("", set()), ("[]", set()),
        ('["age", "job"]', {"age", "job"}), ('["age:2", "age:2"]', {"age:2"}),
        ("not json", set()), ("5", set()),
    ]
    for raw, want in rows:
        assert d.asked_topics(F(questions_asked=raw)) == want, (raw, want)


def case_msg_id_of() -> None:
    rows = [
        ({"id": 7, "text": "hi"}, 7), ({"success": True}, None),
        ({"id": 0}, 0), (None, None), ("ok", None),
    ]
    for result, want in rows:
        assert d.msg_id_of(result) == want, (result, d.msg_id_of(result))


R = RateSnap(bought=False, expired=False, discount_pending=False, ask_satisfied=False, pic=False, turns=0, after=2)


def case_rate_step_rows() -> None:
    rows = [
        ("silent, just closed", {}, {}, RateStep("chat")),
        ("bought, not his turn", {"bought": True}, {"his_turn": False}, RateStep("graduate")),
        ("bought while paused", {"bought": True}, {"paused": True}, RateStep("graduate")),
        ("silent past the TTL", {"expired": True}, {"his_turn": False}, RateStep("graduate")),
        ("step switched off", {"expired": True, "pic": True}, {}, RateStep("graduate")),
        ("one turn after close", {"turns": 1}, {}, RateStep("chat")),
        ("two turns, no buy", {"turns": 2}, {}, RateStep("ask")),
        ("asked, one turn no pic", {"ask_satisfied": True, "turns": 1}, {}, RateStep("chat")),
        ("asked, two turns no pic", {"ask_satisfied": True, "turns": 2}, {}, RateStep("graduate")),
        ("pic before the ask", {"pic": True}, {}, RateStep("rate")),
        ("pic after the ask", {"ask_satisfied": True, "pic": True, "turns": 3}, {}, RateStep("rate")),
        ("rated, discount pending (restart)", {"discount_pending": True}, {"his_turn": False}, RateStep("finish")),
        ("rated but paused", {"discount_pending": True}, {"paused": True}, Skip("paused")),
        ("discount failed last tick: retried", {"discount_pending": True, "turns": 4}, {"his_turn": False}, RateStep("finish")),
        ("discount retry past the TTL", {"discount_pending": True, "expired": True}, {"his_turn": False}, RateStep("graduate")),
        ("rated, bought before the discount", {"discount_pending": True, "bought": True}, {}, RateStep("graduate")),
        ("pic while forced (outside the audience)", {"pic": True}, {"forced": True}, RateStep("rate")),
        ("we spoke last, no pic", {"turns": 1}, {"his_turn": False}, Skip("not_turn")),
        ("cutoff-closed fan keeps the step", {"turns": 1}, {"fan_msg_n": 40}, RateStep("chat")),
        ("payer gate is folded into bought by snap_of", {}, {"content_payer": True}, RateStep("chat")),
        ("listed still wins", {"bought": True}, {"listed": True}, Skip("listed")),
        ("muted creator", {"pic": True}, {"muted_creator": True}, Skip("muted")),
        ("rated + skip-listed, new pic", {"follow": True, "pic": True}, {"listed": True, "graduation_listed": True}, RateStep("rerate")),
        ("follow-up waits for his turn", {"follow": True, "pic": True}, {"listed": True, "graduation_listed": True, "his_turn": False},
         Skip("not_turn")),
        ("follow-up never passes the blacklist", {"follow": True, "pic": True},
         {"listed": True, "graduation_listed": False}, Skip("listed")),
        ("follow-up while paused", {"follow": True, "pic": True}, {"listed": True, "graduation_listed": True, "paused": True}, Skip("paused")),
        ("landed rating, commit lost: replays off-turn", {"pending": True}, {"his_turn": False}, RateStep("rate")),
        ("landed re-rating, commit lost", {"follow": True, "pending": True}, {"listed": True, "graduation_listed": True, "his_turn": False},
         RateStep("rerate")),
        ("replay still waits out a pause", {"pending": True}, {"his_turn": False, "paused": True}, Skip("paused")),
    ]
    n2 = {"ask_cap": 2}
    asked = {**n2, "ask_satisfied": True, "asks": 1}
    rows += [
        ("N=0: asked, two turns no pic graduates", {"ask_satisfied": True, "asks": 1, "turns": 2}, {}, RateStep("graduate")),
        ("asked once, two turns no pic: re-ask", {**asked, "turns": 2}, {}, RateStep("reask")),
        ("asked once, one turn: chat", {**asked, "turns": 1}, {}, RateStep("chat")),
        ("asked twice, two turns no pic: no-pic discount", {**asked, "asks": 2, "turns": 2}, {}, RateStep("nopic")),
        ("N=3 asked twice: third ask", {**asked, "ask_cap": 3, "asks": 2, "turns": 2}, {}, RateStep("reask")),
        ("pic before the no-pic discount: rate", {**asked, "asks": 2, "turns": 2, "pic": True}, {}, RateStep("rate")),
        ("nudge counts toward N: nudge first", {**asked, "nudge_cap": 2, "turns": 2}, {}, RateStep("nudge")),
        ("nudge spent N: no-pic discount", {**asked, "asks": 2, "nudges": 1, "nudge_cap": 2, "turns": 2}, {},
         RateStep("nopic")),
        ("silent after the close: ask off-turn", {**n2, "silent": True}, {"his_turn": False}, RateStep("ask")),
        ("silent after the ask: re-ask off-turn", {**asked, "silent": True}, {"his_turn": False}, RateStep("reask")),
        ("silent after the re-ask: no-pic off-turn", {**asked, "asks": 2, "silent": True}, {"his_turn": False},
         RateStep("nopic")),
        ("silent N=5 still caps unprompted asks at 2", {**asked, "ask_cap": 5, "asks": 2, "silent": True},
         {"his_turn": False}, RateStep("nopic")),
        ("silent never nudges", {**asked, "nudge_cap": 2, "silent": True}, {"his_turn": False}, RateStep("reask")),
        ("silent with the haggle offer: offer off-turn", {**n2, "silent": True, "haggle": "offer"}, {"his_turn": False},
         RateStep("offer")),
        ("silent tease waits for his turn", {**n2, "silent": True, "haggle": "tease"}, {"his_turn": False},
         Skip("not_turn")),
        ("not silent, we spoke last: waits", {**asked, "turns": 2}, {"his_turn": False}, Skip("not_turn")),
        ("silent while paused", {**asked, "silent": True}, {"his_turn": False, "paused": True}, Skip("paused")),
        ("silent but listed", {**asked, "silent": True}, {"his_turn": False, "listed": True}, Skip("listed")),
        ("N=0 silent bit alone does nothing", {"ask_satisfied": True, "asks": 1, "silent": True}, {"his_turn": False},
         Skip("not_turn")),
    ]
    for name, rk, sk, want in rows:
        got = decide(replace(OK, rate=replace(R, **rk), **sk))
        assert got == want, (name, got, want)
    assert decide(replace(OK, his_turn=False, handoff=True, rate=replace(R, pic=True))) == RateStep("rate", True)
    assert decide(replace(OK, his_turn=False, opener_pending=True)) == Ask()
    assert decide(replace(OK, his_turn=False)) == Skip("not_turn")
    grad = {"listed": True, "graduation_listed": True, "rated_bot": True}
    bot_rows = [
        ({**grad}, None, Ask()),
        ({**grad, "fan_msg_n": 40}, None, Ask()),
        ({**grad}, replace(R, follow=True, pic=True), Ask()),
        ({**grad, "graduation_listed": False}, None, Skip("listed")),
        ({**grad, "his_turn": False}, None, Skip("not_turn")),
        ({**grad, "paused": True}, None, Skip("paused")),
        ({**grad, "content_payer": True}, None, Skip("spent")),
        ({"rated_bot": False, "fan_msg_n": 40}, None, Skip("too_long")),
    ]
    for sk, rate, want in bot_rows:
        assert decide(replace(OK, rate=rate, **sk)) == want, (sk, rate, want)


def case_fan_turns() -> None:
    rows = [([], 0), (["out"], 0), (["in"], 1), (["in", "in", "in"], 1), (["in", "out", "in"], 2),
            (["out", "in", "in", "out", "in", "out"], 2)]
    for dirs, want in rows:
        assert d.fan_turns(dirs) == want, (dirs, d.fan_turns(dirs))


def case_module_is_pure() -> None:
    tree = ast.parse(Path(d.__file__).read_text(encoding="utf-8"))
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert mods <= {"__future__", "dataclasses", "json", "typing"}, mods


_harness.run()
