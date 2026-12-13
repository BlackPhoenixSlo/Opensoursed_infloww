from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from datetime import timedelta
from functools import partial
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from playwright.async_api import async_playwright

from slop.lib.client import Http
from slop.lib.journey import (C_REQUIRED, READ_JS, THREAD, arm, context, login_chatter, new_page, perf_rows, report,
                              seed_world, shot, skipped_without_ui, usable_id)
from slop.lib.journey_checks import (SEND_ROUTE, allowed_keys, flips, lost_ack_once, median_diff, one_post,
                                     open_settled, required_missing, send_match, span_match)
from slop.seed import ts

UI = True
APP_MODE = "prod"
OF_WIRE = True
CHATS = 25
N = 5
KIND_N = 4
CPU = 4
PICK = 9400
PRICE = "10"
SCRIPT = "slopj10"
STEPS = ("slop j10 step one", "slop j10 step two")
HASH_KIND = "thumb/md5+dhash8+ahash8"
INPUT = 'Press "/" + keyword to quickly search scripts'
ECHO_MS, SEND_MS, VAULT_MS, SCRIPTS_MS, J14_MS = 200, 950, 1_900, 500, 1_200
OVERHEAD_MS = 16
HOLD_S = 2.0
SCRIPTS_DELAY_S = 5.0
J14_WINDOW_S = 8
J14_RED_HOLD_S = 12
DRAIN_S = 45
WAIT_MS = 30_000
MARK_WAIT_MS = 10_000
SEND_WAIT_MS = 20_000
SETTLE_S = 1.5
ROW_WAIT_S = 25
SPANS = ("vault.open", "scripts.open", "scripts.step")
KINDS = ("chat.open", "chat.send", *SPANS)
RETRY = re.compile("retry")
CARDS = 'ul[aria-label="Script cards"] button'
ERR = '[data-mp-pane="thread"] [data-thread-error]'
ERR_429 = '[data-mp-pane="thread"] [data-thread-error="rate-limited"]'
LOADING = ('[role="status"][aria-label="Loading messages"], [role="status"][aria-label="Loading chat"], '
           '[data-mp-pane="thread"] button[aria-label="Refresh"] .animate-spin')
NO_INGEST_JS = "window.__perfLogNoIngest = true;"
ARMS = {"on": (), "off": (NO_INGEST_JS, "window.__perfObserversOff = true;"), "ni": (NO_INGEST_JS,)}
KIND_ARMS = {"onr": (), **{f"x{k[:2]}": (f"window.__perfObserversOff = {json.dumps([k])};",)
                           for k in ("input", "frame", "scroll")}}
METRICS = {"j5_usable": ("j5", "usable_ms"), "j8_echo": ("j8", "echo_ms"), "j8_confirmed": ("j8", "confirmed_ms")}
ALLOW = allowed_keys(json.loads((Path(__file__).resolve().parents[2] / "service" / "perf_kinds.json").read_text()))

C_J8 = (f"J8 type + send x{N} (CPU x4): last key → echo frame, Send click → a new pending bubble → confirmed, "
        "exactly one OF POST; its chat.send row (chatter, Creator, requested at/after the click, done confirmed, totalMs "
        "within max(20 %, 150 ms) of Playwright's confirmed)")
C_J8_RED = f"red control J8: OF holding the send POST {HOLD_S:g} s pushes confirmed past {SEND_MS} ms"
C_J9 = (f"J9 PPV with a vault pick x{N}: Vault click → selectable tiles (vault.open painted within max(20 %, 150 ms)), "
        "pick + price + Send click → a new pending bubble → confirmed, one OF POST carrying the pick and price; "
        "chat.send row hasMedia, confirmed, totalMs matches")
C_J9_RED = f"red control J9: OF holding the send POST {HOLD_S:g} s pushes the PPV confirmed past {SEND_MS} ms"
C_J10 = (f"J10 script step x{N}: Scripts click → card list (scripts.open painted matches), step click → composer holds "
         "the step (scripts.step painted matches)")
C_J10_RED = (f"red control J10: saved replies kept out of the screen bundle and their read held {SCRIPTS_DELAY_S:g} s "
             f"push the list past {SCRIPTS_MS} ms")
C_J14 = (f"J14 OF 429 burst on the clicked fan's thread only (lifted on its first 429, before the relay's retry): "
         f"within {J14_WINDOW_S} s the thread or a named error shows, no spinner left; a 429 was served on that "
         f"thread; the click's chat.open row ended; and with OF answering 429 for the whole {J14_WINDOW_S} s the "
         f"thread or a named error shows within {J14_WINDOW_S} s and is still on screen at {J14_WINDOW_S} s (never "
         f"blank, no spinner), with a 429 served on that thread")
C_J14_RED = (f"red control J14: OF holding the clicked fan's thread {J14_RED_HOLD_S} s (click landed, the held read "
             f"recorded) leaves a spinner at {J14_WINDOW_S} s and the J14 check fails on it")
C_J15 = ("J15 send with the acknowledgement lost (FakeOF records the POST, cuts the answer mid-body): bubble shows 'not "
         "confirmed', no retry offered, chat.send done with an explicit confirmed:false matching the screen; exactly "
         "one OF POST through reload + the chat's Refresh; after Refresh at least one sent copy shows")
C_J15_RED = ("red control J15: a send whose acknowledgement arrives matches its own screen (confirmed) and FAILs the "
             "J15 not-confirmed check on \"confirmed\"")
C_J15_DUP = ("J15 ack lost by a reused keep-alive connection FakeOF closes right after reading the send POST (no answer "
             "byte): the fault ran, the bubble shows 'not confirmed' first, exactly one OF POST (libcurl never replays "
             "the send)")
C_J15_DUP_RED = ("red control J15 dup: the same send with the acknowledgement arriving (no fault) FAILs the dup check on "
                 "\"no drop\"")
C_OVERHEAD = (f"capture on vs off (window.__perfLogNoIngest + __perfObserversOff), {N} samples per arm, arms rotated "
              "on/off/ingest-only, one discarded J5+J8 warm-up per context: every sample present, J5 usable, J8 echo "
              f"and J8 confirmed |median on − median off| ≤ {OVERHEAD_MS} ms")
REQUIRED = (C_J8, C_J8_RED, C_J9, C_J9_RED, C_J10, C_J10_RED, C_J14, C_J14_RED, C_J15, C_J15_RED, C_J15_DUP,
            C_J15_DUP_RED, C_OVERHEAD)

SEND_JS = r"""(() => {
  const now = () => performance.timeOrigin + performance.now();
  const S = window.__send = { marks: {}, inputs: {}, watches: [], lastInput: null, ticking: false };
  const input = (e) => { S.lastInput = performance.timeOrigin + e.timeStamp; };
  document.addEventListener('keydown', input, true);
  document.addEventListener('pointerdown', input, true);
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const bubbles = (t) => [...document.querySelectorAll('[data-msg-id]')].filter((e) => (e.textContent || '').includes(t));
  const state = (b) => {
    const col = (b.parentElement && b.parentElement.textContent) || '';
    if (col.includes('not confirmed')) return 'unconfirmed';
    if (Number(b.getAttribute('data-msg-id')) > 0 && !/sending…|uploading…|failed|retry/.test(col) && !b.parentElement.querySelector('[data-pending]')) return 'confirmed';
    return 'pending';
  };
  const test = (w) => {
    if (w.sel) return [...document.querySelectorAll(w.sel)].some(shown);
    if (w.value != null) return [...document.querySelectorAll('textarea')]
      .some((e) => (w.exact ? e.value === w.value : e.value.includes(w.value)));
    const bs = bubbles(w.bubble).filter((e) => !w.before.has(e));
    return bs.some((b) => state(b) === w.state);
  };
  const tick = () => {
    for (const w of S.watches) {
      if (w.hit || (w.needInput && !(S.lastInput != null && S.lastInput >= w.armed))) continue;
      if (test(w)) { w.hit = true; S.inputs[w.key] = S.lastInput; S.marks[w.key] = now(); }
    }
    if (S.watches.some((w) => !w.hit)) requestAnimationFrame(tick); else S.ticking = false;
  };
  S.watch = (key, spec) => {
    S.watches.push({ key, armed: now(), before: new Set(spec.bubble != null ? bubbles(spec.bubble) : []), ...spec });
    if (!S.ticking) { S.ticking = true; requestAnimationFrame(tick); }
  };
})();"""
WATCH_JS = "([k, s]) => window.__send.watch(k, s)"
_arm = partial(arm, WATCH_JS)
MARKED_JS = "(k) => k in window.__send.marks"
READ_SEND_JS = "() => ({ marks: window.__send.marks, inputs: window.__send.inputs })"
NOW_JS = "() => performance.timeOrigin + performance.now()"
OPS_JS = """([kind, since]) => since == null ? [] : (window.__perfLog || []).filter((e) => e.kind === kind
  && e.phase === 'requested' && e.ts >= since).map((e) => e.opId)"""
WARM_JS = """([aid, since]) => (window.__perfLog || []).filter((e) => e.kind === 'chat.warm' && e.phase === 'start'
  && e.ts >= since && (e.meta || {}).accountId === aid && (e.meta || {}).trigger === 'hover').map((e) => e.opId)"""
SCREEN_JS = """([loading, err, id]) => {
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  return { spinner: [...document.querySelectorAll(loading)].some(shown),
           named_error: [...document.querySelectorAll(err)].some((e) => shown(e) && (e.textContent || '').trim() !== ''),
           thread: !!document.querySelector(`[data-msg-id="${id}"]`) };
}"""
AFTER_JS = """(t) => [...document.querySelectorAll('[data-msg-id]')].filter((e) => (e.textContent || '').includes(t))
  .map((e) => ({ id: Number(e.getAttribute('data-msg-id')),
                 unconfirmed: ((e.parentElement && e.parentElement.textContent) || '').includes('not confirmed') }))"""


def _bits(i: int, k: int) -> str:
    return f"{(k * (i + 1)) & 0xFFFFFFFFFFFFFFFF:016x}"


def _seed_picks(w, aid: str, n: int) -> None:
    con = w.sql()
    with con:
        con.executemany("INSERT OR REPLACE INTO vault_items (account_id, media_id, kind, tags, send_count,"
                        " created_at, content_hash, content_hash_kind, updated_at)"
                        " VALUES (?, ?, 'photo', '[]', 0, ?, ?, ?, ?)",
                        [(aid, PICK + i, ts(w.now - timedelta(days=3)),
                          f"{f'{i:x}' * 32}:{_bits(i, 0x9E3779B97F4A7C15)}:{_bits(i, 0xC2B2AE3D27D4EB4F)}", HASH_KIND,
                          ts(w.now)) for i in range(n)])
        started = w.now - timedelta(hours=2)
        con.execute("INSERT INTO vault_cache_runs(account_id, status, phase, total_seen, upserted, pages_done,"
                    " started_at, finished_at) VALUES (?,?,?,?,?,?,?,?)",
                    (aid, "done", "done", n, n, 1, ts(started), ts(started + timedelta(minutes=2))))
    con.close()


def _seed_script(w, aid: str) -> None:
    con = w.sql()
    with con:
        con.executemany("INSERT INTO saved_replies(account_id, title, text, price_cents, locked_text, media_json,"
                        " tagged_users_json, previews_json, script_id, script_step, created_at, updated_at)"
                        " VALUES (?,?,?,0,0,'[]','[]','[]',?,?,?,?)",
                        [(aid, str(k), text, SCRIPT, k, ts(w.now), ts(w.now)) for k, text in enumerate(STEPS, 1)])
    con.close()


def _rows(w, ops: list[str]) -> list[dict]:
    try:
        return perf_rows(w, ops, KINDS)
    except sqlite3.OperationalError:
        return []


def _ended(r: dict) -> bool:
    return r["phase"] == "error" or r["phase"] == ("painted" if r["kind"] in SPANS else "done")


async def _until_rows(w, ops: list[str]) -> None:
    ops = [o for o in ops if o]
    t_end = time.time() + ROW_WAIT_S
    while ops and time.time() < t_end:
        if set(ops) <= {r["op_id"] for r in _rows(w, ops) if _ended(r)}:
            return
        await asyncio.sleep(0.5)


async def _marked(page, key: str, timeout_ms: int = MARK_WAIT_MS) -> bool:
    try:
        await page.wait_for_function(MARKED_JS, arg=key, timeout=timeout_ms)
        return True
    except Exception:  # noqa: BLE001 — an unmarked key is a None time the checks fail on
        return False


async def _timed(page, key: str) -> tuple[float | None, float | None]:
    s = await page.evaluate(READ_SEND_JS)
    at, mark = s["inputs"].get(key), s["marks"].get(key)
    return at, (None if at is None or mark is None else round(mark - at, 1))


async def _ops(page, kind: str, since: float | None) -> list[str]:
    return await page.evaluate(OPS_JS, [kind, since])


def _calls(fake, n0: int) -> list[dict]:
    with fake.lock:
        return list(fake.calls[n0:])


def _held_posts(calls: list[dict], hold_s: float) -> int:
    return sum(1 for c in calls if c["route"] == SEND_ROUTE and c["t0"] is not None and c["t"] - c["t0"] >= hold_s)


async def _j5(ctx, page, aid: str, fan: int, out: dict) -> None:
    await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
    row = page.locator(f'[data-chat-row][data-fan-row="{aid}:{fan}"]').first
    await row.wait_for(timeout=WAIT_MS)
    await asyncio.sleep(SETTLE_S)
    await row.scroll_into_view_if_needed()
    since = await page.evaluate(NOW_JS)
    await row.hover()
    try:
        await page.wait_for_function(f"(a) => ({WARM_JS})(a).length > 0", arg=[aid, since], timeout=MARK_WAIT_MS)
    except Exception:  # noqa: BLE001 — an unwarmed open is still timed; warm_ops records it
        pass
    await asyncio.sleep(0.3)
    await row.click()
    await page.wait_for_function("() => 'usable' in window.__journey.marks", timeout=WAIT_MS)
    j = await page.evaluate(READ_JS)
    out["j5"] = {"usable_ms": round(j["marks"]["usable"] - j["marks"]["click"], 1),
                 "warm_ops": len(await page.evaluate(WARM_JS, [aid, since]))}


async def _send(ctx, page, aid: str, fan: int, key: str, text: str | None) -> dict:
    fake = ctx.of_wire
    with fake.lock:
        n0, s0 = len(fake.calls), len(fake.sends.get(aid, []))
    await _arm(page, f"{key}-bubble", {"bubble": text, "state": "pending", "needInput": True})
    await _arm(page, f"{key}-sent", {"bubble": text, "state": "confirmed", "needInput": True})
    await page.get_by_role("button", name="Send", exact=True).click(timeout=10_000)
    await _marked(page, f"{key}-sent", SEND_WAIT_MS)
    await asyncio.sleep(1)
    at, confirmed = await _timed(page, f"{key}-sent")
    bat, bubble = await _timed(page, f"{key}-bubble")
    with fake.lock:
        sent = [m for m in fake.sends.get(aid, [])[s0:] if m["fan_id"] == fan]
    calls = _calls(fake, n0)
    return {"click_ms": at if at is not None else bat, "bubble_ms": bubble, "confirmed_ms": confirmed,
            "ops": await _ops(page, "chat.send", at if at is not None else bat),
            "post": one_post(calls, fan=fan, account=aid), "held_posts": _held_posts(calls, HOLD_S),
            "body": (sent[0].get("body") or {}) if len(sent) == 1 else None}


async def _j8(ctx, page, cdp, aid: str, fan: int, text: str) -> dict:
    box = page.get_by_placeholder(INPUT, exact=True)
    await box.wait_for(timeout=WAIT_MS)
    await box.fill("")
    await box.click()
    await cdp.send("Emulation.setCPUThrottlingRate", {"rate": CPU})
    try:
        await box.press_sequentially(text[:-1], delay=20)
        await _arm(page, "j8-echo", {"value": text, "exact": True, "needInput": True})
        await page.keyboard.press(text[-1])
        await _marked(page, "j8-echo")
        _, echo = await _timed(page, "j8-echo")
        d = await _send(ctx, page, aid, fan, "j8", text)
    finally:
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
    d.pop("body")
    return {"echo_ms": echo, **d}


async def _j9(ctx, page, aid: str, fan: int, pick: int, text: str) -> dict:
    box = page.get_by_placeholder(INPUT, exact=True)
    await box.wait_for(timeout=WAIT_MS)
    vault = page.get_by_role("button", name="Vault", exact=True)
    await _arm(page, "j9-tiles", {"sel": "[data-tile-id]", "needInput": True})
    await vault.click(timeout=10_000)
    if not await _marked(page, "j9-tiles"):
        await vault.click(timeout=10_000)
        await _marked(page, "j9-tiles")
    vat, tiles = await _timed(page, "j9-tiles")
    await page.locator(f"[data-tile-id='{pick}']").first.click(timeout=WAIT_MS)
    await page.get_by_role("button", name=re.compile(r"^Attach")).last.click(timeout=10_000)
    await page.get_by_role("textbox", name="PPV price").first.fill(PRICE)
    await box.fill(text)
    d = await _send(ctx, page, aid, fan, "j9", text)
    body = d.pop("body") or {}
    return {"vault_click_ms": vat, "tiles_ms": tiles, "vault_ops": await _ops(page, "vault.open", vat),
            "carried": body.get("mediaFiles") == [pick] and body.get("price") == int(PRICE), **d}


async def _j10(page) -> dict:
    box = page.get_by_placeholder(INPUT, exact=True)
    await box.wait_for(timeout=WAIT_MS)
    await _arm(page, "j10-list", {"sel": CARDS, "needInput": True})
    await page.locator('button[title="Insert saved template"]').first.click(timeout=10_000)
    await _marked(page, "j10-list")
    lat, listed = await _timed(page, "j10-list")
    card = page.locator(CARDS, has_text=STEPS[0]).first
    await _arm(page, "j10-step", {"value": STEPS[0], "exact": True, "needInput": True})
    await card.click(timeout=10_000)
    await _marked(page, "j10-step")
    sat, step = await _timed(page, "j10-step")
    try:
        await page.wait_for_function(f"(a) => ({OPS_JS})(a).length > 0", arg=["scripts.step", sat],
                                     timeout=MARK_WAIT_MS)
    except Exception:  # noqa: BLE001 — no step op: step_ops stays empty and the J10 check fails
        pass
    return {"list_click_ms": lat, "list_ms": listed, "open_ops": await _ops(page, "scripts.open", lat),
            "step_click_ms": sat, "step_ms": step, "step_ops": await _ops(page, "scripts.step", sat)}


def _collect(out: dict, part: str, d: dict) -> None:
    out[part] = d
    out["ops"] += [o for k in ("ops", "vault_ops", "open_ops", "step_ops") for o in d.get(k, [])]


async def _base(ctx, pw, http: Http, aid: str, fan: int, warm: int, label: str, init: tuple[str, ...],
                full: bool, pick: int) -> dict:
    async def body(browser, out):
        bctx, page = await new_page(ctx, browser, http, SEND_JS, *init)
        cdp = await bctx.new_cdp_session(page)
        out["at"] = "warm"
        w: dict = {}
        await _j5(ctx, page, aid, warm, w)
        w8 = await _j8(ctx, page, cdp, aid, warm, f"slop j8 {label} warm x")
        out["warm"] = {"j5_usable_ms": w["j5"]["usable_ms"], "j8_echo_ms": w8["echo_ms"],
                       "j8_confirmed_ms": w8["confirmed_ms"]}
        out["at"] = "j5"
        await _j5(ctx, page, aid, fan, out)
        await shot(ctx, page, f"{label}-j5-settled")
        out["at"] = "j8"
        _collect(out, "j8", await _j8(ctx, page, cdp, aid, fan, f"slop j8 {label} x"))
        await shot(ctx, page, f"{label}-j8-settled")
        if full:
            out["at"] = "j9"
            _collect(out, "j9", await _j9(ctx, page, aid, fan, pick, f"slop j9 {label}"))
            await shot(ctx, page, f"{label}-j9-settled")
            out["at"] = "j10"
            _collect(out, "j10", await _j10(page))
            await shot(ctx, page, f"{label}-j10-settled")
            await _until_rows(ctx.world, out["ops"])
        out["at"] = "done"
        await bctx.close()

    return await context(ctx, pw, label, body)


async def _red(ctx, pw, http: Http, aid: str, fan: int) -> dict:
    fake, st = ctx.of_wire, {"delayed": 0}

    def scripts_read(url: str) -> bool:
        p = urlsplit(url).path
        return p.endswith("/messages/templates") or p.endswith("/admin/saved-replies")

    async def slow(route):
        st["delayed"] += 1
        await asyncio.sleep(SCRIPTS_DELAY_S)
        await route.continue_()

    async def unbundle(route):
        u = urlsplit(route.request.url)
        q = [(k, ",".join(x for x in v.split(",") if x != "savedReplies") if k == "lacks" else v)
             for k, v in parse_qsl(u.query)]
        st["unbundled"] = st.get("unbundled", 0) + 1
        await route.continue_(url=u._replace(query=urlencode(q)).geturl())

    async def body(browser, out):
        bctx, page = await new_page(ctx, browser, http, SEND_JS)
        cdp = await bctx.new_cdp_session(page)
        await bctx.route(scripts_read, slow)
        await bctx.route(lambda url: urlsplit(url).path.endswith("/admin/screens/chat"), unbundle)
        await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
        row = page.locator(f'[data-chat-row][data-fan-row="{aid}:{fan}"]').first
        await row.wait_for(timeout=WAIT_MS)
        await asyncio.sleep(SETTLE_S)
        await row.click()
        out["at"] = "j10"
        _collect(out, "j10", await _j10(page))
        out["j10"].update(delayed=st["delayed"], unbundled=st.get("unbundled", 0))
        await shot(ctx, page, "red-j10-settled")
        with fake.lock:
            fake.hold[(aid, SEND_ROUTE)] = [HOLD_S] * 4
        try:
            out["at"] = "j8"
            _collect(out, "j8", await _j8(ctx, page, cdp, aid, fan, "slop j8 red x"))
            out["at"] = "j9"
            _collect(out, "j9", await _j9(ctx, page, aid, fan, PICK, "slop j9 red"))
            await shot(ctx, page, "red-j9-settled")
        finally:
            with fake.lock:
                fake.hold.pop((aid, SEND_ROUTE), None)
        await _until_rows(ctx.world, out["ops"])
        out["at"] = "done"
        await bctx.close()

    return await context(ctx, pw, "red", body)


def _copies(bubbles: list[dict]) -> dict:
    return {"shown": len(bubbles), "sent": sum(1 for b in bubbles if b["id"] > 0 and not b["unconfirmed"]),
            "unconfirmed": sum(1 for b in bubbles if b["unconfirmed"])}


ONE_SENT = {"shown": 1, "sent": 1, "unconfirmed": 0}


async def _j15(ctx, pw, http: Http, aid: str, fan: int, label: str, drop: str | None) -> dict:
    fake, text = ctx.of_wire, f"slop j15 {label}"

    async def body(browser, out):
        bctx, page = await new_page(ctx, browser, http, SEND_JS)
        await page.goto(f"{ctx.app}/messages-pro/{aid}/{fan}", wait_until="domcontentloaded")
        box = page.get_by_placeholder(INPUT, exact=True)
        await box.wait_for(timeout=WAIT_MS)
        await page.locator(f'[data-msg-id="{usable_id(fan)}"]').first.wait_for(timeout=WAIT_MS)
        await box.fill(text)
        with fake.lock:
            n0 = len(fake.calls)
            if drop:
                fake.drop_ack[(aid, SEND_ROUTE)] = [drop]
        await shot(ctx, page, f"j15-{label}-trigger")
        try:
            await _arm(page, "nc", {"bubble": text, "state": "unconfirmed", "needInput": True})
            await _arm(page, "ok", {"bubble": text, "state": "confirmed", "needInput": True})
            await box.press("Enter")
            await page.wait_for_function("() => 'nc' in window.__send.marks || 'ok' in window.__send.marks",
                                         timeout=SEND_WAIT_MS)
            await asyncio.sleep(2)
        finally:
            with fake.lock:
                fake.drop_ack.pop((aid, SEND_ROUTE), None)
        nat, nc = await _timed(page, "nc")
        oat, ok = await _timed(page, "ok")
        at = nat if nat is not None else oat
        out.update({"click_ms": at, "unconfirmed_ms": nc, "confirmed_ms": ok,
                    "retry_shown": await page.get_by_role("button", name=RETRY).count() > 0})
        out["ops"] += await _ops(page, "chat.send", at)
        await shot(ctx, page, f"j15-{label}-settled")
        await _until_rows(ctx.world, out["ops"])
        await page.reload(wait_until="domcontentloaded")
        await box.wait_for(timeout=WAIT_MS)
        await asyncio.sleep(3)
        out["after_reload"] = _copies(await page.evaluate(AFTER_JS, text))
        await page.locator('[data-mp-pane="thread"] button[aria-label="Refresh"]').first.click(timeout=10_000)
        try:
            await page.wait_for_function(f"(t) => ({AFTER_JS})(t).some((b) => b.id > 0)", arg=text,
                                         timeout=WAIT_MS)
        except Exception:  # noqa: BLE001 — "after" stays empty and the refresh check fails
            pass
        await asyncio.sleep(1)
        out["after"] = _copies(await page.evaluate(AFTER_JS, text))
        await shot(ctx, page, f"j15-{label}-refreshed")
        out["post"] = one_post(_calls(fake, n0), fan=fan, account=aid)
        out["dropped"] = sum(1 for c in _calls(fake, n0) if c.get("dropped"))
        await bctx.close()

    return await context(ctx, pw, f"j15-{label}", body)


def _thread(aid: str, fan: int) -> tuple[str, str]:
    return aid, f"/api2/v2/chats/{fan}/messages"


def _reads(fake, key: tuple[str, str], n0: int) -> list[dict]:
    with fake.lock:
        return [c for c in fake.calls[n0:] if c["route"] == THREAD and (c["account"], c["path"]) == key]


async def _lift_on_429(fake, key: tuple[str, str], n0: int, t0: float, out: dict) -> None:
    while not any(c["status"] == 429 for c in _reads(fake, key, n0)):
        await asyncio.sleep(0.02)
    with fake.lock:
        fake.status.pop(key, None)
    out["lifted_ms"] = round((time.monotonic() - t0) * 1000, 1)


async def _drained(fake, key: tuple[str, str], n0: int) -> None:
    t_end = time.monotonic() + DRAIN_S
    while time.monotonic() < t_end and not any(c["status"] == 200 for c in _reads(fake, key, n0)):
        await asyncio.sleep(0.25)
    await asyncio.sleep(3)


async def _j14(ctx, pw, http: Http, aid: str, fan: int, label: str) -> dict:
    fake, red, key = ctx.of_wire, label == "red", _thread(aid, fan)
    err = ERR if red else ERR_429
    held = label == "sustained"

    async def body(browser, out):
        bctx, page = await new_page(ctx, browser, http, SEND_JS)
        await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
        row = page.locator(f'[data-chat-row][data-fan-row="{aid}:{fan}"]').first
        await row.wait_for(timeout=WAIT_MS)
        await asyncio.sleep(SETTLE_S)
        await row.scroll_into_view_if_needed()
        with fake.lock:
            n0 = len(fake.calls)
            if red:
                fake.hold[key] = [J14_RED_HOLD_S] * 6
            else:
                fake.status[key] = (429, 1)
        t0 = time.monotonic()
        lift = asyncio.create_task(_lift_on_429(fake, key, n0, t0, out)) if label == "burst" else None
        try:
            await _arm(page, "thread", {"sel": f'[data-msg-id="{usable_id(fan)}"]', "needInput": True})
            await _arm(page, "err", {"sel": err, "needInput": True})
            await row.click(timeout=10_000)
            out["clicked"] = True
            try:
                await page.wait_for_function("() => 'thread' in window.__send.marks || 'err' in window.__send.marks",
                                             timeout=J14_WINDOW_S * 1000)
            except Exception:  # noqa: BLE001 — nothing settled: the screen sample shows the spinner
                pass
            if held:
                await asyncio.sleep(max(0.5, J14_WINDOW_S - (time.monotonic() - t0)))
                out["screen"] = await page.evaluate(SCREEN_JS, [LOADING, err, usable_id(fan)])
        finally:
            if lift:
                lift.cancel()
            with fake.lock:
                fake.hold.pop(key, None)
                fake.status.pop(key, None)
                n_lift = len(fake.calls)
        if not held:
            await asyncio.sleep(max(0.5, J14_WINDOW_S - (time.monotonic() - t0)) if red else 0.5)
            out["screen"] = await page.evaluate(SCREEN_JS, [LOADING, err, usable_id(fan)])
        times = [t for t in (await _timed(page, "thread"))[1:] + (await _timed(page, "err"))[1:] if t is not None]
        out["settle_ms"] = min(times, default=None)
        out["thread_ms"] = (await _timed(page, "thread"))[1]
        out["err_ms"] = (await _timed(page, "err"))[1]
        j = await page.evaluate(READ_JS)
        out["click_ops"] = j.get("clickOps") or []
        out["ops"] += out["click_ops"]
        await shot(ctx, page, f"j14-{label}-settled")
        await _until_rows(ctx.world, out["ops"])
        await bctx.close()
        if red:
            await asyncio.sleep(max(0.0, J14_RED_HOLD_S - (time.monotonic() - t0)) + 1)
        elif held:
            await _drained(fake, key, n_lift)
        reads = _reads(fake, key, n0)
        out["thread_reads"] = [c["status"] for c in reads]
        out["held_reads"] = sum(1 for c in reads if c["t0"] is not None and c["t"] - c["t0"] >= J14_RED_HOLD_S)

    return await context(ctx, pw, f"j14-{label}", body)


def _get(r: dict, part: str, key: str):
    return (r.get(part) or {}).get(key)


def _send_check(rows, r: dict, part: str, cid, aid: str, **kw) -> tuple[bool, dict]:
    d = r.get(part) or {}
    post = d.get("post") or (False, {"why": "no run"})
    if not post[0]:
        return False, {"post": post[1], "error": r.get("error"), "at": r.get("at")}
    pending, confirmed = d.get("bubble_ms"), d.get("confirmed_ms")
    if pending is None or confirmed is None or pending >= confirmed:
        return False, {"why": "no pending bubble", "bubble_ms": pending, "confirmed_ms": confirmed,
                       "error": r.get("error")}
    ok, detail = send_match(rows, ops=d.get("ops", []), chatter_id=cid, account_id=aid, click_ms=d.get("click_ms"),
                            seen_ms=confirmed, allow=ALLOW, **kw)
    return ok, {**detail, "bubble_ms": pending, "error": r.get("error")}


def _span(rows, r: dict, part: str, ops: str, seen: str, click: str, kind: str, cid, aid: str) -> tuple[bool, dict]:
    d = r.get(part) or {}
    return span_match(rows, ops=d.get(ops, []), kind=kind, chatter_id=cid, account_id=aid, seen_ms=d.get(seen),
                      click_ms=d.get(click), allow=ALLOW)


_EV_STR = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,63}")
_EV_DROP = {"why", "body", "text", "id"}


def _evidence(v):
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if k in _EV_DROP or k.endswith(("_id", "_ids")):
                continue
            if isinstance(x, list) and k.endswith("ops"):
                out[f"{k}_n"] = len(x)
            else:
                out[k] = _evidence(x)
        return out
    if isinstance(v, (list, tuple)):
        return [_evidence(x) for x in v]
    if isinstance(v, str):
        return v if _EV_STR.fullmatch(v) else None
    return v


def _labels(arms, n: int) -> list[str]:
    return [lb for k in range(n) for lb in (f"{a}{k + 1}" for a in arms[k % len(arms):] + arms[:k % len(arms)])]


def _samples(runs: dict, arm: str, n: int, part: str, key: str) -> list:
    return [_get(runs.get(f"{arm}{k}") or {}, part, key) for k in range(1, n + 1)]


def _overhead(runs: dict, order: list[str]) -> dict:
    over = {}
    for name, (part, key) in METRICS.items():
        ms = {a: _samples(runs, a, N, part, key) for a in ARMS}
        d = median_diff(ms["on"], ms["off"], N)
        over[name] = {"on_ms": ms["on"], "off_ms": ms["off"], "ingest_off_ms": ms["ni"], "median_diff_ms": d,
                      "within": d is not None and abs(d) <= OVERHEAD_MS,
                      "ingest_cost_ms": median_diff(ms["on"], ms["ni"], N),
                      "observers_cost_ms": median_diff(ms["ni"], ms["off"], N),
                      "iterations": [{"label": lb, "ms": _get(runs[lb], part, key),
                                      "warm_ms": _get(runs[lb], "warm", name + "_ms")} for lb in order]}
    return over


def _kind_costs(runs: dict, missed: list[str]) -> dict:
    out = {}
    for name, (part, key) in METRICS.items():
        ms = {a: _samples(runs, a, KIND_N, part, key) for a in KIND_ARMS}
        cost = {a: median_diff(ms["onr"], ms[a], KIND_N) for a in KIND_ARMS if a != "onr"}
        top = max(cost, key=lambda a: cost[a] if cost[a] is not None else float("-inf"))
        if any(x is None for v in ms.values() for x in v):
            carrier, reason = None, "partial"
        elif cost[top] is None or cost[top] <= OVERHEAD_MS:
            carrier, reason = None, "noise"
        else:
            carrier, reason = top, "over"
        out[name] = {"ms": ms, "cost_ms": cost, "missed": name in missed, "carrier": carrier, "reason": reason}
    return out


def _kind_fans(used: list[int]) -> list[int] | None:
    need = len(KIND_ARMS) * KIND_N
    return used[:need] if len(used) >= need else None


async def run(ctx) -> None:
    w = ctx.world
    aid = await seed_world(ctx, CHATS, 0)
    _seed_script(w, aid)
    _seed_picks(w, aid, N + 1)
    if skipped_without_ui(ctx, REQUIRED):
        return
    fans = [int(c["withUser"]["id"]) for c in ctx.of_wire.chats[aid]]
    with ctx.of_wire.lock:
        ctx.of_wire.vault[aid] = {PICK + i: {"id": PICK + i, "type": "photo", "files": {}} for i in range(N + 1)}
        ctx.of_wire.messages[aid] = {f: [{"id": usable_id(f), "text": "hey", "fromUser": {"id": f}, "isFree": True,
                                          "price": 0, "media": [], "createdAt": "2026-11-05T10:00:00+00:00"}]
                                     for f in fans}
    http, cid = await login_chatter(ctx, aid, "slop-j-send")
    runs: dict[str, dict] = {}
    order = _labels(list(ARMS), N)
    warm, free = fans[0], iter(fans[1:])
    used: list[int] = []
    kinds: dict | None = None
    try:
        async with async_playwright() as pw:
            for lb in order:
                arm, k = lb.rstrip("0123456789"), int(lb.lstrip("abcdefghijklmnopqrstuvwxyz"))
                used.append(next(free))
                runs[lb] = await _base(ctx, pw, http, aid, used[-1], warm, lb, ARMS[arm], arm == "on", PICK + k)
            used.append(next(free))
            runs["red"] = await _red(ctx, pw, http, aid, used[-1])
            over = _overhead(runs, order)
            missed = [m for m, v in over.items() if not v["within"]]
            reuse = _kind_fans(used)
            if missed and reuse is None:
                kinds = {"skipped": "fans", "need": len(KIND_ARMS) * KIND_N, "have": len(used)}
            elif missed:
                kind_order = _labels(list(KIND_ARMS), KIND_N)
                for lb, fan in zip(kind_order, reuse):
                    arm = lb.rstrip("0123456789")
                    runs[lb] = await _base(ctx, pw, http, aid, fan, warm, lb, KIND_ARMS[arm], False, 0)
                kinds = {"order": kind_order, **_kind_costs(runs, missed)}
            runs["j15-base"] = await _j15(ctx, pw, http, aid, next(free), "base", "cut")
            runs["j15-red"] = await _j15(ctx, pw, http, aid, next(free), "red", None)
            runs["j15-dup"] = await _j15(ctx, pw, http, aid, next(free), "dup", "close")
            runs["j14-red"] = await _j14(ctx, pw, http, aid, next(free), "red")
            runs["j14-base"] = await _j14(ctx, pw, http, aid, next(free), "burst")
            runs["j14-sustained"] = await _j14(ctx, pw, http, aid, next(free), "sustained")
    finally:
        await http.aclose()

    rows = _rows(w, [op for r in runs.values() for op in r["ops"]])
    clean = _evidence(runs)
    (ctx.out / "send-journeys.json").write_text(json.dumps(clean, indent=1, default=str))
    ctx.metric("send_journeys", clean)
    on = [runs[f"on{k}"] for k in range(1, N + 1)]
    red = runs["red"]
    j8 = {r["label"]: _send_check(rows, r, "j8", cid, aid, confirmed=True) for r in on}
    echo = {r["label"]: _get(r, "j8", "echo_ms") for r in on}
    ctx.check(C_J8, all(m[0] for m in j8.values()) and all(e is not None for e in echo.values()),
              sends={k: m[1] for k, m in j8.items()}, echo_ms=echo)
    report(ctx, "j8", "J8 echo ≤ 200 ms, confirmed ≤ 950 ms",
            all(e is not None and e <= ECHO_MS for e in echo.values())
            and all(_get(r, "j8", "confirmed_ms") is not None and _get(r, "j8", "confirmed_ms") <= SEND_MS for r in on),
            echo_ms=echo, confirmed_ms=[_get(r, "j8", "confirmed_ms") for r in on])
    ok, detail = flips([_get(r, "j8", "confirmed_ms") for r in on], _get(red, "j8", "confirmed_ms"), SEND_MS,
                       _get(red, "j8", "held_posts"))
    ctx.check(C_J8_RED, ok, **detail, error=red.get("error"), at=red.get("at"))

    j9 = {}
    for r in on:
        send = _send_check(rows, r, "j9", cid, aid, confirmed=True, media=True)
        vault = _span(rows, r, "j9", "vault_ops", "tiles_ms", "vault_click_ms", "vault.open", cid, aid)
        carried = _get(r, "j9", "carried") is True
        j9[r["label"]] = (send[0] and vault[0] and carried, {"send": send[1], "vault": vault[1], "carried": carried})
    ctx.check(C_J9, all(m[0] for m in j9.values()), runs={k: m[1] for k, m in j9.items()})
    report(ctx, "j9", "J9 Vault → tiles ≤ 1900 ms, confirmed ≤ 950 ms",
            all((_get(r, "j9", "tiles_ms") or 1e9) <= VAULT_MS and (_get(r, "j9", "confirmed_ms") or 1e9) <= SEND_MS
                for r in on),
            tiles_ms=[_get(r, "j9", "tiles_ms") for r in on], confirmed_ms=[_get(r, "j9", "confirmed_ms") for r in on])
    ok, detail = flips([_get(r, "j9", "confirmed_ms") for r in on], _get(red, "j9", "confirmed_ms"), SEND_MS,
                       _get(red, "j9", "held_posts"))
    ctx.check(C_J9_RED, ok, **detail, error=red.get("error"), at=red.get("at"))

    j10 = {}
    for r in on:
        listed = _span(rows, r, "j10", "open_ops", "list_ms", "list_click_ms", "scripts.open", cid, aid)
        step = _span(rows, r, "j10", "step_ops", "step_ms", "step_click_ms", "scripts.step", cid, aid)
        j10[r["label"]] = (listed[0] and step[0], {"list": listed[1], "step": step[1], "error": r.get("error")})
    ctx.check(C_J10, all(m[0] for m in j10.values()), runs={k: m[1] for k, m in j10.items()})
    report(ctx, "j10", "J10 Scripts → list ≤ 500 ms, step → composer ≤ 500 ms",
            all((_get(r, "j10", "list_ms") or 1e9) <= SCRIPTS_MS and (_get(r, "j10", "step_ms") or 1e9) <= SCRIPTS_MS
                for r in on),
            list_ms=[_get(r, "j10", "list_ms") for r in on], step_ms=[_get(r, "j10", "step_ms") for r in on])
    ok, detail = flips([_get(r, "j10", "list_ms") for r in on], _get(red, "j10", "list_ms"), SCRIPTS_MS,
                       _get(red, "j10", "delayed"))
    ctx.check(C_J10_RED, ok, **detail, error=red.get("error"))

    def settled(r):
        if "screen" not in r:
            return False, {"why": "no run", "error": r.get("error")}
        ok, d = open_settled(rows, click_ops=r["click_ops"], chatter_id=cid, account_id=aid, screen=r["screen"])
        return ok, {**d, "settle_ms": r.get("settle_ms"), "thread_reads": r.get("thread_reads")}

    b14, r14, s14 = runs["j14-base"], runs["j14-red"], runs["j14-sustained"]
    j14, j14r = settled(b14), settled(r14)
    burst = 429 in (b14.get("thread_reads") or [])
    sc = s14.get("screen") or {}
    sustained = ((s14.get("settle_ms") or 1e9) <= J14_WINDOW_S * 1000 and sc.get("spinner") is False
                 and bool(sc.get("thread") or sc.get("named_error")) and 429 in (s14.get("thread_reads") or []))
    ctx.check(C_J14, j14[0] and burst and sustained, **j14[1], burst_429=burst, lifted_ms=b14.get("lifted_ms"),
              error=b14.get("error"), sustained={"ok": sustained, "thread_ms": s14.get("thread_ms"),
                                                 "err_ms": s14.get("err_ms"), "screen": sc,
                                                 "thread_reads": s14.get("thread_reads"), "error": s14.get("error")})
    red_spin = (r14.get("screen") or {}).get("spinner") is True
    ctx.check(C_J14_RED, r14.get("clicked") is True and (r14.get("held_reads") or 0) >= 1 and red_spin
              and not j14r[0] and j14r[1].get("why") == "spinner", **j14r[1], clicked=r14.get("clicked") is True,
              held_reads=r14.get("held_reads"), error=r14.get("error"))
    st = b14.get("thread_ms")
    report(ctx, "j14", "J14 thread back after a 429 burst ≤ 1200 ms", st is not None and st <= J14_MS, thread_ms=st,
            lifted_ms=b14.get("lifted_ms"))
    ss = s14.get("settle_ms")
    report(ctx, "j14_sustained", "J14 sustained 429: thread or named error first paint ≤ 1200 ms",
            ss is not None and ss <= J14_MS, settle_ms=ss, thread_ms=s14.get("thread_ms"), err_ms=s14.get("err_ms"))

    b15, r15 = runs["j15-base"], runs["j15-red"]
    after = b15.get("after") or {}
    post = b15.get("post") or (False, {"why": "no run"})
    lost = send_match(rows, ops=b15["ops"], chatter_id=cid, account_id=aid, click_ms=b15.get("click_ms"),
                      seen_ms=b15.get("unconfirmed_ms"), confirmed=False, allow=ALLOW)
    ctx.check(C_J15, lost[0] and post[0] and b15.get("retry_shown") is False and b15.get("dropped") == 1
              and (after.get("sent") or 0) >= 1, row=lost[1], post=post[1], retry_shown=b15.get("retry_shown"),
              dropped=b15.get("dropped"), after_refresh=after, error=b15.get("error"))
    report(ctx, "j15", "J15 'not confirmed' ≤ 950 ms",
            b15.get("unconfirmed_ms") is not None and b15["unconfirmed_ms"] <= SEND_MS,
            unconfirmed_ms=b15.get("unconfirmed_ms"))
    reload = b15.get("after_reload") or {}
    report(ctx, "j15_reload", "J15 page reload alone shows the lost-ack send once, sent", reload == ONE_SENT,
            after_reload=reload)
    report(ctx, "j15_refresh_dup_known_red",
            "J15 known red (ticket 24b): reload + the chat's Refresh shows the lost-ack send once, sent",
            after == ONE_SENT, after_refresh=after)
    own = send_match(rows, ops=r15["ops"], chatter_id=cid, account_id=aid, click_ms=r15.get("click_ms"),
                     seen_ms=r15.get("confirmed_ms"), confirmed=True, allow=ALLOW)
    cross = send_match(rows, ops=r15["ops"], chatter_id=cid, account_id=aid, click_ms=r15.get("click_ms"),
                       seen_ms=r15.get("confirmed_ms"), confirmed=False, allow=ALLOW)
    ctx.check(C_J15_RED, own[0] and not cross[0] and cross[1].get("why") == "confirmed", own=own[1], cross=cross[1],
              error=r15.get("error"))
    d15 = runs["j15-dup"]
    dup = lost_ack_once(d15)
    ctx.check(C_J15_DUP, dup[0], **dup[1], shown_after_refresh=(d15.get("after") or {}).get("shown"),
              error=d15.get("error"))
    dup_red = lost_ack_once(r15)
    ctx.check(C_J15_DUP_RED, not dup_red[0] and dup_red[1].get("why") == "no drop", **dup_red[1],
              error=r15.get("error"))

    within = all(v["within"] for v in over.values())
    ctx.metric("capture_overhead", over)
    ctx.note("capture overhead (median on − median off; ingest_cost = on − ingest-off; observers_cost = ingest-off − "
             "off): " + json.dumps({m: {k: v[k] for k in ("median_diff_ms", "ingest_cost_ms", "observers_cost_ms")}
                                    for m, v in over.items()}, default=str))
    if kinds is not None:
        ctx.metric("capture_overhead_kinds", kinds)
        ctx.note("capture overhead per observer kind (median on − median with that kind off, reused fans, "
                 f"{KIND_N} each): " + json.dumps(kinds if "skipped" in kinds else
                                                  {m: {k: v[k] for k in ("cost_ms", "carrier", "reason")}
                                                   for m, v in kinds.items() if m != "order"}, default=str))
    off_errors = [runs[lb].get("error") for lb in order if runs[lb].get("error")]
    ctx.check(C_OVERHEAD, within, budget=True, **over, errors=off_errors)
    missing = required_missing(ctx.report.checks, REQUIRED)
    ctx.check(C_REQUIRED, not missing, missing=missing)
