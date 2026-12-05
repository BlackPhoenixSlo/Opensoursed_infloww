import asyncio
import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from slop.lib import cli


def test_warm_only_without_ui_reports_failure():
    scenario = cli.load(cli.SCEN / "2026-11-09-view-lease-purchases-tiers.py")
    checks = []

    async def build(_profile):
        pass

    ctx = SimpleNamespace(param=lambda *_: "warm", ui=False, scale="small",
                          world=SimpleNamespace(data={"creators": []}), build=build,
                          skip=lambda *_: None, check=lambda name, ok, **_: checks.append((name, ok)))
    asyncio.run(scenario.run(ctx))
    assert checks == [(scenario.WARM_ONCE, False)]


def test_reply_chats_seeded_for_the_warm_then_restored():
    scenario = cli.load(cli.SCEN / "2026-11-09-view-lease-purchases-tiers.py")
    fans = {a: [{"id": int(a) * 10 + k, "name": f"F{k}", "username": f"u{k}"} for k in range(4)] for a in ("1", "2")}
    kept = {"withUser": {"id": 99}}
    fake = SimpleNamespace(lock=threading.Lock(), chats={"2": [kept]})
    prior = scenario._seed_reply_chats(fake, SimpleNamespace(data={"fans": fans}), ["1", "2"])
    assert [r["withUser"]["id"] for r in fake.chats["1"]] == [13]
    assert [r["withUser"]["id"] for r in fake.chats["2"]] == [99, 23]
    scenario._unseed_reply_chats(fake, prior)
    assert fake.chats == {"2": [kept]}


@pytest.mark.parametrize(("browser_failed", "cleanup_failure"), [
    (True, None), (True, "renewal"), (True, "release"), (False, "release"),
])
def test_warm_cleanup_restores_chats_and_releases_after_renewal(monkeypatch, capsys, browser_failed, cleanup_failure):
    from slop.actors import ui

    scenario = cli.load(cli.SCEN / "2026-11-09-view-lease-purchases-tiers.py")
    creators = [str(i) for i in range(1, 21)]
    fan = {"id": 13, "name": "F", "username": "u"}
    world = SimpleNamespace(data={"creators": [{"id": a, "nickname": a} for a in creators],
                                  "fans": {a: [fan] * 4 for a in creators}})
    fake = SimpleNamespace(lock=threading.Lock(), chats={})
    finish_renewal = asyncio.Event()
    events = []

    async def view_lease(_path, *, json):
        if json["account_ids"]:
            events.append("renewal started")
            await finish_renewal.wait()
            events.append("renewal finished")
            if cleanup_failure == "renewal":
                raise RuntimeError("renewal failed")
        else:
            events.append("release")

        def raise_for_status():
            if cleanup_failure == "release" and not json["account_ids"]:
                raise RuntimeError("release failed")

        return SimpleNamespace(raise_for_status=raise_for_status)

    post = AsyncMock(side_effect=view_lease)
    ctx = SimpleNamespace(ui=True, world=world, of_wire=fake, app="http://local.invalid",
                          owner=SimpleNamespace(post=post))

    @asynccontextmanager
    async def prewarm(**kwargs):
        yield SimpleNamespace(get=AsyncMock())

    @asynccontextmanager
    async def browser(_ctx):
        assert fake.chats
        try:
            if browser_failed:
                raise RuntimeError("browser failed")
            page = MagicMock(add_init_script=AsyncMock(), goto=AsyncMock(), evaluate=AsyncMock())
            strip = page.get_by_role.return_value
            strip.wait_for = AsyncMock()
            tab = strip.get_by_role.return_value.filter.return_value.first
            tab.scroll_into_view_if_needed = AsyncMock()
            tab.click = AsyncMock()
            yield page
        finally:
            asyncio.get_running_loop().call_soon(finish_renewal.set)

    monkeypatch.setattr(scenario, "FAST_S", -1)
    monkeypatch.setattr(scenario, "httpx", SimpleNamespace(AsyncClient=prewarm, HTTPError=RuntimeError))
    monkeypatch.setattr(scenario.sweep_pacing_proxy, "bind", AsyncMock(return_value={}))
    monkeypatch.setattr(ui, "owner_browser", browser)
    if not browser_failed:
        monkeypatch.setattr(scenario, "WARM_SENDS", 0)
        monkeypatch.setattr(scenario, "_warm_counts", lambda _ctx: {})
        monkeypatch.setattr(scenario, "_until", AsyncMock())
        monkeypatch.setattr(scenario.of_call_stats, "quiet", AsyncMock())
        monkeypatch.setattr(scenario.rail_scope, "pass_through", AsyncMock())
        monkeypatch.setattr(ui, "shot", AsyncMock())

    async def check():
        expected = "browser failed" if browser_failed else "release failed"
        with pytest.raises(RuntimeError, match=expected):
            await scenario._warm(ctx, creators, None)
        assert not fake.chats
        assert asyncio.all_tasks() == {asyncio.current_task()}
        assert events == ["renewal started", "renewal finished", "release"]
        if browser_failed and cleanup_failure == "release":
            assert "release failed" in capsys.readouterr().err

    asyncio.run(check())
