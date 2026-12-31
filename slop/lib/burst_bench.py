from __future__ import annotations

import asyncio
import itertools
import json
import statistics
import time
from collections import Counter
from pathlib import Path

from slop.lib.typing_bench import WORDS, Driver, pct

PROBE = Path(__file__).with_name("burst_probe.js").read_text()
MSG_BASE = 9_800_000_000_000
SETTLE_S = 0.7
PUMP_BACKOFF_MAX_S = 30
REOPEN_S = PUMP_BACKOFF_MAX_S + 15
PHASES = ("idle", "dm_open", "dm_same", "dm_other", "typing_open", "typing_same", "echo_same", "read_other", "responded_other",
          "responded_same", "notif_counts", "refreshed", "sale_other", "floor_open", "floor_row", "mixed")
MIX = ("typing_same", "dm_other", "typing_open", "dm_same", "notif_counts", "dm_other", "typing_same", "read_other", "dm_open",
       "refreshed", "dm_other", "echo_same", "typing_same", "sale_other", "dm_other", "responded_other", "responded_same")
MODES, VPS = ("cost", "typing", "count"), ("desktop", "phone")
SHAPED = ("api2_chat_message", "chat_bumped", "chat_typing")


def check_cfg(cfg: dict) -> None:
    names = (*PHASES, "storm", "gap")
    bad = [f"only={k!r}" for k in cfg["only"] if cfg["only"] != ["all"] and k not in names]
    bad += [f"modes={m!r}" for m in cfg["modes"] if m not in MODES] + [f"vps={v!r}" for v in cfg["vps"] if v not in VPS]
    bad += [f"{k}={cfg[k]}" for k in ("n", "rate", "reps", "cuts", "gaps") if cfg[k] <= 0]
    if "phone" in cfg["vps"] and cfg["only"] == ["floor_row"]:
        bad.append("only='floor_row' on phone, where the list is hidden")
    if bad:
        raise ValueError(f"burst bench: {', '.join(bad)}; only = all or {'+'.join(names)}, modes = {'+'.join(MODES)}, vps = {'+'.join(VPS)}, "
                         "n, rate, reps, cuts and gaps > 0")


def phases(only: list[str], vp: str) -> list[str]:
    return [p for p in PHASES if (p in only or p == "idle" or only == ["all"]) and (p, vp) != ("floor_row", "phone")]


class Events:
    """SSE events a tab scoped to one Creator gets from the relay, as `(type, data, waits)`; waits = the DOM nodes that must show the
    event. Of another Creator's fan the relay sends only the ANY_SCOPE_TYPES (service/events_decide.py): a bump, never the message."""

    def __init__(self, world: dict, base: int = MSG_BASE):
        self.w, self.ids, self.seq, self.n = world, itertools.count(base), itertools.count(1), Counter()

    def _turn(self, key: str, of: list):
        self.n[key] += 1
        return of[(self.n[key] - 1) % len(of)]

    def _fan(self, where: str) -> tuple[str, int]:
        if where == "open":
            return self.w["account"], self.w["fan"]
        if where == "same":
            return self.w["account"], self._turn("same", self.w["cold"])
        acct = self._turn("acct", list(self.w["others"]))
        return acct, self._turn(acct, self.w["others"][acct])

    def _ev(self, kind: str, acct: str, body: dict, waits: list | None = None) -> tuple:
        return kind, {kind: body, "__account_id": acct, "__account_name": f"Creator {acct}", "__st": "__MS__"}, waits or []

    def dm(self, where: str, *, out: bool = False) -> tuple[str, int, dict, list]:
        acct, fan = self._fan(where)
        mid = next(self.ids)
        me = {"id": int(acct) if out else fan, "username": f"u{fan}", "name": self.w.get("names", {}).get(str(fan), f"Fan {fan}")}
        msg = {"id": mid, "text": f"<p>burst {mid % 1_000_000}</p>", "price": 0, "isFree": True, "isOpened": False, "isTip": False,
               "mediaCount": 0, "media": [], "responseType": "message", "fromUser": me, "createdAt": "__ISO__",
               **({"toUser": {"id": fan}} if out else {})}
        return acct, fan, msg, {"open": [["bubble", str(mid)], ["row", str(mid)]], "same": [["row", str(mid)]], "other": []}[where]

    def one(self, kind: str) -> list[tuple]:
        if kind == "floor_row":
            return [("floor", {"row": 3}, [])]
        if kind == "floor_open":
            return [("floor", {"row": 3, "bubble": 1}, []), ("floor", {}, [])]
        kind, _, where = kind.rpartition("_")
        if kind in ("dm", "echo"):
            acct, fan, msg, waits = self.dm(where, out=kind == "echo")
            evs = [] if where == "other" else [self._ev("api2_chat_message", acct, msg, waits)]
            if kind == "dm":
                evs.append(self._ev("chat_bumped", acct, {"fan_id": str(fan), "message_id": str(msg["id"]), "was_unread": False, "created_at": "__ISO__"}))
            return evs
        acct, fan = self._fan(where if where in ("open", "same") else "other")
        if kind == "typing":
            return [self._ev("chat_typing", acct, {"fan_id": fan})]
        if kind == "read":
            return [self._ev("chat_read_changed", acct, {"fan_id": fan, "unread": self.n[acct] % 2, "at": "__ISO__"})]
        k = next(self.seq)
        if where == "counts":
            return [self._ev("notif_counts_changed", acct, {"counters": {"notifications": k % 40, "messages": k % 7}, "id": k, "type": "message"})]
        if where == "refreshed":
            return [self._ev("creator_refreshed", acct, {
                "account_id": acct, "boot": "burst", "seq": k, "now": "__ISO__", "at": "__ISO__", "cycle_s": 30, "live": True, "live_since": "__ISO__",
                "values": {"unread_total": {"n": k % 9, "at": "__ISO__", "v": k, "grey": 0, "amber": 0, "amber_at": None}, "notif_count": k % 9}})]
        mid = next(self.ids)
        if kind == "responded":
            return [self._ev("chat_responded", acct, {"fan_id": fan, "by": "Chatter", "at": "__ISO__", "message": {
                "id": mid, "text": "on it", "createdAt": "__ISO__", "mediaCount": 0, "price": 0}}, [["row", str(mid)]] if where == "same" else None)]
        if kind == "sale":
            return [self._ev("purchase_notified", acct, {"notif_id": mid, "fan_id": fan, "message_id": mid, "amount_cents": 1500,
                                                         "created_at": "__ISO__", "name": f"Fan {fan}", "source": "ppv"}),
                    self._ev("transaction_recorded", acct, {"fan_id": fan, "kind": "ppv"})]
        raise ValueError(kind)

    def phase(self, name: str, count: int) -> list[dict]:
        kinds = itertools.cycle(MIX if name == "mixed" else (name,))
        out: list[tuple] = []
        while name != "idle" and len(out) < count:
            out += self.one(next(kinds))
        return [{"type": t, "data": d, "waits": w} for t, d, w in out[:count]]


SPENT = {"task": "TaskDuration", "script": "ScriptDuration", "style": "RecalcStyleDuration", "layout": "LayoutDuration"}


class Burst(Driver):
    async def _spent(self) -> dict[str, float]:
        got = {m["name"]: m["value"] * 1000 for m in (await self.cdp.send("Performance.getMetrics"))["metrics"]}
        return {k: got.get(name, 0.0) for k, name in SPENT.items()}

    async def begin(self, name: str, mode: str) -> None:
        self.spent0 = await self._spent()
        self.t0 = time.monotonic()
        await self.page.evaluate("([n, m]) => window.__bb.begin(n, m)", [name, mode])

    async def finish(self) -> dict:
        spent = await self._spent()
        wall = time.monotonic() - self.t0
        await self.page.evaluate("window.__bb.end()")
        act = (await self.page.evaluate("window.__bb.take()"))[0]
        return {**act, **{k: v - self.spent0[k] for k, v in spent.items()}, "wall": wall}

    async def profiled(self, name: str, events: list[dict], gap_ms: float, hold_s: float) -> dict:
        await self.cdp.send("Profiler.enable")
        await self.cdp.send("Profiler.setSamplingInterval", {"interval": 100})
        await self.cdp.send("Profiler.start")
        await self.run(name, "cost", events, gap_ms, hold_s)
        return (await self.cdp.send("Profiler.stop"))["profile"]

    async def run(self, name: str, mode: str, events: list[dict], gap_ms: float, hold_s: float) -> dict:
        if mode == "typing":
            await self.clear()
            await self.key("h")
            await asyncio.sleep(0.8)
        await self.begin(name, mode)
        burst = self.page.evaluate("([e, g]) => window.__bb.fire(e, g)", [events, gap_ms])
        jobs = []
        t0 = time.monotonic()
        for k in itertools.count() if mode == "typing" else ():
            if k * 0.03 >= hold_s:
                break
            await asyncio.sleep(max(0.0, t0 + k * 0.03 - time.monotonic()))
            jobs.append(asyncio.create_task(self.key(WORDS[k % len(WORDS)])))
        sent, *_ = await asyncio.gather(burst, *jobs)
        await asyncio.sleep(max(SETTLE_S, hold_s + SETTLE_S - (time.monotonic() - t0)))
        act = await self.finish()
        if mode == "count":
            act["twice"] = await twice(self, act["order"])
        if not sent:
            raise RuntimeError(f"burst bench: no open event stream in {name}")
        await asyncio.sleep(0.8)
        return act


def summary(acts: dict[str, dict[str, list[dict]]]) -> dict:
    out = {}
    idle = statistics.median(a["task"] / a["wall"] for a in acts["idle"]["cost"]) if acts.get("idle", {}).get("cost") else 0.0
    for name, by in acts.items():
        r: dict = {}
        if cost := by.get("cost"):
            fired = max(1, cost[0]["fired"])
            r["events"] = cost[0]["fired"]
            r["ms_ev"] = round(statistics.median(max(0.0, a["task"] - idle * a["wall"]) / fired for a in cost), 2) if cost[0]["fired"] else 0.0
            r["split_ev"] = {k: round(statistics.median(a[k] for a in cost) / fired, 2) for k in SPENT}
            r["sync_ms_ev"] = round(statistics.median(a["sync"] / fired for a in cost), 3)
            r["dropped"] = statistics.median(a["dropped"] for a in cost)
            r["gap_max"] = round(statistics.median(a["gapMax"] for a in cost), 1)
            r["loaf"] = max(a["loaf"] for a in cost)
        if typed := by.get("typing"):
            keys = [k for a in typed for k in a["keys"]]
            r["keys"] = {"n": len(keys), "p50": pct(keys, 0.5), "p95": pct(keys, 0.95), "max": max(keys, default=None),
                         "dropped": statistics.median(a["dropped"] for a in typed)}
        if by.get("count"):
            a = by["count"][-1]
            n = max(1, a["fired"])
            r |= {"commits_ev": round(a["commits"] / n, 2), "commits_frame_max": a["maxCommits"], "renders": a["renders"],
                  "renders_ev": round(sum(a["renders"].values()) / n, 2), "subs_ev": round(a["subscriberCalls"] / n, 2),
                  "observers_ev": round(a["observerCalls"] / n, 2), "missing": a["waiting"], "want": a["waiting"] + len(a["paints"]), "twice": a["twice"], "net": a["net"],
                  "in_order": a["order"] == sorted(a["order"], key=int),
                  "by": dict(Counter(a["by"]).most_common(60)), "late": dict(Counter(a["late"]).most_common(20)), "writes": dict(Counter(a["writes"]).most_common(12))}
            for what in ("bubble", "row"):
                if seen := [p for p in a["paints"] if p[0] == what]:
                    r[f"{what}_ms"] = {"p50": pct([p[1] for p in seen], 0.5), "p95": pct([p[1] for p in seen], 0.95), "max": max(p[1] for p in seen)}
                    r[f"{what}_frames"] = {"p50": pct([p[2] for p in seen], 0.5), "max": max(p[2] for p in seen), "n": len(seen)}
        out[name] = r
    return out


def table(res: dict) -> list[str]:
    lines = [f"  {'phase':16}{'ev':>5}{'ms/ev':>7}{'js/style/layout':>17}{'drop':>6}{'gap':>7}{'key p50/p95/max':>20}{'commit/ev':>10}{'max/fr':>7}"
             f"{'rend/ev':>9}{'compose':>8}{'thread':>7}{'list':>6}{'shell':>6}{'subs/ev':>8}{'bubble fr p50/max':>18}{'miss':>5}"]
    for name, r in res.items():
        k, rend, b = r.get("keys", {}), r.get("renders", {}), r.get("bubble_frames", r.get("row_frames", {}))
        lines.append(f"  {name:16}{r.get('events', '-'):>5}{r.get('ms_ev', '-'):>7}{'/'.join(str(r.get('split_ev', {}).get(q)) for q in ('script', 'style', 'layout')):>17}{r.get('dropped', '-'):>6}{r.get('gap_max', '-'):>7}"
                     f"{'/'.join(str(k.get(q)) for q in ('p50', 'p95', 'max')):>20}{r.get('commits_ev', '-'):>10}{r.get('commits_frame_max', '-'):>7}"
                     f"{r.get('renders_ev', '-'):>9}{rend.get('composer', 0):>8}{rend.get('thread', 0) + rend.get('chat', 0):>7}{rend.get('list', 0):>6}"
                     f"{rend.get('shell', 0):>6}{r.get('subs_ev', '-'):>8}{str(b.get('p50', '-')) + '/' + str(b.get('max', '-')):>18}{r.get('missing', '-'):>5}")
    return lines


async def until(pred, timeout_s: float, every_s: float = 0.1) -> float | None:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if await pred():
            return round(time.monotonic() - t0, 2)
        await asyncio.sleep(every_s)
    return None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())


def clean(got: dict) -> bool:
    return not got["missing"] and got["in_order"] and not got.get("twice") and not got.get("uncut")


def shape_ok(shape: dict) -> bool:
    return all(t in shape for t in SHAPED) and not any(x["missing"] for x in shape.values())


async def twice(d: Burst, ids: list[str]) -> int:
    shown = await d.page.evaluate("(ids) => ids.map((i) => document.querySelectorAll(`[data-msg-id='${i}']`).length)", ids)
    return sum(n > 1 for n in shown)


async def storm(d: Burst, relay, ev: Events, cuts: int) -> dict:
    served: Counter = Counter()
    size: Counter = Counter()

    def on_response(r) -> None:
        path = r.url.split("?")[0].split("/", 3)[-1]
        if "events" not in path and "_next" not in path:
            served[f"{r.status} {path}"] += 1
            size["bytes"] += int(r.headers.get("content-length") or 0)
    d.page.on("response", on_response)
    await d.begin("storm", "count")
    back = []
    try:
        for _ in range(cuts):
            cut = await relay.post("/__slop/sse-cut?chatter=None")
            down = [ev.dm(where) for where in ("open", "same", "other") for _ in range(3)]
            await d.page.evaluate("(ids) => window.__bb.expect(ids)", [w for *_, ws in down for w in ws if w[0] == "bubble"])
            for acct, _, msg, _ in down:
                await relay.post("/__slop/of-ws-frame", json={"account_id": acct, "frame": {"api2_chat_message": {**msg, "createdAt": _now()}}})
            back.append({"cut": cut.json(), "all_shown_s": await until(lambda: d.page.evaluate("window.__bb.waiting() === 0"), 20)})
            await asyncio.sleep(1.0)
        await asyncio.sleep(3.0)
    finally:
        d.page.remove_listener("response", on_response)
    act = await d.finish()
    return {"cuts": back, "uncut": sum(not b["cut"]["cut"] for b in back), "missing": act["waiting"], "in_order": act["order"] == sorted(act["order"], key=int), "twice": await twice(d, act["order"]),
            "requests": sum(served.values()), "bytes": size["bytes"], "by": dict(served.most_common(30)), "renders": act["renders"], "commits": act["commits"]}


async def gap(d: Burst, relay, fake, ev: Events, wait_s: float) -> dict:
    accounts = [d.w["account"], *d.w["others"]]
    await d.begin("gap", "count")
    t0 = time.time()
    n_calls = len(fake.calls)

    async def live() -> bool:
        return set(accounts) <= set(fake.ws_live())
    uncut = not await live()
    dropped = await asyncio.to_thread(fake.drop_ws, accounts)
    dms = [ev.dm(k) for k in ("open", "open", "open", "same", "same", "other", "other")]
    with fake.lock:
        for acct, fan, x, _ in dms:
            msg = {k: x[k] for k in ("id", "text", "isFree", "price", "mediaCount", "media")} | {
                "createdAt": _now(), "fromUser": {"id": fan}, "isOpened": False, "lockedText": False}
            fake.messages[acct].setdefault(fan, []).insert(0, msg)
            fake.head_chat(acct, fan, msg)
            fake.chats[acct][0]["unreadMessagesCount"] = 1
    heads = {str(m["id"]) for _, _, m, _ in dms[2:]}
    waits = [w for *_, ws in dms for w in ws if w[0] == "bubble" or w[1] in heads]
    await d.page.evaluate("(ids) => window.__bb.expect(ids)", waits)

    async def shown() -> bool:
        await relay.post("/__slop/automation-tick", timeout=60)
        return await d.page.evaluate("window.__bb.waiting() === 0")
    done = await until(shown, wait_s, 0.5)
    await asyncio.sleep(1.0)
    act = await d.finish()
    uncut |= await until(live, REOPEN_S) is None
    with fake.lock:
        opens = [round(c["t"] - t0, 2) for c in fake.ws_connects if c["t"] > t0]
        calls = Counter(c["route"] for c in fake.calls[n_calls:])
    return {"dropped": dropped, "uncut": uncut, "reopened_s": opens[:3], "all_shown_s": done, "missing": act["waiting"], "want": len(waits),
            "shown_ms": act["paints"], "in_order": act["order"] == sorted(act["order"], key=int), "twice": await twice(d, [w[1] for w in waits if w[0] == "bubble"]), "net": act["net"], "of_calls": dict(calls),
            "renders": act["renders"]}


def wire_shape(captured: list, events: list[tuple]) -> dict:
    def keys(pairs) -> dict[str, set]:
        out: dict[str, set] = {}
        for t, x in pairs:
            out.setdefault(t, set()).update(x, (f"{t}.{k}" for k in x.get(t) or ()))
        return out
    ours, real = keys((t, x) for t, x, _ in events), keys(captured)
    return {t: {"missing": sorted(ks - ours[t]), "extra": sorted(ours[t] - ks)} for t, ks in real.items() if t in ours}
