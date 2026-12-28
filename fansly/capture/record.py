#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import signal
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websockets

import sites
from store import ports_path

HERE = Path(__file__).resolve().parent

SITE = sites.current()
BODY_HOSTS = SITE.body_hosts
API_HOST = SITE.api_host

SKIP_BODY_TYPES = {"Image", "Media", "Font", "Stylesheet", "Manifest"}

MASK = "***"
SECRET_WORD = re.compile(r"cookie|authoriz|authent|token|secret|csrf|xsrf|signature|password|passwd|jwt|apikey|"
                         r"accesskey|sessionid|sessid", re.I)
URL_HEADERS = {"location", "referer", "content-location"}
PROTOCOL_WORD = re.compile(r"[a-z][a-z0-9.-]{0,23}")
HEADER_KEYS = ("headers", "respHeaders", "requestHeaders")
HEADER_TEXT_KEYS = ("headersText", "requestHeadersText")
_BREAK_BEFORE = r"(?:[_.\-]|(?-i:(?<=[a-z0-9])(?=[A-Z0-9])))"
_BREAK_AFTER = r"(?:[_.\-]|(?-i:(?=[A-Z])))"
_OTP_NAME = rf"(?:[\w.\-]{{0,20}}{_BREAK_BEFORE})?(?:t?otp|2fa|mfa)(?:{_BREAK_AFTER}[\w.\-]{{0,20}})?"
_SECRET_NAME = (rf"(?:[\w.\-]{{0,40}}(?:{SECRET_WORD.pattern}|e-?mail)[\w.\-]{{0,40}}|"
                rf"(?:access|api)[_-]key|session[_-](?:id|key)|auth|sid|sig|{_OTP_NAME}"
                + "".join("|" + re.escape(n) for n in SITE.secret_names) + ")")
_FORM_NAME = rf"(?:{_SECRET_NAME}|code)"
_ENC = r"%(?:25)*"
_AT = rf"(?:^|[?&#]|&amp;|(?<!\\)\\+u0026|{_ENC}(?:3F|26|23))"
SECRET_PARAM = re.compile(rf"(?P<k>{_AT}{_FORM_NAME}(?:=|(?P<enc>%(?P<d>(?:25)*)3D)))"
                          rf"(?P<v>(?(enc)(?:(?!%(?P=d)(?:26|23))[^&#;\s\"'<>\\])+|[^&#;\s\"'<>\\]+))", re.I)


def _field(names: str) -> re.Pattern:
    return re.compile(rf"""(?P<k>(?P<q>(?<!\\)(?P<b>\\*)")(?:{names})(?P=q)\s*:\s*(?P=q))"""
                      r"""(?P<v>(?:(?!(?<!\\)(?:(?P=b)\\(?P=b)\\)*(?P=q))(?:\\+"?|.))+)""", re.I | re.S)


SECRET_FIELD = _field(rf"{_SECRET_NAME}|authorization")
ADT = re.compile(r'"adt\\*"\s*:\s*[\\"]*\{.*', re.S)
ADT_FIELD = _field("pk|sk")
SESSION_COOKIE = re.compile(r"""(?P<k>NEXOSESSION(?:=\\*["']?|%(?:25)*3D|\\*"\s*(?::|,\s*\\*"value\\*"\s*:)\s*\\*"))"""
                            r"""(?:(?!%(?:25)*(?:3B|26|20))[^\s"'\\;,&<>])+""", re.I)
SECRET_PART = re.compile(rf"""(?P<k>form-data;[ \t]{{0,8}}name="{_FORM_NAME}"[^\r\n]{{0,200}}(?:\r?\n[^\r\n]{{1,200}}){{0,4}}"""
                         r"""\r?\n\r?\n)(?P<v>.+?)(?=\r?\n--|\Z)""", re.I | re.S)
TOKEN_VALUE = re.compile(r"""(?=[^\s"\\]*\d)[^\s"\\]{16,}""")
TOKEN_FIELD = re.compile(r"""(?<!\\)\\*"(?:(?:access|auth|refresh|session|id|user|ws|socket)[_-]?)?(?:token|jwt)\\*"\s*:\s*\\*\""""
                         rf"""(?P<v>{TOKEN_VALUE.pattern})""", re.I)
FORM_NAME = re.compile(_FORM_NAME, re.I)
SECRET_NAME = re.compile(_SECRET_NAME, re.I)
HTML_TAG = re.compile(r"<(?:meta|input)\b[^<>]{0,1000}>", re.I)
TAG_NAME = re.compile(r"""(?<![\w-])name\s*=\s*\\*["']?(?P<n>[^"'\s<>\\]{1,100})""", re.I)
TAG_VALUE = re.compile(r"""(?P<k>(?<![\w-])(?:content|value)\s*=\s*(?P<q>\\*["']))(?P<v>.*?)(?=(?P=q))""", re.I | re.S)
JS_CSRF = re.compile(r"""(?P<k>[\w$]{0,40}(?:csrf|xsrf)[\w$\-]{0,40}\\*["']?\s*[:=]\s*\\*["'`])(?P<v>[^"'`\\\s<>]{6,})""", re.I)
PER_REQUEST_PARAM = re.compile(r"signature|page|cursor|type|expir|\bsig\b", re.I)
MIN_LEARNED = 8
ESCAPE = re.compile(r"%(?:25)*[0-9A-F]{2}")
NOT_A_SECRET = {"undefined", "anonymous"}
LOG_SEGMENT = re.compile(r"[A-Za-z]{1,32}(?:[-_.][A-Za-z]{1,32}){0,4}|v[0-9]{1,2}")


def secret_header(name: str) -> bool:
    words = [w for w in re.split(r"[-_\s]+", str(name).lower()) if w]
    if "auth" in words or any(SECRET_WORD.search(w) for w in words):
        return True
    return any(a in ("api", "access") and b == "key" or a == "session" and b in ("", "id", "key")
               for a, b in zip(words, [*words[1:], ""]))


def mask_url(url: str) -> str:
    try:
        s = urllib.parse.urlsplit(url)
    except ValueError:
        return MASK
    netloc = (MASK + "@" if "@" in s.netloc else "") + s.netloc.rpartition("@")[2]
    query = "&".join(p.partition("=")[0] + "=" + MASK if "=" in p else MASK if p else p for p in s.query.split("&"))
    return urllib.parse.urlunsplit((s.scheme, netloc, s.path, query if s.query else "", MASK if s.fragment else ""))


def log_url(url) -> str:
    try:
        s = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return "{url}"
    path = "/".join(seg if not seg or LOG_SEGMENT.fullmatch(seg) else "{x}" for seg in s.path.split("/"))
    return f"{s.scheme}://{s.hostname or ''}{path}" + ("?{query}" if s.query else "")


def _mask_pair(pair: str, sink: list | None = None) -> str:
    name, eq, value = pair.partition("=")
    if eq and sink is not None and SECRET_NAME.fullmatch(name.strip()) and TOKEN_VALUE.fullmatch(value.strip()):
        sink.append(value.strip())
    return f"{name}={MASK}" if eq else (MASK if pair.strip() else pair)


def mask_header(name: str, value, sink: list | None = None):
    if not isinstance(value, str):
        return value
    low = str(name).lower()
    if low in URL_HEADERS:
        return mask_url(value)
    if low == "sec-websocket-protocol":
        return ", ".join(p if PROTOCOL_WORD.fullmatch(p) else MASK for p in (x.strip() for x in value.split(",")))
    if not secret_header(low):
        return value
    if low == "cookie":
        return ";".join(_mask_pair(p, sink) for p in value.split(";"))
    if low == "set-cookie":
        return "\n".join(";".join([_mask_pair(first, sink), *rest]) for first, *rest in
                         (line.split(";") for line in value.split("\n")))
    return MASK


def mask_headers(headers, sink: list | None = None):
    if not isinstance(headers, dict):
        return headers
    return {k: mask_header(k, v, sink) for k, v in headers.items()}


def mask_headers_text(text, sink: list | None = None):
    if not isinstance(text, str):
        return text
    out = []
    for i, line in enumerate(text.split("\r\n")):
        if i == 0 and (m := re.fullmatch(r"(\S+ )(\S+)( HTTP/\S+)", line)):
            out.append(m[1] + mask_url(m[2]) + m[3])
            continue
        name, colon, value = line.partition(":")
        masked = mask_header(name.strip(), value.strip(), sink) if colon else value
        out.append(f"{name}: {masked}" if colon and masked != value.strip() else line)
    return "\r\n".join(out)


def mask_row(obj, sink: list | None = None):
    if isinstance(obj, list):
        return [mask_row(v, sink) for v in obj]
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        if k in HEADER_KEYS:
            out[k] = mask_headers(v, sink)
        elif k in HEADER_TEXT_KEYS:
            out[k] = mask_headers_text(v, sink)
        elif k == "extraUnpaired" and isinstance(v, dict):
            out[k] = {**mask_row(v, sink), "request": [mask_headers(h, sink) for h in v.get("request") or []]}
        elif k in ("request", "response", "redirectResponse"):
            out[k] = mask_row(v, sink)
        else:
            out[k] = v
    return out


def url_secrets(url) -> list[str]:
    return [m["v"] for m in SECRET_PARAM.finditer(str(url or ""))
            if not PER_REQUEST_PARAM.search(m["k"])]


def spellings(value: str) -> set[str]:
    plain = value
    for _ in range(5):
        plain = urllib.parse.unquote(plain)
    quoted = urllib.parse.quote(plain, safe="")
    out = {value, plain, plain.replace("/", "\\/"), quoted, urllib.parse.quote(quoted, safe="")}
    return out | {ESCAPE.sub(lambda m: m[0].lower(), s) for s in out}


def adt_values(text) -> list[str]:
    return [re.sub(r"\\+/", "/", m["v"]) for block in ADT.findall(str(text or "")) for m in ADT_FIELD.finditer(block)]


def mask_private(text: str) -> str:
    def blank(m):
        return m["k"] + MASK
    return ADT.sub(lambda m: ADT_FIELD.sub(blank, m[0]), SESSION_COOKIE.sub(blank, text))


def _mask_tag(m) -> str:
    name = TAG_NAME.search(m[0])
    return TAG_VALUE.sub(lambda v: v["k"] + MASK, m[0]) if name and FORM_NAME.fullmatch(name["n"]) else m[0]


def mask_text(text: str, learned=()) -> str:
    text = mask_private(text)
    for pat in (SECRET_PARAM, SECRET_FIELD, SECRET_PART, JS_CSRF):
        text = pat.sub(lambda m: m["k"] + MASK, text)
    text = HTML_TAG.sub(_mask_tag, text)
    for value in learned:
        text = text.replace(value, MASK)
    return text


def _binary(obj: dict):
    key = "body" if obj.get("bodyBase64") else "payload" if obj.get("opcode") == 2 else None
    if key is None or not isinstance(obj.get(key), str):
        return None, ""
    try:
        return key, base64.b64decode(obj[key]).decode("latin-1")
    except ValueError:
        return key, ""


def mask_values(obj, learned=()):
    if isinstance(obj, str):
        return mask_text(obj, learned)
    if isinstance(obj, list):
        return [mask_values(v, learned) for v in obj]
    if not isinstance(obj, dict):
        return obj
    key, raw = _binary(obj)
    return {k: (MASK if mask_text(raw, learned) != raw else v) if k == key else mask_values(v, learned)
            for k, v in obj.items()}


def private_file(path: Path, flags: int = os.O_APPEND, mode: str = "a", **kw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | flags, 0o600)
    os.fchmod(fd, 0o600)
    return os.fdopen(fd, mode, **kw)


class CDP:

    def __init__(self, ws):
        self.ws = ws
        self._id = 0
        self._pending: dict[int, asyncio.Future] = {}

    async def send(self, method: str, params: dict | None = None,
                   session_id: str | None = None, timeout: float = 10.0):
        self._id += 1
        mid = self._id
        msg: dict = {"id": mid, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        fut = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        await self.ws.send(json.dumps(msg))
        try:
            return await asyncio.wait_for(fut, timeout)
        except BaseException:
            self._pending.pop(mid, None)
            raise

    def resolve(self, msg: dict) -> bool:
        mid = msg.get("id")
        if mid is None:
            return False
        fut = self._pending.pop(mid, None)
        if fut and not fut.done():
            if "error" in msg:
                fut.set_exception(RuntimeError(str(msg["error"])[:300]))
            else:
                fut.set_result(msg.get("result", {}))
        return True


def browser_ws_url(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=5) as r:
        return json.load(r)["webSocketDebuggerUrl"]


class Recorder:
    def __init__(self, outdir: Path, verbose: bool, gate_ports: Path):
        self.out = outdir
        self.verbose = verbose
        self.f_ws, self.f_http, self.f_ev, self.f_cred = (
            private_file(outdir / n, buffering=1) for n in ("ws.jsonl", "http.jsonl", "events.jsonl", "credentials.jsonl"))
        self.learned: list[str] = []
        for line in (outdir / "credentials.jsonl").read_text(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            self.learn(*(str(v).rpartition(" ")[2] for v in (*url_secrets(row.get("url")), *row.get("tokens", ()),
                                                             *(row.get("headers") or {}).values())))
        self.reqs: dict[str, dict] = {}
        self.sockets: dict[str, dict] = {}
        self.n_ws = self.n_http = self.n_ev = 0
        self.last_prune = time.time()
        self.gate_ports = gate_ports

    def learn(self, *values: str) -> bool:
        new = {s for v in values for s in spellings(v) if len(s) >= MIN_LEARNED and s.lower() not in NOT_A_SECRET} - set(self.learned)
        self.learned = sorted({*self.learned, *new}, key=len, reverse=True)
        return bool(new)

    def learn_url(self, url) -> None:
        if self.learn(*url_secrets(url)):
            self.f_cred.write(json.dumps({"t": time.time(), "url": url}) + "\n")

    def state(self, key: str) -> dict:
        st = self.reqs.get(key)
        if st is None:
            st = self.reqs[key] = {"hops": [], "flags": [], "req_x": [], "resp_x": [],
                                   "t": time.time(), "done": None}
        return st

    def complete(self, key: str, force: bool = False) -> None:
        st = self.reqs.get(key)
        if st is None or st["done"] is None:
            return
        hops = st["hops"]
        want = [i for i, f in enumerate(st["flags"]) if f is not False]
        if not force and (len(st["req_x"]) < len(want) or len(st["resp_x"]) < len(want)):
            return
        del self.reqs[key]
        unpaired_req = st["req_x"]
        if len(st["req_x"]) == len(want):
            for i, headers in zip(want, st["req_x"]):
                hops[i]["headers"] = with_extra(hops[i].get("headers"), headers)
            unpaired_req = []
        exact = len(st["resp_x"]) == len(want)
        unpaired_resp, at = [], 0
        for x in st["resp_x"]:
            fits = [k for k in range(at, len(want)) if status_fits(x["status"], hops[want[k]].get("status"))]
            if not fits or (not exact and len(fits) > 1):
                unpaired_resp.append(x)
                continue
            j = fits[0]
            hop = hops[want[j]]
            hop["respHeaders"] = with_extra(hop.get("respHeaders"), x["headers"])
            at = j + 1
        if unpaired_req or unpaired_resp:
            hops[-1]["extraUnpaired"] = {"request": unpaired_req, "response": unpaired_resp}
        for hop in hops:
            auth = {k: v for k, v in (hop.get("headers") or {}).items() if str(k).lower() == "authorization"}
            if auth:
                for v in auth.values():
                    self.learn(str(v).rpartition(" ")[2])
                self.f_cred.write(json.dumps({"t": hop.get("t"), "url": hop.get("url"), "headers": auth}) + "\n")
            self.write(self.f_http, hop)
        self.n_http += len(hops)

    def prune(self, now: float | None = None, wait_s: float = 30.0) -> None:
        now = time.time() if now is None else now
        self.last_prune = now
        for key, st in list(self.reqs.items()):
            if st["done"] is not None and now - st["done"] > wait_s:
                self.complete(key, force=True)
            elif not st["hops"] and now - st["t"] > 2 * wait_s:
                del self.reqs[key]

    def write(self, fh, obj) -> None:
        cookies: list[str] = []
        row = mask_row(obj, cookies)
        found = list(dict.fromkeys([*(m["v"] for name in ("postData", "body", "payload")
                                      for m in TOKEN_FIELD.finditer(str(obj.get(name) or ""))), *cookies]))
        if self.learn(*found):
            self.f_cred.write(json.dumps({"t": time.time(), "tokens": found}) + "\n")
        self.learn(*(v for text in (obj.get("postData"), obj.get("body"), obj.get("payload"), _binary(obj)[1])
                     for v in adt_values(text)))
        fh.write(json.dumps(mask_values(row, self.learned), ensure_ascii=False) + "\n")

    def sweep(self) -> None:
        for name in ("ws.jsonl", "http.jsonl", "events.jsonl"):
            tmp = self.out / f".{name}.tmp"
            tmp.unlink(missing_ok=True)
            with (self.out / name).open(newline="\n", errors="surrogateescape") as src, \
                    private_file(tmp, os.O_TRUNC | os.O_EXCL, "w", errors="surrogateescape") as dst:
                for line in src:
                    try:
                        dst.write(json.dumps(mask_values(json.loads(line), self.learned), ensure_ascii=False) + "\n")
                    except (ValueError, RecursionError):
                        dst.write(mask_text(line, self.learned))
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp, self.out / name)
        fd = os.open(self.out, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def close(self) -> None:
        for key, st in list(self.reqs.items()):
            if st["done"] is None and len(st["hops"]) > 1:
                st["hops"].pop()
                st["flags"].pop()
                st["done"] = time.time()
            self.complete(key, force=True)
        for fh in (self.f_ws, self.f_http, self.f_ev, self.f_cred):
            try:
                fh.close()
            except Exception:
                pass
        if self.learned:
            self.sweep()


async def enable_session(cdp: CDP, sid: str, ttype: str, gate_ports: Path) -> None:
    async def try_(method, params=None):
        try:
            await cdp.send(method, params, session_id=sid, timeout=5)
        except Exception:
            pass

    # default ~10MB buffer evicts a busy page's responses before loadingFinished, then getResponseBody 404s
    await try_("Network.enable", {"maxTotalBufferSize": 100_000_000,
                                  "maxResourceBufferSize": 20_000_000})
    if ttype in ("page", "iframe"):
        await try_("Page.enable")
    await try_("Target.setAutoAttach",
               {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})
    if not (ttype == "service_worker" and gate_ports.exists()):
        await try_("Runtime.runIfWaitingForDebugger")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=SITE.default_port, required=SITE.default_port is None)
    ap.add_argument("--name", default=time.strftime("cap-%Y%m%d-%H%M%S"))
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--gate-root", type=Path, default=SITE.root)
    args = ap.parse_args()
    if Path(args.name).is_absolute() or ".." in Path(args.name).parts:
        print(f"REFUSED: --name {args.name!r} must stay inside {HERE / 'out'} (no absolute path, no ..)", file=sys.stderr)
        return 2
    if refusal := sites.port_refusal(SITE, args.port):
        print(f"REFUSED: {refusal}", file=sys.stderr)
        return 2

    outdir = HERE / "out" / args.name
    outdir.mkdir(parents=True, exist_ok=True)
    stop_file = outdir / "STOP"
    stop_file.unlink(missing_ok=True)

    try:
        url = browser_ws_url(args.port)
    except Exception as e:
        print(f"cannot reach Chrome CDP on :{args.port} ({e}) — run start_chrome.sh first",
              file=sys.stderr)
        return 2

    rec = Recorder(outdir, args.verbose, ports_path(args.gate_root, args.port))
    print(f"recording -> {outdir}")
    print(f"stop with: touch {stop_file}")

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, asyncio.current_task().cancel)
    try:
        await record(url, stop_file, rec)
    except asyncio.CancelledError:
        print("terminated — finishing")
    finally:
        rec.close()
    summarize(outdir)
    return 0


async def record(url: str, stop_file: Path, rec: Recorder) -> None:
    async with websockets.connect(url, max_size=200 * 1024 * 1024) as ws:
        cdp = CDP(ws)
        events: asyncio.Queue = asyncio.Queue()
        closed = asyncio.Event()

        async def reader() -> None:
            try:
                while True:
                    msg = json.loads(await ws.recv())
                    if not cdp.resolve(msg):
                        await events.put(msg)
            except Exception:
                closed.set()

        reader_task = asyncio.create_task(reader())
        await cdp.send("Target.setAutoAttach",
                       {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})
        print("attached at browser level — auto-attaching pages + workers")

        last_report = time.time()
        while True:
            if stop_file.exists():
                print("STOP file seen — finishing")
                break
            if closed.is_set() and events.empty():
                print("Chrome closed the debugger socket")
                break
            try:
                msg = await asyncio.wait_for(events.get(), timeout=1.0)
            except asyncio.TimeoutError:
                if time.time() - last_report > 15:
                    print(f"  ... ws-frames={rec.n_ws}  http={rec.n_http}  events={rec.n_ev}")
                    last_report = time.time()
                continue
            try:
                await handle(cdp, rec, msg.get("method", ""), msg.get("params", {}),
                             msg.get("sessionId", ""))
            except Exception as e:
                print(f"  handler error on {msg.get('method')}: {mask_text(repr(e), rec.learned)}"[:200])

        reader_task.cancel()


def status_fits(extra: int | None, hop: int | None) -> bool:
    return extra is None or hop is None or extra == hop or (extra, hop) == (304, 200)


def with_extra(headers: dict | None, extra: dict | None) -> dict | None:
    return {**(headers or {}), **extra} if extra else headers


async def handle(cdp: CDP, rec: Recorder, method: str, params: dict, sid: str) -> None:
    key = f"{sid}:{params.get('requestId', '')}"

    # a native JS dialog blocks the page (Page.navigate hangs like a slow load). beforeunload/alert are safe to accept; an unknown native confirm could commit a destructive action, so dismiss it
    if method == "Page.javascriptDialogOpening":
        dtype = params.get("type", "")
        accept = dtype in ("beforeunload", "alert")
        try:
            await cdp.send("Page.handleJavaScriptDialog", {"accept": accept},
                           session_id=sid or None, timeout=5)
        except Exception:
            pass
        rec.write(rec.f_ev, {"t": time.time(), "ev": method, "type": dtype,
                             "message": params.get("message"), "accepted": accept})
        rec.n_ev += 1
        print(f"  !! js dialog [{dtype}] {'accepted' if accept else 'DISMISSED'}")
        return

    if method == "Target.attachedToTarget":
        ti = params.get("targetInfo", {})
        new_sid = params.get("sessionId")
        rec.learn_url(ti.get("url"))
        rec.write(rec.f_ev, {"t": time.time(), "ev": method,
                             "type": ti.get("type"), "url": ti.get("url")})
        rec.n_ev += 1
        if new_sid:
            await enable_session(cdp, new_sid, ti.get("type", ""), rec.gate_ports)
            if rec.verbose:
                print(f"  +target {ti.get('type')} {log_url(ti.get('url'))[:80]}")
        return

    if method.startswith("Network.webSocket"):
        rec.n_ws += 1
        row = {"t": time.time(), "ev": method, "key": key}
        if method == "Network.webSocketCreated":
            row["url"] = params.get("url")
            rec.learn_url(row["url"])
            rec.sockets[key] = {"url": params.get("url")}
            print(f"  *** WEBSOCKET OPENED: {log_url(params.get('url'))}")
        elif method == "Network.webSocketWillSendHandshakeRequest":
            row["request"] = params.get("request")
        elif method == "Network.webSocketHandshakeResponseReceived":
            row["response"] = params.get("response")
        elif method in ("Network.webSocketFrameSent", "Network.webSocketFrameReceived"):
            resp = params.get("response", {})
            row["dir"] = "out" if method.endswith("Sent") else "in"
            row["opcode"] = resp.get("opcode")
            row["payload"] = resp.get("payloadData")
            row["url"] = (rec.sockets.get(key) or {}).get("url")
        elif method == "Network.webSocketFrameError":
            row["error"] = params.get("errorMessage")
        rec.write(rec.f_ws, row)
        return

    if method == "Network.requestWillBeSent":
        req = params.get("request", {})
        st = rec.state(key)
        if params.get("type") not in SKIP_BODY_TYPES:
            rec.learn_url(req.get("url"))
        if st["hops"] and "redirectResponse" in params:
            hop, prev = params["redirectResponse"] or {}, st["hops"][-1]
            prev["status"] = hop.get("status")
            prev["respHeaders"] = hop.get("headers")
            prev["mimeType"] = hop.get("mimeType")
            st["flags"][-1] = params.get("redirectHasExtraInfo")
        st["hops"].append({"url": req.get("url"), "method": req.get("method"),
                           "headers": req.get("headers"), "postData": req.get("postData"),
                           "type": params.get("type"), "t": time.time()})
        st["flags"].append(None)
        return

    if method in ("Network.requestWillBeSentExtraInfo", "Network.responseReceivedExtraInfo"):
        st = rec.state(key)
        if method.startswith("Network.request"):
            st["req_x"].append(params.get("headers") or {})
        else:
            st["resp_x"].append({"status": params.get("statusCode"),
                                 "headers": params.get("headers") or {}})
        rec.complete(key)
        return

    if method == "Network.responseReceived":
        st = rec.reqs.get(key)
        if st and st["hops"]:
            r = st["hops"][-1]
            resp = params.get("response", {})
            r["status"] = resp.get("status")
            r["respHeaders"] = resp.get("headers")
            r["mimeType"] = resp.get("mimeType")
            r["type"] = params.get("type") or r.get("type")
            st["flags"][-1] = params.get("hasExtraInfo")
        return

    if method in ("Network.loadingFinished", "Network.loadingFailed"):
        st = rec.reqs.get(key)
        if not st or not st["hops"]:
            rec.reqs.pop(key, None)
            return
        r = st["hops"][-1]
        url = r.get("url") or ""
        if method == "Network.loadingFailed":
            r["failed"] = params.get("errorText")
        elif any(h in url for h in BODY_HOSTS) and r.get("type") not in SKIP_BODY_TYPES:
            try:
                res = await cdp.send("Network.getResponseBody",
                                     {"requestId": params.get("requestId")},
                                     session_id=sid or None, timeout=8)
                r["body"] = res.get("body")
                r["bodyBase64"] = res.get("base64Encoded")
            except Exception as e:
                r["bodyError"] = str(e)[:200]
        st["done"] = time.time()
        rec.complete(key)
        if rec.verbose and method == "Network.loadingFinished" and API_HOST in url:
            print(f"  {r.get('status')} {r.get('method')} {log_url(url)[:110]}")
        if st["done"] - rec.last_prune > 5:
            rec.prune(st["done"])


def summarize(outdir: Path) -> None:
    lines = []
    ws_path, http_path = outdir / "ws.jsonl", outdir / "http.jsonl"

    sockets: dict[str, int] = {}
    frames = 0
    for ln in ws_path.read_text().splitlines() if ws_path.exists() else []:
        try:
            o = json.loads(ln)
        except Exception:
            continue
        if o.get("ev") == "Network.webSocketCreated":
            sockets.setdefault(log_url(o.get("url")), 0)
        if "payload" in o:
            frames += 1
            u = log_url(o.get("url"))
            sockets[u] = sockets.get(u, 0) + 1

    endpoints: dict[str, int] = {}
    for ln in http_path.read_text().splitlines() if http_path.exists() else []:
        try:
            o = json.loads(ln)
        except Exception:
            continue
        u = log_url((o.get("url") or "").split("?")[0])
        if API_HOST in u:
            e = f"{o.get('method')} {u.split(API_HOST)[-1]}"
            endpoints[e] = endpoints.get(e, 0) + 1

    lines.append(f"\n=== capture summary: {outdir.name} ===")
    lines.append(f"websockets: {len(sockets)}   frames: {frames}")
    for u, n in sockets.items():
        lines.append(f"   {n:5d}  {u}")
    lines.append(f"\n{SITE.key} API endpoints touched: {len(endpoints)}")
    for e, n in sorted(endpoints.items(), key=lambda kv: -kv[1])[:40]:
        lines.append(f"   {n:5d}  {e}")
    text = "\n".join(lines)
    with private_file(outdir / "summary.txt", os.O_TRUNC, "w") as fh:
        fh.write(text)
    print(text)


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\ninterrupted")
        sys.exit(0)
