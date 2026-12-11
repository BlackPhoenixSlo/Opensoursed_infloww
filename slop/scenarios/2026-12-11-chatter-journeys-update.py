from __future__ import annotations

import asyncio
import contextlib
import json
import re
import threading
import time
import urllib.request
from datetime import timedelta
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from slop.actors.ui import LAUNCH_ARGS
from slop.lib.client import Http
from slop.lib.journey import C_REQUIRED, login_chatter, new_page, perf_rows, seed_world, skipped_without_ui
from slop.lib.journey_checks import blocked_match, recovery_match, required_missing, send_unconfirmed, update_budget
from slop.seed import ts

UI = True
APP_MODE = "prod"
OF_WIRE = True
RUNS = 3
CHATS = 2
PICK = 9300
PRICE = "10"
NOTICE_S = 4
DOWN_S = 4
WAIT_MS = 60_000
BANNER_S = 45
ROW_S = 120
RELOAD_S = 20
ADOPT_S = 75
FETCH_MS = 120_000
INPUT = 'Press "/" + keyword to quickly search scripts'
DRAFT = "slop j12 draft"
SCRIPT = "slopj12"
STEPS = ("slop j12 step one", "slop j12 step two", "slop j12 step three")
AGAIN_B = "slop j12 resend"
PROBE_A, PROBE_B = "slop j12 probe down", "slop j12 probe back"
HASH_KIND = "thumb/md5+dhash8+ahash8"
BANNER = "[data-updating-banner]"
FAILED = re.compile(r"not confirmed|retry")
UNCONFIRMED = "not confirmed"
RETRY = re.compile("retry")
RECOVERY = "update.recovery"
KINDS = (RECOVERY, "wait.send.blocked", "wait.script.blocked", "chat.send")
SEEN_JS = ("(ks) => (window.__perfLog || []).filter((e) => ks.includes(e.kind) || e.kind.startsWith('wait.update'))"
           ".map((e) => e.kind + ':' + e.phase)")
DOC_JS = ("() => { const e = (window.__perfLog || []).find((x) => x.meta && x.meta.docId); "
          "return e ? e.meta.docId : null; }")

C_A = [f"J12a b{i}: draft + PPV pick unsent across notice + stop/start → update.recovery's draftKept, attachKept and "
       "sendsRefused equal the screen (composer kept text, media and price, then one OF POST carried them); a probe "
       "tab's stored blockedMs and fgMs equal its refused → accepted sends" for i in range(1, RUNS + 1)]
C_A_RED = ("J12a red: Enter pressed while the relay is down → its stored row matches its own screen and FAILs on "
           "draftKept against the baseline's screen")
C_A_BUDGET = ("J12a budget: a probe send refused while down, the banner shown then gone ≤ 10 s after the relay is "
              "back, blocked (refused → accepted) ≤ 5 min, one OF POST (every baseline)")
C_B = [f"J12b b{i}: a script step picked via / and sent, held at OF's wire when the relay stops, then the chatter "
       "resends while it is down (the bubble shows no Retry) → stored: the held send unconfirmed, the resend refused "
       "as updating, no retry op, sendsRefused equals the red bubbles, scriptPlaceKept equals the screen (loaded step "
       "+ Next-in cursor), one OF POST"
       for i in range(1, RUNS + 1)]
C_B_RED = ("J12b red: the send released before the stop → its rows match its own screen and FAIL on \"confirmed\" "
           "against the baseline's screen")
C_S_RED = ("J12b script red: the same red leg (step confirmed before the stop, plain resend refused) → its row "
           "matches its own screen and FAILs on scriptPlaceKept against the baseline's screen")
C_RELOAD = ("J12 reload mid-episode, relay back but not settled → no update.recovery before the reload, then "
            "stored once for the old document (unload send or the next document's outbox adoption)")
REQUIRED = (*C_A, C_A_RED, *C_B, C_B_RED, C_S_RED, C_RELOAD)


def _bits(i: int, k: int) -> str:
    return f"{(k * (i + 1)) & 0xFFFFFFFFFFFFFFFF:016x}"


def _seed_picks(w, aid: str) -> None:
    con = w.sql()
    with con:
        con.executemany("INSERT OR REPLACE INTO vault_items (account_id, media_id, kind, tags, send_count,"
                        " created_at, content_hash, content_hash_kind, updated_at)"
                        " VALUES (?, ?, 'photo', '[]', 0, ?, ?, ?, ?)",
                        [(aid, PICK + i, ts(w.now - timedelta(days=3)),
                          f"{f'{i:x}' * 32}:{_bits(i, 0x9E3779B97F4A7C15)}:{_bits(i, 0xC2B2AE3D27D4EB4F)}", HASH_KIND,
                          ts(w.now)) for i in range(RUNS + 1)])
        started = w.now - timedelta(hours=2)
        con.execute("INSERT INTO vault_cache_runs(account_id, status, phase, total_seen, upserted, pages_done,"
                    " started_at, finished_at) VALUES (?,?,?,?,?,?,?,?)",
                    (aid, "done", "done", RUNS + 1, RUNS + 1, 1, ts(started), ts(started + timedelta(minutes=2))))
    con.close()


def _seed_script(w, aid: str) -> None:
    con = w.sql()
    with con:
        con.executemany("INSERT INTO saved_replies(account_id, title, text, price_cents, locked_text, media_json,"
                        " tagged_users_json, previews_json, script_id, script_step, created_at, updated_at)"
                        " VALUES (?,?,?,0,0,'[]','[]','[]',?,?,?,?)",
                        [(aid, str(k), text, SCRIPT, k, ts(w.now), ts(w.now)) for k, text in enumerate(STEPS, 1)])
    con.close()


def _last_id(w) -> int:
    con = w.sql()
    try:
        return con.execute("SELECT COALESCE(MAX(id), 0) FROM perf_events").fetchone()[0]
    finally:
        con.close()


def _notice(ctx) -> None:
    req = urllib.request.Request(f"{ctx.relay}/_local/deploy-notice", data=json.dumps({"in_s": NOTICE_S}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


# While the relay is down: Next's rewrites answer a bare 500, production's edge a 502.
async def _edge(page, st: dict) -> None:
    async def gone(route):
        st["pings"] += urlsplit(route.request.url).path == "/livez"
        await route.fulfill(status=502, body="Bad Gateway", content_type="text/plain")

    async def fn(route):
        if "text/event-stream" in (route.request.headers.get("accept") or ""):
            return await route.continue_()
        try:
            resp = await route.fetch(timeout=FETCH_MS)
        except Exception:  # noqa: BLE001 — a cut proxy answer is the edge's 502 while the relay is down
            return await (gone(route) if st["down"] else route.abort())
        if st["down"] and resp.status == 500 and (await resp.text()).strip() == "Internal Server Error":
            return await gone(route)
        await route.fulfill(response=resp)
    await page.route(lambda u: (p := urlsplit(u).path).startswith("/api/") or p == "/livez", fn)


async def _until(pred, limit: float, step: float = 0.25) -> float | None:
    t = time.monotonic()
    while time.monotonic() - t < limit:
        if await pred():
            return round(time.monotonic() - t, 2)
        await asyncio.sleep(step)
    return None


def _wire(ctx, aid: str, fan: int, n0: int) -> list[dict]:
    with ctx.of_wire.lock:
        return [m for m in ctx.of_wire.sends.get(aid, [])[n0:] if m["fan_id"] == fan]


async def _announce(ctx, *pages) -> None:
    await asyncio.to_thread(_notice, ctx)
    for page in pages:
        await page.locator('[data-deploy-notice="pre"]').wait_for(timeout=WAIT_MS)
        await page.get_by_role("button", name="OK", exact=True).click(timeout=10_000)
    await asyncio.sleep(NOTICE_S + 1)


async def _doc(page) -> str:
    got = None

    async def logged() -> bool:
        nonlocal got
        got = await page.evaluate(DOC_JS)
        return got is not None
    if await _until(logged, 15) is None:
        raise RuntimeError("no docId")
    return got


async def _banner(page) -> bool:
    return await page.locator(BANNER).count() > 0


async def _no_banner(page) -> bool:
    return await page.locator(BANNER).count() == 0


def _recovered(rows: list[dict]) -> bool:
    return any(r["kind"] == "update.recovery" for r in rows)


async def _await_rows(ctx, mark: int, out: dict, *docs: tuple) -> list[list[dict]]:
    got: list[list[dict]] = []

    async def landed() -> bool:
        nonlocal got
        rows = perf_rows(ctx.world, None, KINDS, since_id=mark)
        got = [[r for r in rows if r["doc_id"] == doc] for _, doc in docs]
        return all(_recovered(g) for g in got)
    out["rows_land_s"] = await _until(landed, ROW_S, 1.0)
    out["page_kinds"] = sorted(set(await docs[0][0].evaluate(SEEN_JS, list(KINDS))))
    out["row_kinds"] = sorted({f"{r['kind']}:{r['phase']}" for r in got[0]})
    return got


async def _j12a(ctx, browser, http: Http, aid: str, fans: list[int], label: str, press: bool, pick: int) -> dict:
    fan, st, out = fans[0], {"down": False, "pings": 0}, {"label": label}
    bctx, page = await new_page(ctx, browser, http)
    pctx = probe = None
    try:
        await _edge(page, st)
        await page.goto(f"{ctx.app}/messages-pro/{aid}/{fan}", wait_until="domcontentloaded")
        out["at"] = "vault"
        box = page.get_by_placeholder(INPUT, exact=True)
        await box.wait_for(timeout=WAIT_MS)
        vault = page.get_by_role("button", name="Vault", exact=True)
        tile = page.locator(f"[data-tile-id='{pick}']").first
        await vault.click(timeout=10_000)
        out["at"] = "tile"
        if await _until(lambda: _count(tile), 10) is None:
            await vault.click(timeout=10_000)
        await tile.click(timeout=WAIT_MS)
        out["at"] = "attach"
        await page.get_by_role("button", name=re.compile(r"^Attach")).last.click(timeout=10_000)
        out["at"] = "price"
        price = page.get_by_role("textbox", name="PPV price").first
        media = page.get_by_role("button", name="Remove attachment", exact=True)
        await price.fill(PRICE)
        await box.fill(DRAFT)
        if not press:
            out["at"] = "probe"
            pctx, probe = await new_page(ctx, browser, http)
            await _edge(probe, st)
            await probe.goto(f"{ctx.app}/messages-pro/{aid}/{fans[1]}", wait_until="domcontentloaded")
            pbox = probe.get_by_placeholder(INPUT, exact=True)
            await pbox.wait_for(timeout=WAIT_MS)
        docs = [(page, await _doc(page))] + ([(probe, await _doc(probe))] if probe else [])
        mark, n0 = _last_id(ctx.world), len(ctx.of_wire.sends.get(aid, []))
        out["at"] = "notice"
        await _announce(ctx, *(p for p, _ in docs))
        st["down"] = True
        await asyncio.to_thread(ctx.stack.stop_relay)
        out["banner_up_s"] = await _until(lambda: _banner(page), BANNER_S)
        out["updating_s"] = await _until(lambda: _pinged(st), BANNER_S)
        await page.screenshot(path=str(ctx.out / "screenshots" / f"j12a-{label}-trigger.png"))
        t_refused = None
        if press:
            await box.press("Enter")
            await _until(lambda: _count(page.get_by_text(FAILED)), 30)
        else:
            await pbox.fill(PROBE_A)
            await pbox.press("Enter")
            if await _until(lambda: _count(probe.get_by_text(UNCONFIRMED, exact=True)), 30) is not None:
                t_refused = time.monotonic()
        out["probe_refused"] = t_refused is not None
        out["refused_seen"] = await page.get_by_text(FAILED).count()
        await asyncio.sleep(DOWN_S)
        await asyncio.to_thread(ctx.stack.start_relay)
        st["down"] = False
        out["banner_gone_s"] = await _until(lambda: _no_banner(page), BANNER_S)
        box_kept = await box.input_value() == DRAFT
        price_kept = await price.count() > 0 and await price.input_value() == PRICE
        out["box_kept"], out["price_kept"], out["media_kept"] = box_kept, price_kept, await media.count() == 1
        if probe:
            out["at"] = "probe send"
            await pbox.fill(PROBE_B)
            await pbox.press("Enter")
            if await _until(lambda: _has(_wire(ctx, aid, fans[1], n0)), 30) is not None and t_refused is not None:
                out["blocked_ms"] = round((time.monotonic() - t_refused) * 1000)
        sent: list[dict] = []
        if not press and box_kept:
            await box.press("Enter")
            await _until(lambda: _has(_wire(ctx, aid, fan, n0)), 30)
            sent = _wire(ctx, aid, fan, n0)
        body = (sent[0].get("body") or {}) if sent else {}
        out["sent_draft"] = bool(sent) and DRAFT in (body.get("text") or "")
        out["sent_attach"] = bool(sent) and body.get("price") == int(PRICE) and body.get("mediaFiles") == [pick]
        await asyncio.sleep(2)
        await page.screenshot(path=str(ctx.out / "screenshots" / f"j12a-{label}-settled.png"))
        out["of_posts"] = len(_wire(ctx, aid, fan, n0))
        out["screen"] = {"draft_kept": box_kept or out["sent_draft"],
                         "attach_kept": (out["media_kept"] and price_kept) or out["sent_attach"],
                         "refused": out["refused_seen"]}
        out["at"] = "rows"
        got = await _await_rows(ctx, mark, out, *docs)
        out["rows"] = got[0]
        if probe:
            out["probe_rows"], out["probe_row_kinds"] = got[1], sorted({f"{r['kind']}:{r['phase']}" for r in got[1]})
    except Exception as e:  # noqa: BLE001 — the checks fail on the missing marks
        out["error"] = type(e).__name__
        with contextlib.suppress(Exception):
            await page.screenshot(path=str(ctx.out / "screenshots" / f"j12a-{label}-error.png"))
    finally:
        if st["down"]:
            await asyncio.to_thread(ctx.stack.start_relay)
        if pctx:
            await pctx.close()
        await bctx.close()
    return out


async def _pinged(st: dict) -> bool:
    return st["pings"] > 0


async def _count(loc) -> bool:
    return await loc.count() > 0


async def _has(xs) -> bool:
    return bool(xs)


async def _j12b(ctx, browser, http: Http, aid: str, fan: int, label: str, early: bool) -> dict:
    st, out = {"down": False, "pings": 0}, {"label": label}
    bctx, page = await new_page(ctx, browser, http)
    hold = (threading.Event(), threading.Event())
    path = f"/api2/v2/chats/{fan}/messages"
    try:
        await _edge(page, st)
        await page.goto(f"{ctx.app}/messages-pro/{aid}/{fan}", wait_until="domcontentloaded")
        box = page.get_by_placeholder(INPUT, exact=True)
        await box.wait_for(timeout=WAIT_MS)
        await _pick_step(page, box)
        await _announce(ctx, page)
        doc = await _doc(page)
        mark, n0 = _last_id(ctx.world), len(ctx.of_wire.sends.get(aid, []))
        with ctx.of_wire.lock:
            ctx.of_wire.hold_response[(aid, path)] = hold
        pre = await _place(page, box)
        await box.press("Enter")
        out["held"] = await asyncio.to_thread(hold[0].wait, 30)
        if early:
            hold[1].set()
            await asyncio.sleep(3)
        st["down"] = True
        await page.screenshot(path=str(ctx.out / "screenshots" / f"j12b-{label}-trigger.png"))
        await asyncio.to_thread(ctx.stack.stop_relay, 0, 5.0)
        hold[1].set()
        out["banner_up_s"] = await _until(lambda: _banner(page), BANNER_S)
        out["updating_s"] = await _until(lambda: _pinged(st), BANNER_S)
        unconfirmed = page.get_by_text(UNCONFIRMED, exact=True)
        await _until(lambda: _count(unconfirmed), 10)
        before = await unconfirmed.count()
        out["retry_shown"] = await page.get_by_role("button", name=RETRY).count() > 0
        await box.fill(AGAIN_B)
        pre_resend = await _place(page, box)
        await box.press("Enter")
        await _until(lambda: _more(unconfirmed, before), 30)
        after = await unconfirmed.count()
        await asyncio.to_thread(ctx.stack.start_relay)
        st["down"] = False
        out["banner_gone_s"] = await _until(lambda: _no_banner(page), BANNER_S)
        await asyncio.sleep(3)
        await page.screenshot(path=str(ctx.out / "screenshots" / f"j12b-{label}-settled.png"))
        out["of_posts"] = len(_wire(ctx, aid, fan, n0))
        out["unconfirmed_bubbles"] = after
        out["rows"] = (await _await_rows(ctx, mark, out, (page, doc)))[0]
        place0, place1 = pre if before > 0 else pre_resend, await _place(page, box)
        out["next_steps"], out["step_loaded"] = len(place1[1]), [place0[0] is not None, place1[0] is not None]
        out["screen"] = {"unconfirmed": before > 0, "retry_refused": after == before + 1 and out["of_posts"] == 1,
                         "refused": after, "script_place_kept": place0 == place1}
    except Exception as e:  # noqa: BLE001
        out["error"] = type(e).__name__
    finally:
        hold[1].set()
        with ctx.of_wire.lock:
            ctx.of_wire.hold_response.pop((aid, path), None)
        if st["down"]:
            await asyncio.to_thread(ctx.stack.start_relay)
        await bctx.close()
    return out


async def _pick_step(page, box) -> None:
    await box.fill(f"/{SCRIPT}")
    await page.get_by_role("dialog", name="Scripts").wait_for(timeout=30_000)
    await box.press("Enter")
    await page.wait_for_function("(t) => [...document.querySelectorAll('textarea')].some((e) => e.value === t)",
                                 arg=STEPS[0], timeout=15_000)


async def _place(page, box) -> tuple:
    text = await box.input_value()
    nexts = await page.locator("span", has_text=f"Next in “{SCRIPT}”").all_inner_texts()
    return (STEPS.index(text) if text in STEPS else None, tuple(nexts))


async def _more(loc, n: int) -> bool:
    return await loc.count() > n


async def _reload(ctx, browser, http: Http, aid: str, fan: int) -> dict:
    st, out = {"down": False, "pings": 0}, {"label": "reload"}
    bctx, page = await new_page(ctx, browser, http)
    try:
        await _edge(page, st)
        await page.goto(f"{ctx.app}/messages-pro/{aid}/{fan}", wait_until="domcontentloaded")
        await page.get_by_placeholder(INPUT, exact=True).wait_for(timeout=WAIT_MS)
        doc = await _doc(page)
        mark = _last_id(ctx.world)
        await _announce(ctx, page)
        st["down"] = True
        await asyncio.to_thread(ctx.stack.stop_relay)
        out["updating_s"] = await _until(lambda: _pinged(st), BANNER_S)
        await asyncio.to_thread(ctx.stack.start_relay)
        st["down"] = False
        out["banner_gone_s"] = await _until(lambda: _no_banner(page), BANNER_S)
        out["before_reload"] = (await page.evaluate(SEEN_JS, [RECOVERY])).count(f"{RECOVERY}:done")
        reloaded = time.monotonic()
        await page.reload(wait_until="domcontentloaded")
        got: list[dict] = []

        async def landed() -> bool:
            nonlocal got
            got = [r for r in perf_rows(ctx.world, None, (RECOVERY,), since_id=mark) if r["doc_id"] == doc]
            return bool(got)
        out["land_s"] = await _until(landed, RELOAD_S, 1.0)
        await asyncio.sleep(max(0.0, ADOPT_S - (time.monotonic() - reloaded)))
        await landed()
        out["stored"] = len(got)
    except Exception as e:  # noqa: BLE001
        out["error"] = type(e).__name__
    finally:
        if st["down"]:
            await asyncio.to_thread(ctx.stack.start_relay)
        await bctx.close()
    return out


def _a_match(r: dict, screen: dict, cid, aid: str) -> tuple[bool, dict]:
    if "rows" not in r:
        return False, {"why": "no rows", "error": r.get("error")}
    return recovery_match(r["rows"], chatter_id=cid, account_id=aid, screen=screen)


def _b_match(r: dict, screen: dict, cid, aid: str) -> tuple[bool, dict]:
    if "rows" not in r:
        return False, {"why": "no rows", "error": r.get("error")}
    if not r.get("held"):
        return False, {"why": "not held"}
    if r.get("retry_shown"):
        return False, {"why": "retry shown"}
    ok, d = send_unconfirmed(r["rows"], chatter_id=cid, account_id=aid,
                             screen={k: screen[k] for k in ("unconfirmed", "retry_refused")})
    if not ok:
        return ok, d
    return recovery_match(r["rows"], chatter_id=cid, account_id=aid,
                          screen={k: screen[k] for k in ("refused", "script_place_kept")})


def _public(r: dict) -> dict:
    return {k: v for k, v in r.items() if k not in ("rows", "probe_rows")}


async def run(ctx) -> None:
    w = ctx.world
    aid = await seed_world(ctx, CHATS, 0)
    _seed_script(w, aid)
    if skipped_without_ui(ctx, REQUIRED):
        return
    fans = [int(c["withUser"]["id"]) for c in ctx.of_wire.chats[aid]]
    http, cid = await login_chatter(ctx, aid, "slop-j12")
    a_runs: list[dict] = []
    b_runs: list[dict] = []
    a_red = b_red = reload = {}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(args=LAUNCH_ARGS)
            try:
                for i in range(1, RUNS + 1):
                    _seed_picks(w, aid)
                    a_runs.append(await _j12a(ctx, browser, http, aid, fans, f"b{i}", press=False, pick=PICK + i))
                _seed_picks(w, aid)
                a_red = await _j12a(ctx, browser, http, aid, fans, "red", press=True, pick=PICK)
                for i in range(1, RUNS + 1):
                    b_runs.append(await _j12b(ctx, browser, http, aid, fans[1], f"b{i}", early=False))
                b_red = await _j12b(ctx, browser, http, aid, fans[1], "red", early=True)
                reload = await _reload(ctx, browser, http, aid, fans[0])
            finally:
                await browser.close()
    finally:
        await http.aclose()
    (ctx.out / "j12-journeys.json").write_text(json.dumps(
        {"a": [_public(r) for r in a_runs], "a_red": _public(a_red), "b": [_public(r) for r in b_runs],
         "b_red": _public(b_red), "reload": reload}, indent=1, default=str))

    for name, r in zip(C_A, a_runs):
        ok, d = _a_match(r, r.get("screen") or {}, cid, aid) if r.get("screen") else (False, {"why": "no screen"})
        bok, bd = (blocked_match(r["probe_rows"], chatter_id=cid, account_id=aid, harness_ms=r.get("blocked_ms"))
                   if "probe_rows" in r else (False, {"why": "no probe rows"}))
        ctx.check(name, ok and bok, kept=d, blocked=bd, screen=r.get("screen"), error=r.get("error"), at=r.get("at"))
    base_a = next((r["screen"] for r in a_runs if r.get("screen")), None)
    own = _a_match(a_red, a_red["screen"], cid, aid) if a_red.get("screen") else (False, {"why": "no screen"})
    cross = _a_match(a_red, base_a, cid, aid) if base_a and a_red.get("screen") else (True, {})
    ctx.check(C_A_RED, own[0] and not cross[0] and cross[1].get("why") == "draftKept", own=own[1], cross=cross[1],
              screen=a_red.get("screen"), error=a_red.get("error"))
    budgets = [update_budget(banner_up_s=r.get("banner_up_s"), banner_gone_s=r.get("banner_gone_s"),
                             blocked_ms=r.get("blocked_ms"), refused=bool(r.get("probe_refused")),
                             of_posts=r.get("of_posts", 0)) for r in a_runs]
    within = len(budgets) == RUNS and all(b[0] for b in budgets)
    ctx.metric("j12a_budget", {"within": within, "runs": [b[1] for b in budgets]})
    ctx.note(f"{C_A_BUDGET} (report-only): {'within' if within else 'MISSED'}; banner gone "
             f"{[b[1]['banner_gone_s'] for b in budgets]} s, blocked {[b[1]['blocked_ms'] for b in budgets]} ms, "
             f"OF POSTs {[b[1]['of_posts'] for b in budgets]}")

    for name, r in zip(C_B, b_runs):
        ok, d = _b_match(r, r["screen"], cid, aid) if r.get("screen") else (False, {"why": "no screen"})
        ctx.check(name, ok, match=d, screen=r.get("screen"), error=r.get("error"), next_steps=r.get("next_steps"),
                  step_loaded=r.get("step_loaded"))
    base_b = next((r["screen"] for r in b_runs if r.get("screen")), None)
    own_b = _b_match(b_red, b_red["screen"], cid, aid)[0] if b_red.get("screen") else False
    if b_red.get("rows") is not None and base_b:
        cross_b = send_unconfirmed(b_red["rows"], chatter_id=cid, account_id=aid,
                                   screen={k: base_b[k] for k in ("unconfirmed", "retry_refused")})
    else:
        cross_b = (True, {})
    ctx.check(C_B_RED, own_b and not cross_b[0] and cross_b[1].get("why") == "confirmed", own_ok=own_b,
              cross=cross_b[1], screen=b_red.get("screen"), error=b_red.get("error"))

    if b_red.get("rows") is not None and base_b:
        cross_s = recovery_match(b_red["rows"], chatter_id=cid, account_id=aid,
                                 screen={"refused": b_red["screen"]["refused"],
                                         "script_place_kept": base_b["script_place_kept"]})
    else:
        cross_s = (True, {})
    ctx.check(C_S_RED, own_b and not cross_s[0] and cross_s[1].get("why") == "scriptPlaceKept", own_ok=own_b,
              cross=cross_s[1], screen=b_red.get("screen"), error=b_red.get("error"))
    land = {"a": [r.get("rows_land_s") for r in a_runs], "a_red": a_red.get("rows_land_s"),
            "b": [r.get("rows_land_s") for r in b_runs], "b_red": b_red.get("rows_land_s"),
            "reload": reload.get("land_s")}
    ctx.metric("j12_rows_land_s", land)
    ctx.note(f"J12 rows land (s from wait start; None = not within {ROW_S} s): {land}")

    ctx.metric("j12_reload", reload)
    ctx.check(C_RELOAD, reload.get("before_reload") == 0 and reload.get("stored") == 1, stored=reload.get("stored"),
              before_reload=reload.get("before_reload"), land_s=reload.get("land_s"), error=reload.get("error"))
    missing = required_missing(ctx.report.checks, REQUIRED)
    ctx.check(C_REQUIRED, not missing, missing=missing)
