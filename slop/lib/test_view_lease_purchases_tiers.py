import asyncio
import threading
from types import SimpleNamespace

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
