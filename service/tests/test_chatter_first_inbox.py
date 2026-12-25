#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
from concurrent.futures import Future, ThreadPoolExecutor  # noqa: E402
from datetime import datetime  # noqa: E402

import anyio.from_thread  # noqa: E402
from curl_cffi import requests as curl_requests  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import platforms  # noqa: E402
import relay_cache  # noqa: E402
import server  # noqa: E402
import screens_api  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, ChatterAccountAccess, UserAccount  # noqa: E402

IDS = fx.seed_two_agencies()
OWNER, CHATTER = IDS["agency_a_owner"], IDS["chatter_a"]
BY_PLATFORM = {p.key: f"00000000-0000-4000-8000-{i:012d}" if p.creator_id_is_uuid else str(2000000 + i)
               for i, p in enumerate(platforms.ALL)}
SECOND, UNGRANTED = "2100001", "2100002"
GRANTED = [*BY_PLATFORM.values(), SECOND]
PLATFORM_OF = {**{aid: key for key, aid in BY_PLATFORM.items()},
               **dict.fromkeys((SECOND, UNGRANTED), platforms.ONLYFANS.key)}
FAN = {aid: 7001 + i for i, aid in enumerate(PLATFORM_OF)}
ANSWER_S = 5.0


async def _seed() -> None:
    async with get_session() as s:
        s.add_all([Account(id=aid, nickname=f"n{aid}", color="#aaaaaa") for aid in PLATFORM_OF])
    async with get_session() as s:
        s.add_all([UserAccount(user_id=OWNER, account_id=aid) for aid in PLATFORM_OF])
        s.add_all([ChatterAccountAccess(chatter_id=CHATTER, user_id=OWNER, account_id=aid,
                                        created_at=datetime.utcnow()) for aid in GRANTED])
    await seed_pre_enforcement_install()


asyncio.run(_seed())
for _aid, _key in PLATFORM_OF.items():
    account_registry.upsert_account(_aid, nickname=f"n{_aid}")
    account_registry.save_meta(_aid, {**account_registry.load_meta(_aid), "platform": _key})
    (account_registry.ACCOUNTS_DIR / _aid / platforms.require(_key).session_file).write_text(json.dumps({"session": "s"}))


class Upstream:
    def __init__(self, aid: str) -> None:
        self.aid, self.fault = aid, None

    def list_chats(self, **_kw):
        if self.fault is not None:
            self.fault()
        return {"list": [{"withUser": {"id": FAN[self.aid]}, "lastMessage": {"id": 1, "text": "hi"},
                          "unreadMessagesCount": 0}], "hasMore": False}

    def notifications_count(self):
        return {"all": 0}


UP = {aid: Upstream(aid) for aid in PLATFORM_OF}
server._load_client = UP.__getitem__

_ONE_LOOP = contextlib.ExitStack()
C = fx.login_chatter("chatter_a")
C.portal = _ONE_LOOP.enter_context(anyio.from_thread.start_blocking_portal())


def _boom() -> None:
    raise curl_requests.exceptions.ConnectionError("upstream down")


@contextlib.contextmanager
def _broken(aid: str, fault):
    relay_cache._cache.clear()
    relay_cache._held.clear()
    screens_api._SHARED.clear()
    screens_api._LAST.clear()
    UP[aid].fault = fault
    try:
        yield
    finally:
        UP[aid].fault = None


@contextlib.contextmanager
def _hanging(aid: str):
    reached, release = threading.Event(), threading.Event()

    def hang() -> None:
        reached.set()
        assert release.wait(60), "never released"

    with ThreadPoolExecutor(len(GRANTED) + 1) as pool, _broken(aid, hang):
        try:
            yield pool, reached
        finally:
            release.set()


def _open(aid: str):
    return C.get("/api/of/v2/chats", params={"limit": 25, "offset": 0, "order": "recent"}, headers={"X-Account-Id": aid})


def _fans(body: dict) -> list[int]:
    return [int(ch["withUser"]["id"]) for ch in body["list"]]


def _bundle() -> tuple[dict, dict]:
    r = C.get("/admin/screens/inbox")
    assert r.status_code == 200, (r.status_code, r.text)
    chats = {a["accountId"]: a for a in r.json()["answers"] if a["read"] == "chats"}
    return {aid: _fans(a["body"]) for aid, a in chats.items() if "body" in a}, chats


def case_a_first_open_shows_every_granted_creator_and_no_other():
    with _broken(SECOND, None):
        for aid in GRANTED:
            r = _open(aid)
            assert r.status_code == 200 and _fans(r.json()) == [FAN[aid]], (PLATFORM_OF[aid], r.status_code, r.text)
        assert _open(UNGRANTED).status_code == 403
        assert UNGRANTED not in _bundle()[1]


def case_one_hanging_creator_leaves_the_others_their_rows():
    for key, victim in BY_PLATFORM.items():
        with _hanging(victim) as (pool, reached):
            stuck: Future = pool.submit(_open, victim)
            assert reached.wait(ANSWER_S), key
            others = {aid: pool.submit(_open, aid) for aid in GRANTED if aid != victim}
            for aid, f in others.items():
                r = f.result(timeout=ANSWER_S)
                assert r.status_code == 200 and _fans(r.json()) == [FAN[aid]], (key, PLATFORM_OF[aid], r.text)
            assert not stuck.done(), (key, stuck.result().text)
        assert _fans(stuck.result(timeout=ANSWER_S).json()) == [FAN[victim]], key


def case_one_failing_creator_gets_an_error_and_the_others_their_rows():
    for key, victim in BY_PLATFORM.items():
        with _broken(victim, _boom):
            r = _open(victim)
            assert (r.status_code, r.json()["detail"]["upstream_status"]) == (502, "network"), (key, r.text)
            for aid in GRANTED:
                if aid != victim:
                    r = _open(aid)
                    assert r.status_code == 200 and _fans(r.json()) == [FAN[aid]], (key, PLATFORM_OF[aid], r.text)


def case_the_first_paint_answers_by_its_deadline_with_the_others_rows():
    victim = BY_PLATFORM[platforms.ONLYFANS.key]
    with _broken(victim, _boom):
        rows, chats = _bundle()
        assert rows == {SECOND: [FAN[SECOND]]} and chats[victim]["status"] == 502, chats
    with _hanging(victim) as (pool, reached):
        rows, chats = pool.submit(_bundle).result(timeout=screens_api.DEADLINE_MS / 1000 + ANSWER_S)
        assert reached.is_set() and rows == {SECOND: [FAN[SECOND]]}, chats
        assert chats[victim]["status"] == 504, chats[victim]


if __name__ == "__main__":
    _harness.run()
