import asyncio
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
