#!/usr/bin/env python3
"""Capture gate for a read-only Fansly Mirror capture (ADR-0065).

Every process here runs at nice 10 (each subcommand lowers its own priority to 10
if started higher, and children inherit it).

  gate.py blank    --port P            crash then empty every web tab of that Chrome
  gate.py selftest --port P [--root R] proof on localhost; writes R/selftest.json
  gate.py run      --port P [--root R] [--fan-account-id ID]
  gate.py watch    --port P [--root R] the watchdog; run beside `run`
  gate.py stop     --port P [--root R] blank, then close the session with `stopped`
  gate.py audit    --session ID [--root R]
  gate.py manifest [--root R]           R/manifest.json from audited sessions' saves
  gate.py plan     --check              validate the site's mirror plan against its required list

Port 9222 (an unrelated Chrome) is refused by every subcommand that touches Chrome.
Output names roles and counts, never identity values.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import fcntl
import functools
import json
import os
import re
import secrets
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import websockets

from audit import audit, read_jsonl, swept_files

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "privacy"))
from secret_mask import mask_data, mask_text  # noqa: E402
from policy import SAFE_METHODS, in_thread, own_profile_read, own_thread, proved_fan, read_post, session_refusal, waf_allowed
from store import (gate_alive, is_stale, keep_accounts, known_identities, load_accounts, log_event, ports_path,
                   proved_creator, read_beat, read_json, read_ports, session_dir, write_json)
from blank import SW_PATTERNS, TARGET_END, WORKER_TYPES, _is_web, blank_web_pages, freeze_tracked
from readers import (FENCE_READERS, FRAME_READERS, POLL_READER, RoomsLedger, reader_for, response_patterns, value_shape,
                     write_unread)
from record import CDP, MIN_LEARNED, NOT_A_SECRET, browser_ws_url, spellings
import sites

SITE = sites.current()
DEFAULT_ROOT = SITE.root
API_ORIGIN = SITE.api_origin
REFUSED_PORT = 9222
SELFTEST_SESSION_PREFIX = "selftest-"
BEAT_EVERY = 0.5
STALE_AFTER = 2.0
WATCH_POLL = 0.25
SWEEP_WAIT = 2.0
WATCHDOG_WAIT = 30.0
BLANK_EXIT_WAIT = 90.0
WEB_TYPES = frozenset({"page", "iframe"}) | WORKER_TYPES

OK = '{"success":true}'


def _status_body() -> str:
    now = int(time.time() * 1000)
    return json.dumps({"success": True, "response": {
        "accountId": "0", "statusId": 1, "lastSeenAt": now, "updatedAt": now}},
        separators=(",", ":"))


FANSLY_ON_OPEN = {
    "/api/v1/message/ack": (lambda: OK, "recorded"),
    "/api/v1/status": (_status_body, "recorded"),
    "/api/v1/it/pis": (lambda: OK, "unverified"),
    "/api/v1/notifications/ack": (lambda: OK, "unverified"),
    "/api/v1/mediastory/view": (lambda: OK, "unverified"),
}
ON_OPEN = {
    "fansly": FANSLY_ON_OPEN,
    "fanvue": FANSLY_ON_OPEN,
    "privacy": {
        "/mediavideotoken/generate": (lambda: '{"content":""}', "unverified"),
        "/omnisearch/search": (
            lambda: '{"items":{"searchSessionId":"","results":[],"page":1,"total":0,"cursor":null}}', "unverified"),
        "/profiletracking/profile-tracking-data": (
            lambda: '{"totalAccesses":0,"lastDayTotalAccesses":0}', "unverified"),
    },
    "loyalfans": {
        "/api/v2/features-tips-notifications/should-show": (
            lambda: '{"success":true,"data":{"should_show":false}}', "unverified"),
        "/api/v2/social/recent-media/*": (lambda: '{"success":true,"posts":[]}', "unverified"),
        "/api/v1/notifications": (
            lambda: '{"success":true,"notifications":[],"notifications_count":0,"page_token":null}', "unverified"),
    },
}


WS_STUB = """
  if (g.WebSocket && !g.WebSocket.__gateStub) {
    class GateClosedSocket extends g.EventTarget {
      constructor(url) {
        super();
        this.url = String(url); this.readyState = 3; this.protocol = ''; this.extensions = '';
        this.bufferedAmount = 0; this.binaryType = 'blob';
        this.onopen = null; this.onmessage = null; this.onerror = null; this.onclose = null;
        g.setTimeout(() => {
          const ev = new g.CloseEvent('close', {code: 1006, reason: '', wasClean: false});
          if (typeof this.onclose === 'function') this.onclose(ev);
          this.dispatchEvent(ev);
        }, 0);
      }
      send() {}
      close() {}
    }
    Object.assign(GateClosedSocket, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3, __gateStub: true});
    g.WebSocket = GateClosedSocket;
  }"""

KEEPALIVE_STUB = """
  if (!g.__gateKeepalive) {
    g.__gateKeepalive = true;
    if (g.Navigator && g.Navigator.prototype.sendBeacon) g.Navigator.prototype.sendBeacon = function sendBeacon() { return false };
    if (g.fetchLater) g.fetchLater = function fetchLater() { throw new TypeError('fetchLater is off under the gate') };
    const f = g.fetch;
    if (f) g.fetch = function fetch(input, init) {
      if (init && init.keepalive) init = Object.assign({}, init, {keepalive: false});
      if (g.Request && input instanceof g.Request && input.keepalive) input = new g.Request(input, {keepalive: false});
      return f.call(g, input, init);
    };
  }"""

POPUP_STUB = """
  if (g.open && !g.open.__gateStub) {
    const realOpen = g.open;
    g.open = function open(...a) {
      const w = realOpen.apply(this, a);
      try { if (w) arm(w) } catch (e) {}
      return w;
    };
    g.open.__gateStub = true;
  }"""

STUBS = "(() => { const arm = g => {" + WS_STUB + KEEPALIVE_STUB + POPUP_STUB + "\n}; arm(self); })();"


@dataclass
class Verdict:
    action: str
    reason: str
    halt: bool = False
    body: str | None = None
    provenance: str | None = None
    decision: str = ""
    status: int = 200


SW_FROZEN = Verdict("fail", "service worker frozen", decision="denied")


def _origin(url: str) -> str:
    s = urllib.parse.urlsplit(url)
    return f"{s.scheme}://{s.netloc}".lower()


def on_open_reply(method: str, url: str, api_origin: str):
    if method.upper() != "POST" or _origin(url) != api_origin.rstrip("/").lower():
        return None
    table, path = ON_OPEN.get(SITE.key, {}), urllib.parse.urlsplit(url).path
    hit = table.get(path) or table.get(path.rpartition("/")[0] + "/*")
    if hit is None:
        return None
    make, provenance = hit
    return make(), provenance


def key_shapes_on() -> bool:
    return SITE.key == "privacy"


def blocked_read(url: str) -> bool:
    if not (SITE.blocked_gets and SITE.owns(url)):
        return False
    s = urllib.parse.urlsplit(url)
    path = urllib.parse.unquote(s.path).rstrip("/").lower()
    query = urllib.parse.parse_qs(s.query, keep_blank_values=True)
    return any(path == p and key in query for p, key in SITE.blocked_gets)


def profile_owner(sdir: Path | None, url: str, api_origin: str) -> str | None:
    if sdir is None or not any(url.startswith(f"{api_origin}{p}/") for p in SITE.profile_reads):
        return None
    return proved_creator(sdir)


def decide(method: str, url: str, resource_type: str, halted: bool, api_origin: str,
           own_fan: dict | None = None, own_profile: str | None = None) -> Verdict:
    m = method.upper()
    if halted:
        return Verdict("fail", "halted", decision="denied")
    if m in ("GET", "HEAD") and blocked_read(url):
        return Verdict("fail", "blocked read", halt=True, decision="halted")
    if own_thread(SITE, method, url, api_origin, own_fan):
        return Verdict("continue", "our own fan's thread", decision="own_thread")
    refusal = session_refusal(SITE, url, api_origin) if m in SAFE_METHODS else None
    if refusal and in_thread(SITE, url):
        return Verdict("fail", "a thread that is not our own fan's", halt=True, decision="halted")
    if refusal:
        return Verdict("fail", refusal, decision="refused")
    if m in SAFE_METHODS:
        return Verdict("continue", "read", decision="continued")
    if m == "POST":
        fake = on_open_reply(m, url, api_origin)
        if fake is not None:
            return Verdict("fulfill", "on-open", body=fake[0], provenance=fake[1], decision="faked")
        s = urllib.parse.urlsplit(url)
        host = (s.hostname or "").lower()
        if s.scheme == "https" and ((host, s.path) in SITE.telemetry or any(
                host == h and s.path.startswith(prefix) for h, prefix in SITE.telemetry_prefixes)):
            return Verdict("fulfill", "telemetry", body="", provenance="telemetry", decision="faked",
                           status=204)
        if waf_allowed(m, _origin(url), s.path):
            return Verdict("continue", "waf", decision="waf")
        if (read_post(m, url, SITE.read_posts) and not blocked_read(url)
                and not session_refusal(SITE, url, api_origin)):
            return Verdict("continue", "read post", decision="read_post")
        if own_profile_read(SITE, method, url, api_origin, own_profile):
            return Verdict("continue", "our own creator's profile", decision="own_profile")
    return Verdict("fail", f"write {m}", halt=True, decision="halted")


def _usernames(identities) -> set[str]:
    out = set()
    for i in identities or ():
        name = i.get("username") if isinstance(i, dict) else i
        if name:
            out.add(str(name).casefold())
    return out


def redact_embedded(text: str, identities) -> str:
    for _ in range(4):
        text = urllib.parse.unquote(text)
    text = re.sub(r"\d{8,}", "{id}", text.casefold())
    if names := _names(identities):
        text = re.sub("|".join(map(re.escape, sorted(names, key=len, reverse=True))),
                      lambda m: "{id}" if m[0].isdigit() else "{username}", text)
    return text


def sw_where(url: str, identities) -> dict:
    s = urllib.parse.urlsplit(url)
    return {"host": redact_embedded(s.hostname or "", identities),
            "path": redact_path(redact_embedded(s.path, identities), identities)}


def redact_path(path: str, identities) -> str:
    names = _usernames(identities)
    ids = {str(i.get("accountId") or "").casefold() for i in identities or () if isinstance(i, dict)} - {""}
    segs = []
    for seg in path.split("/"):
        plain = urllib.parse.unquote(seg)
        if plain and (plain.casefold() in names or "/".join(segs) in SITE.profile_reads):
            segs.append("{username}")
        elif plain.casefold() in ids:
            segs.append("{id}")
        elif len(plain) > 1 and plain.startswith("@"):
            segs.append("@{username}")
        elif re.fullmatch(r"\d{9,}|(?=[^/]*[A-Z\d])[\w-]{24,}", plain):
            segs.append("{id}")
        else:
            segs.append(seg)
    return "/".join(segs)


def selftest_binds(selftest, browser_id: str):
    if not selftest:
        return "no self-test on record: run gate.py selftest on this port first"
    if not selftest.get("pass"):
        return "the last self-test did not pass: re-run gate.py selftest"
    if selftest.get("browser_id") != browser_id:
        return "the self-test is from another Chrome launch: re-run gate.py selftest"
    return None


def unblanked_refusal(targets):
    if any(SITE.owns(t.get("url", "")) for t in targets if t.get("type") != "service_worker"):
        return f"a {SITE.name} tab is open in this Chrome: run gate.py blank first"
    return None


def request_line(ts: float, session: str, target_type: str, request: dict,
                 resource_type: str, verdict: Verdict, identities) -> dict:
    s = urllib.parse.urlsplit(request.get("url", ""))
    web = s.scheme in ("http", "https", "ws", "wss")
    line = {
        "ts": round(ts, 3), "session": session, "target_type": target_type,
        "method": str(request.get("method", "")).upper(),
        "host": (s.hostname or "") if web else s.scheme,
        "path": redact_path(s.path, identities) if web else "",
        "query_keys": sorted({_query_key(p, _names(identities)) for p in s.query.split("&") if p}) if web else [],
        "resource_type": resource_type, "decision": verdict.decision, "reason": verdict.reason,
    }
    if verdict.decision == "waf":
        line["origin"] = _origin(request["url"])
    if verdict.provenance:
        line["provenance"] = verdict.provenance
    return line


UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


KEY_WORD = re.compile(r"[A-Za-z]{1,32}(?:[_-][A-Za-z]{1,32}){0,4}")
ROUTE_WORD = re.compile(r"[a-z]{1,24}(?:-[a-z]{1,24}){0,3}|v[0-9]{1,2}")


def str_kind(s: str) -> str:
    if re.fullmatch(r"[0-9]+", s):
        return "digits"
    if UUID_RE.fullmatch(s):
        return "uuid"
    if len(s) >= 8 and re.fullmatch(r"[0-9a-fA-F]+", s):
        return "hex"
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", s):
        return "email"
    if len(s) >= 16 and re.fullmatch(r"[A-Za-z0-9._~+/=-]+", s) and re.search(r"[0-9]", s) \
            and re.search(r"[A-Za-z]", s):
        return "token"
    return "other"


def str_class(s: str) -> str:
    return f"{str_kind(s)}:{len(s)}"


def _names(identities) -> set:
    return {str(i.get(f) or "").casefold() for i in identities or () if isinstance(i, dict)
            for f in ("username", "displayName", "accountId")} - {""}


def _key_name(k: str, names: set) -> str:
    if k.casefold() in names:
        return "{username}"
    return k if KEY_WORD.fullmatch(k) else "{" + str_class(k) + "}"


def shape_path(path: str, names: set) -> str:
    segs = []
    for seg in path.split("/"):
        plain = urllib.parse.unquote(seg)
        if not plain or ROUTE_WORD.fullmatch(plain) and plain.casefold() not in names:
            segs.append(plain)
        elif plain.casefold() in names:
            segs.append("{username}")
        else:
            segs.append("{" + str_class(plain) + "}")
    return "/".join(segs)


def key_shapes(body, identities) -> dict:
    names = _names(identities)
    out: dict[str, str] = {}

    def walk(v, path):
        if isinstance(v, dict):
            if not v:
                out[path] = "{}"
            elif not any(KEY_WORD.fullmatch(str(k)) and str(k).casefold() not in names for k in v):
                k, x = next(iter(v.items()))
                walk(x, f"{path}.{{key:{str_kind(str(k))}}}")
                return
            for k, x in v.items():
                walk(x, f"{path}.{_key_name(str(k), names)}")
        elif isinstance(v, list):
            if v:
                walk(v[0], path + "[]")
            else:
                out[path] = "[]"
        elif isinstance(v, str):
            out[path] = "str:" + str_class(v)
        else:
            out[path] = value_shape(v)

    walk(body, "$")
    return out


def _query_key(part: str, names: set) -> str:
    k = urllib.parse.unquote_plus(part.split("=", 1)[0])
    return _key_name(k, names) if "=" in part else "{" + str_class(k) + "}"


def key_shape_line(ts: float, session: str, url: str, body, identities) -> dict:
    s = urllib.parse.urlsplit(url)
    names = _names(identities)
    return {"ts": round(ts, 3), "session": session, "host": s.hostname or "",
            "path": shape_path(s.path, names),
            "query_keys": sorted({_query_key(part, names) for part in s.query.split("&") if part}),
            "keys": key_shapes(body, identities)}


def _not_json(name: str):
    raise ValueError(name)


def _is_json(headers) -> bool:
    for h in headers or ():
        if str(h.get("name", "")).lower() == "content-type":
            mime = str(h.get("value", "")).split(";")[0].strip().lower()
            return mime == "application/json" or mime.startswith("application/") and mime.endswith("+json")
    return False


def _is_loopback(origin: str) -> bool:
    return (urllib.parse.urlsplit(origin).hostname or "") in ("127.0.0.1", "localhost", "::1")


def browser_id(port: int) -> str:
    return browser_ws_url(port).rstrip("/").rsplit("/", 1)[-1]


def http_targets(port: int) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
        return json.load(r)


def ensure_nice() -> None:
    try:
        if os.getpriority(os.PRIO_PROCESS, 0) < 10:
            os.setpriority(os.PRIO_PROCESS, 0, 10)
    except OSError:
        pass


class Conn:
    def __init__(self, ws, on_event=None):
        self.ws = ws
        self.cdp = CDP(ws)
        self.on_event = on_event
        self.closed = asyncio.Event()
        self.seq = 0
        self.ended: dict[str, dict[str, int]] = {k: {} for k in TARGET_END.values()}
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                kind = TARGET_END.get(msg.get("method", ""))
                if kind:
                    self.seq += 1
                    p = msg.get("params") or {}
                    self.ended[kind][p.get("targetId")] = self.seq
                    if kind == "detached" and p.get("sessionId"):
                        self.ended[kind][p["sessionId"]] = self.seq
                if not self.cdp.resolve(msg) and self.on_event:
                    self.on_event(msg)
        except Exception:
            pass
        finally:
            self.closed.set()

    async def send(self, method, params=None, session_id=None, timeout=10.0):
        return await self.cdp.send(method, params, session_id=session_id, timeout=timeout)


async def connect(port: int, on_event=None) -> Conn:
    ws = await websockets.connect(browser_ws_url(port), max_size=200 * 1024 * 1024,
                                  ping_interval=None)
    conn = Conn(ws, on_event)
    try:
        await conn.send("Target.setDiscoverTargets", {"discover": True}, timeout=5)
    except Exception:
        await ws.close()
        raise
    return conn


async def arm_stub(send, sid, ttype: str) -> None:
    if ttype in ("page", "iframe"):
        await send("Page.enable", {}, sid)
        await send("Page.addScriptToEvaluateOnNewDocument", {"source": STUBS, "runImmediately": True}, sid)
        await send("Emulation.setEmulatedMedia",
                   {"features": [{"name": "prefers-color-scheme", "value": "light"}]}, sid)
    elif ttype in WORKER_TYPES:
        await send("Runtime.evaluate", {"expression": STUBS}, sid, timeout=3)


def _worker_fetch_runs_in_parent_page(ttype: str, err: Exception) -> bool:
    return ttype == "worker" and "-32601" in str(err)


async def auto_attach(send, sid) -> None:
    await send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True,
                                        "flatten": True}, sid, timeout=3)


async def apply_verdict(conn: Conn, sid, rid: str, req: dict, v: Verdict) -> None:
    try:
        if v.action == "continue":
            await conn.send("Fetch.continueRequest", {"requestId": rid}, sid)
        elif v.action == "fulfill":
            headers = [{"name": "Content-Type", "value": "application/json"}]
            origin = next((val for k, val in (req.get("headers") or {}).items() if k.lower() == "origin"), None)
            if origin:
                headers += [{"name": "Access-Control-Allow-Origin", "value": origin},
                            {"name": "Access-Control-Allow-Credentials", "value": "true"}]
            await conn.send("Fetch.fulfillRequest", {
                "requestId": rid, "responseCode": v.status, "responseHeaders": headers,
                "body": base64.b64encode(v.body.encode()).decode()}, sid)
        else:
            await conn.send("Fetch.failRequest", {"requestId": rid, "errorReason": "BlockedByClient"}, sid)
    except Exception:
        pass


def _refuse(msg: str, code: int = 2) -> int:
    print(f"refused: {mask_text(msg)}", file=sys.stderr)
    return code


class Gate:
    def __init__(self, args, root: Path, session: str, bid: str, api_origin: str,
                 accounts: dict | None = None):
        self.args = args
        self.root = root
        self.session = session
        self.sdir = session_dir(root, session)
        self.sdir.mkdir(parents=True, exist_ok=True)
        self.browser_id = bid
        self.api_origin = api_origin.rstrip("/")
        self.fan_id = args.fan_account_id
        self.accounts = accounts or {}
        self.own_fan = proved_fan(self.accounts.get("own_fan"), [])
        self.wrong_account = ""
        if accounts:
            keep_accounts(self.sdir, accounts)
        self.creator_id: str | None = None
        self.rooms = RoomsLedger()
        self.arrivals, self.drained, self.ready, self.claims = 0, 0, {}, {}
        self.poll_starts: dict[str, int] = {}
        self.sessions: dict[str, dict] = {}
        self.by_target: dict[str, str] = {}
        self.by_tid: dict[str, str] = {}
        self.sw_sessions: set[str] = set()
        self.sw_pending: set[str] = set()
        self.sw_gone: set[str] = set()
        self.sw_seen_at = 0.0
        self.halted = self.denying = False
        self.blank_done = asyncio.Event()
        self.armed_at: float | None = None
        self.counts = Counter()
        self.tasks: set = set()
        self.found: dict[str, dict] = {}
        self.secrets: dict[str, set] = {"bearer": set(), "adt": set()}
        self.identities = known_identities(root)
        self.log_f = (self.sdir / "gate.jsonl").open("a", buffering=1)
        self.event("site", site=SITE.key)
        self.shapes_on = key_shapes_on() and any(i.get("username") for i in self.identities)
        if key_shapes_on() and not self.shapes_on:
            self.event("keyshapes_off", reason="no identities")
        self.conn: Conn | None = None
        api = self.api_origin
        self.patterns = SW_PATTERNS + [
            {"urlPattern": f"{api}{pattern}", "requestStage": "Response"} for pattern in response_patterns(SITE.key)]
        if self.shapes_on:
            self.patterns += [{"urlPattern": f"{api}/*", "resourceType": rt, "requestStage": "Response"}
                              for rt in ("XHR", "Fetch")]

    def log(self, obj: dict) -> None:
        self.log_f.write(json.dumps(mask_data(obj), ensure_ascii=False) + "\n")

    def event(self, name: str, **kw) -> None:
        self.log({"ts": round(time.time(), 3), "session": self.session, "event": name, **kw})

    def on_event(self, msg: dict) -> None:
        method = msg.get("method", "")
        handler = {
            "Target.attachedToTarget": self.arm,
            "Target.detachedFromTarget": self.detached,
            "Fetch.requestPaused": self.paused,
            "Network.webSocketCreated": self.ws_created,
            "Network.webSocketHandshakeResponseReceived": self.ws_handshake,
            "Network.webSocketFrameSent": self.ws_frame,
        }.get(method)
        p = msg.get("params") or {}
        if method == "Network.webSocketFrameReceived" and (read := FRAME_READERS.get(SITE.key)):
            self.ready[self.claim(read)] = (read, None, "", -1)
            self.drain()
        if method == "Fetch.requestPaused":
            req, rid = p.get("request") or {}, p.get("requestId")
            reader = self.reader_at(req.get("url", ""), req.get("method", ""))
            if "responseStatusCode" not in p and "responseErrorReason" not in p:
                if reader is POLL_READER and _origin(req.get("url", "")) == self.api_origin.lower():
                    self.poll_starts[rid] = self.rooms.gen
            elif (seq := self.claim(reader)) is not None:
                self.claims[rid] = seq
        if handler:
            t = asyncio.create_task(handler(msg.get("sessionId"), msg.get("params") or {}))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)

    async def arm(self, _parent, p: dict) -> None:
        sid = p["sessionId"]
        info = p["targetInfo"]
        ttype = info.get("type", "")
        send = self.conn.send
        if ttype == "service_worker":
            self.sw_seen_at = time.time()
            self.sw_sessions.add(sid)
            state = await freeze_tracked(self.conn, sid, info, self.sw_pending, self.sw_settled)
            if state not in ("frozen", "gone"):
                await self.halt(f"a service worker could not be frozen ({state})")
            return
        try:
            try:
                await send("Fetch.enable", {"patterns": self.patterns}, sid)
            except RuntimeError as e:
                if not _worker_fetch_runs_in_parent_page(ttype, e):
                    raise
            page_like = ttype in ("page", "iframe")
            await send("Network.enable", {}, sid, timeout=10 if page_like else 3)
            if page_like:
                await send("Network.setBypassServiceWorker", {"bypass": True}, sid)
            await arm_stub(send, sid, ttype)
            await auto_attach(send, sid)
        except Exception as e:
            self.event("arm_failed", target_type=ttype, error=str(e)[:160])
            if not self.halted:
                try:
                    await send("Target.closeTarget", {"targetId": info["targetId"]}, timeout=3)
                except Exception:
                    pass
            await self.halt(f"arming a {ttype} target failed ({type(e).__name__})")
            return
        self.sessions[sid] = {"type": ttype, "target_id": info["targetId"]}
        self.by_tid[info["targetId"]] = sid
        if ttype == "page":
            self.by_target[info["targetId"]] = sid
        self.counts["armed_targets"] += 1
        try:
            await send("Runtime.runIfWaitingForDebugger", {}, sid, timeout=3)
        except Exception:
            pass

    def sw_settled(self, sid: str, info: dict, state: str) -> str:
        if state == "frozen" and sid not in self.sw_sessions:
            state = "gone"
        self.event(f"sw_{state}", **sw_where(info.get("url", ""), self.identities + list(self.found.values())))
        if state == "frozen":
            self.sessions[sid] = {"type": "service_worker", "target_id": info["targetId"], "url": info.get("url", "")}
        elif state == "gone":
            self.sw_gone.add(info["targetId"])
        return state

    async def detached(self, _parent, p: dict) -> None:
        self.sw_sessions.discard(p.get("sessionId", ""))
        s = self.sessions.pop(p.get("sessionId", ""), None)
        if s and s["type"] == "service_worker":
            self.sw_gone.add(s["target_id"])
            self.event("sw_gone", **sw_where(s["url"], self.identities + list(self.found.values())))
        for m in (self.by_target, self.by_tid):
            if s and m.get(s["target_id"]) == p.get("sessionId"):
                m.pop(s["target_id"], None)

    async def paused(self, sid, p: dict) -> None:
        rid = p["requestId"]
        req = p.get("request") or {}
        if "responseStatusCode" in p or "responseErrorReason" in p:
            try:
                await self.read_response(sid, rid, req.get("url", ""), req.get("method", ""),
                                         p.get("responseHeaders"), p.get("responseStatusCode"), req.get("postData"))
            finally:
                try:
                    await self.conn.send("Fetch.continueRequest", {"requestId": rid}, sid)
                except Exception:
                    pass
            return
        if SITE.strict and SITE.owns(req.get("url", "")):
            for name, value in (req.get("headers") or {}).items():
                token = str(value).rpartition(" ")[2]
                if name.lower() == "authorization" and len(token) >= MIN_LEARNED and token.lower() not in NOT_A_SECRET:
                    self.secrets["bearer"].add(token)
        sw = sid in self.sw_sessions
        ttype = "service_worker" if sw else self.sessions.get(sid, {}).get("type", "?")
        own_profile = profile_owner(self.sdir, req.get("url", ""), self.api_origin)
        v = SW_FROZEN if sw else decide(req.get("method", ""), req.get("url", ""), p.get("resourceType", ""),
                                        self.halted or self.denying, self.api_origin, self.own_fan, own_profile)
        if v.halt:
            self.denying = True
        self.counts[v.decision] += 1
        ids = self.identities + list(self.found.values()) + ([{"username": own_profile}] if own_profile else [])
        line = request_line(time.time(), self.session, ttype, req, p.get("resourceType", ""), v, ids)
        self.log({**line, **sw_where(req.get("url", ""), ids), "query_keys": []} if sw else line)
        if v.action != "continue":
            self.poll_starts.pop(rid, None)
        await apply_verdict(self.conn, sid, rid, req, v)
        if v.halt:
            s = urllib.parse.urlsplit(req.get("url", ""))
            path = redact_path(s.path, self.identities + list(self.found.values()))
            await self.halt(f"{v.reason} {s.hostname or s.scheme}{path}")

    @staticmethod
    def reader_at(url: str, method: str):
        return reader_for(SITE.key, urllib.parse.urlsplit(url).path, method.upper())

    def claim(self, reader):
        if reader is None:
            return None
        self.arrivals += 1
        if reader in FENCE_READERS:
            self.rooms.pending += 1
            if self.rooms.polled:
                write_unread(self, self.rooms.obs())
        return self.arrivals

    def drain(self) -> None:
        while self.drained + 1 in self.ready:
            self.drained += 1
            read, b, u, started = self.ready.pop(self.drained)
            if read in FENCE_READERS:
                self.rooms.pending -= 1
            try:
                read(self, b, u, started) if read is POLL_READER else read(self, b, u)
            except Exception as e:
                self.event("reader_failed", error=type(e).__name__)
                if read in FENCE_READERS:
                    self.rooms.dropped += 1
                    write_unread(self, self.rooms.stale())

    async def read_response(self, sid, rid: str, url: str, method: str, headers, status, sent=None) -> None:
        reader = self.reader_at(url, method)
        shapes = (self.shapes_on and method.upper() == "GET" and _origin(url) == self.api_origin.lower()
                  and _is_json(headers))
        if reader is None and not shapes:
            return
        seq = self.claims.pop(rid) if rid in self.claims else self.claim(reader)
        started = self.poll_starts.pop(rid, -1)
        ok = False
        try:
            r = await self.conn.send("Fetch.getResponseBody", {"requestId": rid}, sid)
            raw = r.get("body", "")
            if r.get("base64Encoded"):
                raw = base64.b64decode(raw).decode("utf-8", "replace")
            body, ok = json.loads(raw, parse_constant=_not_json), True
        except Exception:
            body = None
        if not (isinstance(status, int) and 200 <= status < 300):
            body, ok = None, False
        if reader:
            read = functools.partial(reader, sent=sent) if method.upper() == "POST" else reader
            self.ready[seq] = (read, body, url, started)
            self.drain()
            if self.wrong_account:
                await self.halt(self.wrong_account)
        if ok and shapes:
            with (self.sdir / "keyshapes.jsonl").open("a") as f:
                f.write(json.dumps(key_shape_line(time.time(), self.session, url, body,
                                                  self.identities + list(self.found.values()))) + "\n")
            self.counts["key_shapes"] += 1

    def _write_identities(self) -> None:
        write_json(self.sdir / "identities.json", list(self.found.values()))

    async def sweep(self) -> None:
        pending = (await asyncio.wait(self.tasks, timeout=SWEEP_WAIT))[1] if self.tasks else ()
        time.sleep(0.005)
        start = round(time.time(), 3)
        forms = {s for vals in self.secrets.values() for v in vals for s in spellings(v) if len(s) >= MIN_LEARNED}
        files, hits = [], 0
        for f, text in swept_files(self.sdir):
            if n := sum(text.count(s) for s in forms):
                files.append(str(f.relative_to(self.root)))
                hits += n
        self.event("sweep", start=start, pending=len(pending), token_seen=bool(self.secrets["bearer"]), hits=hits, files=files)

    async def ws_created(self, sid, p: dict) -> None:
        self.event("ws_created", host=urllib.parse.urlsplit(p.get("url", "")).hostname or "")
        if self.armed_at is not None:
            await self.halt("socket created after arming")

    async def ws_handshake(self, sid, p: dict) -> None:
        self.event("ws_handshake")
        if self.armed_at is not None:
            await self.halt("socket handshake after arming")

    async def ws_frame(self, sid, p: dict) -> None:
        self.event("ws_frame_sent")
        if self.armed_at is not None:
            await self.halt("socket frame sent after arming")

    async def halt(self, reason: str) -> None:
        if self.halted:
            return
        reason = mask_text(reason)
        self.halted = True
        (self.sdir / "HALT").write_text(reason + "\n")
        self.event("halt", reason=reason)
        print(f"HALT: {reason}", flush=True)
        try:
            n, unconfirmed = await blank_web_pages(self.conn, self.by_tid)
            self.event("blanked", tabs=n)
        except Exception as e:
            unconfirmed = [f"blank failed ({type(e).__name__})"]
        finally:
            self.blank_done.set()
        if unconfirmed:
            self.event("blank_unconfirmed", targets=unconfirmed)
            print(f"HALT: blanked without a confirmed crash: {unconfirmed}", flush=True)

    async def wait_blank(self) -> None:
        if not self.halted:
            return
        try:
            await asyncio.wait_for(self.blank_done.wait(), BLANK_EXIT_WAIT)
        except TimeoutError:
            self.event("blank_unconfirmed", targets=["blank still running at exit"])

    async def beat(self) -> None:
        while True:
            write_json(self.sdir / "heartbeat", {"ts": time.time()})
            await asyncio.sleep(BEAT_EVERY)

    async def wait_armed(self, expect: set, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            armed = {s["target_id"] for s in self.sessions.values()} | self.sw_gone
            if expect <= armed and not self.sw_pending:
                return True
            await asyncio.sleep(0.05)
        return False

    def startup_ready(self, wd_path: Path) -> bool:
        ts, wd = read_beat(wd_path)
        return (not is_stale(ts, time.time(), STALE_AFTER) and ts > self.sw_seen_at and wd.get("ready") is True
                and not self.sw_pending)

    async def publish_armed(self, wd_path: Path) -> None:
        end = time.time() + WATCHDOG_WAIT
        while not self.halted:
            if self.startup_ready(wd_path):
                pages = [t for t in (await self.conn.send("Target.getTargets"))["targetInfos"] if t["type"] == "page"]
                if not self.halted and self.startup_ready(wd_path):
                    cap = next((t for t in pages if _is_web(t.get("url", ""))), pages[0] if pages else None)
                    write_json(ports_path(self.root, self.args.port), {
                        "session": self.session, "armed": True,
                        "capture_target_id": cap["targetId"] if cap else None,
                        "browser_id": self.browser_id, "api_origin": self.api_origin,
                        "gate_pid": os.getpid()})
                    print(f"armed session {self.session}: {self.counts['armed_targets']} targets", flush=True)
                    return
            if time.time() > end:
                self.event("watchdog_stale")
                await self.halt("watchdog heartbeat never ready, or a service worker freeze still pending")
                return
            await asyncio.sleep(0.1)

    async def run(self) -> int:
        port = self.args.port
        self.lock_f = (self.sdir / "gate.lock").open("w")
        fcntl.flock(self.lock_f, fcntl.LOCK_EX)
        write_json(ports_path(self.root, port), {
            "session": self.session, "armed": False, "capture_target_id": None,
            "browser_id": self.browser_id, "api_origin": self.api_origin, "gate_pid": os.getpid()})
        beat = asyncio.create_task(self.beat())
        self.conn = await connect(port, self.on_event)
        send = self.conn.send
        snapshot = (await send("Target.getTargets"))["targetInfos"]
        expect = {t["targetId"] for t in snapshot if t.get("type") in WEB_TYPES}
        await send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True,
                                            "flatten": True})
        if not await self.wait_armed(expect, 10.0):
            await self.halt("not every existing target armed within 10 s")
        if not self.halted:
            self.armed_at = time.time()
            self.event("armed", targets=len(self.sessions))
            reloaded = 0
            for tid, sid in list(self.by_target.items()):
                url = next((t.get("url", "") for t in snapshot if t["targetId"] == tid), "")
                if _is_web(url):
                    try:
                        await send("Page.reload", {}, sid, timeout=5)
                    except Exception as e:
                        await self.halt(f"reloading a page after arming failed ({type(e).__name__})")
                        break
                    reloaded += 1
            self.event("reloaded", count=reloaded)
        wd_path = self.sdir / "watchdog.heartbeat"
        await self.publish_armed(wd_path)
        code = 0
        while True:
            if (self.sdir / "STOP").exists():
                if SITE.strict:
                    await self.sweep()
                self.event("stopped")
                break
            if (self.sdir / "HALT").exists() and not self.halted:
                await self.halt("HALT marker written outside the gate")
            wd_ts, wd = read_beat(wd_path)
            if not self.halted and is_stale(wd_ts, time.time(), STALE_AFTER):
                self.event("watchdog_stale")
                await self.halt("watchdog heartbeat stale")
            if self.halted and wd.get("halt_seen"):
                code = 3
                break
            if self.conn.closed.is_set():
                self.event("chrome_gone")
                code = 4
                break
            await asyncio.sleep(BEAT_EVERY)
        await self.wait_blank()
        beat.cancel()
        c = self.counts
        print(f"session {self.session} ended: continued {c['continued']} faked {c['faked']} "
              f"waf {c['waf']} denied {c['denied'] + c['halted']} "
              f"groups observations {c['groups_observations']} identities {len(self.found)}", flush=True)
        self.log_f.close()
        return code


def cmd_run(args, root: Path) -> int:
    api = args.api_origin or API_ORIGIN
    selftest_mode = api.rstrip("/") != API_ORIGIN
    if selftest_mode and not _is_loopback(api):
        return _refuse("--api-origin is only for the self-test's loopback server")
    accounts = None
    if SITE.strict and not selftest_mode:
        if args.fan_account_id:
            return _refuse("--fan-account-id would show a uid in the process list; put it in the --accounts file")
        if not args.accounts:
            return _refuse(f"{SITE.name} needs --accounts <file>: which account must be signed in")
        accounts, r = load_accounts(args.accounts)
        if r:
            return _refuse(r)
    elif args.accounts:
        return _refuse("--accounts is only for a live session on a strict site")
    st = None if selftest_mode else read_json(root / "selftest.json")
    try:
        bid, unreachable = browser_id(args.port), None
    except Exception as e:
        bid, unreachable = None, f"cannot reach Chrome CDP on :{args.port} ({type(e).__name__})"
    if not selftest_mode and (r := selftest_binds(st, bid)):
        return _refuse(r if bid else f"{r}; {unreachable}")
    if bid is None:
        return _refuse(unreachable)
    if r := unblanked_refusal(http_targets(args.port)):
        return _refuse(r)
    existing = read_ports(root, args.port)
    if existing is not None:
        return _refuse(f"ports/{args.port}.json exists (session {existing.get('session')}): "
                       "run gate.py stop first")
    prefix = SELFTEST_SESSION_PREFIX if selftest_mode else ""
    session = f"{prefix}{time.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(2)}"
    return asyncio.run(Gate(args, root, session, bid, api, accounts).run())


async def _blank(port: int) -> tuple[int, list]:
    conn = await connect(port)
    try:
        return await blank_web_pages(conn, {}, close_others=True)
    finally:
        await conn.ws.close()


async def do_stop(port: int, root: Path) -> tuple[str | None, int, list]:
    ports = read_ports(root, port)
    n, unconfirmed = await _blank(port)
    if ports is None:
        return None, n, unconfirmed
    sdir = session_dir(root, ports["session"])
    if unconfirmed:
        log_event(sdir, ports["session"], "blank_unconfirmed", targets=unconfirmed, by="stop")
        return ports["session"], n, unconfirmed
    (sdir / "STOP").write_text("stop\n")
    end = time.time() + (5.0 if gate_alive(sdir) else 0.0)
    while True:
        if any(ln.get("event") == "stopped" for ln in read_jsonl(sdir / "gate.jsonl")[-5:]):
            break
        if time.time() >= end:
            log_event(sdir, ports["session"], "stopped", reason="gate not running")
            break
        await asyncio.sleep(0.1)
    ports_path(root, port).unlink(missing_ok=True)
    return ports["session"], n, unconfirmed


def cmd_audit(args, root: Path) -> int:
    sdir = session_dir(root, args.session)
    if not sdir.is_dir():
        return _refuse(f"no session {args.session} under the root", 1)
    res = audit(sdir, time.time(), SITE)
    write_json(sdir / "audit.json", {"session": args.session, "site": SITE.key, "ts": time.time(),
                                     **res.as_dict()})
    print(f"audit {args.session}: {'PASS' if res.passed else 'FAIL'} "
          + " ".join(f"{k}={v}" for k, v in sorted(res.counts.items())))
    for f in res.failures:
        print(f"  fail: {f}")
    for w in res.warnings:
        print(f"  warn: {w}")
    return 0 if res.passed else 1


def _unconfirmed_refusal(unconfirmed: list) -> int:
    if not unconfirmed:
        return 0
    print(f"REFUSED: {len(unconfirmed)} target(s) without confirmed quiescence: {unconfirmed}",
          file=sys.stderr)
    return 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "watch", "selftest", "blank", "stop"):
        p = sub.add_parser(name)
        p.add_argument("--port", type=int, required=True)
        p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
        if name == "run":
            p.add_argument("--fan-account-id")
            p.add_argument("--accounts", type=Path, help="strict sites: a 0600 JSON file outside git, "
                           '{"expect": {"role", "uid"}, "own_fan": {"uid", "slug"}}; own_fan is optional')
            p.add_argument("--api-origin", help=argparse.SUPPRESS)
    p = sub.add_parser("audit")
    p.add_argument("--session", required=True)
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    for name in ("manifest", "plan"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
        p.add_argument("--plan", type=Path, help="default: the site's plan beside gate.py")
        if name == "plan":
            p.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args(argv)
    ensure_nice()
    root = args.root.expanduser()
    if getattr(args, "port", None) == REFUSED_PORT:
        return _refuse(f"port {REFUSED_PORT} is the unrelated Chrome; never touched")
    if hasattr(args, "port") and (refusal := sites.port_refusal(SITE, args.port)):
        return _refuse(refusal)
    if args.cmd == "run":
        return cmd_run(args, root)
    if args.cmd == "audit":
        return cmd_audit(args, root)
    if args.cmd in ("manifest", "plan"):
        import mirror
        return mirror.cmd_manifest(args, root) if args.cmd == "manifest" else mirror.cmd_plan(args)
    if args.cmd == "watch":
        from watch import watch
        return asyncio.run(watch(args.port, root))
    if args.cmd == "blank":
        n, unconfirmed = asyncio.run(_blank(args.port))
        print(f"blanked {n} web tab(s)")
        return _unconfirmed_refusal(unconfirmed) or 0
    if args.cmd == "stop":
        session, n, unconfirmed = asyncio.run(do_stop(args.port, root))
        if unconfirmed:
            print("stop refused; interception retained if armed", file=sys.stderr)
            return _unconfirmed_refusal(unconfirmed)
        if session is None:
            print(f"no gate session on :{args.port}; blanked {n} web tab(s)")
            return 1
        print(f"stopped session {session}; blanked {n} web tab(s)")
        return 0
    if args.cmd == "selftest":
        from selftest import selftest
        return asyncio.run(selftest(args.port, root))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
