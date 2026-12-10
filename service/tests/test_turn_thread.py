#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from automations import reply_mass_funnel as funnel  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._turn_thread import turn_thread  # noqa: E402
from automations.full_ai_writers import thread_lines  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message  # noqa: E402

_T0 = datetime(2026, 12, 1, 12, 0, 0)

REPLAN = [("in", "hi"), ("out", "heyy"), ("out", "whats up"), ("in", "wait"), ("in", "im 29")]
REPLAN_TEXT = ("FAN: hi\n"
               "YOU (already sent): heyy\n"
               "YOU (already sent): whats up\n"
               "FAN (he said meanwhile): wait / im 29")


def case_plain_thread():
    got = turn_thread([("out", "hey"), ("in", "hi"), ("out", "how r u")])
    assert got == "YOU: hey\nFAN: hi\nYOU: how r u", got


def case_fan_burst_grouped():
    got = turn_thread([("out", "hey"), ("out", "miss u"), ("in", "hi"), ("in", ""), ("in", "u there?"),
                       ("out", "yes"), ("in", "ok")])
    assert got == "YOU: hey\nYOU: miss u\nFAN: hi / u there?\nYOU: yes\nFAN: ok", got


def case_replan_marks_already_sent_and_meanwhile():
    got = turn_thread(REPLAN, already_sent={1, 2}, replan_from=1)
    assert got == REPLAN_TEXT, got


def case_no_sent_no_marks():
    got = turn_thread(REPLAN)
    assert got == "FAN: hi\nYOU: heyy\nYOU: whats up\nFAN: wait / im 29", got


def case_replan_boundary_survives_clipped_sent_row():
    got = turn_thread([("in", "wait"), ("in", "im 29")], replan_from=-1)
    assert got == "FAN (he said meanwhile): wait / im 29", got


def case_textless_outbound_splits_fan_turns():
    got = turn_thread([("in", "hi"), ("out", ""), ("in", "u there?")])
    assert got == "FAN: hi\nFAN: u there?", got


async def _seed(aid: str, fan: int, rows: list[tuple[str, str, bool]]) -> list[int]:
    ids = []
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        for i, (d, body, unsent) in enumerate(rows):
            mid = fan * 1000 + i
            ids.append(mid)
            s.add(Message(account_id=aid, fan_id=fan, message_id=mid, direction=d, body=body,
                          is_unsent=unsent, created_at=_T0 + timedelta(minutes=i)))
    return ids


async def case_welcome_replan_prompt():
    aid, fan = "tt_wc", 4101
    ids = await _seed(aid, fan, [("in", "hi", False), ("out", "heyy", False), ("out", "whats up", False),
                                 ("in", "wait", False), ("in", "my ex lol", True), ("in", "im 29", False)])
    c = (await wc._gather(aid, {fan}, landed_ids={ids[1], ids[2]}))[fan]
    msgs, _ = wc._build_messages("persona", Fan(account_id=aid, fan_id=fan), c, set())
    user = msgs[1]["content"]
    assert f"Recent conversation (oldest→newest):\n{REPLAN_TEXT}\n\n" in user, user
    assert "my ex" not in user, user


async def case_welcome_replan_tail_clips_sent_row():
    aid, fan = "tt_wc", 4103
    ids = await _seed(aid, fan, [("in", "hi", False), ("out", "heyy", False), ("in", "wait", False),
                                 ("in", "im 29", False)])
    c = (await wc._gather(aid, {fan}, landed_ids={ids[1]}))[fan]
    msgs, _ = wc._build_messages("persona", Fan(account_id=aid, fan_id=fan), c, set(), history_tail=2)
    assert "oldest→newest):\nFAN (he said meanwhile): wait / im 29\n\n" in msgs[1]["content"], msgs[1]["content"]


async def case_welcome_plain_prompt_groups_burst():
    aid, fan = "tt_wc", 4102
    await _seed(aid, fan, [("out", "hey", False), ("in", "hi", False), ("in", "u there?", False)])
    c = (await wc._gather(aid, {fan}))[fan]
    msgs, _ = wc._build_messages("persona", Fan(account_id=aid, fan_id=fan), c, set())
    assert "oldest→newest):\nYOU: hey\nFAN: hi / u there?\n\n" in msgs[1]["content"], msgs[1]["content"]


async def case_funnel_history_groups_and_drops_unsent():
    aid, fan = "tt_mf", 4201
    await _seed(aid, fan, [("out", "<p>hey</p>", False), ("in", "hi", False), ("in", "my ex lol", True),
                           ("in", "u there?", False)])
    got = await funnel._history_block(aid, fan)
    assert got == "YOU: hey\nFAN: hi / u there?", got


def case_full_ai_thread_lines_groups_burst():
    def m(d, body):
        return SimpleNamespace(direction=d, body=body, photo_read=None, media_count=0, raw_json=None)
    got = thread_lines([m("out", "hey"), m("in", "hi"), m("in", "u there?"), m("out", "yes")])
    assert got == "YOU: hey\nFAN: hi / u there?\nYOU: yes", got


_harness.run()
