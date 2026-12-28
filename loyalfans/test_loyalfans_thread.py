from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service" / "tests"))
import _harness

_harness.bootstrap()
sys.path.insert(0, str(ROOT / "fanvue"))
sys.path.insert(0, str(ROOT / "loyalfans"))

import requests

from loyalfans_session import LoyalFansAPIError
from loyalfans_thread import ThreadIncomplete, sent_ms, walk
from test_loyalfans_client import Rig, fixture, rig
from test_loyalfans_session import refusal

FAN = "SYNTHETIC-fan-uid-0000000000000000000000000a1"
OTHER = "SYNTHETIC-fan-uid-0000000000000000000000000a2"
S0 = 1767323045
TEXT = "synthetic message"


def uid(second: int, n: int = 0) -> str:
    return f"{S0 + second:08x}{n:016x}"


def raw(u: str, ms: int, **more: Any) -> dict:
    return {"uid": u, "created_at": {"date": "2026-01-02 03:04:05", "timestamp": str(ms)}, "own": False,
            "message": TEXT, **more}


def plain(n: int) -> list[tuple[str, int]]:
    return [(uid(60 * i), (S0 + 60 * i) * 1000 + i) for i in range(n)]


class Pages:
    def __init__(self, rows: list[tuple[str, int]], cut: str = "uid") -> None:
        self.rows, self.cut, self.asked = list(rows), cut, []

    def __call__(self, mid: str | None) -> dict:
        self.asked.append(mid)
        rows = [r for r in self.rows if mid is None or r[0] < mid]
        rows.sort(key=(lambda r: r[0]) if self.cut == "uid" else (lambda r: (r[1], r[0])), reverse=True)
        page = rows[:20]
        if not page:
            raise LoyalFansAPIError("past the end", status_code=404)
        page.sort(key=lambda r: r[1], reverse=True)
        body: dict[str, Any] = {"messages": [raw(*r) for r in page]}
        if len(page) == 20:
            body["mid_token"] = min(u for u, _ in page)
        return body


def uids(rows: list[dict]) -> list[str]:
    return [r["uid"] for r in rows]


def in_time(rows: list[tuple[str, int]]) -> list[str]:
    return [u for u, ms in sorted(rows, key=lambda r: (r[1], r[0]), reverse=True)]


def test_same_second_pair_with_reversed_ids_is_sorted_by_milliseconds() -> None:
    bodies = {None: fixture("thread"), "695731a90000000000000f11": fixture("thread_older")}
    got = walk(lambda mid: bodies[None if mid is None else "695731a90000000000000f11"])
    assert uids(got.rows)[3:5] == ["695734b50000000000000001", "695734b50000000000000002"]
    assert got.ended and len(got.rows) == 25
    turned = Pages([(uid(1, 2), S0 * 1000 + 1004), (uid(1, 1), S0 * 1000 + 1732), (uid(0), S0 * 1000)])
    assert uids(walk(turned).rows) == [uid(1, 1), uid(1, 2), uid(0)]


def test_same_millisecond_pair_is_sorted_by_uid() -> None:
    body = fixture("thread")
    del body["mid_token"]
    assert uids(walk(lambda mid: body).rows)[6:8] == ["6957343d0000000000000f07", "6957343d0000000000000f06"]


def test_page_edge_through_a_same_second_pair_loses_no_row() -> None:
    pair = [(uid(600, 2), (S0 + 600) * 1000 + 4), (uid(600, 1), (S0 + 600) * 1000 + 732)]
    older = [(uid(-60 * i), (S0 - 60 * i) * 1000) for i in range(30)]
    newer = [(uid(1000 + i), (S0 + 1000 + i) * 1000) for i in range(19)]
    everything = pair + older + newer
    for cut in ("uid", "time"):
        pages = Pages(everything, cut)
        got = walk(pages)
        assert uids(got.rows) == in_time(everything), cut
        assert pages.asked[1] == uid(1000), cut


def test_a_page_that_is_one_second_goes_on_from_its_mid_token() -> None:
    burst = [(uid(0, n), S0 * 1000 + n) for n in range(45)]
    pages = Pages(burst)
    assert uids(walk(pages).rows) == in_time(burst)
    assert pages.asked == [None, uid(0, 25), uid(0, 5)]


def test_thread_of_exactly_20_ends_whole() -> None:
    pages = Pages(plain(20))
    got = walk(pages)
    assert uids(got.rows) == in_time(plain(20)) and got.ended
    assert pages.asked == [None, uid(60)]
    same_second = [(uid(0, n), S0 * 1000 + n) for n in range(20)]
    got = walk(Pages(same_second))
    assert len(got.rows) == 20 and got.ended


def test_a_missing_mid_token_ends_the_walk_before_the_no_new_uid_check() -> None:
    first, again = Pages(plain(20))(None), Pages(plain(20))(uid(60))
    assert "mid_token" not in again and uids(again["messages"]) == [uid(0)]
    assert walk(lambda mid: first if mid is None else again).ended


def test_a_full_page_with_no_new_uid_is_incomplete_never_a_shorter_thread() -> None:
    body = Pages(plain(40))(None)
    e = refusal(lambda: walk(lambda mid: body))
    assert type(e) is ThreadIncomplete and isinstance(e, LoyalFansAPIError)


def test_a_first_page_404_is_incomplete_on_a_known_chat_and_a_404_otherwise() -> None:
    e = refusal(lambda: walk(Pages([]), known=True))
    assert type(e) is ThreadIncomplete and e.status_code == 404
    e = refusal(lambda: walk(Pages([])))
    assert type(e) is LoyalFansAPIError and e.status_code == 404
    assert type(refusal(lambda: walk(lambda mid: {"messages": []}, known=True))) is ThreadIncomplete


def test_a_fault_in_the_middle_is_never_a_shorter_thread() -> None:
    pages = Pages(plain(40))
    for status in (500, 429, 503):
        def broken(mid: str | None) -> dict:
            if mid is None:
                return pages(None)
            raise LoyalFansAPIError("x", status_code=status)
        assert refusal(lambda: walk(broken)).status_code == status


def test_the_walk_reaches_back_to_an_older_second_or_the_end() -> None:
    rows = plain(100)
    pages = Pages(rows)
    got = walk(pages, since_ms=rows[70][1])
    assert uids(got.rows) == in_time(rows[70:]) and len(pages.asked) == 2
    gone = Pages(rows[:70] + rows[71:])
    got = walk(gone, since_ms=rows[70][1])
    assert uids(got.rows) == in_time(rows[71:]) and len(gone.asked) == 2
    assert uids(walk(Pages(rows[71:]), since_ms=rows[70][1]).rows) == in_time(rows[71:])


def test_an_older_millisecond_in_the_settled_second_does_not_end_the_walk() -> None:
    late = (uid(0, 1), S0 * 1000 + 100)
    newer = [(uid(10 + i), (S0 + 10 + i) * 1000) for i in range(19)]
    rows = [(uid(-9), (S0 - 9) * 1000), late, *newer]
    pages = Pages(rows)
    assert uids(walk(pages, since_ms=S0 * 1000 + 900).rows) == in_time([late, *newer])
    assert len(pages.asked) == 2


def test_a_message_of_the_settled_second_does_not_end_the_walk() -> None:
    settled = (uid(0, 9), S0 * 1000 + 500)
    newer = [(uid(10 + i), (S0 + 10 + i) * 1000) for i in range(19)]
    for cut, ms in (("uid", 900), ("uid", 100), ("time", 900), ("time", 100)):
        late = (uid(0, 1), S0 * 1000 + ms)
        pages = Pages([(uid(-9), (S0 - 9) * 1000), settled, late, *newer], cut)
        assert uids(walk(pages, since_ms=settled[1]).rows) == in_time([settled, late, *newer]), (cut, ms)


def test_a_walk_to_n_rows_stops_early_and_never_shows_half_a_second() -> None:
    rows = plain(60)
    pages = Pages(rows)
    got = walk(pages, rows=20)
    assert uids(got.rows) == in_time(rows)[:19] and not got.ended and pages.asked == [None]
    got = walk(Pages(rows), rows=25)
    assert len(got.rows) >= 25 and uids(got.rows) == in_time(rows)[:len(got.rows)]
    assert len(walk(Pages(plain(7)), rows=20).rows) == 7


def test_a_walk_from_an_anchor_goes_older_and_a_404_there_is_the_end() -> None:
    rows = plain(30)
    got = walk(Pages(rows), start=rows[10], rows=20)
    assert uids(got.rows) == in_time(rows[:10]) and got.ended
    got = walk(Pages(rows), start=rows[0], rows=20)
    assert got.rows == [] and got.ended
    newest = Pages(rows)(None)
    assert type(refusal(lambda: walk(lambda mid: newest, start=rows[10], rows=20))) is ThreadIncomplete


def test_a_walk_from_an_anchor_leaves_out_what_is_not_older_than_it() -> None:
    anchor, handed_on = (uid(100, 9), (S0 + 100) * 1000 + 4), (uid(100, 1), (S0 + 100) * 1000 + 732)
    burst = [(uid(50, n), (S0 + 50) * 1000 + n) for n in range(25)]
    got = walk(Pages([anchor, handed_on, *burst, *plain(1)]), start=anchor, rows=1)
    assert uids(got.rows)[:25] == in_time(burst)


def test_a_row_without_a_usable_uid_or_time_fails_the_walk() -> None:
    for row in ({}, raw("x", 1767323045187), raw(uid(0), 1767323045), {"uid": uid(0), "created_at": None}):
        assert isinstance(refusal(lambda: walk(lambda mid: {"messages": [row]})), LoyalFansAPIError), row


class World:
    """The site's measured read behaviour, for one creator."""

    def __init__(self) -> None:
        self.chats: dict[str, dict] = {}
        self.counter = 0
        self.calls: list[str] = []
        self.before: dict[str, Any] = {}
        self.broken: dict[tuple[str, str | None], Any] = {}

    def fan_writes(self, fan: str, second: int) -> None:
        chat = self.chats.setdefault(fan, {"rows": [], "read": True, "counted": False})
        chat["rows"].append((uid(second, int(fan[-1])), (S0 + second) * 1000 + 187))
        chat["read"] = False
        self.counter += not chat["counted"]
        chat["counted"] = True

    def creator_reads_on_the_site(self, fan: str) -> None:
        chat = self.chats[fan]
        self.counter -= chat["counted"]
        chat.update(read=True, counted=False)

    def newest(self, fan: str) -> tuple[str, int]:
        return self.chats[fan]["rows"][-1]

    def _inbox_row(self, fan: str) -> dict:
        return {"read": self.chats[fan]["read"], "partner": {"uid": fan},
                "last_message": {"uid": self.newest(fan)[0], "message": TEXT, "own": False}}

    def __getitem__(self, key: str) -> Any:
        return lambda request: self.answer(key, request)

    def answer(self, key: str, request: requests.PreparedRequest) -> Any:
        url = urlsplit(key.split(" ")[1])
        path = url.path.removeprefix("/api/")
        name = {"v2/messages": "row", "v1/messages/unread/counter": "counter", "v1/messages/unread": "unread",
                "v1/auth/refresh-token": "refresh"}.get(path)
        assert name or path.startswith("v1/messages/with/"), path
        name = name or "thread"
        self.calls.append(name)
        if callable(step := self.before.pop(name, None)):
            if (instead := step()) is not None:
                return instead
        about = (json.loads(request.body)["user_uid"] if name == "row"
                 else path.rsplit("/", 1)[1] if name == "thread" else None)
        if (name, about) in self.broken:
            return self.broken[name, about]
        if name == "refresh":
            return 401, {"error": "invalid_token"}
        if name == "counter":
            return 200, {"messages_count": self.counter}
        if name == "unread":
            return 200, {"conversations": [
                {"partner": {"uid": f}, "last_message": {"message_uid": self.newest(f)[0], "message": TEXT,
                                                         "sent_at": {"timestamp": str(self.newest(f)[1])}}}
                for f, c in self.chats.items() if not c["read"]]}
        if name == "row":
            return 200, {"conversations": [self._inbox_row(about)] if about in self.chats else []}
        chat = self.chats[about]
        mid = parse_qs(url.query).get("mid", [None])[0]
        chat["read"] = True
        try:
            return 200, Pages(chat["rows"])(mid)
        except LoyalFansAPIError:
            return 404, {"success": False, "httpCode": 404}


@contextlib.contextmanager
def world() -> Iterator[tuple[World, Rig]]:
    with rig() as r:
        w = World()
        r.site.routes = w  # type: ignore[assignment]
        w.fan_writes(OTHER, 1)
        w.fan_writes(FAN, 2)
        w.fan_writes(FAN, 70)
        yield w, r


def test_an_old_unlocked_message_on_the_newest_page_skips_nothing() -> None:
    sent = plain(70)
    for cut in ("uid", "time"):
        for old in ([5], [5, 6], [33], list(range(3, 21))):
            rows = [(u, (S0 + 9000 + i) * 1000 if i in old else ms) for i, (u, ms) in enumerate(sent)]
            got = walk(Pages(rows, cut), since_ms=sent[30][1])
            assert uids(got.rows) == in_time(sent[30:]), (cut, old)
            newest = uids(walk(Pages(rows, cut), rows=20).rows)
            assert newest and newest == in_time(sent)[:len(newest)], (cut, old)
            assert uids(walk(Pages(rows, cut)).rows) == in_time(sent), (cut, old)
            paged, start, ended = [], None, False
            while not ended:
                page, ended = walk(Pages(rows, cut), rows=10, start=start)
                paged += uids(page)
                start = (page[-1]["uid"], sent_ms(page[-1])) if page else start
            assert paged == in_time(sent), (cut, old)


def test_an_unlock_does_not_move_the_message_in_the_thread() -> None:
    page = fixture("thread_money")["messages"]
    assert [m["uid"][-3:] for m in page] == ["e01", "e02", "e03"]
    got = walk(lambda mid: {"messages": page})
    assert [u[-3:] for u in uids(got.rows)] == ["e02", "e01", "e03"]
