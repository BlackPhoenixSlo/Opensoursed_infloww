"""How many SQL statements, BEGIN/COMMITs and write locks one minute of real chatting costs: three chatters and the
owner at once (one on a phone) open the inbox, open a chat, type, send, switch Fan, open the vault, receive a Fan's
message, reload, hit media, then sit idle for 60 s. Every statement is counted at the driver
(`slop/lib/sql_count_relay.py`), with the route or background loop that ran it. The relay boots as in production.

    slop/run nsq2-sql-count [idle_s=60]        -> <out>/sql-score.txt, sql-score.json, sql-raw.json.gz
    python slop/scenarios/2026-12-27-nsq2-sql-count.py <sql-raw.json.gz>     re-score a saved run
"""
from __future__ import annotations

import asyncio
import gzip
import itertools
import json
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

UI = True
APP_MODE = "prod"
OF_WIRE = True
RELAY_ENV = {"SLOP_SQL_COUNT": "1", "SLOP_REAL_BOOT": "1", "SLOP_VAULT_STILLS": "1",
             "VAPID_SUBJECT": "mailto:slop@example.test"}
CREATORS = 6
CHATTERS = 3
OF_MS = 150
IDLE_S = 60
COMPOSER = 'textarea[placeholder^="Press"]'
MAIN_DB = "relay"
AUTH = re.compile(r"^\s*SELECT\b(?!.*\bFROM (messages|transactions|fans|chats)\b).*\bFROM (users|owner_sessions|sessions|chatters|"
                  r"chatter_\w*(session|access|identit)\w*|user_accounts|employees|roles|employee_roles|role_\w+)\b", re.I)
MEDIA = re.compile(r"^/(img|static|media|vault/thumb|storyboard|admin/media|favicon|_next)")
COLS = ("t", "stage", "rid", "task", "site", "site2", "kind", "sql", "ms", "changed", "db", "extra")


def score(raw: dict) -> dict:
    sqls = raw["sqls"]
    reqs = {r["id"]: r for r in raw["reqs"]}
    ev = [dict(zip(COLS, e)) for e in raw["events"]]
    main = [e for e in ev if not e["db"].endswith(("perf_events.db",)) and "perf." not in sqls[e["sql"]][:60]]
    route = lambda rid: f"{reqs[rid]['method']} {reqs[rid]['path']}"  # noqa: E731
    n_req, st = Counter(), defaultdict(Counter)
    for r in raw["reqs"]:
        if r["stage"] != "boot":
            n_req[route(r["id"])] += 1
    per_req_auth, stage, idle, tops, zero = Counter(), defaultdict(Counter), defaultdict(Counter), Counter(), Counter()
    waits = []
    for e in main:
        if e["stage"] == "boot":
            continue
        k = e["kind"]
        who = route(e["rid"]) if e["rid"] else f"bg:{e['task']}"
        s = stage[e["stage"]]
        if k in ("READ", "WRITE"):
            st[who]["stmts"] += 1
            st[who][k] += 1
            s["http" if e["rid"] else "bg"] += 1
            tops[(who, sqls[e["sql"]][:170], e["site2"], e["site"])] += 1
            if e["rid"] and AUTH.search(sqls[e["sql"]]):
                per_req_auth[(e["rid"], sqls[e["sql"]][:120])] += 1
        elif k == "TXN":
            st[who]["txn"] += 1
            s["txn"] += 1
            waits.append(e["ms"])
            if not e["changed"]:
                st[who]["txn0"] += 1
                s["txn0"] += 1
                zero[(who, sqls[e["sql"]][:170], e["site"])] += 1
        else:
            st[who][k.lower()] += 1
            s[k.lower()] += 1
        if e["stage"] == "idle":
            idle[who][k] += 1
    for sname in {r["stage"] for r in raw["reqs"]}:
        stage[sname]["requests"] = sum(1 for r in raw["reqs"] if r["stage"] == sname)
    auth_by_req = Counter()
    for (rid, _), n in per_req_auth.items():
        auth_by_req[rid] += n
    http = sum(s["http"] for s in stage.values())
    reqs_n = sum(n_req.values())
    media = [r for r in raw["reqs"] if r["stage"] != "boot" and MEDIA.match(r["path"])]
    media_ids = {r["id"] for r in media}
    idle_s = raw["idle_s"]
    idle_n = sum(c["READ"] + c["WRITE"] for c in idle.values())
    return {
        "requests": reqs_n, "http_stmts": http, "stmts_per_request": round(http / max(1, reqs_n), 3),
        "bg_stmts": sum(s["bg"] for s in stage.values()),
        "begin": sum(c["begin"] for c in st.values()), "commit": sum(c["commit"] for c in st.values()),
        "rollback": sum(c["rollback"] for c in st.values()), "pragma": sum(c["pragma"] for c in st.values()),
        "write_txns": len(waits), "write_txns_0_rows": sum(zero.values()),
        "lock_wait_ms": {"sum": round(sum(waits), 1), "max": round(max(waits, default=0), 1),
                         "p50": round(statistics.median(waits), 3) if waits else 0},
        "idle_stmts_per_min": round(idle_n * 60 / idle_s, 1),
        "idle_bg_per_min": round(sum(c["READ"] + c["WRITE"] for w, c in idle.items() if w.startswith("bg:")) * 60 / idle_s, 1),
        "media_requests": len(media),
        "media_stmts": sum(1 for e in main if e["rid"] in media_ids and e["kind"] in ("READ", "WRITE")),
        "vault_thumb_requests": n_req["GET /admin/vault-ai/thumb"], "vault_thumb_stmts": st["GET /admin/vault-ai/thumb"]["stmts"],
        "auth_lookups": sum(auth_by_req.values()), "requests_over_1_auth_lookup": sum(n > 1 for n in auth_by_req.values()),
        "stages": {k: dict(v) for k, v in stage.items() if k != "boot"},
        "routes": sorted(({"route": w, "n": n_req.get(w, 0), **c} for w, c in st.items()), key=lambda r: -r.get("stmts", 0)),
        "no_sql_routes": {r: n for r, n in n_req.items() if r not in st},
        "idle": sorted(({"who": w, **c} for w, c in idle.items()), key=lambda r: -(r.get("READ", 0) + r.get("WRITE", 0))),
        "top": [{"n": n, "who": k[0], "sql": k[1], "site": f"{k[2]} < {k[3]}"} for k, n in tops.most_common(120)],
        "zero_row_txns": [{"n": n, "who": k[0], "sql": k[1], "site": k[2]} for k, n in zero.most_common(40)],
        "auth_top": [{"n": n, "sql": q} for q, n in Counter(
            {q: sum(n for (_, q2), n in per_req_auth.items() if q2 == q) for _, q in per_req_auth}).most_common(30)],
    }


def text(s: dict) -> str:
    head = [f"{k:28} {v}" for k, v in s.items() if not isinstance(v, (list, dict)) or k == "lock_wait_ms"]
    out = [*head, "", "--- stages"]
    out += [f"{k:10} {v}" for k, v in s["stages"].items()]
    out += ["", "--- routes: n, stmts, stmts/req, write txns, 0-row txns"]
    for r in s["routes"]:
        n = r["n"]
        out.append(f"{n:5} {r.get('stmts', 0):6} {r.get('stmts', 0) / n if n else 0:7.2f} {r.get('txn', 0):5} "
                   f"{r.get('txn0', 0):4}  {r['route']}")
    out += ["", "--- idle"] + [str(r) for r in s["idle"]]
    out += ["", "--- 0-row write txns"] + [f"{r['n']:4} {r['who']} | {r['sql']} | {r['site']}" for r in s["zero_row_txns"]]
    out += ["", "--- auth lookups"] + [f"{r['n']:4} {r['sql']}" for r in s["auth_top"]]
    out += ["", "--- top statements"] + [f"{r['n']:4} {r['who']} | {r['sql']} | {r['site']}" for r in s["top"]]
    return "\n".join(out) + "\n"


def _of_routes(names: dict[int, dict]):
    one = re.compile(r"^/api2/v2/users/(\d+)$")
    media = re.compile(r"^/api2/v2/chats/(\d+)/media$")
    chat = re.compile(r"^/api2/v2/chats/(\d+)$")

    def user(fid: int) -> dict:
        f = names.get(fid) or {"name": f"Fan {fid}", "username": f"u{fid}"}
        return {"id": fid, "name": f["name"], "username": f["username"], "avatar": None, "isPerformer": False,
                "canChat": True, "subscribedOn": True, "subscribedOnDuration": "3 months",
                "subscribedByData": {"price": 9.99, "renewPrice": 9.99, "isMuted": False}}

    def handle(h, method, u, uid, route, _raw) -> bool:
        if method != "GET":
            return False
        if u.path == "/api2/v2/users/list":
            q = parse_qs(u.query)
            ids = [int(i) for i in (q.get("m[]") or q.get("ids") or []) if i.isdigit()]
            h._record(uid, route, 200, {str(i): user(i) for i in ids})
        elif m := one.match(u.path):
            h._record(uid, route, 200, user(int(m[1])))
        elif media.match(u.path):
            h._record(uid, route, 200, {"list": [], "hasMore": False})
        elif m := chat.match(u.path):
            h._record(uid, route, 200, {"withUser": user(int(m[1])), "canNotSendReason": False, "canSendMessage": True,
                                        "unreadMessagesCount": 0, "isMutedNotifications": False})
        elif u.path == "/api2/v2/payouts/chargebacks":
            h._record(uid, route, 200, {"list": [], "hasMore": False})
        else:
            return False
        return True
    return handle


def _vault_files(w, fake) -> dict:
    """Give every seeded vault item a signed picture, on OF and in the mirror; returns the CDN assets."""
    from slop.seed import chat_media
    assets, exp, con = {}, int(time.time()) + 6 * 3600, w.sql()
    with con:
        for a, mid, raw in con.execute("SELECT account_id, media_id, raw_json FROM vault_items").fetchall():
            host, path = chat_media.SIGNED_HOSTS[mid % 2], f"/files/v/{mid}/{mid}_300x300.jpg"
            url = chat_media.sign(host, path, exp)
            assets[f"{host}{path}"] = {"size": 9_000 + mid % 9_000}
            f = {"url": url, "width": 300, "height": 300}
            m = {**json.loads(raw), "files": {"thumb": f, "preview": f, "squarePreview": f, "full": f}}
            fake.vault.setdefault(a, {})[mid] = m
            con.execute("UPDATE vault_items SET raw_json=?, thumb_url=? WHERE account_id=? AND media_id=?",
                        (json.dumps(m), url, a, mid))
    con.close()
    return assets


class Seat:
    """One signed-in person at one screen, with two Fans of their own."""

    def __init__(self, name: str, http, phone: bool, first: tuple[str, dict], second: tuple[str, dict]):
        self.name, self.http, self.phone, self.first, self.second = name, http, phone, first, second
        self.page, self.img, self.fails = None, [], []

    async def open(self, ctx, browser) -> None:
        from slop.actors.ui import INIT_JS, track
        from slop.lib.cli import load
        slow = load(Path(__file__).with_name("2026-11-05-slow-connections.py"))
        kw = ({"viewport": {"width": 390, "height": 844}, "device_scale_factor": 3, "is_mobile": True, "has_touch": True,
               "user_agent": slow.IPHONE_UA} if self.phone else {"viewport": {"width": 1440, "height": 900}})
        self.ctx = ctx
        b = await browser.new_context(service_workers="block", **kw)
        track(ctx, b)
        await b.add_init_script(INIT_JS)
        await b.add_cookies([{"name": c.name, "value": c.value, "domain": urlsplit(ctx.app).hostname, "path": "/"}
                             for c in self.http.c.cookies.jar])
        self.page = await b.new_page()
        self.page.on("response", self._seen)

    def _seen(self, r) -> None:
        u = urlsplit(r.url)
        if r.status >= 500:
            self.fails.append((r.status, u.path))
        elif r.status == 200 and u.path == "/img":
            self.img.append(u)

    async def do(self, step: str, ctx) -> None:
        try:
            await getattr(self, step)()
        except Exception as e:  # noqa: BLE001 — recorded; the checks fail on it
            self.fails.append((step, str(e).splitlines()[0][:200]))
        await self.page.screenshot(path=str(ctx.out / "screenshots" / f"{step}-{self.name}.png"))

    async def inbox(self) -> None:
        await self.page.goto(f"{self.ctx.app}/messages-pro", wait_until="commit", timeout=60_000)
        await self.page.wait_for_selector("[data-chat-row]", timeout=60_000)

    async def _chat(self, who: tuple[str, dict]) -> None:
        aid, fan = who
        self.at = f"{self.ctx.app}/messages-pro/{aid}/{fan['id']}"
        row = self.page.locator(f'[data-chat-row][data-fan-row="{aid}:{fan["id"]}"]').first
        if self.phone:
            await self.page.goto(self.at, wait_until="commit", timeout=60_000)
        else:
            await row.scroll_into_view_if_needed(timeout=15_000)
            async with self.page.expect_response(lambda r: f"/{fan['id']}" in r.url and r.ok, timeout=20_000):
                await row.click()
        await self.page.wait_for_selector("[data-msg-id]", timeout=30_000)

    async def chat(self) -> None:
        await self._chat(self.first)

    async def type(self) -> None:
        await self.page.locator(COMPOSER).first.click()
        await self.page.locator(COMPOSER).first.press_sequentially(f"hey you, thinking of you {self.name}", delay=70)

    async def send(self) -> None:
        await self.page.get_by_role("button", name="Send", exact=True).first.click()
        await self.page.get_by_text(f"thinking of you {self.name}").first.wait_for(timeout=20_000)

    async def switch(self) -> None:
        await self._chat(self.second)

    async def vault(self) -> None:
        await self.page.get_by_role("button", name="Vault", exact=True).first.click()
        await self.page.wait_for_selector("[data-tile-id]", timeout=20_000)

    async def reload(self) -> None:
        await self.page.goto(self.at, wait_until="commit", timeout=60_000)
        await self.page.wait_for_selector("[data-msg-id]", timeout=30_000)

    async def media(self) -> None:
        paths = list(dict.fromkeys(f"{u.path}?{u.query}" for u in self.img))[:8]
        for p in [*paths, *paths]:
            r = await self.http.get(p)
            if r.status_code >= 400:
                self.fails.append((r.status_code, p[:80]))


async def run(ctx) -> None:
    from playwright.async_api import async_playwright

    from slop.actors import fan_dm
    from slop.actors.ui import LAUNCH_ARGS
    from slop.lib.cli import load
    from slop.lib.img_relay import arm_run
    from slop.lib.journey import login_chatter
    from slop.seed import agency, chat_media, creators, fans, of_sessions, threads, vault_items

    w, fake = ctx.world, ctx.of_wire
    slow = load(Path(__file__).with_name("2026-11-05-slow-connections.py"))
    await agency.seed(w)
    cs = creators.seed(w, int(ctx.param("creators", CREATORS)))
    aids = [c["id"] for c in cs]
    by_creator = fans.seed(w, cs)
    threads.seed(w, by_creator)
    of_sessions.seed(w, cs)
    vault_items.seed(w, cs, {a: 60 for a in aids})
    data = chat_media.seed(w, 48)
    names = {int(f["id"]): f for fl in by_creator.values() for f in fl}
    first = data["chats"][0]
    chats, msgs, _ = slow._of_world(w, cs, (first["account_id"], first["fan_id"]))
    fake.latency_s = OF_MS / 1000
    with fake.lock:
        fake.extra_routes.append(_of_routes(names))
        fake.chats.update(chats)
        fake.messages.update(msgs)
    await arm_run(ctx.owner, ctx.stack.tmp, {**data["assets"], **_vault_files(w, fake)}, 0.05)

    with_media = [(c["account_id"], names[c["fan_id"]]) for c in data["chats"] if not c["stale"]]
    heads = [(a, names[row["withUser"]["id"]]) for k in range(6) for a in aids for row in [chats[a][k]]]
    used: set = set()
    pool = [x for x in itertools.chain(with_media, heads) if x[1]["id"] not in used and not used.add(x[1]["id"])]
    now = time.time()
    con = w.sql()
    with con:
        for k, (a, f) in enumerate(pool[:2 * (CHATTERS + 1)]):
            con.execute("UPDATE chats SET last_message_at=? WHERE account_id=? AND fan_id=?",
                        (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - 60 * k)), a, f["id"]))
            row = next(r for r in chats[a] if r["withUser"]["id"] == f["id"])
            row["lastMessage"]["createdAt"] = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - 60 * k))
            chats[a].remove(row)
            chats[a].insert(0, row)
    con.close()

    https = [(await login_chatter(ctx, aids, f"nsq2-chatter-{k}"))[0] for k in range(CHATTERS)]
    seats = [Seat(n, h, n == "c2-phone", pool[2 * k], pool[2 * k + 1])
             for k, (n, h) in enumerate(zip(("c0", "c1", "c2-phone", "owner"), [*https, ctx.owner]))]

    async def stage(name: str) -> None:
        (await ctx.owner.post(f"/__slop/sql/stage?name={name}")).raise_for_status()

    idle_s = float(ctx.param("idle_s", IDLE_S))
    await asyncio.sleep(float(ctx.param("boot_s", 20)))
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=LAUNCH_ARGS)
        try:
            for s in seats:
                await s.open(ctx, browser)
            for step in ("inbox", "chat", "type", "send", "switch", "vault"):
                await stage(step)
                await asyncio.gather(*(s.do(step, ctx) for s in seats))
                await asyncio.sleep(3)
            await stage("live")
            ids = itertools.count(fan_dm.PACED_ID_BASE)
            pushed = []
            for _ in range(3):
                for s in seats:
                    a, f = s.second
                    fr = fan_dm.frame(next(ids), f, "live hello")
                    pushed.append(await asyncio.to_thread(fake.push_ws, a, fr))
                    await asyncio.sleep(0.4)
            await asyncio.sleep(5)
            for s in seats:
                await s.page.screenshot(path=str(ctx.out / "screenshots" / f"live-{s.name}.png"))
            for step in ("reload", "media"):
                await stage(step)
                await asyncio.gather(*(s.do(step, ctx) for s in seats))
                await asyncio.sleep(3)
            await stage("settle")
            seen, quiet_since, stop = -1, 0.0, time.time() + 300
            while time.time() < stop and (seen < 1 or time.time() - quiet_since < 15):
                con = w.sql()
                n = con.execute("SELECT count(*) FROM scrape_history").fetchone()[0]
                con.close()
                if n != seen:
                    seen, quiet_since = n, time.time()
                await asyncio.sleep(2)
            await stage("idle")
            await asyncio.sleep(idle_s)
            await stage("end")
        finally:
            await browser.close()
    raw = (await ctx.owner.get("/__slop/sql")).json()
    raw["events"] = [e for e in raw["events"] if e[1] != "end"]
    raw["reqs"] = [r for r in raw["reqs"] if r["stage"] != "end"]
    raw["idle_s"] = idle_s
    (ctx.out / "sql-raw.json.gz").write_bytes(gzip.compress(json.dumps(raw).encode(), 6))
    s = score(raw)
    (ctx.out / "sql-score.json").write_text(json.dumps(s, indent=1))
    (ctx.out / "sql-score.txt").write_text(text(s))
    ctx.metric("sql", {k: v for k, v in s.items() if not isinstance(v, list)})
    ctx.note(*text(s).split("--- idle")[0].splitlines())
    fails = {x.name: x.fails for x in seats if x.fails}
    ctx.check("every step done at every seat, no 5xx", not fails, fails=fails)
    ctx.check("every reply reached OnlyFans once", sum(len(v) for v in fake.sends.values()) == len(seats),
              sends={a: len(v) for a, v in fake.sends.items()})
    ctx.check("the live messages went out on the Creators' sockets", all(pushed), pushed=pushed)
    ctx.check("no write lock taken to change nothing", s["write_txns_0_rows"] == 0, zero=s["zero_row_txns"][:10])
    ctx.check("media and static hits run no SQL", s["media_stmts"] == 0, stmts=s["media_stmts"], n=s["media_requests"])
    for h in https:
        await h.aclose()


if __name__ == "__main__":
    print(text(score(json.loads(gzip.decompress(Path(sys.argv[1]).read_bytes())))))
