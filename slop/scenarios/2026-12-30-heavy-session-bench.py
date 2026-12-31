from __future__ import annotations

import asyncio
import itertools
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.async_api import async_playwright

from slop.actors import manager
from slop.actors.ui import LAUNCH_ARGS
from slop.lib import heavy_session as hs
from slop.lib.cli import load as load_scenario
from slop.lib.img_relay import arm_run
from slop.lib.windows_bench import builds
from slop.seed import agency, agency_notifications_bulk, chatters, earnings, ledger_bulk, ppv_purchases, shift_history, tracking_campaigns, vault_items

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}
OF_WIRE = True

_TYPING = load_scenario(Path(__file__).with_name("2026-12-28-typing-clicks-bench.py"))


async def _money(ctx, cs: list[dict]) -> None:
    w = ctx.world
    ledger_bulk.seed(w, cs, n=int(ctx.param("ledger", 20_000)))
    earnings.seed(w, cs, ctx.stack.tmp, history_days=60, connected_days=9)
    agency_notifications_bulk.seed(w, cs, w.data["fans"], n=int(ctx.param("notes", 2_000)), retention=timedelta(days=30))
    tracking_campaigns.seed(w, cs, ctx.stack.tmp, links=6, campaigns=10, claimed=60, hot_per_day=200)
    vault_items.seed(w, cs, {c["id"]: int(ctx.param("vault_items", 3_000)) if i == 0 else 100 for i, c in enumerate(cs)})
    (ctx.stack.tmp / "of-vault-pro.json").write_text("{}")
    names = [f"heavy{i:02d}" for i in range(int(ctx.param("staff", 16)))]
    recs = await chatters.seed(w, ctx.owner, w.user_id, names, account_ids=[[cs[i % len(cs)]["id"], cs[(i + 1) % len(cs)]["id"]] for i in range(len(names))])
    r = await ctx.owner.get("/admin/employees")
    r.raise_for_status()
    by = {e.get("username"): e for e in r.json()["employees"]}
    staff = [{"employee_id": by[x["username"]]["id"], "account_id": x["account_ids"][0]} for x in recs if x["username"] in by]
    shift_history.seed(w, staff, cs, n=60, open_n=4)


async def run(ctx) -> None:
    cfg = {"cpu": float(ctx.param("cpu", 4)), "profile": bool(int(ctx.param("profile", 0))), "count": False, "parts": str(ctx.param("parts", "all")).split("+"),
           "laps": int(ctx.param("laps", 2)), "clicks": int(ctx.param("clicks", 8)),
           "only": [r for r in str(ctx.param("only", "")).split("+") if r] or None}
    plan = [x.partition(":")[::2] for x in str(ctx.param("sessions", "")).split("+") if x] or [("+".join(cfg["parts"]), "profile" if cfg["profile"] else "time")]
    hs.check_cfg(cfg, plan)
    others = builds(str(ctx.param("other", "")))
    w = ctx.world
    await agency.seed(w)
    cs, _by, world, vault, assets = _TYPING._world(w, int(ctx.param("vault", 200)))
    await _money(ctx, cs)
    con = w.sql()
    names = dict(con.execute("SELECT fan_id, of_display_name FROM fans"))
    con.close()
    fake = ctx.of_wire
    fake.latency_s = float(ctx.param("of_ms", 50)) / 1000
    chats, msgs, _ = _TYPING._SLOW._of_world(w, cs, (world["account"], world["fan"]))
    with fake.lock:
        fake._ids = itertools.count(_TYPING.SENT_ID)
        fake.extra_routes.append(_TYPING._users(names))
        fake.chats.update(chats)
        fake.messages.update(msgs)
        fake.vault_media[world["account"]] = vault
    await arm_run(ctx.owner, ctx.stack.tmp, assets, 0.0)
    await manager.quiesce(ctx.owner)
    (await ctx.owner.share().post("/__slop/pump-supervise")).raise_for_status()
    for _ in range(120):
        if fake.ws_live().get(world["account"]):
            break
        await asyncio.sleep(0.25)
    else:
        raise RuntimeError("the OF socket pump never connected: pushes would reach nobody")
    seq, bursts = itertools.count(_TYPING.SENT_ID + 10_000_000), itertools.count(1)

    async def push(n: int) -> str:
        mark = f"live line {next(bursts)}"
        fans = [int(c["withUser"]["id"]) for c in fake.chats[world["account"]][:n]]
        for fan in fans:
            msg = {"id": next(seq), "text": f"f{fan} {mark}", "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                   "fromUser": {"id": fan}, "isFree": True, "price": 0, "mediaCount": 0, "media": [], "isNew": True}
            with fake.lock:
                fake.head_chat(world["account"], fan, msg)
                fake.messages[world["account"]].setdefault(fan, []).insert(0, msg)
            await asyncio.to_thread(fake.push_ws, world["account"], {"api2_chat_message": msg})
            if msg["id"] % 4 == 0:
                sale = ppv_purchases.note(next(seq), fan, msg["id"], cents=2_500, at=datetime.now(timezone.utc))
                await asyncio.to_thread(fake.push_ws, world["account"], {"new_message": sale})
            await asyncio.sleep(0.03)
        return mark

    cookies = [{"name": c.name, "value": c.value, "url": ctx.app, "expires": time.time() + 86400} for c in ctx.owner.c.cookies.jar]
    apps = {"this": (ctx.stack.app_env_of(), None)}
    for name, cwd in others.items():
        apps[name] = (ctx.stack.build_next_app(name, cwd=cwd), cwd)
    if others:
        ctx.stack.stop_app()
        ctx.stack.start_app(apps["this"][0])
    pair = lambda mode: ([*apps, *reversed(apps)] if mode == "time" else [*apps]) if others else ["this"] * int(ctx.param("reps", 1))  # noqa: E731
    order = [(name, parts, mode) for parts, mode in plan for name in pair(mode)]
    runs, live = [], "this"
    async with async_playwright() as pw:
        for i, (name, parts, mode) in enumerate(order):
            env, cwd = apps[name]
            if name != live:
                ctx.stack.stop_app()
                ctx.stack.start_app(env, **({"cwd": cwd} if cwd else {}))
                live = name
            out = ctx.out / f"{i}-{name}-{mode}"
            out.mkdir()
            res = await hs.session(pw, ctx.app, cookies, world, {**cfg, "parts": parts.split("+"), "profile": mode == "profile", "count": mode == "count"}, LAUNCH_ARGS, push, out)
            runs.append({"app": name, "parts": parts, "mode": mode, "load": round(os.getloadavg()[0], 1), **res})
    lines = []
    for parts, mode in plan:
        for name in apps:
            rows = [r for x in runs if (x["app"], x["parts"], x["mode"]) == (name, parts, mode) for r in x["rows"]]
            lines += [f"== app {name} parts {parts} mode {mode}", *(hs.calls_table(rows) if mode == "count" else [*hs.table(rows), *hs.cost_table(rows)])]
    (ctx.out / "bench-summary.txt").write_text("\n".join(lines))
    (ctx.out / "bench.json").write_text(json.dumps({"cfg": cfg, "runs": [{k: v for k, v in r.items() if k != "rows"} for r in runs]}, indent=1))
    ctx.note(*lines)
    ctx.metric("unmodelled", dict(fake.unmodelled))
    ctx.check("every session measured", bool(runs) and all(r["rows"] for r in runs), runs=len(runs))
    bad = [f"{r['app']} {r['parts']}: {x['act']}: {x['err']}" for r in runs for x in hs.failed(r["rows"])]
    ctx.check("every action worked", not bad, failed=len(bad), first=bad[:5])
    if counts := [r for r in runs if r["mode"] == "count"]:
        blind = [f"{r['app']} {r['parts']}: {k}" for r in counts for k in hs.unmeasured(r["rows"])]
        ctx.check("every call counter counted", not blind, zero=blind)
    ctx.check("no page error", not [e for r in runs for e in r["errors"]], errors=[e for r in runs for e in r["errors"]][:5])
