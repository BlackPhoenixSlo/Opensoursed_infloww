#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import events_decide as ed  # noqa: E402

try:
    if __name__ == "__main__":
        raise ImportError
    import pytest
    table = pytest.mark.parametrize
except ImportError:
    def table(names, rows):
        def mark(fn):
            fn.rows = rows
            return fn
        return mark

A, B, C = "9201", "9202", "9301"
MINE = frozenset({A, B})
E = "ep"
OWNER = "owner-1"


def warmed(aid) -> dict:
    return {"creator_warmed": {"account_id": str(aid), "at": "2026-11-09T10:00:00Z"}, "__account_id": aid}


def tx(aid) -> dict:
    return {"transaction_recorded": {"fan_id": 7}, "__account_id": aid}


def bought(aid) -> dict:
    return {"purchase_notified": {"notif_id": "1", "fan_id": 7}, "__account_id": aid}


def toast(aid, *types: str) -> dict:
    return {"toasts": [{"id": i, "type": t, "text": "x"} for i, t in enumerate(types)], "__account_id": aid}


def sub(aid, sub_type: str = "new_subscriber", raw: str = "subscribed") -> dict:
    return {"toasts": [{"id": 1, "type": raw, "subType": sub_type, "text": "x"}], "__account_id": aid}


def replied(aid) -> dict:
    return {"chat_responded": {"fan_id": 7, "by": "", "at": 1}, "__account_id": aid}


def refreshed(aid) -> dict:
    return {"creator_refreshed": {"account_id": str(aid), "seq": 1}, "__account_id": aid}


def read(aid) -> dict:
    return {"chat_read_changed": {"fan_id": 7, "read": True}, "__account_id": aid}


def dm(aid) -> dict:
    return {"api2_chat_message": {"id": 1, "fromUser": {"id": 7}}, "__account_id": aid}


def queue_ev(aid, kind: str = "chat_queue_update") -> dict:
    return {kind: {"id": 7, "total": 42, "pending": 5}, "__account_id": aid}


def chat_tip(aid, fan=7) -> dict:
    return {"api2_chat_message": {"id": 1, "isTip": True, "tipAmount": 5, "fromUser": {"id": fan}}, "__account_id": aid}


@table("scope, accounts, event, wanted", [
    (f"model:{A}", MINE, warmed(B), True),
    (f"model:{A}", MINE, tx(B), True),
    (f"model:{A}", MINE, bought(B), True),
    (f"model:{A}", MINE, toast(B, "tip"), True),
    (f"model:{A}", MINE, toast(B, "tips"), True),
    (f"model:{A}", MINE, toast(B, "purchases"), True),
    (f"model:{A}", MINE, toast(B, "paided_message"), True),
    (f"model:{A}", MINE, toast(B, "favorited", "tip"), True),
    (f"model:{A}", MINE, warmed(int(B)), True),
    (f"model:{A}", MINE, replied(B), True),
    (f"model:{A}", MINE, replied(C), False),
    (f"model:{A}", None, replied(B), False),
    (f"model:{A}", MINE, refreshed(B), True),
    (f"model:{A}", MINE, refreshed(C), False),
    (f"model:{A}", None, refreshed(B), False),
    (f"model:{A}", MINE, warmed(C), False),
    (f"model:{A}", MINE, tx(C), False),
    (f"model:{A}", MINE, bought(C), False),
    (f"model:{A}", MINE, toast(C, "tip"), False),
    (f"model:{A}", None, warmed(B), False),
    (f"model:{A}", None, tx(B), False),
    (f"model:{A}", frozenset(), warmed(B), False),
    (f"model:{A}", MINE, dm(B), False),
    (f"model:{A}", MINE, toast(B, "favorited"), False),
    (f"model:{A}", MINE, toast(B, "subscribed", "commented"), False),
    (f"model:{A}", MINE, sub(B), True),
    (f"model:{A}", MINE, sub(B, "new_subscriber_trial"), True),
    (f"model:{A}", MINE, sub(B, raw="subscriber"), True),
    (f"model:{A}", MINE, sub(B, raw="Subscription"), True),
    (f"model:{A}", MINE, sub(B, "returning_subscriber"), False),
    (f"model:{A}", MINE, sub(C), False),
    (f"model:{A}", None, sub(B), False),
    (f"model:{A}", MINE, {"toasts": {"id": 1, "type": "tip"}, "__account_id": B}, False),
    (f"model:{A}", MINE, {"session_dead": {"dead": True}, "__account_id": B}, False),
    (f"model:{A}", MINE, {"chat_typing": {"fan_id": 7}, "__account_id": B}, False),
    (f"model:{A}", MINE, dm(A), True),
    (f"model:{A}", MINE, warmed(A), True),
    (f"model:{A}", MINE, queue_ev(B, "chat_queue_update"), True),
    (f"model:{A}", MINE, queue_ev(B, "chat_queue_finish"), True),
    (f"model:{A}", MINE, queue_ev(C, "chat_queue_update"), False),
    (f"model:{A}", None, queue_ev(B, "chat_queue_update"), False),
    ("badges", MINE, queue_ev(B, "chat_queue_update"), True),
    ("badges", MINE, queue_ev(B, "chat_queue_finish"), True),
    ("badges", MINE, queue_ev(C, "chat_queue_update"), False),
    ("money", MINE, queue_ev(A, "chat_queue_update"), False),
    ("money", MINE, queue_ev(A, "chat_queue_finish"), False),
    ("all", MINE, warmed(B), True),
    ("all", MINE, warmed(C), False),
    ("all", None, warmed(C), True),
    ("bogus", MINE, warmed(B), False),
    ("badges", MINE, refreshed(A), True),
    ("badges", MINE, refreshed(B), True),
    ("badges", MINE, read(B), True),
    ("badges", MINE, replied(B), True),
    ("badges", MINE, toast(B, "tip"), True),
    ("badges", MINE, refreshed(C), False),
    ("badges", MINE, read(C), False),
    ("badges", None, refreshed(C), True),
    ("badges", frozenset(), refreshed(B), False),
    ("badges", MINE, dm(A), False),
    ("badges", MINE, dm(B), False),
    ("badges", None, dm(C), False),
    ("badges", MINE, toast(B, "favorited"), False),
    ("badges", MINE, {"chat_typing": {"fan_id": 7}, "__account_id": A}, False),
    ("badges", MINE, {"session_dead": {"dead": True}, "__account_id": A}, False),
    ("badges", None, {"deploy_notice": {"at": 1}}, False),
    ("badges", MINE, {"creator_warmed": {"account_id": B}, "__agency": OWNER}, True),
    ("badges", MINE, {"creator_warmed": {"account_id": B}, "__agency": "owner-2"}, False),
    (f"model:{A}", MINE, {"creator_warmed": {"account_id": B}, "__agency": "owner-2"}, False),
    ("money", MINE, toast(A, "tip"), True),
    ("money", MINE, toast(B, "purchases"), True),
    ("money", MINE, toast(B, "subscribed"), True),
    ("money", MINE, toast(B, "subscriber"), True),
    ("money", MINE, toast(B, "Subscription"), True),
    ("money", MINE, chat_tip(A), True),
    ("money", MINE, chat_tip(C), False),
    ("money", MINE, chat_tip(A, fan=A), False),
    ("money", MINE, {"api2_chat_message": {"id": 1, "isTip": False, "fromUser": {"id": 7}}, "__account_id": A}, False),
    ("money", MINE, {"chat_bumped": {"fan_id": "7", "is_tip": True}, "__account_id": A}, True),
    ("money", MINE, toast(B, "favorited", "subscribed"), True),
    ("money", MINE, bought(B), True),
    ("money", None, bought(C), True),
    ("money", MINE, bought(C), False),
    ("money", MINE, toast(C, "tip"), False),
    ("money", frozenset(), toast(A, "tip"), False),
    ("money", MINE, toast(B, "favorited"), False),
    ("money", MINE, tx(A), False),
    ("money", MINE, warmed(A), False),
    ("money", MINE, refreshed(A), False),
    ("money", MINE, read(A), False),
    ("money", MINE, replied(A), False),
    ("money", MINE, dm(A), False),
    ("money", MINE, {"chat_bumped": {"fan_id": 7}, "__account_id": A}, False),
    ("money", MINE, {"chat_typing": {"fan_id": 7}, "__account_id": A}, False),
    ("money", None, {"deploy_notice": {"at": 1}}, False),
    ("money", MINE, {"sessions_revoked": {}, "__agency": OWNER}, True),
])
def test_any_scope(scope, accounts, event, wanted):
    assert ed.wants(scope, accounts, frozenset({OWNER}), event) is wanted, (scope, accounts, event)


def test_money_scope_replays_only_money_and_sees_a_lost_sub_toast():
    st = ed.Rings(E)
    for f in (dm(A), toast(A, "subscribed"), bought(A), warmed(A)):
        st = ed.decide_ring(st, ed.Published(f))
    out = ed.replay(st, f"{E}.0", lambda k: ed.sees("money", MINE, k), lambda f: ed.wants("money", MINE, frozenset(), f),
                    ed.Knobs(0, 0, 0), sees_any=lambda k: ed.sees("money", MINE, k, any_scope=True))
    emitted = [f for e in out if isinstance(e, ed.Emit) for f in e.frames]
    assert [ed.first_key(f) for f in emitted] == ["toasts", "purchase_notified"]
    for _ in range(ed.RING_MAX):
        st = ed.decide_ring(st, ed.Published(toast(A, "subscribed")))
    lost = ed.replay(st, f"{E}.1", lambda k: ed.sees("money", MINE, k), lambda f: ed.wants("money", MINE, frozenset(), f),
                     ed.Knobs(0, 0, 0), sees_any=lambda k: ed.sees("money", MINE, k, any_scope=True))
    assert isinstance(lost[0], ed.Resync)


def test_types():
    assert "creator_warmed" in ed.SSE_TYPES and "creator_refreshed" in ed.SSE_TYPES
    assert ed.ANY_SCOPE_TYPES == frozenset({"creator_warmed", "creator_refreshed", "chat_read_changed", "chat_restrict_changed",
                                         "chat_responded", "transaction_recorded", "purchase_notified", "toasts",
                                         "chat_bumped", "notif_counts_changed", "chat_queue_update", "chat_queue_finish"})
    assert ed.ANY_SCOPE_TYPES <= ed.SSE_TYPES
    assert not (ed.ANY_SCOPE_TYPES & ed.STATE_TYPES)


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            for row in getattr(fn, "rows", [()]):
                fn(*(row if isinstance(row, tuple) else (row,)))
                n += 1
    print(f"all {n} cases passed")
