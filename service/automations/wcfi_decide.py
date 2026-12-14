"""
service/automations/wcfi_decide.py — welcome_chatter_for_info's per-fan eligibility
verdict, pure.

`run()` reads everything a gate needs into a `FanSnapshot` (stop-lists, the turn,
the Fan row's flags, the payer set, the gather state) and asks `decide(snap)`
per fan through this MODULE (`wcfi_decide.decide`), so a test or slop fault can
swap it. The effects stay in `run()`: the counters (`STAT`), the turn-handoff rewrite
(`handoff_admitted`) and `_skip_and_collect` for a durable skip. No I/O, no DB import.

Precedence (first match wins) — the order the loop has always checked:

  1. listed       blacklist / skip_list                               (even forced)
  2. mid_funnel   reply_mass_funnel owns him                          (not forced)
     RateStep     in the rate step and he bought / it expired → graduate, any turn
  3. not_turn     we spoke last and no welcome handoff admits him     (even forced;
                  a rated fan's discount and a silent fan's pic ask / no-pic discount still go out)
  4. paused       automation_paused_until in the future               (even forced)
  5. muted        a muted creator we follow — HARD                    (even forced)
     RateStep     in the rate step (after the closing PPV): `rate_action`
  -- below: not forced and a Fan row exists --
  6. spam         promo-spam; REVERSIBLE, no skip_list write
  7. spent        bought content                                      → durable
  8. too_long     runaway cutoff, gather not done, no closing PPV due → durable
     ClosePpv     the same cutoff with the closing PPV set and not yet sent, or an early_ask close (checked first)
  9. Ask          everyone else: a candidate this tick

Also two pure reads for `_turn`: `asked_topics` (fans.questions_asked, once per fan)
and `msg_id_of` (the id in OF's send response, once per send).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

OPENER_KEY = "_welcome_opener"

Due = Literal["tease", "close"] | None
CloseReason = Literal["too_long", "early_ask", "info"]
HaggleArm = Literal["offer", "tease"]
HaggleStep = HaggleArm | None
RateAction = Literal["graduate", "finish", "rate", "rerate", "offer", "tease", "nudge", "ask", "reask", "nopic",
                     "chat"]
QUIET_STEPS: frozenset[RateAction] = frozenset({"ask", "offer", "reask", "nopic"})
DISCOUNT_STEPS: frozenset[RateAction] = frozenset({"offer", "tease", "nudge"})
MONEY_STEPS: frozenset[RateAction] = DISCOUNT_STEPS | {"ask", "reask", "nopic"}
Reason = Literal["listed", "mid_funnel", "not_turn", "paused", "muted", "spam", "spent",
                 "too_long"]
DURABLE: frozenset[Reason] = frozenset({"spent", "too_long"})  # run() writes skip_list
# reason -> the run's stats_json counter it bumps
STAT: dict[Reason, str] = {
    "listed": "skipped_listed", "mid_funnel": "skipped_listed", "paused": "skipped_listed",
    "not_turn": "skipped_not_turn", "muted": "skipped_muted_creator", "spam": "skipped_spam",
    "spent": "newly_skiplisted", "too_long": "newly_skiplisted",
}
# every counter run() reports (stats_json order), all present at 0
COUNTERS = ("skipped_listed", "skipped_not_turn", "turn_handoffs", "skipped_spam",
            "skipped_muted_creator", "newly_skiplisted")


@dataclass(frozen=True)
class RateSnap:
    bought: bool
    expired: bool
    discount_pending: bool
    ask_satisfied: bool
    pic: bool
    turns: int
    after: int
    follow: bool = False
    pending: bool = False
    haggle: HaggleStep = None
    nudges: int = 0
    nudge_cap: int = 0
    asks: int = 0
    ask_cap: int = 0
    silent: bool = False
    hold: frozenset[RateAction] = frozenset()


@dataclass(frozen=True)
class FanSnapshot:
    listed: bool                # blacklist (global) or this account's skip_list
    mid_funnel: bool            # pending funnel_state under one of this account's mass runs
    forced: bool                # in the payload's force_ids
    his_turn: bool              # the fan spoke last (`last_dir == "in"`)
    handoff: bool               # send_welcome's turn handoff admits him (TurnHandoff.admit)
    has_fan_row: bool           # a Fan row exists (gates 6-8 need one)
    paused: bool                # automation_paused_until > now
    muted_creator: bool         # should_skip_muted_creator(fan)
    promo_spam: bool            # in load_promo_spam_ids
    content_payer: bool         # in content_payer_fans (a tip or a PPV unlock)
    gather_done: bool           # _gather_done(fan, questions_asked)
    fan_msg_n: int              # his substantive inbound count
    max_fan_messages: int       # the runaway cutoff
    closing_due: bool           # a closing PPV is set AND he has not had it (gather_close_at)
    graduation_listed: bool
    rate: RateSnap | None = None
    opener_pending: bool = False
    rated_bot: bool = False
    minor: bool = False
    bot_quiet: bool = False
    early: Due = None
    early_n: int | None = None
    replies: int = 0
    warmup: int = 0
    content_ask: bool = False


# Every verdict carries `handoff_admitted`: True iff he passed listed / mid_funnel with
# a handoff — run() then rewrites the candidate to his words and counts turn_handoffs.
@dataclass(frozen=True)
class Skip:
    reason: Reason
    handoff_admitted: bool = False

    @property
    def durable(self) -> bool:  # True → run() writes the skip_list row (_skip_and_collect)
        return self.reason in DURABLE


@dataclass(frozen=True)
class ClosePpv:
    """The runaway cut, deferred to the send loop (under the fan lease) so his last
    message from this lane is the closing PPV; `reason` lands there."""
    reason: CloseReason
    msg_n: int
    handoff_admitted: bool = False


@dataclass(frozen=True)
class Ask:
    """A candidate: the turn loop generates (and maybe graduates) under the lease."""
    handoff_admitted: bool = False
    tease: bool = False


@dataclass(frozen=True)
class RateStep:
    action: RateAction
    handoff_admitted: bool = False


Verdict = Skip | ClosePpv | RateStep | Ask


def past_cutoff(gather_done: bool, fan_msg_n: int, max_fan_messages: int) -> bool:
    return not gather_done and fan_msg_n >= max_fan_messages


def nudge_open(nudges: int, nudge_cap: int, asks: int, ask_cap: int) -> bool:
    return nudges < nudge_cap and not (ask_cap > 0 and asks >= ask_cap)


def rate_action(r: RateSnap) -> RateAction:
    a = _rate_action(r)
    return "chat" if a in r.hold else a


def _rate_action(r: RateSnap) -> RateAction:
    if r.follow:
        return "rerate"
    if r.bought or r.expired:
        return "graduate"
    if r.discount_pending:
        return "finish"
    if r.pic or r.pending:
        return "rate"
    if r.haggle and not r.ask_satisfied:
        return r.haggle
    nopic = r.ask_cap > 0 and r.asks > 0
    if r.ask_satisfied and not r.silent and nudge_open(r.nudges, r.nudge_cap, r.asks, r.ask_cap):
        return "nudge"
    if nopic and (r.turns >= r.after or r.silent):
        return "reask" if r.asks < (min(r.ask_cap, 2) if r.silent else r.ask_cap) else "nopic"
    if r.ask_cap > 0 and r.silent and not r.ask_satisfied:
        return "ask"
    if r.turns >= r.after:
        return "graduate" if r.ask_satisfied else "ask"
    return "chat"


def fan_turns(dirs) -> int:
    n, prev = 0, ""
    for d in dirs:
        if d == "in" and prev != "in":
            n += 1
        prev = d
    return n


def quiet_due(r: RateSnap | None) -> bool:
    return r is not None and r.silent and rate_action(r) in QUIET_STEPS


def decide(snap: FanSnapshot) -> Verdict:
    r = snap.rate
    bot = snap.rated_bot and (snap.graduation_listed or not snap.listed) or snap.minor and snap.graduation_listed
    if snap.listed and not bot and not (snap.graduation_listed and r is not None and r.follow):
        return Skip("listed")
    if snap.mid_funnel and not snap.forced:
        return Skip("mid_funnel")
    if r is not None and (r.bought or r.expired):
        return RateStep("graduate")
    h = snap.handoff
    replay = snap.opener_pending or r is not None and r.pending
    if not h and not snap.his_turn and not replay and not (r is not None and r.discount_pending) and not quiet_due(r) \
            and not (bot and snap.bot_quiet):
        return Skip("not_turn")
    if snap.paused:
        return Skip("paused", h)
    if snap.muted_creator:
        return Skip("muted", h)
    if r is not None and not bot:
        return RateStep(rate_action(r), h)
    if not snap.forced and snap.has_fan_row:
        if snap.promo_spam:
            return Skip("spam", h)
        if snap.content_payer:
            return Skip("spent", h)
        if bot:
            return Ask(h)
        if snap.early == "close":
            return ClosePpv("early_ask", snap.early_n, h)
        if past_cutoff(snap.gather_done, snap.fan_msg_n, snap.max_fan_messages):
            if snap.closing_due:
                if snap.replies < snap.warmup and not snap.content_ask:
                    return Ask(h)
                return ClosePpv("too_long", snap.max_fan_messages, h)
            return Skip("too_long", h)
        if snap.early == "tease":
            return Ask(h, tease=True)
    return Ask(h)


def asked_topics(f) -> set:
    """The topics already asked of him (`fans.questions_asked`, a JSON list); an
    unreadable value counts as nothing asked."""
    try:
        return set(json.loads(f.questions_asked or "[]"))
    except Exception:
        return set()


def msg_id_of(result):
    """The id OF gave the message (its send response dict), or None."""
    return result.get("id") if isinstance(result, dict) else None
