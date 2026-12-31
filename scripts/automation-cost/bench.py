from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import random
import re
import signal
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("BENCH_ROOT") or HERE.parents[1]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "service")]

import httpx  # noqa: E402

from slop.actors import fan_dm  # noqa: E402
from slop.lib.badge_wire import BadgeWire  # noqa: E402
from slop.lib.client import Http, Recorder  # noqa: E402
from slop.lib.of_wire import FakeOF  # noqa: E402
from slop.lib.stack import PY, _ports  # noqa: E402
from slop.seed import World  # noqa: E402
from slop.seed.profiles import flat_agency  # noqa: E402

LINES = ["hey you", "what are you up to tonight", "miss you", "im from Texas btw", "i work as a mechanic",
         "you look amazing", "my name is Mike", "how was your day", "im 34 haha", "send me something",
         "good morning beautiful", "just got off work", "do you ever visit Chicago"]
FACTS = {"real_name": "Mike", "age": "34", "location": "Texas", "job": "mechanic", "summary": "Friendly guy.",
         "nickname": "Mike", "notes": "likes chatting", "her_claims": []}
RULES = [
    ("welcome_chatter_for_info", 60, {"limit": 200, "max_replies": 25}),
    ("auto_follow", 14400, {"action": "follow", "targets": {"source": "expired"}, "dry_run": False, "daily_cap": 50}),
    ("smart_list_sync", 1800, {}),
    ("auto_mute_never_buyers", 21600, {}),
    ("send_welcome", 60, {"limit": 30, "max_welcomes": 25, "with_image": False, "human_pace": True}),
    ("send_followup", 3600, {"exclude_replied_hours": 12}),
    ("gen_info", 86400, {"limit": 200, "lazy_profiling": True}),
    ("apply_profiles", 3600, {"push_to_of": True}),
    ("customs_watch", 900, {"min_cents": 5000, "lookback_hours": 72}),
    ("scrape_chats", 86400, {"limit": 50, "max_pages": 40}),
    ("reply_mass_funnel", 120, {"max_chats": 40}),
]
LONG = {k: 3600 / s for k, s, _ in RULES if s >= 1800}


def iso(t: float | None = None) -> str:
    return datetime.fromtimestamp(t or time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def jev_answer(q: dict) -> dict:
    if q.get("type") == "choice":
        ks = list(q["criteria"])
        pick = ks[-1]
        return {"type": "choice", "choice": pick, "confidence": 0.9,
                "probabilities": {k: 0.9 if k == pick else round(0.1 / max(1, len(ks) - 1), 4) for k in ks}}
    if q.get("type") == "score":
        n = len(q["criteria"])
        return {"type": "score", "score": 0.0, "confidence": 0.9, "legend": {str(i): c for i, c in
                enumerate(q["criteria"])}, "probabilities": {str(i): float(i == 0) for i in range(n)}}
    return {"type": "noul", "noul": 0.1}


class LLM:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                text = json.dumps(body.get("messages") or body)
                if self.path.endswith("/systemone"):
                    outer.calls.append({"t": time.time(), "chars": len(text), "json": True, "path": self.path})
                    time.sleep(0.15)
                    return self.reply(200, {
                        "model": body.get("model") or "jev", "usage": {"input_tokens": len(text) // 4,
                                                                      "output_tokens": 8},
                        "answers": {k: jev_answer(q) for k, q in body["questions"].items()}})
                want_json = (body.get("response_format") or {}).get("type") == "json_object"
                outer.calls.append({"t": time.time(), "chars": len(text), "json": want_json, "path": self.path})
                time.sleep(0.4)
                n_in, n_out = len(text) // 4, 60 if want_json else 20
                out = {"id": f"b{len(outer.calls)}", "object": "chat.completion", "model": body.get("model"),
                       "created": int(time.time()),
                       "choices": [{"index": 0, "finish_reason": "stop", "message": {
                           "role": "assistant",
                           "content": json.dumps(FACTS) if want_json else "haha aww tell me more about you"}}],
                       "usage": {"prompt_tokens": n_in, "completion_tokens": n_out, "total_tokens": n_in + n_out}}
                self.reply(200 if "chat/completions" in self.path else 500, out)

            def reply(self, status, out):
                raw = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.srv.handle_error = lambda *_a: None
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


class Crowd:

    def __init__(self, fake: FakeOF, fans: dict[str, list[dict]], seed: int, online: int) -> None:
        self.fake, self.fans, self.seed, self.online = fake, fans, seed, online
        self.t0 = time.time()
        self.subs: dict[str, list[dict]] = collections.defaultdict(list)
        self.tx: dict[str, list[dict]] = collections.defaultdict(list)
        self.by_id = {(a, f["id"]): f for a, fs in fans.items() for f in fs}
        fake.extra_routes.append(self.handle)

    def user(self, f: dict, **kw) -> dict:
        return {"id": f["id"], "username": f["username"], "name": f["name"], "_view": "s", "subscribePrice": 0,
                "subscribedOn": True, "isBlocked": False, "canReceiveChatMessage": True, **kw}

    def online_now(self, aid: str) -> list[dict]:
        slot = int((time.time() - self.t0) // 300)
        rng = random.Random(f"{self.seed}:{aid}:{slot}")
        return rng.sample(self.fans[aid], min(self.online, len(self.fans[aid])))

    def handle(self, h, method, u, uid, route, raw) -> bool:
        if uid not in self.fans:
            return False
        q = parse_qs(u.query)
        off, lim = int(q.get("offset", ["0"])[0]), int(q.get("limit", ["10"])[0])

        def page(rows):
            h._record(uid, route, 200, {"list": rows[off:off + lim], "hasMore": off + lim < len(rows)})
            return True
        p = u.path
        if method == "GET" and p == "/api2/v2/subscriptions/subscribers":
            if any(k.startswith("filter[online]") for k in q):
                return page([self.user(f, lastSeen=None) for f in self.online_now(uid)])
            return page([self.user(f) for f in self.fans[uid]])
        if method == "GET" and p == "/api2/v2/subscriptions/subscribers/recent-expired":
            return page([self.user(f, subscribedOn=False) for f in self.fans[uid][-20:]])
        if method == "GET" and p == "/api2/v2/users/notifications" and q.get("type", [""])[0] in (
                "subscribed", "followed"):
            return page(self.subs[uid][::-1])
        if method == "GET" and p == "/api2/v2/users/me/settings":
            h._record(uid, route, 200, {"id": int(uid)})
            return True
        if method == "GET" and p == "/api2/v2/payouts/transactions":
            rows = self.tx[uid][::-1]
            h._record(uid, route, 200, {"list": rows[off:off + lim], "hasMore": off + lim < len(rows),
                                        "marker": 0, "nextMarker": 0})
            return True
        if method == "GET" and p == "/api2/v2/users/list":
            ids = [int(v) for vs in q.values() for v in vs if v.isdigit()]
            h._record(uid, route, 200, {str(i): self.user(self.by_id[(uid, i)]) for i in ids
                                        if (uid, i) in self.by_id})
            return True
        if method == "GET" and (m := re.fullmatch(r"/api2/v2/users/u?(\d+)", p)):
            f = self.by_id.get((uid, int(m[1])))
            if f:
                h._record(uid, route, 200, self.user(f))
                return True
        if re.fullmatch(r"/api2/v2/(subscriptions/\d+(/(subscribe|note))?|users/\d+/(subscribe|note|custom-name))", p):
            h._record(uid, route, 200, {"success": True})
            return True
        return False


def schedule(fans: dict[str, list[dict]], chatty: dict[str, list[dict]], seed: int, seconds: float,
             dm_min: float) -> list[tuple[float, str, str, dict, str]]:
    out = []
    for aid in fans:
        rng = random.Random(f"{seed}:{aid}:schedule")
        hot = chatty[aid][:25] or fans[aid][:25]
        for kind, per_min in (("dm", dm_min), ("typing", dm_min / 2), ("sale", 0.2), ("sub", 0.1)):
            t = rng.expovariate(per_min / 60)
            while t < seconds:
                f = rng.choice(hot if rng.random() < 0.83 else fans[aid])
                out.append((t, kind, aid, f, rng.choice(LINES)))
                t += rng.expovariate(per_min / 60)
    return sorted(out, key=lambda e: (e[0], e[2]))


class Relay:
    def __init__(self, tmp: Path, fake: FakeOF, llm: LLM, port: int) -> None:
        self.tmp, self.fake, self.llm, self.port = tmp, fake, llm, port
        self.url = f"http://127.0.0.1:{port}"
        self.p: subprocess.Popen | None = None

    async def start(self, *, test_mode: bool) -> None:
        env = {k: v for k, v in os.environ.items() if k not in ("OPENINFLOWW_LEGACY_AUTOMATIONS", "DEMO_SHOTS_ALLOW_HOSTS")
               and not k.upper().endswith("_PROXY")}
        db = self.tmp / "relay.db"
        env.update(
            DATABASE_URL=f"sqlite+aiosqlite:///{db}", CHATTERLY_DB_URL=f"sqlite:///{db}", SHARE_TOKEN="",
            SESSION_SECRET="bench-session-not-for-prod", CHATTER_SESSION_SECRET="bench-chatter-not-for-prod",
            ADMIN_PASSWORD="bench-admin", DEEPSEEK_API_KEY="slop-fake", DEEPINFRA_API_KEY="slop-fake",
            GOOGLE_DRIVE_API_KEY="slop-fake", TYPESAFE_API_KEY="slop-fake", TYPESAFE_BASE_URL=self.llm.url,
            OF_API_ORIGIN=self.fake.origin, BENCH_LLM_URL=self.llm.url, DEMO_SHOTS_ROOT=str(ROOT),
            DEMO_SHOTS_TMP=str(self.tmp), DEMO_SHOTS_RELAY_PORT=str(self.port), DEMO_SHOTS_CURL_GUARD="1",
            UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN="5", PYTHONPATH=str(ROOT))
        env.pop("CHATTERLY_TEST_MODE", None)
        if test_mode:
            env["CHATTERLY_TEST_MODE"] = "1"
        self.log = open(self.tmp / ("setup.log" if test_mode else "relay.log"), "ab")
        self.p = subprocess.Popen([str(PY), str(HERE / "relay.py")], env=env, stdout=self.log, stderr=self.log,
                                  cwd=ROOT)
        try:
            await self._ready()
        except BaseException:
            self.stop()
            raise

    async def _ready(self) -> None:
        for _ in range(240):
            if self.p.poll() is not None:
                raise SystemExit(f"relay died: {Path(self.log.name).read_text()[-3000:]}")
            try:
                if httpx.get(self.url + "/livez", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
        raise SystemExit("relay never became ready")

    def stop(self) -> None:
        p, self.p = self.p, None
        if p is None:
            return
        try:
            p.terminate()
            p.wait(30)
        except subprocess.TimeoutExpired:
            pass
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            self.log.close()

    async def snap(self) -> dict:
        have = set(self.tmp.glob("snap-*.json"))
        self.p.send_signal(signal.SIGUSR1)
        for _ in range(200):
            await asyncio.sleep(0.05)
            new = set(self.tmp.glob("snap-*.json")) - have
            if new:
                return json.loads(new.pop().read_text())
        raise SystemExit("no snapshot from the relay")


async def configure(http: Http, creators: list[str], report: dict) -> None:
    r = await http.put("/admin/my-llm-keys", json={"deepseek": "slop-fake-deepseek"})
    report["llm_key"] = r.status_code
    fails = []
    for aid in creators:
        h = {"X-Account-Id": aid}

        async def call(method, path, body):
            r = await http.request(method, path, json=body, headers=h)
            if r.status_code >= 300:
                fails.append((path, body.get("kind"), r.status_code, r.text[:300]))
        for kind, every, payload in RULES:
            await call("POST", "/admin/automation-rules", {
                "account_id": aid, "kind": kind, "name": kind, "every_seconds": every, "payload": payload})
        await call("PUT", "/admin/autoreply-config", {"account_id": aid, "config": {
            "enabled": True, "silence_min_minutes": 2, "silence_max_minutes": 1115}})
        await call("PUT", "/admin/nudge-config", {"account_id": aid, "config": {
            "enabled": True, "quiet_hours": [0, 0], "require_welcomed": False, "delay_minutes": 1,
            "jitter_minutes": 1, "nudge_line_image": False}})
        await call("PUT", "/admin/purchase-followup-config", {"account_id": aid, "config": {
            "enabled": True, "text": "thank you babe"}})
        for kind in ("expiry_message", "expired_message", "resubscribe_message", "birthday_message"):
            await call("PUT", "/admin/lifecycle-message-config", {"account_id": aid, "kind": kind, "config": {
                "enabled": True, "messages": [{"variants": ["hey love, miss you"], "follow_ups": [],
                                               "discount": None}]}})
    report["config_failures"] = fails[:12]


def load_wire(db: Path, fake: FakeOF, wire: BadgeWire, fans: dict[str, list[dict]]) -> dict[str, list[dict]]:
    con = sqlite3.connect(db)
    chatty: dict[str, list[dict]] = {}
    for aid, fs in fans.items():
        by = {f["id"]: f for f in fs}
        threads: dict[int, list[dict]] = {}
        for fid, mid, d, body, at in con.execute(
                "SELECT fan_id, message_id, direction, body, created_at FROM messages WHERE account_id=? "
                "ORDER BY message_id DESC", (aid,)):
            threads.setdefault(fid, []).append({
                "id": mid, "text": body, "fromUser": {"id": fid if d == "in" else int(aid)}, "isFree": True,
                "price": 0, "media": [], "mediaCount": 0, "createdAt": str(at)[:19].replace(" ", "T") + "+00:00"})
        fake.messages[aid] = {f: threads.get(f, []) for f in by}
        order = [r[0] for r in con.execute(
            "SELECT fan_id FROM chats WHERE account_id=? ORDER BY last_message_at DESC", (aid,))]
        unread = dict(con.execute("SELECT fan_id, unread_count FROM chats WHERE account_id=?", (aid,)))
        rows = wire.seed(aid, [{"id": f, "unread": k < 30 and unread[f] > 0,
                                "awaiting": bool(threads[f]) and threads[f][0]["fromUser"]["id"] == f}
                               for k, f in enumerate(order)])
        for row in rows:
            row["lastMessage"] = threads[row["withUser"]["id"]][0]
        chatty[aid] = [by[f] for f in order]
        fake.fan_counts[aid] = len(fs)
    con.close()
    return chatty


async def drive(events, fake: FakeOF, wire: BadgeWire, crowd: Crowd, t0: float) -> list[tuple]:
    ids, done = iter(range(fan_dm.INJECT_ID_BASE, fan_dm.INJECT_ID_BASE + 10**9)), []

    def fire(kind, aid, f, text):
        mid = next(ids)
        now = iso()
        if kind == "dm":
            fr = fan_dm.frame(mid, f, text)["api2_chat_message"]
            with fake.lock:
                fake.messages[aid].setdefault(f["id"], []).insert(0, {**fr, "createdAt": now})
            wire.push_dm(aid, f, fr)
        elif kind == "typing":
            fake.push_ws(aid, fan_dm.typing_frame(f))
        elif kind == "sale":
            net = 20.0
            with fake.lock:
                crowd.tx[aid].append({
                    "id": f"t{mid}", "createdAt": now, "amount": 25.0, "net": net, "fee": 5.0, "vatAmount": 0,
                    "currency": "USD", "status": "loading", "payoutPendingDays": 7, "user": crowd.user(f),
                    "description": f"Payment for message from <a href=\"https://onlyfans.com/{f['username']}\">"
                                   f"{f['name']}</a>"})
                fake.purchases.setdefault(aid, []).insert(0, {
                    "id": str(mid), "type": "purchases", "createdAt": now, "user": crowd.user(f),
                    "text": "purchased your message for $25.00!"})
            fake.push_ws(aid, fan_dm.purchase_frame(mid, f, 25))
        else:
            with fake.lock:
                crowd.subs[aid].append({"id": str(mid), "type": "subscribed", "createdAt": now,
                                        "user": crowd.user(f), "text": "subscribed to your profile"})
        done.append((round(time.time() - t0, 1), kind, aid, f["id"]))
    for t, kind, aid, f, text in events:
        await asyncio.sleep(max(0.0, t0 + t - time.time()))
        await asyncio.to_thread(fire, kind, aid, f, text)
    return done


async def chat_probe(owner: Http, chatty, seed: int, stop: asyncio.Event) -> dict:
    rng = random.Random(f"{seed}:probe")
    lat = {"open": [], "send": [], "bad": []}
    n = 0
    aids = list(chatty)
    while not stop.is_set():
        aid = aids[n % len(aids)]
        quiet = chatty[aid][-40:]
        f = quiet[(n // len(aids)) % len(quiet)]
        h = {"X-Account-Id": aid}
        t = time.perf_counter()
        r = await owner.get(f"/api/of/v2/chats/{f['id']}/messages", headers=h)
        lat["open"].append((time.perf_counter() - t) * 1000)
        if r.status_code >= 300:
            lat["bad"].append(("open", r.status_code, r.text[:200]))
        t = time.perf_counter()
        r = await owner.post(f"/api/of/v2/chats/{f['id']}/messages", headers=h, json={"text": f"probe {n} {rng.random():.3f}"})
        lat["send"].append((time.perf_counter() - t) * 1000)
        if r.status_code >= 300:
            lat["bad"].append(("send", r.status_code, r.text[:200]))
        n += 1
        try:
            await asyncio.wait_for(stop.wait(), 3.0)
        except asyncio.TimeoutError:
            pass
    return lat


def diff(a: dict, b: dict) -> dict:
    out = {"process_cpu": b["process_cpu"] - a["process_cpu"], "seconds": b["t"] - a["t"]}
    for k in ("cpu", "steps", "sql", "commits", "wlock"):
        out[k] = {x: v - a[k].get(x, 0) for x, v in b[k].items() if v - a[k].get(x, 0) > 0}
    sa = {(x, y): n for x, y, n in a["stmt"]}
    out["stmt"] = sorted(([x, y, n - sa.get((x, y), 0)] for x, y, n in b["stmt"] if n > sa.get((x, y), 0)),
                         key=lambda r: -r[2])
    out["slow"] = b["slow"]
    pa = {(x, y): n for x, y, n in a["prof"]}
    out["prof"] = sorted(([x, y, n - pa.get((x, y), 0)] for x, y, n in b["prof"]), key=lambda r: -r[2])[:2000]
    lag = sorted(b["lag"][len(a["lag"]):])
    out["lag_ms"] = {"p50": round(lag[len(lag) // 2] * 1000, 2), "p95": round(lag[int(len(lag) * .95)] * 1000, 2),
                     "p99": round(lag[int(len(lag) * .99)] * 1000, 2), "max": round(lag[-1] * 1000, 1)}
    out["runs"] = b["runs"][len(a["runs"]):]

    def of(s):
        got = collections.Counter()
        rows = s["of"].get("rows") if isinstance(s["of"], dict) else s["of"]
        for r in rows or []:
            got[(str(r[0]), str(r[1]))] += int(r[-1])
        return got
    d = of(b)
    d.subtract(of(a))
    out["of"] = sorted(([c, p, n] for (c, p), n in d.items() if n > 0), key=lambda r: -r[2])
    return out


LOOP = ("loop:BaseSelector", "loop:_", "loop:Future", "loop:set", "loop:main", "loop:Task", "loop:run_",
        "task:bench-lag", "coro:main", "coro:RequestResponseCycle", "coro:Server", "coro:Lifespan",
        "coro:run_asgi", "loop:HttpTools", "loop:H1", "loop:Handle", "loop:asyncio", "loop:Queue")


def fold(label: str) -> str:
    for pre in ("run:", "auto:"):
        if label.startswith(pre):
            return "auto " + label[len(pre):]
    if label.startswith(LOOP) or label in ("unlabelled",):
        return "~ event loop / HTTP plumbing"
    if label.startswith(("route:", "walk:", "write:")):
        return label
    return "timer " + label.split(":", 1)[-1]


def is_auto(who: str) -> bool:
    return who.startswith(("auto ", "timer ", "walk:"))


def noop_runs(db: Path, since: str) -> dict[str, dict]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    out: dict[str, dict] = {}
    busy = re.compile(r'"(sent|replied|welcomed|generated|enqueued|scheduled|followed|muted|added|removed|pushed|'
                      r'applied|scraped|messages|flagged|queued|nudged|updated|unfollowed|created)\w*": [1-9]')
    for r in con.execute("SELECT kind AS k, status, stats_json FROM automation_runs WHERE completed_at>=? "
                         "OR completed_at IS NULL", (since,)):
        o = out.setdefault(r["k"], {"runs": 0, "noop": 0, "status": collections.Counter(), "sample": None})
        o["runs"] += 1
        o["status"][r["status"]] += 1
        if r["status"] == "running":
            continue
        if not busy.search(r["stats_json"] or ""):
            o["noop"] += 1
        else:
            o["sample"] = (r["stats_json"] or "")[:240]
    con.close()
    return out


def scoreboard(d: dict, runs: dict, llm: dict) -> list[dict]:
    rows: dict[str, dict] = {}
    f = 3600 / d["seconds"]

    def row(label):
        return rows.setdefault(fold(label), collections.defaultdict(float))
    for key, col in (("cpu", "cpu_s"), ("sql", "sql"), ("commits", "commits"), ("wlock", "write_ms")):
        for lab, v in d[key].items():
            row(lab)[col] += v * f * (1000 if key == "wlock" else 1)
    for lab, _p, n in d["of"]:
        row(lab)["of"] += n * f
    for lab, v in d["slow"].items():
        r = row(lab)
        r["block_ms"] = max(r["block_ms"], v * 1000)
    for k, v in runs.items():
        row("auto:" + k)["runs"] = v["runs"] * f
        row("auto:" + k)["noop"] = v["noop"] * f
    for purpose, (n, tok) in llm.items():
        row("auto:" + purpose)["llm"] += n * f
        row("auto:" + purpose)["tokens"] += tok * f
    return sorted(({"who": k, **{c: round(x, 2) for c, x in v.items()}} for k, v in rows.items()),
                  key=lambda r: -r.get("cpu_s", 0))


async def run(a, tmp: Path) -> dict:
    report: dict = {"root": str(ROOT), "args": vars(a),
                    "sha": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                                          text=True).stdout.strip(), "load": os.getloadavg()}
    llm = LLM()
    with FakeOF(latency_s=0.05) as fake:
        wire = BadgeWire(fake)
        port = _ports(1)[0]
        relay = Relay(tmp, fake, llm, port)
        try:
            await relay.start(test_mode=True)
            w = World(db=tmp / "relay.db", sessions=tmp / "sessions", seed=a.seed, scale=a.scale)
            w.owner = Http(relay.url, Recorder())
            w.data["flat_creators"] = a.creators
            await flat_agency.build(w)
            fans, creators = w.data["fans"], [c["id"] for c in w.data["creators"]]
            await configure(w.owner, creators, report)
            relay.stop()
            chatty = load_wire(tmp / "relay.db", fake, wire, fans)
            wire.install()
            crowd = Crowd(fake, fans, a.seed, a.online)
            events = schedule(fans, chatty, a.seed, a.warm + a.seconds, a.dm_min)
            fake.calls.clear()
            await relay.start(test_mode=False)
            t0 = crowd.t0 = time.time()
            stop = asyncio.Event()
            feed = asyncio.create_task(drive(events, fake, wire, crowd, t0))
            await asyncio.sleep(a.warm)
            s0 = await relay.snap()
            probe = asyncio.create_task(chat_probe(w.owner, chatty, a.seed, stop))
            await asyncio.sleep(max(0.0, t0 + a.warm + a.seconds - time.time()))
            s1 = await relay.snap()
            report["ws_live"] = fake.ws_live()
            stop.set()
            lat = await probe
            fired = await feed
        finally:
            relay.stop()
            wire.close()
        d = diff(s0, s1)
        since = datetime.fromtimestamp(s0["t"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        runs = noop_runs(tmp / "relay.db", since)
        con = sqlite3.connect(tmp / "relay.db")
        purposes = {p: (n, t or 0) for p, n, t in con.execute(
            "SELECT purpose, COUNT(*), SUM(COALESCE(tokens_in,0)+COALESCE(tokens_out,0)) FROM grok_calls "
            "WHERE called_at>=? GROUP BY purpose", (since,))}
        report["jobs"] = con.execute("SELECT kind, status, COUNT(*) FROM scheduled_jobs GROUP BY 1,2").fetchall()
        con.close()
        wall = [c for c in fake.calls if c["t"] >= s0["t"] and c["t"] <= s1["t"]]
        report["of_wire"] = collections.Counter(c["route"] for c in wall if c["account"]).most_common(60)
        report["of_wire_total"] = len([c for c in wall if c["account"]])
        report["of_paths"] = collections.Counter(
            f"{c['route']}?{re.sub(r'=[0-9a-zA-Z:.%-]+', '=', c['query'])}" for c in wall).most_common(60)
        report["unmodelled"] = dict(fake.unmodelled)
        report["sends"] = sorted((round(s["t"] - t0, 1), aid, s["fan_id"], s["text"][:80], s["price"])
                                 for aid, ss in fake.sends.items() for s in ss)
        report["queue"] = sorted((round(s["t"] - t0, 1), aid, str(s.get("text"))[:80])
                                 for aid, ss in fake.queue.items() for s in ss)
        report["events"] = len(fired)
        report["event_mix"] = collections.Counter(e[1] for e in fired)
        report["marks"] = collections.Counter(m["via"] for m in wire.reads)
        inwin = [c for c in llm.calls if s0["t"] <= c["t"] <= s1["t"]]
        report["jev_calls"] = sum(c["path"].endswith("/systemone") for c in inwin)
        report["llm_calls"] = len(inwin) - report["jev_calls"]
        report["runs"], report["llm"] = runs, purposes
        report["window"] = {**d, "runs": None, "stmt": d["stmt"][:400]}
        report["run_results"] = d["runs"][:4000]
        report["board"] = scoreboard(d, runs, purposes)
        report["chat"] = {k: {"n": len(v), "p50": round(statistics.median(v), 1),
                              "p95": round(sorted(v)[int(len(v) * .95)], 1)} for k, v in lat.items()
                          if k != "bad" and v} | {"bad": lat["bad"][:5]}
    return report


def problems(r: dict) -> list[str]:
    chat, want = r["chat"], r["args"]["creators"]
    out = [f"no {k} by the chat probe" for k in ("open", "send") if k not in chat] + [f"chat probe {b}" for b in chat["bad"]]
    out += [f"config refused {f}" for f in r["config_failures"]]
    if not any(v["status"]["ok"] for v in r["runs"].values()):
        out.append("no automation finished a run ok")
    if len(r["ws_live"]) < want:
        out.append(f"{len(r['ws_live'])} of {want} Creator sockets live")
    return out


def on_term(*_) -> None:
    global termed
    termed = True
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.raise_signal(signal.SIGINT)


def show(r: dict, top: int) -> None:
    f = 3600 / r["window"]["seconds"]
    cols = ("cpu_s", "block_ms", "sql", "commits", "write_ms", "of", "llm", "tokens", "runs", "noop")
    print(f"sha {r['sha'][:10]}  creators {r['args']['creators']}  window {r['window']['seconds']:.0f}s  all figures /hour")
    print(f"{'who':44}" + "".join(f"{c:>10}" for c in cols))
    for row in r["board"][:top]:
        print(f"{row['who'][:44]:44}" + "".join(f"{row.get(c, 0):>10,.1f}" for c in cols))
    autos = [x for x in r["board"] if is_auto(x["who"])]
    print(f"\nbackground cpu {sum(x.get('cpu_s', 0) for x in autos):,.0f} s/h  of "
          f"{sum(x.get('of', 0) for x in autos):,.0f}/h  sql {sum(x.get('sql', 0) for x in autos):,.0f}/h | "
          f"process cpu {r['window']['process_cpu'] * f:,.0f} s/h  OF wire {r['of_wire_total'] * f:,.0f}/h  "
          f"lag {r['window']['lag_ms']}")
    print(f"chat {r['chat']}  sends {len(r['sends'])} queue {len(r['queue'])} llm {r['llm_calls']} jev {r['jev_calls']} "
          f"unmodelled {r['unmodelled']}  cfg_fail {r['config_failures'][:4]}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--creators", type=int, default=12)
    p.add_argument("--scale", default="medium")
    p.add_argument("--seed", type=int, default=20)
    p.add_argument("--warm", type=float, default=150)
    p.add_argument("--seconds", type=float, default=600)
    p.add_argument("--dm-min", type=float, default=2.0, help="fan DMs per Creator per minute")
    p.add_argument("--online", type=int, default=40)
    p.add_argument("--tmp", default=None)
    p.add_argument("--out", default="automation-cost.json")
    p.add_argument("--top", type=int, default=45)
    a = p.parse_args()
    if a.seconds <= 0 or a.creators < 1:
        p.error("--seconds must be > 0 and --creators >= 1")
    termed = False
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, on_term)
    try:
        with tempfile.TemporaryDirectory(prefix="nal2.", dir=a.tmp, ignore_cleanup_errors=True) as tmp:
            rep = asyncio.run(run(a, Path(tmp)))
    except KeyboardInterrupt:
        sys.exit(143 if termed else 130)
    Path(a.out).write_text(json.dumps(rep, default=str))
    show(rep, a.top)
    bad = problems(rep)
    for b in bad:
        print("!!", b)
    sys.exit(bool(bad))
