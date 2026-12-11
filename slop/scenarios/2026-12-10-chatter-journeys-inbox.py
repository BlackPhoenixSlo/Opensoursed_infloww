from __future__ import annotations

import asyncio
import itertools
import json
import time
from functools import partial
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright

from slop.actors import fan_dm
from slop.lib.client import Http
from slop.lib.journey import (C_REQUIRED, READ_JS, THREAD, arm, context, login_chatter, new_page, perf_rows, report,
                              seed_creators, shot, skipped_without_ui, usable_id)
from slop.lib.journey_checks import (allowed_keys, dm_match, flips, held_reads, required_missing, row_match,
                                     stream_drop, superseded, warm_open)

UI = True
APP_MODE = "prod"
OF_WIRE = True
CHATS = 12
HOLD_MS = 2_000
J5_MS, J5_TARGET_MS = 1_200, 700
J7_MS, J7_TARGET_MS = 800, 150
J11_MS = 950
J13_SLACK_MS = 800
DROP_S = 10
BASELINES = (1, 2, 3)
OPEN_WAIT_MS = 30_000
MARK_WAIT_MS = 10_000
DM_ROW_WAIT_MS = 2_000
SETTLE_S = 1.5
ROW_WAIT_S = 25
RECONNECT_WAIT_S = 45
RED_WATCH_S = 20
LIST_PATH = "/api/of/v2/chats"
STALE_AT = "2020-01-01T00:00:00.000+00:00"
MID_BASE = 9_700_000_000_000
KINDS = ("chat.open", "chat.warm", "model.switch", "dm.row", "dm.bubble")
ALLOW = allowed_keys(json.loads((Path(__file__).resolve().parents[2] / "service" / "perf_kinds.json").read_text()))

C_J5 = f"J5 warm open (hovered, then clicked) x3: click to usable thread within {J5_MS} ms (target {J5_TARGET_MS})"
C_J5_ROW = ("J5 every warm open stored its click's chat.open row (seeded chatter, the Creator, terminal done, "
            "warm hit by hover, fgMs within max(20 %, 150 ms) of Playwright's usable) and the hover's chat.warm row")
C_J5_RED = (f"red control J5: an unhovered open with OF holding the thread {HOLD_MS} ms is stored cold and its "
            f"usable time crosses {J5_MS} ms")
C_J7 = (f"J7 inbound DM x3: frame to row, frame to bubble (open chat), frame to row/badge (closed chat), click to "
        f"usable, each within {J7_MS} ms (target {J7_TARGET_MS})")
C_J7_ROW = ("J7 every DM's dm.row / dm.bubble row is stored once (chatter, Creator, done, usable, every meta value "
            "on the registry's type) with its arrival at the frame Playwright saw and paintMs within max(20 %, "
            "150 ms) of Playwright's paint; the closed chat's unread badge appeared; the click on the DM'd chat stored "
            "its chat.open row")
C_J7_RED = ("red control J7: a replayed DM (older than the row's last message) reaches the browser but no row "
            "paints and the dm.row match fails")
C_J11 = (f"J11 model switch x3, idle and with the old Creator's list request pending: tab click to only that "
         f"Creator's rows within {J11_MS} ms")
C_J11_ROW = ("J11 every switch stored its tab click's model.switch row (chatter, Creator, done, fgMs within "
             "max(20 %, 150 ms)); the old Creator's list request was still held at the second tab click, no new row "
             "of the old Creator painted from that click on, and the superseded switch ended aborted, never done")
C_J11_RED = f"red control J11: the target Creator's requests held {HOLD_MS} ms push the idle switch past {J11_MS} ms"
C_J13 = (f"J13 browser stream dropped {DROP_S} s x3: the DM sent while down painted within reconnect + "
         f"{J13_SLACK_MS} ms")
C_J13_ROW = ("J13 every drop (only the tested chatter's stream cut): outside clock on the DM sent while down: the "
             "stream errored, stayed down until lifted, reconnected, then that DM painted; stored row on a second DM "
             "sent after the reconnect, its dm.row matched to Playwright's frame + paint (the outage DM arrives as a "
             "replay, which stores no dm.row by design)")
C_J13_RED = "red control J13: the stream kept blocked never reconnects and the drop check fails"
REQUIRED = (C_J5_ROW, C_J5_RED, C_J7_ROW, C_J7_RED, C_J11_ROW, C_J11_RED, C_J13_ROW, C_J13_RED)

INBOX_JS = r"""(() => {
  const now = () => performance.timeOrigin + performance.now();
  const S = window.__inbox = { opens: [], errors: [], frames: {}, marks: {}, clicks: {}, watches: [], lastClick: null, rowsAtClick: [] };
  const sniff = (e) => {
    if (typeof e.data !== 'string') return;
    const t = now();
    for (const [m] of e.data.matchAll(/\b97\d{11}\b/g)) if (!(m in S.frames)) S.frames[m] = t;
  };
  const Native = window.EventSource;
  if (Native) {
    const add = Native.prototype.addEventListener;
    const Tapped = function (url, init) {
      const es = new Native(url, init);
      const tapped = new Set();
      const tap = (type) => { if (!tapped.has(type)) { tapped.add(type); add.call(es, type, sniff); } };
      add.call(es, 'open', () => S.opens.push(now()));
      add.call(es, 'error', () => S.errors.push(now()));
      tap('message');
      es.addEventListener = function (type, fn, opts) { tap(type); return add.call(this, type, fn, opts); };
      return es;
    };
    Tapped.prototype = Native.prototype;
    Object.assign(Tapped, { CONNECTING: 0, OPEN: 1, CLOSED: 2 });
    window.EventSource = Tapped;
  }
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const rows = () => [...document.querySelectorAll('[data-chat-row][data-fan-row]')].filter(shown)
    .map((e) => e.getAttribute('data-fan-row'));
  document.addEventListener('pointerdown', (e) => {
    if (e.target && e.target.closest && e.target.closest('[data-chat-row], [role="tab"]')) {
      S.lastClick = now();
      S.rowsAtClick = rows();
    }
  }, true);
  let q = false;
  const check = () => {
    q = false;
    for (const w of S.watches) {
      if (w.hit || (w.needClick && !(S.lastClick != null && S.lastClick >= w.armed))) continue;
      let hit = false;
      if (w.sel) hit = !!document.querySelector(w.sel);
      else if (w.only) { const rs = rows(); hit = rs.length > 0 && rs.every((r) => r.startsWith(w.only)); }
      else if (w.forbid) {
        const cur = rows().filter((r) => r.startsWith(w.forbid));
        if (!w.allowed) w.allowed = new Set(S.rowsAtClick.filter((r) => r.startsWith(w.forbid)));
        for (const r of [...w.allowed]) if (!cur.includes(r)) w.allowed.delete(r);
        hit = cur.some((r) => !w.allowed.has(r));
      }
      if (hit) {
        w.hit = true;
        S.clicks[w.key] = S.lastClick;
        requestAnimationFrame(() => { S.marks[w.key] = now(); });
      }
    }
  };
  const schedule = () => { if (!q) { q = true; queueMicrotask(check); } };
  S.watch = (key, spec) => { S.watches.push({ key, armed: now(), ...spec }); schedule(); };
  const start = () => new MutationObserver(schedule)
    .observe(document, { subtree: true, childList: true, attributes: true });
  if (document.documentElement) start(); else document.addEventListener('DOMContentLoaded', start);
  setInterval(schedule, 100);
})();"""
NOW_JS = "() => performance.timeOrigin + performance.now()"
READ_INBOX_JS = ("() => { const S = window.__inbox; return { opens: S.opens, errors: S.errors, frames: S.frames, "
                 "marks: S.marks, clicks: S.clicks, rowsAtClick: S.rowsAtClick }; }")
WATCH_JS = "([k, s]) => window.__inbox.watch(k, s)"
_arm = partial(arm, WATCH_JS)
MARKED_JS = "(k) => k in window.__inbox.marks"
STARTS_JS = """([kind, since, aid]) => (window.__perfLog || []).filter((e) => e.kind === kind && e.phase === 'start'
  && e.ts >= since && (!aid || (e.meta || {}).accountId === aid)).map((e) => e.opId)"""
DM_OPS_JS = """([kind, at, aid]) => (window.__perfLog || []).filter((e) => e.kind === kind && e.phase === 'done'
  && e.ts >= at - 5 && e.ts <= at + 1000 && (e.meta || {}).accountId === aid).map((e) => e.opId)"""
WARM_JS = """([aid, since]) => (window.__perfLog || []).filter((e) => e.kind === 'chat.warm' && e.phase === 'start'
  && e.ts >= since && (e.meta || {}).accountId === aid && (e.meta || {}).trigger === 'hover').map((e) => e.opId)"""

_mids = itertools.count(MID_BASE + 1)


def _tab(page, nick: str):
    return page.locator(f'[role="tablist"][aria-label="Creator tabs"] [role="tab"][title="{nick}"], '
                        f'[role="tablist"][aria-label="Creator tabs"] [role="tab"][title^="{nick} — "]').first


def _row(page, aid: str, fan: int):
    return page.locator(f'[data-chat-row][data-fan-row="{aid}:{fan}"]').first


def _row_sel(aid: str, fan: int, mid: int) -> str:
    return f'[data-fan-row="{aid}:{fan}"][data-last-msg-id="{mid}"]'


def _badge_sel(row_sel: str) -> str:
    return f'{row_sel} [role="img"][aria-label^="Unread"]'


async def _marked(page, key: str, timeout_ms: int = MARK_WAIT_MS) -> bool:
    try:
        await page.wait_for_function(MARKED_JS, arg=key, timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001 — an unmarked key is a None time the checks fail on
        return False


async def _read(page) -> dict:
    return await page.evaluate(READ_INBOX_JS)


def _since(s: dict, key: str, start: float | None) -> float | None:
    t = s["marks"].get(key)
    return None if t is None or start is None else round(t - start, 1)


async def _dm_ops(page, kind: str, frame: float | None, aid: str) -> list[str]:
    if frame is None:
        return []
    try:
        await page.wait_for_function(f"(a) => ({DM_OPS_JS})(a).length > 0", arg=[kind, frame, aid],
                                     timeout=DM_ROW_WAIT_MS)
    except Exception:  # noqa: BLE001 — no op is the "ops" miss the dm check reports
        pass
    return await page.evaluate(DM_OPS_JS, [kind, frame, aid])


async def _dm(ctx, aid: str, fan: dict, mid: int, created_at: str | None = None, unread: bool = False) -> int:
    fr = fan_dm.frame(mid, fan, "slop journey dm")
    if created_at:
        fr["api2_chat_message"]["createdAt"] = created_at
    else:
        with ctx.of_wire.lock:
            ctx.of_wire.head_chat(aid, fan["id"], fr["api2_chat_message"])
            if unread:
                head = ctx.of_wire.chats[aid][0]
                head["unreadMessagesCount"] = (head.get("unreadMessagesCount") or 0) + 1
    return (await fan_dm.inject(ctx.owner, aid, fr)).status_code


async def _switch(page, aid: str, nick: str, key: str) -> dict:
    await _arm(page, key, {"only": f"{aid}:", "needClick": True})
    await _tab(page, nick).click()
    await _marked(page, key, OPEN_WAIT_MS)
    s = await _read(page)
    click = s["clicks"].get(key)
    ops = await page.evaluate(STARTS_JS, ["model.switch", click, aid]) if click is not None else []
    return {"click_ms": click, "switch_ms": _since(s, key, click), "ops": ops}


async def _boot(ctx, browser, http: Http, cs: list[dict]):
    bctx, page = await new_page(ctx, browser, http, INBOX_JS)
    await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
    await page.locator("[data-chat-row]").first.wait_for(timeout=OPEN_WAIT_MS)
    first = await _switch(page, cs[0]["id"], cs[0]["nickname"], "boot")
    await asyncio.sleep(SETTLE_S)
    return bctx, page, first


async def _until_rows(w, ops: list[str]) -> None:
    ops = [o for o in ops if o]
    t_end = time.time() + ROW_WAIT_S
    while ops and time.time() < t_end:
        ended = {r["op_id"] for r in perf_rows(w, ops, KINDS) if r["phase"] in ("done", "error")}
        if all(o in ended for o in ops):
            return
        await asyncio.sleep(0.5)


async def _until_call(fake, n: int, fan: int, timeout_s: float = 5) -> bool:
    t_end = time.time() + timeout_s
    while time.time() < t_end:
        with fake.lock:
            if any(c["route"] == THREAD and f"/chats/{fan}/" in c["path"] for c in fake.calls[n:]):
                return True
        await asyncio.sleep(0.1)
    return False


async def _dm_into(ctx, page, aid: str, fan: dict, out: dict, name: str, *, bubble: bool) -> None:
    mid = next(_mids)
    rk, bk, gk = f"r{mid}", f"b{mid}", f"g{mid}"
    rs = _row_sel(aid, fan["id"], mid)
    await _arm(page, rk, {"sel": rs})
    if bubble:
        await _arm(page, bk, {"sel": f'[data-msg-id="{mid}"]'})
    else:
        before = await page.locator(_badge_sel(f'[data-fan-row="{aid}:{fan["id"]}"]')).count()
        await _arm(page, gk, {"sel": _badge_sel(rs)})
    out[name] = {"mid": mid, "status": await _dm(ctx, aid, fan, mid, unread=not bubble)}
    await _marked(page, rk)
    await _marked(page, bk if bubble else gk)
    s = await _read(page)
    frame = s["frames"].get(str(mid))
    d = out[name]
    d["frame_ms"] = frame
    d["row_ms"] = _since(s, rk, frame)
    if not bubble:
        d["badge_before"] = before > 0
        d["badge_ms"] = _since(s, gk, frame)
    d["row_ops"] = await _dm_ops(page, "dm.row", frame, aid)
    if bubble:
        d["bubble_ms"] = _since(s, bk, frame)
        d["bubble_ops"] = await _dm_ops(page, "dm.bubble", frame, aid)
    out["ops"] += d["row_ops"] + d.get("bubble_ops", [])


async def _j5j7(ctx, pw, http: Http, cs, by_creator, k: int) -> dict:
    fake, a = ctx.of_wire, cs[0]["id"]
    x, y = by_creator[a][2 * k - 2], by_creator[a][2 * k - 1]

    async def body(browser, out):
        bctx, page, _ = await _boot(ctx, browser, http, cs)
        row = _row(page, a, x["id"])
        await row.scroll_into_view_if_needed()
        since = await page.evaluate(NOW_JS)
        with fake.lock:
            n = len(fake.calls)
        await row.hover()
        await page.wait_for_function(f"(a) => ({WARM_JS})(a).length > 0", arg=[a, since], timeout=MARK_WAIT_MS)
        out["warm_read"] = await _until_call(fake, n, x["id"])
        await asyncio.sleep(0.3)
        await shot(ctx, page, f"j5-base{k}-trigger")
        await row.click()
        await page.wait_for_function("() => 'usable' in window.__journey.marks", timeout=OPEN_WAIT_MS)
        j = await page.evaluate(READ_JS)
        marks = j["marks"]
        out["j5"] = {"click_ms": j.get("clickEpoch"), "usable_ms": round(marks["usable"] - marks["click"], 1),
                     "click_ops": j.get("clickOps") or [],
                     "warm_ops": await page.evaluate(WARM_JS, [a, since])}
        out["ops"] += out["j5"]["click_ops"] + out["j5"]["warm_ops"]
        await shot(ctx, page, f"j5-base{k}-settled")
        await asyncio.sleep(1)
        await _dm_into(ctx, page, a, x, out, "dm_open", bubble=True)
        await _row(page, a, y["id"]).scroll_into_view_if_needed()
        await _dm_into(ctx, page, a, y, out, "dm_closed", bubble=False)
        await shot(ctx, page, f"j7-base{k}-trigger")
        uk = f"u{y['id']}"
        await _arm(page, uk, {"sel": f'[data-msg-id="{usable_id(y["id"])}"]', "needClick": True})
        await _row(page, a, y["id"]).click()
        await _marked(page, uk, OPEN_WAIT_MS)
        s = await _read(page)
        click = s["clicks"].get(uk)
        ops = await page.evaluate(STARTS_JS, ["chat.open", click, None]) if click is not None else []
        out["j7_open"] = {"click_ms": click, "usable_ms": _since(s, uk, click), "click_ops": ops}
        out["ops"] += ops
        await shot(ctx, page, f"j7-base{k}-settled")
        await _until_rows(ctx.world, out["ops"])
        await bctx.close()

    return await context(ctx, pw, f"j5j7-base{k}", body)


async def _j5j7_red(ctx, pw, http: Http, cs, by_creator) -> dict:
    fake, a = ctx.of_wire, cs[0]["id"]
    r, z = by_creator[a][6], by_creator[a][7]

    async def body(browser, out):
        bctx, page, _ = await _boot(ctx, browser, http, cs)
        row = _row(page, a, r["id"])
        await row.scroll_into_view_if_needed()
        await shot(ctx, page, "j5-red-trigger")
        with fake.lock:
            n = len(fake.calls)
            fake.hold[(a, THREAD)] = [HOLD_MS / 1000] * 20
        try:
            await row.click()
            await page.wait_for_function("() => 'usable' in window.__journey.marks", timeout=OPEN_WAIT_MS)
        finally:
            with fake.lock:
                fake.hold.pop((a, THREAD), None)
                calls = list(fake.calls[n:])
        j = await page.evaluate(READ_JS)
        marks = j["marks"]
        out["j5"] = {"click_ms": j.get("clickEpoch"), "usable_ms": round(marks["usable"] - marks["click"], 1),
                     "click_ops": j.get("clickOps") or [], "warm_ops": [],
                     "held_reads": held_reads(calls, route=THREAD, usable_id=j.get("usableId"), hold_ms=HOLD_MS)}
        out["ops"] += out["j5"]["click_ops"]
        await shot(ctx, page, "j5-red-settled")
        await _row(page, a, z["id"]).scroll_into_view_if_needed()
        mid = next(_mids)
        rk = f"r{mid}"
        await _arm(page, rk, {"sel": _row_sel(a, z["id"], mid)})
        out["dm_stale"] = {"mid": mid, "status": await _dm(ctx, a, z, mid, STALE_AT)}
        await shot(ctx, page, "j7-red-trigger")
        await _marked(page, rk, 5_000)
        s = await _read(page)
        frame = s["frames"].get(str(mid))
        out["dm_stale"].update({"frame_ms": frame, "row_ms": _since(s, rk, frame),
                                "row_ops": await _dm_ops(page, "dm.row", frame, a)})
        out["ops"] += out["dm_stale"]["row_ops"]
        await shot(ctx, page, "j7-red-settled")
        await _until_rows(ctx.world, out["ops"])
        await bctx.close()

    return await context(ctx, pw, "j5j7-red", body)


def _for(request, aid: str) -> bool:
    q = parse_qs(urlsplit(request.url).query)
    return (request.headers.get("x-account-id") == aid or aid in q.get("account_id", [])
            or any(aid in v.split(",") for v in q.get("account_ids", [])))


def _not_stream(url: str) -> bool:
    return urlsplit(url).path != "/events" and "/_next/" not in url


async def _hold(page, aid: str, held: dict, list_only: bool = False):
    async def handler(route, request):
        is_list = urlsplit(request.url).path == LIST_PATH
        if _for(request, aid) and (is_list or not list_only):
            held["n"] = held.get("n", 0) + 1
            if is_list:
                held["list"] = held.get("list", 0) + 1
                held["list_until"] = time.time() + HOLD_MS / 1000
            await asyncio.sleep(HOLD_MS / 1000)
        try:
            await route.continue_()
        except Exception:  # noqa: BLE001 — the page closed while the request was held
            pass

    await page.route(_not_stream, handler)
    return handler


async def _j11(ctx, pw, http: Http, cs, label: str, red: bool) -> dict:
    (a, na), (b, nb), (c, nc) = ((x["id"], x["nickname"]) for x in cs[:3])

    async def body(browser, out):
        bctx, page, _ = await _boot(ctx, browser, http, cs)
        held: dict = {}
        if red:
            h = await _hold(page, b, held)
        await shot(ctx, page, f"j11-{label}-trigger")
        out["idle"] = await _switch(page, b, nb, "onlyB")
        out["ops"] += out["idle"]["ops"]
        if red:
            await page.unroute(_not_stream, h)
            out["held"] = held.get("n", 0)
            await shot(ctx, page, f"j11-{label}-settled")
            await _until_rows(ctx.world, out["ops"])
            await bctx.close()
            return
        await asyncio.sleep(1)
        h = await _hold(page, c, held, list_only=True)
        since_c = await page.evaluate(NOW_JS)
        await _tab(page, nc).click()
        t_end = time.time() + MARK_WAIT_MS / 1000
        while not held.get("list") and time.time() < t_end:
            await asyncio.sleep(0.02)
        await _arm(page, "onlyA", {"only": f"{a}:", "needClick": True})
        await _arm(page, "staleC", {"forbid": f"{c}:", "needClick": True})
        await _tab(page, na).click()
        list_pending = bool(held.get("list")) and time.time() < held.get("list_until", 0)
        await _marked(page, "onlyA", OPEN_WAIT_MS)
        await asyncio.sleep(HOLD_MS / 1000 + 1)
        s = await _read(page)
        click_a = s["clicks"].get("onlyA")
        out["pending"] = {
            "click_ms": click_a, "switch_ms": _since(s, "onlyA", click_a), "old_rows_after": "staleC" in s["marks"],
            "list_pending_at_click": list_pending,
            "old_rows_at_click": sum(1 for r in s["rowsAtClick"] if r.startswith(f"{c}:")),
            "old_ops": await page.evaluate(STARTS_JS, ["model.switch", since_c, c]),
            "ops": await page.evaluate(STARTS_JS, ["model.switch", click_a, a]) if click_a is not None else []}
        await page.unroute(_not_stream, h)
        out["held"] = held.get("n", 0)
        out["held_lists"] = held.get("list", 0)
        out["ops"] += out["pending"]["ops"] + out["pending"]["old_ops"]
        await shot(ctx, page, f"j11-{label}-settled")
        await _until_rows(ctx.world, out["ops"])
        await bctx.close()

    return await context(ctx, pw, f"j11-{label}", body)


async def _j13(ctx, pw, http: Http, cs, chatter_id, label: str, fan: dict, live: dict | None) -> dict:
    a = cs[0]["id"]

    async def body(browser, out):
        bctx, page, _ = await _boot(ctx, browser, http, cs)
        await asyncio.sleep(SETTLE_S)
        await _row(page, a, fan["id"]).scroll_into_view_if_needed()
        out["opens_before"] = len((await _read(page))["opens"])
        mid = next(_mids)
        rk = f"r{mid}"
        await _arm(page, rk, {"sel": _row_sel(a, fan["id"], mid)})

        async def abort(route):
            await route.abort()

        def stream(url: str) -> bool:
            return urlsplit(url).path == "/events"

        cut = await page.evaluate(NOW_JS)
        await page.route(stream, abort)
        out["server_cut"] = (await ctx.owner.post(f"/__slop/sse-cut?chatter={chatter_id}")).json()
        await asyncio.sleep(1.5)
        sent = await page.evaluate(NOW_JS)
        out["dm_status"] = await _dm(ctx, a, fan, mid)
        await shot(ctx, page, f"j13-{label}-trigger")
        await asyncio.sleep(max(0.0, cut + DROP_S * 1000 - await page.evaluate(NOW_JS)) / 1000)
        lift = await page.evaluate(NOW_JS)
        if live is not None:
            await page.unroute(stream, abort)
        t_end = time.time() + (RECONNECT_WAIT_S if live is not None else RED_WATCH_S)
        while time.time() < t_end:
            s = await _read(page)
            if rk in s["marks"] and any(o >= lift for o in s["opens"]):
                break
            await asyncio.sleep(0.25)
        s = await _read(page)
        out.update({"cut_ms": cut, "lift_ms": lift, "sent_ms": sent, "painted_ms": s["marks"].get(rk),
                    "opens": s["opens"], "errors": s["errors"]})
        await shot(ctx, page, f"j13-{label}-settled")
        if live is not None:
            await asyncio.sleep(1)
            await _dm_into(ctx, page, a, live, out, "dm_live", bubble=False)
            await _until_rows(ctx.world, out["ops"])
        await bctx.close()

    return await context(ctx, pw, f"j13-{label}", body)


def _evidence(v):
    if isinstance(v, dict):
        return {(f"{k}_n" if k.endswith("ops") else k): (len(x) if k.endswith("ops") else _evidence(x))
                for k, x in v.items() if k != "mid"}
    return [_evidence(x) for x in v] if isinstance(v, list) else v


def _dm_check(rows, d: dict | None, kind: str, chatter_id, aid: str) -> tuple[bool, dict]:
    if not d:
        return False, {"why": "no dm"}
    seen = d["row_ms"] if kind == "dm.row" else d.get("bubble_ms")
    ops = d["row_ops"] if kind == "dm.row" else d.get("bubble_ops", [])
    return dm_match(rows, ops=ops, kind=kind, chatter_id=chatter_id, account_id=aid, frame_ms=d.get("frame_ms"),
                    seen_ms=seen, allow=ALLOW)


def _j13_drop(r: dict) -> tuple[bool, dict]:
    if "cut_ms" not in r:
        return False, {"why": "no drop run", "error": r.get("error")}
    return stream_drop(cut_ms=r["cut_ms"], lift_ms=r["lift_ms"], opens=r["opens"], errors=r["errors"],
                       sent_ms=r["sent_ms"], painted_ms=r["painted_ms"], slack_ms=J13_SLACK_MS)


async def run(ctx) -> None:
    w = ctx.world
    cs, by_creator = await seed_creators(ctx, 3, CHATS)
    if skipped_without_ui(ctx, REQUIRED):
        return
    aids = [c["id"] for c in cs]
    a, b, c = aids
    fa = by_creator[a]

    http, chatter_id = await login_chatter(ctx, aids, "slop-j-inbox")
    runs: dict[str, dict] = {}
    try:
        async with async_playwright() as pw:
            for k in BASELINES:
                runs[f"j5j7-base{k}"] = await _j5j7(ctx, pw, http, cs, by_creator, k)
            runs["j5j7-red"] = await _j5j7_red(ctx, pw, http, cs, by_creator)
            for k in BASELINES:
                runs[f"j11-base{k}"] = await _j11(ctx, pw, http, cs, f"base{k}", False)
            runs["j11-red"] = await _j11(ctx, pw, http, cs, "red", True)
            for k in BASELINES:
                runs[f"j13-base{k}"] = await _j13(ctx, pw, http, cs, chatter_id, f"base{k}", fa[7 + k], fa[11])
            runs["j13-red"] = await _j13(ctx, pw, http, cs, chatter_id, "red", fa[11], None)
    finally:
        await http.aclose()

    rows = perf_rows(w, [op for r in runs.values() for op in r["ops"]], KINDS)
    base = [runs[f"j5j7-base{k}"] for k in BASELINES]
    red = runs["j5j7-red"]

    def j5(r):
        d = r.get("j5") or {}
        return d.get("usable_ms")

    report(ctx, "j5", C_J5, all(j5(r) is not None and j5(r) <= J5_MS for r in base),
            usable_ms=[j5(r) for r in base], target_ms=J5_TARGET_MS, limit_ms=J5_MS)
    j5_rows = {r["label"]: warm_open(rows, click_ops=r.get("j5", {}).get("click_ops", []),
                                     warm_ops=r.get("j5", {}).get("warm_ops", []), chatter_id=chatter_id,
                                     account_id=a, seen_ms=j5(r), click_ms=r.get("j5", {}).get("click_ms"),
                                     allow=ALLOW) for r in base}
    ctx.check(C_J5_ROW, all(m[0] for m in j5_rows.values()), opens={k: m[1] for k, m in j5_rows.items()},
              errors=[r.get("error") for r in base if r.get("error")])
    red_row = warm_open(rows, click_ops=red.get("j5", {}).get("click_ops", []), warm_ops=[], chatter_id=chatter_id,
                        account_id=a, seen_ms=j5(red), click_ms=red.get("j5", {}).get("click_ms"), allow=ALLOW)
    ok, detail = flips([j5(r) for r in base], j5(red), J5_MS, red.get("j5", {}).get("held_reads"))
    ctx.check(C_J5_RED, ok and red_row[1].get("why") == "cold", **detail, row_check=red_row[1],
              error=red.get("error"))

    def j7_times(r):
        return [(r.get("dm_open") or {}).get("row_ms"), (r.get("dm_open") or {}).get("bubble_ms"),
                (r.get("dm_closed") or {}).get("row_ms"), (r.get("dm_closed") or {}).get("badge_ms"),
                (r.get("j7_open") or {}).get("usable_ms")]

    report(ctx, "j7", C_J7, all(t is not None and t <= J7_MS for r in base for t in j7_times(r)),
            times_ms={r["label"]: dict(zip(("open_row", "open_bubble", "closed_row", "closed_badge", "click_usable"),
                                           j7_times(r))) for r in base}, target_ms=J7_TARGET_MS, limit_ms=J7_MS)
    j7_rows = {}
    for r in base:
        jo, dc = r.get("j7_open") or {}, r.get("dm_closed") or {}
        j7_rows[r["label"]] = {
            "open_row": _dm_check(rows, r.get("dm_open"), "dm.row", chatter_id, a),
            "open_bubble": _dm_check(rows, r.get("dm_open"), "dm.bubble", chatter_id, a),
            "closed_row": _dm_check(rows, dc, "dm.row", chatter_id, a),
            "closed_badge": (dc.get("badge_before") is False and dc.get("badge_ms") is not None,
                             {"badge_before": dc.get("badge_before"), "badge_ms": dc.get("badge_ms")}),
            "click": row_match(rows, click_ops=jo.get("click_ops", []), chatter_id=chatter_id, account_id=a,
                               seen_ms=jo.get("usable_ms"), click_ms=jo.get("click_ms"), allow=ALLOW)}
    ctx.check(C_J7_ROW, all(m[0] for v in j7_rows.values() for m in v.values()),
              dms={k: {n: m[1] for n, m in v.items()} for k, v in j7_rows.items()})
    stale = _dm_check(rows, red.get("dm_stale"), "dm.row", chatter_id, a)
    ctx.check(C_J7_RED, not stale[0] and stale[1].get("why") == "not painted", row_check=stale[1],
              frame_seen=(red.get("dm_stale") or {}).get("frame_ms") is not None, error=red.get("error"))

    base11 = [runs[f"j11-base{k}"] for k in BASELINES]
    red11 = runs["j11-red"]

    def sw(r, part):
        return (r.get(part) or {}).get("switch_ms")

    report(ctx, "j11", C_J11, all(sw(r, p) is not None and sw(r, p) <= J11_MS for r in base11
                                   for p in ("idle", "pending")),
            switch_ms={r["label"]: {p: sw(r, p) for p in ("idle", "pending")} for r in base11}, limit_ms=J11_MS)
    j11_rows = {}
    for r in base11:
        idle, pend = r.get("idle") or {}, r.get("pending") or {}
        old = pend.get("old_ops") or []
        j11_rows[r["label"]] = {
            "idle": row_match(rows, click_ops=idle.get("ops", []), chatter_id=chatter_id, account_id=b,
                              seen_ms=idle.get("switch_ms"), click_ms=idle.get("click_ms"), kind="model.switch",
                              allow=ALLOW),
            "pending": row_match(rows, click_ops=pend.get("ops", []), chatter_id=chatter_id, account_id=a,
                                 seen_ms=pend.get("switch_ms"), click_ms=pend.get("click_ms"), kind="model.switch",
                                 allow=ALLOW),
            "superseded": (superseded(rows, op=old[0], chatter_id=chatter_id, account_id=c, allow=ALLOW)
                           if len(old) == 1 else (False, {"why": "old ops", "old_ops": len(old)})),
            "race": (pend.get("list_pending_at_click") is True and pend.get("old_rows_after") is False,
                     {"list_pending_at_click": pend.get("list_pending_at_click"),
                      "old_rows_after": pend.get("old_rows_after"), "old_rows_at_click": pend.get("old_rows_at_click"),
                      "held_lists": r.get("held_lists")})}
    ctx.check(C_J11_ROW, all(m[0] for v in j11_rows.values() for m in v.values()),
              switches={k: {n: m[1] for n, m in v.items()} for k, v in j11_rows.items()},
              errors=[r.get("error") for r in base11 if r.get("error")])
    ok, detail = flips([sw(r, "idle") for r in base11], sw(red11, "idle"), J11_MS, red11.get("held"))
    ctx.check(C_J11_RED, ok, **detail, error=red11.get("error"))

    base13 = [runs[f"j13-base{k}"] for k in BASELINES]
    drops = {r["label"]: _j13_drop(r) for r in base13}
    report(ctx, "j13", C_J13, all(d[0] and d[1].get("budget_ok") for d in drops.values()),
            drops={k: d[1] for k, d in drops.items()}, slack_ms=J13_SLACK_MS)
    live = {r["label"]: _dm_check(rows, r.get("dm_live"), "dm.row", chatter_id, a) for r in base13}
    cuts = [r.get("server_cut") for r in base13]
    ctx.check(C_J13_ROW, all(d[0] for d in drops.values()) and all(m[0] for m in live.values())
              and all((x or {}).get("cut") == 1 for x in cuts),
              outage_dm={k: d[1] for k, d in drops.items()}, live_dm={k: m[1] for k, m in live.items()},
              server_cut=cuts, errors=[r.get("error") for r in base13 if r.get("error")])
    red13 = _j13_drop(runs["j13-red"])
    ctx.check(C_J13_RED, not red13[0] and red13[1].get("why") == "no reconnect", drop=red13[1],
              error=runs["j13-red"].get("error"))

    clean = _evidence(runs)
    (ctx.out / "inbox-journeys.json").write_text(json.dumps(clean, indent=1, default=str))
    ctx.metric("inbox_journeys", clean)
    missing = required_missing(ctx.report.checks, REQUIRED)
    ctx.check(C_REQUIRED, not missing, missing=missing)
