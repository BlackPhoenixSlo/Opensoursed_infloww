#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402  (first: temp DB)

import asyncio  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
import atexit  # noqa: E402
import base64  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

CFG = Path(tempfile.mkdtemp(prefix="apns_test_")) / "apns.json"
os.environ["APNS_CONFIG_FILE"] = str(CFG)
atexit.register(shutil.rmtree, CFG.parent, True)
os.environ.setdefault("VAPID_SUBJECT", "mailto:push-test@example.com")

import h2  # noqa: E402,F401  (fail loudly, never skip, when h2 is absent)
import httpx  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature  # noqa: E402

from sqlalchemy import delete, select  # noqa: E402

_harness.bootstrap()
import _agency_fixtures as fx  # noqa: E402
import accounts as registry  # noqa: E402
import events  # noqa: E402
import push_apns  # noqa: E402
import push_api  # noqa: E402
import push_native  # noqa: E402
import push_notice as pn  # noqa: E402
import push_scope  # noqa: E402
import push_send  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import PushSent, PushSubscription  # noqa: E402

TOKEN = "ab" * 32
TOPIC = "com.inflowwww.app"
_mtime = [1_700_000_000]


def _pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def write_cfg(key=None, key_id="KEY1234567", team_id="TEAM123456", raw=None):
    key = key or ec.generate_private_key(ec.SECP256R1())
    CFG.write_text(raw if raw is not None else json.dumps({"key_id": key_id, "team_id": team_id, "key_p8": _pem(key)}))
    _mtime[0] += 10
    os.utime(CFG, (_mtime[0], _mtime[0]))
    return key


def drop_cfg():
    with contextlib.suppress(FileNotFoundError):
        CFG.unlink()


def test_config_missing_valid_swapped_corrupt_and_no_h2():
    drop_cfg()
    assert push_apns.enabled() is False
    write_cfg()
    assert push_apns.enabled() is True, "a file that appears later turns APNs on without restart"
    ids = {"key_id": "KEY1234567", "team_id": "TEAM123456"}
    p256 = _pem(ec.generate_private_key(ec.SECP256R1()))
    for raw in ("{not json", "[]", json.dumps(ids),
                json.dumps({**ids, "key_p8": p256.splitlines()[0] + "\nnope\n"}),
                json.dumps({**ids, "key_id": "", "key_p8": p256}),
                json.dumps({**ids, "key_p8": _pem(ec.generate_private_key(ec.SECP384R1()))}),
                json.dumps({**ids, "key_p8": _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))}),
                json.dumps({**ids, "key_id": "K", "key_p8": p256}),
                json.dumps({**ids, "team_id": "T", "key_p8": p256}),
                json.dumps({**ids, "key_id": "KEY123456", "key_p8": p256}),
                json.dumps({**ids, "team_id": "TEAM1234567", "key_p8": p256}),
                json.dumps({**ids, "key_id": "key1234567", "key_p8": p256}),
                json.dumps({**ids, "team_id": "TEAM-23456", "key_p8": p256}),
                "[" * 100_000):
        write_cfg(raw=raw)
        assert push_apns.enabled() is False, raw[:80]
    write_cfg(raw=json.dumps({**ids, "key_p8": p256}))
    assert push_apns.enabled() is True, "10-character A-Z 0-9 ids are on"
    write_cfg()
    assert push_apns.enabled() is True
    before = CFG.stat()
    CFG.chmod(0)
    try:
        assert CFG.stat().st_mtime_ns == before.st_mtime_ns and CFG.stat().st_size == before.st_size
        unreadable = mock.patch.object(Path, "read_text", side_effect=PermissionError) if os.geteuid() == 0 \
            else contextlib.nullcontext()
        with unreadable:
            assert push_apns.enabled() is False, "a permission-only change makes the file unreadable: off"
    finally:
        CFG.chmod(0o600)
    write_cfg()
    with mock.patch.dict(sys.modules, {"h2": None}):
        write_cfg()
        assert push_apns.enabled() is False, "no h2, no APNs"
    write_cfg()
    assert push_apns.enabled() is True
    drop_cfg()
    assert push_apns.enabled() is False


def test_fifo_at_config_path_is_off_without_reading():
    drop_cfg()
    os.mkfifo(CFG)
    got = []
    t = threading.Thread(target=lambda: got.append(push_apns.enabled()), daemon=True)
    try:
        t.start()
        t.join(2.0)
        stuck = t.is_alive()
        if stuck:
            os.close(os.open(CFG, os.O_WRONLY | os.O_NONBLOCK))
            t.join(2.0)
        assert not stuck and got == [False], "a FIFO is never read: off at once"
    finally:
        drop_cfg()


def test_off_is_logged_once_per_file_version():
    records = []
    h = __import__("logging").Handler()
    h.emit = records.append
    push_apns.log.addHandler(h)
    try:
        write_cfg(raw="{broken")
        for _ in range(5):
            push_apns.enabled()
        assert len([r for r in records if "APNs" in r.getMessage()]) == 1, [r.getMessage() for r in records]
        write_cfg(raw="{broken again")
        push_apns.enabled()
        assert len([r for r in records if "APNs" in r.getMessage()]) == 2
        write_cfg(raw="[" * 100_000)
        for _ in range(5):
            assert push_apns.enabled() is False
        assert len([r for r in records if "APNs" in r.getMessage()]) == 3, [r.getMessage() for r in records]
        with mock.patch.dict(sys.modules, {"h2": None}):
            write_cfg()
            for _ in range(5):
                assert push_apns.enabled() is False
        msgs = [r.getMessage() for r in records if "APNs" in r.getMessage()]
        assert len(msgs) == 4 and "h2" in msgs[-1], msgs
        assert not any("PRIVATE" in r.getMessage() for r in records)
    finally:
        push_apns.log.removeHandler(h)
        drop_cfg()


ACCOUNT = "800000260"
DM = pn.Notice("m77", ACCOUNT, "message", "Tom", "hi there", f"/messages-pro/{ACCOUNT}/4242?fanTab=Tom", "message")
TEST = pn.Notice("test-0123456789ab", "", "test", "Brand test", "Push works with the app closed.", "/", "test")
UNUSED = object()


PROD = "api.push.apple.com"
SANDBOX = "api.sandbox.push.apple.com"


@contextlib.contextmanager
def apple(*answers, sandbox=()):
    seen = types.SimpleNamespace(reqs=[], kwargs=[], closed=0)
    queues = {PROD: list(answers), SANDBOX: list(sandbox)}

    def handler(req):
        seen.reqs.append(req)
        queue = queues[req.url.host]
        a = queue.pop(0) if queue else (200, None, {})
        if isinstance(a, Exception):
            raise a
        status, reason, headers, *extra = a
        return httpx.Response(status, json={"reason": reason, **(extra[0] if extra else {})} if reason else None,
                              headers=headers)
    real = httpx.AsyncClient

    def make(**kw):
        seen.kwargs.append(kw)
        c = real(transport=httpx.MockTransport(handler), **kw)
        close = c.aclose

        async def counted():
            seen.closed += 1
            await close()
        c.aclose = counted
        return c
    with mock.patch.object(httpx, "AsyncClient", make):
        yield seen


def send(n=DM, token=TOKEN, topic=TOPIC):
    async def go():
        try:
            return await push_apns.send(token, topic, pn.payload(n), pn.urgency(n), UNUSED)
        finally:
            await push_apns.aclose()
    return asyncio.run(go())


def test_unconfigured_key_is_permanent_failure_without_http():
    drop_cfg()
    with apple() as seen:
        expected = push_apns.pd.Sent(401, note="apns push is not configured on this relay")
        assert send() == expected
        write_cfg(raw="{broken")
        assert send() == expected
        assert not seen.kwargs and not seen.reqs


def test_device_token_is_redacted_from_httpx_logs():
    write_cfg()
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())
    log = logging.getLogger("httpx")
    level = log.level
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        with apple((400, "BadDeviceToken", {})):
            assert send().status == 200
    finally:
        log.removeHandler(handler)
        log.setLevel(level)
    text = "\n".join(lines)
    assert "api.push.apple.com/3/device/" in text
    assert "api.sandbox.push.apple.com/3/device/" in text
    assert TOKEN not in text


def sends(*notices):
    async def go():
        try:
            return [await push_apns.send(TOKEN, TOPIC, pn.payload(n), pn.urgency(n), UNUSED) for n in notices]
        finally:
            await push_apns.aclose()
    return asyncio.run(go())


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def jwt_of(req, key) -> tuple[dict, dict]:
    scheme, _, token = req.headers["authorization"].partition(" ")
    assert scheme == "bearer", req.headers["authorization"]
    h, c, sig = token.split(".")
    raw = b64d(sig)
    assert len(raw) == 64, "ES256 JWS signature is raw r||s"
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))
    return json.loads(b64d(h)), json.loads(b64d(c))


def test_request_headers_path_and_payload_with_account():
    key = write_cfg(key_id="ABC123DEFG", team_id="DEF123GHIJ")
    with apple() as seen, mock.patch("time.time", lambda: 1_800_000_000.5):
        assert send().status == 200
    (req,) = seen.reqs
    assert req.method == "POST" and str(req.url) == f"https://api.push.apple.com/3/device/{TOKEN}", req.url
    hdr, claims = jwt_of(req, key)
    assert hdr == {"alg": "ES256", "kid": "ABC123DEFG"} and claims == {"iss": "DEF123GHIJ", "iat": 1_800_000_000}
    assert req.headers["apns-topic"] == TOPIC and req.headers["apns-push-type"] == "alert"
    assert req.headers["apns-priority"] == "10"
    assert req.headers["apns-expiration"] == str(1_800_000_000 + 14400)
    assert req.headers["apns-collapse-id"] == f"{ACCOUNT}:m77"
    assert json.loads(req.content) == {
        "aps": {"alert": {"title": "Tom", "body": "hi there"}, "sound": "default", "thread-id": ACCOUNT},
        "v": 1, "tag": f"{ACCOUNT}:m77", "href": f"/messages-pro/{ACCOUNT}/4242?fanTab=Tom", "type": "message",
        "account_id": ACCOUNT}


def test_each_registered_topic_goes_on_the_wire():
    write_cfg()
    for topic in sorted(push_native.TOPICS):
        with apple() as seen:
            assert send(topic=topic).status == 200
        (req,) = seen.reqs
        assert req.headers["apns-topic"] == topic, (topic, req.headers["apns-topic"])


def test_default_secrets_file_when_env_unset():
    write_cfg()
    with mock.patch.dict(os.environ, {"APNS_CONFIG_FILE": ""}), mock.patch.object(push_apns, "_DEFAULT_CONFIG", CFG):
        assert push_apns.enabled()
    with mock.patch.dict(os.environ, {"APNS_CONFIG_FILE": ""}), \
            mock.patch.object(push_apns, "_DEFAULT_CONFIG", CFG.parent / "absent.json"):
        assert not push_apns.enabled()


def test_test_push_payload_has_no_account():
    write_cfg()
    with apple() as seen:
        assert send(TEST).status == 200
    body = json.loads(seen.reqs[0].content)
    assert body == {"aps": {"alert": {"title": "Brand test", "body": "Push works with the app closed."},
                            "sound": "default"},
                    "v": 1, "tag": "test-0123456789ab", "href": "/", "type": "test"}, body


def test_sid_goes_on_the_wire_so_the_app_can_tell_its_servers_apart():
    write_cfg()

    async def go():
        try:
            return await push_apns.send(TOKEN, TOPIC, {**pn.payload(DM), "sid": "ab12"}, "normal", UNUSED)
        finally:
            await push_apns.aclose()
    with apple() as seen:
        assert asyncio.run(go()).status == 200
    assert json.loads(seen.reqs[0].content)["sid"] == "ab12"


def test_closed_fence_sends_nothing_not_even_the_sandbox_retry():
    write_cfg()
    token = "c" * 64

    async def go(fence):
        try:
            return await push_native.send("apns", TOPIC, token, pn.payload(DM), "normal", UNUSED, fence)
        finally:
            await push_apns.aclose()
    with apple() as seen:
        assert asyncio.run(go(lambda: False)).status is None
    assert seen.reqs == []
    gate = iter([True, False])
    with apple((400, "BadDeviceToken", {})) as seen:
        assert asyncio.run(go(lambda: next(gate))).status is None
    assert [r.url.host for r in seen.reqs] == [PROD]


def test_collapse_id_short_and_long():
    write_cfg()
    fits, long_, accented, accented_long = "7" * 64, "7" * 65, "é" * 32, "é" * 33
    with apple() as seen:
        sends(*(pn.Notice(t, "", None, "t", "b", None) for t in ("x", fits, long_, accented, accented_long)))
    ids = [dict(r.headers.raw)[b"apns-collapse-id"] for r in seen.reqs]
    assert ids[0] == b"x" and ids[1] == fits.encode()
    assert ids[2] == b"bf23657e7cbc51ba2daa9fa6600c609619dc2010", ids[2]
    assert ids[3] == accented.encode("utf-8"), "64 UTF-8 bytes fit as-is"
    assert ids[4] == b"089b6d6474dd3ccf92f3d43cc7911551684a76df", ids[4]


def test_lone_surrogate_becomes_question_mark_like_web_push():
    write_cfg()
    n = pn.Notice("m5", ACCOUNT, "message", "Tom\ud83d", "hi \udc00there", None, "message")
    with apple() as seen:
        assert send(n).status == 200
    (req,) = seen.reqs
    assert json.loads(req.content)["aps"]["alert"] == {"title": "Tom?", "body": "hi ?there"}, req.content


def test_worst_case_payload_shortens_body_to_fit():
    write_cfg()
    fire = "\U0001F525"
    n = pn.Notice("9" * 2900, ACCOUNT, "message", fire * 500, fire * 500, "/m/" + fire * 600, "message")
    with apple() as seen:
        assert send(n).status == 200
    (req,) = seen.reqs
    assert len(req.content) <= 4096, len(req.content)
    body = json.loads(req.content)
    assert body["aps"]["alert"]["title"] == pn.payload(n)["title"] and body["tag"] == f"{ACCOUNT}:{'9' * 2900}"
    assert 0 < len(body["aps"]["alert"]["body"]) < pn.BODY_MAX, len(body["aps"]["alert"]["body"])


def test_payload_over_limit_with_empty_body_fails_without_request():
    write_cfg()
    n = pn.Notice("m" + "4" * 4200, ACCOUNT, "message", "Tom", "hi", None, "message")
    with apple() as seen:
        assert send(n).status == 400
    assert seen.reqs == []


OUTCOMES = [
        ((200, None, {}), (200, None)),
        ((201, None, {}), (200, None)),
        ((204, None, {}), (200, None)),
        ((410, "Unregistered", {}), (410, None)),
        ((410, None, {}), (410, None)),
        ((410, "SomethingNew", {}), (410, None)),
        ((410, "ExpiredToken", {}), (410, None)),
        ((400, "BadDeviceToken", {}), (410, None)),
        ((400, "DeviceTokenNotForTopic", {}), (410, None)),
        ((403, "ExpiredProviderToken", {}), (503, None)),
        ((403, "InvalidProviderToken", {}), (401, None)),
        ((429, "TooManyRequests", {"retry-after": "120"}), (429, "120")),
        ((429, "TooManyRequests", {}), (429, None)),
        ((500, "InternalServerError", {}), (503, None)),
        ((503, "ServiceUnavailable", {}), (503, None)),
        ((404, "BadPath", {}), (400, None)),
        ((413, "PayloadTooLarge", {}), (400, None)),
        ((400, "BadTopic", {}), (400, None)),
        ((400, None, {}), (400, None)),
        (httpx.ConnectError("refused"), (None, None)),
        (httpx.ReadTimeout("slow"), (None, None)),
]
BAD_TOKEN = (400, "BadDeviceToken", {})


def hosts(seen) -> list[str]:
    return [r.url.host for r in seen.reqs]


def test_outcome_table():
    write_cfg()
    for answer, want in OUTCOMES:
        if answer == BAD_TOKEN:
            continue
        with apple(answer) as seen:
            got = send()
        assert (got.status, got.retry_after) == want and hosts(seen) == [PROD], (answer, got, want, hosts(seen))


def test_sandbox_answer_after_production_bad_device_token_is_mapped_on_its_own():
    for answer, want in OUTCOMES:
        key = write_cfg()
        with apple(BAD_TOKEN, sandbox=[answer]) as seen:
            got = send()
        assert (got.status, got.retry_after) == want and hosts(seen) == [PROD, SANDBOX], (answer, got, want, hosts(seen))
        a, b = seen.reqs
        assert a.headers["authorization"] == b.headers["authorization"] and kid(b) == "KEY1234567"
        jwt_of(b, key)
        assert b.url.path == f"/3/device/{TOKEN}" and b.content == a.content
        assert b.headers["apns-topic"] == TOPIC and b.headers["apns-collapse-id"] == f"{ACCOUNT}:m77"


def test_only_bad_device_token_from_both_environments_prunes():
    write_cfg()
    with apple(BAD_TOKEN, BAD_TOKEN, BAD_TOKEN, BAD_TOKEN, BAD_TOKEN, BAD_TOKEN,
               sandbox=[(503, "ServiceUnavailable", {}), (403, "InvalidProviderToken", {}),
                        (429, "TooManyRequests", {"retry-after": "30"}), httpx.ConnectError("refused"),
                        (403, "ExpiredProviderToken", {}), BAD_TOKEN]) as seen:
        got = sends(DM, DM, DM, DM, DM, DM)
    assert [(g.status, g.retry_after) for g in got] == [(503, None), (401, None), (429, "30"), (None, None), (503, None), (410, None)], got
    assert hosts(seen) == [PROD, SANDBOX] * 6, hosts(seen)
    auth = [r.headers["authorization"] for r in seen.reqs]
    assert len(set(auth[:10])) == 1 and auth[10] == auth[11] != auth[9], "sandbox ExpiredProviderToken mints anew"


def test_sandbox_accepted_token_goes_straight_to_sandbox_and_its_bad_device_token_is_final():
    write_cfg()
    other = "cd" * 32
    with apple(BAD_TOKEN, sandbox=[(200, None, {})]) as seen:
        assert send().status == 200
    assert hosts(seen) == [PROD, SANDBOX]
    with apple(sandbox=[(200, None, {}), (503, "ServiceUnavailable", {})]) as seen:
        assert [g.status for g in sends(DM, DM)] == [200, 503]
        assert send(token=other).status == 200
    assert hosts(seen) == [SANDBOX, SANDBOX, PROD], "a remembered token never asks production again"
    with apple(sandbox=[BAD_TOKEN]) as seen:
        assert send().status == 410
    assert hosts(seen) == [SANDBOX], "one-way: no production retry for a remembered sandbox token"


def test_key_identity_change_forgets_sandbox_tokens_and_a_touch_keeps_them():
    key = write_cfg()
    with apple(BAD_TOKEN, sandbox=[(200, None, {})]):
        assert send().status == 200
    _mtime[0] += 60
    os.utime(CFG, (_mtime[0], _mtime[0]))
    CFG.chmod(0o640)
    try:
        assert push_apns.enabled() is True
        with apple() as seen:
            assert send().status == 200
        assert hosts(seen) == [SANDBOX], "same key: still remembered"
    finally:
        CFG.chmod(0o600)
    new_ids = {"key_id": "NEWKEY0002", "team_id": "NEWTEAM002"}
    for change in ({"key": key, "key_id": "NEWKEY0002"}, {"key": key, **new_ids}, new_ids):
        write_cfg(**change)
        with apple(sandbox=[(200, None, {})]) as seen:
            assert send().status == 200
        assert hosts(seen) == [PROD], (change, hosts(seen))
        with apple(BAD_TOKEN, sandbox=[(200, None, {})]):
            assert send().status == 200
    write_cfg(key=key)
    with apple(BAD_TOKEN, sandbox=[(200, None, {})]):
        assert send().status == 200
    write_cfg()
    assert push_apns.enabled() is True
    write_cfg(key=key)
    with apple(sandbox=[(200, None, {})]) as seen:
        assert send().status == 200
    assert hosts(seen) == [PROD], "rollback to an earlier key is a change too"


def test_jwt_reused_50_minutes_then_minted_and_after_expired_provider_token():
    key = write_cfg()
    clock = [2_000_000_000.0]
    with apple((200, None, {}), (200, None, {}), (200, None, {}), (403, "ExpiredProviderToken", {}),
               (200, None, {}), (200, None, {})) as seen, mock.patch("time.time", lambda: clock[0]):
        async def go():
            out = []
            try:
                for step in (0, 49 * 60, 60, 0, 0, 0):
                    clock[0] += step
                    out.append(await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED))
            finally:
                await push_apns.aclose()
            return out
        out = asyncio.run(go())
    assert [o.status for o in out] == [200, 200, 200, 503, 200, 200], out
    iats = [jwt_of(r, key)[1]["iat"] for r in seen.reqs]
    t0 = 2_000_000_000
    assert iats == [t0, t0, t0 + 50 * 60, t0 + 50 * 60, t0 + 50 * 60, t0 + 50 * 60], iats
    tokens = [r.headers["authorization"] for r in seen.reqs]
    assert tokens[0] == tokens[1] != tokens[2] == tokens[3] != tokens[4] == tokens[5], "new JWT after ExpiredProviderToken"


def test_touched_key_file_keeps_the_jwt_and_the_connection():
    write_cfg()
    with apple() as seen:
        async def go():
            try:
                await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
                _mtime[0] += 60
                os.utime(CFG, (_mtime[0], _mtime[0]))
                CFG.chmod(0o640)
                await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            finally:
                CFG.chmod(0o600)
                await push_apns.aclose()
        asyncio.run(go())
    a, b = (r.headers["authorization"] for r in seen.reqs)
    assert a == b, "same key, same JWT: Apple limits provider token refreshes"
    assert len(seen.kwargs) == 1 and seen.closed == 1, (len(seen.kwargs), seen.closed)


def test_swapped_key_file_sends_new_kid_on_next_send():
    write_cfg(key_id="OLDKEY0001")
    new = ec.generate_private_key(ec.SECP256R1())
    with apple() as seen:
        async def go():
            try:
                await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
                write_cfg(key=new, key_id="NEWKEY0002")
                await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            finally:
                await push_apns.aclose()
        asyncio.run(go())
    assert json.loads(b64d(seen.reqs[0].headers["authorization"].split()[1].split(".")[0]))["kid"] == "OLDKEY0001"
    assert jwt_of(seen.reqs[1], new)[0]["kid"] == "NEWKEY0002"


def test_new_key_gets_a_fresh_connection_and_closes_the_old():
    write_cfg(key_id="OLDKEY0001")
    with apple() as seen:
        async def go():
            try:
                await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
                write_cfg(key_id="NEWKEY0002")
                await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
                return len(seen.kwargs), seen.closed
            finally:
                await push_apns.aclose()
        assert asyncio.run(go()) == (2, 1), "Apple binds a connection to the first key's team"
    assert seen.closed == 2


def kid(req) -> str:
    return json.loads(b64d(req.headers["authorization"].split()[1].split(".")[0]))["kid"]


def test_key_swap_seen_by_enabled_while_minting_never_caches_the_old_jwt():
    write_cfg(key_id="OLDKEY0001")
    new = ec.generate_private_key(ec.SECP256R1())
    real_mint = push_apns._mint

    def swap_then_mint(cfg, now):
        if cfg.key_id == "OLDKEY0001":
            write_cfg(key=new, key_id="NEWKEY0002")
            assert push_apns.enabled() is True
        return real_mint(cfg, now)
    with apple() as seen, mock.patch.object(push_apns, "_mint", swap_then_mint):
        sends(DM, DM, DM)
    assert [kid(r) for r in seen.reqs] == ["OLDKEY0001", "NEWKEY0002", "NEWKEY0002"]
    jwt_of(seen.reqs[1], new)
    assert seen.reqs[2].headers["authorization"] == seen.reqs[1].headers["authorization"]


def test_file_swapped_during_read_is_not_used_until_read_whole():
    write_cfg(key_id="OLDKEY0001")
    assert push_apns.enabled() is True
    write_cfg(key_id="MIDKEY0001")
    new = ec.generate_private_key(ec.SECP256R1())
    real_read = Path.read_text
    swapped = []

    def swap_mid_read(self, *a, **kw):
        text = real_read(self, *a, **kw)
        if not swapped:
            swapped.append(1)
            write_cfg(key=new, key_id="NEWKEY0002")
        return text
    with apple() as seen, mock.patch.object(Path, "read_text", swap_mid_read):
        sends(DM, DM, DM)
    assert swapped and [kid(r) for r in seen.reqs] == ["OLDKEY0001", "NEWKEY0002", "NEWKEY0002"]
    jwt_of(seen.reqs[2], new)


def test_overlapping_key_swaps_send_each_jwt_on_its_own_connection():
    write_cfg(key_id="ROTATEA001")
    per_client: list[list[str]] = []
    real = httpx.AsyncClient

    def make(**kw):
        got: list[str] = []
        per_client.append(got)

        def handler(req):
            got.append(kid(req))
            return httpx.Response(200)
        c = real(transport=httpx.MockTransport(handler), **kw)
        close = c.aclose

        async def slow_close():
            await asyncio.sleep(0.01)
            await close()
        c.aclose = slow_close
        return c

    def go_send():
        return push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)

    async def go():
        try:
            await go_send()
            write_cfg(key_id="ROTATEB001")
            tb = asyncio.create_task(go_send())
            await asyncio.sleep(0)
            write_cfg(key_id="ROTATEC001")
            tc = asyncio.create_task(go_send())
            return await asyncio.gather(tb, tc)
        finally:
            await push_apns.aclose()
    with mock.patch.object(httpx, "AsyncClient", make):
        results = asyncio.run(go())
    assert [r.status for r in results] == [200, 200], results
    assert per_client == [["ROTATEA001"], ["ROTATEB001"], ["ROTATEC001"]], per_client


def test_key_rotation_keeps_in_flight_connection_open():
    write_cfg(key_id="ROTATEA001")
    real = httpx.AsyncClient
    clients = []

    async def go():
        entered, release = asyncio.Event(), asyncio.Event()

        def make(**kw):
            async def handler(req):
                if kid(req) == "ROTATEA001":
                    entered.set()
                    await release.wait()
                    assert not client.is_closed
                return httpx.Response(200)
            client = real(transport=httpx.MockTransport(handler), **kw)
            clients.append(client)
            return client

        with mock.patch.object(httpx, "AsyncClient", make):
            old = asyncio.create_task(push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                write_cfg(key_id="ROTATEB001")
                assert (await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)).status == 200
            finally:
                release.set()
                try:
                    assert (await old).status == 200
                finally:
                    await push_apns.aclose()
        assert len(clients) == 2 and all(c.is_closed for c in clients)

    asyncio.run(go())


def test_own_http2_client_closed_by_aclose_and_rebuilt_on_restart():
    write_cfg()
    with apple() as seen:
        async def first_run():
            await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            assert (len(seen.kwargs), seen.closed) == (1, 0), "one client, reused"
            await push_apns.aclose()
            assert seen.closed == 1, "aclose awaits the client's close"
            await push_apns.aclose()
            assert seen.closed == 1, "a second aclose is a no-op"

        async def restarted():
            await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            await push_apns.aclose()
        asyncio.run(first_run())
        asyncio.run(restarted())
    assert (len(seen.kwargs), seen.closed) == (2, 2), "a restarted pipeline on a new loop builds a fresh client"
    kw = seen.kwargs[0]
    assert kw["http2"] is True, kw
    assert httpx.Timeout(kw["timeout"]) == httpx.Timeout(10.0), kw
    assert kw["limits"].max_connections is not None and kw["limits"].max_connections <= 8, kw
    assert len(seen.reqs) == 4


def _tls_files(tmp: Path) -> tuple[Path, Path, bytes]:
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    (tmp / "cert.pem").write_bytes(pem)
    (tmp / "key.pem").write_text(_pem(key))
    return tmp / "cert.pem", tmp / "key.pem", pem


class _H2Apple(asyncio.Protocol):
    def __init__(self, got: list):
        from h2.config import H2Configuration
        from h2.connection import H2Connection
        self.got, self.streams = got, {}
        self.conn = H2Connection(H2Configuration(client_side=False, header_encoding="utf-8"))

    def connection_made(self, transport):
        self.t = transport
        self.alpn = transport.get_extra_info("ssl_object").selected_alpn_protocol()
        self.conn.initiate_connection()
        self.t.write(self.conn.data_to_send())

    def data_received(self, data):
        from h2.events import DataReceived, RequestReceived, StreamEnded
        for ev in self.conn.receive_data(data):
            if isinstance(ev, RequestReceived):
                self.streams[ev.stream_id] = [dict(ev.headers), b""]
            elif isinstance(ev, DataReceived):
                self.streams[ev.stream_id][1] += ev.data
                self.conn.acknowledge_received_data(ev.flow_controlled_length, ev.stream_id)
            elif isinstance(ev, StreamEnded):
                headers, body = self.streams.pop(ev.stream_id)
                self.got.append((self.alpn, headers, body))
                self.conn.send_headers(ev.stream_id, [(":status", "200"), ("apns-id", "0E5C2A3B")], end_stream=True)
        self.t.write(self.conn.data_to_send())


def test_real_http2_over_tls_alpn_h2():
    import ssl
    key = write_cfg(key_id="H2KEY00001", team_id="H2TEAM0001")
    with tempfile.TemporaryDirectory() as tmp:
        cert, pkey, pem = _tls_files(Path(tmp))
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(cert, pkey)
        server_ctx.set_alpn_protocols(["h2"])
        got: list = []
        real = httpx.AsyncClient

        async def go():
            srv = await asyncio.get_running_loop().create_server(lambda: _H2Apple(got), "127.0.0.1", 0, ssl=server_ctx)
            port = srv.sockets[0].getsockname()[1]
            trust = ssl.create_default_context(cadata=pem.decode())
            try:
                with mock.patch.object(push_apns, "PROD_HOST", f"127.0.0.1:{port}"), \
                        mock.patch.object(httpx, "AsyncClient", lambda **kw: real(verify=trust, **kw)):
                    return await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED)
            finally:
                await push_apns.aclose()
                srv.close()
                await srv.wait_closed()
        assert asyncio.run(go()).status == 200
    (alpn, headers, body), = got
    assert alpn == "h2", alpn
    assert headers[":method"] == "POST" and headers[":path"] == f"/3/device/{TOKEN}", headers
    assert headers["apns-topic"] == TOPIC and headers["apns-push-type"] == "alert"
    assert jwt_of(types.SimpleNamespace(headers=headers), key)[0]["kid"] == "H2KEY00001"
    assert json.loads(body)["aps"]["alert"] == {"title": "Tom", "body": "hi there"}, body


IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
registry.save_meta(A, {"id": A, "nickname": f"c{A}", "platform": "onlyfans"})
(registry.ACCOUNTS_DIR / A / "latest.json").write_text("{}")


async def _rows(**where) -> list:
    async with get_session() as s:
        stmt = select(PushSubscription)
        for k, v in where.items():
            stmt = stmt.where(getattr(PushSubscription, k) == v)
        return (await s.execute(stmt)).scalars().all()


async def _settle(cond, t=3.0) -> None:
    end = asyncio.get_running_loop().time() + t
    while asyncio.get_running_loop().time() < end and not cond():
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)


def dm(mid: int) -> dict:
    return {"api2_chat_message": {"id": mid, "fromUser": {"id": 4242, "name": "Tom", "username": "tom"},
                                  "text": f"hello {mid}", "createdAt": datetime.now(timezone.utc).isoformat()},
            "__account_id": A}


def test_end_to_end_front_door_with_fake_apns():
    assert push_native.transport("apns") is push_apns
    owner = fx.login_owner("agency_a_owner")
    drop_cfg()
    assert owner.get("/push/key").json()["native"]["apns"] is False
    write_cfg()
    r = owner.get("/push/key")
    assert r.status_code == 200 and r.json()["native"] == {"apns": True, "fcm": False}, r.text
    apple_reqs, answers = [], []
    real = httpx.AsyncClient

    def handler(req):
        if req.url.host != push_apns.PROD_HOST:
            return httpx.Response(201)
        apple_reqs.append(req)
        st, reason = answers.pop(0) if answers else (200, None)
        return httpx.Response(st, json={"reason": reason} if reason else None)

    async def go():
        await push_send.stop()
        push_scope.clear()
        push_send._platforms.clear()
        push_send._n.clear()
        push_api._puts.clear()
        push_send._subs.clear()
        async with get_session() as s:
            await s.execute(delete(PushSent))
            await s.execute(delete(PushSubscription))
        await push_send.start()
        try:
            r = await asyncio.to_thread(owner.put, "/push/native", json={
                "provider": "apns", "topic": TOPIC, "token": TOKEN.upper(), "types": ["message"],
                "platforms": {"onlyfans": True}})
            assert r.status_code == 200, r.text
            sid = r.json()["id"]
            await events.broadcast(dm(9001))
            await _settle(lambda: apple_reqs)
            (req,) = apple_reqs
            assert req.method == "POST" and req.url.path == f"/3/device/{TOKEN}" and req.headers["apns-topic"] == TOPIC
            assert req.headers["apns-collapse-id"] == f"{A}:m9001"
            body = json.loads(req.content)
            assert body["aps"] == {"alert": {"title": "Tom", "body": "hello 9001"}, "sound": "default", "thread-id": A}
            assert (body["tag"], body["type"], body["account_id"]) == (f"{A}:m9001", "message", A), body
            assert body["href"].startswith(f"/messages-pro/{A}/4242"), body
            assert push_send.stats()["native"]["apns"]["sent"] == 1, push_send.stats()

            drop_cfg()
            await events.broadcast(dm(9002))
            await _settle(lambda: push_send.stats()["off_native"])
            assert len(apple_reqs) == 1 and push_send.stats()["off_native"] == 1, push_send.stats()
            assert [x.id for x in await _rows(id=sid)] == [sid] and sid in push_send._subs

            write_cfg()
            answers.append((410, "Unregistered"))
            await events.broadcast(dm(9003))
            await _settle(lambda: push_send.stats()["pruned"])
            assert len(apple_reqs) == 2 and await _rows(id=sid) == [] and sid not in push_send._subs
            assert push_send.stats()["native"]["apns"]["pruned"] == 1, push_send.stats()
            apns_clients = [c for kw, c in made if kw.get("http2")]
            assert apns_clients and not apns_clients[-1].is_closed, [c.is_closed for c in apns_clients]
            await push_send.stop()
            assert all(c.is_closed for c in apns_clients), "push_send.stop() closes the APNs client"
        finally:
            await push_send.stop()
    made = []

    def make(**kw):
        made.append((kw, real(transport=httpx.MockTransport(handler), **kw)))
        return made[-1][1]
    with mock.patch.object(httpx, "AsyncClient", make):
        asyncio.run(go())
    drop_cfg()


def test_token_rebound_during_production_post_gets_no_sandbox_fallback():
    owner, other = fx.login_owner("agency_a_owner"), fx.login_owner("agency_b_owner")
    write_cfg()
    reqs = []
    real = httpx.AsyncClient

    async def handler(req):
        if req.url.host not in (push_apns.PROD_HOST, push_apns.SANDBOX_HOST):
            return httpx.Response(201)
        reqs.append(req)
        if req.url.host == push_apns.PROD_HOST:
            r = await asyncio.to_thread(other.put, "/push/native", json={
                "provider": "apns", "topic": TOPIC, "token": TOKEN, "types": ["message"],
                "platforms": {"onlyfans": True}})
            assert r.status_code == 200, r.text
            return httpx.Response(400, json={"reason": "BadDeviceToken"})
        return httpx.Response(200)

    async def go():
        await push_send.stop()
        push_scope.clear()
        push_send._platforms.clear()
        push_send._n.clear()
        push_api._puts.clear()
        push_send._subs.clear()
        push_apns._sandbox.clear()
        async with get_session() as s:
            await s.execute(delete(PushSent))
            await s.execute(delete(PushSubscription))
        await push_send.start()
        try:
            r = await asyncio.to_thread(owner.put, "/push/native", json={
                "provider": "apns", "topic": TOPIC, "token": TOKEN, "types": ["message"],
                "platforms": {"onlyfans": True}})
            assert r.status_code == 200, r.text
            await events.broadcast(dm(9101))
            await _settle(lambda: len(reqs) >= 2, t=2.0)
            assert [q.url.host for q in reqs] == [push_apns.PROD_HOST], \
                "the previous account's message must not reach the rebound device via sandbox"
        finally:
            await push_send.stop()
    with mock.patch.object(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)):
        asyncio.run(go())
    drop_cfg()


def test_unregistered_carries_apples_timestamp_and_a_credential_refusal_says_so():
    write_cfg()
    with apple((410, "Unregistered", {}, {"timestamp": 1_800_000_000_123}), (410, "Unregistered", {}, {"timestamp": "x"}),
               (403, "InvalidProviderToken", {}), (200, None, {})):
        async def go():
            try:
                return [await push_apns.send(TOKEN, TOPIC, pn.payload(DM), "normal", UNUSED) for _ in range(4)]
            finally:
                await push_apns.aclose()
        gone, junk, refused, ok = asyncio.run(go())
    assert (gone.status, gone.gone_ms) == (410, 1_800_000_000_123) and junk.gone_ms is None, (gone, junk)
    assert refused.status == 401 and "InvalidProviderToken" in (refused.note or "") and "key" in refused.note, refused
    assert ok == (200, None, None, None), ok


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
