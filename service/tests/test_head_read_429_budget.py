#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import time  # noqa: E402
import types  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import accounts as account_registry  # noqa: E402
import of_pacing  # noqa: E402
import relay_hooks  # noqa: E402
from of_client import OFAPIError  # noqa: E402

_harness.make_client()
import server  # noqa: E402

AID = "acc_head_429"
account_registry.get_account = lambda aid: {"id": aid, "nickname": aid}
account_registry.get_platform = lambda aid: "onlyfans"
of_pacing.JITTER_S, of_pacing.PAGE_GAP_S = 0.0, 0.0
of_pacing.READ_BUDGET_S = 6.0


class _Resp:
    status_code = 429
    text = '{"error":{"code":0,"message":"Too many requests"}}'


async def _open(priority: str, peek: bool = False, wall: float = 1_000 * of_pacing.CF_WINDOW_S + 100.0, answers=()):
    of_pacing._gates.clear()
    of_pacing._wall = lambda: wall
    reads: list[float] = []

    def get_messages(*_a, **_kw):
        reads.append(time.monotonic())
        answer = answers[len(reads) - 1] if len(reads) <= len(answers) else OFAPIError("429", response=_Resp())
        if isinstance(answer, BaseException):
            raise answer
        return answer

    client = types.SimpleNamespace(user_id=4242, get_messages=get_messages)
    req = types.SimpleNamespace(method="GET", headers={"x-account-id": AID, "x-priority": priority},
                                query_params={})
    clicks: list[int] = []
    token = server._request_ctx.set(req)
    t0 = time.monotonic()
    try:
        with (
            patch.object(server, "_current_aid", return_value=AID),
            patch.object(server, "_get_client", return_value=client),
            patch.object(relay_hooks, "fire_thread_click_read", lambda *a: clicks.append(1)),
        ):
            out = await server.get_messages(77, limit=30, order="desc", before_id=None, refresh=False, peek=peek)
        return out, reads, time.monotonic() - t0, clicks
    except HTTPException as e:
        return e, reads, time.monotonic() - t0, clicks
    finally:
        server._request_ctx.reset(token)


async def case_user_head_read_answers_named_429_fast():
    for peek in (False, True):
        e, reads, took, clicks = await _open("user", peek)
        assert e.status_code == 502 and e.detail["upstream_status"] == 429, e.detail
        assert len(reads) == 1, f"the fast path read OF {len(reads)} times"
        assert took < 1.5, f"user head read held {took:.1f}s under a sustained 429"
        assert not clicks, "a failed head read must not mark the chat read"


async def case_user_head_read_dispatches_once_before_the_window_rolls_over():
    e, reads, took, _ = await _open("user", wall=1_001 * of_pacing.CF_WINDOW_S - 1.0)
    assert e.detail["upstream_status"] == 429, e.detail
    assert len(reads) == 1, f"one relay request read OF {len(reads)} times near the window rollover"


async def case_background_head_read_waits_out_the_429_and_returns_the_200():
    page = {"list": [], "hasMore": False}
    out, reads, took, _ = await _open("background", peek=True, answers=[OFAPIError("429", response=_Resp()), page])
    assert out == page, out
    assert len(reads) == 2 and took >= of_pacing.COOLDOWNS_S[0] - 0.5, (len(reads), took)


_harness.run()
