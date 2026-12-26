from __future__ import annotations

import asyncio
import copy
import io
import json
import logging
import sys
import threading
import time
from functools import partial
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service"))

import privacy_shim as shim  # noqa: E402
import privacy_ws  # noqa: E402
import send_tripwire  # noqa: E402
from of_ws import SessionDead  # noqa: E402
from of_ws_decide import DEAD_RETRIES  # noqa: E402
from privacy_client import REFRESH_RETRY_S, PrivacySession  # noqa: E402
from privacy_ws import REFRESH_TICK_S, WS_URL, PrivacyWebSocket  # noqa: E402
from test_client import DUE, IAT, NEW, OLD, REFRESH, Clock, FakeHttp, LogCapture, Resp, TOKEN, refreshed  # noqa: E402
from websockets.protocol import Protocol, Side, State  # noqa: E402

CREATOR, FAN, FAN_B = "10000001", "10000002", "10000003"
ROOMS_1 = "GET /chat/rooms?page=1&filter=all&sort=newest&online=false"
ROOMS_2 = "GET /chat/rooms?page=2&filter=all&sort=newest&online=false"
MONEY = {"price", "isTip", "tipValue", "tipCurrencyCode", "tipOrigin", "currencyCode", "isLocked",
         "sellerBaseAmount", "unlockedDate", "isOpened"}

_FRAMES = json.loads((HERE / "fixtures" / "ws_frames.json").read_text())["frames"]
_ROOMS_BODY = json.loads((HERE / "fixtures" / "creator_chats.json").read_text())["responses"][ROOMS_1][0]


def _in(event: str, nth: int = 0) -> dict:
    hits = [f["data"] for f in _FRAMES if f["session"] == "creator" and f["dir"] == "in" and f["event"] == event]
    return copy.deepcopy(hits[nth])


JOINED_BODY = _in("joined")
ECHO_BODY = _in("message", 0)
SALE_BODY = _in("message", 1)

OPEN = '0{"sid":"synthetic","upgrades":[],"pingInterval":25000,"pingTimeout":20000,"maxPayload":1000000}'
ACK = '40{"sid":"synthetic"}'
REFUSE = '44{"message":"unauthorized"}'
JOINED = "42" + json.dumps(["joined", JOINED_BODY])
HANDSHAKE = [OPEN, ACK, JOINED]
SETTLE = 0.1


def frame(event: str, data) -> str:
    return "42" + json.dumps([event, data])


def oid(n: int) -> str:
    return f"6b10{n:04x}00000000a0{n:06x}"


def wid(hex24: str) -> str:
    return str(shim.wide_id(hex24))


def fan_msg(n: int, text: str) -> dict:
    body = copy.deepcopy(SALE_BODY)
    body["message"].update({"_id": oid(n), "type": "default", "content": text,
                            "sentAt": f"2026-12-02T10:00:{n:02d}.000Z"})
    body["message"].pop("replyMessage")
    body["message"].pop("replyMessageId")
    return body


class FakeWs:
    def __init__(self, script: list, log: list):
        self.script = list(script)
        self.log = log
        self.state = State.OPEN

    async def send(self, raw: str) -> None:
        self.log.append(("out", raw))

    async def recv(self):
        if not self.script:
            await asyncio.Future()
        got = self.script.pop(0)
        while isinstance(got, float):
            await asyncio.sleep(got)
            if not self.script:
                await asyncio.Future()
            got = self.script.pop(0)
        if callable(got):
            got = got()
        if isinstance(got, BaseException):
            raise got
        self.log.append(("in", got))
        return got


class FakeConnect:
    def __init__(self, sessions: list):
        self.sessions = list(sessions)
        self.log: list = []
        self.urls: list[str] = []
        self.kwargs: list[dict] = []
        self.live = 0

    def __call__(self, url, **kw):
        self.urls.append(url)
        self.kwargs.append(kw)
        script = self.sessions.pop(0) if self.sessions else []
        log = self.log
        conn = self

        class _Ctx:
            async def __aenter__(self):
                if isinstance(script, BaseException):
                    raise script
                conn.live += 1
                log.append(("connect", url))
                return FakeWs(script, log)

            async def __aexit__(self, *_exc):
                conn.live -= 1
                return False

        return _Ctx()


def echo_from_wire(conn, *, message_id=None, room_id=None):
    _, raw = next(item for item in reversed(conn.log) if item[0] == "out" and item[1].startswith('42["message",'))
    _, data = json.loads(raw[2:])
    echo = copy.deepcopy(ECHO_BODY)
    echo.update(roomId=room_id or data["roomId"], usersId=data["usersId"])
    echo["message"].update(data["message"], type="default", sentAt="2026-12-02T09:34:07Z")
    if message_id is not None:
        echo["message"]["_id"] = message_id
    return frame("message", echo)


@pytest.mark.parametrize("outcome", ["echo", "timeout", "closed_before_send", "closed_after_send"])
def test_text_dm_wire(monkeypatch, outcome):
    scripted = [lambda: echo_from_wire(conn, message_id=oid(42))]
    if outcome in {"echo", "closed_before_send"}:
        scripted.append(lambda: echo_from_wire(conn))
    if outcome == "closed_after_send":
        scripted.append(ConnectionError("fixture disconnected after emit"))
    sessions = [HANDSHAKE + scripted]
    if outcome == "closed_before_send":
        sessions.insert(0, [OPEN, ACK, '41'])
    conn = FakeConnect(sessions)
    monkeypatch.delenv("OI_CELL_MAP", raising=False)
    monkeypatch.setattr(privacy_ws, "PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn))
    monkeypatch.setattr(privacy_ws, "SEND_ECHO_TIMEOUT_S", .05, raising=False)
    c = client([rooms(room(FAN, 1, sender=FAN))])
    route_checks = []
    c.check_send_route = lambda: route_checks.append((list(c._room_of), len(conn.urls)))
    budget = send_tripwire.Budget("fixture", lambda: None)
    token = send_tripwire.claim.set(budget)
    try:
        if outcome in {"timeout", "closed_after_send"}:
            with pytest.raises(Exception, match="delivery unconfirmed"):
                c.send_message(FAN, "olá")
            assert budget.last == "unknown"
            with pytest.raises(send_tripwire.SendBudgetSpent):
                c.send_message(FAN, "olá")
        else:
            result = c.send_message(FAN, "olá")
            assert result["text"] == "olá"
            assert result["fromUser"] == {"id": CREATOR}
    finally:
        send_tripwire.claim.reset(token)
    emitted, = [json.loads(raw[2:])[1] for kind, raw in conn.log
                if kind == "out" and raw.startswith('42["message",')]
    ref = next(f["data"] for f in _FRAMES if f["event"] == "message" and f["dir"] == "out")
    assert emitted.keys() == ref.keys()
    assert emitted["message"].keys() == ref["message"].keys()
    sent = emitted["message"]
    assert emitted["usersId"] == [int(CREATOR), int(FAN)]
    assert emitted["roomId"] == c._room(FAN)[0]
    assert emitted["currencyCode"] == JOINED_BODY["currencyCode"]
    assert sent["price"] is None and sent["files"] == [] and sent["replyMessage"] is None
    assert sent["senderId"] == int(CREATOR) and sent["content"] == "olá"
    assert len(sent["_id"]) == 24 and int(sent["_id"], 16) > 0
    if outcome in {"echo", "closed_before_send"}:
        assert result["id"] == wid(sent["_id"])
    assert budget.sent == 1
    assert len(conn.urls) == (2 if outcome == "closed_before_send" else 1)
    assert route_checks == [([], 0), ([FAN], len(conn.urls))]


def test_text_dm_unclaimed_refuses_before_room_or_socket(monkeypatch):
    conn = FakeConnect([HANDSHAKE + [lambda: echo_from_wire(conn)]])
    monkeypatch.delenv("OI_CELL_MAP", raising=False)
    monkeypatch.setattr(privacy_ws, "PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn))
    c = client([rooms(room(FAN, 1, sender=FAN))])
    with pytest.raises(send_tripwire.UnclaimedSend) as exc:
        c.send_message(FAN, "olá")
    assert exc.value.detail == {"error": "unclaimed_send", "method": "send_message"}
    assert conn.urls == [] and c.http.calls == []


def test_text_mass_unclaimed_refuses_before_room_or_socket(monkeypatch):
    conn = FakeConnect([AssertionError("unclaimed send opened a socket")])
    monkeypatch.delenv("OI_CELL_MAP", raising=False)
    monkeypatch.setattr(privacy_ws, "PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn))
    c = client()
    with pytest.raises(send_tripwire.UnclaimedSend) as exc:
        c.send_mass_message(text="olá", included_users=[int(FAN)])
    assert exc.value.detail == {"error": "unclaimed_send", "method": "send_mass_message"}
    assert conn.urls == [] and c.http.calls == []


def test_text_dm_pre_send_close_has_one_retry(monkeypatch):
    conn = FakeConnect([[OPEN, ACK, "41"], [OPEN, ACK, "41"], HANDSHAKE])
    monkeypatch.delenv("OI_CELL_MAP", raising=False)
    monkeypatch.setattr(privacy_ws, "PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn))
    c = client([rooms(room(FAN, 1, sender=FAN))])
    budget = send_tripwire.Budget("fixture", lambda: None)
    token = send_tripwire.claim.set(budget)
    try:
        with pytest.raises(privacy_ws.PrivacySendRefused, match="socket closed before send"):
            c.send_message(FAN, "olá")
    finally:
        send_tripwire.claim.reset(token)
    assert len(conn.urls) == 2
    assert budget.sent == 0
    assert not any(kind == "out" and raw.startswith('42["message",') for kind, raw in conn.log)


@pytest.mark.parametrize("both_echoed", [False, True])
def test_text_mass_requires_echo_for_every_recipient(monkeypatch, both_echoed):
    import send_ops

    fan2 = str(int(FAN) + 1)

    def mass_echo(fan_id, room_hex):
        out = next(json.loads(raw[2:])[1] for kind, raw in reversed(conn.log)
                   if kind == "out" and raw.startswith('42["message",'))
        echo = copy.deepcopy(ECHO_BODY)
        echo.update(roomId=room_hex, usersId=[int(CREATOR), int(fan_id)])
        echo["message"].update(out["message"], type="default", sentAt="2026-12-03T12:00:00.000Z")
        return frame("message", echo)

    scripted = [lambda: mass_echo(FAN, oid(1))]
    if both_echoed:
        scripted.append(lambda: mass_echo(fan2, oid(2)))
    conn = FakeConnect([HANDSHAKE + scripted])
    monkeypatch.delenv("OI_CELL_MAP", raising=False)
    monkeypatch.setattr(privacy_ws, "PrivacyWebSocket", partial(PrivacyWebSocket, connect=conn))
    monkeypatch.setattr(privacy_ws, "SEND_ECHO_TIMEOUT_S", .05, raising=False)
    monkeypatch.setattr(send_ops, "check_privacy_mass_quota", lambda _: None)
    monkeypatch.setattr(send_ops, "reserve_privacy_mass", lambda _: None)
    c = client()
    budget = send_tripwire.Budget("fixture-mass", lambda: None)
    token = send_tripwire.claim.set(budget)
    try:
        if both_echoed:
            got = c.send_mass_message(text="olá", included_users=[int(FAN), int(fan2)])
            assert got["recipients"] == [int(FAN), int(fan2)]
        else:
            with pytest.raises(privacy_ws.PrivacySendUnconfirmed):
                c.send_mass_message(text="olá", included_users=[int(FAN), int(fan2)])
    finally:
        send_tripwire.claim.reset(token)


class Client(shim.PrivacyShimClient):
    gate: threading.Event | None = None

    def get_messages(self, *_a, **_k):
        raise AssertionError("listener must never call get_messages")

    def list_chats(self, **kw):
        if self.gate is not None:
            self.gate.wait(5)
        return super().list_chats(**kw)


def client(rooms: list | None = None) -> Client:
    responses: dict = {ROOMS_1: [], ROOMS_2: []}
    for body in rooms or []:
        responses[ROOMS_1].append(body)
        if isinstance(body, dict):
            responses[ROOMS_2].append({"rooms": []})
    return Client(PrivacySession({"token": TOKEN}), http=FakeHttp(responses), check_send_route=lambda: None)


def room(fan: str, n: int, *, sender: str, unread: int = 0, sent_n: int | None = None) -> dict:
    r = copy.deepcopy(_ROOMS_BODY["rooms"][0])
    r["roomId"] = f"6b0de058{int(fan):08x}a0{int(fan) % 2**24:06x}"
    r["recipient"]["id"] = int(fan)
    r["lastMessage"].update({"_id": oid(n), "senderId": int(sender), "content": f"ROOMTEXT {oid(n)[-4:]}",
                             "sentAt": f"2026-12-02T10:00:{n if sent_n is None else sent_n:02d}.000Z"})
    r["unreadCount"] = unread
    return r


def rooms(*rs: dict) -> dict:
    return {"rooms": list(rs)}


class Sleeper:
    def __init__(self, conn: FakeConnect, *, stop_after: int | None = None, hold_after: int | None = None,
                 retry_hold_after: int | None = 1):
        self.conn = conn
        self.ws: PrivacyWebSocket | None = None
        self.delays: list[float] = []
        self.retries: list[float] = []
        self.stop_after = stop_after
        self.hold_after = hold_after
        self.retry_hold_after = retry_hold_after
        self.ticks = 0
        self.tick_actions: list = []

    async def __call__(self, delay: float) -> None:
        if delay == REFRESH_TICK_S:
            self.ticks += 1
            if self.ticks > len(self.tick_actions):
                await asyncio.Future()
            self.tick_actions[self.ticks - 1](delay)
            return
        if self.conn.live:
            self.retries.append(delay)
            if self.retry_hold_after is not None and len(self.retries) >= self.retry_hold_after:
                await asyncio.Future()
            return
        self.delays.append(delay)
        if self.stop_after is not None and len(self.delays) >= self.stop_after:
            self.ws.stop()
        if self.hold_after is not None and len(self.delays) >= self.hold_after:
            await asyncio.Future()


def make(sessions: list, *, rooms_seq: list | None = None, stop_after: int | None = None,
         reconcile_hold_after: int | None = 1, c: Client | None = None, **ws_kw):
    conn = FakeConnect(sessions)
    c = c or client(rooms_seq if rooms_seq is not None else [rooms(), rooms()])
    sleeper = Sleeper(conn, stop_after=stop_after, retry_hold_after=reconcile_hold_after)
    ws = PrivacyWebSocket(c, connect=conn, sleep=sleeper, **ws_kw)
    sleeper.ws = ws
    return ws, conn, c, sleeper


async def collect(ws: PrivacyWebSocket, n: int, *, timeout: float = 2.0) -> list[dict]:
    out: list[dict] = []

    async def run():
        async for ev in ws.events():
            out.append(ev)
            if len(out) >= n:
                ws.stop()

    try:
        await asyncio.wait_for(run(), timeout)
    except asyncio.TimeoutError:
        pass
    return out


async def drain(ws: PrivacyWebSocket, *, timeout: float = 2.0) -> tuple[list[dict], BaseException | None]:
    out: list[dict] = []
    try:
        async def run():
            async for ev in ws.events():
                out.append(ev)
        await asyncio.wait_for(run(), timeout)
    except asyncio.TimeoutError as e:
        return out, e
    except Exception as e:
        return out, e
    return out, None


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def body(ev: dict) -> dict:
    return ev["api2_chat_message"]


def handshake_order_and_pong(fails):
    ws, conn, _c, _s = make([HANDSHAKE + ["2"]])
    asyncio.run(collect(ws, 1, timeout=0.3))
    check(conn.urls == [WS_URL], f"connect url: {conn.urls}", fails)
    check(WS_URL == "wss://service-websocket.privacy.com.br/chat/socket.io/?EIO=4&transport=websocket",
          "socket url from capture facts", fails)
    want = [("connect", WS_URL), ("in", OPEN), ("out", '40{"token":"' + TOKEN + '"}'), ("in", ACK),
            ("out", '42["join"]'), ("in", JOINED), ("in", "2"), ("out", "3")]
    check(conn.log == want, f"handshake order: {conn.log}", fails)


def burst_of_three_fan_messages_oldest_first(fails):
    msgs = [fan_msg(1, "one"), fan_msg(2, "two"), fan_msg(3, "three")]
    ws, _conn, _c, _s = make([HANDSHAKE + [frame("message", m) for m in msgs]])
    events = asyncio.run(collect(ws, 3))
    check([body(e)["id"] for e in events] == [wid(oid(1)), wid(oid(2)), wid(oid(3))],
          f"three events oldest first: {events}", fails)
    check(all(set(e) == {"api2_chat_message"} for e in events), "event kind is api2_chat_message", fails)
    first = body(events[0]) if events else {}
    check(first.get("text") == "one", "fan text kept", fails)
    check(first.get("fromUser") == {"id": FAN}, f"fan send fromUser: {first.get('fromUser')}", fails)
    check(first.get("toUser") == {"id": CREATOR}, f"fan send toUser = creator: {first.get('toUser')}", fails)
    check("chatUserId" not in first, f"fan send carries no chatUserId: {first.get('chatUserId')}", fails)
    check(first.get("createdAt") == "2026-12-02T10:00:01.000+00:00", f"createdAt: {first.get('createdAt')}", fails)


def duplicate_frame_is_one_event(fails):
    m = frame("message", fan_msg(1, "once"))
    ws, _conn, _c, _s = make([HANDSHAKE + [m, m, frame("message", fan_msg(2, "next"))]])
    events = asyncio.run(collect(ws, 2, timeout=0.5))
    check([body(e)["id"] for e in events] == [wid(oid(1)), wid(oid(2))], f"duplicate dropped: {events}", fails)


def creator_echo_carries_to_user(fails):
    ws, _conn, _c, _s = make([HANDSHAKE + [frame("message", ECHO_BODY)]])
    events = asyncio.run(collect(ws, 1))
    b = body(events[0]) if events else {}
    check("fromUser" not in b, f"echo carries no fromUser: {b.get('fromUser')}", fails)
    check(b.get("chatUserId") == int(FAN), f"echo chatUserId = fan: {b.get('chatUserId')}", fails)
    check(b.get("toUser") == {"id": FAN}, f"echo toUser = fan: {b.get('toUser')}", fails)
    check(b.get("media") == [{"id": shim.wide_id("6b0fe5cd00000000a0000003"), "type": "photo"}],
          f"echo media: {b.get('media')}", fails)


def money_never_reaches_the_event(fails):
    sale = copy.deepcopy(SALE_BODY)
    sale["message"].update({"type": "default", "isTip": True, "tipValue": 0.8, "tipCurrencyCode": "EUR", "price": 2.61,
                            "isLocked": True, "sellerBaseAmount": 0.8, "unlockedDate": "2026-12-02T09:35:44.757Z",
                            "isOpened": True, "currencyCode": "EUR"})
    ws, _conn, _c, _s = make([HANDSHAKE + [frame("message", ECHO_BODY), frame("message", sale)]])
    events = asyncio.run(collect(ws, 2))
    check(len(events) == 2, f"both money-bearing messages arrive as plain messages: {len(events)}", fails)

    def keys(x):
        if isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from keys(v)
        elif isinstance(x, list):
            for v in x:
                yield from keys(v)

    for e in events:
        leaked = MONEY & set(keys(e))
        check(not leaked, f"money keys leaked: {leaked}", fails)
        check(set(e) == {"api2_chat_message"}, f"no tip/PPV/unlock event type: {set(e)}", fails)


def non_message_events_are_ignored(fails):
    noise = [frame(f["event"], f["data"]) for f in _FRAMES
             if f["session"] == "creator" and f["dir"] == "in" and f["event"] not in ("message", "joined")]
    noise.append(frame("completed-upload", {"mediaId": oid(9)}))
    check(any("message-lock-status" in n for n in noise), "fixture carries message-lock-status", fails)
    ws, conn, _c, _s = make([HANDSHAKE + noise + [frame("message", fan_msg(4, "real"))]])
    events = asyncio.run(collect(ws, 1))
    check([body(e)["id"] for e in events] == [wid(oid(4))], f"only the message event: {events}", fails)
    sent = [raw for d, raw in conn.log if d == "out"]
    check(not any("message-read" in s or "typing" in s for s in sent), f"never sends read/typing: {sent}", fails)


def test_payloadless_message_skips_translation(monkeypatch):
    payload = fan_msg(4, "real")
    ws, _, _, _ = make([HANDSHAKE + ['42["message"]', frame("message", payload)]])
    translate = ws._translate_message
    translated = []

    def track(data):
        translated.append(data)
        return translate(data)

    monkeypatch.setattr(ws, "_translate_message", track)
    events = asyncio.run(collect(ws, 1))
    assert [body(event)["id"] for event in events] == [wid(oid(4))]
    assert translated == [payload]


def send_typing_is_false_and_stop_ends(fails):
    ws, _conn, _c, _s = make([HANDSHAKE])
    check(asyncio.run(ws.send_typing(FAN)) is False, "send_typing returns False", fails)

    async def scenario():
        task = asyncio.create_task(drain(ws, timeout=2.0))
        await asyncio.sleep(0.05)
        ws.stop()
        return await asyncio.wait_for(task, 1.0)

    out, err = asyncio.run(scenario())
    check(err is None and out == [], f"stop() ends iteration cleanly: {out} {err!r}", fails)


def reconnect_reconciles_changed_unseen_only(fails):
    seen_live = oid(20)
    baseline = rooms(room(FAN, 10, sender=FAN), room(FAN_B, 11, sender=CREATOR),
                     room("10000004", 12, sender="10000004"))
    after = rooms(room(FAN, 13, sender=FAN, unread=3), room("10000004", 20, sender="10000004"),
                  room(FAN_B, 11, sender=CREATOR))
    live_body = fan_msg(20, "live")
    live_body["usersId"] = [int(CREATOR), 10000004]
    live_body["message"]["senderId"] = 10000004
    live = frame("message", live_body)
    ws, conn, c, sleeper = make([HANDSHAKE + [live, SETTLE, ConnectionError("drop")], HANDSHAKE],
                                rooms_seq=[baseline, after])
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    try:
        events = asyncio.run(collect(ws, 2))
    finally:
        logging.getLogger().removeHandler(handler)
    ids = [body(e)["id"] for e in events]
    check(ids == [wid(seen_live), wid(oid(13))], f"live then reconcile emits only changed+unseen: {ids}", fails)
    rec = body(events[1]) if len(events) > 1 else {}
    check(rec.get("fromUser") == {"id": FAN} and rec.get("toUser") == {"id": CREATOR},
          f"reconcile event direction: {rec}", fails)
    leaked = MONEY & set(rec)
    check(not leaked, f"reconcile money keys: {leaked}", fails)
    check(len(sleeper.delays) == 1 and 1 <= sleeper.delays[0] <= 30, f"one backoff 1-30 s: {sleeper.delays}", fails)
    walks = [k for k, _h in c.http.calls if k == ROOMS_1]
    check(len(walks) == 2, f"one walk at first connect, one after reconnect: {len(walks)}", fails)
    check(not any("/chat/messages" in k for k, _h in c.http.calls), "never a thread GET", fails)
    check("unread_gt1_rooms=1" in stream.getvalue(), f"reconcile logs rooms with unread > 1: {stream.getvalue()}",
          fails)


def reconcile_emits_a_creator_head_as_an_echo(fails):
    baseline = rooms(room(FAN, 10, sender=FAN))
    after = rooms(room(FAN, 14, sender=CREATOR))
    ws, _conn, _c, _s = make([HANDSHAKE + [SETTLE, ConnectionError("drop")], HANDSHAKE], rooms_seq=[baseline, after])
    events = asyncio.run(collect(ws, 1))
    b = body(events[0]) if events else {}
    check(b.get("id") == wid(oid(14)), f"reconcile emits the creator head: {events}", fails)
    check("fromUser" not in b and b.get("chatUserId") == int(FAN) and b.get("toUser") == {"id": FAN},
          f"reconcile creator head is an echo: {b}", fails)


def unknown_sender_and_bad_room_are_dropped(fails):
    stranger = fan_msg(50, "who")
    stranger["message"]["senderId"] = 10000009
    from_b = fan_msg(50, "mine")
    from_b["usersId"] = [int(CREATOR), int(FAN_B)]
    from_b["message"]["senderId"] = int(FAN_B)
    nameless = room(FAN_B, 41, sender=CREATOR)
    nameless["recipient"]["id"] = None
    after = rooms(room(FAN, 40, sender=FAN), nameless, room("10000004", 42, sender="10000009"))
    sessions = [HANDSHAKE + [frame("message", stranger), frame("message", from_b), SETTLE, ConnectionError("drop")],
                HANDSHAKE]
    ws, _conn, _c, sleeper = make(sessions, rooms_seq=[rooms(room(FAN, 10, sender=FAN)), after])
    events = asyncio.run(collect(ws, 3, timeout=0.6))
    got = [(body(e)["id"], body(e).get("fromUser")) for e in events]
    check(got == [(wid(oid(50)), {"id": FAN_B}), (wid(oid(40)), {"id": FAN})],
          f"stranger sender, nameless room and stranger head emit nothing, poison no dedupe or head: {got}", fails)
    check(sleeper.retries == [], f"a bad room never fails the reconcile: {sleeper.retries}", fails)


def baseline_skips_an_unknown_sender_head(fails):
    baseline = rooms(room(FAN, 15, sender="10000009"))
    after = rooms(room(FAN, 16, sender=FAN, sent_n=15))
    ws, _conn, _c, _s = make([HANDSHAKE + [SETTLE, ConnectionError("drop")], HANDSHAKE], rooms_seq=[baseline, after])
    events = asyncio.run(collect(ws, 1))
    ids = [body(e)["id"] for e in events]
    check(ids == [wid(oid(16))], f"a stranger baseline head never hides a same-time fan head: {ids}", fails)


def first_connect_is_a_baseline(fails):
    baseline = rooms(room(FAN, 10, sender=FAN, unread=2))
    ws, _conn, c, _s = make([HANDSHAKE], rooms_seq=[baseline])
    events = asyncio.run(collect(ws, 1, timeout=0.3))
    check(events == [], f"first connect emits nothing: {events}", fails)
    check([k for k, _h in c.http.calls].count(ROOMS_1) == 1, "first connect takes the snapshot", fails)


HICCUPS = [("403", lambda: Resp(403, {})), ("429", lambda: Resp(429, {})), ("503", lambda: Resp(503, {})),
           ("challenge", lambda: Resp(403, None, text="<!DOCTYPE html><title>Just a moment...</title>"))]


def one_refusal_then_good_reconcile_resets(fails):
    sessions = [[OPEN, REFUSE], HANDSHAKE + [SETTLE, ConnectionError("drop")], [OPEN, REFUSE], [OPEN, REFUSE],
                HANDSHAKE + [frame("message", fan_msg(5, "ok"))]]
    ws, _conn, _c, _s = make(sessions, rooms_seq=[rooms()] * 3)
    events = asyncio.run(collect(ws, 1))
    check([body(e)["id"] for e in events] == [wid(oid(5))],
          f"no SessionDead, count reset by a good reconcile: {events}", fails)
    sessions = [[OPEN, REFUSE]] * (DEAD_RETRIES - 1) + [HANDSHAKE + [SETTLE, ConnectionError("drop")],
                                                        [OPEN, REFUSE]]
    for name, resp in HICCUPS:
        ws, conn, _c, _s = make(sessions, rooms_seq=[resp()], stop_after=DEAD_RETRIES + 1)
        _out, err = asyncio.run(drain(ws))
        check(isinstance(err, SessionDead) and err.reason == "session_expired" and len(conn.urls) == DEAD_RETRIES + 1,
              f"joined alone never resets the count (reconcile {name} after it): {err!r} after {len(conn.urls)}",
              fails)


def dead_retries_refusals_raise_session_dead(fails):
    sessions = ([[OPEN, REFUSE], OSError("net")] * DEAD_RETRIES)[:-1]
    ws, _conn, _c, sleeper = make(sessions)
    _out, err = asyncio.run(drain(ws))
    check(isinstance(err, SessionDead) and err.reason == "session_expired",
          f"{DEAD_RETRIES} consecutive 44 with network errors between -> SessionDead: {err!r}", fails)
    check(len(sleeper.delays) == 2 * DEAD_RETRIES - 2, f"backs off between failures: {sleeper.delays}", fails)


def list_chats_401_counts_403_does_not(fails):
    refusals = [[OPEN, REFUSE]] * (DEAD_RETRIES - 1)
    ws, conn, _c, _s = make([HANDSHAKE] * DEAD_RETRIES, rooms_seq=[Resp(401, {})] * DEAD_RETRIES)
    _out, err = asyncio.run(drain(ws))
    check(isinstance(err, SessionDead) and len(conn.urls) == DEAD_RETRIES,
          f"{DEAD_RETRIES} joined sessions whose rooms walk 401s -> SessionDead: {err!r} after {len(conn.urls)}",
          fails)
    for name, resp in HICCUPS:
        ws, _conn, _c, _s = make([HANDSHAKE + [SETTLE, ConnectionError("drop")]] + refusals,
                                 rooms_seq=[resp()], stop_after=DEAD_RETRIES)
        _out, err = asyncio.run(drain(ws))
        check(err is None, f"list_chats {name} neither counts nor parks: {err!r}", fails)


def superseded_401_never_kills_the_refreshed_session(fails):
    c = client()

    def replaced():
        c.session.token = NEW
        return Resp(401, {})

    c.http.responses[ROOMS_1] = [replaced]
    ws, conn, _c, _s = make([[OPEN, REFUSE]] * (DEAD_RETRIES - 1) + [HANDSHAKE], c=c, stop_after=DEAD_RETRIES)
    _out, err = asyncio.run(drain(ws))
    check(err is None and len(conn.urls) == DEAD_RETRIES,
          f"a 401 issued on a replaced token never expires the fresh one: {err!r} after {len(conn.urls)}", fails)


def network_errors_never_park(fails):
    sessions = [OSError("net")] * 3 + [HANDSHAKE + [SETTLE, ConnectionError("drop")]] * 3 + [OSError("net")] * 3
    ws, _conn, _c, sleeper = make(sessions, rooms_seq=[Resp(403, {}), Resp(429, {}), Resp(502, {})],
                                  stop_after=len(sessions))
    _out, err = asyncio.run(drain(ws, timeout=3.0))
    check(err is None, f"network/403/429/5xx never park: {err!r}", fails)
    check(len(sleeper.delays) == len(sessions), f"every failure backs off: {len(sleeper.delays)}", fails)
    check(all(1 <= d <= 30 for d in sleeper.delays), f"backoff stays 1-30 s: {sleeper.delays}", fails)
    check(sleeper.delays[-1] >= 15, f"joined without a good reconcile never resets the backoff: {sleeper.delays}",
          fails)


def reconcile_failure_keeps_the_socket_live(fails):
    msgs = [frame("message", fan_msg(n, f"live {n}")) for n in (1, 2)]
    for name, resp in HICCUPS:
        ws, conn, _c, sleeper = make([HANDSHAKE + [SETTLE] + msgs], rooms_seq=[resp() for _ in range(4)],
                                     reconcile_hold_after=4)
        events = asyncio.run(collect(ws, 2))
        retry = sleeper.retries
        check([body(e)["id"] for e in events] == [wid(oid(1)), wid(oid(2))],
              f"live frames still arrive while reconcile {name}s: {events}", fails)
        check(len(conn.urls) == 1 and sleeper.delays == [], f"reconcile {name} never drops the socket: "
              f"{len(conn.urls)} connects, {sleeper.delays}", fails)
        check(len(retry) == 4 and all(1 <= d <= 30 for d in retry) and retry[-1] > retry[0],
              f"reconcile {name} retries on its own growing delay: {retry}", fails)


def good_reconcile_resets_the_backoff(fails):
    sessions = [OSError("net")] * 4 + [HANDSHAKE + [SETTLE, ConnectionError("drop")]]
    ws, _conn, _c, sleeper = make(sessions, rooms_seq=[rooms()], stop_after=len(sessions))
    asyncio.run(drain(ws))
    check(len(sleeper.delays) == 5 and sleeper.delays[3] >= 4 and sleeper.delays[4] <= 1.5,
          f"backoff grows, then resets after a good reconcile: {sleeper.delays}", fails)


def stale_rest_head_is_not_a_new_message(fails):
    baseline = rooms(room(FAN, 10, sender=FAN))
    stale = rooms(room(FAN, 14, sender=FAN))
    ws, _conn, _c, _s = make([HANDSHAKE + [SETTLE, frame("message", fan_msg(15, "live")), ConnectionError("drop")],
                              HANDSHAKE], rooms_seq=[baseline, stale])
    events = asyncio.run(collect(ws, 2, timeout=0.6))
    check([body(e)["id"] for e in events] == [wid(oid(15))],
          f"REST head older than the live head is not emitted: {[body(e)['id'] for e in events]}", fails)


def newer_rest_head_with_a_lower_id_is_new(fails):
    baseline = rooms(room(FAN, 10, sender=FAN))
    after = rooms(room(FAN, 5, sender=FAN, sent_n=30))
    ws, _conn, _c, _s = make([HANDSHAKE + [SETTLE, ConnectionError("drop")], HANDSHAKE], rooms_seq=[baseline, after])
    events = asyncio.run(collect(ws, 1, timeout=0.6))
    check([body(e)["id"] for e in events] == [wid(oid(5))],
          f"recency by sentAt: a later REST head whose ObjectId sorts lower is emitted: {events}", fails)


def platform_notices_are_ignored(fails):
    ws, _conn, _c, _s = make([HANDSHAKE + [frame("message", SALE_BODY), frame("message", fan_msg(8, "real"))]])
    events = asyncio.run(collect(ws, 2, timeout=0.5))
    check(SALE_BODY["message"]["type"] == "saleNotice", "fixture second creator message is a saleNotice", fails)
    check([body(e)["id"] for e in events] == [wid(oid(8))], f"saleNotice frame ignored: {events}", fails)


def stop_cuts_a_reconcile_batch(fails):
    baseline = rooms(room(FAN, 10, sender=FAN), room(FAN_B, 11, sender=FAN_B))
    after = rooms(room(FAN, 12, sender=FAN), room(FAN_B, 13, sender=FAN_B))
    ws, _conn, _c, _s = make([HANDSHAKE + [SETTLE, ConnectionError("drop")], HANDSHAKE], rooms_seq=[baseline, after])
    events = asyncio.run(collect(ws, 1))
    check(len(events) == 1, f"stop() after the first reconcile yield ends the batch: {len(events)}", fails)
    ws, _conn, c, _s = make([HANDSHAKE], rooms_seq=[rooms()])
    c.gate = threading.Event()

    async def scenario():
        task = asyncio.create_task(drain(ws, timeout=2.0))
        await asyncio.sleep(0.1)
        ws.stop()
        try:
            return await asyncio.wait_for(task, 1.0)
        finally:
            c.gate.set()

    out, err = asyncio.run(scenario())
    check(err is None and out == [], f"stop() during an in-flight reconcile ends cleanly: {out} {err!r}", fails)
    baseline = rooms(room(FAN, 10, sender=FAN))
    after = rooms(room(FAN, 12, sender=FAN))
    ws, conn, c, _s = make([HANDSHAKE + [SETTLE, ConnectionError("drop")]], rooms_seq=[baseline, after])

    def arm():
        c.gate = threading.Event()
        return OPEN

    def release():
        c.gate.set()
        time.sleep(0.2)
        return frame("message", fan_msg(30, "ready live"))

    conn.sessions.append([arm, ACK, JOINED, release])
    events = asyncio.run(collect(ws, 1))
    check([body(e)["id"] for e in events] == [wid(oid(12))],
          f"stop() after the last reconcile yield drops a live frame received in the same wait: "
          f"{[body(e)['id'] for e in events]}", fails)


def cancel_during_backoff_leaves_no_tasks(fails):
    ws, _conn, _c, sleeper = make([OSError("net")])
    sleeper.hold_after = 1

    async def scenario():
        task = asyncio.create_task(drain(ws, timeout=2.0))
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    left = asyncio.run(scenario())
    check(len(sleeper.delays) == 1, f"cancel landed during the backoff: {sleeper.delays}", fails)
    check(left == [], f"cancel during backoff leaves no pending tasks: {left}", fails)


def transport_debug_logs_hold_no_token_or_content(fails):
    ws, conn, _c, _s = make([HANDSHAKE])
    asyncio.run(collect(ws, 1, timeout=0.2))
    transport = conn.kwargs[0].get("logger") if conn.kwargs else None
    check(isinstance(transport, logging.Logger), f"connect gets a transport logger: {transport!r}", fails)
    server = Protocol(Side.SERVER, state=State.OPEN)
    server.send_text(frame("message", {"message": {"content": "SECRET-DM-TEXT"}}).encode())
    inbound = b"".join(server.data_to_send())

    def dump(logger) -> str:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            proto = Protocol(Side.CLIENT, state=State.OPEN, logger=logger)
            proto.send_text(('40{"token":"' + TOKEN + '"}').encode())
            proto.receive_data(inbound)
            proto.events_received()
        finally:
            root.removeHandler(handler)
            root.setLevel(logging.WARNING)
        return stream.getvalue()

    head = TOKEN[:16]
    probe = dump(None)
    check(head in probe and "SECRET-DM-TEXT" in probe, "probe: default websockets logger dumps frames at DEBUG", fails)
    text = dump(transport) if isinstance(transport, logging.Logger) else head
    check(head not in text and "SECRET-DM-TEXT" not in text, "transport logger at root DEBUG dumps no frames", fails)


def missing_token_surfaces(fails):
    ws, conn, c, sleeper = make([HANDSHAKE])
    del c.session.token
    _out, err = asyncio.run(drain(ws, timeout=0.5))
    check(err is not None and not isinstance(err, asyncio.TimeoutError) and conn.urls == [] and sleeper.delays == [],
          f"missing token raises at once, never retried: {err!r} {conn.urls} {sleeper.delays}", fails)


def logs_hold_no_content_or_token(fails):
    baseline = rooms(room(FAN, 10, sender=FAN))
    after = rooms(room(FAN, 14, sender=FAN, unread=2))
    sessions = [HANDSHAKE + [frame("message", fan_msg(6, "SECRET-DM-TEXT")), frame("message", ECHO_BODY),
                             SETTLE, ConnectionError("drop")],
                [OPEN, REFUSE], OSError("net"), HANDSHAKE]
    ws, _conn, _c, _s = make(sessions, rooms_seq=[baseline, after])
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(name)s %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        events = asyncio.run(collect(ws, 3))
    finally:
        root.removeHandler(handler)
    text = stream.getvalue()
    check(len(events) == 3, f"log scenario delivered: {len(events)}", fails)
    check(wid(oid(6)) in text, "logs carry message ids", fails)
    for needle in ("SECRET-DM-TEXT", "Mensagem", "ROOMTEXT", TOKEN, TOKEN.split(".")[1], "Synthetic", FAN, CREATOR,
                   "unauthorized"):
        check(needle not in text, f"log leaked {needle[:12]!r}", fails)


def refreshing_client(refresh: list, *, t: float, rooms_seq: list) -> tuple[Client, Clock]:
    clock = Clock(t)
    responses: dict = {ROOMS_1: list(rooms_seq), ROOMS_2: [{"rooms": []}] * len(rooms_seq), REFRESH: refresh}
    return Client(PrivacySession({"token": OLD}), http=FakeHttp(responses), now=clock,
                  check_send_route=lambda: None), clock


def token_frames(conn: FakeConnect) -> list[str]:
    return [json.loads(raw[2:])["token"] for d, raw in conn.log if d == "out" and raw.startswith("40")]


def idle_socket_refreshes_and_reconnect_uses_new_token(fails):
    c, clock = refreshing_client([refreshed()], t=IAT + 60, rooms_seq=[rooms(), rooms()])
    ws, conn, _c, sleeper = make([HANDSHAKE + [0.3, ConnectionError("drop")], HANDSHAKE], c=c)
    sleeper.tick_actions = [lambda _d: setattr(clock, "t", DUE)]
    asyncio.run(collect(ws, 1, timeout=0.8))
    calls = [k for k, _h in c.http.calls if k == REFRESH]
    check(sleeper.ticks >= 1, f"socket up runs the refresh timer: {sleeper.ticks}", fails)
    check(len(calls) == 1, f"idle socket in the due window: one refresh, got {len(calls)}", fails)
    frames = token_frames(conn)
    check(len(frames) == 2 and frames[-1] == NEW, "reconnect 40 frame carries the refreshed token", fails)

    c, clock = refreshing_client([refreshed()], t=DUE, rooms_seq=[rooms()])
    ws, conn, _c, _s = make([HANDSHAKE], c=c)
    asyncio.run(collect(ws, 1, timeout=0.3))
    check(len([k for k, _h in c.http.calls if k == REFRESH]) == 1 and token_frames(conn) == [NEW],
          "due before connect: refreshed first, 40 frame carries the new token", fails)


def refresh_failure_never_counts_as_auth_failure(fails):
    c, _clock = refreshing_client([Resp(500, None)] * 3, t=DUE, rooms_seq=[rooms()])
    sessions = [[OPEN, REFUSE]] * (DEAD_RETRIES - 1) + [HANDSHAKE + [SETTLE, ConnectionError("drop")]]
    ws, conn, _c, _s = make(sessions, c=c, stop_after=DEAD_RETRIES)
    _out, err = asyncio.run(drain(ws))
    calls = [k for k, _h in c.http.calls if k == REFRESH]
    check(err is None and len(conn.urls) == DEAD_RETRIES,
          f"failed refresh plus {DEAD_RETRIES - 1} refusals never parks: {err!r} after {len(conn.urls)}", fails)
    check(len(calls) == 1, f"failed refresh tried once, spaced on reconnect: {len(calls)}", fails)
    check(token_frames(conn) == [OLD] * DEAD_RETRIES, "failed refresh keeps the old token", fails)


def failed_tick_retries_on_the_next_tick(fails):
    exp = IAT + 21600
    c, clock = refreshing_client([Resp(500, None), refreshed()], t=IAT + 60, rooms_seq=[rooms()])
    ws, _conn, _c, sleeper = make([HANDSHAKE], c=c)

    def advance(delay):
        clock.t += delay

    sleeper.tick_actions = [lambda _d: setattr(clock, "t", exp - REFRESH_RETRY_S - 1), advance]
    asyncio.run(collect(ws, 1, timeout=0.5))
    calls = [k for k, _h in c.http.calls if k == REFRESH]
    check(len(calls) == 2 and c.session.token == NEW,
          f"failed tick near exp retried on the next tick before exp: {len(calls)} refreshes", fails)


def open_frame_reads_the_latest_token(fails):
    c, clock = refreshing_client([refreshed()], t=IAT + 60, rooms_seq=[rooms()])
    ws, conn, _c, sleeper = make([[0.2] + HANDSHAKE], c=c)
    sleeper.tick_actions = [lambda _d: setattr(clock, "t", DUE)]
    asyncio.run(collect(ws, 1, timeout=0.5))
    check(token_frames(conn) == [NEW], "refresh between connect and the open frame: 40 frame carries it", fails)


class CrashingRefresh(Client):
    crash = False

    def refresh_if_due(self):
        if self.crash:
            self.crash = False
            raise RuntimeError("SECRET-CRASH")
        super().refresh_if_due()


def refresh_timer_crash_reconnects(fails):
    c = CrashingRefresh(PrivacySession({"token": TOKEN}), check_send_route=lambda: None,
                        http=FakeHttp({ROOMS_1: [rooms(), rooms()], ROOMS_2: [{"rooms": []}] * 2}))
    ws, conn, _c, sleeper = make([HANDSHAKE, HANDSHAKE], c=c)
    sleeper.tick_actions = [lambda _d: setattr(c, "crash", True)]
    with LogCapture() as logs:
        asyncio.run(collect(ws, 1, timeout=0.5))
    check(len(conn.urls) == 2 and len(sleeper.delays) == 1,
          f"timer crash reconnects after one backoff: {len(conn.urls)} connects, {sleeper.delays}", fails)
    check("RuntimeError" in logs.text() and "SECRET-CRASH" not in logs.text(),
          "timer crash logged by type only", fails)


def pre_connect_refresh_crash_reconnects(fails):
    c = CrashingRefresh(PrivacySession({"token": TOKEN}), check_send_route=lambda: None,
                        http=FakeHttp({ROOMS_1: [rooms()], ROOMS_2: [{"rooms": []}]}))
    c.crash = True
    ws, conn, _c, sleeper = make([HANDSHAKE + [frame("message", fan_msg(1, "one"))]], c=c)
    got = asyncio.run(collect(ws, 1, timeout=0.5))
    check(len(got) == 1 and len(conn.urls) == 1 and len(sleeper.delays) == 1,
          f"pre-connect refresh crash backs off then connects: {len(got)} events, {len(conn.urls)} connects, "
          f"{sleeper.delays}", fails)


class StoppingRefresh(Client):
    ws: PrivacyWebSocket | None = None

    def refresh_if_due(self):
        self.ws.stop()


def stop_during_pre_connect_refresh_never_connects(fails):
    c = StoppingRefresh(PrivacySession({"token": TOKEN}), http=FakeHttp({}), check_send_route=lambda: None)
    ws, conn, _c, _s = make([HANDSHAKE], c=c)
    c.ws = ws
    _out, err = asyncio.run(drain(ws, timeout=0.5))
    check(err is None and conn.urls == [], f"stop during refresh ends without a connect: {err!r} {conn.urls}", fails)


def closing_at_a_yield_cancels_session_tasks(fails):
    ws, _conn, _c, _s = make([HANDSHAKE + [frame("message", fan_msg(1, "one"))]])

    async def scenario():
        events = ws.events()
        await asyncio.wait_for(events.__anext__(), 2)
        await events.aclose()
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    left = asyncio.run(scenario())
    check(left == [], f"closing events() at a yield cancels the session tasks at once: {left}", fails)


def main() -> int:
    logging.getLogger().addHandler(logging.NullHandler())
    fails: list[str] = []
    for case in (handshake_order_and_pong, burst_of_three_fan_messages_oldest_first, duplicate_frame_is_one_event,
                 creator_echo_carries_to_user, money_never_reaches_the_event, non_message_events_are_ignored,
                 send_typing_is_false_and_stop_ends, reconnect_reconciles_changed_unseen_only,
                 reconcile_emits_a_creator_head_as_an_echo, unknown_sender_and_bad_room_are_dropped,
                 first_connect_is_a_baseline, baseline_skips_an_unknown_sender_head, one_refusal_then_good_reconcile_resets,
                 dead_retries_refusals_raise_session_dead, list_chats_401_counts_403_does_not,
                 superseded_401_never_kills_the_refreshed_session,
                 network_errors_never_park, reconcile_failure_keeps_the_socket_live,
                 good_reconcile_resets_the_backoff, stale_rest_head_is_not_a_new_message,
                 newer_rest_head_with_a_lower_id_is_new, missing_token_surfaces,
                 platform_notices_are_ignored, stop_cuts_a_reconcile_batch, cancel_during_backoff_leaves_no_tasks,
                 transport_debug_logs_hold_no_token_or_content, logs_hold_no_content_or_token,
                 idle_socket_refreshes_and_reconnect_uses_new_token, refresh_failure_never_counts_as_auth_failure,
                 failed_tick_retries_on_the_next_tick, open_frame_reads_the_latest_token,
                 refresh_timer_crash_reconnects, pre_connect_refresh_crash_reconnects,
                 stop_during_pre_connect_refresh_never_connects,
                 closing_at_a_yield_cancels_session_tasks):
        try:
            case(fails)
        except Exception as e:
            fails.append(f"{case.__name__}: raised {type(e).__name__}: {e}")
    for f in fails:
        print(f"FAIL {f}")
    print(f"test_ws: {len(fails)} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
