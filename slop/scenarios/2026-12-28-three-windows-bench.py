from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

from playwright.async_api import async_playwright

from slop.actors import fan_dm, manager
from slop.actors.ui import LAUNCH_ARGS
from slop.lib import windows_bench as wb
from slop.lib.cli import load as load_scenario
from slop.lib.img_relay import arm_run
from slop.seed import agency, chat_media, fans, of_sessions, threads
from slop.seed import creators as creators_seed

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}
OF_WIRE = True
LIVE_ID = threads.HISTORY_ID_BASE + 2_000_000_000

EXTRA = wb.extra_legs()
_SLOW = load_scenario(Path(__file__).with_name("2026-11-05-slow-connections.py"))


def _legs(p) -> int:
    others = len([x for x in str(p("other", "")).split("+") if x])
    return len(str(p("order", ""))) or (2 * (others + 1) if others else int(p("reps", 1)))


def _n_fans(p) -> int:
    return max(int(p("fans", 140)), *((int(p(k, 0)) + 1) * _legs(p) for k in EXTRA), 0)


def _world(w, creators: int, n_fans: int, n_vault: int) -> tuple[list[dict], dict, dict, list[dict], dict]:
    cs = creators_seed.seed(w, creators)
    acct = cs[0]["id"]
    by_creator = fans.seed(w, cs, {acct: n_fans, **{c["id"]: 30 for c in cs[1:]}})
    threads.seed(w, by_creator, 1.0, 14)
    of_sessions.seed(w, cs)
    w.data["threads"] = [t for t in w.data["threads"] if t["account_id"] == acct]
    media = chat_media.seed(w, n_fans * 12)
    con = w.sql()
    with con:
        for chat in media["chats"]:
            recent = [r[0] for r in con.execute("SELECT message_id FROM messages WHERE account_id=? AND fan_id=? AND media_count=0 "
                                                "ORDER BY message_id DESC LIMIT 12", (acct, chat["fan_id"]))]
            for mid, to in zip(dict.fromkeys(m["message_id"] for m in chat["media"]), recent[1::2], strict=False):
                ids = [m["media_id"] for m in chat["media"] if m["message_id"] == mid]
                con.execute("DELETE FROM messages WHERE account_id=? AND message_id=?", (acct, mid))
                con.execute("UPDATE message_media SET message_id=? WHERE account_id=? AND message_id=?", (to, acct, mid))
                con.execute("UPDATE messages SET media_ids=?, media_count=? WHERE account_id=? AND message_id=?", (json.dumps(ids), len(ids), acct, to))
        con.execute("UPDATE chats SET unread_count=0")
    con.close()
    items, vault_assets = _SLOW._vault(w, n_vault)
    world = {"account": acct, "fans": [f["id"] for f in by_creator[acct]], "run": os.urandom(2).hex()}
    return cs, {f["id"]: f for f in by_creator[acct]}, world, items, {**media["assets"], **vault_assets}


def _photo_sends(fake, urls: list[str]):
    def route(h, method, u, uid, name, raw) -> bool:
        m = re.match(r"^/api2/v2/chats/(\d+)/messages$", u.path)
        body = json.loads(raw or b"{}") if m and method == "POST" else {}
        if not body.get("mediaFiles"):
            return False
        with fake.lock:
            mid, vid = next(fake._ids), next(fake._ids)
            pic = {"id": vid, "type": "photo", "canView": True, "isReady": False, "hasError": False, "files": None}
            msg = {"id": mid, "text": body.get("text") or "", "price": 0, "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                   "fromUser": {"id": int(uid)}, "mediaCount": 1, "media": [pic], "isFree": True, "lockedText": False}
            url = urls[mid % len(urls)]
            done = {**msg, "media": [{**pic, "isReady": True, "files": {"thumb": {"url": url}, "source": {"url": url, "width": 960, "height": 1280}}}]}
            fan = int(m.group(1))
            fake.sends.setdefault(uid, []).append({"fan_id": fan, "t": time.time(), **msg, "body": body})
            fake.messages[uid].setdefault(fan, []).insert(0, done)
            fake.head_chat(uid, fan, done)
        h._record(uid, name, 200, msg)
        return True
    return route


def _users(h, method, u, uid, name, _raw) -> bool:
    if method != "GET":
        return False
    person = lambda i: {"id": i, "name": f"Fan {i}", "username": f"u{i}", "avatar": None, "isPerformer": False, "canChat": True,  # noqa: E731
                        "subscribedOn": True, "subscribedByData": {"price": 9.99, "renewPrice": 9.99, "isMuted": False}}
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


async def run(ctx) -> None:
    p = ctx.param
    cfg = {"cycles": int(p("cycles", 60)), "warm": int(p("warm", 6)), "every": int(p("every", 18)), "keys": int(p("keys", 12)),
           "gap_s": float(p("gap_ms", 25)) / 1000, "vault": bool(int(p("vault", 1))), "settle_s": float(p("settle_s", 2)),
           "idle_s": float(p("idle_s", 20)), "detail": bool(int(p("detail", 0))), "heap": bool(int(p("heap", 0))), "lines": int(p("lines", 3)),
           "photos": bool(int(p("photos", 0))), "upload_s": float(p("upload_s", 0.6)), "reps": int(p("reps", 1)),
           "wins": [int(x) for x in str(p("wins", "1+3")).split("+")]}
    wb.check_cfg(cfg)
    others = wb.builds(str(p("other", "")))
    w, fake = ctx.world, ctx.of_wire
    await agency.seed(w)
    cs, people, world, vault, assets = _world(w, int(ctx.param("creators", 5)), _n_fans(ctx.param), int(ctx.param("vault_items", 120)))
    acct = world["account"]
    fake.latency_s = float(ctx.param("of_ms", 40)) / 1000
    chats, msgs, _ = _SLOW._of_world(w, cs, (acct, world["fans"][0]))
    ids = iter(range(LIVE_ID, LIVE_ID + 10**6))
    with fake.lock:
        fake._ids = ids
        fake.extra_routes += [_users, _photo_sends(fake, [a["url"] for a in assets.values() if "url" in a])]
        fake.chats.update(chats)
        fake.messages.update(msgs)
        fake.vault_media[acct] = vault
    await arm_run(ctx.owner, ctx.stack.tmp, assets, 0.0)
    await ctx.owner.post("/__slop/pump-supervise")
    await manager.quiesce(ctx.owner)
    for _ in range(300):
        if str(acct) in fake.ws_live():
            break
        await asyncio.sleep(0.1)

    async def push(fan: int, text: str, reply_to: int | None = None) -> int:
        mid = next(ids)
        fr = fan_dm.frame(mid, people[fan], text)
        if reply_to:
            who = fr["api2_chat_message"]["fromUser"]
            fr["api2_chat_message"]["replyToMessage"] = {"id": reply_to, "text": "quoted", "mediaCount": 0, "fromUser": who}
        m = {**fr["api2_chat_message"], "lockedText": False}
        with fake.lock:
            fake.messages[acct].setdefault(fan, []).insert(0, m)
            fake.head_chat(acct, fan, m)
        if not await asyncio.to_thread(fake.push_ws, acct, fr):
            raise RuntimeError("three windows bench: the Creator's WS pump is not connected")
        return mid

    cookies = [{"name": c.name, "value": c.value, "url": ctx.app, "expires": time.time() + 86400} for c in ctx.owner.c.cookies.jar]
    async with async_playwright() as pw:
        exe = pw.chromium.executable_path
    apps = {"this": (ctx.stack.app_env_of(), None)}
    for name, path in others.items():
        apps[name] = (ctx.stack.build_next_app(name, cwd=path), path)
    if len(apps) > 1:
        ctx.stack.stop_app()
        ctx.stack.start_app(apps["this"][0])
    order = [*apps, *reversed(apps)] if len(apps) > 1 else ["this"] * cfg["reps"]
    if picked := str(p("order", "")):
        order = [[*apps][int(x)] for x in picked]
    legs, chats_seen, extras, live, lines = [], [], [], "this", []
    for i, name in enumerate(order):
        env, cwd = apps[name]
        if name != live:
            ctx.stack.stop_app()
            ctx.stack.start_app(env, **({"cwd": cwd} if cwd else {}))
            live = name
        if k := next((k for k in EXTRA if int(p(k, 0))), None):
            n = int(p(k, 0))
            res = await EXTRA[k].leg(exe, LAUNCH_ARGS, ctx.app, cookies, {**world, "run": f"{world['run']}{i}"}, push, cfg, n, i, ctx.out / f"{i}-{name}-{k}")
            extras.append((k, res))
            lines.append(f"== {i} {name} {k}: {json.dumps(res)}")
            (ctx.out / "bench-summary.txt").write_text("\n".join(lines))
            continue
        if n := int(p("one_chat", 0)):
            for phone in (False, True):
                res = await wb.one_chat_leg(exe, LAUNCH_ARGS, ctx.app, cookies, {**world, "run": f"{world['run']}{i}{int(phone)}"}, push, cfg, n, phone,
                                            ctx.out / f"{i}-{name}-{'phone' if phone else 'desktop'}")
                chats_seen.append(res)
                lines.append(f"== {i} {name} one chat, {'phone' if phone else 'desktop'}: {json.dumps(res)}")
                (ctx.out / "bench-summary.txt").write_text("\n".join(lines))
            continue
        for wins in cfg["wins"]:
            run_id = f"{world['run']}{i}{wins}"
            res = await wb.leg(exe, LAUNCH_ARGS, ctx.app, cookies, {**world, "run": run_id}, push, cfg, wins, ctx.out / f"{i}-{name}-{wins}win")
            legs.append({"app": name, "load": round(os.getloadavg()[0], 1), "run": run_id, **res})
            lines += wb.table(f"{i} {name} (load {legs[-1]['load']})", res, cfg["warm"])
            (ctx.out / "bench-summary.txt").write_text("\n".join(lines))
    ctx.note(*lines)
    ctx.metric("three_windows", {"cfg": cfg, "legs": [{k: v for k, v in x.items() if k in ("app", "wins", "load")} | {"growth": wb.growth(x["marks"]),
                                                      "actions": wb.action_stats(x, cfg["warm"])} for x in legs]})
    sent = [json.dumps(s) for s in fake.sends.get(str(acct), [])]
    want = sum(x["cycles"] for x in legs)
    ctx.check("every cycle's action reached its painted end state", not any(x["missed"] for x in legs) if legs else None, missed=[m for x in legs for m in x["missed"]][:10])
    ctx.check("each send reached OF once", len(sent) == want and all(sum(f"s{x['run']}n{i}x" in s for s in sent) == 1 for x in legs for i in range(x["cycles"])) if legs else None,
              sent=len(sent), want=want)
    lost = [b for x in legs for b in wb.blind(x["marks"])]
    ctx.check("every window's React Query client was found at every mark", not lost if legs else None, lost=lost[:10])
    if extras:
        ctx.check("every extra leg measured", all(EXTRA[k].ok(r) for k, r in extras), legs=extras)
    if chats_seen:
        ctx.check("one chat: the first line is found again, no row moves, a quote jump lands", all(wb.one_chat_ok(r) for r in chats_seen),
                  legs=[{k: r[k] for k in ("phone", "first_line_found", "row_shift_px", "quote_jump")} for r in chats_seen])
    ctx.check("no blob: URL left behind", not any(x["marks"][-1]["blobs_leaked"] for x in legs) if legs else None, leaked=[x["marks"][-1]["blobs_leaked"] for x in legs])
