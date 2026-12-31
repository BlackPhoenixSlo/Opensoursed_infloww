from __future__ import annotations

import itertools
import json
import os
import re
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs

from playwright.async_api import async_playwright

from slop.actors import manager
from slop.actors.ui import LAUNCH_ARGS
from slop.lib import typing_bench as tb
from slop.lib.cli import load as load_scenario
from slop.lib.img_relay import arm_run
from slop.seed import agency, chat_media, fans, of_sessions, threads, ts
from slop.seed import creators as creators_seed

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}
OF_WIRE = True
CREATORS = 13
ROWS, MSGS, WHALE_MSGS, WHALE_CHARS, COLD = 500, 300, 2_000, 10_000, 8
EXTRA_ID = threads.HISTORY_ID_BASE + 50_000_000
SENT_ID = EXTRA_ID + 1_000_000_000

_SLOW = load_scenario(Path(__file__).with_name("2026-11-05-slow-connections.py"))


def _world(w, n_vault: int) -> tuple[list[dict], dict, dict, list[dict], dict]:
    cs = creators_seed.seed(w, CREATORS)
    acct = cs[0]["id"]
    by_creator = fans.seed(w, cs, {acct: ROWS + 40, **{c["id"]: 60 for c in cs[1:]}})
    threads.seed(w, by_creator, 1.0, 12)
    of_sessions.seed(w, cs)
    mine = [f["id"] for f in by_creator[acct]]
    opened, whale, cold = mine[0], mine[1], mine[2:2 + COLD]
    targets = [opened, whale, *cold]
    w.data["threads"] = [t for t in w.data["threads"] if t["account_id"] == acct and t["fan_id"] in targets]
    media = chat_media.seed(w, len(targets) * 12)
    names = {f["id"]: f"Fan {k:03d} of {i:02d}" for i, c in enumerate(cs) for k, f in enumerate(by_creator[c["id"]])}
    rng, seq, rows = w.rng("typing-clicks"), EXTRA_ID, []
    for fan, n in ((opened, MSGS), (whale, WHALE_MSGS)):
        for j in range(n):
            seq += 1
            d = "in" if rng.random() < 0.55 else "out"
            body = " ".join(rng.choice(threads.LINES_IN + threads.LINES_OUT) for _ in range(rng.randint(1, 6)))
            if fan == whale and j == n - 4:
                body = (body + " ") * (WHALE_CHARS // len(body) + 1)
            at = w.now - timedelta(minutes=2 * (n - j) + 3)
            rows.append((acct, fan, seq, d, names[fan] if d == "in" else acct, body, "[]", 0, 0, None, None, None, ts(at), ts(at)))
    con = w.sql()
    with con:
        con.executemany(
            "INSERT INTO messages(account_id, fan_id, message_id, direction, sender_name, body, media_ids, media_count, "
            "price_cents, is_paid, is_tip, purchased_at, is_unsent, is_promise, sent_by_employee_id, created_at, "
            "ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,0,?,0,0,?,?,?)", rows)
        for chat in media["chats"]:
            fan = chat["fan_id"]
            recent = [r[0] for r in con.execute(
                "SELECT message_id FROM messages WHERE account_id=? AND fan_id=? AND media_count=0 ORDER BY message_id DESC LIMIT 12", (acct, fan))]
            old = list(dict.fromkeys(m["message_id"] for m in chat["media"]))
            for mid, to in zip(old, recent[1::2], strict=False):
                ids = [m["media_id"] for m in chat["media"] if m["message_id"] == mid]
                con.execute("DELETE FROM messages WHERE account_id=? AND message_id=?", (acct, mid))
                con.execute("UPDATE message_media SET message_id=? WHERE account_id=? AND message_id=?", (to, acct, mid))
                con.execute("UPDATE messages SET media_ids=?, media_count=? WHERE account_id=? AND message_id=?",
                            (json.dumps(ids), len(ids), acct, to))
        con.execute("UPDATE messages SET body = 'f' || fan_id || ' ' || body")
        for k, fan in enumerate(targets):
            ids = con.execute("SELECT message_id FROM messages WHERE account_id=? AND fan_id=? ORDER BY message_id DESC", (acct, fan)).fetchall()
            con.executemany("UPDATE messages SET created_at=? WHERE account_id=? AND message_id=?",
                            [(ts(w.now - timedelta(minutes=3 + 2 * j, seconds=k)), acct, mid) for j, (mid,) in enumerate(ids)])
        con.executemany("UPDATE fans SET of_display_name=? WHERE fan_id=?", [(n, f) for f, n in names.items()])
        for k, fan in enumerate(targets):
            con.execute("UPDATE chats SET last_message_at=?, unread_count=0 WHERE account_id=? AND fan_id=?",
                        (ts(w.now - timedelta(seconds=k)), acct, fan))
        con.execute("UPDATE chats SET last_message_preview = 'f' || fan_id, last_message_id = (SELECT MAX(message_id) FROM messages m "
                    "WHERE m.account_id = chats.account_id AND m.fan_id = chats.fan_id)")
    con.close()
    items, vault_assets = _SLOW._vault(w, n_vault)
    world = {"account": acct, "fan": opened, "whale": whale, "cold": cold, "names": {str(f): names[f] for f in targets},
             "tabs": [{"name": c["nickname"], "row": f"of {i:02d}"} for i, c in enumerate(cs[:5]) if i], "run": os.urandom(2).hex()}
    return cs, by_creator, world, items, {**media["assets"], **vault_assets}


def _users(names: dict[int, str]):
    def person(fid: int) -> dict:
        return {"id": fid, "name": names.get(fid, f"Fan {fid}"), "username": f"u{fid}", "avatar": None, "isPerformer": False,
                "canChat": True, "subscribedOn": True, "subscribedByData": {"price": 9.99, "renewPrice": 9.99, "isMuted": False}}

    def route(h, method, u, uid, name, _raw) -> bool:
        if method != "GET":
            return False
        if u.path == "/api2/v2/users/list":
            q = parse_qs(u.query)
            body = {i: person(int(i)) for i in (q.get("m[]") or q.get("ids") or []) if i.isdigit()}
        elif m := re.match(r"^/api2/v2/users/(\d+)$", u.path):
            body = person(int(m.group(1)))
        elif re.match(r"^/api2/v2/chats/\d+/media$", u.path) or "filter=pinned" in u.query:
            body = {"list": [], "hasMore": False}
        else:
            return False
        h._record(uid, name, 200, body)
        return True
    return route


async def run(ctx) -> None:
    w = ctx.world
    await agency.seed(w)
    cs, _by, world, vault, assets = _world(w, int(ctx.param("vault", 200)))
    con = w.sql()
    names = dict(con.execute("SELECT fan_id, of_display_name FROM fans"))
    con.close()
    fake = ctx.of_wire
    fake.latency_s = float(ctx.param("of_ms", 50)) / 1000
    chats, msgs, _ = _SLOW._of_world(w, cs, (world["account"], world["fan"]))
    with fake.lock:
        fake._ids = itertools.count(SENT_ID)
        fake.extra_routes.append(_users(names))
        fake.chats.update(chats)
        fake.messages.update(msgs)
        fake.vault_media[world["account"]] = vault
    await arm_run(ctx.owner, ctx.stack.tmp, assets, 0.0)
    await manager.quiesce(ctx.owner)

    cfg = {"keys": int(ctx.param("keys", 200)), "gap_s": float(ctx.param("gap_ms", 30)) / 1000, "n": int(ctx.param("n", 10)),
           "cpu": float(ctx.param("cpu", 4)), "rows": int(ctx.param("rows", ROWS)), "msgs": int(ctx.param("msgs", MSGS)),
           "reps": 1, "counts": bool(int(ctx.param("counts", 1))), "vps": str(ctx.param("vps", "desktop+phone")).split("+"),
           "only": str(ctx.param("only", "all")).split("+"), "keep_trace": bool(int(ctx.param("keep_trace", 0)))}
    cookies = [{"name": c.name, "value": c.value, "url": ctx.app, "expires": time.time() + 86400} for c in ctx.owner.c.cookies.jar]
    if hold := float(ctx.param("hold_s", 0)):
        (ctx.out / "world.json").write_text(json.dumps({"base": ctx.app, "cookies": cookies, "world": world, "cfg": cfg}))
        await tb.hold(ctx.out / "release", hold)

    apps = {"this": (ctx.stack.app_env_of(), None)}
    others = [Path(p).expanduser() for p in str(ctx.param("other", "")).split("+") if p]
    for cwd in others:
        name = cwd.resolve().parent.name if cwd.name == "app" else cwd.name
        apps[name] = (ctx.stack.build_next_app(name, cwd=cwd), cwd)
    if others:
        ctx.stack.stop_app()
        ctx.stack.start_app(apps["this"][0])
    order = [*apps, *reversed(apps)] if others else ["this"] * int(ctx.param("reps", 1))
    runs: list[dict] = []
    live = "this"
    async with async_playwright() as pw:
        for i, name in enumerate(order):
            env, cwd = apps[name]
            if name != live:
                ctx.stack.stop_app()
                ctx.stack.start_app(env, **({"cwd": cwd} if cwd else {}))
                live = name
            out = ctx.out / f"{i}-{name}"
            out.mkdir()
            last = name not in order[i + 1:]
            res = await tb.measure(pw, ctx.app, cookies, {**world, "run": f"{world['run']}{i}"}, {**cfg, "counts": cfg["counts"] and last},
                                   LAUNCH_ARGS, _SLOW.IPHONE_UA, out)
            runs.append({"app": name, "load": round(os.getloadavg()[0], 1), "res": res})
            (ctx.out / "bench.json").write_text(json.dumps({"world": world, "cfg": cfg, "runs": runs}, indent=1))

    lines = []
    for name in apps:
        merged: dict = {}
        for r in (r for r in runs if r["app"] == name):
            for vp, v in r["res"].items():
                m = merged.setdefault(vp, {"timing": []})
                m["timing"] += v["timing"]
                m.update({k: x for k, x in v.items() if k == "counts"})
        lines += [f"== app {name}", *tb.table(merged)]
        ctx.metric(f"typing_clicks_{name}", merged)
    (ctx.out / "bench-summary.txt").write_text("\n".join(lines))
    ctx.note(*lines)

    flows = [(vp, f) for r in runs for vp, v in r["res"].items() for f in [*v["timing"], *([v["counts"]] if "counts" in v else [])]]
    ctx.check("every flow measured", bool(flows) and all(f["acts"] for _, f in flows), flows=len(flows))
    ctx.check(f"{cfg['rows']} rows and {cfg['msgs']} bubbles mounted", all(f["world"]["rows"] >= cfg["rows"] and f["world"]["msgs"] >= cfg["msgs"] for _, f in flows),
              worlds=[f["world"] for _, f in flows])
    ctx.check("no page error", not [e for _, f in flows for e in f["errors"]], errors=[e for _, f in flows for e in f["errors"]][:5])
    ctx.check("every click reached its painted end state", not [1 for _, f in flows for a in f["acts"].values() if a["not_ready"]],
              late=[(vp, n, a["not_ready"]) for vp, f in flows for n, a in f["acts"].items() if a["not_ready"]])
    sent = [str(s.get("body") or s) for s in fake.sends.get(world["account"], [])]
    want = sum(f["acts"].get("send", {}).get("n", 0) for _, f in flows)
    ctx.check("each send reached OF once", len(sent) == want and len(set(sent)) == want, sent=len(sent), unique=len(set(sent)), want=want)
