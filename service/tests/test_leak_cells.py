#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import account_health  # noqa: E402
import account_page  # noqa: E402
import actor_token  # noqa: E402
import leak_cells  # noqa: E402
import leak_tracker  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import LeakTrackerTenant, LeakWatch, LeakWatchAutoSkip, LeakWatchTombstone  # noqa: E402

IDS = fx.seed_two_agencies()
AGENCY = IDS["agency_a_owner"]
CREATOR, FANSLY, UNPLACED = IDS["creator_a"], "1000077", "1000078"
KEYS = {"s02": "k2" * 24, "s03": "k3" * 24}
_dir = Path(tempfile.mkdtemp(prefix="leak_cells_"))
PLACEMENT = _dir / "placement.json"
PLACEMENT.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "min_cell_proto": 1,
    "cells": {"s01": {"role": "control", "relay": "10.0.0.1:8801"}, "s02": {"role": "data", "relay": "10.0.0.2:8802"},
              "s03": {"role": "data", "relay": "10.0.0.3:8803"}},
    "accounts": {f"onlyfans:{CREATOR}": "s02", f"fansly:{FANSLY}": "s03"}}))
ACTOR_PUB = actor_token.new_key(_dir)
CONTROL = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "control", "OI_CELL_ID": "s01",
           "OI_CELL_COPY_KEYS": ",".join(f"{c}:{hashlib.sha256(k.encode()).hexdigest()}" for c, k in KEYS.items()),
           "OI_CELL_ACTOR_KEY_FILE": str(_dir / "actor_ed25519.pem"), "OI_CELL_ACTOR_PUBKEY": ACTOR_PUB}
DATA = {"OI_CELL_MAP": str(PLACEMENT), "OI_CELL_ROLE": "data", "OI_CELL_ID": "s02",
        "OI_ACCOUNTS": f"onlyfans:{CREATOR}", "OI_CELL_CONTROL_URL": "http://control.cells.test/",
        "OI_CELL_COPY_KEY": KEYS["s02"], "OI_CELL_ACTOR_PUBKEY": ACTOR_PUB}


@contextmanager
def _env(values: dict):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextmanager
def _control_answers(answer):
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        got = answer(request) if callable(answer) else answer
        if isinstance(got, Exception):
            raise got
        return got if isinstance(got, httpx.Response) else httpx.Response(got)
    leak_cells.httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": httpx.MockTransport(handler)})
    try:
        yield seen
    finally:
        leak_cells.httpx.AsyncClient = real


def _watch() -> str:
    async def _add():
        async with get_session() as s:
            await s.execute(delete(LeakWatch))
            await s.execute(delete(LeakWatchTombstone))
            await s.execute(delete(LeakTrackerTenant))
        await leak_tracker.bind_tenant(AGENCY, "tenant-cells")
        async with get_session() as s:
            s.add(LeakWatch(agency_user_id=AGENCY, account_id=CREATOR, watch_id="w-cells", platform="onlyfans",
                            username="mira", consent_at=datetime.utcnow(), consent_by="user:1:owner"))
    asyncio.run(_add())
    return "w-cells"


def _left() -> tuple[list[str], list[str]]:
    async def _read():
        async with get_session() as s:
            return ((await s.scalars(select(LeakWatch.watch_id))).all(),
                    (await s.scalars(select(LeakWatchTombstone.watch_id))).all())
    w, t = asyncio.run(_read())
    return list(w), list(t)


def case_control_reads_creator_and_platform_from_placement():
    with _env(CONTROL):
        assert leak_tracker._creator_available(CREATOR, AGENCY)
        assert leak_tracker._creator_available(FANSLY, AGENCY)
        assert not leak_tracker._creator_available(UNPLACED, AGENCY)
        leak_tracker._removing.add((CREATOR, None))
        try:
            assert not leak_tracker._creator_available(CREATOR, AGENCY)
        finally:
            leak_tracker._removing.discard((CREATOR, None))
        assert leak_tracker.platform_of(FANSLY) == "fansly"
        assert leak_tracker.platform_of(CREATOR) == "onlyfans"


@contextmanager
def _control():
    with _env(CONTROL):
        actor_token.configure("acme")
        try:
            yield
        finally:
            actor_token.configure("acme")


def _cell(identity=None, deactivated=(), down=()):
    def answer(request: httpx.Request):
        host = request.url.host
        if host in down:
            return httpx.ConnectError("down")
        if not actor_token.call_ok(request.headers.get("authorization"), leak_cells.AUD):
            return httpx.Response(403)
        if request.url.path == "/fleet/leak-creators":
            return httpx.Response(200, json={"deactivated": [{"platform": p, "account_id": a} for p, a in deactivated
                                                             if PLACEMENT_DOC["cells"][PLACEMENT_DOC["accounts"][
                                                                 f"{p}:{a}"]]["relay"].startswith(host)]})
        return httpx.Response(200, json={"me": identity})
    return answer


PLACEMENT_DOC = json.loads(PLACEMENT.read_text())


def case_control_reads_the_identity_from_the_owning_cell_not_onlyfans():
    real = account_page.of_me

    async def boom(_aid):
        raise AssertionError("Control holds no OnlyFans session")
    account_page.of_me = boom
    try:
        with _control(), _control_answers(_cell({"username": "MiaVale", "name": "Mia " * 40})) as seen:
            got = asyncio.run(leak_tracker.live(CREATOR, "onlyfans"))
            assert got == {"username": "MiaVale", "display_name": ("Mia " * 40)[:leak_tracker.NAME_MAX]}, got
            assert [str(r.url) for r in seen] == [f"http://10.0.0.2:8802/fleet/leak-creators/{CREATOR}?platform=onlyfans"]
            assert asyncio.run(leak_tracker.live(UNPLACED, "onlyfans")) is None
            assert asyncio.run(leak_tracker.live(FANSLY, "fansly")) is None
            assert len(seen) == 1
        with _control(), _control_answers(_cell({"username": "MiaVale"}, down=("10.0.0.2",))):
            try:
                asyncio.run(leak_tracker.live(CREATOR, "onlyfans"))
                raise AssertionError("a down Cell read as no identity")
            except leak_cells.CellDown:
                pass
            assert asyncio.run(leak_tracker.live_or_none(CREATOR, "onlyfans")) is None
    finally:
        account_page.of_me = real


def case_control_reads_deactivated_creators_per_cell_and_marks_a_down_cell_unknown():
    keys = {("onlyfans", CREATOR), ("fansly", FANSLY), ("onlyfans", UNPLACED)}
    with _control(), _control_answers(_cell(deactivated=[("onlyfans", CREATOR)])) as seen:
        assert asyncio.run(leak_tracker._deactivated(keys)) == ({("onlyfans", CREATOR)}, set())
        assert sorted(r.url.host for r in seen) == ["10.0.0.2", "10.0.0.3"]
        assert asyncio.run(leak_tracker._is_deactivated("onlyfans", CREATOR)) is True
        assert asyncio.run(leak_tracker._is_deactivated("fansly", FANSLY)) is False
    with _control(), _control_answers(_cell(deactivated=[("onlyfans", CREATOR)], down=("10.0.0.3",))):
        assert asyncio.run(leak_tracker._deactivated(keys)) == ({("onlyfans", CREATOR)}, {("fansly", FANSLY)})
        assert asyncio.run(leak_tracker._is_deactivated("fansly", FANSLY)) is None
    with _control(), _control_answers(_cell(deactivated=[("onlyfans", CREATOR)])):
        assert asyncio.run(leak_tracker._deactivated({("fansly", CREATOR)})) == (set(), set())


def case_a_down_cell_skips_auto_track_without_a_skip_row():
    async def skips():
        async with get_session() as s:
            return (await s.scalars(select(LeakWatchAutoSkip.account_id))).all()
    with _control(), _control_answers(_cell(down=("10.0.0.2",))):
        assert asyncio.run(leak_tracker.ensure_watches(AGENCY, "ltk_" + "c" * 40, [CREATOR])) == 0
    assert CREATOR not in asyncio.run(skips())


def _data_cell():
    app = FastAPI()
    app.include_router(leak_cells.cell_router)
    return TestClient(app)


def case_data_cell_answers_only_control_and_only_for_its_creators():
    async def mark(on: bool):
        if on:
            await account_health.deactivate(CREATOR)
        else:
            await account_health.activate(CREATOR)
    with _control():
        token = {"Authorization": f"Bearer {actor_token.mint_call(leak_cells.AUD)}"}
        other = {"Authorization": f"Bearer {actor_token.mint_call('other')}"}
    real = account_page.of_me

    async def me(aid):
        return {"username": "MiaVale", "name": "Mia", "avatar": "x"} if aid == CREATOR else None
    account_page.of_me = me
    try:
        with _env(DATA):
            actor_token.configure("acme")
            c = _data_cell()
            for h in ({}, other, {"Authorization": f"Bearer {KEYS['s02']}"}):
                assert c.get("/fleet/leak-creators", headers=h).status_code == 403
                assert c.get(f"/fleet/leak-creators/{CREATOR}?platform=onlyfans", headers=h).status_code == 403
            asyncio.run(mark(True))
            r = c.get("/fleet/leak-creators", headers=token)
            assert r.json() == {"deactivated": [{"platform": "onlyfans", "account_id": CREATOR}]}, r.text
            asyncio.run(mark(False))
            assert c.get("/fleet/leak-creators", headers=token).json() == {"deactivated": []}
            r = c.get(f"/fleet/leak-creators/{CREATOR}?platform=onlyfans", headers=token)
            assert r.json() == {"me": {"username": "MiaVale", "name": "Mia"}}, r.text
            assert c.get(f"/fleet/leak-creators/{CREATOR}?platform=fansly", headers=token).status_code == 409
            assert c.get(f"/fleet/leak-creators/{FANSLY}?platform=fansly", headers=token).status_code == 409
    finally:
        account_page.of_me = real
        actor_token.configure("acme")


def _drop(token: str | None, account: str = CREATOR, platform: str = "onlyfans"):
    app = FastAPI()
    app.include_router(leak_cells.router)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(app).post("/fleet/leak-watches/drop", json={"platform": platform, "account_id": account},
                                headers=headers)


def case_control_drops_only_for_the_cell_that_holds_the_creator():
    with _env(CONTROL):
        _watch()
        assert _drop(None).status_code == 403
        assert _drop("wrong").status_code == 403
        r = _drop(KEYS["s03"])
        assert (r.status_code, r.json()) == (403, {"detail": {"error": "not_owner"}}), r.text
        r = _drop(KEYS["s02"], platform="fansly")
        assert r.status_code == 403, r.text
        assert _left() == (["w-cells"], [])
        r = _drop(KEYS["s02"])
        assert (r.status_code, r.json()) == (200, {"dropped": True}), r.text
        assert _left() == ([], ["w-cells"])
    with _env({**CONTROL, "OI_CELL_MAP": str(_dir / "missing.json")}):
        assert _drop(KEYS["s02"]).status_code == 503


def case_data_cell_removal_drops_on_control_first():
    with _env(DATA), _control_answers(200) as seen:
        ran = []

        async def remove():
            async with leak_tracker.removing_watches(CREATOR):
                ran.append(True)
        asyncio.run(remove())
        assert ran == [True]
        assert [(r.method, str(r.url)) for r in seen] == [("POST", "http://control.cells.test/fleet/leak-watches/drop")]
        assert json.loads(seen[0].content) == {"platform": "onlyfans", "account_id": CREATOR}
        assert seen[0].headers["authorization"] == f"Bearer {KEYS['s02']}"


def case_data_cell_removal_stops_when_control_does_not_drop():
    for answer, want in ((httpx.ConnectError("down"), 503), (500, 503), (409, 409)):
        with _env(DATA), _control_answers(answer):
            ran = []

            async def remove():
                async with leak_tracker.removing_watches(CREATOR):
                    ran.append(True)
            try:
                asyncio.run(remove())
                raise AssertionError(f"{answer!r}: removal went on")
            except HTTPException as e:
                assert e.status_code == want, (answer, e.status_code, e.detail)
            assert ran == [], answer
            assert (CREATOR, None) not in leak_tracker._removing


def case_env_unset_removal_calls_nobody():
    with _env({"OI_CELL_MAP": ""}), _control_answers(200) as seen:
        async def remove():
            async with leak_tracker.removing_watches(CREATOR):
                pass
        asyncio.run(remove())
        assert seen == []


if __name__ == "__main__":
    _harness.run()
