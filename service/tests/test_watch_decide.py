#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

from datetime import datetime, timezone  # noqa: E402

import watch_decide as d  # noqa: E402
from unread_total_decide import DM, ECHO, READ, UNREAD, WINDOW  # noqa: E402

A, B, C = "a", "b", "c"
T0 = 1_800_000_000_000
F = frozenset


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")


def _row(fan: int, unread: bool, at: int, **kw) -> dict:
    return {"withUser": {"id": fan}, "unreadMessagesCount": 1 if unread else 0,
            "lastMessage": {"createdAt": _iso(at)}, **kw}


def case_states():
    ids = [A, B, C]
    rows = [
        ([], {A: d.NONE, B: d.NONE, C: d.NONE}, "no tabs"),
        ([("all", F({A, B}), False)], {A: d.OPEN, B: d.OPEN, C: d.NONE}, "all tab: its Creators on screen"),
        ([("model:" + A, F({A, B}), False)], {A: d.OPEN, B: d.BADGES, C: d.NONE},
         "model tab: focused on screen, the rest of the set only badges"),
        ([("model:" + C, F({A, B}), False)], {A: d.BADGES, B: d.BADGES, C: d.NONE},
         "focus outside the set shows nothing"),
        ([("badges", F({C}), False)], {A: d.NONE, B: d.NONE, C: d.BADGES}, "badges tab"),
        ([("money", F({C}), False)], {A: d.NONE, B: d.NONE, C: d.NONE}, "an idle tab (money scope) watches nothing"),
        ([("badges", F({A}), False), ("model:" + A, F({A}), False)], {A: d.OPEN, B: d.NONE, C: d.NONE},
         "open beats badges"),
        ([("model:" + A, F({A, B}), True), ("badges", F({C}), True)], {A: d.OPEN, B: d.NONE, C: d.NONE},
         "the asker's own tabs: only their on-screen Creator counts"),
        ([("all", F({A, B}), True)], {A: d.OPEN, B: d.OPEN, C: d.NONE}, "the asker's own All tab is on screen"),
        ([("model:" + A, F({A, B}), True), ("badges", F({B}), False)], {A: d.OPEN, B: d.BADGES, C: d.NONE},
         "someone else's badges still count"),
        ([("all", None, False)], {A: d.OPEN, B: d.OPEN, C: d.OPEN}, "anonymous all: every Creator"),
        ([("badges", None, False)], {A: d.BADGES, B: d.BADGES, C: d.BADGES}, "anonymous badges"),
        ([("model:" + B, None, False)], {A: d.NONE, B: d.OPEN, C: d.NONE},
         "anonymous model: sees() gives others nothing"),
        ([("all", F({"other"}), False)], {A: d.NONE, B: d.NONE, C: d.NONE}, "ids outside the asked set ignored"),
    ]
    for tabs, want, why in rows:
        got = d.states(tabs, ids)
        assert got == want, (why, got)


def case_waiting_since():
    asked = T0
    rows = [
        ([], {}, None, "empty window"),
        ([_row(1, False, T0 - 9_000)], {}, None, "read row waits for nobody"),
        ([_row(1, True, T0 - 9_000), _row(2, True, T0 - 3_000)], {}, T0 - 9_000, "oldest unread row"),
        ([_row(1, True, T0 - 9_000)], {1: {READ: T0 + 5}}, None, "read after the window clears it"),
        ([_row(1, True, T0 - 9_000)], {1: {ECHO: T0 + 5}}, None, "reply after the window clears it"),
        ([_row(1, True, T0 - 9_000)], {1: {READ: T0 - 50}}, T0 - 9_000, "arrival before the window read ignored"),
        ([_row(1, False, T0 - 99_000)], {1: {DM: T0 + 7}}, T0 + 7, "late DM starts the wait, not the old createdAt"),
        ([_row(1, False, T0 - 99_000)], {1: {UNREAD: T0 + 7}}, T0 + 7, "marked unread starts the wait"),
        ([_row(1, False, T0 - 99_000)], {1: {ECHO: T0 + 3, DM: T0 + 8}}, T0 + 8, "reply then DM: waits from the DM"),
        ([_row(1, False, T0 - 99_000)], {1: {DM: T0 + 3, READ: T0 + 8}}, None, "DM then read: nobody waits"),
        ([_row(1, True, T0 - 9_000)], {1: {DM: T0 + 7}}, T0 - 9_000, "already waiting: a later DM keeps the start"),
        ([_row(1, True, T0 - 9_000, canSendMessage=False)], {}, None, "unsendable chat never counts"),
        ([_row(1, True, T0 - 9_000), _row(1, True, T0 - 99_000)], {}, T0 - 9_000, "a fan counts once"),
        ([_row(1, True, T0 - 9_000, lastMessage={})], {}, None, "no createdAt: unknown start"),
    ]
    for window, events, want, why in rows:
        got = d.waiting_since(window, events, asked, frozenset())
        assert got == want, (why, got)
    assert d.waiting_since([_row(1, True, T0 - 9_000)], {}, asked, frozenset({1})) is None, "restricted fan"
    muted = _row(1, True, T0 - 9_000, isMutedNotifications=True)
    assert d.waiting_since([muted], {1: {DM: T0 + 7}}, asked, frozenset()) is None, "muted chat: OF leaves it out of unread"
    assert d.waiting_since([_row(1, False, T0)], {1: {DM: T0 + 7}}, None, frozenset()) is None, "no asked_at: no overlay"
    deep = [_row(100 + i, False, T0) for i in range(WINDOW)] + [_row(1, True, T0 - 9_000)]
    assert d.waiting_since(deep, {}, asked, frozenset()) is None, "past the badge window"


def case_unreached():
    owners = [("u1", A), ("u1", B), ("u2", C)]
    rows = [
        ([], [], {A, B, C}, "no chatters at all"),
        ([("c1", "u1")], [], {C}, "no grant rows under an owner: all its Creators"),
        ([("c1", "u1")], [("c1", "u1", A)], {B, C}, "grant rows restrict to listed Creators"),
        ([("c1", "u1"), ("c2", "u1")], [("c1", "u1", A)], {C}, "a second unrestricted chatter reaches B"),
        ([("c1", "u2")], [("c1", "u1", A)], {A, B}, "grant rows under another owner don't restrict u2"),
        ([("c1", "u1")], [("c1", "u1", "zz")], {A, B, C}, "Maddie: every chatter restricted away from her"),
    ]
    for links, grants, want, why in rows:
        got = d.unreached(owners, links, grants)
        assert got == want, (why, got)
    assert d.unreached([("u1", A), ("u2", A)], [("c1", "u2")], []) == set(), "any owner's chatter reaches"


_harness.run()
