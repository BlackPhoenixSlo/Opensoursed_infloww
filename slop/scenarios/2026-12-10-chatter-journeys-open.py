from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from slop.actors.ui import INIT_JS, LAUNCH_ARGS, track
from slop.lib.client import Http
from slop.lib.journey_checks import budget, discriminates, held_reads, median_diff, required_missing, row_match
from slop.seed import agency, fans, of_sessions
from slop.seed import chatters as chatter_seed
from slop.seed import creators as creators_seed

UI = True
APP_MODE = "prod"
OF_WIRE = True
HOLD_MS = 2_000
CHATS = 10
THREAD = "GET /api2/v2/chats/{id}/messages"
ROW_WAIT_S = 25
OPEN_WAIT_MS = 30_000
SETTLE_S = 1.5
ORDER = ("on-1", "off-1", "on-2", "off-2", "on-3", "off-3", "held")

C_J6 = (f"J6 cold open with OF holding the thread {HOLD_MS} ms: a visible loading indicator (or the thread) within "
        "300 ms of the click, a usable thread within hold + 1200 ms")
C_BASE = "J6 clean cold opens (no hold, capture on) x3: each within the clean budget (300 ms feedback, 1200 ms usable)"
C_RED = ("red control: the clicked thread's OF read took the planted hold and the held open judged against the clean "
         "budget fails (the planted hold flips the budget check)")
C_ROW = ("every capture-on open stored the chat.open row of the op its click started: the seeded chatter, the Creator, "
         "terminal done, fgMs within max(20 %, 150 ms) of the moment Playwright saw OnlyFans' own message (usable)")
C_REQUIRED = "no required check skipped"
REQUIRED = (C_J6, C_BASE, C_RED, C_ROW)

PROBE_JS = r"""(() => {
  const S = window.__j6 = { marks: {} };
  const mark = (k) => { if (!(k in S.marks)) S.marks[k] = performance.now(); };
  document.addEventListener('click', (e) => {
    if (e.target && e.target.closest && e.target.closest('[data-chat-row]') && !('click' in S.marks)) {
      S.marks.click = performance.now(); S.clickEpoch = performance.timeOrigin + S.marks.click;
    }
  }, true);
  const LOADING = '[role="status"][aria-label="Loading messages"], [role="status"][aria-label="Loading chat"], '
    + '[data-mp-pane="thread"] button[aria-label="Refresh"] .animate-spin';
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && (!el.checkVisibility || el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }));
  };
  let q = false, bubble = false;
  const check = () => {
    q = false;
    if (!('click' in S.marks)) return;
    if (!('loading' in S.marks) && [...document.querySelectorAll(LOADING)].some(shown)) mark('loading');
    if (!bubble && document.querySelector('[data-msg-id]')) { bubble = true; requestAnimationFrame(() => mark('bubble')); }
    if (S.usableId == null) {
      const of = [...document.querySelectorAll('[data-msg-id]')].find((e) => /^8\d{6}$/.test(e.getAttribute('data-msg-id')));
      if (of) { S.usableId = Number(of.getAttribute('data-msg-id')); requestAnimationFrame(() => mark('usable')); }
    }
  };
  new MutationObserver(() => { if (!q) { q = true; queueMicrotask(check); } })
    .observe(document, { subtree: true, childList: true, attributes: true });
})();"""
NO_INGEST_JS = "window.__perfLogNoIngest = true;"
READ_J6_JS = """() => ({ ...window.__j6, clickOps: window.__j6.clickEpoch == null ? [] : (window.__perfLog || [])
  .filter((e) => e.kind === 'chat.open' && e.phase === 'start' && e.ts >= window.__j6.clickEpoch).map((e) => e.opId) })"""


def _rows(w, op_ids: list[str]) -> list[dict]:
    if not op_ids:
        return []
    con = w.sql()
    try:
        got = con.execute("SELECT op_id, kind, phase, chatter_id, account_id, client_ts_ms, meta_json FROM perf_events "
                          f"WHERE kind = 'chat.open' AND op_id IN ({','.join('?' * len(op_ids))})", op_ids).fetchall()
    finally:
        con.close()
    return [{"op_id": o, "kind": k, "phase": p, "chatter_id": c, "account_id": a, "client_ts_ms": t,
             "meta": json.loads(m) if m else None} for o, k, p, c, a, t, m in got]


async def _until_row(w, op_ids: list[str]) -> None:
    t_end = time.time() + ROW_WAIT_S
    while time.time() < t_end:
        if any(r["phase"] in ("done", "error") for r in _rows(w, op_ids)):
            return
        await asyncio.sleep(0.5)


async def _open(ctx, pw, http: Http, label: str, row: int, aid: str) -> dict:
    held, off = label == "held", label.startswith("off")
    out: dict = {"label": label, "row": row, "relay_restart_s": None, "loading_ms": None, "usable_ms": None,
                 "bubble_ms": None, "click_epoch_ms": None, "click_ops": [], "pre_open_threads": None,
                 "of_thread_reads": None, "held_reads": None}
    try:
        t0 = time.time()
        await asyncio.to_thread(ctx.stack.crash_relay)
        await asyncio.to_thread(ctx.stack.start_relay)
        out["relay_restart_s"] = round(time.time() - t0, 1)
        browser = await pw.chromium.launch(args=LAUNCH_ARGS)
        try:
            await _drive(ctx, browser, http, out, held, off, aid)
        finally:
            await browser.close()
    except Exception as e:  # noqa: BLE001 — checks fail on the missing marks; capture-off stays report-only
        out["error"] = type(e).__name__
    return out


async def _drive(ctx, browser, http: Http, out: dict, held: bool, off: bool, aid: str) -> None:
    fake, label, row = ctx.of_wire, out["label"], out["row"]
    bctx = await browser.new_context(viewport={"width": 1600, "height": 1000})
    track(ctx, bctx)
    host = urlsplit(ctx.app).hostname
    await bctx.add_cookies([{"name": c.name, "value": c.value, "domain": host, "path": "/"}
                            for c in http.c.cookies.jar])
    for js in (INIT_JS, PROBE_JS, *((NO_INGEST_JS,) if off else ())):
        await bctx.add_init_script(js)
    page = await bctx.new_page()
    n_calls = None
    try:
        await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
        rows = page.locator("[data-chat-row]")
        await rows.nth(row).wait_for(timeout=OPEN_WAIT_MS)
        await asyncio.sleep(SETTLE_S)
        out["pre_open_threads"] = await page.locator("[data-msg-id]").count()
        await page.screenshot(path=str(ctx.out / "screenshots" / f"j6-{label}-trigger.png"))
        with fake.lock:
            n_calls = len(fake.calls)
            if held:
                fake.hold[(aid, THREAD)] = [HOLD_MS / 1000] * 20
        await rows.nth(row).click()
        await page.wait_for_function("() => 'usable' in window.__j6.marks", timeout=OPEN_WAIT_MS)
    except Exception as e:  # noqa: BLE001 — the budget check fails on usable_ms None
        out["error"] = type(e).__name__
    finally:
        with fake.lock:
            fake.hold.pop((aid, THREAD), None)
            calls = list(fake.calls[n_calls:]) if n_calls is not None else []
    j6 = await page.evaluate(READ_J6_JS)
    out["of_thread_reads"] = sum(1 for c in calls if c["route"] == THREAD)
    out["held_reads"] = held_reads(calls, route=THREAD, usable_id=j6.get("usableId"), hold_ms=HOLD_MS)
    marks, click = j6["marks"], j6["marks"].get("click")
    out.update({k + "_ms": round(marks[k] - click, 1) if click is not None and k in marks else None
                for k in ("loading", "bubble", "usable")})
    out["click_epoch_ms"] = j6.get("clickEpoch")
    out["click_ops"] = j6.get("clickOps") or []
    await page.screenshot(path=str(ctx.out / "screenshots" / f"j6-{label}-settled.png"))
    if not off and out["click_ops"]:
        await _until_row(ctx.world, out["click_ops"])
    await bctx.close()


async def run(ctx) -> None:
    w = ctx.world
    await agency.seed(w)
    cs = creators_seed.seed(w, 1)
    aid = cs[0]["id"]
    by_creator = fans.seed(w, cs, CHATS)
    of_sessions.seed(w, cs)
    fake = ctx.of_wire
    fake.chats[aid] = [
        {"withUser": {"id": f["id"], "_view": "s"}, "unreadMessagesCount": 0,
         "lastMessage": {"id": 7_000_000 + i, "text": "hey", "fromUser": {"id": f["id"]}, "isFree": True,
                         "price": 0, "createdAt": f"2026-12-10T{10 + i % 10}:00:00+00:00"}}
        for i, f in enumerate(by_creator[aid][:CHATS])]
    ctx.metric("world", {"creators": 1, "chats": len(fake.chats[aid]), "unread": 0, "hold_ms": HOLD_MS})
    if not ctx.ui or not ctx.app:
        for c in REQUIRED:
            ctx.skip(c, "--no-ui: no browser")
        missing = required_missing(ctx.report.checks, REQUIRED)
        ctx.check(C_REQUIRED, not missing, missing=missing)
        return

    seeded = await chatter_seed.seed(w, ctx.owner, w.user_id, ["slop-j6"], account_ids=[[aid]])
    chatter_id = seeded[0]["chatter_id"]
    http = Http(ctx.relay, ctx.rec)
    opens: dict[str, dict] = {}
    try:
        (await http.post("/chatter/login", json={"username": seeded[0]["username"],
                                                 "password": seeded[0]["password"]})).raise_for_status()
        async with async_playwright() as pw:
            for i, label in enumerate(ORDER):
                opens[label] = await _open(ctx, pw, http, label, i, aid)
    finally:
        await http.aclose()
    (ctx.out / "j6-opens.json").write_text(json.dumps(opens, indent=1))
    ctx.metric("j6_opens", opens)

    held = opens["held"]
    base = [opens[f"on-{k}"] for k in (1, 2, 3)]
    ok, detail = budget(held, HOLD_MS)
    ctx.check(C_J6, ok and held["pre_open_threads"] == 0, budget=True, **detail,
              pre_open_threads=held["pre_open_threads"], of_thread_reads=held["of_thread_reads"])
    ctx.check(C_BASE, all(budget(b, 0)[0] for b in base), budget=True,
              opens=[{"label": b["label"], **budget(b, 0)[1]} for b in base])
    ok, detail = discriminates(base, held, held["held_reads"])
    ctx.check(C_RED, ok, **detail, held_usable_ms=held["usable_ms"])
    rows = _rows(w, [op for o in (*base, held) for op in o["click_ops"]])
    matched = {o["label"]: row_match(rows, click_ops=o["click_ops"], chatter_id=chatter_id, account_id=aid,
                                     seen_ms=o["usable_ms"], click_ms=o["click_epoch_ms"])
               for o in [*base, held]}
    ctx.check(C_ROW, all(m[0] for m in matched.values()), opens={k: m[1] for k, m in matched.items()})
    off_opens = [opens[f"off-{k}"] for k in (1, 2, 3)]
    on = [b["usable_ms"] for b in base if b["usable_ms"] is not None]
    off = [o["usable_ms"] for o in off_opens if o["usable_ms"] is not None]
    diff = median_diff(on, off)
    ctx.metric("capture_overhead", {"on_ms": on, "off_ms": off, "median_diff_ms": diff,
                                    "off_ops_logged": sum(len(o["click_ops"]) for o in off_opens),
                                    "off_errors": [o["error"] for o in off_opens if o.get("error")]})
    ctx.note(f"capture on vs off (clean cold J6 opens, report-only): median usable on {on} vs off {off}: "
             f"diff {diff if diff is None else round(diff, 1)} ms")
    missing = required_missing(ctx.report.checks, REQUIRED)
    ctx.check(C_REQUIRED, not missing, missing=missing)
