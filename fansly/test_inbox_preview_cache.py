from __future__ import annotations

import json
import sys
import time
import types

import _service_path  # noqa: F401
import fansly_shim as shim
from fansly_client import API_BASE, FanslyAPIError
from fansly_ws import FanslyWebSocket
from stateful_fake import StatefulFansly


class Inbox(StatefulFansly):
    fail: str | None = None
    dead = False
    empty: str | None = None
    after_read = None
    carry_deleted = False

    def request(self, method, url, params=None, **kw):
        path = url.removeprefix(API_BASE)
        response = super().request(method, url, params=params, **kw)
        if path == "/messaging/groups":
            carried = response._payload["response"]["aggregationData"]
            carried["messages"] = [m for m in carried["messages"] if self.carry_deleted and m.get("deletedAt")]
        if (method, path) == ("GET", "/message"):
            if params["groupId"] == self.fail:
                raise FanslyAPIError("GET /message -> 500")
            if self.dead:
                refused = FanslyAPIError("GET /message -> 401")
                refused.session_refused = True
                raise refused
            if params["groupId"] == self.empty:
                response._payload["response"]["messages"] = []
            hook, self.after_read = self.after_read, None
            if hook:
                hook()
        return response


def main() -> int:
    fails: list[str] = []

    def check(cond: bool, label: str) -> None:
        if not cond:
            fails.append(label)

    def read(client) -> tuple[list[dict], int]:
        before = len(client.http.calls)
        rows = client.list_chats(limit=20)["list"]
        return rows, sum(c[:2] == ("GET", "/message") for c in client.http.calls[before:])

    def same_as_cold(client, label: str, want: int | None = None) -> list[dict]:
        warm, gets = read(client)
        cold, _ = read(client.http.client())
        check(warm == cold, f"{label}: warm rows differ from cold\n    warm {warm}\n    cold {cold}")
        check(want is None or gets == want, f"{label}: {gets} GET /message, want {want}")
        return warm

    def text(rows: list[dict], gid: str) -> str | None:
        return next((r["lastMessage"] or {}).get("text") for r in rows if r["id"] == gid)

    clock = types.SimpleNamespace(now=1000.0)

    def monotonic() -> float:
        clock.now += 1e-6
        return clock.now

    real = shim.time
    shim.time = types.SimpleNamespace(time=time.time, sleep=time.sleep, monotonic=monotonic)
    try:
        fake = Inbox()
        client = fake.client()
        ours, other = list(fake.groups)
        first, gets = read(client)
        check(gets == 2 and all(r["lastMessage"] for r in first), f"cold read fills 2 previews, got {gets} {first}")
        clock.now += 1
        check(same_as_cold(client, "unchanged page", want=0) == first, "unchanged page: rows moved")

        clock.now += 1
        sent = client.send_message(ours, "synthetic new last")
        rows = same_as_cold(client, "one new lastMessageId", want=1)
        check(text(rows, ours) == "synthetic new last", f"new last message shows, got {rows}")

        clock.now += 1
        client.unsend_message(sent["id"])
        clock.now += 1
        rows = same_as_cold(client, "own unsend", want=1)
        check(text(rows, ours) == "synthetic tip note", f"unsent text is gone, got {rows}")
        clock.now += 1
        same_as_cold(client, "after the unsend settled", want=0)

        clock.now += 1
        last = fake.groups[other]["lastMessageId"]
        fake.messages[last]["content"] = "synthetic edit 1"
        client.get_messages(other, limit=25)
        rows = same_as_cold(client, "edit seen by a thread read", want=0)
        check(text(rows, other) == "synthetic edit 1", f"edited text shows, got {rows}")
        fake.messages[last]["content"] = "synthetic edit 2"
        clock.now += shim._PREVIEW_TTL_S
        rows = same_as_cold(client, "edit nobody opened, past the age limit")
        check(text(rows, other) == "synthetic edit 2", f"edited text shows, got {rows}")

        clock.now += 1
        sent = client.send_message(ours, "synthetic racing")
        fake.after_read = lambda: client.unsend_message(sent["id"])
        rows, _ = read(client)
        check(text(rows, ours) == "synthetic tip note", f"a read racing an unsend shows no deleted text, got {rows}")
        clock.now += 1
        rows = same_as_cold(client, "unsend during a preview read")
        check(text(rows, ours) == "synthetic tip note", f"racing read not kept, got {rows}")

        for told in (True, False):
            fake = Inbox()
            client = fake.client()
            read(client)
            clock.now += 1
            last = fake.messages[fake.groups[ours]["lastMessageId"]]
            last["deletedAt"] = int(time.time())
            if told:
                FanslyWebSocket(client)._translate({"t": 10000, "d": json.dumps(
                    {"serviceId": 5, "event": json.dumps({"type": 10, "message": last})})})
            fake.carry_deleted = not told
            label = "fan unsend on the socket" if told else "last message marked deleted in the page"
            clock.now += 1
            rows = same_as_cold(client, label, want=1)
            check(text(rows, ours) == "synthetic locked set", f"{label}: deleted text is gone, got {rows}")
            clock.now += 1
            same_as_cold(client, f"{label}, settled", want=0)

        for fault in ("fail", "empty"):
            fake = Inbox()
            client = fake.client()
            setattr(fake, fault, other)
            rows, _ = read(client)
            check(text(rows, other) is None, f"{fault}: no preview to show, got {rows}")
            setattr(fake, fault, None)
            clock.now += 1
            rows = same_as_cold(client, f"after a preview read that was {fault}", want=1)
            check(text(rows, other) is not None, f"{fault}: preview comes back, got {rows}")

        a, b = Inbox(), Inbox()
        b.messages[b.groups[other]["lastMessageId"]]["content"] = "synthetic second creator"
        ca, cb = a.client(), b.client()
        read(ca)
        rows, gets = read(cb)
        check(gets == 2 and text(rows, other) == "synthetic second creator",
              f"two Creators never share a preview, got {gets} {rows}")
        check(text(read(ca)[0], other) != "synthetic second creator", "first Creator keeps its own preview")

        cap, shim._PREVIEW_MAX = shim._PREVIEW_MAX, 1
        try:
            client = Inbox().client()
            read(client)
            clock.now += 1
            check(read(client)[1] >= 1, "a full cache drops its oldest preview")
        finally:
            shim._PREVIEW_MAX = cap
    finally:
        shim.time = real

    dead = Inbox()
    dead.dead = True
    client = dead.client()
    try:
        client.list_chats(limit=20)
        fails.append("a confirmed session death on a preview read must raise, not answer the inbox")
    except FanslyAPIError as e:
        check(e.session_refused, f"session death: raised {e!r}")
    check(sum(c[:2] == ("GET", "/message") for c in dead.calls) == 1,
          f"session death: the backfill stops at the first refused read, got {dead.calls}")

    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("inbox previews: unchanged page 0 GET /message, one new last message 1, warm rows equal cold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
