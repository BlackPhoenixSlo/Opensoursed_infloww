from __future__ import annotations

import asyncio
import json
import statistics
import time
from collections import Counter
from pathlib import Path

PROBE = Path(__file__).with_name("typing_probe.js").read_text()
CATEGORIES = ["-*", "devtools.timeline", "blink.user_timing", "disabled-by-default-devtools.timeline.stack", "toplevel"]
WORDS = "hey babe thinking about you all day today so tell me what you want to see next ok "
FRAME_WORK = {"UpdateLayoutTree", "Layout", "PrePaint", "Paint", "Layerize", "Commit"}
ACTIONS = {"typing": ("typing",), "send": ("send",), "vault": ("vault_open", "vault_sheet", "vault_close"), "fan": ("fan_first", "fan_again"),
           "minute": ("fan_minute",), "whale": ("typing_whale", "fan_whale"), "tab": ("creator_tab",)}
VPS = ("desktop", "phone")
PAINTED_MIN = 0.9
SCRIPT = {"EventDispatch", "FunctionCall", "TimerFire", "FireAnimationFrame", "RunMicrotasks", "EvaluateScript", "v8.callFunction"}

CENTER_JS = """([sel, text]) => {
  const el = [...document.querySelectorAll(sel)].find((e) => e.checkVisibility() && (!text || `${e.textContent} ${e.ariaLabel} ${e.title}`.includes(text)));
  if (!el) return null;
  el.scrollIntoView({ block: "nearest" });
  const r = el.getBoundingClientRect();
  return [r.left + Math.min(r.width / 2, 90), r.top + r.height / 2];
}"""

GROW_JS = """async ([rows, msgs]) => {
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const list = () => document.querySelectorAll("[data-chat-row]");
  const thread = () => document.querySelectorAll("[data-msg-id]");
  const scroller = (el) => { while (el && !(el.scrollHeight > el.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(el).overflowY))) el = el.parentElement; return el; };
  const more = (re) => [...document.querySelectorAll("button")].find((b) => re.test(b.textContent) && !b.disabled && b.checkVisibility());
  const grow = async (nodes, want, re, edge) => {
    for (let i = 0, still = 0; i < 200 && nodes().length < want && still < 25; i++) {
      const n = nodes().length;
      const s = nodes()[0] && scroller(nodes()[0]);
      if (s) s.scrollTop = edge === "bottom" ? s.scrollHeight : 0;
      more(re)?.click();
      await wait(120);
      still = nodes().length > n ? 0 : still + 1;
    }
    const s = nodes()[0] && scroller(nodes()[0]);
    if (s) s.scrollTop = edge === "bottom" ? 0 : s.scrollHeight;
    return nodes().length;
  };
  const out = {};
  if (rows) out.rows = await grow(list, rows, /show .*more|load more/i, "bottom");
  if (msgs) out.loaded = await grow(thread, msgs, /load older/i, "top");
  return out;
}"""


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 1)


class Driver:
    def __init__(self, page, cdp, world: dict, phone: bool):
        self.page, self.cdp, self.w, self.phone = page, cdp, world, phone
        self.sent = 0
        self.started: Counter = Counter()
        self.loaded: dict[str, int] = {}
        self.mounted: dict[str, int] = {}
        self.cpu: dict[str, list[tuple[float, float]]] = {}
        self._cpu0 = ("", 0.0, 0.0)

    async def _thread_ms(self) -> tuple[float, float]:
        got = {m["name"]: m["value"] * 1000 for m in (await self.cdp.send("Performance.getMetrics"))["metrics"]}
        return got.get("TaskDuration", 0.0), got.get("ScriptDuration", 0.0)

    async def begin(self, name: str, i: int, ready: list | None, units: int = 1) -> None:
        self.started[name] += units
        self._cpu0 = (name, *await self._thread_ms())
        await self.page.evaluate("([n, i, r]) => window.__tb.begin(n, i, r)", [name, i, ready])

    async def end(self) -> None:
        await self.page.evaluate("window.__tb.end()")
        task, script = await self._thread_ms()
        name, task0, script0 = self._cpu0
        self.cpu.setdefault(name, []).append((task - task0, script - script0))

    async def key(self, ch: str) -> None:
        base = {"key": ch, "text": ch, "unmodifiedText": ch, "code": "Space" if ch == " " else f"Key{ch.upper()}",
                "windowsVirtualKeyCode": 32 if ch == " " else ord(ch.upper())}
        await self.cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", **base})
        await self.cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **{k: base[k] for k in ("key", "code", "windowsVirtualKeyCode")}})

    async def enter(self) -> None:
        base = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        await self.cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", "text": "\r", **base})
        await self.cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **base})

    async def center(self, sel: str, text: str | None = None) -> list[float]:
        for _ in range(100):
            if at := await self.page.evaluate(CENTER_JS, [sel, text]):
                return at
            await asyncio.sleep(0.1)
        raise RuntimeError(f"typing bench: no visible {sel} {text or ''}")

    async def press(self, at: list[float]) -> None:
        x, y = at
        if self.phone:
            await self.cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            await asyncio.sleep(0.05)
            await self.cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            return
        m = {"x": x, "y": y, "button": "left", "clickCount": 1}
        await self.cdp.send("Input.dispatchMouseEvent", {"type": "mousePressed", **m})
        await asyncio.sleep(0.05)
        await self.cdp.send("Input.dispatchMouseEvent", {"type": "mouseReleased", **m})

    async def click(self, name: str, i: int, sel: str, text: str | None, ready: list, *, hold_s: float = 0.35) -> None:
        at = await self.center(sel, text)
        if not self.phone:
            await self.cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": at[0], "y": at[1]})
        await asyncio.sleep(0.25)
        await self.begin(name, i, ready)
        await self.press(at)
        await self.settle(hold_s)

    async def settle(self, hold_s: float) -> None:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 8 and not await self.page.evaluate("window.__tb.ready()"):
            await asyncio.sleep(0.1)
        await asyncio.sleep(hold_s)
        await self.end()

    async def focus(self) -> None:
        await self.page.evaluate("""() => { const t = [...document.querySelectorAll("textarea")].find((e) => e.checkVisibility()); t.focus({ preventScroll: true }); }""")

    async def clear(self) -> None:
        await self.focus()
        await self.page.keyboard.press("ControlOrMeta+A")
        await self.page.keyboard.press("Backspace")
        await asyncio.sleep(0.6)

    async def typing(self, name: str, keys: int, gap_s: float) -> None:
        await self.clear()
        if not self.phone:
            at = await self.center("textarea")
            await self.cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": at[0], "y": at[1]})
        await self.key("h")
        await asyncio.sleep(0.8)
        self.mounted[name] = await self.page.evaluate("document.querySelectorAll('[data-msg-id]').length")
        await self.begin(name, 0, None, keys)
        t0 = time.monotonic()
        jobs = []
        for k in range(keys):
            await asyncio.sleep(max(0.0, t0 + k * gap_s - time.monotonic()))
            jobs.append(asyncio.create_task(self.key(WORDS[k % len(WORDS)])))
        await asyncio.gather(*jobs)
        await asyncio.sleep(0.5)
        await self.end()
        await self.clear()

    async def back(self, i: int) -> None:
        await self.click("back_to_list", i, 'button[aria-label="Back"]', None, ["list", None])

    async def open_chat(self, fan: int, name: str | None, i: int) -> None:
        if self.phone:
            await self.back(i)
        await self.click(name or "warm_up", i, "[data-chat-row]", self.w["names"][str(fan)], ["chat", str(fan)])

    async def fan_switch(self, name: str, fans: list[int], n: int) -> None:
        for i in range(n):
            await self.open_chat(fans[i % len(fans)], name, i)

    async def vault(self, n: int) -> None:
        for i in range(n):
            for name, end in (("vault_open", "vault"), ("vault_sheet", "sheet")):
                await self.click(name, i, "button", "Vault", [end, None])
                await self.click("vault_close", i, 'button[aria-label="Close"]', None, ["gone", None])

    async def send(self, n: int) -> None:
        for i in range(n):
            self.sent += 1
            text = f"bench line {self.w['run']} {self.sent}"
            await self.clear()
            for ch in text:
                await self.key(ch)
            await asyncio.sleep(0.4)
            await self.begin("send", i, ["text", text])
            await self.enter()
            await self.settle(0.5)

    async def creator_tab(self, n: int) -> None:
        tabs = self.w["tabs"]
        for i in range(n):
            t = tabs[(i + 1) % len(tabs)]
            sel = '[role="tab"][data-track="creator-tab"]'
            if self.phone:
                sel = '[role="option"]'
                await self.press(await self.center('[aria-label="Creator"]'))
                await asyncio.sleep(0.6)
            await self.click("creator_tab", i, sel, t["name"], ["tab", t["row"]])


async def prepare(d: Driver, base: str, rows: int, msgs: int) -> dict:
    w = d.w
    await d.page.goto(f"{base}/messages-pro/{w['account']}/{w['fan']}", wait_until="commit", timeout=60_000)
    await d.page.locator("[data-msg-id]:visible").first.wait_for(timeout=60_000)
    await d.page.wait_for_timeout(2_500)
    if d.phone:
        await d.press(await d.center('button[aria-label="Back"]'))
        await d.page.wait_for_timeout(800)
    got = await d.page.evaluate(GROW_JS, [rows, 0])
    if d.phone:
        await d.press(await d.center("[data-chat-row]", w["names"][str(w["fan"])]))
        await d.page.wait_for_timeout(1_500)
    d.loaded["opened"] = (await d.page.evaluate(GROW_JS, [0, msgs])).get("loaded", 0)
    await d.page.wait_for_timeout(1_500)
    got["elements"] = await d.page.evaluate("document.querySelectorAll('*').length")
    return got


async def flow(d: Driver, cfg: dict) -> None:
    w, only = d.w, cfg["only"]
    on = lambda k: only == ["all"] or k in only  # noqa: E731
    if on("typing"):
        await d.typing("typing", cfg["keys"], cfg["gap_s"])
    if on("send"):
        await d.send(cfg["n"])
    if on("vault"):
        await d.vault(cfg["n"])
    if on("fan"):
        await d.fan_switch("fan_first", w["cold"], len(w["cold"]))
        await d.fan_switch("fan_again", w["cold"][:4], cfg["n"])
    if on("minute"):
        for i in range(cfg["n"]):
            await d.page.evaluate("window.__tb.later(60_000)")
            await d.open_chat(w["cold"][(cfg["n"] + i) % 4], "fan_minute", i)
    if on("whale"):
        await d.open_chat(w["whale"], None, 0)
        await d.page.wait_for_timeout(1_500)
        d.loaded["whale"] = (await d.page.evaluate(GROW_JS, [0, cfg["msgs"]])).get("loaded", 0)
        await d.typing("typing_whale", cfg["keys"], cfg["gap_s"])
        await d.open_chat(w["cold"][0], None, 1)
        await d.fan_switch("fan_whale", [w["whale"], w["cold"][0]], 6)
    if on("tab"):
        if d.phone:
            await d.back(99)
        await d.creator_tab(cfg["n"])


def check_cfg(cfg: dict) -> None:
    bad = [f"only={k!r}" for k in cfg["only"] or [""] if cfg["only"] != ["all"] and k not in ACTIONS]
    bad += [f"vps={v!r}" for v in cfg["vps"] or [""] if v not in VPS]
    bad += [f"{k}={cfg[k]}" for k in ("n", "keys") if cfg[k] < 1]
    if bad:
        raise ValueError(f"typing bench: {', '.join(bad)}; only = all or {'+'.join(ACTIONS)}, vps = {'+'.join(VPS)}, n and keys >= 1")


def flows(res: dict) -> list[tuple[str, dict]]:
    return [(vp, f) for vp, r in res.items() for f in [*r.get("timing", []), *([r["counts"]] if "counts" in r else [])]]


def problems(cfg: dict, flow: dict) -> list[str]:
    acts, world, started = flow["acts"], flow["world"], flow["started"]
    only = ACTIONS if cfg["only"] == ["all"] else cfg["only"]
    names = dict.fromkeys([*(n for k in only for n in ACTIONS[k]), *started])
    out = []
    for name in names:
        a, want = acts.get(name, {}), started.get(name, 0)
        n = a.get("n", 0)
        if n < 1 or n < PAINTED_MIN * want:
            out.append(f"{name}: {n} of {want} painted")
        if a.get("not_ready"):
            out.append(f"{name}: {a['not_ready']} never reached the painted end state")
        if "trace" in flow and name not in flow["trace"]:
            out.append(f"{name}: not in the trace")
    if "trace" in flow and not flow["commits"]:
        out.append("no React commit counted")
    if world.get("rows", 0) < cfg["rows"]:
        out.append(f"{world.get('rows', 0)} of {cfg['rows']} rows loaded")
    for chat in ("opened", *(["whale"] if "whale" in only else [])):
        if (got := world["loaded"].get(chat, 0)) < cfg["msgs"]:
            out.append(f"{chat} chat: {got} of {cfg['msgs']} bubbles loaded")
    return out + [f"page error: {e}" for e in flow["errors"]]


def summary(acts: list[dict], cpu: dict[str, list[tuple[float, float]]] | None = None) -> dict:
    out = {}
    for name in dict.fromkeys(a["name"] for a in acts):
        rows = [a for a in acts if a["name"] == name]
        keys = name.startswith("typing")
        paint, work, proc, delay, shown, ready = [], [], [], [], [], []
        for a in rows:
            evs = [e for e in a["events"] if e["paint"] is not None and e["end"] is not None]
            if keys:
                evs = [e for e in evs if e["type"] == "keydown"]
            seen = [e["shown"] or 8 for e in evs]
            shown.extend(seen if keys else ([max(seen)] if seen else []))
            per = [(e["paint"] - e["at"], (e["start"] - e["at"]) + (min(e["end"], e["frame"]) - e["start"]) + (e["paint"] - e["frame"]),
                    min(e["end"], e["frame"]) - e["start"], e["start"] - e["at"]) for e in evs]
            for xs, k in ((paint, 0), (work, 1), (proc, 2), (delay, 3)):
                vals = [p[k] for p in per]
                xs.extend(vals if keys else ([max(vals)] if vals else []))
            if a["ready"] and (a["readyAt"] or 0) > 0 and a["events"]:
                ready.append(a["readyAt"] - a["events"][0]["at"])
        r = {"n": len(paint)}
        for k, xs in (("paint", paint), ("work", work), ("proc", proc), ("delay", delay), ("shown", shown), ("ready", ready)):
            if xs:
                r[k] = {"p50": pct(xs, 0.5), "p95": pct(xs, 0.95), "max": round(max(xs), 1)}
        r["not_ready"] = sum(1 for a in rows if a["ready"] and (a["readyAt"] or 0) <= 0)
        r["loaf_max"] = round(max(a["loaf"] for a in rows), 1)
        out[name] = r
        per_n = r["n"] if keys else len(rows)
        if not per_n:
            continue
        if spent := (cpu or {}).get(name):
            per = per_n / len(rows)
            r["cpu"] = {"task": round(statistics.median(t for t, _ in spent) / per, 1), "script": round(statistics.median(x for _, x in spent) / per, 1)}
        for k in ("commits", "renders"):
            r[k] = round(sum(a[k] for a in rows) / per_n, 2)
        for k in ("by", "storage", "net"):
            c = Counter()
            for a in rows:
                c.update(a[k])
            r[k] = {x: round(v / per_n, 2) for x, v in c.most_common(40)}
            if k != "by":
                r[f"{k}_n"] = round(sum(c.values()) / per_n, 2)
    return out


def trace_summary(raw: bytes) -> dict:
    evs = json.loads(raw)["traceEvents"]
    marks = [e for e in evs if e.get("cat", "").startswith("blink.user_timing") and e.get("name", "").startswith("tb-")]
    if not marks:
        return {}
    pid, tid = marks[0]["pid"], marks[0]["tid"]
    marks = sorted((e for e in marks if e["pid"] == pid), key=lambda e: e["ts"])
    wins, open_ = [], {}
    for m in marks:
        kind, name, i = m["name"].split("|")
        if kind == "tb-begin":
            open_[(name, i)] = m["ts"]
        elif (name, i) in open_:
            wins.append((name, open_.pop((name, i)), m["ts"]))
    main = sorted((e for e in evs if e["pid"] == pid and e["tid"] == tid and e.get("ph") == "X"), key=lambda e: (e["ts"], -e.get("dur", 0)))
    out: dict[str, dict] = {}
    wi = 0
    script_until, stacks = 0.0, {}
    for e in main:
        ts, dur, name = e["ts"], e.get("dur", 0), e["name"]
        if name in SCRIPT:
            script_until = max(script_until, ts + dur)
        while wi < len(wins) and ts > wins[wi][2]:
            wi += 1
        if wi >= len(wins):
            break
        if ts < wins[wi][1]:
            continue
        r = out.setdefault(wins[wi][0], {"n": 0, "task_max": 0.0, "script_ms": 0.0, "style_ms": 0.0, "layout_ms": 0.0, "paint_ms": 0.0,
                                         "styles": 0, "restyled": 0, "restyled_max": 0, "layouts": 0, "forced_style": 0, "forced_layout": 0, "native": 0, "dirty_max": 0})
        if name in ("RunTask", "ThreadControllerImpl::RunTask"):
            r["task_max"] = max(r["task_max"], dur / 1000)
        nested = ts + dur <= script_until and name in ("UpdateLayoutTree", "Layout")
        a = e.get("args") or {}
        stack = (a.get("beginData") or {}).get("stackTrace") or (a.get("data") or {}).get("stackTrace") or []
        forced = nested and bool(stack)
        r["native"] += nested and not stack
        if name == "UpdateLayoutTree":
            n = a.get("elementCount", 0)
            r["styles"] += 1
            r["restyled"] += n
            r["restyled_max"] = max(r["restyled_max"], n)
            r["style_ms"] += dur / 1000
            r["forced_style"] += forced and n > 0
        elif name == "Layout":
            r["layouts"] += 1
            r["layout_ms"] += dur / 1000
            r["forced_layout"] += forced
        elif name in FRAME_WORK:
            r["paint_ms"] += dur / 1000
        elif name in SCRIPT and script_until == ts + dur:
            r["script_ms"] += dur / 1000
        if name == "Layout":
            r["dirty_max"] = max(r["dirty_max"], (a.get("beginData") or {}).get("dirtyObjects", 0))
        if forced and (name == "Layout" or a.get("elementCount", 0)):
            key = " < ".join(f"{f.get('functionName') or 'anon'}@{f.get('url', '').rsplit('/', 1)[-1]}:{f.get('lineNumber')}:{f.get('columnNumber')}" for f in stack[:5])
            stacks.setdefault(wins[wi][0], Counter())[f"{name} {key}"] += 1
    for name, r in out.items():
        r["n"] = sum(1 for w in wins if w[0] == name)
        for k in list(r):
            if isinstance(r[k], float):
                r[k] = round(r[k], 1)
        r["forced_by"] = dict(stacks.get(name, Counter()).most_common(12))
    return out


async def viewport(pw, base: str, cookies: list[dict], world: dict, vp: str, cfg: dict, launch: list[str], ua: str, out: Path | None) -> dict:
    browser = await pw.chromium.launch(args=launch)
    try:
        size = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True, "has_touch": True,
                "user_agent": ua} if vp == "phone" else {"viewport": {"width": 1440, "height": 900}}
        bctx = await browser.new_context(service_workers="block", timezone_id="Europe/Ljubljana", **size)
        await bctx.add_init_script(PROBE)
        await bctx.add_cookies(cookies)
        page = await bctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)[:300]))
        cdp = await bctx.new_cdp_session(page)
        d = Driver(page, cdp, world, vp == "phone")
        got = {"world": await prepare(d, base, cfg["rows"], cfg["msgs"])}
        if out:
            await page.screenshot(path=str(out / f"{vp}.png"))
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": cfg["cpu"]})
        await cdp.send("Performance.enable", {"timeDomain": "threadTicks"})
        if cfg["trace"]:
            await page.evaluate("window.__tb.count(true)")
            await browser.start_tracing(page=page, categories=CATEGORIES)
        try:
            await flow(d, cfg)
        except Exception as e:
            print(f"typing bench {vp}: {e}", flush=True)
            if out:
                await page.screenshot(path=str(out / f"{vp}-failed.png"))
            raise
        got["world"] |= {"loaded": d.loaded, "mounted": d.mounted}
        acts = await page.evaluate("window.__tb.take()")
        got |= {"acts": summary(acts, d.cpu), "started": dict(d.started), "commits": sum(a["commits"] for a in acts)}
        if cfg["trace"]:
            raw = await browser.stop_tracing()
            got["trace"] = trace_summary(raw)
            if out and cfg.get("keep_trace"):
                (out / f"{vp}-trace.json").write_bytes(raw)
        if out:
            await page.screenshot(path=str(out / f"{vp}-after.png"))
        got["errors"] = errors
        return got
    finally:
        await browser.close()


async def measure(pw, base: str, cookies: list[dict], world: dict, cfg: dict, launch: list[str], ua: str, out: Path | None) -> dict:
    res: dict[str, dict] = {vp: {} for vp in cfg["vps"]}
    for rep in range(cfg["reps"]):
        for vp in cfg["vps"]:
            r = await viewport(pw, base, cookies, {**world, "run": f"{world['run']}{vp[0]}{rep}"}, vp, {**cfg, "trace": False}, launch, ua, out)
            res[vp].setdefault("timing", []).append(r)
    if cfg["counts"]:
        for vp in cfg["vps"]:
            res[vp]["counts"] = await viewport(pw, base, cookies, {**world, "run": f"{world['run']}{vp[0]}c"}, vp, {**cfg, "trace": True}, launch, ua, out)
    return res


def table(res: dict) -> list[str]:
    lines = []
    for vp, r in res.items():
        t, c = r.get("timing", []), r.get("counts") or {}
        lines.append(f"{vp}: {json.dumps((t[0] if t else c)['world'])}")
        lines.append(f"  {'action':14}{'n':>5}{'paint p50/p95/max':>22}{'shown p50/p95/max':>20}{'ready p50/p95':>16}{'cpu task/js':>14}{'frame':>8}"
                     f"{'commits':>9}{'renders':>9}{'store':>7}{'net':>6}{'forcedS/L':>11}{'restyled':>10}{'max':>7}")
        names = dict.fromkeys(n for x in [*t, c] for n in x.get("acts", {}))
        for name in names:
            rows = [x["acts"][name] for x in t if name in x["acts"]]
            med = lambda k, q: round(statistics.median([x[k][q] for x in rows if k in x]), 1) if any(k in x for x in rows) else "-"  # noqa: B023,E731
            ca, tr = c.get("acts", {}).get(name, {}), c.get("trace", {}).get(name, {})
            per = max(1, ca.get("n", 1))
            forced = "/".join(str(round(tr[k] / per, 1)) for k in ("forced_style", "forced_layout")) if tr else "-/-"
            lines.append(
                f"  {name:14}{(rows[0] if rows else ca).get('n', 0):>5}"
                f"{'/'.join(str(med('paint', q)) for q in ('p50', 'p95', 'max')):>22}"
                f"{'/'.join(str(med('shown', q)) for q in ('p50', 'p95', 'max')):>20}"
                f"{'/'.join(str(med('ready', q)) for q in ('p50', 'p95')):>16}{'/'.join(str(med('cpu', q)) for q in ('task', 'script')):>14}{max([x['loaf_max'] for x in rows], default=0):>8}"
                f"{ca.get('commits', '-'):>9}{ca.get('renders', '-'):>9}{ca.get('storage_n', '-'):>7}{ca.get('net_n', '-'):>6}"
                f"{forced:>11}{round(tr['restyled'] / per, 1) if tr else '-':>10}{tr.get('restyled_max', '-'):>7}")
    return lines


async def hold(release: Path, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end and not release.exists():
        await asyncio.sleep(0.5)


async def _cli(world_file: str, *sets: str) -> int:
    from playwright.async_api import async_playwright

    from slop.actors.ui import LAUNCH_ARGS

    d = json.loads(Path(world_file).read_text())
    cfg = {**d["cfg"], **{k: json.loads(v) for k, v in (s.split("=", 1) for s in sets)}}
    check_cfg(cfg)
    out = Path(world_file).with_name(f"cli-{int(time.time())}")
    out.mkdir()
    ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
    async with async_playwright() as pw:
        res = await measure(pw, d["base"], d["cookies"], {**d["world"], "run": str(int(time.time()) % 100000)}, cfg, LAUNCH_ARGS, ua, out)
    (out / "res.json").write_text(json.dumps(res, indent=1))
    done = flows(res)
    bad = [f"{vp}: {p}" for vp, f in done for p in problems(cfg, f)] or ([] if done else ["nothing measured"])
    print("\n".join(table(res)), out, *(f"PROBLEM {b}" for b in bad), sep="\n")
    return 1 if bad else 0


if __name__ == "__main__":
    import sys

    sys.exit(asyncio.run(_cli(*sys.argv[1:])))
