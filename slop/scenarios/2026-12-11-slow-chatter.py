from __future__ import annotations

import sys
from pathlib import Path

from slop.lib import slow_chatter as sc
from slop.lib.slow_chatter_drive import LIMIT_S, drive, journeys

UI = True
APP_MODE = "prod"
OF_WIRE = True
USERS = 1
TIMEOUT_S = LIMIT_S


def preflight(params: dict) -> None:
    try:
        k = sc.parse_knobs(params)
    except ValueError as e:
        print(f"slop: slow-chatter: {e}", file=sys.stderr, flush=True)
        raise SystemExit(2) from None
    msg = sc.held(Path("/proc/loadavg").read_text(), Path("/proc/meminfo").read_text(), sc.min_avail_kb(k["profile"]))
    if msg:
        print(msg, flush=True)
        raise SystemExit(75)


async def run(ctx) -> None:
    k = sc.parse_knobs(ctx.params)
    await drive(ctx, k["profile"], k["docs"], journeys(k["journey"]), shell=k["shell"])
