from __future__ import annotations

import asyncio
import contextlib
import logging
import sys

from test_ws import CREATOR, FAN, FAN_B, HANDSHAKE, SETTLE, Resp, check, fan_msg, frame, make, room, rooms


def missed_messages_call_back_once_after_the_last_message(fails):
    base = rooms(room(FAN, 10, sender=FAN), room(FAN_B, 11, sender=FAN_B))
    three = rooms(room(FAN, 13, sender=FAN, unread=3), room(FAN_B, 11, sender=FAN_B))
    quiet = rooms(room(FAN, 13, sender=FAN, unread=1), room(FAN_B, 11, sender=FAN_B, unread=4))
    drop = [SETTLE, ConnectionError("drop")]
    live = frame("message", fan_msg(13, "third"))
    twin_body = fan_msg(14, "same instant")
    twin_body["message"]["sentAt"] = fan_msg(13, "")["message"]["sentAt"]
    twin = frame("message", twin_body)
    old_b = room(FAN_B, 11, sender=FAN_B, unread=4)
    for label, sessions, bodies, want in (
            ("three missed", [HANDSHAKE + drop, HANDSHAKE], [base, three], ["message", "missed"]),
            ("one new, maybe more behind it", [HANDSHAKE + drop, HANDSHAKE], [base, quiet], ["message", "missed"]),
            ("the creator answered from elsewhere during the gap", [HANDSHAKE + drop, HANDSHAKE],
             [base, rooms(room(FAN, 13, sender=CREATOR), room(FAN_B, 11, sender=FAN_B))], ["message", "missed"]),
            ("live message before the retried rooms read, unread 1", [HANDSHAKE + drop, HANDSHAKE + [SETTLE, live]],
             [base, Resp(503, {}), quiet], ["message", "missed"]),
            ("first connect", [HANDSHAKE], [three], []),
            ("third connect", [HANDSHAKE + drop, HANDSHAKE + drop, HANDSHAKE], [base, three, three],
             ["message", "missed"]),
            ("live message before the retried rooms read", [HANDSHAKE + drop, HANDSHAKE + [SETTLE, live]],
             [base, Resp(503, {}), three], ["message", "missed"]),
            ("rooms read lost with its session", [HANDSHAKE + drop, HANDSHAKE + [SETTLE, live] + drop, HANDSHAKE],
             [base, Resp(503, {}), three], ["message", "missed"]),
            ("missed message with the known head's timestamp", [HANDSHAKE + drop, HANDSHAKE],
             [base, rooms(room(FAN, 14, sender=FAN, unread=2, sent_n=10))], ["message", "missed"]),
            ("two live messages with one timestamp, the rooms name the first",
             [HANDSHAKE + [SETTLE, live, twin] + drop, HANDSHAKE], [base, three], ["message", "message"]),
            ("a head from neither side of the room", [HANDSHAKE + drop, HANDSHAKE],
             [base, rooms(room(FAN, 14, sender="10000009", unread=3))], []),
            ("first rooms read failed, then a gap", [HANDSHAKE + [SETTLE, live] + drop, HANDSHAKE],
             [Resp(503, {}), rooms(room(FAN, 15, sender=FAN, unread=3), old_b)], ["message", "message", "missed"]),
            ("first rooms read failed, a gap in a room not seen yet", [HANDSHAKE + [SETTLE, live] + drop, HANDSHAKE],
             [Resp(503, {}), rooms(room(FAN, 13, sender=FAN, unread=2), room(FAN_B, 14, sender=FAN_B, unread=1))],
             ["message", "message"]),
            ("first rooms read failed with nothing seen, then two drops", [HANDSHAKE + drop, HANDSHAKE + drop, HANDSHAKE],
             [Resp(503, {}), three, three], ["missed"]),
            ("no rooms read twice, then a live message and a drop",
             [HANDSHAKE + drop, HANDSHAKE + [SETTLE, live] + drop, HANDSHAKE],
             [Resp(503, {}), Resp(503, {}), rooms(room(FAN, 13, sender=FAN), old_b)], ["message", "missed"]),
            ("first rooms read retried on its own session", [HANDSHAKE], [Resp(503, {}), three], []),
            ("first rooms read retried without a gap", [HANDSHAKE + [SETTLE, live]],
             [Resp(503, {}), rooms(room(FAN, 13, sender=FAN, unread=3), old_b)], ["message"])):
        got: list[str] = []
        ws, _conn, _c, _s = make(sessions, rooms_seq=bodies, reconcile_hold_after=2 if "retried" in label else 1,
                                 on_missed=lambda: got.append("missed"))

        async def run():
            async for _ in ws.events():
                got.append("message")

        with contextlib.suppress(asyncio.TimeoutError):
            asyncio.run(asyncio.wait_for(run(), 1.0))
        check(got == want, f"missed callback, {label}: {got}", fails)


def main() -> int:
    logging.getLogger().addHandler(logging.NullHandler())
    fails: list[str] = []
    missed_messages_call_back_once_after_the_last_message(fails)
    for f in fails:
        print(f"FAIL {f}")
    print(f"test_ws_missed: {len(fails)} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
