from __future__ import annotations

import argparse
import asyncio
import contextlib
import cProfile
import os
import pstats
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(os.environ.get("BENCH_ROOT") or Path(__file__).resolve().parents[2]).resolve()
sys.path.insert(0, str(ROOT / "service/tests"))
import _harness  # noqa: E402

_harness.bootstrap()

from sqlalchemy import event, insert  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import accounts as account_registry  # noqa: E402
import llm_client  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Account, AutomationRule, Fan, Message  # noqa: E402

LINE = "lol yeah that sounds like fun, what are you up to tonight? "


async def seed(aid: str, fans: int, msgs: int) -> None:
    now = datetime.utcnow().replace(microsecond=0)
    async with get_session() as s:
        await s.merge(Account(id=aid, nickname="bench", color="#aaaaaa"))
        s.add(AutomationRule(account_id=aid, name="welcome", kind=wc._PURPOSE, is_enabled=True,
                             trigger_json="{}", steps_json="{}"))
        for f in range(fans):
            fid = 500000 + f
            await s.execute(insert(Fan).values(account_id=aid, fan_id=fid, of_username=f"u{fid}"))
            await s.execute(insert(Message), [
                dict(account_id=aid, fan_id=fid, message_id=fid * 1000 + m, body=LINE,
                     direction="out" if m % 2 else "in", automation_kind=wc._PURPOSE if m % 2 else None,
                     created_at=now - timedelta(minutes=(msgs - m) * 3 + f)) for m in range(msgs)])


async def main(a, aids: list[str]) -> None:
    for aid in aids:
        await seed(aid, a.fans, a.msgs)
    sql = [0]
    event.listen(engine.sync_engine, "before_cursor_execute", lambda *_: sql.__setitem__(0, sql[0] + 1))
    clock = [0.0]
    with contextlib.suppress(ImportError):
        from automations import _chat_book
        if a.cap:
            _chat_book.MAX_MESSAGES = a.cap
        _chat_book.time = SimpleNamespace(monotonic=lambda: time.monotonic() + clock[0])
    prof = cProfile.Profile()
    with (patch.object(llm_client, "llm_key_available", AsyncMock(return_value=True)),
          patch.object(wc.ax, "_make_client", lambda _a: None)):
        cpu, stmts, sent = [], [], 0
        for i in range(a.ticks + 2):
            clock[0] += 60
            if a.live:
                for aid in aids:
                    async with get_session() as s:
                        s.add(Message(account_id=aid, fan_id=500000 + i % a.fans, message_id=9_000_000_000 + i,
                                      direction="out", body=LINE, created_at=datetime.utcnow()))
            sql[0], t0 = 0, time.process_time()
            if a.profile and i > 1:
                prof.enable()
            sent = 0
            for aid in aids:
                sent += (await wc.run(aid, {"limit": 200, "max_replies": 25}, run_id=1))["replies_sent"]
            prof.disable()
            if i > 1:
                cpu.append((time.process_time() - t0) * 1000 / len(aids))
                stmts.append(sql[0] / len(aids))
    print(f"{ROOT.name} ({Path(wc.__file__).parents[2]}): creators={len(aids)} fans={a.fans} msgs/fan={a.msgs} ticks={a.ticks} live={a.live}: "
          f"cpu_ms/tick mean {statistics.mean(cpu):.1f} (median {statistics.median(cpu):.1f}, min {min(cpu):.1f}), sql/tick {statistics.median(stmts):.0f}, "
          f"cpu_s/h at 60 s {statistics.mean(cpu) * 60 / 1000:.1f}, sent {sent}")
    if a.profile:
        pstats.Stats(prof).sort_stats(a.profile).print_stats(45)


p = argparse.ArgumentParser()
p.add_argument("--fans", type=int, default=250)
p.add_argument("--msgs", type=int, default=30)
p.add_argument("--ticks", type=int, default=10)
p.add_argument("--live", action="store_true", help="one new message per Creator lands before every tick, each in its own commit")
p.add_argument("--creators", type=int, default=1)
p.add_argument("--cap", type=int, default=0, help="chat book cap in messages, 0 = the tree's own")
p.add_argument("--profile", choices=("cumulative", "tottime"))
args = p.parse_args()
AIDS = [fx.seed_two_agencies()["creator_a"], *(str(9100000 + n) for n in range(1, args.creators))]
for one in AIDS:
    account_registry.upsert_account(one, nickname="bench")
asyncio.run(main(args, AIDS))
