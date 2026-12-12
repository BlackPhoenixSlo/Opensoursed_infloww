from __future__ import annotations

import _harness  # MUST be first: binds temp DB

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import websockets  # noqa: E402
from websockets.exceptions import ConnectionClosedOK  # noqa: E402
from websockets.frames import Close  # noqa: E402

import account_health  # noqa: E402
import of_call_counter  # noqa: E402
import of_ws  # noqa: E402
import of_ws_decide as d  # noqa: E402
from of_client import OFAPIError  # noqa: E402
from of_ws_decide import (DEAD_RETRIES, RECONNECT_MAX_S, RECONNECT_MIN_S, RESET_AFTER_S,  # noqa: E402
                          Failed, GiveUp, Pump, Wait, decide)

OTP_BODY = ('{"error":{"code":101,"message":"Confirm it is you","payload":{"otpState":'
            '{"appOtp":true},"strong":false}}}')
ME = "https://onlyfans.com/api2/v2/users/me"


async def _until(pred, timeout_s: float) -> None:
    t_end = time.monotonic() + timeout_s
    while not pred():
        assert time.monotonic() < t_end, "timed out"
        await asyncio.sleep(0.02)


def case_backoff_doubles_to_the_cap() -> None:
    assert (RECONNECT_MIN_S, RECONNECT_MAX_S) == (1, 30)
    st, waits = Pump(), []
    for _ in range(9):
        st, eff = decide(st, Failed(None))
        assert isinstance(eff, Wait), eff
        waits.append(eff.s)
    assert waits == [1, 2, 4, 8, 16, 30, 30, 30, 30], waits
    assert st == Pump(30)
    for b, wait, nxt in [(1, 1, 2), (2, 2, 4), (15, 15, 30), (16, 16, 30), (29, 29, 30), (30, 30, 30)]:
        assert decide(Pump(b), Failed(None)) == (Pump(nxt), Wait(wait)), b


def case_uptime_resets_the_backoff() -> None:
    assert RESET_AFTER_S == 60
    for b, up, wait, nxt in [
        (8, None, 8, 16),
        (8, 0.05, 8, 16),
        (8, 59.9, 8, 16),
        (8, 60, 1, 2),
        (30, 3600, 1, 2),
        (1, 120, 1, 2),
        (16, 30, 16, 30),
    ]:
        assert decide(Pump(b), Failed(None, up)) == (Pump(nxt), Wait(wait)), (b, up)
    st, waits = Pump(), []
    for _ in range(4):
        st, eff = decide(st, Failed(None, 0.05))
        waits.append(eff.s)
    assert waits == [1, 2, 4, 8], waits
    assert decide(Pump(30, DEAD_RETRIES), Failed("otp_required", 600)) == (Pump(2, 1), Wait(1, 1))


def case_classifier_answer_to_effect() -> None:
    for err, effect in [
        (OFAPIError(f"400 for {ME}\n{OTP_BODY}"), GiveUp("otp_required")),
        (ConnectionClosedOK(Close(1000, ""), None), Wait(4)),
    ]:
        st = Pump(4, DEAD_RETRIES)
        assert decide(st, Failed(account_health.is_session_dead_error(err)))[1] == effect, err


def _run(st: Pump, evs: list[Failed]) -> tuple[Pump, list]:
    effs = []
    for ev in evs:
        st, eff = decide(st, ev)
        effs.append(eff)
    return st, effs


def case_dead_retries_then_gives_up() -> None:
    assert DEAD_RETRIES == 3
    dead = Failed("otp_required")
    st = Pump()
    for n, wait in [(1, 1), (2, 2), (3, 4)]:
        st, eff = decide(st, dead)
        assert (st, eff) == (Pump(wait * 2, n), Wait(wait, n)), (n, st, eff)
    assert decide(st, dead) == (st, GiveUp("otp_required"))
    for b in (1, 2, 8, 30):
        for reason in ("otp_required", "wrong_user", "no_session"):
            assert decide(Pump(b, DEAD_RETRIES), Failed(reason)) == (Pump(b, DEAD_RETRIES), GiveUp(reason))
            assert decide(Pump(b, 2), Failed(reason)) == (Pump(min(b * 2, 30), 3), Wait(b, 3)), (b, reason)
    assert decide(Pump(2, 1), Failed("")) == (Pump(4, 1), Wait(2, 0))


def case_dead_count_resets_only_with_the_backoff() -> None:
    dead = "otp_required"
    for evs, want in [
        ([Failed(dead, 5)] * 4, [Wait(1, 1), Wait(2, 2), Wait(4, 3), GiveUp(dead)]),
        ([Failed(dead), Failed(None)] * 3 + [Failed(dead)],
         [Wait(1, 1), Wait(2), Wait(4, 2), Wait(8), Wait(16, 3), Wait(30), GiveUp(dead)]),
        ([Failed(dead), Failed(None, 5)] * 3 + [Failed(dead)],
         [Wait(1, 1), Wait(2), Wait(4, 2), Wait(8), Wait(16, 3), Wait(30), GiveUp(dead)]),
        ([Failed(None, 0.05)] + [Failed(dead)] * 4, [Wait(1), Wait(2, 1), Wait(4, 2), Wait(8, 3), GiveUp(dead)]),
        ([Failed(dead)] * 3 + [Failed(None, RESET_AFTER_S)] + [Failed(dead)] * 4,
         [Wait(1, 1), Wait(2, 2), Wait(4, 3), Wait(1), Wait(2, 1), Wait(4, 2), Wait(8, 3), GiveUp(dead)]),
        ([Failed(dead)] * 3 + [Failed(dead, RESET_AFTER_S)] + [Failed(dead)] * 3,
         [Wait(1, 1), Wait(2, 2), Wait(4, 3), Wait(1, 1), Wait(2, 2), Wait(4, 3), GiveUp(dead)]),
    ]:
        assert _run(Pump(), evs)[1] == want, (evs, _run(Pump(), evs)[1])
    assert decide(Pump(8, 3), Failed(dead, 59.9)) == (Pump(8, 3), GiveUp(dead))


class _Logs(logging.Handler):

    def __enter__(self):
        self.lines: list[str] = []
        logging.getLogger("of-ws").addHandler(self)
        return self

    def __exit__(self, *_a):
        logging.getLogger("of-ws").removeHandler(self)

    def emit(self, record) -> None:
        self.lines.append(record.getMessage())


class _Spy:

    def __init__(self):
        self.steps: list[tuple] = []
        self.real = d.decide

    def __enter__(self):
        def spy(state, ev):
            out = self.real(state, ev)
            self.steps.append((ev, out[1]))
            return out
        d.decide = spy
        return self

    def __exit__(self, *_a):
        d.decide = self.real


async def _dropping_server(hellos: list):
    async def serve(conn) -> None:
        hellos.append((time.monotonic(), json.loads(await conn.recv())))
        await conn.send('{"connected":true,"v":"5.4.0"}')
        await asyncio.sleep(0.05)
        await conn.close()
    srv = await websockets.serve(serve, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


class _Client:
    proxy_url = None
    user_agent = "ua"
    account_id = "acc_decide"

    def __init__(self, port: int, answers: list | None = None):
        self.port, self.answers, self.issued = port, list(answers or []), []

    def me(self) -> dict:
        if self.answers:
            a = self.answers.pop(0)
            if isinstance(a, Exception):
                self.issued.append((time.monotonic(), None))
                raise a
        token = f"t{len(self.issued)}"
        self.issued.append((time.monotonic(), token))
        return {"wsUrl": f"ws://127.0.0.1:{self.port}/ws3/1", "wsAuthToken": token}


async def _drain(ws) -> list:
    got = []
    async for ev in ws.events():
        got.append(ev)
    return got


async def case_shell_refreshes_ticket_before_every_reconnect() -> None:
    hellos: list = []
    srv, port = await _dropping_server(hellos)
    c = _Client(port)
    recon: list = []

    def on_reconnect():
        recon.append(len(hellos))
        raise RuntimeError("a hook that raises never costs the socket")
    opens: list = []

    def on_open(client):
        opens.append((client, ws.connected_at, of_call_counter.caller_kind()))
        raise RuntimeError("an open hook that raises never costs the socket")
    ws = of_ws.OFWebSocket(lambda: c, session_dead=account_health.is_session_dead_error, on_reconnect=on_reconnect,
                           on_open=on_open)
    try:
        with _Spy() as spy:
            with of_call_counter.caller("loop:ws-pump"):
                task = asyncio.create_task(_drain(ws))
            await _until(lambda: len(spy.steps) == 3 and len(opens) == 3, 15)
            ws.stop()
            frames = await asyncio.wait_for(task, 2)
    finally:
        srv.close()
        await srv.wait_closed()
    assert len(hellos) == 3 and frames == [{"connected": True, "v": "5.4.0"}] * 3, (hellos, frames)
    assert len(recon) == 2, recon
    assert len(opens) == 3 and all(cl is c and at is not None and label == "loop:ws-pump"
                                   for cl, at, label in opens), opens
    assert [h for _, h in hellos] == [{"act": "connect", "token": t} for _, t in c.issued], (hellos, c.issued)
    for (t_me, _), (t_hello, _) in zip(c.issued, hellos):
        assert t_me <= t_hello, (c.issued, hellos)
    assert all(isinstance(ev, Failed) and ev.dead_reason is None and 0 <= ev.up_s < 1
               for ev, _ in spy.steps), spy.steps
    assert [eff for _, eff in spy.steps] == [Wait(1), Wait(2), Wait(4)], spy.steps
    g1, g2 = (b[0] - a[0] for a, b in zip(c.issued, c.issued[1:]))
    assert 0.9 <= g1 < 1.5 and 1.9 <= g2 < 2.5, (g1, g2)


async def case_shell_needs_one_auth_ack_for_the_open_hook() -> None:
    async def serve(conn):
        await conn.recv()
        for frame in ({"connected": False}, {"connected": True}, {"connected": True}):
            await conn.send(json.dumps(frame))
        await conn.wait_closed()

    async with websockets.serve(serve, "127.0.0.1", 0) as srv:
        c = _Client(srv.sockets[0].getsockname()[1])
        opens: list = []
        ws = of_ws.OFWebSocket(lambda: c, on_open=opens.append)
        frames = ws.events()
        try:
            assert await asyncio.wait_for(anext(frames), 2) == {"connected": False}
            await asyncio.to_thread(lambda: None)
            assert not opens, opens
            for _ in range(2):
                assert await asyncio.wait_for(anext(frames), 2) == {"connected": True}
        finally:
            await frames.aclose()
        await asyncio.get_running_loop().shutdown_default_executor()
        assert opens == [c], opens


async def case_shell_transient_then_dead() -> None:
    hellos: list = []
    srv, port = await _dropping_server(hellos)
    otp = OFAPIError(f"400 for {ME}\n{OTP_BODY}")
    c = _Client(port, answers=[None] + [otp] * (DEAD_RETRIES + 1))
    ws = of_ws.OFWebSocket(lambda: c, session_dead=account_health.is_session_dead_error)
    try:
        with _Spy() as spy, _Logs() as logs:
            try:
                await asyncio.wait_for(_drain(ws), 20)
                raise AssertionError("events() ended without raising")
            except of_ws.SessionDead as e:
                assert e.reason == "otp_required", e.reason
                assert isinstance(e.__cause__, OFAPIError), repr(e.__cause__)
                assert e.__context__ is e.__cause__, "raised outside the handler: no __context__"
    finally:
        srv.close()
        await srv.wait_closed()
    assert len(hellos) == 1 and len(c.issued) == 5, (hellos, c.issued)
    (ev1, eff1), *deads = spy.steps
    assert ev1.dead_reason is None and 0 <= ev1.up_s < 1 and eff1 == Wait(1), spy.steps
    assert all(ev == Failed("otp_required") for ev, _ in deads), spy.steps
    assert [eff for _, eff in deads] == [Wait(2, 1), Wait(4, 2), Wait(8, 3), GiveUp("otp_required")], spy.steps
    gaps = [round(b[0] - a[0], 1) for a, b in zip(c.issued, c.issued[1:])]
    assert all(w - 0.1 <= g < w + 0.5 for g, w in zip(gaps, [1, 2, 4, 8])), gaps
    dead_lines = [ln for ln in logs.lines if "session dead" in ln]
    assert [ln.split("— ")[1] for ln in dead_lines] == [
        "retry 1/3 in 2s", "retry 2/3 in 4s", "retry 3/3 in 8s", "not reconnecting"], logs.lines


async def case_shell_without_classifier_never_gives_up() -> None:
    otp = OFAPIError(f"400 for {ME}\n{OTP_BODY}")
    c = _Client(9, answers=[otp, otp, otp])
    ws = of_ws.OFWebSocket(lambda: c)
    with _Spy() as spy:
        task = asyncio.create_task(_drain(ws))
        await _until(lambda: len(c.issued) == 2, 5)
        ws.stop()
        assert await asyncio.wait_for(task, 3) == []
    assert spy.steps[:2] == [(Failed(None), Wait(1)), (Failed(None), Wait(2))], spy.steps


async def case_shell_logs_a_retry_only_when_decide_retries() -> None:
    otp = OFAPIError(f"400 for {ME}\n{OTP_BODY}")
    c = _Client(9, answers=[otp, otp, otp])
    ws = of_ws.OFWebSocket(lambda: c, session_dead=account_health.is_session_dead_error)
    real = d.decide
    d.decide = lambda state, ev: real(state, Failed(None))
    try:
        with _Logs() as logs:
            task = asyncio.create_task(_drain(ws))
            await _until(lambda: len(c.issued) == 2, 5)
            ws.stop()
            assert await asyncio.wait_for(task, 3) == []
    finally:
        d.decide = real
    assert not any("session dead" in ln for ln in logs.lines), logs.lines
    assert sum(ln.startswith("ws error") for ln in logs.lines) >= 2, logs.lines



class _FakeOF:

    def __init__(self, aids: list[str]):
        self.aids = aids
        self.hold_ack: set[str] = set()
        self.released: dict[str, asyncio.Event] = {}
        self.hellos: dict[str, int] = {a: 0 for a in aids}
        self.acked: dict[str, list[float]] = {a: [] for a in aids}
        self.feed: dict[str, list] = {a: [] for a in aids}
        self.reads: list[tuple[str, float]] = []
        self.running, self.peak = 0, 0
        self._lock = threading.Lock()
        self.port = 0

    async def serve(self, conn) -> None:
        aid = conn.request.path.rsplit("/", 1)[-1]
        await conn.recv()
        self.hellos[aid] += 1
        if aid in self.hold_ack:
            await self.released.setdefault(aid, asyncio.Event()).wait()
        self.acked[aid].append(time.monotonic())
        await conn.send('{"connected":true,"v":"5.4.0"}')
        await conn.wait_closed()

    def release(self, aid: str) -> None:
        self.hold_ack.discard(aid)
        self.released.setdefault(aid, asyncio.Event()).set()

    def client(self, aid: str):
        of = self

        class _C:
            proxy_url = None
            user_agent = "ua"
            user_id = 1
            x_of_rev = "rev"
            account_id = aid

            def me(self) -> dict:
                return {"wsUrl": f"ws://127.0.0.1:{of.port}/ws3/{aid}", "wsAuthToken": "t"}

            def get_json(self, path: str):
                assert "type=purchases" in path, path
                with of._lock:
                    of.reads.append((aid, time.monotonic()))
                    of.running += 1
                    of.peak = max(of.peak, of.running)
                time.sleep(0.3)
                with of._lock:
                    of.running -= 1
                return {"list": list(of.feed[aid])}

            def close_signed_sessions(self) -> None:
                pass
        return _C()


def _sale(notif_id: int, fan_id: int) -> dict:
    link = f"<a href='https://onlyfans.com/my/chats/chat/{fan_id}?firstId={notif_id}'>message</a>"
    return {"id": notif_id, "type": "paided_message", "subType": "subscriber_pay_for_chat_message",
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "text": f"has purchased your {link} for $6.00!",
            "replacePairs": {"{MESSAGE_LINK}": link, "{AMOUNT}": "$6.00"},
            "user": {"id": fan_id}}


@contextlib.asynccontextmanager
async def _relay(aids: list[str]):
    import accounts as account_registry
    import client_pool
    import events
    import purchase_poll as pp
    import relay_hooks
    import transaction_ingest as ti
    _harness.make_client()
    import server

    of = _FakeOF(aids)
    srv = await websockets.serve(of.serve, "127.0.0.1", 0)
    of.port = srv.sockets[0].getsockname()[1]
    announced: list[str] = []

    async def _broadcast(ev, **_k):
        if "purchase_notified" in ev:
            announced.append(ev["__account_id"])
        return 1

    async def _none(*_a, **_k):
        return None

    async def _empty():
        return {}

    async def _off():
        return set()

    async def _sellers():
        return set(aids)

    async def _false(_aid):
        return False
    saved = [(m, k, getattr(m, k)) for m, k in (
        (client_pool.OFClient, "from_account"), (account_registry, "get_account"),
        (account_registry, "get_platform"), (ti.account_registry, "list_accounts"),
        (ti.account_health, "deactivated_ids"), (ti.account_health, "dead_session_map"),
        (ti, "_is_paused"), (ti, "_seller_account_ids"), (events, "broadcast"),
        (server, "_broadcast_event"), (server, "_socket_opened"))]
    client_pool.OFClient.from_account = staticmethod(of.client)
    account_registry.get_account = lambda aid: {"id": aid, "nickname": aid}
    account_registry.get_platform = lambda aid: "onlyfans"
    ti.account_registry.list_accounts = lambda: [{"id": a, "has_session": True} for a in aids]
    ti.account_health.deactivated_ids, ti.account_health.dead_session_map = _off, _empty
    ti._is_paused, ti._seller_account_ids, events.broadcast = _false, _sellers, _broadcast
    server._broadcast_event = _none
    server._socket_opened = lambda *_a: None
    if not any(getattr(h, "__module__", "") == "purchase_poll_wiring" for h in relay_hooks.socket_reconnected):
        relay_hooks.import_wirings()
    for a in aids:
        client_pool.evict(a)
        of_ws.forget_account(a)
        pp._poll_state.pop(a, None)
    try:
        yield server, of, announced
    finally:
        for a in aids:
            server._do_stop_account_pump(a)
        await asyncio.sleep(0.1)
        for m, k, v in saved:
            setattr(m, k, v)
        for a in aids:
            client_pool.evict(a)
            of_ws.forget_account(a)
        srv.close()
        await srv.wait_closed()
        while pp._reconnect_tasks:
            await asyncio.gather(*list(pp._reconnect_tasks), return_exceptions=True)


async def _boot(server, of, aids: list[str]) -> None:
    for a in aids:
        server._do_start_account_pump(a)
    await _until(lambda: all(of.acked[a] for a in aids), 10)
    await asyncio.sleep(0.5)
    assert of.reads == [], f"relay boot: the first socket is not a replacement, no poll: {of.reads}"


async def _replace_with_a_sale_in_the_gap(replace, aid: str, fan_id: int) -> None:
    async with _relay([aid]) as (server, of, announced):
        await _boot(server, of, [aid])
        of.hold_ack.add(aid)
        of.feed[aid].append(_sale(int(fan_id) * 10, fan_id))
        replace(server, aid)
        await _until(lambda: of.hellos[aid] == 2, 10)
        await asyncio.sleep(0.5)
        assert of.reads == [], f"no poll before OnlyFans acks the new socket: {of.reads}"
        of.release(aid)
        await _until(lambda: of.acked[aid][1:] and announced, 5)
        await asyncio.sleep(0.5)
        acked_at = of.acked[aid][-1]
        assert [a for a, _ in of.reads] == [aid], of.reads
        assert 0 <= of.reads[0][1] - acked_at < 2, (of.reads, acked_at)
        assert announced == [aid], announced


async def case_pump_restart_polls_once_after_the_ack() -> None:
    await _replace_with_a_sale_in_the_gap(lambda server, a: server._restart_account_pump(a), "acc_16x_restart", 7101)


async def case_proxy_reroute_polls_once_after_the_ack() -> None:
    await _replace_with_a_sale_in_the_gap(lambda server, a: server._reroute_account_pump(a), "acc_16x_reroute", 7102)


async def case_twelve_replaced_at_once_stay_under_the_fleet_limit() -> None:
    import purchase_poll as pp
    from automations import full_ai_catchup
    fleet = [f"acc_16x_fleet_{i:02d}" for i in range(12)]
    full_ai: list[str] = []
    stagger, pp._FAST_POLL_STAGGER_S = pp._FAST_POLL_STAGGER_S, 0.0
    reconnected, full_ai_catchup.reconnected = full_ai_catchup.reconnected, full_ai.append
    try:
        async with _relay(fleet) as (server, of, _announced):
            await _boot(server, of, fleet)
            for a in fleet:
                server._restart_account_pump(a)
            await _until(lambda: len(of.reads) == len(fleet), 10)
            await asyncio.sleep(0.5)
    finally:
        pp._FAST_POLL_STAGGER_S, full_ai_catchup.reconnected = stagger, reconnected
    assert sorted(a for a, _ in of.reads) == fleet, of.reads
    assert 1 < of.peak <= pp._FAST_POLL_CONCURRENCY, of.peak
    assert full_ai == [], f"a replaced socket wakes only the purchases poll, not Full AI catchup: {full_ai}"


async def case_a_deleted_then_re_added_creator_boots_fresh() -> None:
    import accounts
    aid = "acc_16x_readded"
    async with _relay([aid]) as (server, of, announced):
        await _boot(server, of, [aid])
        await accounts.tear_down(aid, tell_control=False)
        await asyncio.sleep(0.2)
        of.feed[aid].append(_sale(7301, 7301))
        server._do_start_account_pump(aid)
        await _until(lambda: len(of.acked[aid]) == 2, 10)
        await asyncio.sleep(0.8)
        assert of.reads == [] and announced == [], (of.reads, announced)


async def case_an_account_without_id_is_never_a_replacement() -> None:
    class _NoId:
        proxy_url = None
        account_id = None
    replaced: list[int] = []
    for _ in range(2):
        of_ws.OFWebSocket(lambda: _NoId(), on_replaced=lambda: replaced.append(1))._acked(_NoId())
    assert replaced == [] and "?" not in of_ws._ACKED_ACCOUNTS, (replaced, of_ws._ACKED_ACCOUNTS)


async def case_relay_boot_polls_nothing() -> None:
    import purchase_poll as pp
    boot = [f"acc_16x_boot_{i}" for i in range(3)]
    async with _relay(boot) as (server, of, announced):
        for a in boot:
            of.feed[a].append(_sale(7200 + int(a[-1]), 7200 + int(a[-1])))
        await _boot(server, of, boot)
        assert not pp._reconnect_tasks and announced == [], (pp._reconnect_tasks, announced)


async def case_shell_reconnect_hook_waits_for_the_ack() -> None:
    conns: list[int] = []
    ack_second = asyncio.Event()

    async def serve(conn):
        await conn.recv()
        conns.append(len(conns) + 1)
        if conns[-1] == 1:
            await conn.send('{"connected":true}')
            await asyncio.sleep(0.05)
            await conn.close()
            return
        await ack_second.wait()
        await conn.send('{"connected":true}')
        await conn.wait_closed()

    async with websockets.serve(serve, "127.0.0.1", 0) as srv:
        c = _Client(srv.sockets[0].getsockname()[1])
        recon: list[int] = []
        ws = of_ws.OFWebSocket(lambda: c, account_id="acc_16x_shell", on_reconnect=lambda: recon.append(len(conns)))
        task = asyncio.create_task(_drain(ws))
        try:
            await _until(lambda: len(conns) == 2, 5)
            await asyncio.sleep(0.3)
            assert recon == [], "socket open, no ack yet: no reconnect hook"
            ack_second.set()
            await _until(lambda: recon, 2)
            assert recon == [2], recon
        finally:
            ack_second.set()
            ws.stop()
            await asyncio.wait_for(task, 8)


_harness.run()
