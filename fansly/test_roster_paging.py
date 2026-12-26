from __future__ import annotations

import copy
import sys
import time

import _service_path  # noqa: F401
import fansly_shim as shim
import of_paging
from fansly_client import API_BASE, FanslyAPIError
from stateful_fake import StatefulFansly

BASE = 900000000000100000


class Roster(StatefulFansly):
    ignores_offset = False
    refuses_paging = 0
    later_page: int | None = None
    spoil = None
    dead = False

    def __init__(self, active: int, expired: int = 0, page: int = 2) -> None:
        super().__init__()
        self.first_page = self.subscribers_page = page
        self.template = self.subscribers["subscriptions"][0]
        self.profile = next(iter(self.profiles.values()))
        self.subscribers["subscriptions"] = []
        self.between: list = []
        for n in range(expired):
            self.join(500 + n, status=5)
        for n in range(active):
            self.join(n)

    def rows(self) -> list[dict]:
        return self.subscribers["subscriptions"]

    def recount(self) -> None:
        active = sum(r["status"] == 3 for r in self.rows())
        self.subscribers["stats"] = {"totalActive": active, "totalExpired": len(self.rows()) - active,
                                     "total": len(self.rows())}

    def join(self, n: int, *, status: int = 3, at: int | None = None) -> None:
        fan = str(BASE + n)
        row = {**copy.deepcopy(self.template), "id": str(BASE + 50000 + n), "subscriberId": fan, "status": status}
        self.rows().insert(len(self.rows()) if at is None else at, row)
        self.profiles[fan] = {**self.profile, "id": fan, "username": f"fan{n}", "lastSeenAt": int(time.time() * 1000)}
        self.recount()

    def leave(self, n: int) -> None:
        self.rows()[:] = [r for r in self.rows() if r["subscriberId"] != str(BASE + n)]
        self.recount()

    def expire(self, n: int) -> None:
        next(r for r in self.rows() if r["subscriberId"] == str(BASE + n))["status"] = 5
        self.recount()

    def request(self, method, url, params=None, **kw):
        path = url.removeprefix(API_BASE)
        if path == "/account" and self.dead:
            refused = FanslyAPIError("GET /account -> 401")
            refused.session_refused = True
            raise refused
        later = path == "/subscribers" and "offset" in params
        self.subscribers_page = self.later_page if later and self.later_page else self.first_page
        if later and self.ignores_offset:
            params = {**params, "offset": "0"}
        response = super().request(method, url, params=params, **kw)
        if later and self.refuses_paging:
            response.status_code, response._payload = self.refuses_paging, {"success": False, "error": {"code": 1}}
        elif later and self.spoil:
            response._payload["response"] = self.spoil(response._payload["response"])
        if path == "/subscribers" and self.between:
            self.between.pop(0)()
        return response

    def reads(self) -> list[dict]:
        return [c[3] for c in self.calls if c[:2] == ("GET", "/subscribers")]


def main() -> int:
    fails: list[str] = []

    def check(cond: bool, label: str) -> None:
        if not cond:
            fails.append(label)

    def ids(ns) -> list[str]:
        return sorted(str(BASE + n) for n in ns)

    def refused(fake: Roster, label: str, requests: int) -> list[str]:
        got = fake.client().subscribers(type="active", limit=0)
        seen = [f["id"] for f in got["list"]]
        check(got["hasMore"] is True, f"{label}: subscribers() must say incomplete, got {len(seen)} ids")
        check(len(seen) == len(set(seen)), f"{label}: a fan listed twice: {seen}")
        check(len(fake.reads()) == requests, f"{label}: want {requests} requests, got {fake.reads()}")
        return sorted(seen)

    fake = Roster(5)
    got = fake.client().subscribers(type="active", limit=0)
    check(sorted(f["id"] for f in got["list"]) == ids(range(5)) and got["hasMore"] is False,
          f"3 pages: every fan once and complete, got {[f['id'] for f in got['list']]} hasMore={got['hasMore']}")
    check(all(f["username"] for f in got["list"]), "3 pages: every fan has a profile")
    check(fake.reads() == [{}, *({"limit": "2", "offset": str(n)} for n in (1, 2, 3)), {}],
          f"3 pages: bare first request, pages overlapping by one row, first page again, got {fake.reads()}")
    check(all(len(c[3]["ids"].split(",")) <= 2 for c in fake.calls if c[1] == "/account"),
          "3 pages: a profile read never names more fans than one page held")
    try:
        online = [f["id"] for f in Roster(5).client().iter_online_subscribers()]
        check(sorted(online) == ids(range(5)), f"3 pages: online fans, got {online}")
    except shim.FanslyUnsupported as e:
        fails.append(f"3 pages: online fans must be readable, got {e.reason}")

    got = Roster(3, expired=4).client().subscribers(type="active", limit=0)
    check(sorted(f["id"] for f in got["list"]) == ids(range(3)) and got["hasMore"] is False,
          f"expired rows first: the walk goes on to the active ones, got {[f['id'] for f in got['list']]}")

    late_expired = Roster(2)
    late_expired.join(500, status=5)
    for label, fake in (("one page", Roster(2)), ("every active fan on page 1", late_expired)):
        got = fake.client().subscribers(type="active", limit=0)
        check(len(got["list"]) == 2 and got["hasMore"] is False and fake.reads() == [{}],
              f"{label}: one bare request, got {fake.reads()}")
    fake = Roster(5)
    check(fake.client().subscription_counts() == {"active": 5, "expired": 0, "all": 5} and fake.reads() == [{}],
          f"counts: one bare request, got {fake.reads()}")

    fake = Roster(5)
    fake.ignores_offset = True
    check(refused(fake, "offset ignored", 2) == ids(range(2)), "offset ignored: the first page's fans stay")
    try:
        fake.client().iter_online_subscribers()
        fails.append("offset ignored: the online read must refuse")
    except shim.FanslyUnsupported as e:
        check(e.reason == "platform_lacks:subscribers:incomplete", f"offset ignored: reason {e.reason}")

    fake = Roster(5)
    fake.refuses_paging = 400
    check(refused(fake, "paging refused", 2) == ids(range(2)), "paging refused: the first page's fans stay")
    for status in (401, 429, 500):
        fake = Roster(5)
        fake.refuses_paging = status
        try:
            fake.client().subscribers(type="active", limit=0)
            fails.append(f"{status} on page 2 must raise")
        except FanslyAPIError as e:
            check(getattr(e.response, "status_code", None) == status, f"{status} on page 2: raised {e!r}")

    for label, spoil in (("a list for a page", lambda r: ["x"]),
                         ("rows not a list", lambda r: {**r, "subscriptions": 1}),
                         ("no stats", lambda r: {"subscriptions": r["subscriptions"]}),
                         ("an object id", lambda r: {**r, "subscriptions": [
                             {**s, "id": {}} for s in r["subscriptions"]]})):
        fake = Roster(5)
        fake.spoil = spoil
        refused(fake, label, 2)

    refused(Roster(3, page=1), "page size 1", 2)
    fake = Roster(3, page=1)
    fake.later_page = 2
    got = fake.client().subscribers(type="active", limit=0)
    check(len(got["list"]) == 3 and got["hasMore"] is False, f"first page of 1, then 2: complete, got {got}")

    def read_all(fake: Roster) -> tuple[list[dict], bool]:
        client = fake.client()
        return of_paging.page_all_checked(lambda off: client.subscribers(type="active", limit=50, offset=off))

    fake = Roster(1000, page=50)
    rows, cut = read_all(fake)
    check(len(rows) == 1000 and not cut and len(fake.calls) == 42,
          f"1000 fans at 50 a page: one walk, 22 list and 20 profile reads, got {len(rows)} {cut} {len(fake.calls)}")
    fake = Roster(1100, page=50)
    rows, cut = read_all(fake)
    check(cut and len(fake.reads()) == shim.FanslyShimClient._SUB_ROWS // 49 + 2,
          f"1100 fans at 50 a page: page cap hit, incomplete, one capped walk, got {cut} {len(fake.reads())}")
    fake = Roster(900, page=10)
    rows, cut = read_all(fake)
    check(len(rows) == 900 and not cut, f"900 fans at 10 a page: the cap counts rows, not pages, got {len(rows)} {cut}")
    fake = Roster(5)
    fake.dead = True
    try:
        fake.client().subscribers(type="active", limit=0)
        fails.append("a confirmed session death on profile hydration must raise")
    except FanslyAPIError as e:
        check(e.session_refused, f"session death on hydration: raised {e!r}")
    fake = Roster(51, page=50)
    fake.between = [lambda: fake.leave(0)]
    rows, cut = read_all(fake)
    check(cut and len(fake.reads()) == 2,
          f"51 fans shrinking to 50: incomplete after one walk, got {cut} {fake.reads()}")

    fake = Roster(5)
    fake.subscribers["stats"].update(totalActive=9, total=9)
    check(refused(fake, "list ends early", 5) == ids(range(5)), "list ends early: the fans read so far stay")

    for label, change in (("grows at the end", lambda f: f.join(9)),
                          ("grows at the front", lambda f: f.join(9, at=0)),
                          ("shrinks behind the walk", lambda f: f.leave(0)),
                          ("shrinks ahead of the walk", lambda f: f.leave(4)),
                          ("one expires, one joins", lambda f: (f.expire(0), f.join(9))),
                          ("one leaves, one joins at the end", lambda f: (f.leave(0), f.join(9)))):
        fake = Roster(5)
        fake.between = [lambda: change(fake)]
        refused(fake, label, 2)
    fake = Roster(5)
    fake.between = [lambda: (fake.leave(0), fake.join(9, at=0))]
    refused(fake, "one leaves, one joins at the front", 5)
    fake = Roster(5)
    fake.between = [lambda n=n: fake.join(10 + n) for n in range(100)]
    refused(fake, "never stops growing", 2)

    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("roster paging: 3 pages complete, one page one request, ignored offset or a moving roster incomplete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
