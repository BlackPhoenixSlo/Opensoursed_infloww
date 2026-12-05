from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "capture"))
os.environ.pop("CAPTURE_SITE", None)

import record  # noqa: E402

SID = "S1"
RID = "R1"
COOKIE = "sess=synthetic-cookie-value"
SET_COOKIE = "sess=synthetic-cookie-value; Path=/; HttpOnly"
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
    want_sc = SET_COOKIE if post_extra else None
    check((post["respHeaders"] or {}).get("set-cookie") == want_sc,
          f"{label}: POST row set-cookie {want_sc!r}", fails)
    check("cookie" not in (post["headers"] or {}), f"{label}: no cookie on the POST row", fails)
    check(get["method"] == "GET" and get["url"] == HOME, f"{label}: second row is the GET", fails)
    check(get["status"] == 200, f"{label}: GET row has its 200", fails)
    check((get["headers"] or {}).get("cookie") == COOKIE,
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
    check((get.get("extraUnpaired") or {}).get("request") == [{"cookie": COOKIE}],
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
        check(rows[0]["status"] == 302 and (rows[0]["respHeaders"] or {}).get("set-cookie") == SET_COOKIE,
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


def main() -> int:
    fails: list[str] = []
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
