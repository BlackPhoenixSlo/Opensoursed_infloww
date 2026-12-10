from __future__ import annotations

import asyncio
import copy
import importlib
import json
import re
import time
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright

from slop.actors import fan_dm
from slop.actors.ui import LAUNCH_ARGS, track
from slop.lib.chat_inbox_bench import PEEK_ID, THREAD_ROUTE, nonpeek_heads
from slop.lib.wan import DelayProxy, WanEdge
from slop.seed import agency, chat_media, fans, of_sessions, threads, ts, vault_items
from slop.seed import creators as creators_seed

_sc = importlib.import_module("slop.scenarios.2026-11-05-slow-connections")

UI = True
APP_MODE = "prod"
OF_WIRE = True
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}

CREATORS = 8
FANS = 40
VAULT_MEDIA = 48
SAVED_REPLIES = 120
SENSITIVE_WORDS = 200
OF_MS = 20
CDN_MS = 10
IDLE_S = 65
BUDGET_S = 900

IPHONE_UA = _sc.IPHONE_UA
FIX_DIR = Path(__file__).resolve().parents[2] / "app/lib/__fixtures__/of"

_NUM_SEG = re.compile(r"(?<=/)\d+(?=/|$)")
_HASH_SEG = re.compile(r"/[0-9a-f]{16,}(?=/|$|\.)")
_USER_ONE = re.compile(r"^/api2/v2/users/(\d+)$")
_CHAT_MEDIA = re.compile(r"^/api2/v2/chats/(\d+)/media(?:/([a-z]+))?$")
_CHAT_MSGS = re.compile(r"^/api2/v2/chats/(\d+)/messages$")
_CHAT_ONE = re.compile(r"^/api2/v2/chats/(\d+)$")


def _load_fixtures() -> dict:
    def load(name: str):
        return json.loads((FIX_DIR / name).read_text())
    me = load("profile-me.json")
    chats = load("messages-chats.json")["list"]
    thread = load("messages-thread.json")["list"]
    users = list(load("messages-users-list.json").values())
    vault_m = load("vault-media-all.json")["list"]
    vault_l = load("vault-lists.json")["list"]
    sub_chart = load("statistics-subscribers-chart.json")
    txs = load("statistics-transactions.json")["list"]
    chat_med = load("messages-chat-media.json")["list"]
    pinned = load("messages-pinned.json")["list"]
    msg_w_media = next(m for m in thread if m.get("media"))
    msg_plain = next(m for m in thread if not m.get("media"))
    return {
        "me": me, "chat": chats[0], "msg_plain": msg_plain, "msg_media": msg_w_media,
        "user": users[0], "vault_m": vault_m[0], "vault_l": vault_l,
        "sub_chart": sub_chart, "tx": txs[0], "chat_med": chat_med[0], "pinned": pinned[0],
    }


def _norm_route(method: str, path: str, query: str) -> str:
    p = _NUM_SEG.sub("{id}", path)
    p = _HASH_SEG.sub("/{hash}", p)
    if p.startswith("/_next/static/"):
        ext = Path(path).suffix or ""
        return f"{method} /_next/static/*{ext}"
    if p == "/img":
        return f"{method} /img"
    if p == "/admin/screens/inbox":
        cur = (parse_qs(query).get("cursor") or ["0"])[0]
        return f"{method} /admin/screens/inbox?cursor={'0' if cur == '0' else 'N'}"
    if p == "/admin/screens/chat":
        return f"{method} /admin/screens/chat"
    if p == "/admin/screens/dashboard":
        return f"{method} /admin/screens/dashboard"
    if p == "/api/of/v2/chats/{id}/messages":
        q = parse_qs(query)
        if q.get("filter"):
            return f"{method} /api/of/v2/chats/{{id}}/messages?filter={q['filter'][0]}"
        if q.get("peek"):
            return f"{method} /api/of/v2/chats/{{id}}/messages?peek=1"
        return f"{method} /api/of/v2/chats/{{id}}/messages"
    return f"{method} {p}"


def _kind(path: str, rtype: str) -> str:
    if rtype == "EventSource" or path == "/events":
        return "sse"
    if path.startswith("/api/of/"):
        return "api"
    if path in ("/img",) or path.startswith("/img/") or path.startswith("/admin/vault-ai/thumb") or rtype == "Image":
        return "img"
    if path.startswith(("/admin/", "/auth/", "/chatter/", "/push/", "/health", "/livez")):
        return "relay"
    if rtype == "Document":
        return "html"
    if rtype == "Script" or path.endswith(".js"):
        return "js"
    if rtype == "Stylesheet" or path.endswith(".css"):
        return "css"
    if rtype == "Font" or path.endswith((".woff2", ".woff", ".ttf")):
        return "font"
    if rtype in ("Fetch", "XHR"):
        return "relay"
    return "other"


class CountingProxy(DelayProxy):
    def __init__(self, upstream: tuple[str, int], one_way_s: float):
        self.c2s_bytes = 0
        self.s2c_bytes = 0
        self._upstream_peer = upstream
        super().__init__(upstream, one_way_s)

    def snapshot(self) -> dict[str, int]:
        return {"s2c": self.s2c_bytes, "c2s": self.c2s_bytes}

    async def _conn(self, cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        self.connections += 1
        writers, pipes = [cw], []
        try:
            await asyncio.sleep(2 * self.d)
            ur, uw = await asyncio.open_connection(*self.upstream)
            writers.append(uw)
            pipes = [
                asyncio.create_task(self._counted_pipe(cr, uw, "c2s")),
                asyncio.create_task(self._counted_pipe(ur, cw, "s2c")),
            ]
            await asyncio.gather(*pipes)
        except OSError:
            pass
        finally:
            for t in pipes:
                t.cancel()
            for w in writers:
                w.close()
            await asyncio.gather(*pipes, return_exceptions=True)

    async def _counted_pipe(self, src: asyncio.StreamReader, dst: asyncio.StreamWriter, direction: str) -> None:
        while True:
            try:
                data = await src.read(65536)
            except OSError:
                data = b""
            if not data:
                if dst.can_write_eof():
                    dst.write_eof()
                return
            if direction == "s2c":
                self.s2c_bytes += len(data)
            else:
                self.c2s_bytes += len(data)
            dst.write(data)
            await dst.drain()


class WireMeter:
    def __init__(self, cdp, session: str):
        self.session = session
        self.flow = "init"
        self.reqs: dict[str, dict] = {}
        self.order: list[str] = []
        self.sse_events: list[dict] = []
        self._t0 = time.time()
        cdp.on("Network.requestWillBeSent", self._sent)
        cdp.on("Network.responseReceived", self._resp)
        cdp.on("Network.dataReceived", self._data)
        cdp.on("Network.loadingFinished", self._done)
        cdp.on("Network.loadingFailed", self._failed)
        cdp.on("Network.eventSourceMessageReceived", self._sse_msg)

    def set_flow(self, name: str) -> None:
        self.flow = name
        self._t0 = time.time()

    def _sent(self, e: dict) -> None:
        u = urlsplit(e["request"]["url"])
        if u.scheme not in ("http", "https"):
            return
        rid = e["requestId"]
        post = e["request"].get("postData") or ""
        req_bytes = len(post.encode("utf-8", errors="ignore")) if isinstance(post, str) else 0
        if rid not in self.reqs:
            self.order.append(rid)
        self.reqs[rid] = {
            "session": self.session,
            "flow": self.flow,
            "method": e["request"]["method"],
            "path": u.path,
            "query": u.query,
            "route": _norm_route(e["request"]["method"], u.path, u.query),
            "kind": _kind(u.path, e.get("type", "")),
            "status": None,
            "encoding": "none",
            "mime": "",
            "cached": False,
            "wire_bytes": 0,
            "chunk_wire_bytes": 0,
            "raw_bytes": 0,
            "req_bytes": req_bytes,
            "done": False,
            "failed": None,
            "t_start": time.time(),
            "t_end": None,
        }

    def _resp(self, e: dict) -> None:
        r = self.reqs.get(e["requestId"])
        if r is None:
            return
        resp = e["response"]
        r["status"] = resp.get("status")
        r["mime"] = resp.get("mimeType") or ""
        hdrs = {k.lower(): v for k, v in (resp.get("headers") or {}).items()}
        r["encoding"] = hdrs.get("content-encoding") or "none"
        r["cached"] = bool(resp.get("fromDiskCache") or resp.get("fromMemoryCache"))
        if "text/event-stream" in r["mime"]:
            r["kind"] = "sse"

    def _data(self, e: dict) -> None:
        r = self.reqs.get(e["requestId"])
        if r is None:
            return
        r["raw_bytes"] += int(e.get("dataLength") or 0)
        r["chunk_wire_bytes"] += int(e.get("encodedDataLength") or 0)

    def _done(self, e: dict) -> None:
        r = self.reqs.get(e["requestId"])
        if r is None:
            return
        r["done"] = True
        r["t_end"] = time.time()
        enc = int(e.get("encodedDataLength") or 0)
        r["wire_bytes"] = enc if enc > 0 else r["chunk_wire_bytes"]

    def _failed(self, e: dict) -> None:
        r = self.reqs.get(e["requestId"])
        if r is None:
            return
        r["done"] = True
        r["t_end"] = time.time()
        r["failed"] = e.get("errorText") or "failed"
        if r["wire_bytes"] == 0 and r["chunk_wire_bytes"] > 0:
            r["wire_bytes"] = r["chunk_wire_bytes"]

    def _sse_msg(self, e: dict) -> None:
        name = e.get("eventName") or "message"
        eid = e.get("eventId") or ""
        data = e.get("data") or ""
        frame_bytes = len(f"id: {eid}\nevent: {name}\ndata: {data}\n\n".encode("utf-8"))
        self.sse_events.append({
            "session": self.session,
            "flow": self.flow,
            "event": name,
            "data_bytes": len(data.encode("utf-8")),
            "frame_bytes": frame_bytes,
            "t": time.time(),
        })

    async def settle(self, idle_ms: int = 1200, timeout_s: float = 25.0) -> None:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            now = time.time()
            active = [r for r in self.reqs.values()
                      if r["kind"] != "sse" and not r["done"] and not r["path"].startswith("/admin/perflog")]
            last_end = max((r["t_end"] or r["t_start"] for r in self.reqs.values()
                            if r["kind"] != "sse" and not r["path"].startswith("/admin/perflog")), default=self._t0)
            if not active and (now - max(last_end, self._t0)) * 1000 >= idle_ms:
                return
            await asyncio.sleep(0.1)

    def finalize(self) -> tuple[list[dict], list[dict]]:
        sse_frame_total = sum(ev["frame_bytes"] for ev in self.sse_events)
        sse_reqs = [self.reqs[rid] for rid in self.order if self.reqs[rid]["kind"] == "sse"]
        sse_chunk_total = sum(max(r["wire_bytes"], r["chunk_wire_bytes"]) for r in sse_reqs)
        rows = []
        for rid in self.order:
            r = dict(self.reqs[rid])
            if r["kind"] == "sse":
                w = max(r["wire_bytes"], r["chunk_wire_bytes"])
                if w == 0 and sse_chunk_total == 0 and r is sse_reqs[0]:
                    w = sse_frame_total
                r["wire_bytes"] = w
                if r["raw_bytes"] == 0:
                    r["raw_bytes"] = w
            elif r["wire_bytes"] == 0 and r["chunk_wire_bytes"] > 0:
                r["wire_bytes"] = r["chunk_wire_bytes"]
            rows.append(r)
        return rows, list(self.sse_events)


def _signed_asset(assets: dict, host: str, path: str, exp: int, size: int) -> str:
    url = chat_media.sign(host, path, exp)
    assets[f"{host}{path}"] = {"host": host, "path": path, "size": size, "url": url}
    return url


def _build_world(ctx, fix: dict):
    w = ctx.world
    rng = w.rng("nbr-wire")
    exp = int(w.now.timestamp()) + 6 * 3600
    cs = creators_seed.seed(w, ctx.param("creators", CREATORS))
    by_creator = fans.seed(w, cs, ctx.param("fans", FANS))
    threads.seed(w, by_creator, frac=1.0, msgs=12)
    of_sessions.seed(w, cs)

    assets: dict = {}
    con = w.sql()

    vault_items.seed(w, [cs[1]], {cs[1]["id"]: 60})

    rich_events = json.dumps([{"date": "2026-12-01", "summary": "Bought beach set PPV and tipped $50"} for _ in range(6)])
    rich_style = json.dumps({"tone": "playful", "prefers": ["voice", "customs"], "avg_len": 42})
    rich_claims = json.dumps({"age": "24", "city": "Miami", "job": "model"})
    with con:
        for c in cs[:3]:
            for f in by_creator[c["id"]][:10]:
                con.execute(
                    "UPDATE fans SET notes=?, applied_notes=?, recent_events=?, recent_events_timeline=?, "
                    "communication_style=?, occupation=?, home_city=?, hobbies=?, fetishes=?, self_description=?, "
                    "description=?, persona_claims_json=? "
                    "WHERE account_id=? AND fan_id=?",
                    ("VIP buyer, prefers casual banter and evening customs. " * 4,
                     "Applied note summary from previous shift. " * 3,
                     rich_events, rich_events, rich_style, "Software Engineer", "Austin",
                     "hiking, cars, photography", "lingerie, heels", "Friendly returning sub who tips weekly.",
                     "Long-form fan bio and preference notes for chatters. " * 3, rich_claims,
                     c["id"], f["id"]),
                )

        sr_rows = []
        for c in cs[:2]:
            for i in range(ctx.param("saved_replies", SAVED_REPLIES)):
                media_json = json.dumps([{"id": 950_000_000 + (i % 24), "type": "photo",
                                          "thumb": f"https://cdn2.onlyfans.com/files/sr/{i}.jpg"}]) if i % 2 == 0 else "[]"
                sr_rows.append((
                    c["id"], f"Script {i:03d}",
                    f"Hey babe! Just thought of you today — want to see what I filmed for you earlier? (step {i})",
                    2500 if i % 3 == 0 else 0, 0, media_json, "[]", "[]", None, None,
                    f"seq_{i // 10}", i % 10, json.dumps(["tease", "ppv", f"tier{i % 4}"]),
                    "Use after warm greeting when fan replies within 5 min.", None, i % 17,
                    ts(w.now - timedelta(days=5)), ts(w.now - timedelta(hours=i % 48)),
                ))
        con.executemany(
            "INSERT INTO saved_replies(account_id, title, text, price_cents, locked_text, media_json, "
            "tagged_users_json, previews_json, gif_id, gif_url, script_id, script_step, tags_json, notes, "
            "conditional, sent_count, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            sr_rows,
        )

        sw_rows = [(w.user_id, f"bannedword{i:03d}", f"bannedword{i:03d}", ts(w.now))
                   for i in range(ctx.param("sensitive_words", SENSITIVE_WORDS))]
        con.executemany(
            "INSERT INTO sensitive_words(agency_user_id, word, word_key, created_at) VALUES (?,?,?,?)", sw_rows
        )

        extra_msgs = []
        extra_media = []
        vs_rows = []
        mid_seq = 9_100_000_000_000
        med_seq = 910_000_000
        for ci in (0, 1):
            aid = cs[ci]["id"]
            for fi in range(3):
                fan = by_creator[aid][fi]
                for k in range(18):
                    mid_seq += 1
                    has_pic = (k % 3 == 0)
                    at = w.now - timedelta(minutes=(20 - k) * 3)
                    m_ids = []
                    if has_pic:
                        med_seq += 1
                        m_ids.append(med_seq)
                        host = chat_media.SIGNED_HOSTS[med_seq % 2]
                        th_u = _signed_asset(assets, host, f"/files/c/{med_seq}_300x300.jpg", exp, 9_500)
                        src_u = _signed_asset(assets, host, f"/files/c/{med_seq}_full.jpg", exp, 65_000)
                        extra_media.append((aid, fan["id"], mid_seq, med_seq, "photo", 960, 1280, th_u, src_u, None, ts(at), ts(at)))
                    extra_msgs.append((
                        aid, fan["id"], mid_seq, "in" if k % 2 == 0 else "out",
                        fan["name"] if k % 2 == 0 else aid,
                        f"Message line {k} with realistic chatter conversation context",
                        json.dumps(m_ids), len(m_ids), 1500 if (k % 4 == 1) else 0,
                        1 if (k % 4 == 1) else None, 0, ts(at) if (k % 4 == 1) else None, 0, 0, None, ts(at), ts(at),
                    ))
                con.execute(
                    "UPDATE chats SET last_message_id=?, last_message_at=?, last_message_preview=?, unread_count=? "
                    "WHERE account_id=? AND fan_id=?",
                    (mid_seq, ts(w.now - timedelta(minutes=fi + 1)), f"Latest msg from {fan['name']}",
                     1 if fi < 2 else 0, aid, fan["id"]),
                )
                for s_i in range(40):
                    vs_rows.append((aid, fan["id"], 950_000_000 + s_i, None, 2000, ts(w.now - timedelta(days=s_i + 1)),
                                    1 if s_i % 3 == 0 else 0))
        con.executemany(
            "INSERT INTO messages(account_id, fan_id, message_id, direction, sender_name, body, media_ids, "
            "media_count, price_cents, is_paid, is_tip, purchased_at, is_unsent, is_promise, sent_by_employee_id, "
            "created_at, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", extra_msgs
        )
        con.executemany(
            "INSERT INTO message_media(account_id, fan_id, message_id, media_id, type, width, height, "
            "thumb_url, source_url, duration_ms, ingested_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", extra_media
        )
        con.executemany(
            "INSERT INTO vault_sends(account_id, fan_id, media_id, message_id, price_cents, sent_at, was_purchased) "
            "VALUES (?,?,?,?,?,?,?)", vs_rows
        )

    rows = con.execute("SELECT account_id, fan_id, message_id, direction, body, price_cents, is_paid, created_at "
                       "FROM messages ORDER BY account_id, fan_id, created_at DESC, message_id DESC").fetchall()
    m_rows = con.execute("SELECT account_id, fan_id, message_id, media_id, thumb_url, source_url "
                         "FROM message_media ORDER BY media_id").fetchall()
    unread_map = dict(((a, f), u) for a, f, u in con.execute("SELECT account_id, fan_id, unread_count FROM chats"))
    con.close()

    by_msg: dict[tuple, list[dict]] = {}
    med_tmpl = fix["msg_media"]["media"][0]
    for a, f, mid, med_id, th_u, src_u in m_rows:
        m_obj = copy.deepcopy(med_tmpl)
        m_obj["id"] = med_id
        m_obj["files"]["thumb"]["url"] = th_u
        m_obj["files"]["preview"]["url"] = th_u
        m_obj["files"]["squarePreview"]["url"] = th_u
        m_obj["files"]["full"]["url"] = src_u
        by_msg.setdefault((a, f, mid), []).append(m_obj)

    msgs: dict[str, dict[int, list[dict]]] = {c["id"]: {} for c in cs}
    for a, f, mid, d, body, price_c, is_paid, at in rows:
        media = by_msg.get((a, f, mid), [])
        m_obj = copy.deepcopy(fix["msg_media"] if media else fix["msg_plain"])
        m_obj.update({
            "id": mid,
            "text": f"<p>{body or ''}</p>",
            "createdAt": _sc._iso(at),
            "fromUser": {"id": f if d == "in" else int(a), "_view": "s"},
            "chatUserId": f,
            "price": round((price_c or 0) / 100, 2),
            "isFree": not bool(price_c),
            "isOpened": bool(is_paid) if price_c else True,
            "mediaCount": len(media),
            "media": media,
        })
        msgs[a].setdefault(f, []).append(m_obj)

    unread_keys = {(cs[0]["id"], by_creator[cs[0]["id"]][i]["id"]) for i in range(3)} | {
        (cs[1]["id"], by_creator[cs[1]["id"]][i]["id"]) for i in range(2)
    }
    con = w.sql()
    with con:
        con.execute("UPDATE chats SET unread_count = 0")
        con.executemany("UPDATE chats SET unread_count = 1 WHERE account_id = ? AND fan_id = ?", list(unread_keys))
    con.close()

    chats: dict[str, list[dict]] = {}
    for c in cs:
        aid = c["id"]
        items = []
        for f_obj in by_creator[aid]:
            fid = f_obj["id"]
            thread = msgs[aid][fid]
            row = copy.deepcopy(fix["chat"])
            row["withUser"] = {"id": fid, "_view": "s"}
            row["unreadMessagesCount"] = 1 if (aid, fid) in unread_keys else 0
            row["hasUnread"] = (aid, fid) in unread_keys
            row["lastMessage"] = copy.deepcopy(thread[0])
            items.append(row)
        items.sort(key=lambda x: x["lastMessage"]["createdAt"], reverse=True)
        chats[aid] = items

    profiles: dict[str, dict] = {}
    vault_media: dict[str, list[dict]] = {}
    vault_lists: dict[str, list[dict]] = {}
    purchases: dict[str, list[dict]] = {}
    users_by_id: dict[int, dict] = {}
    for ci, c in enumerate(cs):
        aid = c["id"]
        av_u = _signed_asset(assets, chat_media.SIGNED_HOSTS[ci % 2], f"/files/av/creator_{aid}.jpg", exp, 7_000)
        p = copy.deepcopy(fix["me"])
        p.update({
            "id": int(aid), "username": f"creator_{ci}", "name": c["name"],
            "avatar": av_u, "avatarThumbs": {"c50": av_u, "c144": av_u},
            "isPerformer": True, "tipsEnabled": True,
        })
        profiles[aid] = p

        vm_list = []
        for vi in range(ctx.param("vault_media", VAULT_MEDIA)):
            mid = 950_000_000 + vi
            host = chat_media.SIGNED_HOSTS[vi % 2]
            th_u = _signed_asset(assets, host, f"/files/v/{ci}_{vi:03d}_300x300.jpg", exp, 8_000)
            full_u = _signed_asset(assets, host, f"/files/v/{ci}_{vi:03d}_full.jpg", exp, 60_000)
            vm = copy.deepcopy(fix["vault_m"])
            vm["id"] = mid
            vm["createdAt"] = ts(w.now - timedelta(hours=vi))[:19].replace(" ", "T") + "+00:00"
            vm["files"]["thumb"]["url"] = th_u
            vm["files"]["preview"]["url"] = th_u
            vm["files"]["squarePreview"]["url"] = th_u
            vm["files"]["full"]["url"] = full_u
            vm["listStates"] = [
                {"id": 700 + li, "type": "custom", "name": f"Vault Folder {li:02d}",
                 "hasMedia": li in (vi % 20, (vi + 3) % 20), "canAddMedia": True}
                for li in range(20)
            ]
            vm_list.append(vm)
        vault_media[aid] = vm_list
        vl_copy = copy.deepcopy(fix["vault_l"])
        for li_idx, folder in enumerate(vl_copy):
            for mi_idx, med in enumerate(folder.get("medias") or []):
                cov_u = _signed_asset(assets, chat_media.SIGNED_HOSTS[(li_idx + mi_idx) % 2],
                                      f"/files/vl/{ci}_{li_idx}_{mi_idx}_300.jpg", exp, 6_000)
                if isinstance(med, dict):
                    if isinstance(med.get("files"), dict):
                        for fk, fv in med["files"].items():
                            if isinstance(fv, dict) and fv.get("url"):
                                fv["url"] = cov_u
                    if med.get("thumb"):
                        med["thumb"] = cov_u
                    if med.get("preview"):
                        med["preview"] = cov_u
                    if med.get("squarePreview"):
                        med["squarePreview"] = cov_u
        vault_lists[aid] = vl_copy

        notifs = []
        for fi, f_obj in enumerate(by_creator[aid]):
            u = copy.deepcopy(fix["user"])
            u["id"] = f_obj["id"]
            u["name"] = f_obj["name"]
            u["displayName"] = f_obj["name"]
            u["username"] = f_obj["username"]
            fav_u = _signed_asset(assets, chat_media.SIGNED_HOSTS[fi % 2], f"/files/fav/{f_obj['id']}.jpg", exp, 5_500)
            u["avatar"] = fav_u
            u["avatarThumbs"] = {"c50": fav_u, "c144": fav_u}
            users_by_id[f_obj["id"]] = u
            if fi < 15:
                notifs.append({
                    "id": f"n_{aid}_{fi}",
                    "type": "purchases" if fi % 2 == 0 else "tip",
                    "subType": "message",
                    "text": f"<b>{f_obj['name']}</b> purchased your message for $25.00",
                    "createdAt": ts(w.now - timedelta(minutes=fi * 15))[:19].replace(" ", "T") + "+00:00",
                    "user": copy.deepcopy(u),
                    "price": 25,
                })
        purchases[aid] = notifs

    fake = ctx.of_wire
    fake.latency_s = ctx.param("of_ms", OF_MS) / 1000
    fake.profiles.update(profiles)
    fake.chats.update(chats)
    fake.messages.update(msgs)
    fake.vault_media.update(vault_media)
    fake.vault_lists.update(vault_lists)
    fake.purchases.update(purchases)

    tx_list = []
    for ti in range(30):
        t = copy.deepcopy(fix["tx"])
        f_obj = by_creator[cs[0]["id"]][ti % len(by_creator[cs[0]["id"]])]
        t["id"] = f"tx_{ti}"
        t["user"]["id"] = f_obj["id"]
        t["user"]["name"] = f_obj["name"]
        t["user"]["username"] = f_obj["username"]
        tx_list.append(t)

    def extra_handler(h, method: str, u, uid: str, route: str, raw: bytes) -> bool:
        if method != "GET":
            return False
        q = parse_qs(u.query)
        if u.path == "/api2/v2/subscriptions/subscribers/chart":
            h._record(uid, route, 200, fix["sub_chart"])
            return True
        if u.path == "/api2/v2/payouts/transactions":
            lim = int((q.get("limit") or ["50"])[0])
            h._record(uid, route, 200, {"list": tx_list[:lim], "hasMore": False})
            return True
        if u.path == "/api2/v2/users/notifications":
            typ = (q.get("type") or [""])[0]
            lim = int((q.get("limit") or ["20"])[0])
            feed = [n for n in purchases.get(uid, ()) if not typ or n["type"] == typ]
            h._record(uid, route, 200, {"list": feed[:lim], "hasMore": False})
            return True
        if u.path == "/api2/v2/users/list":
            ids_raw = q.get("a[]") or q.get("ids[]") or q.get("ids") or []
            out = {}
            for s in ids_raw:
                for tok in s.split(","):
                    if tok.strip().isdigit() and int(tok.strip()) in users_by_id:
                        out[tok.strip()] = users_by_id[int(tok.strip())]
            h._record(uid, route, 200, out)
            return True
        if m := _USER_ONE.fullmatch(u.path):
            fid = int(m.group(1))
            if fid in users_by_id:
                uobj = copy.deepcopy(users_by_id[fid])
                uobj["subscribedOnData"] = {
                    "status": "active", "price": 9.99, "totalSumm": 125.0, "messagesSumm": 80.0,
                    "tipsSumm": 35.0, "duration": "3 months", "expiredAt": "2027-01-15T00:00:00+00:00",
                    "subscribes": [{"id": 1, "price": 9.99, "status": "active"}],
                }
                h._record(uid, route, 200, uobj)
                return True
        if m := _CHAT_ONE.fullmatch(u.path):
            fid = int(m.group(1))
            row = next((r for r in chats.get(uid, ()) if r["withUser"]["id"] == fid), None)
            if row:
                h._record(uid, route, 200, row)
                return True
        if m := _CHAT_MSGS.fullmatch(u.path):
            if (q.get("filter") or [""])[0] == "pinned":
                fid = int(m.group(1))
                pins = []
                for pi in range(3):
                    p = copy.deepcopy(fix["pinned"])
                    p["id"] = 8_500_000_000 + fid * 10 + pi
                    p["fromUser"] = {"id": fid, "_view": "s"}
                    pins.append(p)
                h._record(uid, route, 200, {"list": pins, "hasMore": False})
                return True
        if m := _CHAT_MEDIA.fullmatch(u.path):
            fid = int(m.group(1))
            lim = int((q.get("limit") or ["20"])[0])
            items = []
            for ki in range(min(12, lim)):
                cm = copy.deepcopy(fix["chat_med"])
                cm["id"] = 8_600_000_000 + fid * 100 + ki
                cm["fromUser"] = {"id": int(uid), "_view": "s"}
                cm["price"] = 25 if ki % 2 == 0 else 0
                cm["isOpened"] = (ki % 3 == 0)
                if cm.get("media"):
                    th_u = _signed_asset(assets, chat_media.SIGNED_HOSTS[ki % 2],
                                         f"/files/cm/{uid}_{fid}_{ki}_300.jpg", exp, 8_500)
                    for fkey in ("thumb", "preview", "squarePreview", "full"):
                        if fkey in cm["media"][0].get("files", {}):
                            cm["media"][0]["files"][fkey]["url"] = th_u
                items.append(cm)
            h._record(uid, route, 200, {"list": items, "hasMore": False})
            return True
        return False

    fake.extra_routes.append(extra_handler)
    targets = {
        "c0_unread": {"account_id": cs[0]["id"], "fan": chats[cs[0]["id"]][0]["withUser"]["id"],
                      "username": f"u{chats[cs[0]['id']][0]['withUser']['id']}",
                      "newest": msgs[cs[0]["id"]][chats[cs[0]["id"]][0]["withUser"]["id"]][0]["id"]},
        "c0_read": {"account_id": cs[0]["id"], "fan": chats[cs[0]["id"]][3]["withUser"]["id"],
                    "username": f"u{chats[cs[0]['id']][3]['withUser']['id']}",
                    "newest": msgs[cs[0]["id"]][chats[cs[0]["id"]][3]["withUser"]["id"]][0]["id"]},
        "c1_mirror": {"account_id": cs[1]["id"], "fan": chats[cs[1]["id"]][0]["withUser"]["id"],
                      "username": f"u{chats[cs[1]['id']][0]['withUser']['id']}",
                      "newest": msgs[cs[1]["id"]][chats[cs[1]["id"]][0]["withUser"]["id"]][0]["id"]},
    }
    return cs, by_creator, chats, msgs, users_by_id, profiles, assets, targets


def _realistic_ws_frame(mid: int, fan_u: dict, text: str, fix: dict, *, with_media: bool = False,
                        media_urls: tuple[str, str] | None = None) -> dict:
    m = copy.deepcopy(fix["msg_media"] if with_media else fix["msg_plain"])
    m.update({
        "id": mid,
        "text": f"<p>{text}</p>",
        "fromUser": copy.deepcopy(fan_u),
        "createdAt": fan_dm._now_iso(),
        "isFree": True, "price": 0, "isOpened": False,
    })
    if with_media and m.get("media") and media_urls:
        th_u, full_u = media_urls
        m["mediaCount"] = 1
        m["media"] = [m["media"][0]]
        m["media"][0]["id"] = mid + 500_000
        for k in ("thumb", "preview", "squarePreview"):
            if k in m["media"][0].get("files", {}):
                m["media"][0]["files"][k]["url"] = th_u
        if "full" in m["media"][0].get("files", {}):
            m["media"][0]["files"]["full"]["url"] = full_u
    else:
        m["mediaCount"] = 0
        m["media"] = []
    return {"api2_chat_message": m}


def _realistic_toast_frame(fan_u: dict, creator_u: dict) -> dict:
    return {"toasts": [{
        "id": f"toast_{fan_u['id']}",
        "type": "tip",
        "text": f'<a href="/{fan_u["username"]}"><img src="{fan_u.get("avatar","")}" /><b>{fan_u["name"]}</b></a> tipped you $25.00!',
        "createdAt": fan_dm._now_iso(),
        "data": {"relatedUser": copy.deepcopy(fan_u), "amount": 25.0, "replacements": {"{NAME}": fan_u["name"]}},
        "user": copy.deepcopy(creator_u),
    }]}


async def _run_session(ctx, browser, edge, proxy: CountingProxy, *, session: str, targets: dict,
                       by_creator: dict, users_by_id: dict, profiles: dict, live_media_urls: tuple[str, str],
                       fix: dict, clicks: dict, inject_base: int) -> dict:
    is_phone = session == "phone"
    bctx_kw = ({"viewport": {"width": 390, "height": 844}, "has_touch": True, "user_agent": IPHONE_UA,
                "service_workers": "block"} if is_phone
               else {"viewport": {"width": 1600, "height": 1000}, "service_workers": "block"})
    bctx = await browser.new_context(**bctx_kw)
    track(ctx, bctx)
    await bctx.add_cookies([{"name": c.name, "value": c.value, "url": edge.url,
                             "expires": time.time() + 86400} for c in ctx.owner.c.cookies.jar])
    page = await bctx.new_page()
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)[:200]))
    cdp = await bctx.new_cdp_session(page)
    await cdp.send("Network.enable")
    meter = WireMeter(cdp, session)
    tcp0 = proxy.snapshot()
    timeout_ms = 60_000
    ui_ok: dict[str, bool] = {}
    sse_latencies_ms: list[int] = []
    prefix = "p" if is_phone else "d"
    fake = ctx.of_wire

    try:
        meter.set_flow(f"{prefix}-dashboard")
        await page.goto(edge.url + "/", wait_until="commit", timeout=timeout_ms)
        await page.locator('[data-control="total"] [data-figure]').first.wait_for(timeout=timeout_ms)
        await meter.settle()
        ui_ok["dashboard"] = True

        meter.set_flow(f"{prefix}-creators")
        await page.goto(edge.url + "/creators", wait_until="commit", timeout=timeout_ms)
        await page.locator("table tbody tr").first.wait_for(timeout=timeout_ms)
        await meter.settle()
        ui_ok["creators"] = True

        meter.set_flow(f"{prefix}-inbox")
        await page.goto(edge.url + "/messages-pro", wait_until="commit", timeout=timeout_ms)
        rows = page.locator("[data-chat-row]")
        await rows.first.wait_for(timeout=timeout_ms)
        await meter.settle(idle_ms=1800)
        ui_ok["inbox"] = await rows.count() > 0

        chat_plan = ([("chat1-unread", targets["c0_unread"]), ("chat2-read", targets["c0_read"])] if is_phone
                     else [("chat1-unread", targets["c0_unread"]), ("chat2-read", targets["c0_read"]),
                           ("chat3-mirror", targets["c1_mirror"])])
        for cname, t in chat_plan:
            meter.set_flow(f"{prefix}-{cname}")
            if is_phone and cname != "chat1-unread":
                back = page.locator('button[aria-label*="Back"], button:has-text("Back")').first
                if await back.count():
                    await back.click()
                else:
                    await page.goto(edge.url + "/messages-pro", wait_until="commit", timeout=timeout_ms)
                await rows.first.wait_for(timeout=timeout_ms)
            row = rows.filter(has=page.get_by_text(f"@{t['username']}", exact=True)).first
            await row.wait_for(timeout=timeout_ms)
            clicks.setdefault((t["account_id"], t["fan"]), time.time())
            await row.click()
            await page.locator(f'[data-msg-id="{t["newest"]}"]').first.wait_for(timeout=timeout_ms)
            await meter.settle(idle_ms=1500)
            ui_ok[cname] = True

        if not is_phone:
            meter.set_flow("d-vault-mirror")
            await page.locator("[data-composer-area]").get_by_role("button", name="Vault", exact=True).click()
            await page.locator("[role=dialog] [data-tile-id]").first.wait_for(timeout=timeout_ms)
            await meter.settle()
            ui_ok["vault_mirror"] = True
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(300)

            t0_c = targets["c0_unread"]
            row0 = rows.filter(has=page.get_by_text(f"@{t0_c['username']}", exact=True)).first
            await row0.click()
            await page.locator(f'[data-msg-id="{t0_c["newest"]}"]').first.wait_for(timeout=timeout_ms)
            await meter.settle()

        meter.set_flow(f"{prefix}-vault-live")
        await page.locator("[data-composer-area]").get_by_role("button", name="Vault", exact=True).click()
        await page.locator("[role=dialog] [data-tile-id]").first.wait_for(timeout=timeout_ms)
        await meter.settle()
        ui_ok["vault_live"] = True
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)

        meter.set_flow(f"{prefix}-send-recv")
        active_t = targets["c0_read"] if is_phone else targets["c0_unread"]
        box = page.locator("[data-composer-area] textarea").first
        await box.click()
        send_txt = f"nbr wire send {session}"
        await box.fill(send_txt)
        await page.keyboard.press("Enter")
        await page.locator("[data-msg-id]", has_text=send_txt).first.wait_for(timeout=timeout_ms)

        n_in = 4 if is_phone else 6
        for k in range(n_in):
            mid = inject_base + k
            f_id = active_t["fan"] if k in (0, 1) else by_creator[active_t["account_id"]][10 + k]["id"]
            with_med = k in (1, 3)
            fr = _realistic_ws_frame(mid, users_by_id[f_id], f"nbr inbound dm {session} #{k}", fix,
                                     with_media=with_med, media_urls=live_media_urls)
            with fake.lock:
                fake.messages[active_t["account_id"]].setdefault(f_id, []).insert(0, fr["api2_chat_message"])
                fake.head_chat(active_t["account_id"], f_id, fr["api2_chat_message"])
                fake.chats[active_t["account_id"]][0]["unreadMessagesCount"] = 1
            if k == 0:
                (await fan_dm.inject(ctx.owner, active_t["account_id"],
                                     fan_dm.typing_frame(users_by_id[f_id]))).raise_for_status()
            t_inj = time.monotonic()
            (await fan_dm.inject(ctx.owner, active_t["account_id"], fr)).raise_for_status()
            if k in (0, 1):
                await page.locator(f'[data-msg-id="{mid}"]').first.wait_for(timeout=timeout_ms)
                sse_latencies_ms.append(round((time.monotonic() - t_inj) * 1000))
            await asyncio.sleep(0.25)
        toast_fan = users_by_id[by_creator[active_t["account_id"]][12]["id"]]
        (await fan_dm.inject(ctx.owner, active_t["account_id"],
                             _realistic_toast_frame(toast_fan, profiles[active_t["account_id"]]))).raise_for_status()
        await meter.settle(idle_ms=1500)
        ui_ok["send_recv"] = True

        if not is_phone:
            meter.set_flow("d-page2")
            await page.evaluate("""() => {
              const rows = [...document.querySelectorAll('[data-chat-row]')];
              let el = rows[0] && rows[0].parentElement;
              while (el && !/(auto|scroll)/.test(getComputedStyle(el).overflowY)) el = el.parentElement;
              if (el) { el.scrollTop = el.scrollHeight; el.dispatchEvent(new WheelEvent('wheel', {deltaY: 1200, bubbles: true})); }
            }""")
            await page.wait_for_timeout(1500)
            await meter.settle(idle_ms=1500)
            ui_ok["page2"] = True

        meter.set_flow(f"{prefix}-idle")
        idle_s = ctx.param("idle_s", IDLE_S)
        half = idle_s / 2
        await asyncio.sleep(half)
        mid_id = inject_base + 50
        idle_fr = _realistic_ws_frame(mid_id, users_by_id[active_t["fan"]], f"nbr idle dm {session}", fix,
                                      with_media=True, media_urls=live_media_urls)
        with fake.lock:
            fake.messages[active_t["account_id"]].setdefault(active_t["fan"], []).insert(0, idle_fr["api2_chat_message"])
            fake.head_chat(active_t["account_id"], active_t["fan"], idle_fr["api2_chat_message"])
        t_inj = time.monotonic()
        (await fan_dm.inject(ctx.owner, active_t["account_id"], idle_fr)).raise_for_status()
        await page.locator(f'[data-msg-id="{mid_id}"]').first.wait_for(timeout=timeout_ms)
        sse_latencies_ms.append(round((time.monotonic() - t_inj) * 1000))
        await asyncio.sleep(max(0.0, idle_s - half))

    finally:
        reqs, sse_events = meter.finalize()
        tcp1 = proxy.snapshot()
        await bctx.close()

    return {
        "session": session,
        "tcp_s2c_bytes": tcp1["s2c"] - tcp0["s2c"],
        "tcp_c2s_bytes": tcp1["c2s"] - tcp0["c2s"],
        "reqs": reqs,
        "sse_events": sse_events,
        "sse_latencies_ms": sse_latencies_ms,
        "ui_ok": ui_ok,
        "page_errors": page_errors,
    }


def _summarize(sessions: list[dict]) -> dict:
    all_reqs = [r for s in sessions for r in s["reqs"]]
    all_sse = [ev for s in sessions for ev in s["sse_events"]]

    def agg(reqs: list[dict]) -> dict:
        wire = sum(r["wire_bytes"] for r in reqs)
        raw = sum(r["raw_bytes"] for r in reqs)
        up = sum(r["req_bytes"] for r in reqs)
        data_reqs = [r for r in reqs if r["kind"] in ("api", "relay", "sse", "html")]
        return {
            "requests": len(reqs),
            "wire_bytes": wire,
            "raw_bytes": raw,
            "req_bytes": up,
            "data_wire_bytes": sum(r["wire_bytes"] for r in data_reqs),
            "data_raw_bytes": sum(r["raw_bytes"] for r in data_reqs),
            "data_requests": len(data_reqs),
        }

    by_kind: dict[str, list[dict]] = defaultdict(list)
    by_route: dict[str, list[dict]] = defaultdict(list)
    by_flow: dict[str, list[dict]] = defaultdict(list)
    for r in all_reqs:
        by_kind[r["kind"]].append(r)
        by_route[r["route"]].append(r)
        by_flow[r["flow"]].append(r)

    routes_table = []
    for route, rs in by_route.items():
        encs = sorted({r["encoding"] for r in rs})
        routes_table.append({
            "route": route,
            "kind": rs[0]["kind"],
            "n": len(rs),
            "wire_bytes": sum(r["wire_bytes"] for r in rs),
            "raw_bytes": sum(r["raw_bytes"] for r in rs),
            "req_bytes": sum(r["req_bytes"] for r in rs),
            "encodings": encs,
            "desktop_wire": sum(r["wire_bytes"] for r in rs if r["session"] == "desktop"),
            "phone_wire": sum(r["wire_bytes"] for r in rs if r["session"] == "phone"),
        })
    routes_by_wire = sorted(routes_table, key=lambda x: x["wire_bytes"], reverse=True)
    routes_by_raw = sorted(routes_table, key=lambda x: x["raw_bytes"], reverse=True)

    sse_by_type: dict[str, dict] = {}
    for ev in all_sse:
        b = sse_by_type.setdefault(ev["event"], {"n": 0, "data_bytes": 0, "frame_bytes": 0})
        b["n"] += 1
        b["data_bytes"] += ev["data_bytes"]
        b["frame_bytes"] += ev["frame_bytes"]

    totals = agg(all_reqs)
    totals["tcp_s2c_bytes"] = sum(s["tcp_s2c_bytes"] for s in sessions)
    totals["tcp_c2s_bytes"] = sum(s["tcp_c2s_bytes"] for s in sessions)
    totals["sse_event_count"] = len(all_sse)
    totals["sse_frame_bytes"] = sum(ev["frame_bytes"] for ev in all_sse)

    return {
        "totals": totals,
        "by_session": {
            s["session"]: {**agg(s["reqs"]), "tcp_s2c_bytes": s["tcp_s2c_bytes"],
                           "tcp_c2s_bytes": s["tcp_c2s_bytes"], "ui_ok": s["ui_ok"],
                           "sse_latencies_ms": s["sse_latencies_ms"],
                           "page_errors": s["page_errors"]}
            for s in sessions
        },
        "by_kind": {k: agg(v) for k, v in sorted(by_kind.items(), key=lambda kv: sum(r["wire_bytes"] for r in kv[1]), reverse=True)},
        "by_flow": {k: agg(v) for k, v in sorted(by_flow.items())},
        "top_routes_wire": routes_by_wire[:40],
        "top_routes_raw": routes_by_raw[:40],
        "sse_by_type": dict(sorted(sse_by_type.items(), key=lambda kv: kv[1]["frame_bytes"], reverse=True)),
    }


def _format_scoreboard(summary: dict) -> str:
    t = summary["totals"]
    lines = [
        "=== NBR WIRE-BYTES SCOREBOARD ===",
        f"TOTAL (Desktop+Phone): wire={t['wire_bytes']:,} B ({t['wire_bytes']/1024:.1f} KB) | "
        f"raw={t['raw_bytes']:,} B ({t['raw_bytes']/1024:.1f} KB) | "
        f"tcp_s2c={t['tcp_s2c_bytes']:,} B | upload={t['req_bytes']:,} B | reqs={t['requests']}",
        f"RELAY+API+SSE+HTML:    wire={t['data_wire_bytes']:,} B ({t['data_wire_bytes']/1024:.1f} KB) | "
        f"raw={t['data_raw_bytes']:,} B ({t['data_raw_bytes']/1024:.1f} KB) | reqs={t['data_requests']}",
        "",
        "--- BY SESSION ---",
    ]
    for sname, sv in summary["by_session"].items():
        lines.append(
            f"  {sname:8s} wire={sv['wire_bytes']/1024:7.1f} KB | raw={sv['raw_bytes']/1024:8.1f} KB | "
            f"data_wire={sv['data_wire_bytes']/1024:7.1f} KB | data_raw={sv['data_raw_bytes']/1024:8.1f} KB | "
            f"tcp_s2c={sv['tcp_s2c_bytes']/1024:7.1f} KB | reqs={sv['requests']:3d} | sse_ms={sv['sse_latencies_ms']} | errs={len(sv['page_errors'])}"
        )
    lines.append("\n--- BY KIND ---")
    for k, v in summary["by_kind"].items():
        pct = 100.0 * v["wire_bytes"] / max(1, t["wire_bytes"])
        lines.append(f"  {k:8s} n={v['requests']:4d} | wire={v['wire_bytes']/1024:7.1f} KB ({pct:4.1f}%) | "
                     f"raw={v['raw_bytes']/1024:8.1f} KB | up={v['req_bytes']/1024:5.1f} KB")
    lines.append("\n--- BY FLOW ---")
    for fl, v in summary["by_flow"].items():
        lines.append(f"  {fl:16s} n={v['requests']:3d} | wire={v['wire_bytes']/1024:7.1f} KB | "
                     f"data_wire={v['data_wire_bytes']/1024:7.1f} KB | raw={v['raw_bytes']/1024:8.1f} KB")
    lines.append("\n--- TOP 30 ROUTES BY COMPRESSED WIRE BYTES ---")
    for r in summary["top_routes_wire"][:30]:
        pct = 100.0 * r["wire_bytes"] / max(1, t["wire_bytes"])
        lines.append(
            f"  {r['wire_bytes']/1024:7.1f} KB ({pct:4.1f}%) | raw={r['raw_bytes']/1024:7.1f} KB | "
            f"n={r['n']:3d} | d={r['desktop_wire']/1024:6.1f} p={r['phone_wire']/1024:6.1f} | "
            f"[{','.join(r['encodings'])}] {r['route']}"
        )
    lines.append("\n--- SSE BY EVENT TYPE ---")
    for ev, v in summary["sse_by_type"].items():
        lines.append(f"  {ev:24s} n={v['n']:4d} | frame={v['frame_bytes']/1024:6.1f} KB | data={v['data_bytes']/1024:6.1f} KB")
    return "\n".join(lines)


async def run(ctx) -> None:
    t_run = time.monotonic()
    await agency.seed(ctx.world)
    fix = _load_fixtures()
    cs, by_creator, chats, msgs, users_by_id, profiles, assets, targets = _build_world(ctx, fix)
    exp = int(ctx.world.now.timestamp()) + 6 * 3600
    live_media_urls = (
        _signed_asset(assets, chat_media.SIGNED_HOSTS[0], "/files/live/dm_photo_300x300.jpg", exp, 9_000),
        _signed_asset(assets, chat_media.SIGNED_HOSTS[0], "/files/live/dm_photo_full.jpg", exp, 65_000),
    )
    fake = ctx.of_wire
    edge = await asyncio.to_thread(WanEdge, ctx.stack, 0)
    edge.wan.close()
    proxy = CountingProxy(("127.0.0.1", edge.tls_port), 0.0)
    edge.wan = proxy
    edge.url = f"https://localhost:{proxy.port}"

    clicks: dict[tuple[str, int], float] = {}
    sessions: list[dict] = []
    try:
        async with asyncio.timeout(ctx.param("budget_s", BUDGET_S)), async_playwright() as pw:
            browser = await pw.chromium.launch(args=[*LAUNCH_ARGS, *edge.chrome_args])
            try:
                await _sc._warm_up(ctx, browser, edge, 60_000)
                with fake.lock:
                    since = len(fake.calls)

                await _sc._cold_relay(ctx, assets)
                d_res = await _run_session(ctx, browser, edge, proxy, session="desktop", targets=targets,
                                           by_creator=by_creator, users_by_id=users_by_id, profiles=profiles,
                                           live_media_urls=live_media_urls, fix=fix,
                                           clicks=clicks, inject_base=fan_dm.INJECT_ID_BASE + 100)
                sessions.append(d_res)

                await _sc._cold_relay(ctx, assets)
                p_res = await _run_session(ctx, browser, edge, proxy, session="phone", targets=targets,
                                           by_creator=by_creator, users_by_id=users_by_id, profiles=profiles,
                                           live_media_urls=live_media_urls, fix=fix,
                                           clicks=clicks, inject_base=fan_dm.INJECT_ID_BASE + 200)
                sessions.append(p_res)
            finally:
                await browser.close()
    finally:
        edge.close()

    summary = _summarize(sessions)
    board = _format_scoreboard(summary)
    (ctx.out / "wire_bench.json").write_text(json.dumps(summary, indent=1, default=str))
    (ctx.out / "scoreboard.txt").write_text(board + "\n")

    with fake.lock:
        calls = [dict(c) for c in fake.calls[since:]]
        cursors = {m["id"] for by_fan in fake.messages.values() for ms in by_fan.values() for m in ms}
        sends_c0 = [s for s in fake.sends.get(cs[0]["id"], ()) if "nbr wire send" in str(s.get("text") or "")]
    peek_bad = nonpeek_heads(calls, clicks, cursors)
    all_reqs = [r for s in sessions for r in s["reqs"]]
    bad_5xx = [r for r in all_reqs if (r["status"] or 0) >= 500]
    all_page_errs = [e for s in sessions for e in s["page_errors"]]

    ctx.check("no 5xx responses", not bad_5xx, count=len(bad_5xx), sample=bad_5xx[:5])
    ctx.check("no page errors", not all_page_errs, errors=all_page_errs[:5])
    ctx.check("no non-peek background OF reads", not peek_bad, n=len(peek_bad), sample=peek_bad[:5])
    ctx.check("desktop + phone sent exactly 1 DM each (no double-send)", len(sends_c0) == 2, count=len(sends_c0))
    ctx.check("all UI flows rendered", all(all(s["ui_ok"].values()) for s in sessions),
              desktop=sessions[0]["ui_ok"], phone=sessions[1]["ui_ok"])
    ctx.metric("wire_bench", summary["totals"])
    ctx.note(f"elapsed {round(time.monotonic() - t_run, 1)}s | scoreboard: {ctx.out / 'scoreboard.txt'}\n{board}")
