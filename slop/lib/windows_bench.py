from __future__ import annotations

import asyncio
import importlib
import itertools
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

PROBE = Path(__file__).with_name("windows_probe.js").read_text()
CHROME_ARGS = ["--headless=new", "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check", "--disable-popup-blocking",
               "--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-sandbox", "--window-size=1440,900"]
BOOT_TRIES = 200
WORDS = "hey babe thinking about you all day "
WINDOW_S = 30
LINES = ("heap_mb", "pss_mb", "nodes", "detached", "listeners", "timers", "observers", "rq", "rq_observers", "storage_keys", "storage_kb",
         "idb", "blobs", "blobs_cached", "blobs_leaked", "channels", "streams")
ACTIONS = ("type_key", "send", "open_chat", "vault_open", "vault_close", "live_bubble", "live_row")

CENTER_JS = """((sel, text) => {
  const el = [...document.querySelectorAll(sel)].find((e) => e.checkVisibility() && (!text || `${e.textContent} ${e.ariaLabel} ${e.title}`.includes(text)));
  if (!el) return null;
  el.scrollIntoView({ block: "nearest" });
  const r = el.getBoundingClientRect();
  return [r.left + Math.min(r.width / 2, 90), r.top + r.height / 2];
})"""


def check_cfg(cfg: dict) -> None:
    bad = [f"{k}={cfg[k]}" for k in ("reps", "warm", "every", "keys") if cfg[k] < 1] + [f"wins={n}" for n in cfg["wins"] if n < 1]
    if cfg["cycles"] <= cfg["warm"]:
        bad.append(f"cycles={cfg['cycles']}")
    if bad:
        raise ValueError(f"windows bench: {', '.join(bad)}; reps, wins, warm, every and keys >= 1, cycles > warm")


def builds(other: str) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for path in (Path(x).expanduser() for x in other.split("+") if x):
        name = path.resolve().parent.name if path.name == "app" else path.name
        if name in ("this", *out):
            raise ValueError(f"other={path}: a second build named {name!r} would replace the first; rename its folder")
        out[name] = path
    return out


def pct(xs: list[float], q: float) -> float | None:
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 1) if s else None


class Tab:
    def __init__(self, chrome: "Chrome", sid: str, target: str):
        self.chrome, self.sid, self.target = chrome, sid, target

    async def send(self, method: str, **params):
        return await self.chrome.send(method, self.sid, **params)

    async def js(self, expr: str):
        r = await self.send("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True, userGesture=True)
        if d := r.get("exceptionDetails"):
            raise RuntimeError(f"windows bench: {(d.get('exception') or {}).get('description', d)}"[:600])
        return r["result"].get("value")

    async def until(self, expr: str, timeout_s: float = 30.0):
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            try:
                if v := await self.js(expr):
                    return v
            except RuntimeError as e:
                if "__wb" not in str(e) and "null" not in str(e):
                    raise
            await asyncio.sleep(0.05)
        raise RuntimeError(f"windows bench: timed out on {expr[:160]}")

    async def shot(self, path: Path) -> None:
        import base64

        path.write_bytes(base64.b64decode((await self.send("Page.captureScreenshot", format="png"))["data"]))


class Chrome:
    def __init__(self, exe: str, args: list[str], detail: bool):
        self.exe, self.args, self.detail = exe, args, detail
        self.ids, self.waits, self.tabs, self.chunks = itertools.count(1), {}, [], []
        self.proc = self.reader = self.ws = None

    async def __aenter__(self) -> "Chrome":
        self.dir = tempfile.mkdtemp(prefix="nh42-")
        try:
            return await self._start()
        except BaseException:
            await self.__aexit__()
            raise

    async def _start(self) -> "Chrome":
        import websockets

        self.proc = subprocess.Popen([self.exe, *CHROME_ARGS, *self.args, f"--user-data-dir={self.dir}", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        port = Path(self.dir) / "DevToolsActivePort"
        for _ in range(BOOT_TRIES):
            if port.exists() and len(port.read_text().split("\n")) >= 2:
                break
            await asyncio.sleep(0.1)
        num, ws = port.read_text().split("\n")[:2]
        self.ws = await websockets.connect(f"ws://127.0.0.1:{num}{ws}", max_size=None)
        self.reader = asyncio.create_task(self._read())
        await self.send("Target.setAutoAttach", autoAttach=True, waitForDebuggerOnStart=True, flatten=True)
        for _ in range(100):
            if self.tabs:
                return self
            await asyncio.sleep(0.05)
        raise RuntimeError("windows bench: Chromium opened no page")

    async def __aexit__(self, *_a) -> None:
        import signal

        if self.reader:
            self.reader.cancel()
        try:
            if self.proc:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.proc.wait(timeout=10)
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)

    async def _read(self) -> None:
        async for raw in self.ws:
            m = json.loads(raw)
            if fut := self.waits.pop(m.get("id"), None):
                if not fut.done():
                    fut.set_result(m)
            elif m.get("method") == "HeapProfiler.addHeapSnapshotChunk":
                self.chunks.append(m["params"]["chunk"])
            elif m.get("method") == "Target.attachedToTarget":
                asyncio.create_task(self._attached(m["params"]))
            elif m.get("method") == "Target.detachedFromTarget":
                self.tabs[:] = [t for t in self.tabs if t.sid != m["params"]["sessionId"]]

    async def _attached(self, p: dict) -> None:
        sid, info = p["sessionId"], p["targetInfo"]
        if info["type"] == "page":
            await self.send("Page.enable", sid)
            await self.send("Page.addScriptToEvaluateOnNewDocument", sid,
                            source=PROBE.replace("__DETAIL__", "true" if self.detail else "false"))
            await self.send("Performance.enable", sid)
            self.tabs.append(Tab(self, sid, info["targetId"]))
        await self.send("Runtime.runIfWaitingForDebugger", sid)

    async def send(self, method: str, sid: str | None = None, **params):
        i = next(self.ids)
        fut = self.waits[i] = asyncio.get_running_loop().create_future()
        await self.ws.send(json.dumps({"id": i, "method": method, "params": params, **({"sessionId": sid} if sid else {})}))
        m = await asyncio.wait_for(fut, 90)
        if "error" in m:
            raise RuntimeError(f"windows bench: {method}: {m['error']}")
        return m["result"]

    def pids(self) -> dict[int, str]:
        out = {}
        for d in Path("/proc").glob("[0-9]*"):
            try:
                if os.getpgid(int(d.name)) == self.proc.pid:
                    cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
                    kind = next((x.split("=")[1] for x in cmd.split() if x.startswith("--type=")), "browser")
                    out[int(d.name)] = kind
            except (ProcessLookupError, FileNotFoundError, PermissionError):
                continue
        return out

    def pss(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for pid, kind in self.pids().items():
            try:
                txt = Path(f"/proc/{pid}/smaps_rollup").read_text()
            except (OSError, ProcessLookupError):
                continue
            kb = next((int(line.split()[1]) for line in txt.splitlines() if line.startswith("Pss:")), 0)
            out[kind] = round(out.get(kind, 0) + kb / 1024, 1)
        return out


class Shift:
    def __init__(self, chrome: Chrome, world: dict, push, cfg: dict):
        self.c, self.w, self.push, self.cfg = chrome, world, push, cfg
        self.wins: list[Tab] = []
        self.act: dict[str, list[tuple[int, float]]] = {a: [] for a in ACTIONS}
        self.sent: list[str] = []
        self.missed: list[str] = []
        self.n = 0
        self.at = None

    async def open(self, base: str, cookies: list[dict], wins: int) -> None:
        await self.c.send("Storage.setCookies", cookies=cookies)
        first = self.c.tabs[0]
        await first.send("Page.navigate", url=f"{base}/messages-pro")
        await first.until("!!window.__wb && document.querySelectorAll('[data-chat-row]').length > 5", 60)
        self.wins = [first]
        w = self.w
        for i in range(1, wins):
            url = f"/messages-pro/{w['account']}/{w['fans'][i]}" if i % 2 else "/messages-pro"
            await first.js(f"void window.open({json.dumps(url)}, '_blank'{', ' + json.dumps('popup') if i % 2 else ''})")
            end = time.monotonic() + WINDOW_S
            while len(self.c.tabs) <= i:
                if time.monotonic() > end:
                    raise RuntimeError(f"windows bench: window {i + 1} of {wins} never opened")
                await asyncio.sleep(0.05)
            t = self.c.tabs[i]
            await t.until("!!window.__wb && document.querySelectorAll('[data-chat-row],[data-msg-id]').length > 5", 60)
            self.wins.append(t)
        await asyncio.sleep(2.5)

    def same_windows(self) -> None:
        if len(self.c.tabs) != len(self.wins):
            raise RuntimeError(f"windows bench: {len(self.c.tabs)} tabs at the end, {len(self.wins)} opened")

    async def focus(self, t: Tab) -> None:
        if self.at is not t:
            await self.c.send("Target.activateTarget", targetId=t.target)
            self.at = t
            await asyncio.sleep(0.15)

    async def timed(self, t: Tab, name: str, ready: str, value: str, do, wall: bool = False) -> bool:
        await t.js(f"window.__wb.begin({json.dumps(ready)}, {json.dumps(value)}, {time.time() * 1000 if wall else 0})")
        await do()
        ms = await t.js("window.__wb.wait(10000)")
        await t.js("window.__wb.end()")
        if ms is None or ms < 0:
            self.missed.append(f"{self.n} {name} {value} {ms}")
            return False
        self.act[name].append((self.n, round(ms, 1)))
        return True

    async def center(self, t: Tab, sel: str, text: str | None = None) -> list[float]:
        return await t.until(f"{CENTER_JS}({json.dumps(sel)}, {json.dumps(text)})", 10)

    async def press(self, t: Tab, at: list[float]) -> None:
        m = {"x": at[0], "y": at[1], "button": "left", "clickCount": 1}
        await t.send("Input.dispatchMouseEvent", type="mouseMoved", x=at[0], y=at[1])
        await t.send("Input.dispatchMouseEvent", type="mousePressed", **m)
        await t.send("Input.dispatchMouseEvent", type="mouseReleased", **m)

    async def key(self, t: Tab, ch: str) -> None:
        enter = ch == "\r"
        base = {"key": "Enter" if enter else ch, "code": "Enter" if enter else "Space" if ch == " " else f"Key{ch.upper()}",
                "windowsVirtualKeyCode": 13 if enter else 32 if ch == " " else ord(ch.upper())}
        await t.send("Input.dispatchKeyEvent", type="keyDown", text=ch, **base)
        await t.send("Input.dispatchKeyEvent", type="keyUp", **base)

    async def typing(self, t: Tab, keys: int, gap_s: float) -> list[float]:
        await t.js("[...document.querySelectorAll('textarea')].find((e) => e.checkVisibility()).focus({ preventScroll: true })")
        await t.js("window.__wb.typing(true)")
        for k in range(keys):
            await self.key(t, WORDS[k % len(WORDS)])
            await asyncio.sleep(gap_s)
        await asyncio.sleep(0.1)
        return await t.js("window.__wb.typing(false)")

    async def cycle(self) -> None:
        i, w = self.n, self.w
        win = i % len(self.wins)
        t = self.wins[win]
        await self.focus(t)
        fans = w["fans"]
        solo = win % 2 == 1
        fan = fans[win] if solo else fans[len(self.wins) + i % (len(fans) - len(self.wins))]
        mark = f"live{w['run']}n{i}x"
        for k in range(self.cfg["lines"] - 1 if solo else 0):
            await self.push(fan, f"line{i}k{k}")
        await self.timed(t, "live_bubble" if solo else "live_row", "text" if solo else "row", mark, lambda: self.push(fan, mark), wall=True)
        if not solo:
            at = await self.center(t, "[data-chat-row]", mark)
            await self.timed(t, "open_chat", "bubble", mark, lambda: self.press(t, at))
        self.act["type_key"] += [(i, round(x, 1)) for x in await self.typing(t, self.cfg["keys"], self.cfg["gap_s"])]
        text = "".join(WORDS[k % len(WORDS)] for k in range(self.cfg["keys"])) + f"s{w['run']}n{i}x"
        for ch in f"s{w['run']}n{i}x":
            await self.key(t, ch)
        if self.cfg["photos"]:
            await t.js("window.__wb.photo()")
            await asyncio.sleep(self.cfg["upload_s"])
        if await self.timed(t, "send", "text", f"s{w['run']}n{i}x", lambda: self.key(t, "\r")):
            self.sent.append(text)
        if self.cfg["vault"]:
            at = await self.center(t, "button", "Vault")
            await self.timed(t, "vault_open", "vault", "", lambda: self.press(t, at))
            at = await self.center(t, 'button[aria-label="Close"]')
            await self.timed(t, "vault_close", "gone", "", lambda: self.press(t, at))
        self.n += 1

    async def gc(self) -> None:
        for _ in range(2):
            for t in self.wins:
                await t.send("HeapProfiler.collectGarbage")
            await asyncio.sleep(0.3)

    async def measure(self) -> dict:
        await asyncio.sleep(self.cfg["settle_s"])
        await self.gc()
        states = [await t.js("window.__wb.state()") for t in self.wins]
        await self.gc()
        met = [{m["name"]: m["value"] for m in (await t.send("Performance.getMetrics"))["metrics"]} for t in self.wins]
        dom = await self.wins[0].send("Memory.getDOMCounters")
        live_nodes = 0
        for t in self.wins:
            live_nodes += await t.js("(() => { let n = 0; const w = document.createTreeWalker(document, NodeFilter.SHOW_ALL); while (w.nextNode()) n++; return n; })()")
        pss = self.c.pss()
        add = lambda k: sum(s[k] for s in states)  # noqa: E731
        return {
            "cycle": self.n, "heap_mb": round(max(m["JSHeapUsedSize"] for m in met) / 1e6, 2), "pss_mb": round(sum(pss.values()), 1), "pss": pss,
            "nodes": dom["nodes"], "detached": dom["nodes"] - live_nodes, "listeners": dom["jsEventListeners"], "documents": dom["documents"],
            "timers": add("timers"), "observers": sum(sum(s["observers"].values()) for s in states), "rq": add("rq"), "rq_observers": add("rqObservers"),
            "storage_keys": states[0]["storageKeys"], "storage_kb": round(states[0]["storageBytes"] / 1000, 1), "idb": sum(states[0]["idb"].values()),
            "blobs": add("blobs"), "blobs_cached": add("blobsCached"), "blobs_leaked": add("blobsLeaked"), "channels": add("channels"), "streams": add("streams"), "wins": states,
        }

    async def grown(self) -> list[dict]:
        out = []
        for i, t in enumerate(self.wins):
            for kind in ("Map", "Set", "Array"):
                proto = (await t.send("Runtime.evaluate", expression=f"{kind}.prototype", objectGroup="q"))["result"]["objectId"]
                objs = (await t.send("Runtime.queryObjects", prototypeObjectId=proto, objectGroup="q"))["objects"]["objectId"]
                r = await t.send("Runtime.callFunctionOn", objectId=objs, functionDeclaration=f"function() {{ return window.__wb.grown(this, '{kind}'); }}", returnByValue=True)
                out += [{"win": i, "kind": kind, **x} for x in r["result"]["value"] or []]
                await t.send("Runtime.releaseObjectGroup", objectGroup="q")
        return out

    async def heap(self, top: int = 60) -> dict[str, list[float]]:
        self.c.chunks.clear()
        await self.wins[0].send("HeapProfiler.takeHeapSnapshot", reportProgress=False)
        snap = json.loads("".join(self.c.chunks))
        self.c.chunks.clear()
        return heap_groups(snap, top)

    async def idle(self, seconds: float) -> dict:
        names = ("TaskDuration", "ScriptDuration", "LayoutCount", "RecalcStyleCount")
        read = lambda t: t.send("Performance.getMetrics")  # noqa: E731
        c0 = [await t.js("window.__wb.take()") for t in self.wins]
        m0 = {m["name"]: m["value"] for m in (await read(self.wins[0]))["metrics"]}
        await asyncio.sleep(seconds)
        m1 = {m["name"]: m["value"] for m in (await read(self.wins[0]))["metrics"]}
        c1 = [await t.js("window.__wb.take()") for t in self.wins]
        return {"s": seconds, **{k: round(m1[k] - m0[k], 4) for k in names}, "counts": [delta(a, b) for a, b in zip(c0, c1, strict=True)]}


def heap_groups(snap: dict, top: int) -> dict[str, list[float]]:
    meta = snap["snapshot"]["meta"]
    fields, kinds = meta["node_fields"], meta["node_types"][0]
    step, at = len(fields), {k: fields.index(k) for k in ("type", "name", "self_size")}
    nodes, names, sums = snap["nodes"], snap["strings"], {}
    for i in range(0, len(nodes), step):
        kind = kinds[nodes[i + at["type"]]]
        g = f"{kind} {names[nodes[i + at['name']]][:60]}" if kind in ("object", "native", "closure", "hidden", "array") else kind
        row = sums.setdefault(g, [0, 0])
        row[0] += 1
        row[1] += nodes[i + at["self_size"]]
    return {g: [n, round(b / 1000, 1)] for g, (n, b) in sorted(sums.items(), key=lambda x: -x[1][1])[:top]}


def delta(a, b):
    if isinstance(b, dict):
        return {k: v for k, x in b.items() if (v := delta(a.get(k) or ({} if isinstance(x, dict) else 0), x))}
    return b - a


async def leg(exe: str, launch: list[str], base: str, cookies: list[dict], world: dict, push, cfg: dict, wins: int, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    async with Chrome(exe, launch, cfg["detail"]) as chrome:
        s = Shift(chrome, world, push, cfg)
        try:
            await s.open(base, cookies, wins)
            c0 = None
            marks, grew, heaps = [], [], []
            t0 = time.monotonic()
            while s.n < cfg["cycles"]:
                await s.cycle()
                if s.n == cfg["warm"] or s.n == cfg["cycles"] or (s.n > cfg["warm"] and (s.n - cfg["warm"]) % cfg["every"] == 0):
                    marks.append(await s.measure())
                    if cfg["detail"]:
                        grew.append(await s.grown())
                    if cfg["heap"]:
                        heaps.append(await s.heap())
                    c0 = c0 or [await t.js("window.__wb.take()") for t in s.wins]
            c1 = [await t.js("window.__wb.take()") for t in s.wins]
            took = round(time.monotonic() - t0, 1)
            s.same_windows()
            idle = await s.idle(cfg["idle_s"]) if cfg["idle_s"] else None
            for i, t in enumerate(s.wins):
                await s.focus(t)
                await t.shot(out / f"win{i}.png")
        except Exception:
            for i, t in enumerate(s.wins or chrome.tabs):
                try:
                    await asyncio.wait_for(t.shot(out / f"failed{i}.png"), 10)
                except Exception:  # noqa: BLE001 — keep the first error
                    pass
            raise
    res = {"wins": wins, "cycles": s.n, "seconds": took, "marks": marks, "grew": grew, "heaps": heaps, "acts": s.act, "sent": s.sent, "missed": s.missed, "idle": idle,
           "counts": [delta(a, b) for a, b in zip(c0, c1, strict=True)]}
    (out / "leg.json").write_text(json.dumps(res, indent=1))
    return res


def growth(marks: list[dict]) -> dict[str, dict]:
    warm, last = marks[0], marks[-1]
    n = max(1, last["cycle"] - warm["cycle"])
    return {k: {"warm": warm[k], "mid": marks[len(marks) // 2][k], "final": last[k], "x": round(last[k] / warm[k], 2) if warm[k] else None,
                "per_cycle": round((last[k] - warm[k]) / n, 3)} for k in LINES}


def blind(marks: list[dict]) -> list[str]:
    return [f"cycle {m['cycle']} window {i + 1}" for m in marks for i, s in enumerate(m["wins"]) if not s["rq"]]


def action_stats(res: dict, warm: int) -> dict[str, dict]:
    out = {}
    for a, rows in res["acts"].items():
        xs = [ms for i, ms in rows if i >= warm]
        half = len(xs) // 2
        if xs:
            out[a] = {"n": len(xs), "p50": pct(xs, 0.5), "p95": pct(xs, 0.95), "max": max(xs), "p50_early": pct(xs[:half], 0.5), "p50_late": pct(xs[half:], 0.5)}
    return out


def table(name: str, res: dict, warm: int) -> list[str]:
    lines = [f"== {name}: {res['wins']} window(s), {res['cycles']} cycles in {res['seconds']} s, missed {len(res['missed'])}",
             f"  {'line':14}{'warm':>9}{'mid':>9}{'final':>9}{'x':>7}{'/cycle':>9}"]
    lines += [f"  {k:14}{g['warm']:>9}{g['mid']:>9}{g['final']:>9}{g['x'] or '-':>7}{g['per_cycle']:>9}" for k, g in growth(res["marks"]).items()]
    lines.append(f"  {'action ms':14}{'n':>5}{'p50':>8}{'p95':>8}{'max':>8}{'early':>8}{'late':>8}")
    lines += [f"  {k:14}{a['n']:>5}{a['p50']:>8}{a['p95']:>8}{a['max']:>8}{a['p50_early'] or 0:>8}{a['p50_late'] or 0:>8}" for k, a in action_stats(res, warm).items()]
    if i := res["idle"]:
        lines.append(f"  idle {i['s']} s: main thread {i['TaskDuration'] * 1000:.0f} ms, script {i['ScriptDuration'] * 1000:.0f} ms, "
                     f"commits {[c.get('commits', 0) for c in i['counts']]}, fetches {[sum((c.get('fetch') or {}).values()) for c in i['counts']]}")
    for k in ("fetch", "storageWrite", "storageEvent", "bcPost", "lock", "winEvent"):
        lines.append(f"  {k} after warm: {[sum((c.get(k) or {}).values()) for c in res['counts']]}")
    lines.append(f"  commits after warm: {[c.get('commits', 0) for c in res['counts']]}")
    return lines


def extra_legs() -> dict:
    mods = (importlib.import_module(f"slop.lib.{m.stem}") for m in sorted(Path(__file__).parent.glob("windows_bench_*_leg.py")))
    return {m.PARAM: m for m in mods}


def one_chat_ok(res: dict) -> bool:
    return bool(res["first_line_found"] and res["row_shift_px"] and all(px is not None and px <= 1 for px in res["row_shift_px"])
                and res["quote_jump"]["shown"])


THREAD_JS = """(() => {
  const row = [...document.querySelectorAll("[data-msg-id]")].find((e) => e.checkVisibility());
  let c = row?.parentElement;
  while (c && !(c.scrollHeight > c.clientHeight && /auto|scroll/.test(getComputedStyle(c).overflowY))) c = c.parentElement;
  if (!c) return null;
  const seen = [...c.querySelectorAll("[data-msg-id]")].filter((e) => {
    const r = e.getBoundingClientRect(), b = c.getBoundingClientRect();
    return r.bottom > b.top && r.top < b.bottom;
  });
  return { rows: c.querySelectorAll("[data-msg-id]").length, nodes: c.querySelectorAll("*").length, fromBottom: Math.round(c.scrollHeight - c.scrollTop - c.clientHeight),
           top: seen[0]?.dataset.msgId, topAt: Math.round(seen[0]?.getBoundingClientRect().top ?? 0), last: seen.at(-1)?.textContent.slice(0, 60) };
})()"""


async def one_chat_leg(exe: str, launch: list[str], base: str, cookies: list[dict], world: dict, push, cfg: dict, lines: int, phone: bool, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    async with Chrome(exe, launch, cfg["detail"]) as chrome:
        t = chrome.tabs[0]
        await chrome.send("Storage.setCookies", cookies=cookies)
        if phone:
            await t.send("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=2, mobile=True)
            await t.send("Emulation.setTouchEmulationEnabled", enabled=True)
        fan = world["fans"][1]
        await t.send("Page.navigate", url=f"{base}/messages-pro/{world['account']}/{fan}")
        await t.until("!!window.__wb && document.querySelectorAll('[data-msg-id]').length > 5", 60)
        await asyncio.sleep(2)
        marks = [await t.js(THREAD_JS)]
        first = None
        for i in range(lines):
            mid = await push(fan, f"chat{world['run']}n{i}x")
            first = first or mid
            await asyncio.sleep(0.12)
            if (i + 1) % 40 == 0:
                await asyncio.sleep(0.8)
                marks.append(await t.js(THREAD_JS))
        await asyncio.sleep(1.5)
        end = await t.js(THREAD_JS)
        await t.shot(out / "bottom.png")
        find = "[...document.querySelectorAll('[data-msg-id]')].find((e) => e.checkVisibility())"
        ups, jumps = [], []
        for _ in range(40):
            before = await t.js(f"(() => {{ const r = {find}; r.scrollIntoView({{ block: 'start' }}); return r.dataset.msgId; }})()")
            at = await t.js(f"document.querySelector('[data-msg-id=\"' + {json.dumps(before)} + '\"]').getBoundingClientRect().top")
            await asyncio.sleep(0.35)
            now = await t.js(f"document.querySelector('[data-msg-id=\"' + {json.dumps(before)} + '\"]')?.getBoundingClientRect().top ?? null")
            jumps.append(None if now is None else round(abs(now - at)))
            ups.append(await t.js(THREAD_JS))
            if await t.js(f"!![...document.querySelectorAll('[data-msg-id]')].find((e) => e.textContent.includes('chat{world['run']}n0x'))"):
                break
        await t.shot(out / "scrolled-up.png")
        found = await t.js(f"document.body.textContent.includes('chat{world['run']}n0x')")
        await t.js(f"(() => {{ let c = {find}; while (c && !(c.scrollHeight > c.clientHeight && /auto|scroll/.test(getComputedStyle(c).overflowY))) c = c.parentElement; c.scrollTop = c.scrollHeight; }})()")
        await asyncio.sleep(1)
        back = await t.js(THREAD_JS)
        await t.shot(out / "back-down.png")
        await push(fan, f"chat{world['run']}reply", reply_to=first)
        quote = (f"[...document.querySelectorAll('[data-msg-id]')].find((e) => e.textContent.includes('chat{world['run']}reply'))"
                 "?.querySelector('[title=\"Jump to quoted message\"]')")
        await t.until(f"!!{quote}", 10)
        await asyncio.sleep(0.5)
        from_rows = (await t.js(THREAD_JS))["rows"]
        await t.js(f"{quote}.click()")
        await asyncio.sleep(2.5)
        shown = await t.js(f"""(() => {{ const r = document.querySelector('[data-msg-id="{first}"]')?.getBoundingClientRect();
          return !!r && r.bottom > 0 && r.top < innerHeight; }})()""")
        landed = await t.js(THREAD_JS)
        await t.shot(out / "quote-jump.png")
    res = {"phone": phone, "lines": lines, "marks": marks, "end": end, "first_line_found": found, "scroll_steps": len(ups), "rows_at_top": ups[-1]["rows"], "row_shift_px": jumps, "back": back,
           "quote_jump": {"rows_before": from_rows, "rows_after": landed["rows"], "shown": shown}}
    (out / "one-chat.json").write_text(json.dumps(res, indent=1))
    return res
