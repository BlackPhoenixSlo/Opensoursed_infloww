from __future__ import annotations

import asyncio
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

from slop.lib import navs

PROBE = Path(__file__).with_name("heavy_probe.js").read_text()
LONG_MS = 100
ACT_S = 20
COUNTED = ("find", "findAll", "getAll", "hashKey", "matchQuery", "isFetching", "gpuRenderer")
COST = {"layouts": "LayoutCount", "layout_s": "LayoutDuration", "style_s": "RecalcStyleDuration", "script_s": "ScriptDuration", "task_s": "TaskDuration"}
FRAMEWORK = ("webpack", "node_modules", "react-dom", "(", "")

ROUTES = [
    "/", "/analytics/creator-reports", "/analytics/employee-reports", "/analytics/fan-reports", "/analytics/message-dashboard",
    "/analytics/sales-records", "/creators", "/creators/logins", "/employees", "/employees/shifts", "/notifications",
    "/growth/vault-pro", "/growth/scripts", "/growth/smart-lists", "/growth/smart-messages", "/growth/tracking-links",
    "/growth/auto-mass", "/growth/auto-reply", "/settings/audit", "/settings/messaging", "/settings/roles",
    *navs.extras("SWEEP_ROUTES"),
]
PROBE_CLICKS = ('main [role="tab"], main [role="combobox"], main button[aria-haspopup], main th button, main button[aria-expanded]')

LIST_JS = """(sel) => [...document.querySelectorAll(sel)].map((e, i) => [i, (e.getAttribute("aria-label") || e.textContent || "").trim().replace(/[0-9]+/g, "#").slice(0, 40), e.checkVisibility() && !e.disabled])
  .filter((x) => x[2]).map((x) => x.slice(0, 2))"""
AT_JS = """([sel, i]) => { const e = document.querySelectorAll(sel)[i]; if (!e || !e.checkVisibility()) return null; e.scrollIntoView({ block: "center" });
  const r = e.getBoundingClientRect(); const x = r.left + Math.min(r.width / 2, 90), y = r.top + r.height / 2;
  const hit = document.elementFromPoint(x, y); return hit && (e.contains(hit) || hit.contains(e)) ? [x, y] : null; }"""
SCROLL_JS = """async ([dy, n]) => {
  const el = [...document.querySelectorAll("*")].filter((e) => e.scrollHeight > e.clientHeight + 200 && /auto|scroll/.test(getComputedStyle(e).overflowY) && e.checkVisibility())
    .sort((a, b) => b.clientHeight * b.clientWidth - a.clientHeight * a.clientWidth)[0] || document.scrollingElement;
  for (let i = 0; i < n; i++) { el.scrollTop += dy; await new Promise((r) => requestAnimationFrame(r)); }
}"""


class Frozen(Exception):
    pass


class Tab:
    def __init__(self, page, cdp, world: dict, split: str, profile: bool, count: bool = False):
        self.page, self.cdp, self.w, self.split, self.profile = page, cdp, world, split, profile
        self.count = count
        self.paused: asyncio.Queue = asyncio.Queue()
        cdp.on("Debugger.paused", self.paused.put_nowait)
        self.rows: list[dict] = []
        self.out: Path | None = None
        self.inflight = 0
        self.last_net = 0.0
        self.pids: list[int] = []
        page.on("request", lambda r: self._net(r, 1))
        page.on("requestfinished", lambda r: self._net(r, -1))
        page.on("requestfailed", lambda r: self._net(r, -1))

    def _net(self, r, d: int) -> None:
        if "/events" in r.url or "/perflog" in r.url:
            return
        self.inflight += d
        self.last_net = time.monotonic()

    async def quiet(self, idle_s: float = 0.7, cap_s: float = 12.0) -> None:
        t0 = time.monotonic()
        while time.monotonic() - t0 < cap_s and (self.inflight > 0 or time.monotonic() - self.last_net < idle_s):
            await asyncio.sleep(0.05)
        if time.monotonic() - t0 >= cap_s:
            self.inflight = 0

    async def act(self, name: str, body, *, idle_s: float = 0.7, cap_s: float = 12.0) -> None:
        self.at = "start"
        try:
            await asyncio.wait_for(self._act(name, body, idle_s, cap_s), ACT_S)
        except asyncio.TimeoutError:
            stack = await self.stack()
            self.rows.append({"split": self.split, "act": name, "s": ACT_S, "long": [], "event": None, "err": f"frozen in {self.at}", "stack": stack, "heap_mb": 0, "nodes": 0})
            raise Frozen(f"{name} in {self.at}: {stack}") from None

    async def arrived(self) -> None:
        n = await self.page.evaluate("() => document.body.innerText.split('live line').length - 1")
        self.rows[-1]["arrived"] = n
        if not n:
            self.rows[-1]["err"] = "no pushed message on screen"

    async def _renderer_cpu(self) -> float:
        b = await self.page.context.browser.new_browser_cdp_session()
        try:
            info = [p for p in (await b.send("SystemInfo.getProcessInfo"))["processInfo"] if p["type"] == "renderer"]
            self.pids = [p["id"] for p in info]
            return max((p["cpuTime"] for p in info), default=0.0)
        finally:
            await b.detach()

    async def stack(self) -> dict:
        out: dict = {"samples": []}
        try:
            a = await asyncio.wait_for(self._renderer_cpu(), 5)
            await asyncio.sleep(1)
            out["renderer_cpu"] = round(await asyncio.wait_for(self._renderer_cpu(), 5) - a, 2)
        except Exception as e:  # noqa: BLE001
            out["cpu_err"] = repr(e)[:120]
        for pid in self.pids:
            try:
                at = Path(f"/proc/{pid}")
                out[f"renderer {pid}"] = {(t / "comm").read_text().strip() + ":" + t.name: [(t / "stat").read_text().rsplit(")", 1)[1].split()[0], (t / "wchan").read_text()]
                                          for t in sorted((at / "task").iterdir())[:40]}
            except OSError as e:
                out[f"renderer {pid}"] = repr(e)[:120]
        for _ in range(4 if self.profile else 0):
            try:
                await asyncio.wait_for(self.cdp.send("Debugger.pause"), 4)
                got = await asyncio.wait_for(self.paused.get(), 4)
                out["samples"].append([f"{f['functionName'] or 'anon'}@{f['url'].rsplit('/', 1)[-1][:28]}:{f['location']['lineNumber']}:{f['location'].get('columnNumber', 0)}" for f in got["callFrames"][:40]])
                await asyncio.wait_for(self.cdp.send("Debugger.resume"), 4)
                await asyncio.sleep(0.2)
            except Exception as e:  # noqa: BLE001
                out["samples"].append(f"no pause: {type(e).__name__}")
                break
        return out

    async def _act(self, name: str, body, idle_s: float, cap_s: float) -> None:
        await self.page.evaluate("() => { window.__heavy.frames = []; window.__heavy.events = []; }")
        before = await self.metrics()
        if self.profile:
            self.at = "Profiler.start"
            await self.cdp.send("Profiler.start")
        if self.count:
            await self.cdp.send("Profiler.takePreciseCoverage")
        self.at = "body"
        t0, err = time.monotonic(), None
        try:
            await body()
            self.at = "quiet"
            await self.quiet(idle_s, cap_s)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {str(e)[:120]} at {self.page.url}"
            if self.out:
                await self.page.screenshot(path=str(self.out / f"err-{len(self.rows)}.png"))
        self.at = "read back"
        prof = (await self.cdp.send("Profiler.stop"))["profile"] if self.profile else None
        got = await self.page.evaluate("async () => { await new Promise((r) => setTimeout(r, 60)); const woke = window.__heavy.woke ?? 0; return { frames: window.__heavy.frames.filter((f) => f.t + f.ms > woke).map((f) => f.t < woke ? { ...f, ms: f.t + f.ms - woke, t: woke, blocking: Math.max(0, f.t + f.ms - woke - 50) } : f), events: window.__heavy.events, now: performance.now() }; }")
        calls: Counter = Counter()
        if self.count:
            for script in (await self.cdp.send("Profiler.takePreciseCoverage"))["result"]:
                for f in script["functions"]:
                    if f["functionName"] in COUNTED:
                        calls[f["functionName"]] += f["ranges"][0]["count"]
        nav = await self.metrics()
        cost = {k: round(nav[m] - before[m], 4) for k, m in COST.items()} if nav["NavigationStart"] == before["NavigationStart"] else {}
        long = [f for f in got["frames"] if f["ms"] >= LONG_MS]
        if prof and long:
            attribute(prof, long, nav["NavigationStart"] * 1e6)
        ev = max(got["events"], key=lambda e: e["ms"], default=None)
        self.rows.append({"split": self.split, "act": name, "s": round(time.monotonic() - t0, 2), "long": long, "event": ev, "err": err, "calls": dict(calls), "cost": cost,
                          "heap_mb": round(nav["JSHeapUsedSize"] / 1e6, 1), "nodes": nav["Nodes"]})

    async def metrics(self) -> dict:
        return {m["name"]: m["value"] for m in (await self.cdp.send("Performance.getMetrics"))["metrics"]}

    async def click_at(self, at) -> None:
        for t in ("mouseMoved", "mousePressed", "mouseReleased"):
            await self.cdp.send("Input.dispatchMouseEvent", {"type": t, "x": at[0], "y": at[1], "button": "left" if t != "mouseMoved" else "none", "clickCount": 1})
            await asyncio.sleep(0.04)

    async def click(self, sel: str, text: str | None = None, nth: int = 0) -> None:
        loc = self.page.locator(f"{sel}:visible", has_text=text) if text else self.page.locator(f"{sel}:visible")
        await loc.nth(nth).scroll_into_view_if_needed(timeout=4000)
        box = await loc.nth(nth).bounding_box(timeout=4000)
        await self.click_at([box["x"] + min(box["width"] / 2, 90), box["y"] + box["height"] / 2])


def attribute(prof: dict, frames: list[dict], nav_us: float) -> None:
    nodes = {n["id"]: n for n in prof["nodes"]}
    parent = {c: n["id"] for n in prof["nodes"] for c in n.get("children", [])}
    t, at = prof["startTime"], []
    for s, d in zip(prof["samples"], prof["timeDeltas"]):
        t += d
        at.append((t, s, d))
    for f in frames:
        lo, hi = nav_us + f["t"] * 1000, nav_us + (f["t"] + f["ms"]) * 1000
        incl, self_ = Counter(), Counter()
        for ts, s, d in at:
            if not lo <= ts <= hi:
                continue
            seen, n, leaf = set(), s, True
            while n is not None:
                cf = nodes[n]["callFrame"]
                key = f"{cf['functionName'] or 'anon'}@{cf['url'].rsplit('/', 1)[-1][:28]}:{cf['lineNumber']}"
                if leaf:
                    self_[key] += d
                    leaf = False
                if key not in seen:
                    seen.add(key)
                    incl[key] += d
                n = parent.get(n)
        f["incl"] = [(k, round(v / 1000, 1)) for k, v in incl.most_common(60)]
        f["self"] = [(k, round(v / 1000, 1)) for k, v in self_.most_common(14)]


CREATOR_TAB = '[role="tab"][data-track="creator-tab"]'


async def inbox(t: Tab, w: dict, lap: str) -> None:
    p = t.page
    home = await p.evaluate("(s) => [...document.querySelectorAll(s)].findIndex((e) => e.getAttribute('aria-selected') === 'true')", CREATOR_TAB)
    for i, fan in enumerate(w["cold"]):
        await t.act(f"{lap} open fan", lambda fan=fan: t.click("[data-chat-row]", w["names"][str(fan)]))
    await t.act(f"{lap} scroll thread", lambda: p.evaluate(SCROLL_JS, [-400, 20]))
    box = p.locator("textarea:visible").first
    await box.wait_for(timeout=4000)
    await t.act(f"{lap} type", lambda: box.press_sequentially("hey babe what are you up to", delay=30))
    await box.fill("")
    for label in ("Vault", "Scripts", "Emoji"):
        async def tool(label=label):
            loc = p.locator("[data-composer-area] button:visible, button:visible").filter(has=p.locator(f'xpath=self::*[contains(@aria-label,"{label}") or contains(@title,"{label}") or normalize-space()="{label}"]'))
            b = await loc.first.bounding_box(timeout=3000)
            await t.click_at([b["x"] + b["width"] / 2, b["y"] + b["height"] / 2])
        await t.act(f"{lap} open {label}", tool)
        await t.act(f"{lap} close {label}", lambda: p.keyboard.press("Escape"), idle_s=0.3)
        await p.keyboard.press("Escape")
        close = p.locator('button[aria-label="Close"]:visible')
        if await close.count():
            await close.first.click(timeout=2000)
    for i in range(1, 5):
        await t.act(f"{lap} creator tab", lambda i=i: t.click(CREATOR_TAB, nth=i))
    await t.act(f"{lap} creator tab", lambda: t.click(CREATOR_TAB, nth=0))
    chips = await p.evaluate(LIST_JS, '[data-track="filter-chip"]')
    for i, name in chips[:7]:
        await t.act(f"{lap} chip {name}", lambda i=i: _at(t, '[data-track="filter-chip"]', i))
    if chips:
        await t.act(f"{lap} chip {chips[0][1]}", lambda: _at(t, '[data-track="filter-chip"]', chips[0][0]))
    button, box = p.locator('button[data-track="fan-search"]:visible').first, p.locator('input[data-track="fan-search"]:visible').first
    if not await box.count():
        await button.click(timeout=4000)
    await t.act(f"{lap} search fans", lambda: box.press_sequentially("Fan 12", delay=60))
    await box.fill("")
    if home >= 0:
        await t.act(f"{lap} creator tab", lambda: t.click(CREATOR_TAB, nth=home))
    await t.quiet()


async def tabs(t: Tab, n: int) -> None:
    for i in range(n):
        await t.act("creator tab", lambda i=i: t.click(CREATOR_TAB, nth=(i + 1) % 5))


async def wake(t: Tab, push, n: int) -> None:
    asleep = asyncio.create_task(t.page.evaluate("() => new Promise((ok) => setTimeout(() => { const end = performance.now() + %d; while (performance.now() < end); window.__heavy.woke = performance.now(); ok(); }))" % (n * 45 + 1500)))
    await asyncio.sleep(0.2)
    await push(n)
    await asleep


async def _at(t: Tab, sel: str, i: int) -> None:
    at = await t.page.evaluate(AT_JS, [sel, i])
    if not at:
        raise RuntimeError("covered or hidden")
    await t.click_at(at)


async def routes(t: Tab, base: str, only: list[str] | None, clicks: int) -> None:
    p = t.page
    for r in ROUTES:
        if only and r not in only:
            continue
        await t.act(f"load {r}", lambda r=r: p.goto(base + r, wait_until="commit"), idle_s=1.2)
        await t.act(f"scroll {r}", lambda: p.evaluate(SCROLL_JS, [300, 25]), idle_s=0.3)
        found = await p.evaluate(LIST_JS, PROBE_CLICKS)
        seen: set[str] = set()
        for i, name in found:
            if name in seen or len(seen) >= clicks:
                continue
            seen.add(name)
            await t.act(f"click {r} [{name}]", lambda i=i: _at(t, PROBE_CLICKS, i), idle_s=0.5, cap_s=6)
            await p.keyboard.press("Escape")
            await p.wait_for_timeout(120)


def board(rows: list[dict]) -> list[dict]:
    by = defaultdict(list)
    for r in rows:
        by[(r["split"], r["act"])].append(r)
    out = []
    for (split, act), rs in by.items():
        frames = [f for r in rs for f in r["long"]]
        ev = max((r["event"] for r in rs if r["event"]), key=lambda e: e["ms"], default=None)
        worst = max(frames, key=lambda f: f["ms"], default=None)
        out.append({"split": split, "act": act, "n": len(rs), "frames": len(frames), "worst": round(worst["ms"]) if worst else 0,
                    "blocking": round(sum(f["blocking"] for f in frames)), "event": round(ev["ms"]) if ev else 0,
                    "script": worst["scripts"][:1] if worst else [], "err": sum(1 for r in rs if r["err"])})
    return sorted(out, key=lambda x: -max(x["worst"], x["event"]))


async def tab(pw_ctx, world: dict, split: str, cfg: dict) -> Tab:
    page = await pw_ctx.new_page()
    cdp = await pw_ctx.new_cdp_session(page)
    await cdp.send("Performance.enable")
    if cfg["profile"]:
        await cdp.send("Debugger.enable")
        await cdp.send("Profiler.enable")
        await cdp.send("Profiler.setSamplingInterval", {"interval": 500})
    if cfg["count"]:
        await cdp.send("Profiler.enable")
        await cdp.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": False})
    await cdp.send("Emulation.setCPUThrottlingRate", {"rate": cfg["cpu"]})
    return Tab(page, cdp, world, split, cfg["profile"], cfg["count"])


async def session(pw, base: str, cookies: list[dict], world: dict, cfg: dict, launch: list[str], push, out: Path) -> dict:
    browser = await pw.chromium.launch(args=launch)
    rows: list[dict] = []
    errors: list[str] = []
    try:
        bctx = await browser.new_context(service_workers="block", timezone_id="Europe/Ljubljana", viewport={"width": 1440, "height": 900})
        await bctx.add_init_script(PROBE)
        await bctx.add_cookies(cookies)
        chat = f"{base}/messages-pro/{world['account']}/{world['fan']}"
        on = lambda k: cfg["parts"] == ["all"] or k in cfg["parts"]  # noqa: E731
        t = await tab(bctx, world, "low-end", cfg)
        t.page.on("pageerror", lambda e: errors.append(str(e)[:300]))
        t.rows = rows
        t.out = out
        if on("inbox") or on("tabs") or on("long") or on("multi"):
            await t.act("load inbox", lambda: t.page.goto(chat, wait_until="commit"), idle_s=2)
            await t.page.screenshot(path=str(out / "inbox.png"))
        if on("inbox"):
            await inbox(t, world, "inbox")
        if on("tabs"):
            await tabs(t, int(cfg["clicks"]))
        if on("long"):
            t.split = "long"
            for _ in range(int(cfg["laps"])):
                await inbox(t, world, "inbox")
        if on("multi"):
            t.split = "multi"
            others = []
            for i in range(3):
                o = await tab(bctx, world, "multi", cfg)
                await o.page.goto(chat if i else f"{base}/messages-pro", wait_until="commit")
                await o.quiet(1.5)
                others.append(o)
            await t.page.bring_to_front()
            await t.act("burst 60 DMs", lambda: push(60), idle_s=2)
            await t.arrived()
            await inbox(t, world, "inbox")
            for o in others:
                await o.page.close()
        if on("wake"):
            t.split = "wake"
            if not t.page.url.startswith(base + "/messages-pro"):
                await t.act("load inbox", lambda: t.page.goto(chat, wait_until="commit"), idle_s=2)
            for n in (60, 200):
                await t.act(f"wake after {n} missed frames", lambda n=n: wake(t, push, n), idle_s=2)
                await t.arrived()
        if on("phone"):
            t.split = "phone"
            await t.page.set_viewport_size({"width": 390, "height": 844})
            await t.act("load inbox", lambda: t.page.goto(f"{base}/messages-pro", wait_until="commit"), idle_s=2)
            await t.page.screenshot(path=str(out / "phone-list.png"))
            await t.act("open fan", lambda: t.click("[data-chat-row]"), idle_s=1.5)
            await t.page.screenshot(path=str(out / "phone-chat.png"))
            for i in range(1, 5):
                await t.act("back to list", lambda: t.click('button[aria-label^="Back"]'))
                await t.act("open next fan", lambda i=i: t.click("[data-chat-row]", nth=i), idle_s=1.5)
        if on("routes"):
            t.split = "low-end"
            await routes(t, base, cfg.get("only"), int(cfg["clicks"]))
    except Frozen as e:
        errors.append(f"page froze: {e}"[:3000])
    except Exception as e:  # noqa: BLE001
        errors.append(f"session stopped: {type(e).__name__}: {e}"[:600])
    finally:
        (out / "rows.json").write_text(json.dumps(rows))
        try:
            await asyncio.wait_for(browser.close(), 15)
        except asyncio.TimeoutError:
            errors.append("browser.close() hung")
    return {"rows": rows, "errors": errors}


def table(rows: list[dict], top: int = 60) -> list[str]:
    lines = [f"{'worst':>6}{'event':>6}{'frames':>7}{'block':>7}{'n':>3}{'err':>4}  split    action | top script"]
    for b in board(rows)[:top]:
        s = b["script"][0] if b["script"] else {}
        lines.append(f"{b['worst']:>6}{b['event']:>6}{b['frames']:>7}{b['blocking']:>7}{b['n']:>3}{b['err']:>4}  {b['split']:8} {b['act']} | {s.get('by', '')[:40]} {s.get('at', '')[:60]} {round(s.get('ms', 0))}")
    return lines


def cost_table(rows: list[dict]) -> list[str]:
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("cost"):
            by[r["act"]].append(r["cost"])
    med = lambda cs, k: sorted(c[k] for c in cs)[len(cs) // 2]  # noqa: E731
    lines = [f"{'layouts':>8}{'layout':>8}{'style':>8}{'script':>8}{'task':>8}{'n':>4}  median per action, ms"]
    for act, cs in sorted(by.items(), key=lambda x: -med(x[1], "task_s")):
        lines.append(f"{med(cs, 'layouts'):>8.0f}" + "".join(f"{med(cs, k) * 1000:>8.1f}" for k in ("layout_s", "style_s", "script_s", "task_s")) + f"{len(cs):>4}  {act}")
    return lines


def calls_table(rows: list[dict]) -> list[str]:
    by: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        by[r["act"]].update(r.get("calls") or {})
        by["TOTAL"].update(r.get("calls") or {})
    return [" ".join(f"{h:>10}" for h in COUNTED) + "  action"] + [" ".join(f"{c[h]:>10}" for h in COUNTED) + f"  {act}" for act, c in by.items()]
