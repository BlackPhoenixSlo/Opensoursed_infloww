#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import _send_kill_cell as kc  # noqa: E402
import accounts  # noqa: E402
import of_pacing  # noqa: E402
import send_ops  # noqa: E402
import send_order  # noqa: E402
import server  # noqa: E402

accounts.get_account = lambda aid: {"id": aid, "nickname": aid}
accounts.get_platform = lambda aid: "onlyfans"
_fans = iter(range(78001, 79000))

asyncio.run(kc._seed())
send_ops.install(kc.SYNC_URL)


def _held(gate: threading.Event):
    def step(fake, url, body):
        gate.wait(10)
        return kc.accept(fake, url, body)
    return step


def _refused(fake, url, body):
    return kc.Resp(400, {"error": {"code": 0, "message": "User is not subscribed"}}, url)


async def _send(fan: int, op: str, after: str | None = None, *, gone: asyncio.Event | None = None, **fields):
    headers = [(b"content-type", b"application/json"), (b"x-account-id", kc.AID.encode()), (b"x-op-id", op.encode()),
               *([(b"x-after-op", after.encode())] if after else [])]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": f"/api/of/v2/chats/{fan}/messages", "raw_path": b"", "query_string": b"", "root_path": "",
             "headers": headers, "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}
    body = [{"type": "http.request", "body": json.dumps({"text": op, **fields}).encode(), "more_body": False}]
    out: list[dict] = []

    async def receive():
        if body:
            return body.pop()
        await (gone or asyncio.Event()).wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        out.append(msg)

    await server.app(scope, receive, send)
    start = next(m for m in out if m["type"] == "http.response.start")
    raw = b"".join(m.get("body", b"") for m in out if m["type"] == "http.response.body")
    detail = json.loads(raw)
    _heard.append(dict(start["headers"]).get(b"x-after-op"))
    return start["status"], detail.get("detail", detail) if start["status"] != 200 else detail


_heard: list = []


@contextlib.contextmanager
def _of(http: kc.FakeHttp):
    with kc.cells(), kc.environment(ALLOW_ANONYMOUS_ADMIN="1"), \
            patch.object(server, "_load_client", return_value=kc.client(http)):
        yield


def _posted(http: kc.FakeHttp) -> list:
    return [body.get("giphyId") or body.get("text") for method, _path, body in http.calls if method == "POST"]


async def _until(check, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out waiting")


async def _timed(coro, limit: float):
    t0 = asyncio.get_running_loop().time()
    out = await asyncio.wait_for(coro, limit)
    return out, asyncio.get_running_loop().time() - t0


async def case_a_waiter_whose_client_left_never_reaches_of_and_writes_no_row():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate))
    with _of(http):
        first = asyncio.create_task(_send(fan, "stall1"))
        await _until(lambda: len(http.calls) == 1)
        left = asyncio.Event()
        second = asyncio.create_task(_send(fan, "gone2", "stall1", gone=left))
        await asyncio.sleep(0.3)
        left.set()
        s2, d2 = await asyncio.wait_for(second, 2)
        on_wire = len(http.calls)
        gate.set()
        s1, _ = await first
    assert on_wire == 1, ("the second send went out beside a stalled first", http.calls)
    assert _heard[-2:] == [b"1", b"1"], _heard
    assert s1 == 200 and (s2, d2) == (499, {"error": "client_gone"}), (s1, s2, d2)
    assert kc.row(fan, "gone2") is None and len(http.calls) == 1, (kc.row(fan, "gone2"), http.calls)


async def case_a_waiter_past_its_send_window_stops_waiting_and_goes_out_unsent():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate))
    with _of(http):
        first = asyncio.create_task(_send(fan, "slow1"))
        await _until(lambda: len(http.calls) == 1)
        with patch.object(of_pacing, "SEND_BUDGET_S", 0.3):
            (s2, d2), took = await _timed(_send(fan, "late2", "slow1"), 5)
        gate.set()
        s1, _ = await first
    assert s1 == 200 and s2 == 504 and took < 1, (s1, s2, d2, took)
    assert kc.row(fan, "late2")["attempts"] == 0 and len(http.calls) == 1, (kc.row(fan, "late2"), http.calls)


async def case_a_previous_stuck_on_the_wire_holds_the_next_only_the_cap():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate), kc.accept)
    with _of(http), patch.object(send_order, "WAIT_S", 0.5):
        first = asyncio.create_task(_send(fan, "stuck1"))
        await _until(lambda: len(http.calls) == 1)
        (s2, _), took = await _timed(_send(fan, "next2", "stuck1"), 3)
        gate.set()
        s1, _ = await first
    assert s1 == s2 == 200 and 0.3 <= took < 0.9, (s1, s2, took)


async def case_a_previous_on_the_wire_past_the_cap_holds_the_next_not_at_all():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate), kc.accept)
    with _of(http), patch.object(send_order, "WAIT_S", 0.5):
        first = asyncio.create_task(_send(fan, "long1"))
        await _until(lambda: len(http.calls) == 1)
        await asyncio.sleep(0.6)
        (s2, _), took = await _timed(_send(fan, "next2", "long1"), 3)
        gate.set()
        s1, _ = await first
    assert s1 == s2 == 200 and took < 0.3, (s1, s2, took)


async def case_a_previous_stuck_before_the_wire_holds_the_next_only_the_cap():
    fan, http = next(_fans), kc.FakeHttp()
    refuse, resale = _refusing("hung1")
    with _of(http), resale, patch.object(send_order, "WAIT_S", 0.5):
        first = asyncio.create_task(_send(fan, "hung1"))
        await asyncio.sleep(0.05)
        (s2, _), took = await _timed(_send(fan, "next2", "hung1"), 3)
        refuse.set()
        s1, _ = await first
    assert (s1, s2) == (409, 200) and 0.5 <= took < 0.9, (s1, s2, took)
    assert _posted(http) == ["<p>next2</p>"], _posted(http)


async def case_a_chain_behind_a_stuck_send_never_stacks_its_waits():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate), kc.accept, kc.accept, kc.accept)
    with _of(http), patch.object(send_order, "WAIT_S", 0.5):
        first = asyncio.create_task(_send(fan, "s1"))
        await _until(lambda: len(http.calls) == 1)
        t0 = asyncio.get_running_loop().time()
        chain = [asyncio.create_task(_send(fan, f"s{i}", f"s{i - 1}")) for i in range(2, 5)]
        statuses = [s for s, _ in await asyncio.wait_for(asyncio.gather(*chain), 3)]
        took = asyncio.get_running_loop().time() - t0
        gate.set()
        s1, _ = await first
    assert s1 == 200 and statuses == [200, 200, 200], (s1, statuses)
    assert took < 0.9 and len(http.calls) == 4, (took, http.calls)


async def case_a_previous_claimed_forever_holds_the_next_only_the_cap():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate), kc.accept)
    with _of(http), patch.object(send_order, "WAIT_S", 0.5):
        first = asyncio.create_task(_send(fan, "orphan1"))
        await _until(lambda: len(http.calls) == 1)
        send_order._turns.clear()
        (s2, _), took = await _timed(_send(fan, "next2", "orphan1"), 3)
        gate.set()
        await first
    assert s2 == 200 and 0.5 <= took < 0.9, (s2, took)


async def case_back_to_back_gifs_post_in_client_order_when_arrival_flips():
    fan, http = next(_fans), kc.FakeHttp()
    with _of(http):
        second = asyncio.create_task(_send(fan, "gif2", "gif1", text="", giphy_id="g2"))
        await asyncio.sleep(0.05)
        first = asyncio.create_task(_send(fan, "gif1", text="", giphy_id="g1"))
        (s1, _), (s2, _) = await first, await second
    assert s1 == s2 == 200 and _posted(http) == ["g1", "g2"], _posted(http)


async def case_a_previous_that_never_arrives_holds_only_the_grace():
    fan, http = next(_fans), kc.FakeHttp()
    with _of(http):
        (st, _), waited = await _timed(_send(fan, "alone", "never-came"), 3)
    assert st == 200 and send_order.GRACE_S <= waited < send_order.GRACE_S + 0.5, (st, waited)


async def case_a_previous_done_before_a_restart_is_read_from_the_ledger():
    fan, http = next(_fans), kc.FakeHttp()
    with _of(http):
        assert (await _send(fan, "before"))[0] == 200
        send_order._turns.clear()
        t0 = asyncio.get_running_loop().time()
        st, _ = await _send(fan, "after", "before")
        waited = asyncio.get_running_loop().time() - t0
    assert st == 200 and waited < send_order.GRACE_S / 2, waited
    assert _posted(http) == ["<p>before</p>", "<p>after</p>"], _posted(http)


async def case_a_refused_previous_does_not_hold_its_retry_or_the_next():
    fan, http = next(_fans), kc.FakeHttp(_refused)
    with _of(http):
        s1, _ = await _send(fan, "unsub")
        t0 = asyncio.get_running_loop().time()
        s2, _ = await _send(fan, "next", "unsub")
        s3, _ = await _send(fan, "unsub", "next")
        waited = asyncio.get_running_loop().time() - t0
    assert s1 == 502 and s2 == s3 == 200 and waited < send_order.GRACE_S, (s1, s2, s3, waited)
    assert kc.row(fan, "unsub")["state"] == "sent" and len(http.calls) == 3, http.calls


async def case_one_op_sent_twice_posts_once():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(kc.accept, _held(gate))
    with _of(http):
        assert (await _send(fan, "one"))[0] == 200
        first = asyncio.create_task(_send(fan, "two", "one"))
        await _until(lambda: len(http.calls) == 2)
        s_dup, d_dup = await _send(fan, "two", "one")
        gate.set()
        s_first, sent = await first
        s_again, again = await _send(fan, "two", "one")
    assert (s_dup, d_dup.get("error")) == (409, "op_pending"), (s_dup, d_dup)
    assert s_first == s_again == 200 and again == sent and len(http.calls) == 2, (again, sent, http.calls)


async def case_a_previous_still_claimed_after_a_restart_is_polled_until_it_settles():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate))
    with _of(http), patch.object(send_order, "GRACE_S", 0.2):
        first = asyncio.create_task(_send(fan, "claimed1"))
        await _until(lambda: len(http.calls) == 1)
        send_order._turns.clear()
        second = asyncio.create_task(_send(fan, "polled2", "claimed1"))
        await asyncio.sleep(0.6)
        held = len(http.calls), kc.row(fan, "claimed1")["state"]
        gate.set()
        (s1, _), (s2, _) = await first, await asyncio.wait_for(second, 2)
    assert held == (1, "claimed"), held
    assert s1 == s2 == 200 and _posted(http) == ["<p>claimed1</p>", "<p>polled2</p>"], (s1, s2, _posted(http))


def _refusing(*texts: str, times: int = 1):
    refuse, real, left = asyncio.Event(), server._reject_if_resale, {t: times for t in texts}

    async def resale(account_id, fan_id, body):
        if left.get(body.text, 0) > 0:
            left[body.text] -= 1
            await refuse.wait()
            raise HTTPException(status_code=409, detail={"error": "owned_video"})
        await real(account_id, fan_id, body)
    return refuse, patch.object(server, "_reject_if_resale", resale)


async def case_a_previous_refused_before_the_wire_releases_the_next_at_once():
    fan, http = next(_fans), kc.FakeHttp()
    refuse, resale = _refusing("resold")
    with _of(http), resale, patch.object(send_order, "GRACE_S", 0.6):
        first = asyncio.create_task(_send(fan, "resold"))
        await asyncio.sleep(0.05)
        second = asyncio.create_task(_send(fan, "after-resale", "resold"))
        await asyncio.sleep(0.2)
        waited_for_first = not second.done() and not http.calls
        refuse.set()
        t0 = asyncio.get_running_loop().time()
        (s1, _), (s2, _) = await first, await second
        took = asyncio.get_running_loop().time() - t0
    assert waited_for_first and s1 == 409 and s2 == 200, (waited_for_first, s1, s2)
    assert took < 0.4 and _posted(http) == ["<p>after-resale</p>"], (took, _posted(http))
    assert kc.row(fan, "resold") is None


async def case_a_send_refused_before_the_wire_hands_its_wait_to_the_one_before():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate))
    refuse, resale = _refusing("b2")
    with _of(http), resale:
        first = asyncio.create_task(_send(fan, "a1"))
        await _until(lambda: len(http.calls) == 1)
        second = asyncio.create_task(_send(fan, "b2", "a1"))
        await asyncio.sleep(0.05)
        third = asyncio.create_task(_send(fan, "c3", "b2"))
        await asyncio.sleep(0.05)
        refuse.set()
        s2, _ = await second
        await asyncio.sleep(0.3)
        on_wire = len(http.calls)
        gate.set()
        (s1, _), (s3, _) = await first, await asyncio.wait_for(third, 3)
    assert on_wire == 1, ("the third went out beside the first", http.calls)
    assert (s1, s2, s3) == (200, 409, 200) and _posted(http) == ["<p>a1</p>", "<p>c3</p>"], (s1, s2, s3, _posted(http))


async def case_a_chain_of_refused_sends_hands_the_wait_back_to_the_first():
    fan, gate = next(_fans), threading.Event()
    http = kc.FakeHttp(_held(gate))
    refuse, resale = _refusing("b2", "c3")
    with _of(http), resale:
        first = asyncio.create_task(_send(fan, "a1"))
        await _until(lambda: len(http.calls) == 1)
        refused = [asyncio.create_task(_send(fan, "b2", "a1")), asyncio.create_task(_send(fan, "c3", "b2"))]
        await asyncio.sleep(0.05)
        last = asyncio.create_task(_send(fan, "d4", "c3"))
        await asyncio.sleep(0.05)
        refuse.set()
        statuses = [(await r)[0] for r in refused]
        await asyncio.sleep(0.3)
        on_wire = len(http.calls)
        gate.set()
        (s1, _), (s4, _) = await first, await asyncio.wait_for(last, 3)
    assert on_wire == 1, ("the last went out beside the first", http.calls)
    assert (s1, statuses, s4) == (200, [409, 409], 200) and _posted(http) == ["<p>a1</p>", "<p>d4</p>"], _posted(http)


async def case_a_cancel_before_the_thread_starts_never_sends_or_releases_early():
    order = send_order.Order(kc.AID, "1", "cancelled", None)
    ran: list = []
    run = order.wire(lambda: ran.append(1))
    left = send_order._turns[(kc.AID, "1", "cancelled")].left
    order.close()
    with contextlib.suppress(RuntimeError):
        run()
    assert ran == [] and left.is_set()
    order, gate = send_order.Order(kc.AID, "1", "wired", None), threading.Event()
    run = order.wire(lambda: gate.wait(5))
    going = asyncio.create_task(asyncio.to_thread(run))
    await asyncio.sleep(0.05)
    order.close()
    turn = send_order._turns[(kc.AID, "1", "wired")]
    released_while_sending = turn.left.is_set()
    gate.set()
    await going
    await _until(turn.left.is_set)
    assert not released_while_sending


if __name__ == "__main__":
    _harness.run()
