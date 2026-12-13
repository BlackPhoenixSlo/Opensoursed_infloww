from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import timedelta
from pathlib import Path

from playwright.async_api import async_playwright

from slop.actors.ui import LAUNCH_ARGS
from slop.lib import long_shift, lossy, lowmem, net
from slop.lib import slow_chatter as sc
from slop.lib.journey import login_chatter, new_page, perf_rows, skipped_without_ui
from slop.lib.journey_checks import required_missing
from slop.seed import ts

CHATS = 100
MSGS = 30
UNREAD = 10
LIMIT_S = 900
TEARDOWN_S = 30
JOURNEY_RESERVE_S = 200
TYPE_TEXT = "hey babe how was your day"
TYPE_DELAY_MS = 120
FREEZE_TEXT = "hey babe i was just thinking about you xx"
QUICK = '[role="group"][aria-label="Quick emojis"] button'
BACK = '[data-mp-pane="thread"] header button[aria-label="Back"]'
PILL_ON = 'button[aria-pressed="true"]'
UNREAD_CHIP = re.compile(r"^Unread(?! with)")
CHIPS = '[role="group"][aria-label="Fan List filters"]'
ALL_CHIP = f'{CHIPS} button:text-is("All")'
ALL_ON = f'{CHIPS} button[aria-pressed="true"]:text-is("All")'
PICKER = 'button[aria-label="Emoji picker"]'
POPOVER = "[data-emoji-popover]"
N_SEND = 3
OPEN_AT = (10, 25, 40)
SEND_AT, FILTER_AT = 1, 2
WAIT_MS = 15_000
SEND_WAIT_MS = 20_000
SETTLE_S = 1.0
GREY_SETTLE_S = 5.0
ROWS_WAIT_S = 25
EMPTY_WATCH_MS = 4_000
MACHINE_WAIT_MS = 75_000
INPUT = 'Press "/" + keyword to quickly search scripts'
LOADING = ('[role="status"][aria-label="Loading messages"], [role="status"][aria-label="Loading chat"], '
           '[data-mp-pane="thread"] button[aria-label="Refresh"] .animate-spin')
INSIGHTS = '[aria-label="Fan insights"]:not(button)'
EMPTY_TEXT = "Select any conversation to start"
REPLY_STRIP = 'button[aria-label="Cancel reply"]'
PICK = 9400
N_PICKS = 4
SCRIPT = "slopsc"
STEPS = ("slop slow step one", "slop slow step two")
TILES = "[data-tile-id]"
CARDS = 'ul[aria-label="Script cards"] button'
SCRIPTS_BTN = 'button[title="Insert saved template"]'
PANE_CLOSE_MS = 5_000

C_SEED = (f"long-shift seed: ≥{sc.SEED_MIN_HELD} of {CHATS} read chats visited through the UI at 1x CPU and held "
          "(messages in the live query cache), persisted snapshot non-empty, logged before the first journey")
C_DOCS = ("multi-doc: documents 2..n opened with window.open() from document 1; every document's native "
          "visibilityState read (no getter override) and logged")
C_LIMIT = f"run within {LIMIT_S // 60} min including stack start and the seed"
FLIP_S = 3.0
MIN_FLIPS = 4
C_FLIP = (f"multi-doc flips: document 2 turns visible and back to hidden every {FLIP_S:g} s while document 1 runs "
          f"its journeys (≥{MIN_FLIPS} changes), document 3 stays hidden; app-facing visibilityState (getter "
          "override, the browser keeps every document natively visible), every flip logged")
C_SHELL = ('shell=installed: every document\'s app code sees matchMedia("(display-mode: standalone)").matches true '
           "(app-facing matchMedia override: CDP setEmulatedMedia ignores display-mode on this Chromium), logged; "
           "stored tab.machine rows say shell=installed")
C_LOWMEM = ("lowmem: browser + filler run in one transient systemd scope; memory.max, swap off (max and current 0), "
            "CPU affinity and filler RSS read back from the kernel match the profile, logged")
C_LOSS = "lossy-net: CDP Fetch saw requests and aborted at least one of them, logged"
STANDALONE_JS = r"""(() => {
  const real = window.matchMedia.bind(window);
  window.matchMedia = (q) => {
    const m = /\(\s*display-mode\s*:\s*([a-z-]+)\s*\)/.exec(String(q));
    return m ? real(m[1] === 'standalone' ? 'all' : 'not all') : real(q);
  };
})();"""
STANDALONE_Q = "() => matchMedia('(display-mode: standalone)').matches"
C_JUDGE = "every budget judged; every miss measured and on slop/lib/slow_chatter_known.json for this run's label"

SC_JS = r"""(() => {
  const S = window.__sc = { keys: [], echo: [], evt: [], watches: [], marks: {}, clicks: {},
                            never: {}, maxCount: {}, lastClick: null, lastPress: null, ticking: false };
  try { performance.setResourceTimingBufferSize(10000); } catch (e) { }
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  document.addEventListener('keydown', (e) => { if (e.key && e.key.length === 1) S.keys.push(e.timeStamp); }, true);
  document.addEventListener('input', (e) => {
    if (!(e.target && e.target.tagName === 'TEXTAREA') || !S.keys.length) return;
    const t0 = S.keys.shift();
    requestAnimationFrame(() => requestAnimationFrame(() => S.echo.push(performance.now() - t0)));
  }, true);
  document.addEventListener('click', (e) => { S.lastClick = e.timeStamp; }, true);
  document.addEventListener('pointerdown', (e) => { S.lastPress = e.timeStamp; }, true);
  try {
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (e.name === 'keydown') S.evt.push(e.duration); })
      .observe({ type: 'event', durationThreshold: 16, buffered: true });
  } catch (e) { }
  const bubbles = (t) => [...document.querySelectorAll('[data-msg-id]')].filter((e) => (e.textContent || '').includes(t));
  const state = (b) => {
    const col = (b.parentElement && b.parentElement.textContent) || '';
    if (col.includes('not confirmed')) return 'unconfirmed';
    if (Number(b.getAttribute('data-msg-id')) > 0 && !/sending…|uploading…|failed|retry/.test(col) && !b.parentElement.querySelector('[data-pending]')) return 'confirmed';
    return 'pending';
  };
  const rows = () => [...document.querySelectorAll('[data-chat-row][data-fan-row]')].filter(shown)
    .map((e) => e.getAttribute('data-fan-row').split(':').pop());
  const test = (c) => {
    switch (c.t) {
      case 'sel': return [...document.querySelectorAll(c.s)].some(shown);
      case 'text': return [...document.querySelectorAll(c.s)].some((e) => shown(e) && (e.textContent || '').includes(c.text));
      case 'msg': return [...document.querySelectorAll('[data-msg-id]')].some((e) => {
        const v = Number(e.getAttribute('data-msg-id')); return v >= c.lo && v <= c.hi; });
      case 'val': return [...document.querySelectorAll('textarea')].some((e) => shown(e) && e.value.includes(c.text));
      case 'empty': return [...document.querySelectorAll('textarea')].filter(shown).every((e) => e.value === '');
      case 'bubble': return bubbles(c.text).some((b) => state(b) === c.state);
      case 'rows': { const r = rows(); return r.length > 0 && r.every((x) => c.ids.includes(x)) && r.some((x) => c.need.includes(x)); }
      default: return false;
    }
  };
  const clicked = (o) => {
    const at = o.press ? S.lastPress : S.lastClick;
    if (o.click == null && at != null && at >= o.armed) o.click = at;
    return o.click != null;
  };
  const open = (n, now) => n.click == null || now <= n.click + n.ms;
  const tick = () => {
    const now = performance.now();
    for (const w of S.watches) {
      if (w.hit || !clicked(w)) continue;
      if (w.conds.every(test)) { w.hit = true; S.marks[w.key] = now; S.clicks[w.key] = w.click; }
    }
    for (const n of Object.values(S.never)) {
      if (n.seen || !clicked(n) || now > n.click + n.ms) continue;
      if (n.conds.every(test)) n.seen = now;
    }
    for (const t of Object.keys(S.maxCount)) S.maxCount[t] = Math.max(S.maxCount[t], bubbles(t).length);
    if (S.watches.some((w) => !w.hit) || Object.values(S.never).some((n) => open(n, now)) || Object.keys(S.maxCount).length)
      requestAnimationFrame(tick);
    else S.ticking = false;
  };
  const kick = () => { if (!S.ticking) { S.ticking = true; requestAnimationFrame(tick); } };
  S.watch = (key, conds, press) => { S.watches.push({ key, conds, press: !!press, armed: performance.now(), click: null });
    kick(); };
  S.forbid = (key, conds, ms) => { S.never[key] = { conds, ms, armed: performance.now(), click: null, seen: null }; kick(); };
  S.count = (text) => { S.maxCount[text] = 0; kick(); };
  S.uncount = (text) => { const v = S.maxCount[text]; delete S.maxCount[text]; return v; };
})();"""
READ_JS = "() => ({ marks: window.__sc.marks, clicks: window.__sc.clicks })"
OPS_JS = """([kind, phase, since]) => (window.__perfLog || []).filter((e) => e.kind === kind && e.phase === phase
  && e.ts >= since).map((e) => e.opId)"""
EPOCH_JS = "(t) => performance.timeOrigin + t"
NOW_EPOCH_JS = "() => performance.timeOrigin + performance.now()"
PAGE_LOG_JS = """() => (window.__perfLog || []).filter((e) => e.kind === 'chat.list' || e.kind.startsWith('wait.inbox'))
  .map((e) => [e.kind, e.phase, Math.round(e.ts)])"""
POST_JS = r"""([click, fan]) => {
  const want = `/api/of/v2/chats/${fan}/messages`;
  const e = performance.getEntriesByType('resource').find((r) => {
    if (r.initiatorType !== 'fetch' || r.startTime < click) return false;
    const u = new URL(r.name);
    return u.pathname === want && !u.searchParams.has('limit');
  });
  return e ? { url: e.name, start: e.startTime, requestStart: e.requestStart } : null;
}"""


async def _watch(page, key: str, conds: list[dict], press: bool = False) -> None:
    await page.evaluate("([k, c, p]) => window.__sc.watch(k, c, p)", [key, conds, press])


async def _hit(page, key: str, timeout_ms: int = WAIT_MS) -> float | None:
    try:
        await page.wait_for_function("(k) => k in window.__sc.marks", arg=key, timeout=timeout_ms)
    except Exception:  # noqa: BLE001 — an unmarked key is a None value the judge fails
        return None
    s = await page.evaluate(READ_JS)
    return round(s["marks"][key] - s["clicks"][key], 1)


async def _shot(ctx, page, name: str) -> None:
    try:
        await page.screenshot(path=str(ctx.out / "screenshots" / f"{name}.png"))
    except Exception:  # noqa: BLE001 — a missing screenshot never decides a check
        pass


async def _throttle(cdps: list, rate: float) -> None:
    for c in cdps:
        await c.send("Emulation.setCPUThrottlingRate", {"rate": rate})


def _loadavg() -> list[str]:
    return Path("/proc/loadavg").read_text().split()[:3]


def _header(fan: int) -> str:
    return f'[data-mp-pane="thread"] header [title^="@u{fan} "]'


def _selected(aid: str, fan: int) -> str:
    return f'[data-chat-row][data-fan-row="{aid}:{fan}"][aria-current="true"]'


async def _ensure_open(page, aid: str, f: dict) -> bool:
    if await page.locator(_selected(aid, f["id"])).count():
        return True
    return await long_shift.visit(page, aid, f)


async def _typed(ctx, page, aid: str, f: dict, text: str, name: str) -> dict:
    await _ensure_open(page, aid, f)
    box = page.get_by_placeholder(INPUT, exact=True)
    await box.wait_for(timeout=WAIT_MS)
    await box.fill("")
    await box.click()
    await page.evaluate("() => { window.__sc.keys = []; window.__sc.echo = []; window.__sc.evt = []; }")
    await _shot(ctx, page, f"{name}-trigger")
    await box.press_sequentially(text, delay=TYPE_DELAY_MS)
    await asyncio.sleep(SETTLE_S)
    await _shot(ctx, page, f"{name}-settled")
    s = await page.evaluate("() => ({ echo: window.__sc.echo, evt: window.__sc.evt })")
    echo = [round(x, 1) for x in s["echo"]]
    await box.fill("")
    return {"chars": len(text), "echoed": len(echo), "echo_ms": echo, "event_timing_ms": s["evt"],
            "p50_ms": sorted(echo)[len(echo) // 2] if echo else None,
            "p95_ms": sc.keystroke_p95(echo, len(text)), "max_ms": max(echo) if echo else None}


async def j_type(ctx, page, aid: str, f: dict, out: dict) -> None:
    out["type"] = await _typed(ctx, page, aid, f, TYPE_TEXT, "type")


async def j_send(ctx, page, aid: str, f: dict, out: dict) -> None:
    await _ensure_open(page, aid, f)
    box = page.get_by_placeholder(INPUT, exact=True)
    fake = ctx.of_wire
    samples = []
    for k in range(N_SEND):
        text = f"slop slow send {k} {int(time.time() * 1000) % 100000}"
        await box.wait_for(timeout=WAIT_MS)
        await box.fill(text)
        await asyncio.sleep(0.3)
        with fake.lock:
            s0 = len(fake.sends.get(aid, []))
        await page.evaluate("() => performance.clearResourceTimings()")
        await _watch(page, f"send{k}-bubble", [{"t": "bubble", "text": text, "state": "pending"}, {"t": "empty"}])
        await _watch(page, f"send{k}-sent", [{"t": "bubble", "text": text, "state": "confirmed"}])
        await page.evaluate("(t) => window.__sc.count(t)", text)
        if k == 0:
            await _shot(ctx, page, "send-trigger")
        await page.get_by_role("button", name="Send", exact=True).click(timeout=10_000)
        bubble = await _hit(page, f"send{k}-bubble")
        sent = await _hit(page, f"send{k}-sent", SEND_WAIT_MS)
        await asyncio.sleep(1.0)
        most = await page.evaluate("(t) => window.__sc.uncount(t)", text)
        st = await page.evaluate(READ_JS)
        click = st["clicks"].get(f"send{k}-bubble") or st["clicks"].get(f"send{k}-sent")
        entry = await page.evaluate(POST_JS, [click, f["id"]]) if click is not None else None
        with fake.lock:
            mine = [m for m in fake.sends.get(aid, [])[s0:] if m["fan_id"] == f["id"]]
        post = None
        if entry and entry["requestStart"] > 0 and len(mine) == 1 and text in str(mine[0].get("text") or ""):
            post = round(entry["requestStart"] - click, 1)
        ops = await page.evaluate(OPS_JS, ["chat.send", "requested", await page.evaluate(EPOCH_JS, click)]) \
            if click is not None else []
        samples.append({"bubble_ms": bubble, "post_start_ms": post, "delivered_ms": sent, "max_bubbles": most,
                        "of_posts": len(mine), "post_entry": entry, "ops": ops})
    await _shot(ctx, page, "send-settled")
    out["send"] = samples


async def j_open(ctx, page, aid: str, fans: list[dict], held: set[str], out: dict) -> None:
    samples = []
    for n, idx in enumerate(OPEN_AT):
        f = fans[idx]
        loc = await long_shift.find_row(page, aid, f["id"])
        if loc is None:
            samples.append({"fan_index": idx, "error": "row not found"})
            continue
        await loc.scroll_into_view_if_needed()
        await asyncio.sleep(SETTLE_S)
        lo, hi = long_shift.msg_ids(f["index"])
        is_held = str(f["id"]) in held
        content = {"t": "msg", "lo": lo, "hi": hi} if is_held else {"t": "sel", "s": LOADING}
        await _watch(page, f"open{n}-selected", [{"t": "sel", "s": _selected(aid, f["id"])}])
        await _watch(page, f"open{n}-header", [{"t": "sel", "s": _header(f["id"])}])
        await _watch(page, f"open{n}-content", [content])
        await _watch(page, f"open{n}-insights",
                     [{"t": "text", "s": INSIGHTS, "text": long_shift.spend_text(f["index"])}])
        if n == 0:
            await _shot(ctx, page, "open-trigger")
        since = await page.evaluate(NOW_EPOCH_JS)
        await loc.click()
        got = {k: await _hit(page, f"open{n}-{k}") for k in ("selected", "header", "content", "insights")}
        parts = [got["selected"], got["header"], got["content"]]
        samples.append({"fan_index": idx, "held": is_held, **{f"{k}_ms": v for k, v in got.items()},
                        "paint_ms": None if None in parts else max(parts),
                        "ops": await page.evaluate(OPS_JS, ["chat.open", "start", since])})
    await asyncio.sleep(SETTLE_S)
    await _shot(ctx, page, "open-settled")
    out["open"] = samples
    out["reply_click_ms"] = await _reply_click(page)


async def _reply_click(page) -> float | None:
    bubble = page.locator("[data-msg-id]").last
    try:
        await bubble.hover(timeout=5_000)
        btn = page.locator('[role="group"][aria-label="Message actions"] button[aria-label="Reply"]').last
        if not await btn.count():
            return None
        await _watch(page, "reply", [{"t": "sel", "s": REPLY_STRIP}])
        await btn.click(timeout=5_000)
        ms = await _hit(page, "reply", 5_000)
        await page.locator(REPLY_STRIP).first.click(timeout=5_000)
        return ms
    except Exception:  # noqa: BLE001 — calibration metric only
        return None


async def j_filter(ctx, page, aid: str, f: dict, unread_ids: list[str], out: dict) -> None:
    await _ensure_open(page, aid, f)
    chip = page.locator("button[aria-pressed]", has_text=UNREAD_CHIP).first
    await chip.wait_for(timeout=WAIT_MS)
    await asyncio.sleep(SETTLE_S)
    await page.evaluate("([k, c, ms]) => window.__sc.forbid(k, c, ms)",
                        ["filter-empty", [{"t": "text", "s": '[data-mp-pane="thread"]', "text": EMPTY_TEXT}],
                         EMPTY_WATCH_MS])
    await _watch(page, "filter-rows", [{"t": "rows", "ids": [*unread_ids, str(f["id"])], "need": unread_ids},
                                       {"t": "sel", "s": _header(f["id"])}])
    await _shot(ctx, page, "filter-trigger")
    await chip.click()
    rows_ms = await _hit(page, "filter-rows")
    await asyncio.sleep(EMPTY_WATCH_MS / 1000)
    kept = await page.locator(_header(f["id"])).count() > 0
    never = await page.evaluate("() => { const n = window.__sc.never['filter-empty'];"
                                " delete window.__sc.never['filter-empty']; return n; }")
    empty_seen = never["seen"] is not None or never["click"] is None
    await _shot(ctx, page, "filter-settled")
    out["filter"] = {"rows_ms": rows_ms, "chat_kept": kept, "empty_seen": empty_seen, "watch_click": never["click"],
                     "keep_ms": rows_ms if kept and not empty_seen else None}
    await _reset_filter(page)


async def _reset_filter(page) -> None:
    await page.locator(ALL_CHIP).first.click(timeout=WAIT_MS)
    await page.locator(ALL_ON).first.wait_for(timeout=WAIT_MS)


async def _click_ms(page, key: str, target, conds: list[dict]) -> float | None:
    try:
        await target.wait_for(timeout=WAIT_MS)
        await _watch(page, key, conds)
        await target.click(timeout=10_000)
    except Exception:  # noqa: BLE001 — an unclicked control is a None the judge fails
        return None
    return await _hit(page, key)


async def j_freeze(ctx, page, aid: str, f: dict, out: dict) -> None:
    await _ensure_open(page, aid, f)
    box = page.get_by_placeholder(INPUT, exact=True)
    await box.wait_for(timeout=WAIT_MS)
    clicks: dict[str, float | None] = {"reply": await _reply_click(page)}
    await box.fill("")
    quick = page.locator(QUICK).first
    emoji = (await quick.text_content(timeout=WAIT_MS) or "").strip()
    clicks["quick_emoji"] = await _click_ms(page, "freeze-quick", quick, [{"t": "val", "text": emoji}]) \
        if emoji else None
    await box.fill("")
    typed = await _typed(ctx, page, aid, f, FREEZE_TEXT, "freeze-type")
    await _shot(ctx, page, "freeze-trigger")
    clicks["back"] = await _click_ms(page, "freeze-back", page.locator(BACK).first,
                                     [{"t": "text", "s": '[data-mp-pane="thread"]', "text": EMPTY_TEXT}])
    await asyncio.sleep(SETTLE_S)
    await _shot(ctx, page, "freeze-settled")
    chip = page.locator("button[aria-pressed]", has_text=UNREAD_CHIP).first
    clicks["filter_pill"] = await _click_ms(page, "freeze-pill", chip,
                                            [{"t": "text", "s": PILL_ON, "text": "Unread"}])
    await asyncio.sleep(SETTLE_S)
    await _reset_filter(page)
    out["freeze"] = {"clicks_ms": clicks, "type": typed}
    await _ensure_open(page, aid, f)


async def j_emoji(ctx, page, aid: str, f: dict, out: dict) -> None:
    await _ensure_open(page, aid, f)
    btn = page.locator(f'[data-mp-pane="thread"] {PICKER}').first
    await btn.wait_for(timeout=WAIT_MS)
    await asyncio.sleep(SETTLE_S)
    await _watch(page, "emoji", [{"t": "sel", "s": POPOVER}])
    await _shot(ctx, page, "emoji-trigger")
    await btn.click(timeout=10_000)
    ms = await _hit(page, "emoji")
    await asyncio.sleep(SETTLE_S)
    await _shot(ctx, page, "emoji-settled")
    await btn.click(timeout=10_000)
    try:
        await page.locator(POPOVER).first.wait_for(state="hidden", timeout=PANE_CLOSE_MS)
        closed = True
    except Exception:  # noqa: BLE001 — recorded; a picker left open only costs the next journey its click
        closed = False
    out["emoji"] = {"open_ms": ms, "closed": closed}


def seed_panes(ctx, aid: str) -> None:
    w = ctx.world
    con = w.sql()
    with con:
        con.executemany("INSERT OR REPLACE INTO vault_items (account_id, media_id, kind, tags, send_count,"
                        " created_at, content_hash, content_hash_kind, updated_at)"
                        " VALUES (?, ?, 'photo', '[]', 0, ?, ?, 'thumb/md5+dhash8+ahash8', ?)",
                        [(aid, PICK + i, ts(w.now - timedelta(days=3)),
                          f"{f'{i:x}' * 32}:{i + 1:016x}:{i + 2:016x}", ts(w.now)) for i in range(N_PICKS)])
        started = w.now - timedelta(hours=2)
        con.execute("INSERT INTO vault_cache_runs(account_id, status, phase, total_seen, upserted, pages_done,"
                    " started_at, finished_at) VALUES (?,?,?,?,?,?,?,?)",
                    (aid, "done", "done", N_PICKS, N_PICKS, 1, ts(started), ts(started + timedelta(minutes=2))))
        con.executemany("INSERT INTO saved_replies(account_id, title, text, price_cents, locked_text, media_json,"
                        " tagged_users_json, previews_json, script_id, script_step, created_at, updated_at)"
                        " VALUES (?,?,?,0,0,'[]','[]','[]',?,?,?,?)",
                        [(aid, str(k), text, SCRIPT, k, ts(w.now), ts(w.now)) for k, text in enumerate(STEPS, 1)])
    con.close()
    with ctx.of_wire.lock:
        ctx.of_wire.vault[aid] = {PICK + i: {"id": PICK + i, "type": "photo", "files": {}} for i in range(N_PICKS)}


async def _pane(ctx, page, name: str, button, shown: str) -> dict:
    await _watch(page, name, [{"t": "sel", "s": shown}], press=True)
    await _shot(ctx, page, f"{name}-trigger")
    await button.click(timeout=10_000)
    ms = await _hit(page, name)
    await asyncio.sleep(SETTLE_S)
    await _shot(ctx, page, f"{name}-settled")
    await page.keyboard.press("Escape")
    try:
        await page.locator(shown).first.wait_for(state="hidden", timeout=PANE_CLOSE_MS)
        closed = True
    except Exception:  # noqa: BLE001 — recorded; a pane left open only costs the next journey its click
        closed = False
    return {"ms": ms, "closed": closed}


async def j_panes(ctx, page, aid: str, f: dict, out: dict) -> None:
    await _ensure_open(page, aid, f)
    await page.get_by_placeholder(INPUT, exact=True).wait_for(timeout=WAIT_MS)
    vault = await _pane(ctx, page, "vault", page.get_by_role("button", name="Vault", exact=True), TILES)
    scripts = await _pane(ctx, page, "scripts", page.locator(SCRIPTS_BTN).first, CARDS)
    out["panes"] = {"vault_ms": vault["ms"], "vault_closed": vault["closed"],
                    "scripts_ms": scripts["ms"], "scripts_closed": scripts["closed"]}


def _max_rowid(w) -> int:
    con = w.sql()
    try:
        return con.execute("SELECT COALESCE(MAX(rowid), 0) FROM perf_events").fetchone()[0]
    finally:
        con.close()


INBOX_WAITS = ("wait.inbox.grey", "wait.inbox.cached", "wait.inbox.loading", "wait.inbox.down")


def _mine(rows: list[dict], cid, since_ms: float = 0) -> list[dict]:
    return [r for r in rows if r["chatter_id"] in (cid, str(cid)) and (r["client_ts_ms"] or 0) >= since_ms]


async def j_inbox(ctx, page, cdp, rate: float, cid, session_since: int, out: dict) -> None:
    await _shot(ctx, page, "inbox-trigger")
    since_id = _max_rowid(ctx.world)
    since_ms = await page.evaluate(NOW_EPOCH_JS)
    t0 = time.monotonic()
    await page.reload(wait_until="domcontentloaded")
    await cdp.send("Emulation.setCPUThrottlingRate", {"rate": rate})
    try:
        await page.locator("[data-chat-row]").first.wait_for(timeout=60_000)
        rows_s = round(time.monotonic() - t0, 2)
    except Exception:  # noqa: BLE001 — no rows: the perf rows read back below decide
        rows_s = None
    await asyncio.sleep(GREY_SETTLE_S)
    await _shot(ctx, page, "inbox-settled")
    after: list[dict] = []
    t_end = time.monotonic() + ROWS_WAIT_S
    while time.monotonic() < t_end:
        after = _mine(perf_rows(ctx.world, None, INBOX_WAITS, since_id=since_id), cid, since_ms)
        if any(r["phase"] == "start" for r in after):
            break
        await asyncio.sleep(1)
    session = _mine(perf_rows(ctx.world, None, ("chat.list",), since_id=session_since), cid)
    grey, errors = sc.inbox_results(after, session)
    out["inbox"] = {"rows_after_reload_s": rows_s, "grey_ms": grey, "list_errors_other": errors,
                    "wait_rows_after_reload": [[r["kind"], r["phase"], r["fg_ms"]] for r in after],
                    "chat_list_rows": [[r["phase"], (r["meta"] or {}).get("errName")] for r in session],
                    "page_log": await page.evaluate(PAGE_LOG_JS)}


def results_of(out: dict, ran: set[str]) -> dict[str, float | None]:
    r: dict[str, float | None] = {}
    if "type" in ran:
        t = out.get("type") or {}
        r["type.keystroke"] = sc.keystroke_p95(t.get("echo_ms") or [], t.get("chars") or 0)
    if "send" in ran:
        s = out.get("send") or []
        for b, k in (("send.bubble", "bubble_ms"), ("send.post_start", "post_start_ms"),
                     ("send.single", "max_bubbles"), ("send.delivered", "delivered_ms")):
            r[b] = sc.worst(s, k, N_SEND)
    if "open" in ran:
        s = out.get("open") or []
        r["open.paint"] = sc.worst(s, "paint_ms", len(OPEN_AT))
        r["open.insights"] = sc.worst(s, "insights_ms", len(OPEN_AT))
    if "filter" in ran:
        r["filter.keep"] = (out.get("filter") or {}).get("keep_ms")
    if "inbox" in ran:
        ib = out.get("inbox") or {}
        r["inbox.grey"], r["inbox.list_error"] = ib.get("grey_ms"), ib.get("list_errors_other")
    if "panes" in ran:
        pn = out.get("panes") or {}
        r["vault.open"], r["scripts.open"] = pn.get("vault_ms"), pn.get("scripts_ms")
    if "freeze" in ran:
        fz = out.get("freeze") or {}
        clicks = list((fz.get("clicks_ms") or {}).values())
        r["click.local"] = sc.worst([{"ms": v} for v in clicks], "ms", 4)
        t = fz.get("type") or {}
        echo = t.get("echo_ms") or []
        r["type.max"] = max(echo) if t.get("chars") and len(echo) == t["chars"] else None
    if "emoji" in ran:
        r["emoji.open"] = (out.get("emoji") or {}).get("open_ms")
    return r


def journeys(name: str) -> set[str]:
    return set(sc.JOURNEYS) if name == "all" else {name}


async def _docs(ctx, page, n: int) -> tuple[list, list[dict]]:
    extra, notes = [], []
    for _ in range(n - 1):
        async with page.context.expect_page() as info:
            await page.evaluate("(u) => { window.open(u, '_blank'); }", f"{ctx.app}/messages-pro")
        p = await info.value
        await p.wait_for_load_state("domcontentloaded")
        await p.locator("[data-chat-row]").first.wait_for(timeout=60_000)
        try:
            cdp = await page.context.new_cdp_session(p)
            win = await cdp.send("Browser.getWindowForTarget")
            await cdp.send("Browser.setWindowBounds",
                           {"windowId": win["windowId"], "bounds": {"windowState": "minimized"}})
        except Exception as e:  # noqa: BLE001 — the native read below records whether it took
            notes.append(f"minimize: {type(e).__name__}: {e}"[:200])
        extra.append(p)
    await page.bring_to_front()
    await asyncio.sleep(SETTLE_S)
    vis = []
    for i, p in enumerate((page, *extra)):
        v = await p.evaluate(long_shift.VIS_JS)
        vis.append({"doc": i + 1, **v, "opener": await p.evaluate("() => !!window.opener")})
    return extra, vis + ([{"notes": notes}] if notes else [])


async def _machine_shells(ctx, page) -> dict:
    try:
        await page.wait_for_function("() => (window.__perfLog || []).some((e) => e.kind === 'tab.machine')",
                                     timeout=MACHINE_WAIT_MS)
    except Exception:  # noqa: BLE001 — an empty list fails the shell check
        pass
    got: dict = {"page": await page.evaluate(
        "() => (window.__perfLog || []).filter((e) => e.kind === 'tab.machine').map((e) => e.meta.shell)")}
    end = time.monotonic() + ROWS_WAIT_S
    while True:
        got["stored"] = [(r["meta"] or {}).get("shell") for r in perf_rows(ctx.world, None, ("tab.machine",),
                                                                         since_id=0)]
        if got["stored"] or not got["page"] or time.monotonic() > end:
            return got
        await asyncio.sleep(1)


async def _flipper(pages: list, log: list[dict], stop: asyncio.Event) -> None:
    t0 = time.monotonic()
    for i, p in enumerate(pages, 2):
        await p.evaluate("() => window.__slopSetHidden(true)")
        log.append({"t_s": 0.0, "doc": i, **await p.evaluate(long_shift.VIS_JS)})
    hide = False
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), FLIP_S)
        except asyncio.TimeoutError:
            pass
        await pages[0].evaluate("(h) => window.__slopSetHidden(h)", hide)
        log.append({"t_s": round(time.monotonic() - t0, 1), "doc": 2, **await pages[0].evaluate(long_shift.VIS_JS)})
        hide = not hide


async def _net(cdps: list, prof: dict, seed: int) -> tuple[dict | None, lossy.Loss | None]:
    cond = None
    if prof["net"]:
        for c in cdps:
            cond = await net.emulate(c, prof["net"])
    loss = lossy.Loss(seed) if prof["loss"] else None
    if loss:
        for c in cdps:
            await loss.attach(c)
    return cond, loss


async def _net_off(cdps: list, cond: dict | None, loss: lossy.Loss | None) -> None:
    for c in cdps:
        if loss:
            await c.send("Fetch.disable")
        if cond:
            await c.send("Network.emulateNetworkConditions",
                         {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})


async def drive(ctx, profile: str, docs: int, ran: set[str], flip: bool = False, shell: str = "browser") -> None:
    known = sc.load_known()
    prof = sc.PROFILES[profile]
    mem = prof.get("mem")
    installed = shell == "installed"
    required = [C_SEED, C_LIMIT, C_JUDGE, *([C_DOCS] if docs > 1 else []), *([C_FLIP] if flip else []),
                *([C_SHELL] if installed else []), *([C_LOWMEM] if mem else []), *([C_LOSS] if prof["loss"] else [])]
    aid, fans = await long_shift.world(ctx, CHATS, MSGS, UNREAD)
    if "panes" in ran:
        seed_panes(ctx, aid)
    if skipped_without_ui(ctx, tuple(required)):
        return
    rate = prof["cpu"]
    http, cid = await login_chatter(ctx, aid, "slop-slow-chatter")
    out: dict = {"profile": profile, "docs": docs, "journeys": sorted(ran), "shell": shell}
    seed: dict = {}
    vis: list[dict] = []
    flips: list[dict] = []
    unread_ids = [str(f["id"]) for f in fans if f["unread"]]

    async def browse() -> None:
        nonlocal seed, vis
        async with async_playwright() as pw, \
                lowmem.browser(pw, LAUNCH_ARGS, ctx.out, mem, out.setdefault("lowmem", {})) as browser:
            try:
                bctx, page = await new_page(ctx, browser, http, long_shift.HIDE_JS, SC_JS,
                                            *([STANDALONE_JS] if installed else []))
                await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
                await page.locator("[data-chat-row]").first.wait_for(timeout=60_000)
                deadline = time.monotonic() + LIMIT_S - TEARDOWN_S - JOURNEY_RESERVE_S - ctx.run_phases.elapsed()
                seed = await long_shift.fill(ctx, page, aid, fans, deadline)
                if not sc.seed_ok(seed["chats_held"], seed["chats_visited"], CHATS):
                    out["held"] = (f"held: seed {seed['chats_held']}/{CHATS} chats held, "
                                   f"{seed['chats_visited']} visited")
                    return
                extra, vis = await _docs(ctx, page, docs) if docs > 1 else ([], [])
                cdps = [await bctx.new_cdp_session(p) for p in (page, *extra)]
                out["loadavg_at_throttle"] = _loadavg()
                session_since = _max_rowid(ctx.world)
                await _throttle(cdps, rate)
                out["net"], loss = await _net(cdps, prof, ctx.seed)
                stop = asyncio.Event()
                flipping = asyncio.ensure_future(_flipper(extra, flips, stop)) if flip else None
                try:
                    if "type" in ran:
                        await j_type(ctx, page, aid, fans[SEND_AT], out)
                    if "send" in ran:
                        await j_send(ctx, page, aid, fans[SEND_AT], out)
                    if "open" in ran:
                        await j_open(ctx, page, aid, fans, set(seed["held_ids"]), out)
                    if "filter" in ran:
                        await j_filter(ctx, page, aid, fans[FILTER_AT], unread_ids, out)
                    if "panes" in ran:
                        await j_panes(ctx, page, aid, fans[SEND_AT], out)
                    if "freeze" in ran:
                        await j_freeze(ctx, page, aid, fans[SEND_AT], out)
                    if "emoji" in ran:
                        await j_emoji(ctx, page, aid, fans[SEND_AT], out)
                    if "inbox" in ran:
                        await j_inbox(ctx, page, cdps[0], rate, cid, session_since, out)
                finally:
                    stop.set()
                    if flipping:
                        await asyncio.gather(flipping, return_exceptions=True)
                    await _net_off(cdps, out["net"], loss)
                    if loss:
                        out["loss"] = loss.stats()
                    await _throttle(cdps, 1)
                out["loadavg_at_end"] = _loadavg()
                if installed:
                    out["standalone"] = [await p.evaluate(STANDALONE_Q) for p in (page, *extra)]
                    out["tab_machine"] = await _machine_shells(ctx, page)
            except Exception as e:  # noqa: BLE001 — the judge fails every unmeasured budget
                out["error"] = f"{type(e).__name__}: {e}"[:300]
                for c in browser.contexts:
                    for i, pg in enumerate(c.pages):
                        await _shot(ctx, pg, f"error-{i}")

    try:
        await asyncio.wait_for(browse(), max(1.0, LIMIT_S - TEARDOWN_S - ctx.run_phases.elapsed()))
    except asyncio.TimeoutError:
        out["error"] = f"deadline: {LIMIT_S} s run limit reached"
    finally:
        await http.aclose()

    hidden = max(sum(1 for v in vis if v.get("doc", 1) > 1 and v.get("state") == "hidden"), sc.flip_hidden(flips))
    run_label = sc.label(profile, docs, hidden)
    out.update(label=run_label, seed=seed, visibility=vis, flips=flips)
    if "held" not in out and "loadavg_at_end" in out:
        hold = sc.load_hold(out["loadavg_at_throttle"], out["loadavg_at_end"])
        if hold:
            out["held"] = hold
    if "held" in out:
        (ctx.out / "slow-chatter.json").write_text(json.dumps(out, indent=1, default=str))
        print(out["held"], flush=True)
        raise SystemExit(75)
    ops = [o for s in (out.get("send") or []) + (out.get("open") or []) for o in s.get("ops", [])]
    try:
        out["perf_rows"] = perf_rows(ctx.world, ops, ("chat.open", "chat.send")) if ops else []
    except Exception:  # noqa: BLE001 — evidence only
        out["perf_rows"] = []
    results = results_of(out, ran)
    verdict = sc.judge(results, known, run_label)
    out.update(results=results, verdict=verdict)
    (ctx.out / "slow-chatter.json").write_text(json.dumps(out, indent=1, default=str))
    ctx.metric("slow_chatter", out)

    ctx.check(C_SEED, sc.seed_ok(seed.get("chats_held", 0), seed.get("chats_visited", 0), CHATS)
              and (seed.get("persisted_bytes") or 0) > 0,
              **{k: seed.get(k) for k in ("chats_visited", "chats_held", "persisted_bytes", "uncapped_queries",
                                          "cut", "fill_s")}, error=out.get("error"))
    if docs > 1:
        docs_vis = [v for v in vis if "doc" in v]
        ctx.check(C_DOCS, len(docs_vis) == docs and not any(v["overridden"] for v in docs_vis)
                  and all(v["opener"] for v in docs_vis[1:]), visibility=vis, hidden=hidden)
        if flip:
            ok, changes = sc.flip_ok(flips, MIN_FLIPS)
            ctx.check(C_FLIP, ok, changes=changes, flips=flips)
        elif hidden < docs - 1:
            ctx.note(f"multi-doc: the browser left {docs - 1 - hidden} of {docs - 1} pop-outs visible (native "
                     f"visibilityState); label {run_label}, not {profile}{sc.MULTI}")
    if installed:
        st = out.get("standalone") or []
        machine = out.get("tab_machine") or {}
        ctx.check(C_SHELL, len(st) == docs and all(st) and bool(machine.get("stored"))
                  and set(machine["stored"]) == {"installed"}, standalone=st, tab_machine=machine)
    if mem:
        ctx.check(C_LOWMEM, lowmem.ok(out.get("lowmem") or {}, mem), applied=out.get("lowmem"), profile=mem)
    if prof["loss"]:
        ls = out.get("loss") or {}
        ctx.check(C_LOSS, sc.loss_ok(ls), **{k: ls.get(k) for k in ("seed", "requests", "aborted")})
    for b, v in results.items():
        ctx.check(sc.budget_line(b, v, verdict, run_label), sc.within(b, v) or any(
            x["budget"] == b for x in verdict["known"]))
    if (out.get("loss") or {}).get("failed"):
        ctx.note("lossy: CDP Fetch could not continue these requests (failed them instead): "
                 + ", ".join(out["loss"]["failed"]))
    if verdict["listed_passed"]:
        ctx.note("listed on the known-slow list but within budget this run (propose removing): "
                 + ", ".join(verdict["listed_passed"]))
    ctx.note("calibration (keystroke → second animation frame; Reply click → Reply strip painted): "
             + json.dumps({"echo_p50_ms": (out.get("type") or {}).get("p50_ms"),
                           "echo_p95_ms": (out.get("type") or {}).get("p95_ms"),
                           "reply_click_ms": out.get("reply_click_ms"), "loadavg": out.get("loadavg_at_throttle")}))
    ctx.check(C_JUDGE, not verdict["fail"] and "error" not in out, fail=verdict["fail"],
              known=[x["budget"] for x in verdict["known"]], error=out.get("error"))
    elapsed = ctx.run_phases.elapsed()
    ctx.check(C_LIMIT, elapsed + TEARDOWN_S <= LIMIT_S, elapsed_s=round(elapsed, 1), teardown_allow_s=TEARDOWN_S)
    missing = required_missing(ctx.report.checks, required)
    ctx.check("no required check skipped", not missing, missing=missing)
