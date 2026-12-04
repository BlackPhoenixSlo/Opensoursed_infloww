#!/usr/bin/env python3
import asyncio
import json
import logging
import os
import pathlib
import sys
import threading
import time
from types import SimpleNamespace
from unittest import mock

import httpx
from cryptography.hazmat.primitives.asymmetric import ec, rsa

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _fcm_fixtures import (
    DEVICE, Google, KEY_FILE, SCOPE, SECRETS, TOKEN_URI, _body, _bump, _install, _pem, _write, check_secrets,
)
import push_decide as pd
import push_fcm
import push_notice as pn
import push_send


def _payload(**kw):
    n = pn.Notice(kw.pop("nid", "m42"), kw.pop("aid", "1001"), "message", kw.pop("title", "Fan Name"),
                  kw.pop("body", "hey there"), kw.pop("href", "/messages-pro/1001/77?fanTab=Fan"),
                  kw.pop("raw_type", "message"))
    return pn.payload(n)


async def _fcm(*a):
    got = await push_fcm.send(*a)
    assert isinstance(got, pd.Sent) and got.gone_ms is None, got
    return got[:2]


async def _send(g: Google, payload=None, urgency="normal", token=DEVICE):
    async with httpx.AsyncClient(transport=httpx.MockTransport(g)) as client:
        return await _fcm(token, "com.example.brand", payload or _payload(), urgency, client)


def _clock(start=1000.0):
    now = [start]
    fake = SimpleNamespace(monotonic=lambda: now[0], time=time.time)
    return now, mock.patch.object(push_fcm, "time", fake)


def test_key_path_from_env_else_beside_module():
    assert push_fcm.PATH == KEY_FILE
    assert push_fcm.DEFAULT_PATH == pathlib.Path(push_fcm.__file__).resolve().parent / "secrets" / "fcm-service-account.json"


def test_message_mapping():
    g = Google(_install(project="proj-map"))
    p = _payload(href=None)
    assert "icon" in p
    assert asyncio.run(_send(g, p, urgency="normal")) == (200, None)
    req = g.sends[0]
    assert str(req.url) == "https://fcm.googleapis.com/v1/projects/proj-map/messages:send"
    assert req.headers["authorization"] == "Bearer ya29.tok-1"
    msg = _body(req)["message"]
    assert set(msg) == {"token", "notification", "data", "android"}, msg
    assert msg["token"] == DEVICE
    assert msg["notification"] == {"title": "Fan Name", "body": "hey there"}
    assert msg["data"] == {"v": "1", "tag": "1001:m42", "type": "message", "account_id": "1001"}, msg["data"]
    assert msg["android"] == {"priority": "HIGH", "ttl": f"{pd.TTL_S}s",
                              "notification": {"tag": "1001:m42", "channel_id": "activity"}}, msg["android"]
    asyncio.run(_send(g, _payload(), urgency="high"))
    msg = _body(g.sends[1])["message"]
    assert msg["data"]["href"] == "/messages-pro/1001/77?fanTab=Fan"
    assert msg["android"]["priority"] == "HIGH"
    assert all(isinstance(v, str) for v in msg["data"].values())


def test_ttl_follows_web_push_ttl():
    g = Google(_install())
    with mock.patch.object(pd, "TTL_S", 90):
        asyncio.run(_send(g))
    assert _body(g.sends[0])["message"]["android"]["ttl"] == "90s"


def test_message_without_account_id_omits_it():
    g = Google(_install())
    asyncio.run(_send(g, _payload(aid="", nid="test-1")))
    data = _body(g.sends[0])["message"]["data"]
    assert "account_id" not in data and data["tag"] == "test-1", data


def test_worst_case_message_fits_4k():
    g = Google(_install())
    huge = "\U0001F525" * 2000
    href = "/m/" + "%F0" * ((pn.HREF_MAX - 3) // 3)
    href += "x" * (pn.HREF_MAX - len(href))
    assert len(href) == pn.HREF_MAX
    n = pn.Notice("9" * 20, "9" * 20, "purchases", huge, huge, href, "paided_message")
    assert asyncio.run(_send(g, {**pn.payload(n), "sid": "f" * 32})) == (200, None)
    msg = _body(g.sends[0])["message"]
    assert msg["data"]["href"] == href and len(msg["notification"]["title"]) == pn.TITLE_MAX
    assert msg["data"]["sid"] == "f" * 32
    del msg["token"]
    size = len(json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode())
    assert size <= 4096, size


def test_jwt_claims_header_signature():
    g = Google(_install(project="proj-jwt", kid="abc123"))
    t0 = int(time.time())
    asyncio.run(_send(g))
    m = g.mints[0]
    assert g.token_urls == [TOKEN_URI]
    assert m["form"]["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    assert m["header"] == {"alg": "RS256", "typ": "JWT", "kid": "abc123"}, m["header"]
    c = m["claims"]
    assert c["iss"] == "relay@proj-jwt.iam.example.com" and c["scope"] == SCOPE and c["aud"] == TOKEN_URI
    assert abs(c["iat"] - t0) <= 5 and c["exp"] - c["iat"] == 3600, c


def test_token_uri_defaults_to_google():
    g = Google(_install(token_uri=None))
    asyncio.run(_send(g))
    assert g.token_urls == ["https://oauth2.googleapis.com/token"]
    assert g.mints[0]["claims"]["aud"] == "https://oauth2.googleapis.com/token"


def test_token_reused_then_reminted_near_expiry():
    g = Google(_install())
    now, patch = _clock()
    with patch:
        asyncio.run(_send(g))
        now[0] += 3599 - 301
        asyncio.run(_send(g))
        assert len(g.mints) == 1
        now[0] += 2
        asyncio.run(_send(g))
        assert len(g.mints) == 2
    g2 = Google(_install(), mint=lambda n: httpx.Response(200, json={"access_token": f"short-{n}", "expires_in": 300}))
    with patch:
        asyncio.run(_send(g2))
        now[0] += 149
        asyncio.run(_send(g2))
        assert len(g2.mints) == 1
        now[0] += 2
        asyncio.run(_send(g2))
    assert len(g2.mints) == 2
    assert g2.sends[2].headers["authorization"] == "Bearer short-2"


def test_concurrent_sends_mint_once():
    for _ in range(2):
        g = Google(_install(), mint_delay=0.02)

        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(g)) as client:
                return await asyncio.gather(*(_fcm(f"{DEVICE}{i}", "t", _payload(), "normal", client)
                                              for i in range(8)))
        assert asyncio.run(go()) == [(200, None)] * 8
        assert len(g.mints) == 1 and len(g.sends) == 8, (len(g.mints), len(g.sends))


def test_mtime_swap_rereads_project_and_mints_afresh():
    key_a = _install(project="proj-a")
    g = Google(key_a)
    asyncio.run(_send(g))
    key_b = _install(project="proj-b")
    g.pub = key_b.public_key()
    asyncio.run(_send(g))
    assert [r.url.path for r in g.sends] == ["/v1/projects/proj-a/messages:send", "/v1/projects/proj-b/messages:send"]
    assert len(g.mints) == 2
    assert g.sends[1].headers["authorization"] == "Bearer ya29.tok-2"
    assert g.mints[1]["claims"]["iss"] == "relay@proj-b.iam.example.com"


def test_reload_is_serialized_and_never_publishes_a_stale_key():
    real = push_fcm._parse

    def race(swap):
        entered, release, parsed, seen = threading.Event(), threading.Event(), [], []

        def parse(path):
            cfg = real(path)
            parsed.append(cfg.project_id)
            if len(parsed) == 1:
                entered.set()
                assert release.wait(5)
            return cfg

        with mock.patch.object(push_fcm, "_parse", parse):
            first = threading.Thread(target=lambda: seen.append(push_fcm.enabled()))
            first.start()
            assert entered.wait(5)
            key = swap()
            second = threading.Thread(target=lambda: seen.append(push_fcm.enabled()))
            second.start()
            second.join(0.1)
            try:
                assert second.is_alive() and seen == [], seen
            finally:
                release.set()
                first.join(5)
                second.join(5)
        assert seen == [True, True], seen
        return key, parsed

    _install(project="proj-old")
    key, parsed = race(lambda: _install(project="proj-new"))
    assert parsed == ["proj-old", "proj-new"], parsed
    g = Google(key)
    assert asyncio.run(_send(g)) == (200, None) and asyncio.run(_send(g)) == (200, None)
    assert len(g.mints) == 1 and [r.url.path for r in g.sends] == ["/v1/projects/proj-new/messages:send"] * 2

    key = _install(project="proj-same")
    key, parsed = race(lambda: key)
    assert parsed == ["proj-same"], parsed
    _assert_project("proj-same", key)


def _assert_project(want: str, key) -> None:
    g = Google(key)
    assert push_fcm.enabled(), want
    assert asyncio.run(_send(g)) == (200, None)
    assert [r.url.path for r in g.sends] == [f"/v1/projects/{want}/messages:send"], (want, g.sends)


def test_off_files_and_logged_once(caplog):
    _install()
    assert push_fcm.enabled()
    KEY_FILE.unlink()
    assert not push_fcm.enabled()
    g = Google(rsa.generate_private_key(public_exponent=65537, key_size=2048))
    assert asyncio.run(_send(g)) == (401, None)
    assert not g.sends and not g.mints

    ec_pem = _pem(ec.generate_private_key(ec.SECP256R1()))
    good = {"project_id": "p", "client_email": "e@p.iam.example.com",
            "private_key": _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))}
    for raw in ("{not json", json.dumps({**good, "client_email": ""}), json.dumps({"project_id": "p"}),
                json.dumps({**good, "private_key": ec_pem}), json.dumps({**good, "private_key": "garbage"}),
                json.dumps(["list"])):
        _write(raw)
        before = len(caplog.records)
        assert not push_fcm.enabled(), raw[:40]
        assert not push_fcm.enabled()
        warned = [r.getMessage() for r in caplog.records[before:] if r.levelno == logging.WARNING]
        assert len(warned) == 1, (raw[:40], warned)
    _write(json.dumps(good))
    assert push_fcm.enabled()


def test_outcome_table():
    def err(status, code=None, headers=None):
        details = [{"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", "errorCode": code}] if code else []
        return lambda n, req: httpx.Response(status, headers=headers,
                                             json={"error": {"code": status, "status": "X", "details": details}})

    def bad_field(field, status="INVALID_ARGUMENT"):
        return lambda n, req: httpx.Response(400, json={"error": {
            "status": status, "details": [
                {"@type": "type.googleapis.com/google.rpc.BadRequest", "fieldViolations": [{"field": field}]},
            ],
        }})

    def raw(status, content=b"", headers=None):
        return lambda n, req: httpx.Response(status, headers=headers, content=content)

    def boom(n, req):
        raise httpx.ConnectError("down", request=req)

    rows = [
        (raw(200, b"{}"), (200, None)),
        (err(404, "UNREGISTERED"), (410, None)),
        (raw(404), (400, None)),
        (raw(404, b"<html>nope"), (400, None)),
        (err(404, "NOT_FOUND"), (400, None)),
        (err(400, "INVALID_ARGUMENT"), (400, None)),
        (err(400, "UNREGISTERED"), (400, None)),
        (bad_field("message.token"), (410, None)),
        (bad_field("message.notification.title"), (400, None)),
        (bad_field("message.token", "FAILED_PRECONDITION"), (400, None)),
        (err(403, "SENDER_ID_MISMATCH"), (400, None)),
        (err(403, "PERMISSION_DENIED"), (400, None)),
        (err(429, "QUOTA_EXCEEDED"), (429, "60")),
        (err(429, "QUOTA_EXCEEDED", {"Retry-After": "120"}), (429, "120")),
        (err(500, "INTERNAL"), (503, None)),
        (err(503, "UNAVAILABLE", {"Retry-After": "2"}), (503, "2")),
        (boom, (None, None)),
    ]
    g = Google(_install())
    for i, (answer, want) in enumerate(rows):
        g.fcm = answer
        assert asyncio.run(_send(g)) == want, (i, want)
    assert len(g.mints) == 1


def test_send_401_drops_token_then_remints():
    g = Google(_install(), fcm=lambda n, req: httpx.Response(401 if n == 1 else 200, json={}))
    assert asyncio.run(_send(g)) == (503, None)
    assert asyncio.run(_send(g)) == (200, None)
    assert len(g.mints) == 2
    assert [r.headers["authorization"] for r in g.sends] == ["Bearer ya29.tok-1", "Bearer ya29.tok-2"]


def test_mint_refused_remembered_60s_cleared_by_mtime():
    key = _install()
    g = Google(key, mint=lambda n: httpx.Response(400, json={"error": "invalid_grant", "error_description": "bad"}))
    now, patch = _clock()
    with patch:
        assert asyncio.run(_send(g)) == (401, None)
        now[0] += 59
        assert asyncio.run(_send(g)) == (401, None)
        assert len(g.mints) == 1 and not g.sends
        now[0] += 2
        assert asyncio.run(_send(g)) == (401, None)
        assert len(g.mints) == 2
        _bump()
        assert asyncio.run(_send(g)) == (401, None)
        assert len(g.mints) == 3 and not g.sends
        _bump()
        g.mint = lambda n: httpx.Response(200, json={"access_token": "ya29.ok", "expires_in": 3599})
        assert asyncio.run(_send(g)) == (200, None)


def test_mint_failures_are_retryable():
    def boom(n):
        raise httpx.ConnectError("down")

    rows = [
        (boom, (None, None)),
        (lambda n: httpx.Response(500), (503, None)),
        (lambda n: httpx.Response(503, headers={"Retry-After": "5"}), (503, "5")),
        (lambda n: httpx.Response(429), (429, None)),
        (lambda n: httpx.Response(429, headers={"Retry-After": "7"}), (429, "7")),
        (lambda n: httpx.Response(200, content=b"<html>"), (503, None)),
        (lambda n: httpx.Response(200, json={"access_token": "", "expires_in": 3599}), (503, None)),
        (lambda n: httpx.Response(200, json={"access_token": "ya29.x"}), (503, None)),
    ]
    g = Google(_install())
    for i, (mint, want) in enumerate(rows):
        _bump()
        g.mint = mint
        assert asyncio.run(_send(g)) == want, (i, want)
    assert len(g.mints) == len(rows) and not g.sends


async def _gather8(g: Google):
    async with httpx.AsyncClient(transport=httpx.MockTransport(g)) as client:
        return await asyncio.gather(*(_fcm(f"{DEVICE}{i}", "t", _payload(), "normal", client)
                                      for i in range(8)))


def test_mint_failure_shared_by_waiters_until_retry_after():
    def boom(n):
        raise httpx.ConnectError("down")

    for mint, want in ((lambda n: httpx.Response(429), (429, None)),
                       (lambda n: httpx.Response(503, headers={"Retry-After": "5"}), (503, "5")),
                       (boom, (None, None)),
                       (lambda n: httpx.Response(200, json={"access_token": "ya29.x", "expires_in": "Infinity"}),
                        (503, None))):
        g = Google(_install(), mint=mint, mint_delay=0.02)
        assert asyncio.run(_gather8(g)) == [want] * 8, want
        assert len(g.mints) == 1 and not g.sends, (want, len(g.mints))

    g = Google(_install(), mint=lambda n: httpx.Response(503, headers={"Retry-After": "5"}) if n == 1 else
               httpx.Response(200, json={"access_token": "ya29.ok", "expires_in": 3599}))
    now, patch = _clock()
    with patch:
        assert asyncio.run(_send(g)) == (503, "5")
        now[0] += 4
        assert asyncio.run(_send(g)) == (503, "5") and len(g.mints) == 1
        now[0] += 2
        assert asyncio.run(_send(g)) == (200, None) and len(g.mints) == 2

    def boom1(n):
        if n == 1:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"access_token": "ya29.ok", "expires_in": 3599})

    for first in (lambda n: httpx.Response(429), lambda n: httpx.Response(503),
                  lambda n: httpx.Response(200, json={"access_token": "ya29.x", "expires_in": 0})):
        g = Google(_install(), mint=lambda n, first=first: first(n) if n == 1 else
                   httpx.Response(200, json={"access_token": "ya29.ok", "expires_in": 3599}))
        with patch:
            assert asyncio.run(_send(g)) != (200, None)
            now[0] += pd.RETRY_DELAYS_S[0]
            assert asyncio.run(_send(g)) == (200, None) and len(g.mints) == 2
    g = Google(_install(), mint=boom1)
    with patch:
        assert asyncio.run(_send(g)) == (None, None)
        now[0] += pd.RETRY_DELAYS_S[0]
        assert asyncio.run(_send(g)) == (200, None) and len(g.mints) == 2

    for mint in (lambda n: httpx.Response(200, json={"access_token": f"ya29.short-{n}", "expires_in": 300}),
                 lambda n: httpx.Response(429, headers={"Retry-After": "0"})):
        g = Google(_install(), mint=mint, mint_delay=0.02)
        asyncio.run(_gather8(g))
        assert len(g.mints) == 1, len(g.mints)


def test_key_removed_or_swapped_mid_mint_sends_nothing_to_old_project():
    async def race(g, change):
        async with httpx.AsyncClient(transport=httpx.MockTransport(g)) as client:
            tasks = [asyncio.create_task(_fcm(f"{DEVICE}{i}", "t", _payload(), "normal", client))
                     for i in range(2)]
            await asyncio.sleep(0.01)
            change()
            return await asyncio.gather(*tasks)

    g = Google(_install(project="proj-old"), mint_delay=0.05,
               fcm=lambda n, req: httpx.Response(404, json={"error": {"details": [{"errorCode": "UNREGISTERED"}]}}))
    assert asyncio.run(race(g, KEY_FILE.unlink)) == [(401, None)] * 2
    assert len(g.mints) == 1 and not g.sends

    g = Google(_install(project="proj-old"), mint_delay=0.05)
    new = []
    assert asyncio.run(race(g, lambda: new.append(_install(project="proj-new")))) == [(503, None)] * 2
    assert not g.sends
    g.pub = new[0].public_key()
    assert asyncio.run(_send(g)) == (200, None)
    assert [r.url.path for r in g.sends] == ["/v1/projects/proj-new/messages:send"]


def test_oauth_error_logged_only_as_plain_code(caplog):
    leaked = "ya29.prev-bearer-SECRET"
    SECRETS.add(leaked)
    for err, want in ((f"{leaked}\nINJECTED", "error=?"), ("invalid_grant", "error=invalid_grant"),
                      ("Invalid_Grant", "error=?"), ("ya_prev_bearer_echo", "error=?"), ("x" * 41, "error=?"), ("invalid_grant\n", "error=?")):
        g = Google(_install(), mint=lambda n: httpx.Response(400, json={"error": err}))
        before = len(caplog.records)
        assert asyncio.run(_send(g)) == (401, None)
        new = [r.getMessage() for r in caplog.records[before:] if "FCM token refused" in r.getMessage()]
        assert len(new) == 1 and new[0].endswith(want) and "\n" not in new[0], (err, new)


def test_unusable_project_id_is_off():
    for project in ("proj?debug=1", "Proj-A", "proj/x", "-proj", "p" * 64):
        g = Google(_install(project=project))
        assert not push_fcm.enabled(), project
        assert asyncio.run(_send(g)) == (401, None) and not g.sends


def test_key_swapped_during_send_keeps_terminal_answers():
    for answer, want in ((httpx.Response(200, json={}), (200, None)),
                         (httpx.Response(404, json={"error": {"details": [{"errorCode": "UNREGISTERED"}]}}), (410, None)),
                         (httpx.Response(404, json={}), (503, None)),
                         (httpx.Response(500), (503, None))):
        g = Google(_install(project="proj-old"), fcm=lambda n, req, answer=answer: (_install(project="proj-new"), answer)[1])
        assert asyncio.run(_send(g)) == (want), (answer.status_code, want)
        assert len(g.sends) == 1


def test_oauth_refusal_with_odd_error_body_is_held():
    for body in ({"error": []}, {"error": {"a": 1}}, ["invalid_grant"], {"error": None}):
        g = Google(_install(), mint=lambda n, body=body: httpx.Response(400, json=body))
        assert asyncio.run(_send(g)) == (401, None), body
        assert asyncio.run(_send(g)) == (401, None), body
        assert len(g.mints) == 1 and not g.sends, (body, len(g.mints))


def test_mint_retry_after_never_shorter_than_the_hold():
    g = Google(_install(), mint=lambda n: httpx.Response(429, headers={"Retry-After": "0"}) if n == 1 else
               httpx.Response(200, json={"access_token": "ya29.ok", "expires_in": 3599}))
    now, patch = _clock()
    with patch:
        status, ra = asyncio.run(_send(g))
        assert (status, ra) == (429, f"{push_fcm.BLIP_S:g}"), (status, ra)
        assert asyncio.run(_send(g)) == (429, ra) and len(g.mints) == 1
        now[0] += pd.retry_delay(0, ra)
        assert asyncio.run(_send(g)) == (200, None) and len(g.mints) == 2
    for raw, want in (("7", "7"), ("120", "120"), ("soon", "soon"), (None, None), ("-3", f"{push_fcm.BLIP_S:g}")):
        headers = {"Retry-After": raw} if raw is not None else {}
        g = Google(_install(), mint=lambda n, headers=headers: httpx.Response(503, headers=headers))
        assert asyncio.run(_send(g)) == (503, want), raw


def test_unusable_token_uri_is_off():
    for uri in ("https://oauth2.example.test:99999/token", "https://oauth2.example.test:abc/t",
                "ftp://oauth2.example.test/token", "http://oauth2.example.test/token", "https://", "not a url"):
        g = Google(_install(token_uri=uri))
        assert not push_fcm.enabled(), uri
        assert asyncio.run(_send(g)) == (401, None), uri
        assert not g.mints and not g.sends


def test_malformed_mint_answers_are_retryable_not_raised():
    for answer in ({"access_token": "ya29.x", "expires_in": "Infinity"},
                   {"access_token": "ya29.x", "expires_in": "NaN"},
                   {"access_token": "ya29.t\u00f6k", "expires_in": 3599},
                   {"access_token": "ya29.a b", "expires_in": 3599},
                   {"access_token": "ya29.a\nb", "expires_in": 3599},
                   {"access_token": ["x"], "expires_in": 3599},
                   {"access_token": "ya29.x", "expires_in": 0},
                   {"access_token": "ya29.x", "expires_in": -1},
                   {"access_token": "ya29.x", "expires_in": 10 ** 400}):
        g = Google(_install(), mint=lambda n: httpx.Response(200, json=answer))
        assert asyncio.run(_send(g)) == (503, None), answer
        assert not g.sends

    g = Google(_install(), mint=lambda n: httpx.Response(200, json={"access_token": f"ya29.long-{n}", "expires_in": 1e9}))
    now, patch = _clock()
    with patch:
        asyncio.run(_send(g))
        now[0] += 3600
        asyncio.run(_send(g))
    assert len(g.mints) == 2


def test_malformed_error_detail_does_not_mask_unregistered():
    for details, want in (([{"errorCode": []}, {"@type": "x", "errorCode": "UNREGISTERED"}], (410, None)),
                          ([{"errorCode": {"a": 1}}, "junk", {"errorCode": "UNREGISTERED"}], (410, None)),
                          ({"errorCode": "UNREGISTERED"}, (400, None)),
                          ("UNREGISTERED", (400, None))):
        g = Google(_install(), fcm=lambda n, req: httpx.Response(404, json={"error": {"details": details}}))
        assert asyncio.run(_send(g)) == want, details


def test_readability_at_fixed_mtime_and_non_regular_file():
    if os.geteuid() != 0:
        _install()
        assert push_fcm.enabled()
        os.chmod(KEY_FILE, 0)
        try:
            assert not push_fcm.enabled()
        finally:
            os.chmod(KEY_FILE, 0o600)
        assert push_fcm.enabled()
    KEY_FILE.unlink(missing_ok=True)
    os.mkfifo(KEY_FILE)
    try:
        box = []
        t = threading.Thread(target=lambda: box.append(push_fcm.enabled()), daemon=True)
        t.start()
        t.join(2)
        assert box == [False], "FIFO key path blocked or enabled FCM"
    finally:
        KEY_FILE.unlink()
    _install()
    assert push_fcm.enabled()


def test_body_encodes_like_web_push_wire():
    n = pn.Notice("m1", "1001", "message", "bad \ud800 title", "caf\u00e9 \U0001F525", "/m/1", "message")
    want = json.dumps({"x": 1}, separators=(",", ":"), ensure_ascii=False).encode()
    assert b"bad ? title" in push_send.wire(n)
    g = Google(_install())
    assert asyncio.run(_send(g, pn.payload(n))) == (200, None)
    raw = g.sends[0].content
    assert b"bad ? title" in raw and "caf\u00e9 \U0001F525".encode() in raw and b", " not in raw


def test_retry_delays_come_from_transport_answers():
    g = Google(_install())
    g.fcm = lambda n, req: httpx.Response(429, json={})
    status, ra = asyncio.run(_send(g))
    assert (status, ra) == (429, "60") and pd.outcome(status) == "retry"
    assert pd.retry_delay(0, ra) == 30.0
    g.fcm = lambda n, req: httpx.Response(429, headers={"Retry-After": "120"}, json={})
    status, ra = asyncio.run(_send(g))
    assert ra == "120" and pd.retry_delay(0, ra) == 30.0
    g.fcm = lambda n, req: httpx.Response(502, headers={"Retry-After": "2"})
    status, ra = asyncio.run(_send(g))
    assert pd.outcome(status) == "retry" and pd.retry_delay(0, ra) == 2.0


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
