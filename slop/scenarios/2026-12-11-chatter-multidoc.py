from __future__ import annotations

import sys
from pathlib import Path

from slop.lib import slow_chatter as sc
from slop.lib.slow_chatter_drive import LIMIT_S, drive

UI = True
APP_MODE = "prod"
OF_WIRE = True
USERS = 1
TIMEOUT_S = LIMIT_S
PROFILE = "slow-cpu"
DOCS = 3
JOURNEYS = {"type", "send", "open"}


def preflight(params: dict) -> None:
    if params:
        print(f"slop: chatter-multidoc: takes no knobs (fixed {PROFILE}, docs={DOCS}); got {', '.join(sorted(params))}",
              file=sys.stderr, flush=True)
        raise SystemExit(2)
    msg = sc.held(Path("/proc/loadavg").read_text(), Path("/proc/meminfo").read_text())
    if msg:
        print(msg, flush=True)
        raise SystemExit(75)


async def run(ctx) -> None:
    await drive(ctx, PROFILE, DOCS, JOURNEYS, [], flip=True)
