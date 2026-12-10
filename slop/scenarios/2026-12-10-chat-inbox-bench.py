"""Chat-inbox bench (idle-warm P1): what a chatter waits for after Messages Pro settles, and the guardrails every
warm change must keep. A measurement, `--net jp` by default (lib/net.py CDP throttle; any non-wire `--net=X`).

Stack as slow-connections: production build behind lib/wan.py's TLS + h2 edge, OF at its wire (lib/of_wire.py,
each call `of_ms`), the CDN fake for vault thumbs. World: `creators` (3) Creators, `fans` (60) Fans each, every Fan a
seeded thread; OF's chat list and threads from those rows (slow-connections `_of_world`). Every chat read except
three of Creator A's (A's newest three: the unread warm's first tier); two more of A's are read targets, one chat of
Creator B the other-Creator target; A's oldest chat takes the sends (the warm and the bench never open it). Every
Creator has `vault_media` tiles in its OF vault. OF answers 429 ("Please allow 1 seconds") to a Creator's thread read
beyond THREAD_BURST inside any rolling THREAD_WINDOW_S (`rate_window`).

One desktop context (1600x1000), after one untimed warm-up of `/` and a cold relay (slow-connections `_cold_relay`):
  inbox    /messages-pro loaded: first inbox paint = first `[data-chat-row]` (first load only)
  sends    POSTs to the sink, from the page (no input event: the warm loop is not paused), back to back
           while a background (`X-Priority: background`) read of A is in flight, until `sends` (10) of them overlapped
           one on the wire; no background read for a while -> reload /messages-pro to retrigger the warm (<= RELOADS)
  quiet    the network DRAIN_MS quiet and no background read outstanding
  sends    `sends` more: the warm-off leg; then quiet again
  chats    3 unread, 2 read (A), 1 other Creator (B), each clicked: chat.open = its newest message painted
           (the first one is the first chat paint)
  vault    the composer's Vault button: vault paint = the picker's first tile
  page-2   wheel the Fan List to its bottom: page-2 wait = from reaching the bottom to the first row of a Fan not
           listed after the sends (0 if one was already there)
OF calls per flow (fake OF side) recorded. Numbers in `bench.json` (the orchestrator copies it to
.scratch/idle-warm/out/bench-*.json) and metric `bench`.

Checks (pure verdicts in lib/chat_inbox_bench.py, each forced red in lib/test_chat_inbox_bench.py):
  C_PEEK  no OF thread GET without the peek id (INT64_MAX: a GET without it marks read) or a real older-page cursor,
          except a clicked Fan's own GETs from its click on
  C_429   OF answered no 429
  C_SEND  send median: the warm-on sends that overlapped a background read of A vs the warm-off sends, within 10 %; no
          warm-off send overlapped one; no warm-on send queued (browser start -> OF arrival over the warm-off median
          + SEND_QUEUE_SLACK_MS)
  C_COLD  first inbox paint and first chat paint: `--set baseline=a.json,b.json` (bench.json of 2 back-to-back main
          runs on the same host) -> each <= their median + max(their spread, COLD_FLOOR_MS); no baseline: mode
          `capture_only` (passes, not a verdict)
  C_MEASURED  every flow produced its number, >= `sends` warm-on sends overlapped a background read
"""
from __future__ import annotations

import asyncio
import importlib
import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from slop.actors.ui import LAUNCH_ARGS, track
from slop.lib.chat_inbox_bench import (THREAD_ROUTE, cold_verdict, count_429, nonpeek_heads, of_calls, overlaps,
                                       page2_new, queue_ms, queued_sends, send_verdict, too_soon)
from slop.lib.net import Meter, emulate
from slop.lib.wan import WanEdge
from slop.seed import agency, fans, of_sessions, threads
from slop.seed import creators as creators_seed

_sc = importlib.import_module("slop.scenarios.2026-11-05-slow-connections")

UI = True
APP_MODE = "prod"
OF_WIRE = True
CREATORS = 3
FANS = 60
OF_MS = 300
CDN_MS = 50
VAULT_MEDIA = 48
SENDS = 10
SEND_GAP_S = 0.2
SEND_CAP = 40
RELOADS = 10
DRAIN_MS = 5_000
QUIET_CAP_S = 30
SEND_QUEUE_SLACK_MS = 150
COLD_FLOOR_MS = 150
BG_WAIT_S = 15
BG_GAP_S = 3
GESTURE_S = 0.5
THREAD_BURST = 5
THREAD_WINDOW_S = 1.0
SEND_ROUTE = "POST /api2/v2/chats/{id}/messages"

C_PEEK = "no OF thread head GET without the peek id for a Fan the bench did not click"
C_429 = "OF answered no 429"
C_SEND = "send time warm-on vs warm-off within 10 %, none queued behind a background read"
C_COLD = "no cold-paint regression (first inbox paint, first chat paint)"
C_MEASURED = "every flow measured (inbox, 6 chat opens, vault paint, page-2 wait)"

SEND_JS = """async ([fan, aid, text]) => {
  const t = performance.now();
  const r = await fetch(`/api/of/v2/chats/${fan}/messages`, {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "Accept": "application/json", "X-Account-Id": aid,
              "X-Op-Id": crypto.randomUUID()},
    body: JSON.stringify({text, price: 0, media_files: []})});
  await r.text();
  const t1 = performance.now();
  return {status: r.status, start: performance.timeOrigin + t, end: performance.timeOrigin + t1, ms: t1 - t};
}"""
ROWS_JS = """(mode) => { const rows = [...document.querySelectorAll('[data-chat-row]')]; let el = rows[0] && rows[0].parentElement;
  while (el && !/(auto|scroll)/.test(getComputedStyle(el).overflowY)) el = el.parentElement;
  const handles = rows.map(x => [...x.querySelectorAll('span')].find(s => s.textContent.startsWith('@')))
    .filter(Boolean).map(s => s.textContent.slice(1));
  if (mode === "wheel" && el) el.dispatchEvent(new WheelEvent("wheel", {deltaY: 1200, bubbles: true}));
  if (mode === "bottom" && el) el.scrollTop = el.scrollHeight;
  return {top: el ? el.scrollTop : 0, h: el ? el.clientHeight : 0, sh: el ? el.scrollHeight : 0, handles}; }"""


def _world(ctx):
    w = ctx.world
    cs = creators_seed.seed(w, ctx.param("creators", CREATORS))
    by_creator = fans.seed(w, cs, ctx.param("fans", FANS))
    threads.seed(w, by_creator, frac=1.0)
    of_sessions.seed(w, cs)
    a, b = cs[0]["id"], cs[1]["id"]
    chats, msgs, _ = _sc._of_world(w, cs, (a, by_creator[a][0]["id"]))
    unread = {(a, c["withUser"]["id"]) for c in chats[a][:3]}
    for aid, rows in chats.items():
        for c in rows:
            c["unreadMessagesCount"] = 1 if (aid, c["withUser"]["id"]) in unread else 0
    con = w.sql()
    with con:
        con.execute("UPDATE chats SET unread_count = 0")
        con.executemany("UPDATE chats SET unread_count = 1 WHERE account_id = ? AND fan_id = ?", list(unread))
    con.close()
    pick = lambda aid, i, kind: {"kind": kind, "account_id": aid, "fan": chats[aid][i]["withUser"]["id"]}  # noqa: E731
    targets = [*(pick(a, i, "unread") for i in range(3)), *(pick(a, i, "read") for i in (3, 4)), pick(b, 0, "other")]
    for t in targets:
        t["username"] = f"u{t['fan']}"
        t["newest"] = msgs[t["account_id"]][t["fan"]][0]["id"]
    sink = pick(a, len(chats[a]) - 1, "send")
    return cs, chats, msgs, targets, sink


async def _send(ctx, page, sink: dict, label: str, bg: list[dict]) -> dict:
    marker = f"[sb:{label}]"
    r = await page.evaluate(SEND_JS, [sink["fan"], sink["account_id"], f"slop bench {ctx.seed} {marker}"])
    r["marker"] = marker
    r["overlap"] = overlaps(r["start"] / 1000, r["end"] / 1000, bg, sink["account_id"])
    return r


async def _burst_leg(ctx, page, sink: dict, bg: list[dict], live: dict, reload) -> tuple[list[dict], int]:
    need, out, rounds, wait = ctx.param("sends", SENDS), [], 0, BG_WAIT_S

    def mine() -> bool:
        return any(x["account"] == sink["account_id"] for x in live.values())
    while sum(s["overlap"] for s in out) < need and len(out) < SEND_CAP:
        end = time.monotonic() + wait
        while not mine() and time.monotonic() < end:
            await asyncio.sleep(0.02)
        if mine():
            out.append(await _send(ctx, page, sink, f"on:{len(out)}", bg))
            wait = BG_GAP_S
            continue
        if rounds >= RELOADS:
            break
        rounds += 1
        await reload()
        wait = BG_WAIT_S
    return out, rounds


async def _quiet(page, meter, live: dict, timeout_ms: int) -> int:
    end = time.monotonic() + QUIET_CAP_S
    while True:
        meter.mark()
        await meter.settled(page, "body", idle_ms=DRAIN_MS, timeout_ms=timeout_ms)
        if not live or time.monotonic() > end:
            return len(live)
        while live and time.monotonic() < end:
            await asyncio.sleep(0.1)


async def _page2(page, page1: set[str], skip: set[str], timeout_ms: int) -> dict:
    out: dict = {"page1_fans": len(page1), "wait_ms": None}
    t_bottom, t_wheel = None, 0.0
    end = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < end:
        if time.monotonic() - t_wheel > GESTURE_S:
            t_wheel = time.monotonic()
            await page.evaluate(ROWS_JS, "wheel")
            await page.wait_for_timeout(50)
            await page.evaluate(ROWS_JS, "bottom")
        s = await page.evaluate(ROWS_JS, "")
        new = page2_new(s["handles"], page1, skip)
        if t_bottom is None and s["top"] + s["h"] >= s["sh"] - 2:
            t_bottom = time.monotonic()
            if new:
                return {**out, "rows": len(s["handles"]), "new": new[:5], "wait_ms": 0}
        if t_bottom is not None and new:
            return {**out, "rows": len(s["handles"]), "new": new[:5],
                    "wait_ms": round((time.monotonic() - t_bottom) * 1000)}
        await asyncio.sleep(0.05)
    return {**out, "rows": len(s["handles"]), "at_bottom": t_bottom is not None,
            "scroll": {k: s[k] for k in ("top", "h", "sh")}}


def _baselines(spec: str) -> list[dict]:
    return [json.loads(Path(p).read_text())["cold"] for p in spec.split(",") if p.strip()]


async def run(ctx) -> None:  # noqa: C901  one flow, its checks in order
    await agency.seed(ctx.world)
    cs, chats, msgs, targets, sink = _world(ctx)
    fake = ctx.of_wire
    fake.latency_s = ctx.param("of_ms", OF_MS) / 1000
    fake.chats.update(chats)
    fake.messages.update(msgs)
    assets: dict = {}
    for c in cs:
        fake.vault_media[c["id"]], a = _sc._vault(ctx.world, ctx.param("vault_media", VAULT_MEDIA))
        assets |= a
    prof = ctx.net or "jp"
    timeout_ms = ctx.param("timeout_ms", 120_000)
    bench: dict = {"net": prof, "targets": [{k: t[k] for k in ("kind", "account_id", "fan")} for t in targets]}
    flows: dict[str, dict] = {}
    clicks: dict[tuple[str, int], float] = {}
    bg: list[dict] = []
    edge = await asyncio.to_thread(WanEdge, ctx.stack, 0)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(args=[*LAUNCH_ARGS, *edge.chrome_args])
            try:
                bench["warm_up"] = await _sc._warm_up(ctx, browser, edge, timeout_ms)
                bench["relay"] = await _sc._cold_relay(ctx, assets)
                with fake.lock:
                    for c in cs:
                        fake.rate_window[(c["id"], THREAD_ROUTE)] = (THREAD_BURST, THREAD_WINDOW_S)
                    since = len(fake.calls)
                bctx = await browser.new_context(viewport={"width": 1600, "height": 1000}, service_workers="block")
                track(ctx, bctx)
                await bctx.add_cookies([{"name": c.name, "value": c.value, "url": edge.url,
                                         "expires": time.time() + 86400} for c in ctx.owner.c.cookies.jar])
                page = await bctx.new_page()
                live: dict = {}

                def started(req) -> None:
                    if (req.headers.get("x-priority") or "").lower() == "background":
                        live[req] = {"path": urlsplit(req.url).path, "account": req.headers.get("x-account-id"),
                                     "start": time.time(), "end": None}
                        bg.append(live[req])

                def ended(req) -> None:
                    if req in live:
                        live.pop(req)["end"] = time.time()
                page.on("request", started)
                page.on("requestfinished", ended)
                page.on("requestfailed", ended)
                cdp = await bctx.new_cdp_session(page)
                bench["conditions"] = await emulate(cdp, prof)
                meter = Meter(cdp)
                shots = ctx.out / "screenshots"

                async def timed(name: str, act, key: str, idle_ms: int = 1500) -> dict:
                    meter.mark()
                    t0 = time.time()
                    await act()
                    r = await meter.settled(page, key, idle_ms=idle_ms, timeout_ms=timeout_ms)
                    with fake.lock:
                        r["of_calls"] = of_calls(fake.calls[since:], t0, time.time())
                    await _sc._shot(page, str(shots / f"{name}-settled.png"))
                    flows[name] = {k: r.get(k) for k in ("key_ms", "settled_ms", "requests", "of_calls")}
                    return r

                rows = page.locator("[data-chat-row]")

                async def reload() -> None:
                    await page.reload(wait_until="commit", timeout=timeout_ms)
                    gone = time.time()
                    for req in list(live):
                        live.pop(req)["end"] = gone
                    await rows.first.wait_for(timeout=timeout_ms)

                meter.mark()
                t0 = time.time()
                await page.goto(edge.url + "/messages-pro", wait_until="commit", timeout=timeout_ms)
                await rows.first.wait_for(timeout=timeout_ms)
                inbox_paint = round((time.time() - t0) * 1000)
                t_on = time.time()
                with fake.lock:
                    flows["inbox"] = {"key_ms": inbox_paint, "of_calls": of_calls(fake.calls[since:], t0, t_on)}
                warm_on, reloads = await _burst_leg(ctx, page, sink, bg, live, reload)
                left_on = await _quiet(page, meter, live, timeout_ms)
                t_off = time.time()
                with fake.lock:
                    flows["sends-on"] = {"sends": len(warm_on), "reloads": reloads, "bg_left": left_on,
                                         "bg_left_paths": sorted({x["path"] for x in live.values()}),
                                         "of_calls": of_calls(fake.calls[since:], t_on, t_off)}
                await _sc._shot(page, str(shots / "inbox-settled.png"))
                warm_off = []
                for i in range(ctx.param("sends", SENDS)):
                    warm_off.append(await _send(ctx, page, sink, f"off:{i}", bg))
                    await asyncio.sleep(SEND_GAP_S)
                left_off = await _quiet(page, meter, live, timeout_ms)
                with fake.lock:
                    flows["sends-off"] = {"sends": len(warm_off), "bg_left": left_off,
                                          "of_calls": of_calls(fake.calls[since:], t_off, time.time())}
                for s in (*warm_on, *warm_off):
                    s["overlap"] = overlaps(s["start"] / 1000, s["end"] / 1000, bg, sink["account_id"])
                with fake.lock:
                    arrivals = [(str((x.get("body") or {}).get("text") or ""), x["t"] - fake.latency_s)
                                for x in fake.sends.get(sink["account_id"], ())]
                queue = queue_ms([{"marker": s["marker"], "start": s["start"] / 1000} for s in (*warm_on, *warm_off)],
                                 arrivals)
                bench["sends"] = {"warm_on": [{**s, "queue_ms": qm} for s, qm in zip(warm_on, queue[:len(warm_on)])],
                                  "warm_off": [{**s, "queue_ms": qm} for s, qm in zip(warm_off, queue[len(warm_on):])]}
                page1 = set((await page.evaluate(ROWS_JS, ""))["handles"])

                opens = []
                for i, t in enumerate(targets):
                    row = rows.filter(has=page.get_by_text(f"@{t['username']}", exact=True)).first

                    async def click(row=row, key=(t["account_id"], t["fan"])) -> None:
                        clicks.setdefault(key, time.time())
                        await row.click()
                    await timed(f"chat-{i + 1}-{t['kind']}", click, f'[data-msg-id="{t["newest"]}"]')
                    opens.append({"kind": t["kind"], **flows[f"chat-{i + 1}-{t['kind']}"]})
                bench["chat_open"] = opens

                async def vault():
                    await page.locator("[data-composer-area]").get_by_role("button", name="Vault", exact=True).click()
                await timed("vault", vault, "[role=dialog] [data-tile-id]")
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
                if await page.get_by_role("dialog", name="Vault picker").count():
                    await page.keyboard.press("Escape")

                meter.mark()
                t0 = time.time()
                p2 = await _page2(page, page1, {f"u{sink['fan']}"}, timeout_ms)
                await meter.settled(page, "body", timeout_ms=timeout_ms)
                with fake.lock:
                    p2["of_calls"] = of_calls(fake.calls[since:], t0, time.time())
                await _sc._shot(page, str(shots / "page-2-settled.png"))
                flows["page-2"] = p2
                await bctx.close()
            finally:
                await browser.close()
    finally:
        edge.close()

    with fake.lock:
        calls = [dict(c) for c in fake.calls[since:]]
    cold = {"inbox_paint_ms": flows["inbox"]["key_ms"], "chat_paint_ms": opens[0]["key_ms"] if opens else None}
    by_kind = {k: [o["key_ms"] for o in opens if o["kind"] == k] for k in ("unread", "read", "other")}
    bench |= {"cold": cold, "flows": flows, "chat_open_ms": by_kind,
              "vault_paint_ms": flows.get("vault", {}).get("key_ms"), "page2_wait_ms": flows["page-2"]["wait_ms"],
              "of_calls_total": len(calls), "of_429": count_429(calls), "background_reads": len(bg),
              "sink": {k: sink[k] for k in ("account_id", "fan")}}

    with fake.lock:
        cursors = {m["id"] for by_fan in fake.messages.values() for ms in by_fan.values() for m in ms}
    peek = nonpeek_heads(calls, clicks, cursors)
    ctx.check(C_PEEK, not peek, nonpeek=peek[:20], n=len(peek))
    ctx.check(C_429, bench["of_429"] == 0, n=bench["of_429"], thread_429s=too_soon(calls, THREAD_ROUTE)[:20],
              routes=sorted({c["route"] for c in calls if c["status"] == 429}))
    on, off = bench["sends"]["warm_on"], bench["sends"]["warm_off"]
    burst = [s for s in on if s["overlap"]]
    ok_ms, sd = send_verdict([s["ms"] for s in burst if s["status"] < 300],
                             [s["ms"] for s in off if s["status"] < 300 and not s["overlap"]],
                             sum(s["overlap"] for s in off))
    queued = queued_sends([s["queue_ms"] for s in burst],
                          [s["queue_ms"] for s in off if s["queue_ms"] is not None and not s["overlap"]],
                          slack_ms=SEND_QUEUE_SLACK_MS)
    bench["send_verdict"] = {**sd, "queued": queued}
    ctx.check(C_SEND, ok_ms and not queued and all(s["status"] < 300 for s in (*on, *off)), **sd, queued=queued,
              statuses=sorted({s["status"] for s in (*on, *off)}))
    ok_cold, cd = cold_verdict(cold, _baselines(ctx.param("baseline", "")), floor_ms=COLD_FLOOR_MS)
    bench["cold_verdict"] = cd
    ctx.check(C_COLD, ok_cold, **cd)
    missing = [k for k, v in (("inbox", cold["inbox_paint_ms"]), *((f"chat-{i + 1}", o["key_ms"])
               for i, o in enumerate(opens)), ("vault", bench["vault_paint_ms"]),
               ("page-2", bench["page2_wait_ms"])) if v is None]
    need = ctx.param("sends", SENDS)
    ctx.check(C_MEASURED, len(opens) == len(targets) and not missing and len(burst) >= need, missing=missing,
              overlapped_sends=len(burst), need=need, reloads=flows["sends-on"]["reloads"])

    (ctx.out / "bench.json").write_text(json.dumps(bench, indent=1, default=str))
    ctx.metric("bench", bench)
    ctx.note("chat-inbox bench (ms): inbox paint / chat.open unread, read, other / vault paint / page-2 wait",
             f"{cold['inbox_paint_ms']} / {by_kind['unread']} {by_kind['read']} {by_kind['other']} / "
             f"{bench['vault_paint_ms']} / {bench['page2_wait_ms']}",
             f"sends warm-on vs off median: {sd.get('burst_median_ms')} vs {sd.get('quiet_median_ms')}",
             f"OF calls per flow: {json.dumps({k: v.get('of_calls') for k, v in flows.items()})}",
             f"numbers: {ctx.out / 'bench.json'}")
