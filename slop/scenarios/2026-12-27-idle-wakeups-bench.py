from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

from playwright.async_api import async_playwright

from slop.actors import fan_dm, manager
from slop.actors.ui import LAUNCH_ARGS, track
from slop.lib.cli import load as load_scenario
from slop.lib.img_relay import arm_run
from slop.lib.of_wire import unread_rows
from slop.seed import agency, chat_media, fans, of_sessions, threads
from slop.seed import creators as creators_seed

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}
OF_WIRE = True
CREATORS = 13
OF_MS = 100
PROBE = (Path(__file__).parents[1] / "lib" / "idle_probe.js").read_text()
_SLOW = load_scenario(Path(__file__).with_name("2026-11-05-slow-connections.py"))

TABS = (("desktop", "idle"), ("desktop", "hidden"), ("desktop", "list"), ("desktop", "vault"), ("phone", "idle"), ("phone", "hidden"))
SWEEPS = ("list", "vault")
COUNTS = ("timers", "raf", "idleCb", "listeners", "observers", "commits", "fibers", "maxFibers", "domScans", "storage",
          "fetches", "aborted")
CDP = ("LayoutCount", "RecalcStyleCount", "TaskDuration", "ScriptDuration")

ARRIVE_JS = """(text) => new Promise((done) => {
  const t0 = Date.now();
  const hit = () => [...document.querySelectorAll("[data-msg-id]")].some((e) => e.textContent.includes(text));
  const mo = new MutationObserver(() => { if (hit()) { mo.disconnect(); done(Date.now()); } });
  mo.observe(document, { subtree: true, childList: true, characterData: true });
  if (hit()) { mo.disconnect(); done(t0); }
  setTimeout(() => { mo.disconnect(); done(null); }, 15000);
})"""


async def _cdp(cdp) -> dict[str, float]:
    got = {m["name"]: m["value"] for m in (await cdp.send("Performance.getMetrics"))["metrics"]}
    return {k: got.get(k, 0.0) for k in CDP}


async def _cpu(bcdp) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in (await bcdp.send("SystemInfo.getProcessInfo"))["processInfo"]:
        out[p["type"]] = out.get(p["type"], 0.0) + p["cpuTime"]
    return out


async def _sweep(page, mode: str, seconds: float) -> dict:
    x, y, w, h = await page.evaluate("""(mode) => {
      const el = mode === "vault" ? document.querySelector('[aria-label="Vault picker"]')
        : [...document.querySelectorAll("[data-chat-row]")].find((e) => e.getClientRects().length);
      const r = el.getBoundingClientRect();
      return mode === "vault" ? [r.left, r.top + 180, r.width, r.height - 240] : [r.left, r.top, r.width, innerHeight - r.top];
    }""", mode)
    await page.evaluate("window.__idle.start()")
    t0, i = time.monotonic(), 0
    while time.monotonic() - t0 < seconds:
        i += 1
        await page.mouse.move(x + w * (0.5 + 0.45 * ((i % 40) / 20 - 1)), y + 5 + (h - 10) * ((i * 7 % 600) / 600))
        await asyncio.sleep(max(0.0, i * 0.05 - (time.monotonic() - t0)))
    return {"moves": i}


async def _tab(ctx, pw, vp: str, mode: str, opened: dict, *, settle_s: float, window_s: float, gate: asyncio.Barrier) -> dict:
    browser = await pw.chromium.launch(args=LAUNCH_ARGS)
    try:
        size = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True,
                "user_agent": _SLOW.IPHONE_UA} if vp == "phone" else {"viewport": {"width": 1440, "height": 900}}
        bctx = await browser.new_context(service_workers="block", timezone_id="Europe/Ljubljana", **size)
        track(ctx, bctx)
        await bctx.add_init_script(PROBE)
        await bctx.add_cookies([{"name": c.name, "value": c.value, "url": ctx.app, "expires": time.time() + 86400}
                                for c in ctx.owner.c.cookies.jar])
        page = await bctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)[:300]))
        net: list[tuple[float, str]] = []
        page.on("request", lambda r: net.append((time.time(), f"{r.method} {r.url.split('/', 3)[-1][:140]}")))
        cdp, bcdp = await bctx.new_cdp_session(page), await browser.new_browser_cdp_session()
        await cdp.send("Performance.enable")
        await page.goto(f"{ctx.app}/messages-pro/{opened['account_id']}/{opened['id']}", wait_until="commit", timeout=60_000)
        await page.locator("[data-msg-id]:visible").first.wait_for(timeout=60_000)
        if mode == "vault":
            await page.get_by_role("button", name="Vault", exact=True).first.dispatch_event("click")
            await page.locator('[aria-label="Vault picker"] img').first.wait_for(timeout=30_000)
        await page.wait_for_timeout(settle_s * 1000)
        if mode == "hidden":
            await page.evaluate("window.__idle.hide(true)")
            await page.wait_for_timeout(8_000)
        inv = await page.evaluate("window.__idle.inventory()")
        await page.screenshot(path=str(ctx.out / f"{vp}-{mode}.png"))
        await gate.wait()
        await page.wait_for_timeout(1_000)
        m0, p0, t0 = await _cdp(cdp), await _cpu(bcdp), time.time()
        if mode in SWEEPS:
            swept = await _sweep(page, mode, window_s)
        else:
            swept = await page.evaluate("window.__idle.start()")
            await asyncio.sleep(window_s)
        c = await page.evaluate("window.__idle.stop()")
        m1, p1, t1 = await _cdp(cdp), await _cpu(bcdp), time.time()
        wall = t1 - t0
        reqs: dict[str, int] = {}
        for t, u in net:
            if t0 <= t <= t1:
                reqs[u] = reqs.get(u, 0) + 1
        await gate.wait()
        live = []
        for k in range(0 if mode in SWEEPS else 3):
            text = f"live {vp} {mode} {k}"
            seen = asyncio.create_task(page.evaluate(ARRIVE_JS, text))
            await asyncio.sleep(0.5)
            sent = time.time() * 1000
            mid = fan_dm.INJECT_ID_BASE + TABS.index((vp, mode)) * 100 + k
            await fan_dm.inject(ctx.owner, opened["account_id"], fan_dm.frame(mid, opened, text))
            at = await seen
            live.append(at and round(at - sent))
        if mode == "hidden":
            await page.evaluate("window.__idle.hide(false)")
        await page.screenshot(path=str(ctx.out / f"{vp}-{mode}-after.png"))
        return {
            **{k: c[k] for k in COUNTS}, "layouts": round(m1["LayoutCount"] - m0["LayoutCount"]),
            "styles": round(m1["RecalcStyleCount"] - m0["RecalcStyleCount"]), "requests": sum(reqs.values()),
            "task_pct": round((m1["TaskDuration"] - m0["TaskDuration"]) / wall * 100, 3),
            "renderer_pct": round((p1.get("renderer", 0) - p0.get("renderer", 0)) / wall * 100, 3),
            "sse": sum(c["sse"].values()), "live_ms": live, "errors": errors, "sweep": swept, "inventory": inv,
            "by": {**{k: v for k, v in c.items() if isinstance(v, dict)}, "requests": reqs}, "commit_log": c["commitLog"], "sse_log": c["sseLog"],
        }
    finally:
        await browser.close()


async def _pumps_up(ctx, fake, n: int) -> None:
    (await ctx.owner.post("/__slop/pump-supervise")).raise_for_status()
    t0, up = time.monotonic(), 0
    while up < n and time.monotonic() - t0 < 30:
        await asyncio.sleep(0.25)
        with fake.lock:
            up = len({c["account"] for c in fake.ws_connects})
    ctx.check("every Creator's OF socket is up", up == n, up=up, creators=n)


async def run(ctx) -> None:
    w = ctx.world
    await agency.seed(w)
    cs = creators_seed.seed(w, ctx.param("creators", CREATORS))
    by_creator = fans.seed(w, cs)
    threads.seed(w, by_creator)
    of_sessions.seed(w, cs)
    data = chat_media.seed(w, w.size["slow_conn_chat_assets"])
    pick = next(c for c in data["chats"] if not c["stale"])
    fan = next(f for f in by_creator[pick["account_id"]] if f["id"] == pick["fan_id"])
    opened = {**fan, "account_id": pick["account_id"]}
    fake = ctx.of_wire
    fake.latency_s = OF_MS / 1000
    chats, msgs, _ = _SLOW._of_world(w, cs, (opened["account_id"], opened["id"]))
    fake.chats.update(chats)
    fake.messages.update(msgs)
    for aid, rows in chats.items():
        fake.profiles[aid] = {**fake.profiles.get(aid, {}), "chatMessagesCount": len(unread_rows(rows))}
    fake.vault_media[opened["account_id"]], vault_assets = _SLOW._vault(w, w.size["slow_conn_vault_media"])
    await arm_run(ctx.owner, ctx.stack.tmp, {**data["assets"], **vault_assets}, 0.02)
    await manager.quiesce(ctx.owner)
    if int(ctx.param("pumps", 1)):
        await _pumps_up(ctx, fake, len(cs))

    want = str(ctx.param("tabs", "all"))
    tabs = [t for t in TABS if want == "all" or "-".join(t) in want.split("+")]
    settle_s, window_s = float(ctx.param("settle_s", 80)), float(ctx.param("window_s", 60))
    load0 = os.getloadavg()[0]
    async with async_playwright() as pw:
        gate = asyncio.Barrier(len(tabs))
        async with asyncio.TaskGroup() as tg:
            jobs = {f"{vp}-{mode}": tg.create_task(_tab(ctx, pw, vp, mode, opened, settle_s=settle_s, window_s=window_s, gate=gate))
                    for vp, mode in tabs}
    res = {k: j.result() for k, j in jobs.items()}
    (ctx.out / "idle.json").write_text(json.dumps({"window_s": window_s, "load": [load0, os.getloadavg()[0]], "tabs": res}, indent=1))
    keys = [*COUNTS, "layouts", "styles", "requests", "sse", "task_pct", "renderer_pct", "live_ms"]
    ctx.metric("idle", {k: {m: r[m] for m in keys} for k, r in res.items()})
    ctx.note(f"{'':12}" + "".join(f"{k:>16}" for k in res),
             *(f"{m:12}" + "".join(f"{str(r[m]):>16}" for r in res.values()) for m in keys),
             *(f"{m:12}" + "".join(f"{str(r['inventory'][m]):>16}" for r in res.values()) for m in ("timeouts", "intervals")),
             f"load {load0:.1f} -> {os.getloadavg()[0]:.1f}")
    ctx.check("a live DM reaches the open thread in idle and hidden tabs",
              all(all(x is not None for x in r["live_ms"]) for r in res.values()), live={k: r["live_ms"] for k, r in res.items()})
    ctx.check("no page error", not any(r["errors"] for r in res.values()), errors={k: r["errors"] for k, r in res.items() if r["errors"]})
    ctx.check("no aborted fetch", not any(r["aborted"] for r in res.values()))
