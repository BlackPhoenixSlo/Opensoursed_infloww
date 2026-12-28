from __future__ import annotations

import asyncio
import base64
import contextlib
import inspect
import io
import json
import os
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "capture"))
os.environ.pop("CAPTURE_SITE", None)

import record  # noqa: E402

SID = "S1"
RID = "R1"
COOKIE = "sess=synthetic-cookie-value"
SET_COOKIE = "sess=synthetic-cookie-value; Path=/; HttpOnly"
COOKIE_MASKED = "sess=***"
SET_COOKIE_MASKED = "sess=***; Path=/; HttpOnly"
LOGIN = "https://auth.example.test/login"
HOME = "https://www.example.test/home"
TMP = tempfile.TemporaryDirectory()
NO_GATE = Path(TMP.name) / "no-gate.json"


class FakeCDP:
    def __init__(self, body=None):
        self.calls: list[tuple[str, dict]] = []
        self.body = body

    async def send(self, method, params=None, session_id=None, timeout=10.0):
        self.calls.append((method, params or {}))
        return {"body": self.body, "base64Encoded": False}


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def run(events, cdp=None):
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    cdp = cdp or FakeCDP()

    async def go():
        for method, params in events:
            await record.handle(cdp, rec, method, params, SID)

    asyncio.run(go())
    rec.close()
    rows = [json.loads(ln) for ln in (out / "http.jsonl").read_text().splitlines()]
    return rows, rec, cdp


def rws(url, method="GET", headers=None, post=None, redirect=None, redirect_extra=None):
    p = {"requestId": RID, "type": "Document",
         "request": {"url": url, "method": method, "headers": headers or {}, "postData": post}}
    if redirect is not None:
        p["redirectResponse"] = redirect
    if redirect_extra is not None:
        p["redirectHasExtraInfo"] = redirect_extra
    return ("Network.requestWillBeSent", p)


def req_extra(headers, rid=RID):
    return ("Network.requestWillBeSentExtraInfo", {"requestId": rid, "headers": headers})


def resp_extra(status, headers, rid=RID):
    return ("Network.responseReceivedExtraInfo",
            {"requestId": rid, "statusCode": status, "headers": headers})


def resp(status, headers=None, mime="text/html", has_extra=None):
    p = {"requestId": RID, "type": "Document",
         "response": {"status": status, "headers": headers or {}, "mimeType": mime}}
    if has_extra is not None:
        p["hasExtraInfo"] = has_extra
    return ("Network.responseReceived", p)


FINISHED = ("Network.loadingFinished", {"requestId": RID})
REDIRECT = {"status": 302, "headers": {"location": HOME}, "mimeType": ""}
POST_HOP = rws(LOGIN, "POST", {"content-type": "x"}, "u=x")
GET_HOP = rws(HOME, redirect=REDIRECT, redirect_extra=True)
POST_REQ_X = req_extra({"content-type": "x"})
POST_RESP_X = resp_extra(302, {"set-cookie": SET_COOKIE, "location": HOME})
GET_REQ_X = req_extra({"cookie": COOKIE})
GET_RESP_X = resp_extra(200, {"content-type": "text/html", "x-final": "1"})
GET_RESP = resp(200, {"content-type": "text/html"}, has_extra=True)


def assert_redirect_rows(rows, label, fails, post_extra=True):
    check(len(rows) == 2, f"{label}: two rows, got {len(rows)}", fails)
    if len(rows) != 2:
        return
    post, get = rows
    check(post["method"] == "POST" and post["url"] == LOGIN, f"{label}: first row is the POST", fails)
    check(post["status"] == 302, f"{label}: POST row keeps its 302", fails)
    check(post["postData"] == "u=x", f"{label}: POST row keeps its body", fails)
    check((post["respHeaders"] or {}).get("location") == HOME, f"{label}: POST row keeps location", fails)
    want_sc = SET_COOKIE_MASKED if post_extra else None
    check((post["respHeaders"] or {}).get("set-cookie") == want_sc,
          f"{label}: POST row set-cookie {want_sc!r}", fails)
    check("cookie" not in (post["headers"] or {}), f"{label}: no cookie on the POST row", fails)
    check(get["method"] == "GET" and get["url"] == HOME, f"{label}: second row is the GET", fails)
    check(get["status"] == 200, f"{label}: GET row has its 200", fails)
    check((get["headers"] or {}).get("cookie") == COOKIE_MASKED,
          f"{label}: cookie from extra info on the GET row", fails)
    check((get["respHeaders"] or {}).get("x-final") == "1",
          f"{label}: GET row keeps its own response extra info", fails)
    check("set-cookie" not in (get["respHeaders"] or {}), f"{label}: no 302 set-cookie on the GET row", fails)
    check(not any("extraUnpaired" in r for r in rows), f"{label}: nothing unpaired", fails)


def redirect_extra_after(fails):
    rows, rec, _ = run([POST_HOP, POST_REQ_X, POST_RESP_X, GET_HOP, GET_REQ_X, GET_RESP_X,
                        GET_RESP, FINISHED])
    assert_redirect_rows(rows, "extra after", fails)
    check(rec.n_http == 2, f"extra after: n_http 2, got {rec.n_http}", fails)


def redirect_extra_before(fails):
    rows, _, _ = run([POST_REQ_X, POST_HOP, POST_RESP_X, GET_REQ_X, GET_HOP, GET_RESP,
                      GET_RESP_X, FINISHED])
    assert_redirect_rows(rows, "extra before", fails)


def redirect_extra_late(fails):
    rows, _, _ = run([POST_HOP, POST_REQ_X, GET_HOP, POST_RESP_X, GET_REQ_X, GET_RESP,
                      GET_RESP_X, FINISHED])
    assert_redirect_rows(rows, "302 extra after next hop", fails)


def redirect_extra_after_finished(fails):
    rows, _, _ = run([POST_HOP, POST_REQ_X, POST_RESP_X, GET_HOP, GET_REQ_X, GET_RESP,
                      FINISHED, GET_RESP_X])
    assert_redirect_rows(rows, "extra after loadingFinished", fails)


def redirect_without_extra(fails):
    rows, _, _ = run([POST_HOP, GET_REQ_X, rws(HOME, redirect=REDIRECT, redirect_extra=False),
                      GET_RESP, GET_RESP_X, FINISHED])
    assert_redirect_rows(rows, "redirectHasExtraInfo false", fails, post_extra=False)


def redirect_hop_extra_missing(fails):
    rows, _, _ = run([POST_HOP, GET_HOP, GET_REQ_X, GET_RESP, GET_RESP_X, FINISHED])
    post, get = rows if len(rows) == 2 else ({}, {})
    check((get.get("respHeaders") or {}).get("x-final") == "1",
          f"missing 302 extra: 200 extra still lands on the GET {rows}", fails)
    check("set-cookie" not in (post.get("respHeaders") or {}), "missing 302 extra: no set-cookie invented", fails)
    check("cookie" not in (post.get("headers") or {}), "missing 302 extra: GET cookie not on the POST", fails)
    check(get.get("headers") == {}, f"missing 302 extra: no stray GET request headers {get.get('headers')}", fails)
    check((get.get("extraUnpaired") or {}).get("request") == [{"cookie": COOKIE_MASKED}],
          "missing 302 extra: ambiguous cookie kept as unpaired", fails)


def ambiguous_302_extra(fails):
    mid = "https://www.example.test/mid"
    rows, _, _ = run([POST_HOP, rws(mid, redirect={"status": 302, "headers": {"location": mid}}, redirect_extra=True),
                      GET_HOP, GET_RESP, POST_RESP_X, GET_RESP_X, FINISHED])
    check(len(rows) == 3, f"302 chain: three rows, got {len(rows)}", fails)
    if len(rows) == 3:
        check(not any("set-cookie" in (r["respHeaders"] or {}) for r in rows),
              "302 chain: lone 302 extra not guessed onto a hop", fails)
        check((rows[2].get("extraUnpaired") or {}).get("response", [{}])[0].get("status") == 302,
              "302 chain: lone 302 extra kept as unpaired", fails)
        check((rows[2]["respHeaders"] or {}).get("x-final") == "1", "302 chain: 200 extra on the GET", fails)


def revalidated_304(fails):
    rows, _, _ = run([rws(HOME), resp(200, {"content-type": "text/html"}, has_extra=True),
                      req_extra({"if-none-match": "x"}), resp_extra(304, {"x-cache": "revalidated"}),
                      FINISHED])
    r = rows[0] if rows else {}
    check((r.get("respHeaders") or {}).get("x-cache") == "revalidated",
          f"304 extra merged into the 200 row {r}", fails)
    check("extraUnpaired" not in r, "304 extra not unpaired", fails)


def stop_keeps_finished_hops(fails):
    rows, _, _ = run([POST_HOP, POST_REQ_X, POST_RESP_X, GET_HOP, GET_REQ_X])
    check(len(rows) == 1, f"stop mid-redirect: POST row written, got {len(rows)}", fails)
    if rows:
        check(rows[0]["status"] == 302 and (rows[0]["respHeaders"] or {}).get("set-cookie") == SET_COOKIE_MASKED,
              f"stop mid-redirect: POST row complete {rows[0]}", fails)
        check("cookie" not in (rows[0]["headers"] or {}), "stop mid-redirect: in-flight cookie not on POST", fails)


def redirect_body_only_for_last_hop(fails):
    _, _, cdp = run([
        rws(f"https://{record.API_HOST}/api/login", "POST", post="u=x"),
        rws(f"https://{record.API_HOST}/api/home", redirect=REDIRECT, redirect_extra=False),
        resp(200, mime="application/json", has_extra=False),
        FINISHED,
    ], FakeCDP(body="{}"))
    bodies = [c for c in cdp.calls if c[0] == "Network.getResponseBody"]
    check(len(bodies) == 1, f"one body fetch for the final hop, got {len(bodies)}", fails)


def orphan_extra_pruned(fails):
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)

    async def go():
        await record.handle(FakeCDP(), rec, *req_extra({"origin": "x"}, rid="PREFLIGHT"), SID)
        await record.handle(FakeCDP(), rec, *resp_extra(204, {}, rid="PREFLIGHT"), SID)

    asyncio.run(go())
    rec.prune(now=record.time.time() + 3600)
    check(not rec.reqs, "orphan extra info dropped by prune", fails)
    rec.close()
    check((out / "http.jsonl").read_text() == "", "orphan extra info writes no row", fails)


def plain_request_unchanged(fails):
    url = f"https://{record.API_HOST}/api/v1/account/me"
    rows, rec, cdp = run([
        rws(url, "GET", {"accept": "application/json"}),
        resp(200, {"content-type": "application/json"}, "application/json", has_extra=False),
        FINISHED,
    ], FakeCDP(body='{"ok":1}'))
    check(len(rows) == 1, f"plain: one row, got {len(rows)}", fails)
    if rows:
        r = rows[0]
        want = {"url": url, "method": "GET", "headers": {"accept": "application/json"},
                "postData": None, "type": "Document", "status": 200,
                "respHeaders": {"content-type": "application/json"},
                "mimeType": "application/json", "body": '{"ok":1}', "bodyBase64": False}
        check({k: r.get(k) for k in want} == want, f"plain: row fields {r}", fails)
        check(set(r) == set(want) | {"t"}, f"plain: no extra keys {sorted(set(r) - set(want))}", fails)
    check(rec.n_http == 1, "plain: n_http 1", fails)
    check(not rec.reqs, "plain: request popped", fails)


def failed_request_unchanged(fails):
    rows, _, _ = run([rws(HOME), ("Network.loadingFailed", {"requestId": RID, "errorText": "net::ERR_X"})])
    check(len(rows) == 1 and rows[0].get("failed") == "net::ERR_X", f"failed: row {rows}", fails)


class ClaimingCDP(FakeCDP):
    def __init__(self, claim_on, ports):
        super().__init__()
        self.claim_on, self.ports = claim_on, ports

    async def send(self, method, params=None, session_id=None, timeout=10.0):
        if method == self.claim_on:
            self.ports.parent.mkdir(parents=True, exist_ok=True)
            self.ports.write_text("{}")
        return await super().send(method, params, session_id, timeout)


def service_worker_not_resumed(fails):
    for ttype, claim_on, resumed in (("service_worker", None, True), ("service_worker", "now", False),
                                     ("service_worker", "Network.enable", False),
                                     ("service_worker", "Target.setAutoAttach", False),
                                     ("page", "now", True), ("worker", "now", True)):
        ports = Path(tempfile.mkdtemp(dir=TMP.name)) / "ports" / "9.json"
        cdp = ClaimingCDP(claim_on, ports)
        if claim_on == "now":
            ports.parent.mkdir(parents=True)
            ports.write_text("{}")
        asyncio.run(record.enable_session(cdp, SID, ttype, ports))
        got = any(m == "Runtime.runIfWaitingForDebugger" for m, _ in cdp.calls)
        check(got is resumed, f"record resumes a {ttype} (gate claims port at {claim_on}): {resumed} "
                              f"(a live gate keeps SWs frozen): {cdp.calls}", fails)
    ports = Path(tempfile.mkdtemp(dir=TMP.name)) / "9.json"
    ports.write_text("{}")
    rec = record.Recorder(Path(tempfile.mkdtemp(dir=TMP.name)), verbose=False, gate_ports=ports)
    cdp = FakeCDP()
    attach = {"sessionId": "S2", "targetInfo": {"type": "service_worker", "url": "https://x/sw.js"}}
    asyncio.run(record.handle(cdp, rec, "Target.attachedToTarget", attach, ""))
    rec.close()
    check(not any(m == "Runtime.runIfWaitingForDebugger" for m, _ in cdp.calls),
          f"record.handle passes the recorder's gate ports path: {cdp.calls}", fails)
    for fn in (record.Recorder, record.enable_session):
        p = inspect.signature(fn).parameters.get("gate_ports")
        check(p is not None and p.default is inspect.Parameter.empty,
              f"{fn.__name__} requires gate_ports (no fail-open default)", fails)


SECRETS = ("cookie-secret-0001", "cookie-secret-0002", "setcookie-secret-01", "setcookie-secret-02",
           "bearer-secret-0001", "auth-token-secret-01", "csrf-secret-000001", "ws-cookie-secret-01",
           "ws-setcookie-secret1", "unpaired-secret-001")


def header_mask_table(fails):
    s = SECRETS
    plain = {"content-type": "application/json", ":authority": "app.example.test", "accept": "*/*",
             "user-agent": "UA", "location": HOME, "access-control-allow-headers": "authorization, x-csrf-token",
             "x-session-duration": "3600", "sec-websocket-protocol": "graphql-transport-ws",
             "access-control-allow-credentials": "true"}
    rows = [
        ("Cookie", f"a={s[0]}; b={s[1]}", "a=***; b=***"),
        ("set-cookie", f"sid={s[2]}; Path=/; HttpOnly\nrt={s[3]}; Max-Age=60", "sid=***; Path=/; HttpOnly\nrt=***; Max-Age=60"),
        ("Authorization", f"Bearer {s[4]}", "***"),
        ("proxy-authorization", "Basic x", "***"),
        ("X-Auth-Token", s[5], "***"),
        ("x-csrf-token", s[6], "***"),
        ("x-session-id", "abc", "***"),
        ("x-api-key", "k", "***"),
        ("X-API_Key", "k", "***"),
        ("X-Access-Key", "k", "***"),
        ("Sec-WebSocket-Protocol", "graphql-transport-ws, eyJhbGciOiJIUzI1NiJ9.e30.sig", "graphql-transport-ws, ***"),
        ("Location", "https://u:pw@cdn.example.test/a.png?sig=SIGVALUE&exp=1#f", "https://***@cdn.example.test/a.png?sig=***&exp=***#***"),
        ("Referer", "https://app.example.test/home?token", "https://app.example.test/home?***"),
    ]
    for name, value, want in rows:
        got = record.mask_header(name, value)
        check(got == want, f"mask_header {name}: {got!r} != {want!r}", fails)
    for name, value in plain.items():
        check(record.mask_header(name, value) == value, f"mask_header leaves {name} untouched", fails)
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    rec.write(rec.f_http, {"url": HOME, "headers": {"Cookie": f"a={s[0]}", **plain},
                           "respHeaders": {"set-cookie": f"sid={s[2]}; Path=/", **plain},
                           "extraUnpaired": {"request": [{"cookie": f"u={s[9]}"}],
                                             "response": [{"status": 302, "headers": {"set-cookie": f"u={s[9]}"}}]}})
    rec.write(rec.f_ws, {"ev": "Network.webSocketWillSendHandshakeRequest",
                         "request": {"headers": {"Cookie": f"w={s[7]}", "Origin": "https://x"}}})
    rec.write(rec.f_ws, {"ev": "Network.webSocketHandshakeResponseReceived",
                         "response": {"status": 101, "headers": {"Set-Cookie": f"w={s[8]}"},
                                      "headersText": f"HTTP/1.1 101 OK\r\nSet-Cookie: w={s[8]}\r\nUpgrade: websocket\r\n",
                                      "requestHeaders": {"Authorization": f"Bearer {s[4]}"},
                                      "requestHeadersText": f"GET /ws?token={s[5]} HTTP/1.1\r\nCookie: w={s[7]}\r\n"}})
    rec.close()
    http = json.loads((out / "http.jsonl").read_text())
    ws = [json.loads(x) for x in (out / "ws.jsonl").read_text().splitlines()]
    raw = (out / "http.jsonl").read_text() + (out / "ws.jsonl").read_text()
    check(not [x for x in s if x in raw], f"no cookie or token value reaches a written line: "
                                         f"{[x for x in s if x in raw]}", fails)
    check(http["headers"] == {"Cookie": "a=***", **plain} and http["respHeaders"] == {"set-cookie": "sid=***; Path=/", **plain}
          and http["url"] == HOME, f"http row: secret headers masked, others untouched: {http}", fails)
    check(http["extraUnpaired"] == {"request": [{"cookie": "u=***"}],
                                    "response": [{"status": 302, "headers": {"set-cookie": "u=***"}}]},
          f"unpaired extra info masked: {http['extraUnpaired']}", fails)
    check(ws[0]["request"]["headers"] == {"Cookie": "w=***", "Origin": "https://x"}
          and ws[1]["response"]["headersText"] == "HTTP/1.1 101 OK\r\nSet-Cookie: w=***\r\nUpgrade: websocket\r\n"
          and ws[1]["response"]["requestHeaders"] == {"Authorization": "***"}
          and ws[1]["response"]["requestHeadersText"] == "GET /ws?token=*** HTTP/1.1\r\nCookie: w=***\r\n",
          f"websocket handshake headers and header text masked: {ws}", fails)
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    rec.write(rec.f_http, {"url": HOME, "headers": {"Cookie": "session_id=sess-cookie-0001; locale=locale-en-0002"},
                           "respHeaders": {"set-cookie": "auth_token=auth-cookie-0003; Path=/\n_ga=ga-plain-0004"}})
    rec.write(rec.f_http, {"url": HOME, "headers": {"Cookie": "cookie_consent=accepted"},
                           "requestHeadersText": "GET / HTTP/1.1\r\nCookie: auth=text-cookie-0005\r\n"})
    rec.write(rec.f_ws, {"ev": "frame", "payloadData": json.dumps(
        {"s": "sess-cookie-0001", "a": "auth-cookie-0003", "l": "locale-en-0002", "g": "ga-plain-0004",
         "c": "accepted", "t": "text-cookie-0005"})})
    rec.close()
    frame = json.loads(json.loads((out / "ws.jsonl").read_text())["payloadData"])
    check(frame == {"s": "***", "a": "***", "l": "locale-en-0002", "g": "ga-plain-0004", "c": "accepted", "t": "***"},
          f"a secret-named token-like cookie value (headers or header text) echoed in a frame is masked, "
          f"plain words and other cookie values kept: {frame}", fails)


def stdout_table(fails):
    secret, handle = "ws-query-secret-0001", "testcreator"
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=True, gate_ports=NO_GATE)
    cdp = FakeCDP()
    api = f"https://{record.API_HOST}/api/v1/@{handle}/x?token={secret}"
    events = [
        ("Network.webSocketCreated", {"requestId": "W1", "url": f"wss://ws.example.test/@{handle}/live?token={secret}"}),
        ("Page.javascriptDialogOpening", {"type": "alert", "message": f"hi {handle} {secret}"}),
        ("Target.attachedToTarget", {"targetInfo": {"type": "page", "url": f"https://u:{secret}@x.test/@{handle}?t={secret}"}}),
        ("Network.requestWillBeSent", {"requestId": RID, "type": "XHR",
                                       "request": {"url": api, "method": "GET", "headers": {}}}),
        ("Network.responseReceived", {"requestId": RID, "type": "XHR",
                                      "response": {"status": 200, "headers": {}, "mimeType": "application/json"}}),
        ("Network.loadingFinished", {"requestId": RID}),
    ]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        async def go():
            for method, params in events:
                await record.handle(cdp, rec, method, params, SID)
        asyncio.run(go())
        rec.close()
        record.summarize(out)
    text = buf.getvalue() + (out / "summary.txt").read_text()
    check(secret not in text and handle not in text and "WEBSOCKET OPENED" in text and "js dialog [alert]" in text,
          f"recorder stdout and summary.txt carry no query value, userinfo, handle or dialog text: {text!r}", fails)
    check("ws.example.test" in text and "api/v1" in text, f"stdout still names hosts and paths: {text!r}", fails)


TOK = {n: f"opq/{n}+Z9q8W7=" for n in ("sock", "auto", "tab", "hop", "bearer")}
SHORT = "k7"


INBAND = "inBand0123456789xyz"
PART = ('--b\r\nContent-Disposition: form-data; name="login"\r\n\r\nu\r\n--b\r\nContent-Disposition: form-data; '
        'name="password"\r\n\r\npart-pw-3\r\n--b--')


def saved_secret_table(fails):
    q = urllib.parse.quote
    sock = f"wss://msg.example.test:9088/s/?portal=fh&token={q(TOK['sock'], safe='')}&EIO=4&transport=websocket"
    inner = f"https://msg.example.test/in?jwt={q(TOK['auto'], safe='')}&next=home"
    auto = f"https://www.example.test/mh-autologin-url?url={q(inner, safe='')}&lang=en"
    hop = f"https://msg.example.test/cb?lang=en&jwt={q(TOK['hop'], safe='')}#top"
    body = {"boot": TOK["sock"], "deep": json.dumps({"jwt": "nested-only-1", "u": TOK["auto"]}),
            "link": f"https://x.test/?token={SHORT}&limit=20", "limit": 20}
    image = f"https://cdn.example.test/a.jpg?token={SHORT}img-0001&w=640"
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=True, gate_ports=NO_GATE)
    api = f"https://{record.API_HOST}/api/v1/me"

    class BoomCDP(FakeCDP):
        async def send(self, method, params=None, session_id=None, timeout=10.0):
            self.calls.append((method, params or {}))
            if (params or {}).get("requestId") == "B64":
                return {"body": base64.b64encode(f"x{TOK['sock']}y".encode()).decode(), "base64Encoded": True}
            return {"body": self.body, "base64Encoded": False}

    def request(rid, url, headers=None, post=None, kind="XHR"):
        return [("Network.requestWillBeSent", {"requestId": rid, "type": kind, "request": {
                    "url": url, "method": "POST", "headers": headers or {}, "postData": post}}),
                ("Network.responseReceived", {"requestId": rid, "type": kind, "hasExtraInfo": False, "response": {
                    "status": 200, "headers": {}, "mimeType": "application/json"}}),
                ("Network.loadingFinished", {"requestId": rid})]
    frame = {"requestId": "W1", "response": {"opcode": 1, "payloadData": '40{"token":"%s","portal":"fh"}' % TOK["sock"]}}
    binary = {"requestId": "W1", "response": {"opcode": 2, "payloadData": base64.b64encode(
        f"..{TOK['sock']}".encode()).decode()}}
    events = [
        *request("EARLY", api, post=f"token={SHORT}&password=p%40ss-word-1&lang=en"),
        *request("LOGIN", api, post='{"login":"u","password":"quo\\"ted-pw-1"}'),
        ("Target.attachedToTarget", {"targetInfo": {"type": "page", "url": f"https://x.test/p?auth={q(TOK['tab'])}"}}),
        ("Network.webSocketCreated", {"requestId": "W1", "url": sock}),
        ("Network.webSocketFrameSent", frame), ("Network.webSocketFrameReceived", binary),
        rws(auto, "GET", {":path": auto.removeprefix("https://www.example.test")}),
        rws(hop, redirect={"status": 302, "headers": {"location": hop}}, redirect_extra=False),
        resp(200, has_extra=False), FINISHED,
        *request("BEAR", api, headers={"authorization": f"Bearer {TOK['bearer']}"}),
        *request("ECHO", api, post=json.dumps({"copy": TOK["bearer"], "t": TOK["tab"]})),
        *request("NONE", f"{api}?token=undefined", post="value undefined kept"),
        *request("IMG", image, kind="Image"),
        *request("B64", api),
        *request("PART", api, post=PART),
        *request("NEST", api, post=json.dumps({"n": json.dumps({"password": 'one"rest-pw-2', "keep": 1})})),
        *request("INBAND", api, post=json.dumps({"accessToken": INBAND})),
        *request("INBAND2", api, post=f'42["authenticate","{INBAND}"]'),
        *request("HEX", api, post=record.ESCAPE.sub(lambda m: m[0].lower(), q(TOK["auto"], safe=""))),
        *request("TYPE", f"{api}?token_type=access_token&lang=en", post="access_token kept"),
        ("Network.webSocketFrameError", {"requestId": "W1", "errorMessage": f"closed {sock}"}),
    ]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        async def go():
            for method, params in events:
                await record.handle(cdp, rec, method, params, SID)
        cdp = BoomCDP(body=json.dumps(body))
        asyncio.run(go())
        rec.close()
        record.summarize(out)
    files = {p.name: p.read_text() for p in out.iterdir()}
    creds = files.pop("credentials.jsonl", "")
    check(set(files) == {"ws.jsonl", "http.jsonl", "events.jsonl", "summary.txt"}, f"no leftover file: {set(files)}", fails)
    check((out / "credentials.jsonl").stat().st_mode & 0o777 == 0o600, "credentials file is 0600", fails)
    kept = urllib.parse.unquote(urllib.parse.unquote(creds))
    check(all(v in kept for v in TOK.values()), f"credentials file keeps every token: {creds}", fails)
    check(SHORT + "img" not in creds and "undefined" not in creds and "pw-1" not in creds,
          f"credentials file holds no image token, placeholder or password: {creds}", fails)
    everywhere = {**files, "stdout": buf.getvalue()}
    for name, v in {**TOK, "json": "nested-only-1", "password": "ss-word-1", "json password": "ted-pw-1",
                    "multipart password": "part-pw-3", "nested password": "rest-pw-2", "in-band": INBAND,
                    "image": SHORT + "img-0001", "short": f"token={SHORT}"}.items():
        forms = {v, q(v, safe=""), q(q(v, safe=""), safe=""), v.replace("/", "\\/")}
        bad = [f for f, text in everywhere.items() if any(x in text for x in forms)]
        check(not bad, f"{name} token value absent from every other output, found in {bad}", fails)
    rows = [json.loads(ln) for ln in files["http.jsonl"].splitlines()]
    urls = [r["url"] for r in rows]
    ws = [json.loads(ln) for ln in files["ws.jsonl"].splitlines()]
    check(ws[0]["url"] == "wss://msg.example.test:9088/s/?portal=fh&token=***&EIO=4&transport=websocket",
          f"socket url keeps host, path, names and plain values: {ws[0]}", fails)
    check(ws[1]["payload"] == '40{"token":"***","portal":"fh"}' and ws[2]["payload"] == "***",
          f"frames keep their shape; a binary frame holding a token is dropped whole: {ws[1:3]}", fails)
    check("https://www.example.test/mh-autologin-url?url=https%3A%2F%2Fmsg.example.test%2Fin%3Fjwt%3D***%26next%3Dhome&lang=en"
          in urls, f"nested link token masked in place: {urls}", fails)
    check("https://msg.example.test/cb?lang=en&jwt=***#top" in urls and
          "https://cdn.example.test/a.jpg?token=***&w=640" in urls, f"redirect hop and image: {urls}", fails)
    check(rows[0]["postData"] == "token=***&password=***&lang=en" and '"limit": 20' in rows[0]["body"]
          and "limit=20" in rows[0]["body"], f"form and body keep the rest: {rows[0]}", fails)
    check(any(r["postData"] == "value undefined kept" for r in rows), "the word undefined is not a secret", fails)
    posts = [r["postData"] for r in rows]
    check(PART.replace("part-pw-3", "***") in posts, f"multipart keeps its other parts: {posts}", fails)
    check('{"n": "{\\"password\\": \\"***\\", \\"keep\\": 1}"}' in posts, f"nested JSON stays parseable: {posts}", fails)
    check('42["authenticate","***"]' in posts and "***" in posts, f"in-band token and lower-case escapes: {posts}", fails)
    check("access_token kept" in posts, "a token_type value is not learned", fails)
    check([r["body"] for r in rows if r.get("bodyBase64")] == ["***"], "base64 body holding a token is dropped whole", fails)
    deep = f"https://a.test/?u={q('https://b.test/?jwt=a%26b%23c%2FSECRETabc&next=home', safe='')}"
    check(record.mask_text(deep) == "https://a.test/?u=https%3A%2F%2Fb.test%2F%3Fjwt%3D***%26next%3Dhome",
          f"an encoded separator inside a nested token does not end it: {record.mask_text(deep)}", fails)
    slash = record.mask_text(json.dumps({"password": "abc\\", "n": json.dumps({"password": "abc\\", "ok": 1})}))
    check("abc" not in slash and json.loads(json.loads(slash)["n"])["ok"] == 1, f"a password ending in a backslash: {slash}", fails)
    with (out / "ws.jsonl").open("ab") as fh:
        fh.write(f'{{"payload":"{TOK["sock"]}"}}\n'.encode() + b"[" * 100000 + b"\n" + b'{"payload":"\xe2\x82\n')
    again = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    again.write(again.f_ws, {"payload": f"late {TOK['sock']} {INBAND}"})
    check('"late *** ***"' in (out / "ws.jsonl").read_text(errors="replace"), "a reopened session still knows its tokens", fails)
    again.close()
    raw = (out / "ws.jsonl").read_bytes()
    check(TOK["sock"].encode() not in raw and b'\xe2\x82\n' in raw and b"[" * 100000 in raw and not list(out.glob(".*.tmp")),
          "odd rows survive the closing sweep", fails)
    t0 = time.perf_counter()
    for unit in ("token", "%25", '\\"token', "?token=", "&a", '"token":"', "\\", 'form-data; name="token"', 'form-data; name="token"\r\n\r\nv\r\n'):
        record.mask_text(unit * 20000)
        list(record.TOKEN_FIELD.finditer(unit * 20000))
    check(time.perf_counter() - t0 < 5, f"masking long runs stays linear: {time.perf_counter() - t0:.1f}s", fails)


def cookie_and_adt_table(fails):
    cookie, pk, sk = "cookie-value-000000001", "PKsynthetic/0003+Zq", "SKsynthetic/0004+Zq"
    rec = record.Recorder(Path(tempfile.mkdtemp(dir=TMP.name)), verbose=False, gate_ports=NO_GATE)
    rec.write(rec.f_http, {"url": HOME, "headers": {"Cookie": f"session_id={cookie}"},
                           "body": json.dumps({"user": {"adt": {"pk": pk, "sk": sk}}})})
    rec.write(rec.f_http, {"url": HOME, "body": f"copies {cookie} {pk} {sk}"})
    rec.close()
    raw = (rec.out / "http.jsonl").read_text()
    left = [n for n, v in {"cookie": cookie, "pk": pk, "sk": sk}.items() if v in raw]
    check(not left, f"one row teaches its cookie and its adt values, left in clear: {left}", fails)


def loyalfans_secret_table(fails):
    tok, pk, sk = "lfTok-0123456789_abcdefghijklmnopqrstuvwxyzABCDEF", "PKsynthetic/0001+Zq", "SKsynthetic/0002+Zq"
    me = {"response": {"user": {"uid": "u1", "user_type": "model"}, "appliance_status": 1,
                       "adt": {"region": {"n": {"m": 1}}, "pk": pk, "sk": sk}}}
    flat = json.dumps(me)
    slashed = flat.replace("/", "\\/")
    ws = f"wss://interact.loyalfans.com/socket.io/?EIO=4&transport=websocket&token={tok}"
    api = f"https://{record.API_HOST}/api/v1/auth/user/me"
    bodies = {"flat": flat, "slashed": slashed, "nested": json.dumps({"n": flat}),
              "twice": json.dumps({"n": json.dumps({"n": slashed})})}
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=True, gate_ports=NO_GATE)

    class BodyCDP(FakeCDP):
        async def send(self, method, params=None, session_id=None, timeout=10.0):
            rid = (params or {}).get("requestId")
            if rid == "b64":
                return {"body": base64.b64encode(flat.encode()).decode(), "base64Encoded": True}
            return {"body": bodies.get(rid, "{}"), "base64Encoded": False}

    def request(rid, headers=None, post=None):
        return [("Network.requestWillBeSent", {"requestId": rid, "type": "XHR", "request": {
                    "url": api, "method": "POST", "headers": headers or {}, "postData": post}}),
                ("Network.responseReceived", {"requestId": rid, "type": "XHR", "hasExtraInfo": False, "response": {
                    "status": 200, "headers": {}, "mimeType": "application/json"}}),
                ("Network.loadingFinished", {"requestId": rid})]
    events = [
        *request("EARLY", post=f"copy {pk} " + sk.replace("/", "\\/")),
        *[e for rid in (*bodies, "b64") for e in request(rid)],
        *request("BEAR", {"authorization": f"Bearer {tok}", "cookie": f"NEXOSESSION={tok}; lang=en"}),
        *request("LATE", post=json.dumps({"copy": sk, "q": urllib.parse.quote(pk, safe="")})),
        ("Target.attachedToTarget", {"targetInfo": {"type": "page", "url": ws}}),
        ("Network.webSocketCreated", {"requestId": "W1", "url": ws}),
        rws(ws), rws(ws, redirect={"status": 302, "headers": {"location": ws}}, redirect_extra=False),
        resp(200, has_extra=False), FINISHED]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        async def go():
            for method, params in events:
                await record.handle(BodyCDP(), rec, method, params, SID)
        asyncio.run(go())
        rec.close()
        record.summarize(out)
    files = {p.name: p.read_text() for p in out.iterdir()}
    creds = files.pop("credentials.jsonl")
    everywhere = {**files, "stdout": buf.getvalue()}
    for name, v in {"token": tok, "pk": pk, "sk": sk}.items():
        forms = {v, v.replace("/", "\\/"), v.replace("/", "\\\\/"), urllib.parse.quote(v, safe="")}
        bad = [f for f, text in everywhere.items() if any(x in text for x in forms)]
        check(not bad, f"loyalfans {name} absent from every output, found in {bad}", fails)
    check(tok in creds and "synthetic" not in creds, f"loyalfans credentials hold the bearer and no adt: {creds}", fails)
    rows = [json.loads(ln) for ln in files["http.jsonl"].splitlines()]
    saved = [r["body"] for r in rows if "adt" in (r.get("body") or "")]
    blank = json.loads(flat.replace(pk, "***").replace(sk, "***"))
    check(len(saved) == 4 and json.loads(saved[0]) == blank and json.loads(json.loads(saved[2])["n"]) == blank,
          f"loyalfans me body keeps the rest: {saved}", fails)
    check("***" in [r["body"] for r in rows if r.get("bodyBase64")], "loyalfans base64 me body dropped whole", fails)
    for label, text in {"assign": "NEXOSESSION=s3cr-t; a=b", "json": '{"NEXOSESSION": "s3cr-t", "a": 1}',
                        "nested": json.dumps({"n": '{"NEXOSESSION": "s3cr-t"}'}), "encoded": "c=NEXOSESSION%3Ds3cr-t%3B",
                        "pair": '{"name": "NEXOSESSION", "value": "s3cr-t"}',
                        "quoted": 'NEXOSESSION="s3cr-t"; a=b', "single quoted": "NEXOSESSION='s3cr-t'; a=b",
                        "nested quoted": json.dumps({"n": json.dumps({"c": 'NEXOSESSION="s3cr-t"; a=b'})}),
                        "adt after an object": '{"adt":{"region":{"n":1},"pk":"s3cr-t","sk":"s3cr-t"}}',
                        "nested adt after an object": json.dumps({"n": '{"adt":{"region":{"n":1},"pk":"s3cr-t"}}'}),
                        "short adt": '{"adt": {"sk": "s3cr-t", "pk": null}}', "cut adt": '{"adt":{"pk":"s3cr-t'}.items():
        got = record.mask_text(text)
        check("s3cr-t" not in got and "***" in got, f"loyalfans {label} masked: {got}", fails)
    check(record.mask_text('{"pk": "plain", "adt": {"sk": "x"}}') == '{"pk": "plain", "adt": {"sk": "***"}}',
          "a pk outside adt stays", fails)
    t0 = time.perf_counter()
    for unit in ('"adt":{', '"adt":', "NEXOSESSION", 'NEXOSESSION="', 'NEXOSESSION=\\', '"adt":{"pk":"', '"adt":{"pk":"x",', "\\"):
        record.mask_text(unit * 20000)
    check(time.perf_counter() - t0 < 5, f"loyalfans masking stays linear: {time.perf_counter() - t0:.1f}s", fails)


FORM_SECRETS = {"code": "Code=otp-code-0001", "otp": "otp=otp-code-0002", "2fa": "2fa_code=otp-code-0003",
                "url code": "code=oauth-code-0004", "meta": "csrf-meta-0005", "meta reversed": "csrf-meta-0006",
                "input": "csrf-input-0007", "js": "csrf-js-0008", "escaped meta": "csrf-esc-0009",
                "email form": "mail-form-0010", "email json": "mail-json-0011", "email part": "mail-part-0012",
                "email input": "mail-input-0013"}


def form_secret_table(fails):
    v = {k: s.rpartition("=")[2] for k, s in FORM_SECRETS.items()}
    html = (f'<head><meta name="csrf-token" content="{v["meta"]}"><meta content="{v["meta reversed"]}" name="csrf-token">'
            f'<meta name="viewport" content="width=device-width"></head><form><input type="hidden" name="csrf_token" '
            f'value="{v["input"]}"><input name="email" value="{v["email input"]}@x.test"><input name="q" value="kept">'
            f"</form><script>window.csrfToken = '{v['js']}';</script>")
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    api = f"https://{record.API_HOST}/api/v1/login"
    rec.write(rec.f_http, {"url": f"{api}?{FORM_SECRETS['url code']}&lang=en",
                           "postData": f"{FORM_SECRETS['code']}&{FORM_SECRETS['otp']}&{FORM_SECRETS['2fa']}"
                                       f"&E-Mail={v['email form']}%40x.test&lang=en", "body": html})
    rec.write(rec.f_http, {"url": api, "postData": json.dumps({"userEmail": f"{v['email json']}@x.test", "keep": "1"}),
                           "body": json.dumps({"html": f'<meta name="csrf-token" content="{v["escaped meta"]}">'})})
    rec.write(rec.f_http, {"url": api, "postData": f'--b\r\nContent-Disposition: form-data; name="email"\r\n\r\n'
                                                   f'{v["email part"]}@x.test\r\n--b--'})
    rec.close()
    text = (out / "http.jsonl").read_text()
    for name, value in v.items():
        check(value not in text, f"{name} value masked in http.jsonl", fails)
    rows = [json.loads(ln) for ln in text.splitlines()]
    check(rows[0]["url"] == f"{api}?code=***&lang=en"
          and rows[0]["postData"] == "Code=***&otp=***&2fa_code=***&E-Mail=***&lang=en",
          f"one-time code and email form fields masked in place: {rows[0]['url']} {rows[0]['postData']}", fails)
    check('<meta name="csrf-token" content="***">' in rows[0]["body"] and 'content="***" name="csrf-token"' in rows[0]["body"]
          and 'value="***"' in rows[0]["body"] and "window.csrfToken = '***'" in rows[0]["body"]
          and 'content="width=device-width"' in rows[0]["body"] and 'name="q" value="kept"' in rows[0]["body"],
          f"page csrf tokens masked, other tags kept: {rows[0]['body']}", fails)
    check(json.loads(rows[1]["postData"]) == {"userEmail": "***", "keep": "1"} and json.loads(rows[1]["body"]),
          f"json email masked, escaped html stays parseable: {rows[1]}", fails)
    for name in ("otp", "otp_code", "login-otp", "totp", "totp_code", "totpCode", "otpCode", "loginOtp", "verifyOtp",
                 "mfaCode", "2faCode", "mfa_token", "login_otp", "mfa_code",
                 "OTPCode", "MFACode", "2FACode", "getOTPCode"):
        check(record.url_secrets(f"?{name}=otp-val-0003") == ["otp-val-0003"]
              and record.mask_text(f"?{name}=otp-val-0003") == f"?{name}=***", f"otp name {name} masked and learned", fails)
    for name in ("bootPhase", "footprint"):
        check(record.url_secrets(f"?{name}=word-val-0001") == []
              and record.mask_text(f"?{name}=word-val-0001") == f"?{name}=word-val-0001",
              f"otp inside the word {name} not masked or learned", fails)
    t0 = time.perf_counter()
    for unit in ("<meta", '<input name="csrf" value=', "csrf=", "csrfToken = '", "email=", "Code="):
        record.mask_text(unit * 20000)
    check(time.perf_counter() - t0 < 5, f"new patterns stay linear: {time.perf_counter() - t0:.1f}s", fails)


def site_secret_names(fails):
    import dataclasses
    import importlib.util

    import sites
    real = sites.current
    text = 'PollHash=site-hash-0001&hash=site-hash-0002&keep=1 {"Verify":"site-ver-0003"}'
    try:
        sites.current = lambda: dataclasses.replace(real(), secret_names=("PollHash", "hash", "verify"))
        spec = importlib.util.spec_from_file_location("record_site", HERE / "capture" / "record.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except TypeError as e:
        check(False, f"Site takes secret_names: {e}", fails)
        return
    finally:
        sites.current = real
    check(mod.mask_text(text) == 'PollHash=***&hash=***&keep=1 {"Verify":"***"}',
          f"site secret names masked: {mod.mask_text(text)}", fails)
    check(record.mask_text(text) == text, "no site secret names by default", fails)


def file_mode_table(fails):
    names = ("ws.jsonl", "http.jsonl", "events.jsonl", "credentials.jsonl")
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    for n in names:
        (out / n).write_text("")
        (out / n).chmod(0o644)
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    rec.learn("learned-secret-0001")
    rec.write(rec.f_http, {"body": "learned-secret-0001"})
    rec.close()
    with contextlib.redirect_stdout(io.StringIO()):
        record.summarize(out)
    modes = {p.name: p.stat().st_mode & 0o777 for p in out.iterdir()}
    check(modes == {**{n: 0o600 for n in names}, "summary.txt": 0o600}, f"every capture file 0600: {modes}", fails)
    for n in names:
        d = Path(tempfile.mkdtemp(dir=TMP.name))
        target = Path(tempfile.mkdtemp(dir=TMP.name)) / "elsewhere"
        target.write_text("")
        (d / n).symlink_to(target)
        try:
            record.Recorder(d, verbose=False, gate_ports=NO_GATE).close()
            refused = False
        except OSError:
            refused = True
        check(refused and target.read_text() == "", f"{n} as a symlink is refused", fails)


def name_refusal_table(fails):
    from unittest.mock import patch
    for bad in (str(Path(TMP.name) / "abs-out"), f"../escape-{os.getpid()}", "a/../../b"):
        here = Path(tempfile.mkdtemp(dir=TMP.name)) / "capture"
        with patch.object(sys, "argv", ["record.py", "--port", str(record.SITE.capture_port), "--name", bad]), \
                patch.object(record, "HERE", here), patch.object(record, "browser_ws_url", side_effect=RuntimeError("test CDP stub")) as cdp, \
                contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            rc = asyncio.run(record.main())
        check(rc == 2 and "--name" in err.getvalue() and not cdp.called
              and not (here / "out" / bad).resolve().exists(),
              f"--name {bad!r} refused before any output: rc={rc} {err.getvalue()!r}", fails)


TERM_SCRIPT = """
import asyncio, sys
from pathlib import Path
import record

async def fake(url, stop_file, rec):
    rec.write(rec.f_ws, {"payload": "early term-secret-0001"})
    rec.learn("term-secret-0001")
    print("ready", flush=True)
    await asyncio.sleep(60)

record.browser_ws_url = lambda port: "ws://cdp.example.test"
record.record = fake
record.HERE = Path(sys.argv[1])
sys.argv = ["record.py", "--port", str(record.SITE.capture_port), "--name", "t", "--gate-root", sys.argv[1]]
sys.exit(asyncio.run(record.main()))
"""


def termination_table(fails):
    import signal
    import stat
    import subprocess
    from unittest.mock import patch
    for sig in (signal.SIGTERM, signal.SIGHUP):
        here = Path(tempfile.mkdtemp(dir=TMP.name))
        p = subprocess.Popen([sys.executable, "-c", TERM_SCRIPT, str(here)], cwd=HERE / "capture",
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        while (line := p.stdout.readline()) and "ready" not in line:
            pass
        p.send_signal(sig)
        _, err = p.communicate(timeout=30)
        ws = (here / "out" / "t" / "ws.jsonl").read_text()
        check(line and p.returncode == 0 and "term-secret-0001" not in ws and "early ***" in ws,
              f"{sig.name} runs the closing sweep: rc={p.returncode} {ws!r} {err[-300:]!r}", fails)
    out = Path(tempfile.mkdtemp(dir=TMP.name))
    rec = record.Recorder(out, verbose=False, gate_ports=NO_GATE)
    rec.write(rec.f_ws, {"payload": "x"})
    rec.learn("sweep-secret-0001")
    calls = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        calls.append(("fsync", "dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"))
        real_fsync(fd)

    def replace(a, b):
        calls.append(("replace", Path(a).name))
        real_replace(a, b)
    with patch.object(record.os, "fsync", fsync), patch.object(record.os, "replace", replace):
        rec.close()
    want = [(("fsync", "file"), ("replace", f".{n}.tmp")) for n in ("ws.jsonl", "http.jsonl", "events.jsonl")]
    check(calls == [c for pair in want for c in pair] + [("fsync", "dir")],
          f"the sweep fsyncs each temp file before its rename and the dir after: {calls}", fails)


def main() -> int:
    fails: list[str] = []
    termination_table(fails)
    form_secret_table(fails)
    site_secret_names(fails)
    file_mode_table(fails)
    name_refusal_table(fails)
    header_mask_table(fails)
    stdout_table(fails)
    saved_secret_table(fails)
    cookie_and_adt_table(fails)
    loyalfans_secret_table(fails)
    redirect_extra_after(fails)
    redirect_extra_before(fails)
    redirect_extra_late(fails)
    redirect_extra_after_finished(fails)
    redirect_without_extra(fails)
    redirect_hop_extra_missing(fails)
    ambiguous_302_extra(fails)
    revalidated_304(fails)
    stop_keeps_finished_hops(fails)
    redirect_body_only_for_last_hop(fails)
    orphan_extra_pruned(fails)
    plain_request_unchanged(fails)
    failed_request_unchanged(fails)
    service_worker_not_resumed(fails)
    for f in fails:
        print(f"  FAIL {f}", file=sys.stderr)
    if fails:
        print(f"{len(fails)} check(s) failed", file=sys.stderr)
        return 1
    print("all record redirect checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
