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
  quiet    network DRAIN_MS quiet, no background read outstanding; then `sends` more (warm-off leg), quiet again
  chats    3 unread, 2 read (A), 1 other Creator (B), clicked: chat.open = its newest message painted by the real
           thread (first one = first chat paint); first paint = that message visible, row preview bubble included;
           thread = second-newest painted (a preview can only show the newest)
  vault    the composer's Vault button: vault paint = the picker's first tile
  page-2   wheel the Fan List to its bottom: page-2 wait = from reaching the bottom to the first row of a Fan not
           listed after the sends (0 if one was already there); press: 3 cold read B/C chats, down/90 ms/up, from down
  deep     `deep_unread` (12) unread chats of Creator C older than A's three; rank DEEP_RANK clicked cold: real
           bubble = newest painted by the thread (no row preview), thread = second-newest painted, ready = settled
OF calls per flow recorded. Numbers in `bench.json` (copied to .scratch/idle-warm/out/bench-*.json) and metric `bench`.

Checks (pure verdicts in lib/chat_inbox_bench.py, each forced red in lib/test_chat_inbox_bench.py):
  C_PEEK  no OF thread GET without the peek id (INT64_MAX: a GET without it marks read) or a real older-page cursor,
          except a clicked Fan's own GETs from its click on
  C_429   OF answered no 429
  C_SEND  send median: the warm-on sends that overlapped a background read of A vs the warm-off sends, within 10 %; no
          warm-off send overlapped one; no warm-on send queued (browser start -> OF arrival over the warm-off median
          + SEND_QUEUE_SLACK_MS)
  C_COLD  first inbox paint and first chat paint vs `--set baseline=a.json,b.json` (bench.json of 2 back-to-back main
          runs, same host): each <= median + max(spread, min(COLD_FLOOR_MS, 25 % median)); none: skipped, capture_only
  C_MEASURED  every flow produced its number (notified+deep too), >= `sends` warm-on sends overlapped a background read
  C_BUDGET  the run finished inside `budget_s` (BUDGET_S); past it the browser flow stops, only this check is recorded
"""
from __future__ import annotations

import asyncio
import importlib
import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright

from slop.actors import fan_dm
from slop.actors.ui import LAUNCH_ARGS, track
from slop.lib.chat_inbox_bench import (PEEK_ID, THREAD_ROUTE, cold_verdict, count_429, nonpeek_heads, of_calls,
                                       overlaps, page2_new, queue_ms, queued_sends, send_verdict, sent_ok,
                                       too_soon)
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
NOTIFY_WAIT_S = 1.0
THREAD_BURST = 5
THREAD_WINDOW_S = 1.0
BUDGET_S = 900
SEND_TIMEOUT_MS = 30_000
PRESS_HOLD_MS = 90
PRESSES = 3
PRESS_WAIT_MS = 20_000
PRESS_AIM_TRIES = 20
PRESS_AIM_MS = 5_000
DEEP_UNREAD = 12
DEEP_RANK = 11
SEND_ROUTE = "POST /api2/v2/chats/{id}/messages"

C_PEEK = "no OF thread head GET without the peek id for a Fan the bench did not click"
C_429 = "OF answered no 429"
C_SEND = "send time warm-on vs warm-off within 10 %, none queued behind a background read"
C_COLD = "no cold-paint regression (first inbox paint, first chat paint)"
C_MEASURED = "every flow measured (inbox, 6 chat opens, vault paint, notified open, page-2 wait)"
C_BUDGET = "bench finished inside its wall-clock budget"

SEND_JS = """async ([fan, aid, text, timeoutMs]) => {
  const t = performance.now();
  let status = 0;
  try {
    const r = await fetch(`/api/of/v2/chats/${fan}/messages`, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "Accept": "application/json", "X-Account-Id": aid,
                "X-Op-Id": crypto.randomUUID()},
      body: JSON.stringify({text, price: 0, media_files: []}), signal: AbortSignal.timeout(timeoutMs)});
    await r.text();
    status = r.status;
  } catch {}
  const t1 = performance.now();
  return {status, start: performance.timeOrigin + t, end: performance.timeOrigin + t1, ms: t1 - t};
}"""
CACHE_JS = """([aid, fan]) => { const el = document.querySelector('[data-chat-row]');
  const k = el && Object.keys(el).find(k => k.startsWith('__reactFiber$')); let f = k && el[k], qc = null;
  while (f && !qc) { const c = f.memoizedProps && f.memoizedProps.client; if (c && c.getQueryCache) qc = c; f = f.return; }
  if (!qc) return {err: 'no query client'};
  const all = qc.getQueryCache().getAll(), same = (q) => String(q.queryKey[1]) === String(aid) && String(q.queryKey[2]) === String(fan);
  const view = (q) => { const d = q.state.data; return {key: JSON.stringify(q.queryKey), n: d ? (d.messages || d).length : null,
    partial: !!(d && d.partial), at: q.state.dataUpdatedAt, status: q.state.status, fetch: q.state.fetchStatus,
    obs: q.getObserversCount()}; };
  const row = all.filter(q => q.queryKey[0] === 'chats').flatMap(q => ((q.state.data || {}).pages || [])
    .flatMap(p => p.rows || [])).find(r => String(r.withUser && r.withUser.id) === String(fan));
  return {seed: all.filter(q => q.queryKey[0] === 'messages-local-seed' && same(q)).map(view),
    msgs: all.filter(q => q.queryKey[0] === 'messages' && same(q)).map(view),
    partial_seeds: all.filter(q => q.queryKey[0] === 'messages-local-seed' && q.state.data && q.state.data.partial).length,
    row_id_type: row ? typeof row.withUser.id : null, row_last_id: row && row.lastMessage ? row.lastMessage.id : null,
    row_unread: row ? row.unreadMessagesCount : null, now: Date.now()}; }"""
INBOX_JS = """async (fan) => { const r = await fetch('/admin/screens/inbox?cursor=0', {credentials: 'same-origin'});
  const b = await r.json(); return (b.answers || []).filter(a => a.read === 'chats' && a.body).map(a => ({account: a.accountId,
    heads: (a.body.threadHeads || []).length, has: (a.body.threadHeads || []).some(h => String(h.fan_id) === String(fan)),
    unread: ((a.body.list || []).filter(c => c.unreadMessagesCount > 0)).length})); }"""
ROWS_JS = """(mode) => { const rows = [...document.querySelectorAll('[data-chat-row]')]; let el = rows[0] && rows[0].parentElement;
  while (el && !/(auto|scroll)/.test(getComputedStyle(el).overflowY)) el = el.parentElement;
  const handles = rows.map(x => [...x.querySelectorAll('span')].find(s => s.textContent.startsWith('@')))
    .filter(Boolean).map(s => s.textContent.slice(1));
  if (mode === "wheel" && el) el.dispatchEvent(new WheelEvent("wheel", {deltaY: 1200, bubbles: true}));
  if (mode === "bottom" && el) el.scrollTop = el.scrollHeight;
  if (mode === "step" && el) el.scrollTop += el.clientHeight;
  return {top: el ? el.scrollTop : 0, h: el ? el.clientHeight : 0, sh: el ? el.scrollHeight : 0, handles}; }"""


def _world(ctx):
    w = ctx.world
    cs = creators_seed.seed(w, ctx.param("creators", CREATORS))
    by_creator = fans.seed(w, cs, ctx.param("fans", FANS))
    threads.seed(w, by_creator, frac=1.0)
    of_sessions.seed(w, cs)
    a, b = cs[0]["id"], cs[1]["id"]
    chats, msgs, _ = _sc._of_world(w, cs, (a, by_creator[a][0]["id"]))
    pick = lambda aid, i, kind: {"kind": kind, "account_id": aid, "fan": chats[aid][i]["withUser"]["id"]}  # noqa: E731
    deep: list[dict] = []
    if len(cs) > 2 and ctx.param("deep_unread", DEEP_UNREAD):
        c, cutoff = cs[2]["id"], chats[a][2]["lastMessage"]["createdAt"]
        older = [i for i, row in enumerate(chats[c]) if row["lastMessage"]["createdAt"] < cutoff]
        deep = [pick(c, i, "deep") for i in older[:ctx.param("deep_unread", DEEP_UNREAD)]]
    unread = {(a, c["withUser"]["id"]) for c in chats[a][:3]} | {(d["account_id"], d["fan"]) for d in deep}
    for aid, rows in chats.items():
        for c in rows:
            c["unreadMessagesCount"] = 1 if (aid, c["withUser"]["id"]) in unread else 0
    con = w.sql()
    with con:
        con.execute("UPDATE chats SET unread_count = 0")
        con.executemany("UPDATE chats SET unread_count = 1 WHERE account_id = ? AND fan_id = ?", list(unread))
    con.close()
    targets = [*(pick(a, i, "unread") for i in range(3)), *(pick(a, i, "read") for i in (3, 4)), pick(b, 0, "other")]
    for t in (*targets, *deep):
        t["username"] = f"u{t['fan']}"
        t["newest"] = msgs[t["account_id"]][t["fan"]][0]["id"]
        t["second"] = (msgs[t["account_id"]][t["fan"]][1:2] or [{}])[0].get("id")
    sink = pick(a, len(chats[a]) - 1, "send")
    fan_of = {f["id"]: f for f in by_creator[a]}
    notify_pool = [fan_of[c["withUser"]["id"]] for c in chats[a][5:-1]]
    return cs, chats, msgs, targets, sink, notify_pool, deep


async def _send(ctx, page, sink: dict, label: str, bg: list[dict]) -> dict:
    marker = f"[sb:{label}]"
    r = await page.evaluate(SEND_JS, [sink["fan"], sink["account_id"], f"slop bench {ctx.seed} {marker}",
                                      SEND_TIMEOUT_MS])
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


def _paint_sel(newest) -> str:
    return f'[data-msg-id="{newest}"], [data-preview-msg-id="{newest}"]'


async def _visible_ms(page, sel: str, t0: float, timeout_ms: int) -> int | None:
    try:
        await page.locator(sel).first.wait_for(state="visible", timeout=timeout_ms)
    except PlaywrightTimeout:
        return None
    return round((time.time() - t0) * 1000)


async def _press_point(page, row) -> tuple[float, float] | None:
    center = "el => el.scrollIntoView({block: 'center'})"
    await row.evaluate(center, timeout=PRESS_AIM_MS)
    last = None
    for _ in range(PRESS_AIM_TRIES):
        await page.wait_for_timeout(150)
        b = await row.bounding_box()
        if b and last and b["y"] == last["y"]:
            x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
            if await row.evaluate("(el, [x, y]) => el.contains(document.elementFromPoint(x, y))", [x, y]):
                return x, y
            await row.evaluate(center, timeout=PRESS_AIM_MS)
        last = b
    return None


async def _page2(page, page1: set[str], skip: set[str], timeout_ms: int) -> dict:
    out: dict = {"page1_fans": len(page1), "wait_ms": None}
    t_bottom, t_wheel = None, 0.0
    end = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < end:
        if time.monotonic() - t_wheel > GESTURE_S:
            t_wheel = time.monotonic()
            await page.evaluate(ROWS_JS, "wheel")
            await page.wait_for_timeout(50)
            await page.evaluate(ROWS_JS, "step")
        s = await page.evaluate(ROWS_JS, "")
        new = page2_new(s["handles"], page1, skip)
        if t_bottom is None and new:
            return {**out, "rows": len(s["handles"]), "new": new[:5], "wait_ms": 0}
        if t_bottom is None and s["top"] + s["h"] >= s["sh"] - 2:
            t_bottom = time.monotonic()
        if t_bottom is not None and new:
            return {**out, "rows": len(s["handles"]), "new": new[:5],
                    "wait_ms": round((time.monotonic() - t_bottom) * 1000)}
        await asyncio.sleep(0.05)
    return {**out, "rows": len(s["handles"]), "at_bottom": t_bottom is not None,
            "scroll": {k: s[k] for k in ("top", "h", "sh")}}


def _baselines(spec: str) -> list[dict]:
    return [json.loads(Path(p).read_text())["cold"] for p in spec.split(",") if p.strip()]


async def run(ctx) -> None:  # noqa: C901  one flow, its checks in order
    t_run = time.monotonic()
    await agency.seed(ctx.world)
    cs, chats, msgs, targets, sink, notify_pool, deep = _world(ctx)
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
    budget_s = ctx.param("budget_s", BUDGET_S)
    edge = await asyncio.to_thread(WanEdge, ctx.stack, 0)
    try:
        async with asyncio.timeout(budget_s - (time.monotonic() - t_run)) as budget, async_playwright() as pw:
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
                probe: dict = {}
                if len(deep) >= DEEP_RANK - 3:
                    pd = deep[DEEP_RANK - 4]
                    probe["after_inbox"] = await page.evaluate(CACHE_JS, [pd["account_id"], pd["fan"]])

                opens = []
                for i, t in enumerate(targets):
                    row = rows.filter(has=page.get_by_text(f"@{t['username']}", exact=True)).first
                    first: list[asyncio.Task] = []

                    async def click(row=row, key=(t["account_id"], t["fan"]), newest=t["newest"],
                                    second=t["second"]) -> None:
                        clicks.setdefault(key, time.time())
                        first.append(asyncio.create_task(_visible_ms(page, _paint_sel(newest), time.time(), timeout_ms)))
                        if second is not None:
                            first.append(asyncio.create_task(
                                _visible_ms(page, f'[data-msg-id="{second}"]', time.time(), timeout_ms)))
                        await row.click()
                    name = f"chat-{i + 1}-{t['kind']}"
                    await timed(name, click, f'[data-msg-id="{t["newest"]}"]')
                    flows[name]["first_paint_ms"] = await first[0]
                    flows[name]["thread_ms"] = await first[1] if len(first) > 1 else None
                    opens.append({"kind": t["kind"], **flows[name]})
                bench["chat_open"] = opens

                async def vault():
                    await page.locator("[data-composer-area]").get_by_role("button", name="Vault", exact=True).click()
                await timed("vault", vault, "[role=dialog] [data-tile-id]")
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
                if await page.get_by_role("dialog", name="Vault picker").count():
                    await page.keyboard.press("Escape")

                def thread_reads(aid, fan, t0=0.0, t1=float("inf")) -> list[dict]:
                    return [c for c in fake.calls if c["route"] == THREAD_ROUTE and str(c["account"]) == str(aid)
                            and c["path"].rstrip("/").split("/")[-2] == str(fan)
                            and t0 <= (c.get("t0") or c["t"]) < t1]
                with fake.lock:
                    notified = next((f for f in notify_pool if not thread_reads(f["account_id"], f["id"])), None)
                if notified is None:
                    raise RuntimeError("notified open: every candidate chat was read before the inject")
                n_aid, n_fan = notified["account_id"], notified["id"]
                fr = fan_dm.frame(fan_dm.INJECT_ID_BASE, notified, f"slop bench notify {ctx.seed}")
                with fake.lock:
                    fake.messages.setdefault(n_aid, {}).setdefault(n_fan, []).insert(0, fr["api2_chat_message"])
                    fake.head_chat(n_aid, n_fan, fr["api2_chat_message"])
                    fake.chats[n_aid][0]["unreadMessagesCount"] = 1
                t_inject = time.time()
                (await fan_dm.inject(ctx.owner, n_aid, fr)).raise_for_status()
                await asyncio.sleep(NOTIFY_WAIT_S)
                n_row = rows.filter(has=page.get_by_text(f"@{notified['username']}", exact=True)).first
                await n_row.wait_for(timeout=timeout_ms)

                async def click_notified() -> None:
                    clicks.setdefault((n_aid, n_fan), time.time())
                    await n_row.click()
                await timed("notified", click_notified, f'[data-msg-id="{fan_dm.INJECT_ID_BASE}"]')
                t_click = clicks[(n_aid, n_fan)]
                warm = next((x for x in bg if x["start"] >= t_inject and x["start"] < t_click
                             and x["path"].endswith(f"/chats/{n_fan}/messages") and x["account"] == str(n_aid)), None)
                with fake.lock:
                    n_peeks = [c for c in thread_reads(n_aid, n_fan, t_inject, t_click)
                               if PEEK_ID in (parse_qs(c.get("query") or "").get("id") or [])]
                bench["notified"] = {
                    "account_id": n_aid, "fan": n_fan, "warm_read": warm is not None,
                    "warm_start_ms": warm and round((warm["start"] - t_inject) * 1000),
                    "warm_end_ms": warm and warm["end"] and round((warm["end"] - t_inject) * 1000),
                    "click_ms": round((t_click - t_inject) * 1000), "of_peeks": len(n_peeks)}

                meter.mark()
                t0 = time.time()
                p2 = await _page2(page, page1, {f"u{sink['fan']}", notified["username"]}, timeout_ms)
                await meter.settled(page, "body", timeout_ms=timeout_ms)
                with fake.lock:
                    p2["of_calls"] = of_calls(fake.calls[since:], t0, time.time())
                await _sc._shot(page, str(shots / "page-2-settled.png"))
                flows["page-2"] = p2

                with fake.lock:
                    fresh = [f for f in notify_pool if f["id"] != n_fan and not thread_reads(f["account_id"], f["id"])][:2]
                nu: dict = {"fans": [f["id"] for f in fresh]}
                try:
                    for i, f in enumerate(fresh, 1):
                        fr = fan_dm.frame(fan_dm.INJECT_ID_BASE + i, f, f"slop bench next {ctx.seed}")
                        with fake.lock:
                            fake.messages.setdefault(f["account_id"], {}).setdefault(f["id"], []).insert(
                                0, fr["api2_chat_message"])
                            fake.head_chat(f["account_id"], f["id"], fr["api2_chat_message"])
                            fake.chats[f["account_id"]][0]["unreadMessagesCount"] = 1
                        (await fan_dm.inject(ctx.owner, f["account_id"], fr)).raise_for_status()
                    await asyncio.sleep(NOTIFY_WAIT_S)
                    box = page.get_by_placeholder('Press "/" + keyword to quickly search scripts', exact=True)
                    for name, i, alt in (("next-alt", 1, True), ("next-click", 0, False)):
                        f = fresh[i]
                        await box.click()
                        await page.keyboard.type(f"slop bench reply {name}")
                        if not alt:
                            await page.keyboard.press("Enter")
                            await page.wait_for_timeout(300)
                        f_row = rows.filter(has=page.get_by_text(f"@{f['username']}", exact=True)).first

                        async def go(alt=alt, f=f, f_row=f_row) -> None:
                            clicks.setdefault((f["account_id"], f["id"]), time.time())
                            await (page.keyboard.press("Alt+Enter") if alt else f_row.click())
                        await timed(name, go, f'[data-msg-id="{fan_dm.INJECT_ID_BASE + i + 1}"]')
                        nu[name] = flows[name]["key_ms"]
                except Exception as e:  # noqa: BLE001
                    nu["error"] = repr(e)[:300]
                bench["next_unread"] = nu
                ctx.note(f"next unread after a send (ms): Alt+Enter {nu.get('next-alt')} / click {nu.get('next-click')}"
                         + (f" error {nu['error']}" if "error" in nu else ""))
                if len(deep) >= DEEP_RANK - 3:
                    d = deep[DEEP_RANK - 4]
                    dk: dict = {"account_id": d["account_id"], "fan": d["fan"], "rank": DEEP_RANK}
                    try:
                        d_row = rows.filter(has=page.get_by_text(f"@{d['username']}", exact=True)).first
                        await d_row.wait_for(timeout=timeout_ms)
                        await page.mouse.move(0, 0)
                        await meter.settled(page, "body", timeout_ms=timeout_ms)
                        probe["before_click"] = await page.evaluate(CACHE_JS, [d["account_id"], d["fan"]])
                        probe["server_inbox"] = await page.evaluate(INBOX_JS, d["fan"])
                        d_reqs: list = []
                        page.on("request", lambda req: str(d["fan"]) in req.url and d_reqs.append(
                            (round(time.time() * 1000), req.url.split("://", 1)[-1].split("/", 1)[-1][:160])))
                        d_tasks: list[asyncio.Task] = []

                        async def click_deep() -> None:
                            t_d = time.time()
                            clicks.setdefault((d["account_id"], d["fan"]), t_d)
                            d_tasks.extend(asyncio.create_task(_visible_ms(page, sel, t_d, timeout_ms)) for sel in (
                                _paint_sel(d["newest"]),
                                f'[data-msg-id="{d["second"]}"]' if d["second"] is not None else "body",
                                f'[data-msg-id="{d["newest"]}"]'))
                            await d_row.click()
                            await page.wait_for_timeout(50)
                            probe["after_click"] = await page.evaluate(CACHE_JS, [d["account_id"], d["fan"]])
                        r = await timed("deep", click_deep, f'[data-msg-id="{d["newest"]}"]')
                        t_d = clicks[(d["account_id"], d["fan"])]
                        dk |= {"bubble_ms": r.get("key_ms"), "first_paint_ms": await d_tasks[0],
                               "thread_ms": await d_tasks[1], "real_ms": await d_tasks[2],
                               "ready_ms": r.get("settled_ms"),
                               "reqs": [(ts - round(t_d * 1000), u) for ts, u in d_reqs],
                               "of_calls": r.get("of_calls"),
                               "warm_read": any(x["start"] < t_d and x["account"] == str(d["account_id"])
                                                and x["path"].endswith(f"/chats/{d['fan']}/messages") for x in bg)}
                    except Exception as e:  # noqa: BLE001
                        dk["error"] = repr(e)[:300]
                    bench["deep"] = dk | {"probe": probe}
                    ctx.note(f"deep unread (rank {DEEP_RANK}) cold open (ms): real bubble {dk.get('bubble_ms')} / "
                             f"thread {dk.get('thread_ms')} / ready {dk.get('ready_ms')} / first paint "
                             f"{dk.get('first_paint_ms')} / warmed {dk.get('warm_read')}"
                             + (f" error {dk['error']}" if "error" in dk else ""))
                deep_fans = {(x["account_id"], x["fan"]) for x in deep}
                listed = set((await page.evaluate(ROWS_JS, ""))["handles"])
                with fake.lock:
                    p_targets = [(c2["id"], c["withUser"]["id"]) for c2 in cs[1:] for c in chats[c2["id"]][1:]
                                 if f"u{c['withUser']['id']}" in listed
                                 and (c2["id"], c["withUser"]["id"]) not in deep_fans
                                 and not thread_reads(c2["id"], c["withUser"]["id"])]
                presses = []
                for p_aid, p_fan in p_targets:
                    if len(presses) == PRESSES:
                        break
                    await page.mouse.move(0, 0)
                    await meter.settled(page, "body", timeout_ms=timeout_ms)
                    await asyncio.sleep(THREAD_WINDOW_S)
                    p_newest = msgs[p_aid][p_fan][0]["id"]
                    p_real = f'[data-msg-id="{p_newest}"]'
                    p_row = rows.filter(has=page.get_by_text(f"@u{p_fan}", exact=True)).first
                    rec: dict = {"account_id": p_aid, "fan": p_fan, "hold_ms": PRESS_HOLD_MS, "open_ms": None,
                                 "first_paint_ms": None}
                    try:
                        pt = await _press_point(page, p_row)
                    except PlaywrightTimeout:
                        pt = None
                    with fake.lock:
                        if not pt or thread_reads(p_aid, p_fan):
                            continue
                    await page.mouse.move(*pt)
                    t_down = time.time()
                    clicks.setdefault((p_aid, p_fan), t_down)
                    p_open = asyncio.create_task(_visible_ms(page, p_real, t_down, PRESS_WAIT_MS))
                    p_first = asyncio.create_task(_visible_ms(page, _paint_sel(p_newest), t_down, PRESS_WAIT_MS))
                    await asyncio.sleep(0)
                    await page.mouse.down()
                    await page.wait_for_timeout(PRESS_HOLD_MS)
                    await page.mouse.up()
                    rec |= {"open_ms": await p_open, "first_paint_ms": await p_first,
                            "warm_read": any(x["start"] < t_down and x["account"] == str(p_aid)
                                             and x["path"].endswith(f"/chats/{p_fan}/messages") for x in bg)}
                    presses.append(rec)
                    await _sc._shot(page, str(shots / f"press-{len(presses)}-settled.png"))
                bench["press"] = presses
                await bctx.close()
            finally:
                await browser.close()
    except TimeoutError:
        if not budget.expired():
            raise
        ctx.check(C_BUDGET, False, budget_s=budget_s, flows_done=sorted(flows))
        return
    finally:
        edge.close()
    ctx.check(C_BUDGET, True, budget_s=budget_s, elapsed_s=round(time.monotonic() - t_run))

    with fake.lock:
        calls = [dict(c) for c in fake.calls[since:]]
    cold = {"inbox_paint_ms": flows["inbox"]["key_ms"], "chat_paint_ms": opens[0]["key_ms"] if opens else None}
    by_kind = {k: [o["key_ms"] for o in opens if o["kind"] == k] for k in ("unread", "read", "other")}
    first_by_kind = {k: [o["first_paint_ms"] for o in opens if o["kind"] == k] for k in ("unread", "read", "other")}
    thread_by_kind = {k: [o.get("thread_ms") for o in opens if o["kind"] == k] for k in ("unread", "read", "other")}
    bench |= {"cold": cold, "flows": flows, "chat_open_ms": by_kind, "chat_first_paint_ms": first_by_kind,
              "chat_thread_ms": thread_by_kind,
              "vault_paint_ms": flows.get("vault", {}).get("key_ms"), "page2_wait_ms": flows["page-2"]["wait_ms"],
              "notified_open_ms": flows.get("notified", {}).get("key_ms"),
              "press_open_ms": [p["open_ms"] for p in bench.get("press", [])],
              "press_first_paint_ms": [p["first_paint_ms"] for p in bench.get("press", [])],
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
    ok_ms, sd = send_verdict([s["ms"] for s in burst if sent_ok(s)],
                             [s["ms"] for s in off if sent_ok(s) and not s["overlap"]],
                             sum(s["overlap"] for s in off))
    queued = queued_sends([s["queue_ms"] for s in burst],
                          [s["queue_ms"] for s in off if s["queue_ms"] is not None and not s["overlap"]],
                          slack_ms=SEND_QUEUE_SLACK_MS)
    bench["send_verdict"] = {**sd, "queued": queued}
    ctx.check(C_SEND, ok_ms and not queued and all(sent_ok(s) for s in (*on, *off)), **sd, queued=queued,
              statuses=sorted({s["status"] for s in (*on, *off)}))
    ok_cold, cd = cold_verdict(cold, _baselines(ctx.param("baseline", "")), floor_ms=COLD_FLOOR_MS)
    bench["cold_verdict"] = cd
    ctx.check(C_COLD, ok_cold, **cd)
    missing = [k for k, v in (("inbox", cold["inbox_paint_ms"]), *((f"chat-{i + 1}", o["key_ms"])
               for i, o in enumerate(opens)), ("vault", bench["vault_paint_ms"]),
               ("notified", bench["notified_open_ms"]), ("page-2", bench["page2_wait_ms"]),
               *((("deep", bench["deep"].get("bubble_ms")),) if "deep" in bench else ())) if v is None]
    need = ctx.param("sends", SENDS)
    ctx.check(C_MEASURED, len(opens) == len(targets) and not missing and len(burst) >= need, missing=missing,
              overlapped_sends=len(burst), need=need, reloads=flows["sends-on"]["reloads"])

    (ctx.out / "bench.json").write_text(json.dumps(bench, indent=1, default=str))
    ctx.metric("bench", bench)
    ctx.note("chat-inbox bench (ms): inbox paint / chat.open unread, read, other / vault paint / notified open / "
             "page-2 wait",
             f"{cold['inbox_paint_ms']} / {by_kind['unread']} {by_kind['read']} {by_kind['other']} / "
             f"{bench['vault_paint_ms']} / {bench['notified_open_ms']} / {bench['page2_wait_ms']}",
             f"chat first paint (bubble visible) unread, read, other: {first_by_kind['unread']} "
             f"{first_by_kind['read']} {first_by_kind['other']}",
             f"press (down, {PRESS_HOLD_MS} ms, up) open / first paint: {bench['press_open_ms']} / "
             f"{bench['press_first_paint_ms']}",
             f"sends warm-on vs off median: {sd.get('burst_median_ms')} vs {sd.get('quiet_median_ms')}",
             f"OF calls per flow: {json.dumps({k: v.get('of_calls') for k, v in flows.items()})}",
             f"numbers: {ctx.out / 'bench.json'}")
