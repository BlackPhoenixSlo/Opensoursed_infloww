from __future__ import annotations

import asyncio
import json
import time

from playwright.async_api import async_playwright

from slop.actors.ui import LAUNCH_ARGS
from slop.lib.client import Http
from slop.lib.journey import (C_REQUIRED, READ_JS, THREAD, login_chatter, new_page, perf_rows, seed_world,
                              skipped_without_ui)
from slop.lib.journey_checks import budget, discriminates, held_reads, median_diff, required_missing, row_match

UI = True
APP_MODE = "prod"
OF_WIRE = True
HOLD_MS = 2_000
CHATS = 10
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
REQUIRED = (C_J6, C_BASE, C_RED, C_ROW)

NO_INGEST_JS = "window.__perfLogNoIngest = true;"


async def _until_row(w, op_ids: list[str]) -> None:
    t_end = time.time() + ROW_WAIT_S
    while time.time() < t_end:
        if any(r["phase"] in ("done", "error") for r in perf_rows(w, op_ids)):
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
    bctx, page = await new_page(ctx, browser, http, *((NO_INGEST_JS,) if off else ()))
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
        await page.wait_for_function("() => 'usable' in window.__journey.marks", timeout=OPEN_WAIT_MS)
    except Exception as e:  # noqa: BLE001 — the budget check fails on usable_ms None
        out["error"] = type(e).__name__
    finally:
        with fake.lock:
            fake.hold.pop((aid, THREAD), None)
            calls = list(fake.calls[n_calls:]) if n_calls is not None else []
    j6 = await page.evaluate(READ_JS)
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
    aid = await seed_world(ctx, CHATS, HOLD_MS)
    if skipped_without_ui(ctx, REQUIRED):
        return

    http, chatter_id = await login_chatter(ctx, aid, "slop-j6")
    opens: dict[str, dict] = {}
    try:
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
    rows = perf_rows(w, [op for o in (*base, held) for op in o["click_ops"]])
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
