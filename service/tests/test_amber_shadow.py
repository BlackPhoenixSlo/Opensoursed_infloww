#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # noqa: E401,E702
import _harness  # noqa: E402  (first: temp DB)

_harness.bootstrap()

import asyncio  # noqa: E402
import logging  # noqa: E402
import sqlite3  # noqa: E402
from datetime import UTC, datetime, timedelta  # noqa: E402

from sqlalchemy import event  # noqa: E402

import server  # noqa: E402,F401  (loads accounts_admin_api first)
import accounts_admin_api  # noqa: E402
import amber_shadow  # noqa: E402
from amber_shadow import Head  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, Chat, Fan, Message  # noqa: E402

A, ME = "8771", "8771"
OWED, UNREAD_DB, NO_HEAD, MUTED_DB, HIDDEN, OURS = 51, 52, 53, 54, 55, 56


def _row(fan: int, unread: int = 0, sender: int | None = None, muted: bool = False) -> dict:
    return {"withUser": {"id": fan}, "unreadMessagesCount": unread, "isMutedNotifications": muted,
            "lastMessage": {"id": fan * 10, "fromUser": {"id": sender or fan}}}


async def _seed() -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    async with get_session() as s:
        s.add(Account(id=A, nickname=A))
        for i, fan in enumerate((OWED, UNREAD_DB, NO_HEAD, MUTED_DB, HIDDEN, OURS)):
            s.add(Fan(account_id=A, fan_id=fan, is_muted=fan == MUTED_DB))
            s.add(Chat(account_id=A, fan_id=fan, last_message_id=fan * 10, last_message_at=now - timedelta(minutes=i),
                       unread_count=1 if fan == UNREAD_DB else 0, hidden_locally=fan == HIDDEN))
            if fan != NO_HEAD:
                s.add(Message(account_id=A, fan_id=fan, message_id=fan * 10, direction="out" if fan == OURS else "in",
                              created_at=now))
        await s.commit()

asyncio.run(_seed())


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


async def case_db_owed_is_the_owe_reply_rule():
    from automations._skiplist import OF_RESTRICTED_REASON
    from db.models import SkipList
    from owed_chats import owed_filter
    from sqlalchemy import select
    aid, now = "8773", datetime.utcnow()
    spec = {1: {}, 2: {"unread": 1}, 3: {"head": False}, 4: {"muted": True}, 5: {"direction": "out"},
            6: {"unsent": True}, 7: {"fan_row": False}, 8: {"restricted": True}, 9: {"tip": True},
            10: {"gone": True}, 11: {"days": 8}}
    async with get_session() as s:
        s.add(Account(id=aid, nickname=aid))
        for fan, o in spec.items():
            at = now - timedelta(days=o.get("days", 0), minutes=fan)
            if o.get("fan_row", True):
                s.add(Fan(account_id=aid, fan_id=fan, is_muted=o.get("muted", False),
                          of_gone_at=now if o.get("gone") else None))
            s.add(Chat(account_id=aid, fan_id=fan, last_message_id=fan * 10, last_message_at=at,
                       unread_count=o.get("unread", 0)))
            if o.get("head", True):
                s.add(Message(account_id=aid, fan_id=fan, message_id=fan * 10, direction=o.get("direction", "in"),
                              is_unsent=o.get("unsent", False), is_tip=o.get("tip", False), created_at=at))
            if o.get("restricted"):
                s.add(SkipList(account_id=aid, fan_id=fan, reason=OF_RESTRICTED_REASON))
        await s.commit()
    heads = await amber_shadow.db_heads(aid, now)
    db = await amber_shadow.db_owed(aid, [h.fan for h in heads], now)
    async with get_session() as s:
        shipped = set((await s.execute(owed_filter(select(Chat.fan_id).where(Chat.account_id == aid), now))).scalars())
    assert db == shipped == {1, 7}, (db, shipped)
    by = {h.fan: h for h in heads}
    assert (by[9].tip, by[10].gone, by[11].old) == (True, True, True) and not (by[1].tip or by[1].gone or by[1].old)


def case_reasons_name_each_gap():
    rows = [_row(1), _row(2), _row(3), _row(4, muted=True), _row(6), _row(9)]
    heads = [Head(1, 0, 99, "in", False, False), Head(2, 1, 20, "in", False, False), Head(3, 0, 30, None, None, None),
             Head(4, 0, 40, "in", False, False), Head(6, 0, 60, "in", True, False), Head(7, 0, 70, "in", False, False)]
    window, db = {1, 2, 3, 6, 9}, {4, 7}
    assert amber_shadow.reasons(rows, heads, window, db, None) == {
        1: "head_differs", 2: "unread_differs", 3: "db_head_missing", 4: "mute_differs", 6: "unsent",
        7: "window_not_top", 9: "db_not_top"}
    excluded = [Head(11, 0, 110, "in", False, False, tip=True), Head(12, 0, 120, "in", False, False, gone=True),
                Head(13, 0, 130, "in", False, False, old=True)]
    assert amber_shadow.reasons([_row(11), _row(12), _row(13)], excluded, {11, 12, 13}, set(), None) == {
        11: "tip", 12: "gone", 13: "old"}
    assert amber_shadow.reasons([_row(1)], [Head(1, 0, 10, "in", False, False)], set(), {1}, {1}) == {1: "unread_view"}


async def case_compare_logs_per_fan_gaps():
    h = _Lines()
    lg = logging.getLogger("of-relay.amber_shadow")
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    try:
        await _compare_logs(h.lines)
    finally:
        lg.removeHandler(h)


async def _compare_logs(log_lines):
    rows = [_row(f) for f in (OWED, UNREAD_DB, NO_HEAD, MUTED_DB, HIDDEN)] + [_row(OURS, sender=int(ME))]
    await amber_shadow.compare(A, (rows, ME, frozenset({HIDDEN}), None))
    assert amber_shadow._tally[A] == {"compares": 1, "diff": 1}, amber_shadow._tally[A]
    diff = [m for m in log_lines if m.startswith("amber_shadow_diff")]
    assert diff == [f"amber_shadow_diff account={A} window=4 db=1 missing=1 "
                    f"fans={UNREAD_DB}:unread_differs,{NO_HEAD}:db_head_missing,{MUTED_DB}:mute_differs"], diff
    log_lines.clear()
    rows = [_row(OWED), _row(UNREAD_DB, unread=1), _row(NO_HEAD, sender=int(ME)), _row(MUTED_DB, muted=True)]
    await amber_shadow.compare(A, (rows, ME, frozenset(), None))
    assert amber_shadow._tally[A] == {"compares": 2, "diff": 1, "agree": 1} and not log_lines, (
        amber_shadow._tally[A], log_lines)
    amber_shadow._tally.pop(A)


async def case_heads_query_walks_the_recent_index():
    captured = []

    def _cap(_conn, _cur, stmt, params, _ctx, _many):
        if "FROM chats" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        heads = await amber_shadow.db_heads(A, datetime.utcnow())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)
    assert [h.fan for h in heads] == [OWED, UNREAD_DB, NO_HEAD, MUTED_DB, OURS], heads
    con = sqlite3.connect(str(_harness.DB_PATH))
    try:
        plan = [r[3] for r in con.execute(f"EXPLAIN QUERY PLAN {captured[0][0]}", tuple(captured[0][1])).fetchall()]
    finally:
        con.close()
    assert any("ix_chats_account_last_msg" in p for p in plan) and not any("TEMP B-TREE" in p for p in plan), plan


async def case_amber_set_marks_and_loop_compares():
    aid = "8772"
    accounts_admin_api._amber_ctx[aid] = (aid, frozenset())
    seen = []
    orig = amber_shadow.compare

    async def _compare(a, inputs):
        seen.append((a, [r["withUser"]["id"] for r in inputs[0]]))

    amber_shadow.compare = _compare
    try:
        accounts_admin_api._amber_set(aid, {"list": [_row(OWED)]})
        assert aid in amber_shadow._dirty
        await amber_shadow.tick()
        assert aid not in amber_shadow._dirty and seen == [], ("no held window now: nothing to compare", seen)
        amber_shadow.mark(aid, lambda: ([_row(OWED)], aid, frozenset(), None))
        await amber_shadow.tick()
        assert seen == [(aid, [OWED])], seen
    finally:
        amber_shadow.compare = orig
        accounts_admin_api._amber_ctx.pop(aid, None)


async def case_failing_inputs_never_stop_the_shadow():
    seen = []
    orig = amber_shadow.compare

    async def _compare(a, inputs):
        seen.append(a)

    def boom():
        raise RuntimeError("held window gone")
    amber_shadow.compare = _compare
    try:
        amber_shadow.mark("8774", boom)
        amber_shadow.mark("8775", lambda: ([_row(OWED)], "8775", frozenset(), None))
        await amber_shadow.tick()
        assert seen == ["8775"] and not amber_shadow._dirty, (seen, amber_shadow._dirty)
    finally:
        amber_shadow.compare = orig


_harness.run()
