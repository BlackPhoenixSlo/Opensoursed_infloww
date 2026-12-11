from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from slop.actors.ui import LAUNCH_ARGS
from slop.lib.client import Http
from slop.lib.journey import (C_REQUIRED, READ_JS, THREAD, login_chatter, new_page, perf_rows, seed_world,
                              skipped_without_ui)
from slop.lib.journey_checks import outage_row, required_missing

UI = True
APP_MODE = "prod"
OF_WIRE = True
HOLD_MS = 10_000
CHATS = 4
OPEN_WAIT_MS = 30_000
LOADING_WAIT_MS = 5_000
STORAGE_WAIT_MS = 15_000
SETTLE_S = 1.5
PRE_RELOAD_S = 20
ROW_WAIT_S = 180
ORDER = (("on", 0), ("red", 1))
END_PHASES = ("done", "error")

C_J16 = ("J16 a chat open the chatter waits on when the relay goes down, then a reload while it is down: once the "
         "relay is back the original page's endpoint (done, or error as the lower bound) is stored once with the "
         "seeded chatter + Creator, and was not stored before the relay came back")
C_RED = ("red control: the same journey with the browser outbox in memory (no IndexedDB): the reloaded page's own "
         f"v2 rows arrive but the original page's endpoint is still missing {ROW_WAIT_S} s after the relay is back")
REQUIRED = (C_J16, C_RED)

NO_IDB_JS = "Object.defineProperty(window, 'indexedDB', { value: undefined, configurable: true });"
OP_PHASES_JS = ("(op) => (window.__perfLog || []).filter((e) => e.opId === op && e.phase !== 'start')"
                ".map((e) => e.phase)")
DOC_JS = ("() => { const e = (window.__perfLog || []).find((x) => x.meta && x.meta.docId); "
          "return e ? e.meta.docId : null; }")
STORAGE_JS = """() => {
  const e = (window.__perfLog || []).find((x) => x.kind === 'capture.stats' && x.meta && x.meta.storage);
  return e ? e.meta.storage : null; }"""


def _ends(rows: list[dict]) -> int:
    return sum(1 for r in rows if r["phase"] in END_PHASES)


def _doc_rows(w, doc_id: str | None) -> int:
    if not doc_id:
        return 0
    con = w.sql()
    try:
        return con.execute("SELECT COUNT(*) FROM perf_events WHERE doc_id = ? AND v = 2", (doc_id,)).fetchone()[0]
    finally:
        con.close()


async def _journey(ctx, pw, http: Http, label: str, row: int, aid: str) -> tuple[dict, dict]:
    out: dict = {"label": label, "row": row, "click_ops": None, "loading_ms": None, "ended_before_outage": None,
                 "end_before_reload": [], "reload_ok": False, "storage": None, "ends_before_up": None,
                 "relay_down_s": None, "land_s": None, "sentinel_s": None, "sentinel_rows": 0, "observed_s": None}
    ids: dict = {"op": None, "orig_doc": None, "new_doc": None}
    browser = await pw.chromium.launch(args=LAUNCH_ARGS)
    t: dict = {}
    try:
        await _drive(ctx, browser, http, out, ids, t, aid, label == "red")
    except Exception as e:  # noqa: BLE001 — the row checks fail on the missing marks
        out["error"] = type(e).__name__
    finally:
        with ctx.of_wire.lock:
            ctx.of_wire.hold.pop((aid, THREAD), None)
        if "down" in t and "up" not in t:
            await asyncio.to_thread(ctx.stack.start_relay)
        await browser.close()
    return out, ids


async def _drive(ctx, browser, http: Http, out: dict, ids: dict, t: dict, aid: str, red: bool) -> None:
    fake, w, label, row = ctx.of_wire, ctx.world, out["label"], out["row"]
    bctx, page = await new_page(ctx, browser, http, *((NO_IDB_JS,) if red else ()))
    await page.goto(f"{ctx.app}/messages-pro", wait_until="domcontentloaded")
    rows = page.locator("[data-chat-row]")
    await rows.nth(row).wait_for(timeout=OPEN_WAIT_MS)
    await asyncio.sleep(SETTLE_S)
    ids["orig_doc"] = await page.evaluate(DOC_JS)
    await page.wait_for_function(f"({STORAGE_JS})() !== null", timeout=STORAGE_WAIT_MS)
    out["storage"] = await page.evaluate(STORAGE_JS)
    with fake.lock:
        fake.hold[(aid, THREAD)] = [HOLD_MS / 1000] * 20
    await rows.nth(row).click()
    await page.wait_for_function("() => 'loading' in window.__journey.marks", timeout=LOADING_WAIT_MS)
    seen = await page.evaluate(READ_JS)
    marks = seen["marks"]
    out["loading_ms"] = round(marks["loading"] - marks["click"], 1)
    ops = seen.get("clickOps") or []
    out["click_ops"] = len(ops)
    if len(ops) != 1:
        return
    op = ids["op"] = ops[0]
    out["ended_before_outage"] = bool(await page.evaluate(OP_PHASES_JS, op))
    t["down"] = time.time()
    await asyncio.to_thread(ctx.stack.crash_relay)
    await page.screenshot(path=str(ctx.out / "screenshots" / f"j16-{label}-trigger.png"))
    t_end = time.time() + PRE_RELOAD_S
    while time.time() < t_end and not await page.evaluate(OP_PHASES_JS, op):
        await asyncio.sleep(0.5)
    out["end_before_reload"] = await page.evaluate(OP_PHASES_JS, op)
    await page.reload(wait_until="domcontentloaded")
    await page.wait_for_function(f"({DOC_JS})() !== null", timeout=OPEN_WAIT_MS)
    ids["new_doc"] = await page.evaluate(DOC_JS)
    out["reload_ok"] = (urlsplit(page.url).path == "/messages-pro" and ids["new_doc"] is not None
                        and ids["new_doc"] != ids["orig_doc"])
    out["ends_before_up"] = _ends(perf_rows(w, [op]))
    with fake.lock:
        fake.hold.pop((aid, THREAD), None)
    await asyncio.to_thread(ctx.stack.start_relay)
    t["up"] = time.time()
    if red:
        retry = page.locator("[data-auth-unreachable]").get_by_role("button", name="Retry")
        if await retry.count():
            await retry.first.click()
    out["relay_down_s"] = round(t["up"] - t["down"], 1)
    t_end = t["up"] + ROW_WAIT_S
    while time.time() < t_end:
        now = time.time()
        if out["land_s"] is None and _ends(perf_rows(w, [op])):
            out["land_s"] = round(now - t["up"], 1)
        if out["sentinel_s"] is None and _doc_rows(w, ids["new_doc"]):
            out["sentinel_s"] = round(now - t["up"], 1)
        if out["sentinel_s"] is not None and out["land_s"] is not None:
            break
        await asyncio.sleep(1)
    out["observed_s"] = round(time.time() - t["up"], 1)
    out["sentinel_rows"] = _doc_rows(w, ids["new_doc"])
    await page.screenshot(path=str(ctx.out / "screenshots" / f"j16-{label}-settled.png"))
    await bctx.close()


def _setup_ok(r: dict, storage: str) -> bool:
    return (r["click_ops"] == 1 and r["ended_before_outage"] is False and bool(r["end_before_reload"])
            and r["reload_ok"] and r["storage"] == storage and r["ends_before_up"] == 0)


async def run(ctx) -> None:
    w = ctx.world
    aid = await seed_world(ctx, CHATS, HOLD_MS)
    if skipped_without_ui(ctx, REQUIRED):
        return

    http, chatter_id = await login_chatter(ctx, aid, "slop-j16")
    runs: dict[str, dict] = {}
    found: dict[str, dict] = {}
    try:
        async with async_playwright() as pw:
            for label, row in ORDER:
                runs[label], found[label] = await _journey(ctx, pw, http, label, row, aid)
    finally:
        await http.aclose()
    for label, r in runs.items():
        op = found[label]["op"]
        r["check"] = (outage_row(perf_rows(w, [op]), op_id=op, chatter_id=chatter_id, account_id=aid,
                                 doc_id=found[label]["orig_doc"]) if op else (False, {"why": "no click op"}))
    (ctx.out / "j16-journeys.json").write_text(json.dumps(runs, indent=1, default=str))
    ctx.metric("j16_journeys", runs)

    on, red = runs["on"], runs["red"]
    ok, detail = on["check"]
    setup = _setup_ok(on, "idb")
    ctx.check(C_J16, ok and setup, **detail, setup_ok=setup,
              **{k: on[k] for k in ("click_ops", "ended_before_outage", "end_before_reload", "reload_ok", "storage",
                                    "ends_before_up", "loading_ms", "land_s", "error") if k in on})
    ctx.metric("j16_land", {"land_s": on["land_s"], "sentinel_s": on["sentinel_s"],
                            "relay_down_s": on["relay_down_s"]})
    ctx.note(f"J16 report-only: the outage wait's row landed {on['land_s']} s after the relay was back "
             f"(relay down {on['relay_down_s']} s)")
    red_ok, red_detail = red["check"]
    red_setup = (_setup_ok(red, "memory") and red["sentinel_rows"] > 0
                 and red["observed_s"] is not None and red["observed_s"] >= ROW_WAIT_S)
    lost = not red_ok and red_detail.get("why") in ("missing", "no end")
    ctx.check(C_RED, red_setup and lost, setup_ok=red_setup, row_check=red_detail,
              **{k: red[k] for k in ("click_ops", "end_before_reload", "reload_ok", "storage", "ends_before_up",
                                     "sentinel_rows", "observed_s", "error") if k in red})
    missing = required_missing(ctx.report.checks, REQUIRED)
    ctx.check(C_REQUIRED, not missing, missing=missing)
