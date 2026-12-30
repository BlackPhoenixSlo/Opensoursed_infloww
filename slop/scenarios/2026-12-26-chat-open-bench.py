from __future__ import annotations

import asyncio
import json
import os
import re
import statistics
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright

from slop.actors import manager
from slop.actors.ui import LAUNCH_ARGS, track
from slop.lib.cli import load as load_scenario
from slop.lib.img_relay import arm_run
from slop.lib.net import Meter, emulate
from slop.lib.slow_connections_metrics import reqs as _reqs, thread_reads as _thread_reads
from slop.lib.wan import NGHTTPX, WanEdge
from slop.seed import agency, chat_media, fans, of_sessions, threads
from slop.seed import creators as creators_seed

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test", "OF_CALL_STATS_FLUSH_S": "1"}
OF_WIRE = True
CREATORS = 13
OF_MS = 300
CDN_MS = 50
DRAIN_MS = 3_000
PEEK_ID = "9223372036854775807"
WARM_READ = re.compile(r"^/api/of/v2/chats/\d+/messages\?.*\bpeek=1\b")
LIVE_OF_MSG_1 = 8_999_000_001
LIVE_OF_MSG_2 = 8_999_000_002

_SLOW = load_scenario(Path(__file__).with_name("2026-11-05-slow-connections.py"))

PROBE_JS = r"""(() => {
  try { performance.setResourceTimingBufferSize(5000); } catch (e) {}
  const B = window.__bench = {
    marks: {},
    longTasks: [],
    seedTarget: null,
    ofTarget: null,
    reset(seedTarget, ofTarget) {
      B.marks = {};
      B.longTasks = [];
      B.seedTarget = seedTarget || null;
      B.ofTarget = ofTarget || null;
      B.t0 = performance.now();
    },
    t0: 0,
  };
  const mark = (k) => {
    if (!(k in B.marks)) B.marks[k] = Math.round(performance.now() - B.t0);
  };
  try {
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) {
        if (e.startTime >= B.t0) B.longTasks.push([Math.round(e.startTime - B.t0), Math.round(e.duration)]);
      }
    }).observe({ type: "longtask", buffered: true });
  } catch (e) {}
  let queued = false;
  const check = () => {
    queued = false;
    const seen = (el) => !!el && (el.checkVisibility ? el.checkVisibility() : el.getClientRects().length > 0);
    const boot = document.querySelector("[data-boot-skeleton]");
    if (seen(boot) || seen(document.querySelector("main"))) requestAnimationFrame(() => mark("frame"));
    if (document.querySelector("[data-chat-row]")) requestAnimationFrame(() => mark("first_row"));
    const seedSel = B.seedTarget ? `[data-msg-id="${B.seedTarget}"]` : "[data-msg-id]";
    if (document.querySelector(seedSel)) requestAnimationFrame(() => mark("first_bubble"));
    if (B.ofTarget && document.querySelector(`[data-msg-id="${B.ofTarget}"]`)) {
      requestAnimationFrame(() => mark("of_bubble"));
    }
  };
  new MutationObserver(() => {
    if (!queued) {
      queued = true;
      queueMicrotask(check);
    }
  }).observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  B.rowStates = [];
  let last = null;
  const sample = () => {
    const shown = (q) => [...document.querySelectorAll(q)].find((el) => el.getClientRects().length > 0);
    const live = shown("[data-chat-row]");
    const row = live || shown("[data-boot-row]");
    const state = live ? "live" : row ? "boot" : shown('[aria-label="Loading conversations"]') ? "grey" : "none";
    if (state !== last) {
      const r = row && row.getBoundingClientRect();
      B.rowStates.push([Math.round(performance.now()), state, r && Math.round(r.top), r && Math.round(r.height), row && row.innerText.replace(/\s+/g, " ").slice(0, 60)]);
      if (row) mark("named_row");
      last = state;
    }
    if (performance.now() < 15000) requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
})();"""

COLLECT_JS = r"""() => {
  const nav = performance.getEntriesByType("navigation")[0] || {};
  const paint = Object.fromEntries(performance.getEntriesByType("paint").map((e) => [e.name, Math.round(e.startTime)]));
  const perfLog = Array.isArray(window.__perfLog) ? window.__perfLog : [];
  return {
    origin: performance.timeOrigin,
    now: performance.now(),
    marks: { ...window.__bench.marks },
    longTasks: window.__bench.longTasks.slice(),
    rowStates: window.__bench.rowStates.slice(),
    nav: {
      ttfb: nav.responseStart ? Math.round(nav.responseStart) : null,
      htmlEnd: nav.responseEnd ? Math.round(nav.responseEnd) : null,
      dcl: nav.domContentLoadedEventEnd ? Math.round(nav.domContentLoadedEventEnd) : null,
      load: nav.loadEventEnd ? Math.round(nav.loadEventEnd) : null,
    },
    paint,
    perfLog,
    chatRows: document.querySelectorAll("[data-chat-row]").length,
    msgIds: [...document.querySelectorAll("[data-msg-id]")].map((e) => e.getAttribute("data-msg-id")),
  };
}"""


def _of_calls_since(fake, since: int, t0: float) -> list[dict]:
    with fake.lock:
        raw = list(fake.calls[since:])
    out = []
    for c in raw:
        qs = parse_qs(c.get("query") or "")
        start = round(((c.get("t0") or c["t"]) - t0) * 1000)
        end = round((c["t"] - t0) * 1000)
        dur = round((c["t"] - (c.get("t0") or c["t"])) * 1000)
        out.append({
            "start_ms": start,
            "end_ms": end,
            "dur_ms": dur,
            "account": c["account"],
            "route": c["route"],
            "path": c["path"],
            "query": c.get("query") or "",
            "status": c["status"],
            "is_peek": PEEK_ID in qs.get("id", []),
        })
    return out


async def _perf_metrics(cdp) -> dict[str, float]:
    res = await cdp.send("Performance.getMetrics")
    return {m["name"]: m["value"] for m in res.get("metrics", [])}


def _cpu_delta(before: dict[str, float], after: dict[str, float]) -> dict[str, int]:
    keys = ("ScriptDuration", "LayoutDuration", "RecalcStyleDuration", "TaskDuration")
    return {k: round((after.get(k, 0.0) - before.get(k, 0.0)) * 1000) for k in keys}


async def _probe_server(ctx, fake, aid: str, fan: int) -> dict[str, dict]:
    endpoints = [
        ("auth_me", "/auth/me", {}),
        ("chatter_me", "/chatter/me", {}),
        ("accounts", "/admin/accounts", {}),
        ("chats_recent", "/admin/chats/recent?limit=25", {}),
        ("inbox_cold", "/admin/screens/inbox?cursor=0", {}),
        ("inbox_warm", "/admin/screens/inbox?cursor=0", {}),
        ("chat_screen_cold", f"/admin/screens/chat?account={aid}&fan={fan}&lacks=savedReplies,sensitiveWords", {}),
        ("chat_screen_warm", f"/admin/screens/chat?account={aid}&fan={fan}", {}),
        ("of_messages_peek", f"/api/of/v2/chats/{fan}/messages?limit=30&order=desc&peek=1", {"X-Account-Id": aid}),
        ("of_pinned_cold", f"/api/of/v2/chats/{fan}/pinned", {"X-Account-Id": aid}),
        ("of_pinned_warm", f"/api/of/v2/chats/{fan}/pinned", {"X-Account-Id": aid}),
        ("of_users_me_cold", "/api/of/v2/users/me", {"X-Account-Id": aid}),
        ("of_users_me_warm", "/api/of/v2/users/me", {"X-Account-Id": aid}),
        ("of_folders", "/api/of/v2/chats/folders", {"X-Account-Id": aid}),
    ]
    out: dict[str, dict] = {}
    for name, path, hdrs in endpoints:
        with fake.lock:
            since = len(fake.calls)
        t0 = time.time()
        p0 = time.perf_counter()
        r = await ctx.owner.get(path, headers=hdrs)
        ms = round((time.perf_counter() - p0) * 1000, 1)
        calls = _of_calls_since(fake, since, t0)
        out[name] = {
            "path": path,
            "status": r.status_code,
            "ms": ms,
            "bytes": len(r.content),
            "of_calls": len(calls),
            "of_routes": [f"{c['route']}?{c['query']}" if c["query"] else c["route"] for c in calls],
        }
    return out


async def _start_pumps(ctx, fake, expected_ids: set[str]) -> dict:
    t0 = time.time()
    await ctx.owner.post("/__slop/pump-supervise")
    deadline = time.time() + 15.0
    while time.time() < deadline:
        with fake.lock:
            connected = {c["account"] for c in fake.ws_connects if c["t"] >= t0}
        if expected_ids <= connected:
            break
        await asyncio.sleep(0.1)
    await asyncio.sleep(0.5)
    await manager.quiesce(ctx.owner)
    with fake.lock:
        connected = {c["account"] for c in fake.ws_connects if c["t"] >= t0}
    return {"connected": len(connected), "expected": len(expected_ids), "ms": round((time.time() - t0) * 1000)}


def _extract_perf(perf_log: list[dict], kind: str, since_ms: float) -> list[dict]:
    out = []
    for e in perf_log:
        if e.get("kind") != kind:
            continue
        ts = e.get("ts")
        if ts is None or ts < since_ms - 50:
            continue
        out.append({"phase": e.get("phase"), "delta_ms": round(ts - since_ms), "meta": e.get("meta") or {}})
    return out


def _warm_ends(reqs: list[dict]) -> dict:
    ends = sorted(q["start"] + q["ms"] for q in reqs
                  if WARM_READ.match(q["path"]) and q["ms"] is not None and q["status"] == 200)
    return {f"unread_warm_{n}_ms": ends[n - 1] if len(ends) >= n else None for n in (1, 2, 3)}


def _scalars(flow: dict) -> dict:
    return {
        **{k: v for k, v in flow.items() if isinstance(v, (int, float)) and not isinstance(v, bool)},
        "reqs_n": len(flow["reqs"]),
        "of_n": len(flow["of_calls"]),
    }


def _medians(samples: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for vp in dict.fromkeys(s["vp"] for s in samples):
        rows = [s for s in samples if s["vp"] == vp]
        for fn in [k for k, v in rows[0].items() if isinstance(v, dict)]:
            for k in rows[0][fn]:
                vals = [r[fn][k] for r in rows if r.get(fn, {}).get(k) is not None]
                out.setdefault(vp, {}).setdefault(fn, {})[k] = round(statistics.median(vals), 1)
    return out


async def _new_context(ctx, browser, base_url: str, viewport: str, net_prof: str):
    if viewport == "phone":
        bctx = await browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=3,
            is_mobile=True,
            has_touch=True,
            user_agent=_SLOW.IPHONE_UA,
            service_workers="block",
            timezone_id="Europe/Ljubljana",
        )
    else:
        bctx = await browser.new_context(
            viewport={"width": 1440, "height": 900},
            service_workers="block",
            timezone_id="Europe/Ljubljana",
        )
    track(ctx, bctx)
    await bctx.add_init_script(PROBE_JS)
    await bctx.add_cookies([
        {"name": c.name, "value": c.value, "url": base_url, "expires": time.time() + 86400}
        for c in ctx.owner.c.cookies.jar
    ])
    page = await bctx.new_page()
    cdp = await bctx.new_cdp_session(page)
    if net_prof == "local":
        await cdp.send("Network.enable")
    else:
        await emulate(cdp, net_prof)
    await cdp.send("Performance.enable")
    return bctx, page, cdp, Meter(cdp)


async def _measure_inbox(page, cdp, meter, base_url: str, fake) -> dict:
    with fake.lock:
        since = len(fake.calls)
    cpu0 = await _perf_metrics(cdp)
    t_wall = time.time()
    meter.mark()
    await page.goto(f"{base_url}/messages-pro", wait_until="commit", timeout=60_000)
    r = await meter.settled(page, "[data-chat-row]", idle_ms=1500, timeout_ms=60_000)
    cpu1 = await _perf_metrics(cdp)
    d = await page.evaluate(COLLECT_JS)
    of_calls = _of_calls_since(fake, since, t_wall)
    fp = [q for q in meter.window() if any(rx.match(q["path"]) for rx in _SLOW.FIRST_PAGE)]
    done = fp and r["key_ms"] is not None and all(q["end"] is not None for q in fp)
    ready_ms = max(r["key_ms"], *(q["end"] for q in fp)) if done else None
    html = next((q for q in meter.window() if q["kind"] == "html"), None)
    reqs = _reqs(meter)
    return {
        "html_ttfb_ms": html["resp"] if html else d["nav"]["ttfb"],
        "html_end_ms": html["end"] if html else d["nav"]["htmlEnd"],
        "fcp_ms": d["paint"].get("first-contentful-paint"),
        "frame_ms": d["marks"].get("frame"),
        "named_row_ms": d["marks"].get("named_row"),
        "first_row_ms": d["marks"].get("first_row"),
        "row_states": d["rowStates"],
        "key_ms": r["key_ms"],
        "ready_ms": ready_ms,
        "settled_ms": r["settled_ms"],
        "chat_rows": d["chatRows"],
        "requests": r["requests"],
        "bytes": r["bytes"],
        "by_kind": r["by_kind"],
        "cpu": _cpu_delta(cpu0, cpu1),
        "longtasks_n": len(d["longTasks"]),
        "longtasks_ms": sum(x[1] for x in d["longTasks"]),
        "perf_list": _extract_perf(d["perfLog"], "chat.list", d["origin"]),
        "of_calls_n": len(of_calls),
        "of_calls": of_calls,
        "reqs": reqs,
        **_warm_ends(reqs),
    }


async def _measure_inbox_and_click(
    ctx, browser, base_url: str, viewport: str, net_prof: str,
    opened: dict, second: dict, fake,
) -> dict:
    bctx, page, cdp, meter = await _new_context(ctx, browser, base_url, viewport, net_prof)
    out: dict = {}
    try:
        out["inbox_cold"] = await _measure_inbox(page, cdp, meter, base_url, fake)

        meter.mark()
        await meter.settled(page, "body", idle_ms=DRAIN_MS, timeout_ms=30_000)

        await page.evaluate("([s, o]) => window.__bench.reset(s, o)", [str(opened["seed_msg_id"]), str(LIVE_OF_MSG_1)])
        with fake.lock:
            since = len(fake.calls)
        cpu0 = await _perf_metrics(cdp)
        t_wall = time.time()
        meter.mark()
        row = page.locator(f'[data-chat-row]').filter(has_text=opened["name"]).first
        if not await row.count():
            row = page.locator("[data-chat-row]").first
        if viewport == "phone":
            await row.tap()
        else:
            await row.click()
        r = await meter.settled(page, f'[data-msg-id="{LIVE_OF_MSG_1}"]', idle_ms=1500, timeout_ms=60_000)
        cpu1 = await _perf_metrics(cdp)
        d = await page.evaluate(COLLECT_JS)
        of_calls = _of_calls_since(fake, since, t_wall)
        reqs = _reqs(meter)
        tr = _thread_reads(reqs, _SLOW.WAVE_GAP_MS, _SLOW.THREAD_LOCAL)
        out["chat_click"] = {
            "first_bubble_ms": d["marks"].get("first_bubble"),
            "of_bubble_ms": d["marks"].get("of_bubble"),
            "key_ms": r["key_ms"],
            "settled_ms": r["settled_ms"],
            "msg_count": len(d["msgIds"]),
            "has_live_of": str(LIVE_OF_MSG_1) in d["msgIds"],
            "requests": r["requests"],
            "bytes": r["bytes"],
            "by_kind": r["by_kind"],
            "thread_reads": tr,
            "cpu": _cpu_delta(cpu0, cpu1),
            "longtasks_n": len(d["longTasks"]),
            "longtasks_ms": sum(x[1] for x in d["longTasks"]),
            "perf_messages": _extract_perf(d["perfLog"], "chat.messages", t_wall * 1000),
            "of_calls_n": len(of_calls),
            "of_calls": of_calls,
            "reqs": reqs,
        }

        if viewport == "desktop":
            meter.mark()
            await meter.settled(page, "body", idle_ms=1500, timeout_ms=20_000)
            row2 = page.locator("[data-chat-row]").filter(has_text=second["name"]).first
            if await row2.count():
                await page.evaluate("([s, o]) => window.__bench.reset(s, o)", [str(second["seed_msg_id"]), str(LIVE_OF_MSG_2)])
                with fake.lock:
                    since = len(fake.calls)
                cpu0 = await _perf_metrics(cdp)
                t_wall = time.time()
                meter.mark()
                await row2.click()
                r = await meter.settled(page, f'[data-msg-id="{LIVE_OF_MSG_2}"]', idle_ms=1500, timeout_ms=60_000)
                cpu1 = await _perf_metrics(cdp)
                d = await page.evaluate(COLLECT_JS)
                of_calls = _of_calls_since(fake, since, t_wall)
                reqs = _reqs(meter)
                tr = _thread_reads(reqs, _SLOW.WAVE_GAP_MS, _SLOW.THREAD_LOCAL)
                out["chat_switch"] = {
                    "first_bubble_ms": d["marks"].get("first_bubble"),
                    "of_bubble_ms": d["marks"].get("of_bubble"),
                    "key_ms": r["key_ms"],
                    "settled_ms": r["settled_ms"],
                    "msg_count": len(d["msgIds"]),
                    "has_live_of": str(LIVE_OF_MSG_2) in d["msgIds"],
                    "requests": r["requests"],
                    "bytes": r["bytes"],
                    "by_kind": r["by_kind"],
                    "thread_reads": tr,
                    "cpu": _cpu_delta(cpu0, cpu1),
                    "longtasks_n": len(d["longTasks"]),
                    "longtasks_ms": sum(x[1] for x in d["longTasks"]),
                    "perf_messages": _extract_perf(d["perfLog"], "chat.messages", t_wall * 1000),
                    "of_calls_n": len(of_calls),
                    "of_calls": of_calls,
                    "reqs": reqs,
                }

        meter.mark()
        await meter.settled(page, "body", idle_ms=DRAIN_MS, timeout_ms=30_000)
        out["inbox_reload"] = await _measure_inbox(page, cdp, meter, base_url, fake)
    finally:
        await bctx.close()
    return out


async def _measure_chat_direct(
    ctx, browser, base_url: str, viewport: str, net_prof: str, opened: dict, fake,
) -> dict:
    bctx, page, cdp, meter = await _new_context(ctx, browser, base_url, viewport, net_prof)
    try:
        await bctx.add_init_script(
            f"window.__bench.seedTarget = {json.dumps(str(opened['seed_msg_id']))};"
            f"window.__bench.ofTarget = {json.dumps(str(LIVE_OF_MSG_1))};"
        )
        with fake.lock:
            since = len(fake.calls)
        cpu0 = await _perf_metrics(cdp)
        t_wall = time.time()
        meter.mark()
        path = f"/messages-pro/{opened['account_id']}/{opened['id']}"
        await page.goto(f"{base_url}{path}", wait_until="commit", timeout=60_000)
        r = await meter.settled(page, f'[data-msg-id="{LIVE_OF_MSG_1}"]', idle_ms=1500, timeout_ms=60_000)
        cpu1 = await _perf_metrics(cdp)
        d = await page.evaluate(COLLECT_JS)
        of_calls = _of_calls_since(fake, since, t_wall)
        reqs = _reqs(meter)
        tr = _thread_reads(reqs, _SLOW.WAVE_GAP_MS, _SLOW.THREAD_LOCAL)
        html = next((q for q in meter.window() if q["kind"] == "html"), None)
        return {
            "path": path,
            "html_ttfb_ms": html["resp"] if html else d["nav"]["ttfb"],
            "html_end_ms": html["end"] if html else d["nav"]["htmlEnd"],
            "fcp_ms": d["paint"].get("first-contentful-paint"),
            "frame_ms": d["marks"].get("frame"),
            "first_bubble_ms": d["marks"].get("first_bubble"),
            "of_bubble_ms": d["marks"].get("of_bubble"),
            "key_ms": r["key_ms"],
            "settled_ms": r["settled_ms"],
            "msg_count": len(d["msgIds"]),
            "has_live_of": str(LIVE_OF_MSG_1) in d["msgIds"],
            "requests": r["requests"],
            "bytes": r["bytes"],
            "by_kind": r["by_kind"],
            "thread_reads": tr,
            "cpu": _cpu_delta(cpu0, cpu1),
            "longtasks_n": len(d["longTasks"]),
            "longtasks_ms": sum(x[1] for x in d["longTasks"]),
            "perf_messages": _extract_perf(d["perfLog"], "chat.messages", d["origin"]),
            "of_calls_n": len(of_calls),
            "of_calls": of_calls,
            "reqs": reqs,
        }
    finally:
        await bctx.close()


def _format_summary(report: dict) -> str:
    lines = ["=== SERVER LOOPBACK TIMINGS (ms, bytes, OF calls) ==="]
    for name, s in report["server"].items():
        lines.append(f"  {name:20} {s['status']} {s['ms']:7.1f} ms  {s['bytes']/1024:7.1f} KB  of={s['of_calls']}  {s['of_routes'][:3]}")
    lines.append("")
    lines.append("=== BROWSER FLOWS (ms) ===")
    lines.append(f"{'vp':8} {'flow':12} {'ttfb':>5} {'fcp':>5} {'seed':>6} {'live':>6} {'ready':>6} {'settle':>7} {'reqs':>4} {'KB':>7} {'of':>3} {'js_ms':>6} {'lt_ms':>6}")
    for vp, flows in report["browser"].items():
        for fname, f in flows.items():
            seed = f.get("first_row_ms") if fname.startswith("inbox_") else f.get("first_bubble_ms")
            live = f.get("ready_ms") if fname.startswith("inbox_") else f.get("of_bubble_ms")
            ready = f.get("ready_ms") if fname.startswith("inbox_") else f.get("key_ms")
            lines.append(
                f"{vp:8} {fname:12} {str(f.get('html_ttfb_ms', '-')):>5} {str(f.get('fcp_ms', '-')):>5} "
                f"{str(seed):>6} {str(live):>6} {str(ready):>6} {str(f.get('settled_ms')):>7} "
                f"{str(f.get('requests')):>4} {round((f.get('bytes') or 0)/1024, 1):>7} "
                f"{str(f.get('of_calls_n')):>3} {str(f.get('cpu', {}).get('ScriptDuration')):>6} "
                f"{str(f.get('longtasks_ms')):>6}"
            )
    for vp, flows in report["browser"].items():
        for fname, f in flows.items():
            lines.append("")
            lines.append(f"--- {vp} {fname}: OF calls ({f['of_calls_n']}) ---")
            for c in f["of_calls"]:
                peek = " [PEEK]" if c["is_peek"] else ""
                q = f"?{c['query']}" if c["query"] else ""
                lines.append(f"  +{c['start_ms']:5}..{c['end_ms']:5} ({c['dur_ms']:4}ms) {c['status']} acct={c['account']} {c['route']}{q}{peek}")
            lines.append(f"--- {vp} {fname}: browser reqs >15ms or api/relay ({len(f['reqs'])}) ---")
            for q in f["reqs"]:
                if q["kind"] in ("relay", "api", "html") or (q["ms"] or 0) >= 15:
                    lines.append(
                        f"  +{q['start']:5} ttfb={str(q['ttfb']):>5} dur={str(q['ms']):>5}ms "
                        f"{(q['bytes'] or 0)/1024:6.1f}KB {str(q['status']):>3} {q['kind']:5} {q['method']:4} {q['path'][:110]}"
                    )
    return "\n".join(lines) + "\n"


async def run(ctx) -> None:
    w = ctx.world
    await agency.seed(w)
    cs = creators_seed.seed(w, ctx.param("creators", CREATORS))
    by_creator = fans.seed(w, cs)
    threads.seed(w, by_creator)
    of_sessions.seed(w, cs)
    data = chat_media.seed(w, ctx.param("chat_assets", w.size["slow_conn_chat_assets"]))
    pick = next(c for c in data["chats"] if not c["stale"])
    opened_fan = next(f for f in by_creator[pick["account_id"]] if f["id"] == pick["fan_id"])
    opened = {"account_id": pick["account_id"], "id": pick["fan_id"],
              "username": opened_fan["username"], "name": opened_fan["name"]}

    other_cid = next(c["id"] for c in cs if c["id"] != opened["account_id"])
    other_fan = by_creator[other_cid][0]
    second = {"account_id": other_cid, "id": other_fan["id"],
              "username": other_fan["username"], "name": other_fan["name"]}
    probe_fan = next(f for f in by_creator[opened["account_id"]] if f["id"] != opened["id"])

    opened["name"] = "Bench OpenFan"
    second["name"] = "Bench SwitchFan"
    con = w.sql()
    with con:
        con.execute("UPDATE chats SET unread_count = 0 WHERE (account_id = ? AND fan_id = ?) OR (account_id = ? AND fan_id = ?)",
                    (opened["account_id"], opened["id"], second["account_id"], second["id"]))
        for target in (opened, second):
            con.execute(
                "UPDATE chats SET last_message_at = ? WHERE account_id = ? AND fan_id = ?",
                (w.now.strftime("%Y-%m-%d %H:%M:%S"), target["account_id"], target["id"]),
            )
            con.execute(
                "UPDATE fans SET of_display_name = ? WHERE account_id = ? AND fan_id = ?",
                (target["name"], target["account_id"], target["id"]),
            )
            row = con.execute(
                "SELECT message_id FROM messages WHERE account_id = ? AND fan_id = ? ORDER BY message_id DESC LIMIT 1",
                (target["account_id"], target["id"]),
            ).fetchone()
            target["seed_msg_id"] = int(row[0])
    con.close()

    def _clear_live_msgs() -> None:
        c = w.sql()
        with c:
            c.execute("DELETE FROM messages WHERE message_id IN (?, ?)", (LIVE_OF_MSG_1, LIVE_OF_MSG_2))
        c.close()

    fan_index = {
        int(f["id"]): dict(f)
        for flist in by_creator.values()
        for f in flist
    }
    for target in (opened, second):
        if target["id"] in fan_index:
            fan_index[target["id"]]["name"] = target["name"]
    user_one_re = re.compile(r"^/api2/v2/users/(\d+)$")
    chat_media_re = re.compile(r"^/api2/v2/chats/(\d+)/media$")

    def _extra_of_routes(h, method, u, uid, route, _raw) -> bool:
        if method != "GET":
            return False
        if u.path == "/api2/v2/users/list":
            q = parse_qs(u.query)
            ids = q.get("m[]") or q.get("ids") or []
            body = {}
            for raw_id in ids:
                try:
                    fid = int(raw_id)
                except ValueError:
                    continue
                f = fan_index.get(fid)
                body[str(fid)] = {
                    "id": fid,
                    "name": f["name"] if f else f"Fan {fid}",
                    "username": f["username"] if f else f"u{fid}",
                    "avatar": None,
                    "isPerformer": False,
                }
            h._record(uid, route, 200, body)
            return True
        if m := user_one_re.match(u.path):
            fid = int(m.group(1))
            f = fan_index.get(fid)
            h._record(uid, route, 200, {
                "id": fid,
                "name": f["name"] if f else f"Fan {fid}",
                "username": f["username"] if f else f"u{fid}",
                "avatar": None,
                "isPerformer": False,
                "canChat": True,
                "subscribedOn": True,
                "subscribedOnDuration": "3 months",
                "subscribedByData": {"price": 9.99, "renewPrice": 9.99, "isMuted": False},
            })
            return True
        if chat_media_re.match(u.path):
            h._record(uid, route, 200, {"list": [], "hasMore": False})
            return True
        return False

    fake = ctx.of_wire
    fake.latency_s = ctx.param("of_ms", OF_MS) / 1000
    with fake.lock:
        fake.extra_routes.append(_extra_of_routes)
    chats, msgs, _seeded = _SLOW._of_world(w, cs, (opened["account_id"], opened["id"]))

    live_ts = w.now.strftime("%Y-%m-%dT%H:%M:%S+00:00")
    for target, mid in ((opened, LIVE_OF_MSG_1), (second, LIVE_OF_MSG_2)):
        live_msg = {
            "id": mid,
            "text": f"live of msg {mid}",
            "createdAt": live_ts,
            "fromUser": {"id": target["id"]},
            "isFree": True,
            "price": 0,
            "mediaCount": 0,
            "media": [],
            "lockedText": False,
            "isOpened": True,
        }
        msgs[target["account_id"]][target["id"]].insert(0, live_msg)
        row = next(r for r in chats[target["account_id"]] if r["withUser"]["id"] == target["id"])
        row["withUser"]["name"] = target["name"]
        row["unreadMessagesCount"] = 0
        if isinstance(row.get("lastMessage"), dict):
            row["lastMessage"]["createdAt"] = live_ts
        chats[target["account_id"]].remove(row)
        chats[target["account_id"]].insert(0, row)

    for rows in chats.values():
        for row in rows:
            row["countPinnedMessages"] = 0
    fake.chats.update(chats)
    fake.messages.update(msgs)
    assets = dict(data["assets"])
    net_prof = ctx.net or "si"
    reps = int(ctx.param("reps", 1))
    use_pumps = bool(int(ctx.param("pumps", 0)))

    await arm_run(ctx.owner, ctx.stack.tmp, assets, ctx.param("cdn_ms", CDN_MS) / 1000)
    await manager.quiesce(ctx.owner)

    server_timings = await _probe_server(ctx, fake, opened["account_id"], probe_fan["id"])

    use_edge = bool(int(ctx.param("edge", 1))) and bool(NGHTTPX)
    edge = await asyncio.to_thread(WanEdge, ctx.stack, 0) if use_edge else None
    base_url = edge.url if edge else ctx.app
    extra_args = list(edge.chrome_args) if edge else []
    browser_results: dict[str, dict] = {}
    runs: list[tuple[str, dict]] = []
    pumps_info: dict[str, dict] = {}
    samples: list[dict] = []
    creator_ids = {c["id"] for c in cs}

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(args=[*LAUNCH_ARGS, *extra_args])
            try:
                warm_ctx = await browser.new_context(service_workers="block")
                await warm_ctx.add_cookies([
                    {"name": c.name, "value": c.value, "url": base_url, "expires": time.time() + 86400}
                    for c in ctx.owner.c.cookies.jar
                ])
                wp = await warm_ctx.new_page()
                await wp.goto(f"{base_url}/", wait_until="domcontentloaded", timeout=60_000)
                await wp.wait_for_timeout(500)
                await warm_ctx.close()

                for rep in range(reps):
                    for vp in ("desktop", "phone"):
                        _clear_live_msgs()
                        await _SLOW._cold_relay(ctx, assets)
                        if use_pumps:
                            pumps_info[f"{vp}_inbox"] = await _start_pumps(ctx, fake, creator_ids)
                        vp_res = await _measure_inbox_and_click(
                            ctx, browser, base_url, vp, net_prof, opened, second, fake,
                        )
                        _clear_live_msgs()
                        await _SLOW._cold_relay(ctx, assets)
                        if use_pumps:
                            pumps_info[f"{vp}_direct"] = await _start_pumps(ctx, fake, creator_ids)
                        vp_res["chat_direct"] = await _measure_chat_direct(
                            ctx, browser, base_url, vp, net_prof, opened, fake,
                        )
                        browser_results[vp] = vp_res
                        runs.append((vp, vp_res))
                        samples.append({"rep": rep, "vp": vp, "load": round(os.getloadavg()[0], 1), **{fn: _scalars(fv) for fn, fv in vp_res.items()}})
            finally:
                await browser.close()
    finally:
        if edge:
            edge.close()

    report = {
        "world": {
            "creators": len(cs),
            "of_ms": round(fake.latency_s * 1000),
            "cdn_ms": ctx.param("cdn_ms", CDN_MS),
            "net": net_prof,
            "edge": use_edge,
            "pumps": use_pumps,
            "pumps_info": pumps_info,
            "opened": opened,
            "second": second,
        },
        "server": server_timings,
        "browser": browser_results,
        "samples": samples,
        "medians": _medians(samples),
    }
    (ctx.out / "bench.json").write_text(json.dumps(report, indent=1, default=str))
    summary = _format_summary(report)
    (ctx.out / "bench-summary.txt").write_text(summary)
    ctx.metric("bench_world", report["world"])
    ctx.metric("bench_server", server_timings)
    ctx.metric("bench_browser", {
        vp: {
            fn: {k: v for k, v in fv.items() if k not in ("reqs", "of_calls")}
            for fn, fv in flows.items()
        }
        for vp, flows in browser_results.items()
    })
    ctx.note(*summary.splitlines())

    bad_5xx = [
        (vp, fn, q["status"], q["path"])
        for vp, flows in runs
        for fn, fv in flows.items()
        for q in fv["reqs"]
        if (q["status"] or 0) >= 500
    ]
    ctx.check("every rep measured on desktop and phone", reps > 0 and len(runs) == 2 * reps, runs=len(runs), reps=reps)
    ctx.check("no 5xx on any browser request", not bad_5xx, bad=bad_5xx[:10])
    ctx.check(
        "inbox painted rows on desktop and phone",
        all(flows["inbox_cold"]["chat_rows"] > 0 for _, flows in runs),
    )
    ctx.check(
        "chat open painted live OF message on click, switch, and direct (desktop + phone)",
        all(
            flows[fn]["has_live_of"]
            for _, flows in runs
            for fn in ("chat_click", "chat_direct")
        ) and all(
            flows.get("chat_switch", {}).get("has_live_of", False)
            for vp, flows in runs
            if vp == "desktop"
        ),
    )
    non_peek_inbox = [
        (vp, c)
        for vp, flows in runs
        for c in flows["inbox_cold"]["of_calls"]
        if c["route"] == "GET /api2/v2/chats/{id}/messages" and "filter=pinned" not in c["query"] and not c["is_peek"]
    ]
    ctx.check(
        "background message reads during inbox load always use peek (id=INT64_MAX)",
        not non_peek_inbox,
        non_peek=non_peek_inbox[:5],
    )
