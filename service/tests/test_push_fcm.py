#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402  (first: temp DB)

import asyncio  # noqa: E402
import base64  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest import mock  # noqa: E402
from urllib.parse import parse_qs  # noqa: E402

import httpx  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp(prefix="push_fcm_test_"))
KEY_FILE = TMP / "fcm-service-account.json"
os.environ["FCM_SERVICE_ACCOUNT_FILE"] = str(KEY_FILE)
os.environ["VAPID_SUBJECT"] = "mailto:push-test@example.com"
os.environ["VAPID_PRIVATE_KEY"] = ""
os.environ["VAPID_KEY_FILE"] = str(TMP / "vapid.pem")

from sqlalchemy import delete, select  # noqa: E402

_harness.bootstrap()
import _agency_fixtures as fx  # noqa: E402
import accounts as registry  # noqa: E402
import auth  # noqa: E402
import events  # noqa: E402
import push_api  # noqa: E402
import push_decide as pd  # noqa: E402
import push_fcm  # noqa: E402
import push_native  # noqa: E402
import push_notice as pn  # noqa: E402
import push_scope  # noqa: E402
import push_send  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import PushSent, PushSubscription  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})
(registry.ACCOUNTS_DIR / A / "latest.json").write_text("{}")
OWNER_A = fx.login_owner("agency_a_owner")
CHATTER_A = fx.login_chatter("chatter_a")
BRAND = "com.inflowwww.app"
PHONE = "cXy9-Ph0ne_" + "P" * 150 + ":APA91b"
TIPPER = "tIp9-Ph0ne_" + "T" * 150 + ":APA91b"

TOKEN_URI = "https://oauth2.example.test/token"
DEVICE = "dEv1ce-T0ken_" + "x" * 140 + ":APA91b"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(logging.Formatter("%(name)s %(levelname)s %(message)s").format(record))


LOGS = _Capture()
logging.getLogger().addHandler(LOGS)
logging.getLogger().setLevel(logging.DEBUG)
SECRETS: set[str] = set()
_mtime = [time.time_ns()]


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def _bump() -> None:
    _mtime[0] += 1_000_000_000
    os.utime(KEY_FILE, ns=(_mtime[0], _mtime[0]))


def _write(raw: str) -> None:
    KEY_FILE.write_text(raw)
    _bump()


def _install(project="proj-a", token_uri: str | None = TOKEN_URI, drop=(), key=None, kid="kid-1"):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = _pem(key)
    SECRETS.add(pem.split("-----")[2].strip()[:64])
    doc = {"type": "service_account", "project_id": project, "private_key_id": kid, "private_key": pem,
           "client_email": f"relay@{project}.iam.example.com", "token_uri": token_uri}
    if token_uri is None:
        del doc["token_uri"]
    for k in drop:
        del doc[k]
    _write(json.dumps(doc))
    return key


class Google:
    def __init__(self, key, mint=None, fcm=None, mint_delay=0.0):
        self.pub = key.public_key()
        self.mint = mint or (lambda n: httpx.Response(200, json={"access_token": f"ya29.tok-{n}", "expires_in": 3599}))
        self.fcm = fcm or (lambda n, req: httpx.Response(200, json={"name": "projects/p/messages/1"}))
        self.mint_delay = mint_delay
        self.entered: asyncio.Event | None = None
        self.gate: asyncio.Event | None = None
        self.mints: list[dict] = []
        self.sends: list[httpx.Request] = []
        self.token_urls: list[str] = []
        self.hits: list[str] = []

    async def __call__(self, req: httpx.Request) -> httpx.Response:
        self.hits.append(str(req.url))
        assert req.method == "POST", req.method
        if req.url.host == "fcm.googleapis.com":
            self.sends.append(req)
            return self.fcm(len(self.sends), req)
        self.token_urls.append(str(req.url))
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        h, c, s = form["assertion"].split(".")
        self.pub.verify(_b64d(s), f"{h}.{c}".encode(), padding.PKCS1v15(), hashes.SHA256())
        self.mints.append({"form": form, "header": json.loads(_b64d(h)), "claims": json.loads(_b64d(c))})
        if self.mint_delay:
            await asyncio.sleep(self.mint_delay)
        if self.gate is not None:
            self.entered.set()
            await self.gate.wait()
        r = self.mint(len(self.mints))
        tok = r.json().get("access_token") if r.status_code == 200 and b"access_token" in r.content else None
        if isinstance(tok, str) and tok:
            SECRETS.add(tok)
        return r


def _payload(**kw):
    n = pn.Notice(kw.pop("nid", "m42"), kw.pop("aid", "1001"), "message", kw.pop("title", "Fan Name"),
                  kw.pop("body", "hey there"), kw.pop("href", "/messages-pro/1001/77?fanTab=Fan"),
                  kw.pop("raw_type", "message"))
    return pn.payload(n)


async def _fcm(*a):
    got = await push_fcm.send(*a)
    assert isinstance(got, pd.Sent) and got[2:] == (None, None), got
    return got[:2]


async def _send(g: Google, payload=None, urgency="normal", token=DEVICE):
    async with httpx.AsyncClient(transport=httpx.MockTransport(g)) as client:
        return await _fcm(token, "com.example.brand", payload or _payload(), urgency, client)


def _clock(start=1000.0):
    now = [start]
    fake = SimpleNamespace(monotonic=lambda: now[0], time=time.time)
    return now, mock.patch.object(push_fcm, "time", fake)


def _body(req: httpx.Request) -> dict:
    return json.loads(req.content)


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


def test_off_files_and_logged_once():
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
        before = len(LOGS.lines)
        assert not push_fcm.enabled(), raw[:40]
        assert not push_fcm.enabled()
        warned = [ln for ln in LOGS.lines[before:] if "WARNING" in ln]
        assert len(warned) == 1, (raw[:40], LOGS.lines[before:])
    _write(json.dumps(good))
    assert push_fcm.enabled()


def test_outcome_table():
    def err(status, code=None, headers=None):
        details = [{"@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", "errorCode": code}] if code else []
        return lambda n, req: httpx.Response(status, headers=headers,
                                             json={"error": {"code": status, "status": "X", "details": details}})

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


def test_oauth_error_logged_only_as_plain_code():
    leaked = "ya29.prev-bearer-SECRET"
    SECRETS.add(leaked)
    for err, want in ((f"{leaked}\nINJECTED", "error=?"), ("invalid_grant", "error=invalid_grant"),
                      ("Invalid_Grant", "error=?"), ("ya_prev_bearer_echo", "error=?"), ("x" * 41, "error=?"), ("invalid_grant\n", "error=?")):
        g = Google(_install(), mint=lambda n: httpx.Response(400, json={"error": err}))
        before = len(LOGS.lines)
        assert asyncio.run(_send(g)) == (401, None)
        new = [ln for ln in LOGS.lines[before:] if "FCM token refused" in ln]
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
    KEY_FILE.unlink()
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


def _key_off() -> None:
    KEY_FILE.unlink(missing_ok=True)
    assert not push_fcm.enabled()


async def _boot(g: Google, rows=(), env=None) -> None:
    await push_send.stop()
    push_scope.clear()
    push_send._platforms.clear()
    push_send._n.clear()
    push_send._disabled = None
    push_api._puts.clear()
    async with get_session() as s:
        await s.execute(delete(PushSent))
        await s.execute(delete(PushSubscription))
        for r in rows:
            s.add(r)
    real = httpx.AsyncClient
    with mock.patch.dict(os.environ, env or {}), \
            mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(g), **kw)):
        await push_send.start()


def _waiting(q: asyncio.Queue) -> bool:
    return q.empty() and sum(not f.done() for f in q._getters) == 1


def _idle() -> bool:
    return (push_send._inbox is not None and _waiting(push_send._inbox) and len(push_send._workers) > 0
            and all(_waiting(q) for q in push_send._workers) and not push_send._retries)


async def _settle(cond=lambda: True, t=3.0) -> None:
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond() and _idle():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"push pipeline not settled in {t}s: cond={cond()} stats={push_send.stats()}")


def _phone_body(types=("message", "purchases"), token=PHONE) -> dict:
    return {"provider": "fcm", "topic": BRAND, "token": token, "types": list(types), "platforms": {"onlyfans": True}}


async def _put(client, body) -> httpx.Response:
    return await asyncio.to_thread(client.put, "/push/native", json=body)


async def _get_key(client) -> httpx.Response:
    return await asyncio.to_thread(client.get, "/push/key")


def _to(req: httpx.Request) -> tuple[str, str]:
    msg = _body(req)["message"]
    return msg["token"], msg["data"]["tag"]


def _phone_row(client, types=("message",)) -> PushSubscription:
    pid, issued = auth.parse_cookie_issued(client.cookies.get(auth.COOKIE_NAME))
    return PushSubscription(id=uuid.uuid4().hex, endpoint=f"native:fcm:{BRAND}:{PHONE}", p256dh="", auth="",
                            principal_kind="user", principal_id=pid, issued_ms=int(issued),
                            types=json.dumps(sorted(types)), platforms="{}")


async def _rows(**where) -> list:
    async with get_session() as s:
        stmt = select(PushSubscription)
        for k, v in where.items():
            stmt = stmt.where(getattr(PushSubscription, k) == v)
        return (await s.execute(stmt)).scalars().all()


async def _sent(sub_id) -> list:
    async with get_session() as s:
        return (await s.execute(select(PushSent.tag).where(PushSent.sub_id == sub_id))).scalars().all()


def dm(mid, tip=False, fan=4242):
    m = {"id": mid, "fromUser": {"id": fan, "name": "Tom"}, "toUser": {"id": int(A)}, "text": f"msg {mid}"}
    if tip:
        m.update(isTip=True, tipAmount=5)
    return {"api2_chat_message": m, "__account_id": A}


def purchase(nid, fan=4242):
    return {"purchase_notified": {"notif_id": str(nid), "fan_id": fan, "message_id": 1, "amount_cents": 1500,
                                  "created_at": None, "name": "Tom"}, "__account_id": A}


def test_front_door_key_gates_registration_and_key_report():
    async def go():
        _key_off()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        g = Google(key)
        await _boot(g)
        r = await _put(OWNER_A, _phone_body())
        assert r.status_code == 400 and "fcm push is not configured" in r.text, r.text
        assert await _rows() == [] and not push_send._subs
        _install(key=key)
        r = await _get_key(OWNER_A)
        assert r.status_code == 200 and r.json()["native"]["fcm"] is True is push_fcm.enabled(), r.text
        r = await _put(OWNER_A, _phone_body())
        assert r.status_code == 200, r.text
        assert [x.endpoint for x in await _rows(id=r.json()["id"])] == [f"native:fcm:{BRAND}:{PHONE}"]
        before = [(x.id, x.types, x.updated_at) for x in await _rows()]
        _key_off()
        r = await _get_key(OWNER_A)
        assert r.status_code == 200 and r.json()["native"]["fcm"] is False, r.text
        r = await _put(OWNER_A, _phone_body(types=["message", "tip"]))
        assert r.status_code == 400 and "fcm push is not configured" in r.text, r.text
        assert [(x.id, x.types, x.updated_at) for x in await _rows()] == before
        await push_send.stop()
    asyncio.run(go())


def test_front_door_dm_one_request_replay_none_unsubscribed_none():
    async def go():
        g = Google(_install())
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body(types=("message",)))).json()["id"]
        await events.handle_event(dm(801))
        await _settle(lambda: len(g.sends) == 1)
        assert len(g.sends) == 1, len(g.sends)
        assert await _sent(sid) == []
        msg = _body(g.sends[0])["message"]
        assert msg["token"] == PHONE
        assert msg["data"]["href"] == f"/messages-pro/{A}/4242?fanTab=Tom", msg["data"]
        assert msg["data"]["tag"] == f"{A}:m801" and msg["data"]["type"] == "message"
        assert msg["data"]["sid"] == sid, msg["data"]
        assert msg["android"]["priority"] == "HIGH" and msg["android"]["notification"]["channel_id"] == "activity"
        await events.handle_event(dm(801))
        await _settle()
        assert len(g.sends) == 1, "a replayed DM was pushed twice"
        assert (await _put(OWNER_A, _phone_body(types=("message", "tip"), token=TIPPER))).status_code == 200
        await events.handle_event(dm(802, tip=True))
        await _settle()
        assert [_to(r) for r in g.sends[1:]] == [(TIPPER, f"{A}:m802")], [_to(r) for r in g.sends]
        await events.handle_event(dm(803))
        await _settle()
        assert sorted(_to(r) for r in g.sends[2:]) == sorted([(PHONE, f"{A}:m803"), (TIPPER, f"{A}:m803")])
        assert push_send.stats()["native"]["fcm"] == {"sent": 4, "failed": 0, "pruned": 0}, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_purchase_leaves_push_sent_row():
    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(
            400 if n == 1 else 200, json={"name": "projects/p/messages/1"}))
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body(types=("purchases",)))).json()["id"]
        await events.handle_event(purchase(9300))
        await _settle(lambda: len(g.sends) == 1)
        assert await _sent(sid) == [], await _sent(sid)
        await events.handle_event(purchase(9301))
        await _settle(lambda: len(g.sends) == 2)
        assert len(g.sends) == 2 and await _sent(sid) == [f"{A}:9301"], (len(g.sends), await _sent(sid))
        await push_send.stop()
    asyncio.run(go())


def test_front_door_unregistered_prunes_db_and_cache():
    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(200, json={"name": "projects/p/messages/1"})
                   if _to(req)[0] == TIPPER else httpx.Response(
                       404, json={"error": {"code": 404, "details": [{"errorCode": "UNREGISTERED"}]}}))
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        other = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
        keep = (await _put(other, _phone_body(token=TIPPER))).json()["id"]
        await events.handle_event(dm(811))
        await _settle(lambda: sid not in push_send._subs and len(g.sends) == 2)
        assert len(g.sends) == 2 and await _rows(id=sid) == [] and sid not in push_send._subs
        assert [x.id for x in await _rows(id=keep)] == [keep] and keep in push_send._subs
        assert push_send.stats()["native"]["fcm"] == {"sent": 1, "failed": 0, "pruned": 1}, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_bare_and_not_found_404_keep_db_and_cache():
    bodies = [{}, {"error": {"code": 404, "status": "NOT_FOUND", "details": [{"errorCode": "NOT_FOUND"}]}}]

    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(404, json=bodies[n - 1]))
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        await events.handle_event(dm(812))
        await _settle(lambda: len(g.sends) == 1)
        await events.handle_event(dm(813))
        await _settle(lambda: len(g.sends) == 2)
        assert [_to(r) for r in g.sends] == [(PHONE, f"{A}:m812"), (PHONE, f"{A}:m813")], [_to(r) for r in g.sends]
        assert [x.id for x in await _rows(id=sid)] == [sid] and sid in push_send._subs
        assert push_send.stats()["native"]["fcm"] == {"sent": 0, "failed": 2, "pruned": 0}, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_logout_removes_fcm_row():
    async def go():
        g = Google(_install())
        await _boot(g)
        phone = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
        sid = (await _put(phone, _phone_body())).json()["id"]
        await asyncio.sleep(0.01)
        other = await asyncio.to_thread(fx.login_owner, "agency_a_owner")
        keep = (await _put(other, _phone_body(token=TIPPER))).json()["id"]
        assert await _rows(id=sid) and sid in push_send._subs and keep != sid
        assert (await asyncio.to_thread(phone.post, "/auth/logout")).status_code == 200
        assert await _rows(id=sid) == [] and sid not in push_send._subs
        assert [x.id for x in await _rows(id=keep)] == [keep] and keep in push_send._subs
        await push_send.stop()
    asyncio.run(go())


class _SleepLog:
    def __init__(self):
        self.slept: list[float] = []

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def sleep(self, delay, *a, **kw):
        self.slept.append(delay)
        await asyncio.sleep(0)


def test_front_door_429_retry_after_zero_retried_once_then_delivered():
    async def go():
        g = Google(_install(), fcm=lambda n, req: httpx.Response(429, headers={"Retry-After": "0"}, json={})
                   if n == 1 else httpx.Response(200, json={}))
        await _boot(g)
        assert (await _put(OWNER_A, _phone_body())).status_code == 200
        log = _SleepLog()
        with mock.patch.object(push_send, "asyncio", log):
            await events.handle_event(dm(821))
            await _settle(lambda: len(g.sends) == 2)
        assert len(g.sends) == 2 and log.slept == [0.0], (len(g.sends), log.slept)
        assert [_to(r) for r in g.sends] == [(PHONE, f"{A}:m821")] * 2, [_to(r) for r in g.sends]
        st = push_send.stats()
        assert st["retries"] == 1 and st["native"]["fcm"] == {"sent": 1, "failed": 0, "pruned": 0}, st
        await push_send.stop()
    asyncio.run(go())


def test_front_door_no_key_file_sends_nothing_and_keeps_row():
    async def go():
        _key_off()
        g = Google(rsa.generate_private_key(public_exponent=65537, key_size=2048))
        row = _phone_row(OWNER_A)
        await _boot(g, [row])
        r = await _get_key(OWNER_A)
        assert r.status_code == 200 and r.json()["native"]["fcm"] is False, r.text
        await events.handle_event(dm(831))
        await _settle()
        assert g.hits == [], g.hits
        assert [x.id for x in await _rows()] == [row.id] and row.id in push_send._subs
        assert push_send.stats()["off_native"] == 1, push_send.stats()
        await push_send.stop()
    asyncio.run(go())


def test_front_door_hot_key_install_on_vapid_off_relay():
    saved = push_send._vapid

    async def go():
        _key_off()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        g = Google(key)
        row = _phone_row(OWNER_A)
        push_send._vapid = None
        await _boot(g, [row], {"VAPID_PRIVATE_KEY": "not-a-key"})
        assert "VAPID key unusable" in (push_send.disabled() or ""), push_send.disabled()
        r = await _get_key(OWNER_A)
        assert r.status_code == 503, r.text
        await events.handle_event(dm(841))
        await _settle()
        assert g.hits == [] and push_send.stats()["off_native"] == 1, g.hits
        _install(key=key)
        r = await _get_key(OWNER_A)
        assert r.status_code == 200, r.text
        assert r.json()["key"] is None and r.json()["native"]["fcm"] is True, r.json()
        await events.handle_event(dm(842))
        await _settle(lambda: len(g.sends) == 1)
        assert [_to(r) for r in g.sends] == [(PHONE, f"{A}:m842")], [_to(r) for r in g.sends]
        assert [x.id for x in await _rows()] == [row.id] and row.id in push_send._subs
        await push_send.stop()
    try:
        asyncio.run(go())
    finally:
        push_send._vapid = saved
        push_send._disabled = None


def test_front_door_rebind_during_mint_sends_nothing():
    async def go():
        g = Google(_install())
        g.entered, g.gate = asyncio.Event(), asyncio.Event()
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        await events.handle_event(dm(851))
        await asyncio.wait_for(g.entered.wait(), 3)
        r = await _put(CHATTER_A, _phone_body())
        assert r.status_code == 200 and r.json()["id"] == sid, r.text
        g.gate.set()
        await _settle(lambda: len(g.mints) == 1)
        assert g.sends == [], "the old owner's notice reached the rebound device"
        st = push_send.stats()
        assert st["skipped"] == 1 and st["retries"] == 0 and st["native"]["fcm"] == {
            "sent": 0, "failed": 0, "pruned": 0}, st
        assert [x.principal_kind for x in await _rows(id=sid)] == ["chatter"]
        await push_send.stop()
    asyncio.run(go())


def test_send_test_rebind_during_mint_is_gone():
    async def go():
        g = Google(_install())
        g.entered, g.gate = asyncio.Event(), asyncio.Event()
        await _boot(g)
        sid = (await _put(OWNER_A, _phone_body())).json()["id"]
        sub = push_send._subs[sid]
        t = asyncio.create_task(push_send.send_test(sid, 0, sub.kind, sub.principal_id))
        await asyncio.wait_for(g.entered.wait(), 3)
        assert (await _put(CHATTER_A, _phone_body())).json()["id"] == sid
        g.gate.set()
        assert await t == {"status": None, "reason": "subscription gone"}
        assert g.sends == [], "the old owner's test reached the rebound device"
        await push_send.stop()
    asyncio.run(go())


def test_front_door_one_fcm_token_one_binding_across_topics():
    other = "com.example.app"
    lookalike = "aB:" + PHONE

    async def go():
        g = Google(_install())
        await _boot(g)
        old = (await _put(OWNER_A, _phone_body())).json()["id"]
        r = await _put(CHATTER_A, {**_phone_body(), "topic": other})
        assert r.status_code == 200, r.text
        new = r.json()["id"]
        rows = [(x.id, x.endpoint, x.principal_kind) for x in await _rows()]
        assert rows == [(new, f"native:fcm:{other}:{PHONE}", "chatter")], rows
        assert old not in push_send._subs and new in push_send._subs
        keep = (await _put(OWNER_A, _phone_body(token=lookalike))).json()["id"]
        assert (await _put(CHATTER_A, {**_phone_body(), "topic": other})).json()["id"] == new
        assert sorted(x.id for x in await _rows()) == sorted([new, keep]) and keep in push_send._subs
        await push_send.stop()
    with mock.patch.object(push_native, "TOPICS", push_native.TOPICS | {other}):
        asyncio.run(go())


def test_zz_logs_hold_no_secrets():
    assert SECRETS
    assert any(ln.startswith("of-relay.push WARNING FCM token") for ln in LOGS.lines), "push logger never reached LOGS"
    text = "\n".join(LOGS.lines)
    for s in SECRETS:
        assert s not in text, f"secret leaked into logs: {s[:12]}…"
    assert "PRIVATE KEY" not in text and "Bearer" not in text and DEVICE[:40] not in text
    assert not [ln for ln in LOGS.lines if ln.startswith("of-relay") and (PHONE[:40] in ln or TIPPER[:40] in ln)]


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {name}: {e}")
    sys.exit(1 if fails else 0)
