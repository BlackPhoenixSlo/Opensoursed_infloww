"""Live-event bursts, a reconnect storm and an OF socket gap into an open chat. --set vps= reps= n= rate= cpu= only= profile=1 gap_wait_s= other=<checkout>/app"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import time
from pathlib import Path

from playwright.async_api import async_playwright

from slop.actors import fan_dm, manager
from slop.actors.ui import LAUNCH_ARGS
from slop.lib import burst_bench as bb
from slop.lib import typing_bench as tb
from slop.lib.cli import load as load_scenario
from slop.lib.img_relay import arm_run
from slop.lib.windows_bench import builds
from slop.seed import agency

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}
OF_WIRE = True
_TYPE = load_scenario(Path(__file__).with_name("2026-12-28-typing-clicks-bench.py"))
_SLOW = _TYPE._SLOW


async def _viewport(pw, ctx, cookies, world, vp, cfg, out, base_id) -> dict:
    fake = ctx.of_wire
    browser = await pw.chromium.launch(args=LAUNCH_ARGS)
    try:
        size = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True,
                "user_agent": _SLOW.IPHONE_UA} if vp == "phone" else {"viewport": {"width": 1440, "height": 900}}
        bctx = await browser.new_context(service_workers="block", timezone_id="Europe/Ljubljana", **size)
        await bctx.add_init_script(bb.PROBE)
        await bctx.add_cookies(cookies)
        page = await bctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)[:300]))
        cdp = await bctx.new_cdp_session(page)
        d = bb.Burst(page, cdp, world, vp == "phone")
        got: dict = {"world": await tb.prepare(d, ctx.app, 0, cfg["msgs"])}
        live = await bb.until(lambda: page.evaluate("window.__bb.events() > 0"), 20)
        if live is None:
            raise RuntimeError("burst bench: the page opened no event stream")
        ev = bb.Events(world, base_id)
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": cfg["cpu"]})
        await cdp.send("Performance.enable", {"timeDomain": "threadTicks"})
        await d.focus()

        types = ["api2_chat_message", "chat_bumped", "chat_typing", "purchase_notified", "transaction_recorded", "notif_counts_changed"]
        await page.evaluate("(t) => window.__bb.capture(t)", types)
        other, fans = next(iter(world["others"].items()))
        for acct, fan in ((world["account"], world["cold"][0]), (other, fans[0])):
            who = {"id": fan, "username": f"u{fan}", "name": world["names"].get(str(fan), f"Fan {fan}")}
            for fr in (fan_dm.typing_frame(who), fan_dm.frame(base_id + 900_000 + fan % 1000, who, "shape")):
                await ctx.owner.post("/__slop/of-ws-frame", json={"account_id": acct, "frame": fr})
        await asyncio.sleep(2.0)
        seen = await page.evaluate("window.__bb.capture(null)")
        got["shape"] = bb.wire_shape(seen, [e for k in bb.PHASES[1:-1] for e in ev.one(k)])
        got["from_other"] = sorted({t for t, x in seen if x.get("__account_id") == other})

        acts: dict = {}
        hold = cfg["n"] / cfg["rate"]
        names = bb.phases(cfg["only"], vp)
        for name in names if cfg["profile"] else ():
            prof = await d.profiled(name, ev.phase(name, cfg["n"]), 1000 / cfg["rate"], hold)
            (out / f"{vp}-{name}.cpuprofile").write_text(json.dumps(prof))
        for mode in cfg["modes"]:
            for _ in range(cfg["reps"] if mode != "count" else 1):
                for name in names:
                    acts.setdefault(name, {}).setdefault(mode, []).append(
                        await d.run(name, mode, ev.phase(name, cfg["n"]), 1000 / cfg["rate"], hold))
        got["phases"] = bb.summary(acts)
        await page.screenshot(path=str(out / f"{vp}.png"))
        if "storm" in cfg["only"] or cfg["only"] == ["all"]:
            got["storm"] = await bb.storm(d, ctx.owner, ev, cfg["cuts"])
        if "gap" in cfg["only"] or cfg["only"] == ["all"]:
            got["gap"] = [await bb.gap(d, ctx.owner, fake, ev, cfg["gap_wait_s"]) for _ in range(cfg["gaps"])]
            await page.screenshot(path=str(out / f"{vp}-gap.png"))
        got["errors"] = errors
        return got
    except Exception:
        if bctx := next(iter(browser.contexts), None):
            for i, p in enumerate(bctx.pages):
                await p.screenshot(path=str(out / f"{vp}-failed-{i}.png"))
        raise
    finally:
        await browser.close()


async def run(ctx) -> None:
    cfg = {"n": int(ctx.param("n", 80)), "rate": float(ctx.param("rate", 40)), "cpu": float(ctx.param("cpu", 1)),
           "reps": int(ctx.param("reps", 2)), "msgs": int(ctx.param("msgs", 0)), "cuts": int(ctx.param("cuts", 5)), "gaps": int(ctx.param("gaps", 2)),
           "only": str(ctx.param("only", "all")).split("+"), "profile": bool(int(ctx.param("profile", 0))), "vps": str(ctx.param("vps", "desktop+phone")).split("+"),
           "gap_wait_s": float(ctx.param("gap_wait_s", 30)), "modes": str(ctx.param("modes", "cost+typing+count")).split("+")}
    bb.check_cfg(cfg)
    others = builds(str(ctx.param("other", "")))
    w = ctx.world
    await agency.seed(w)
    cs, by_creator, world, vault, assets = _TYPE._world(w, 40)
    world["others"] = {c["id"]: [f["id"] for f in by_creator[c["id"]][:6]] for c in cs[1:]}
    con = w.sql()
    names = dict(con.execute("SELECT fan_id, of_display_name FROM fans"))
    con.close()
    fake = ctx.of_wire
    fake.latency_s = float(ctx.param("of_ms", 50)) / 1000
    chats, msgs, _ = _SLOW._of_world(w, cs, (world["account"], world["fan"]))
    with fake.lock:
        fake._ids = itertools.count(_TYPE.SENT_ID)
        fake.extra_routes.append(_TYPE._users(names))
        fake.chats.update(chats)
        fake.messages.update(msgs)
        fake.vault_media[world["account"]] = vault
    await arm_run(ctx.owner, ctx.stack.tmp, assets, 0.0)
    await ctx.owner.post("/__slop/pump-supervise")
    want = {c["id"] for c in cs}

    async def sockets() -> bool:
        return want <= set(fake.ws_live())
    up = await bb.until(sockets, 30)
    await asyncio.sleep(4.0)
    await manager.quiesce(ctx.owner)

    cookies = [{"name": c.name, "value": c.value, "url": ctx.app, "expires": time.time() + 86400} for c in ctx.owner.c.cookies.jar]
    apps = {"this": (ctx.stack.app_env_of(), None)}
    for name, cwd in others.items():
        apps[name] = (ctx.stack.build_next_app(name, cwd=cwd), cwd)
    if len(apps) > 1:
        ctx.stack.stop_app()
        ctx.stack.start_app(apps["this"][0])
    order = [*apps, *reversed(apps)] if len(apps) > 1 else ["this"]
    runs, live = [], "this"
    async with async_playwright() as pw:
        for i, name in enumerate(order):
            env, cwd = apps[name]
            if name != live:
                ctx.stack.stop_app()
                ctx.stack.start_app(env, **({"cwd": cwd} if cwd else {}))
                live = name
            for j, vp in enumerate(cfg["vps"]):
                out = ctx.out / f"{i}-{name}"
                out.mkdir(exist_ok=True)
                res = await _viewport(pw, ctx, cookies, world, vp, cfg, out, bb.MSG_BASE + (i * 10 + j) * 10**6)
                runs.append({"app": name, "vp": vp, "load": round(os.getloadavg()[0], 1), "res": res})
                (ctx.out / "bench.json").write_text(json.dumps({"cfg": cfg, "runs": runs}, indent=1))
                lines = [f"== {name} {vp} load={runs[-1]['load']} {json.dumps(res['world'])}", *bb.table(res["phases"]),
                         *(f"  {k}: {json.dumps(res[k])}" for k in ("storm", "gap", "shape", "from_other") if k in res)]
                print("\n".join(lines), flush=True)
                ctx.note(*lines)
    ctx.metric("live_burst", runs)

    phases = [(r["app"], r["vp"], n, p) for r in runs for n, p in r["res"]["phases"].items()]
    ctx.check("every OF socket opened", up is not None, up_s=up)
    ctx.check("injected events carry every key the relay sends", all(bb.shape_ok(r["res"]["shape"]) for r in runs),
              shape=[r["res"]["shape"] for r in runs][:1])
    counted = [(a, vp, n, p) for a, vp, n, p in phases if p.get("want")]
    ctx.check("no message of the open chat dropped, doubled or reordered in a burst",
              all(bb.clean(p) for *_, p in counted) if counted else None,
              bad=[(a, vp, n, p["missing"], p["twice"]) for a, vp, n, p in counted if not bb.clean(p)])
    ctx.check("no page error", not [e for r in runs for e in r["res"]["errors"]], errors=[e for r in runs for e in r["res"]["errors"]][:5])
    storms, gaps = [r["res"]["storm"] for r in runs if "storm" in r["res"]], [g for r in runs for g in r["res"].get("gap", ())]
    ctx.check("reconnect storm: every message of the open chat shows once, in order", all(map(bb.clean, storms)) if storms else None, uncut=[s["uncut"] for s in storms])
    ctx.check("OF socket gap: every missed message shows once, in order", all(map(bb.clean, gaps)) if gaps else None,
              missing=[(g["missing"], g["want"]) for g in gaps], twice=[g["twice"] for g in gaps], uncut=[g["uncut"] for g in gaps])
