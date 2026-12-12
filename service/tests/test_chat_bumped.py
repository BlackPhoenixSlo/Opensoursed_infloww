#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
from contextlib import aclosing, contextmanager  # noqa: E402

from starlette.requests import Request  # noqa: E402

import accounts  # noqa: E402
import server  # noqa: E402,F401 — loads accounts_admin_api
import accounts_admin_api  # noqa: E402
import events  # noqa: E402
import events_decide as ed  # noqa: E402
import events_wire as ew  # noqa: E402
import split_inbox  # noqa: E402

A, B = "9701", "9702"
OWNER = "owner-b"
BOUND = "ch-bound"


def dm(aid: str, fan: int, mid: int = 1, **msg) -> dict:
    return {"api2_chat_message": {"id": mid, "fromUser": {"id": fan}, "text": "hi", **msg}, "__account_id": aid}


def out(aid: str) -> dict:
    return {"api2_chat_message": {"id": 2, "fromUser": {"id": int(aid)}, "text": "yo"}, "__account_id": aid}


def bumped(fan: int, mid: int = 1, was=None, aid: str = A, at: str | None = None) -> dict:
    return {"chat_bumped": {"fan_id": str(fan), "message_id": str(mid), "was_unread": was, "created_at": at},
            "__account_id": aid}


@contextmanager
def _clean(watchers=frozenset(), restricted: dict | None = None):
    old = (accounts.is_watcher, dict(accounts_admin_api._amber_ctx))
    accounts.is_watcher = lambda aid: aid in watchers
    accounts_admin_api._amber_ctx.clear()
    for aid, ids in (restricted or {}).items():
        accounts_admin_api._amber_ctx[aid] = ("me", frozenset(ids))
    events._subs.clear()
    events._ring = ed.Rings(events._EPOCH)
    events._bumped.clear()
    try:
        yield
    finally:
        accounts.is_watcher = old[0]
        accounts_admin_api._amber_ctx.clear()
        accounts_admin_api._amber_ctx.update(old[1])
        events._subs.clear()
        split_inbox._configs.pop(A, None)


@contextmanager
def _logged():
    import logging
    lines: list[str] = []

    class _H(logging.Handler):
        def emit(self, record):
            if record.getMessage().startswith("chat_bumped"):
                lines.append(record.getMessage())
    h = _H(level=logging.INFO)
    old = events.log.level
    events.log.addHandler(h)
    events.log.setLevel(logging.INFO)
    try:
        yield lines
    finally:
        events.log.removeHandler(h)
        events.log.setLevel(old)


def _got(sub) -> list[dict]:
    out_ = []
    while not sub.q.empty():
        item = sub.q.get_nowait()
        out_.extend({k: v for k, v in f.items() if k != "__st"} for f in (item if isinstance(item, events._Batch) else [item]))
    return out_


def _bumps(sub) -> list[dict]:
    return [f for f in _got(sub) if "chat_bumped" in f]


def case_bump_frame_table():
    row = lambda unread, **kw: {"withUser": {"id": 5}, "unreadMessagesCount": unread, **kw}
    rows = [
        (dm(A, 5), None, frozenset(), bumped(5, was=None)),
        (dm(A, 5), row(0), frozenset(), bumped(5, was=False)),
        (dm(A, 5), row(2), frozenset(), bumped(5, was=True)),
        (dm(A, 5, createdAt="2026-12-09T12:00:00+00:00"), None, frozenset(),
         bumped(5, at="2026-12-09T12:00:00+00:00")),
        (dm(A, 5, createdAt=""), None, frozenset(), bumped(5)),
        (dm(A, 5, createdAt=1765281600), None, frozenset(), bumped(5)),
        (dm(A, 5), ed.InboxRowUnpatched.VALUE, frozenset(), bumped(5, was=None)),
        (dm(A, 5), None, frozenset({5}), None),
        (dm(A, 5), row(0, canSendMessage=False), frozenset(), None),
        (dm(A, 5, isTip=True), None, frozenset(),
         {"chat_bumped": {**bumped(5)["chat_bumped"], "is_tip": True}, "__account_id": A}),
        (out(A), None, frozenset(), None),
        ({"chat_typing": {"fan_id": 5}, "__account_id": A}, None, frozenset(), None),
    ]
    for event, prior, restricted, want in rows:
        assert ed.bump_frame(A, event, prior, restricted) == want, (event, prior, restricted)
    assert ed.bump_frame(None, dm(A, 5), None) is None


async def case_owner_gets_one_bump_on_every_stream_kind_and_no_ring_entry():
    with _clean():
        badges = events._register("badges", frozenset({A, B}), frozenset({OWNER}))
        model = events._register(f"model:{B}", frozenset({A, B}), frozenset({OWNER}))
        everything = events._register("all", frozenset({A, B}), frozenset({OWNER}))
        other = events._register("badges", frozenset({B}), frozenset({OWNER}))
        seq = events._ring.seq
        with _logged() as lines:
            events.bump_inbound(A, dm(A, 6), None)
        assert lines == [f"chat_bumped account={A} subs=3"], lines
        assert events._ring.seq == seq, "a bump is no ring entry: no replay, no seq a chatter could count"
        for sub in (badges, model, everything):
            assert _bumps(sub) == [bumped(6)], sub.scope
        assert _bumps(other) == [], "not this session's Creator"


async def case_watcher_and_restricted_fan_send_nothing():
    with _clean(watchers=frozenset({A}), restricted={B: {7}}):
        sub = events._register("badges", frozenset({A, B}), frozenset({OWNER}))
        events.bump_inbound(A, dm(A, 6), None)
        events.bump_inbound(B, dm(B, 7), None)
        events.bump_inbound(B, dm(B, 8), None)
        assert _bumps(sub) == [bumped(8, aid=B)]


async def case_bound_chatter_gets_own_group_bump_only_and_owner_gets_both():
    with _clean():
        split_inbox.remember(A, {"group_count": 2, "assignments": {}, "chatter_groups": {BOUND: 2}})
        subs = {s: events._register(s, frozenset({A}), frozenset({OWNER}), chatter=BOUND)
                for s in ("badges", f"model:{A}", "all")}
        owner = events._register("badges", frozenset({A}), frozenset({OWNER}))
        free = events._register("badges", frozenset({A}), frozenset({OWNER}), chatter="ch-free")
        seq = events._ring.seq
        events.bump_inbound(A, dm(A, 5), None)
        events.bump_inbound(A, dm(A, 6, mid=2), None)
        for scope, sub in subs.items():
            assert _bumps(sub) == [bumped(5)], (scope, "odd fan = group 2 only")
        assert _bumps(owner) == [bumped(5), bumped(6, mid=2)]
        assert _bumps(free) == [bumped(5), bumped(6, mid=2)]
        assert events._ring.seq == seq, "an other-group bump leaves no seq gap either"


async def case_chatter_without_a_cached_split_config_gets_no_bump():
    with _clean():
        split_inbox._configs.pop(A, None)
        chatter = events._register("badges", frozenset({A}), frozenset({OWNER}), chatter=BOUND)
        owner = events._register("badges", frozenset({A}), frozenset({OWNER}))
        events.bump_inbound(A, dm(A, 5), None)
        assert _bumps(chatter) == [], "a miss could hide a binding: deny"
        assert _bumps(owner) == [bumped(5)]


async def case_handle_event_sends_the_bump_before_the_dm():
    with _clean():
        sub = events._register("all", frozenset({A}), frozenset({OWNER}))
        await events.handle_event(dm(A, 5, mid=41))
        kinds = [ed.first_key(f) for f in _got(sub)]
        assert kinds[:2] == ["chat_bumped", "api2_chat_message"], kinds


async def case_reply_body_is_omitted_from_live_and_replayed_badges():
    with _clean():
        ids = frozenset({A})
        body = {"fan_id": 7, "by": "staff", "at": 1, "message": {"text": "private reply"}}
        reply = {"chat_responded": body, "__account_id": A}
        async def receive():
            return {"type": "http.request"}

        req = Request({"type": "http"}, receive)
        for scope in ("badges", f"model:{A}", "all"):
            expected = {k: v for k, v in body.items() if scope != "badges" or k != "message"}
            async with aclosing(events.sse_stream(req, scope, accounts=ids, readable=ids)) as stream:
                for _ in range(3):
                    await anext(stream)
                cursor = ed.head_id(events._ring)
                events.publish(reply)
                live = await asyncio.wait_for(anext(stream), 1)
            async with aclosing(events.sse_stream(req, scope, accounts=ids, readable=ids,
                                                  last_event_id=cursor)) as stream:
                await anext(stream)
                replayed = await anext(stream)
            for frame in (live, replayed):
                assert json.loads(frame.split(b"data: ", 1)[1])["chat_responded"] == expected


def case_batch_with_a_bump_last_keeps_the_last_ring_id():
    a = ew.Frame({"chat_typing": {"fan_id": 1}, "__account_id": A})
    a.eid = "e.5"
    b = ew.Frame(bumped(5))
    b.eid = None
    raw = ew.sse_out([a, b]).decode()
    assert raw.startswith("id: e.5\n"), raw
    members = json.loads(raw.split("data: ", 1)[1])
    assert [m["id"] for m in members] == ["e.5", ""]
    single = ew.sse_out([b]).decode()
    assert not single.startswith("id:"), "a lone bump moves no cursor"


_harness.run()
