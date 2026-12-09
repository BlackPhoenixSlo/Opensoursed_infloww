#!/usr/bin/env python3
from __future__ import annotations

import base64
import functools
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_log_redaction_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")
os.environ["FANVUE_REDIRECT_URIS"] = "https://relay.example.invalid/admin/fanvue/oauth/callback"
os.environ["OF_API_LOG_PATH"] = str(Path(_TMP.name) / "api-access.log")
os.environ.pop("APP_PUBLIC_URL", None)
os.environ.pop("OI_CELL_MAP", None)

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import uuid  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

from db import import_legacy  # noqa: E402

import_legacy.SESSIONS_DIR = account_registry.SESSIONS_DIR
import_legacy.ACCOUNTS_DIR = account_registry.ACCOUNTS_DIR
import_legacy.ACTIVE_FILE = account_registry.ACTIVE_FILE
import_legacy.PROXIES_FILE = Path(_TMP.name) / "proxies.json"

import fanvue_backend  # noqa: E402
import fanvue_link_api  # noqa: E402
import job_queue  # noqa: E402
import secrets_store  # noqa: E402
import server  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Action, AppError, AutomationRun, User  # noqa: E402
from sqlalchemy import select  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue  # noqa: E402
from fanvue_client import FanvueAPIError, FanvueClient, Lease, StaticGrant, TokenReply  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
CREATOR = sorted(FAKE.creators)[0]
EMAIL = FAKE.creators[CREATOR].email
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})
BASIC = base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
HOST = {"x-forwarded-host": "relay.example.invalid", "x-forwarded-proto": "https"}
DUMMY_CODE, DUMMY_STATE = "dummy-oauth-code-9f8e7d6c", "dummy-oauth-state-1a2b3c4d"
DUMMY_BEARER = "dummy-bearer-token-5e6f7a8b"


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []
        self.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        if not (record.name.startswith("httpx") and "http://testserver/" in record.getMessage()):
            self.lines.append(self.format(record))


LOGS = _Capture()
logging.getLogger().addHandler(LOGS)
logging.getLogger().setLevel(logging.DEBUG)


async def _seed() -> None:
    async with get_session() as s:
        s.add(User(id=uuid.uuid4().hex, username="fv_redact", password="pw"))

asyncio.run(_seed())

HTTP = _harness.make_client().__enter__()
assert HTTP.post("/auth/login", json={"username": "fv_redact", "password": "pw"}).status_code == 200
SEEN: dict[str, str] = {}


def _api_log() -> str:
    server._api_log_write([])
    p = Path(os.environ["OF_API_LOG_PATH"])
    return p.read_text() if p.exists() else ""


def _clean(where: str, text: str, *secrets: str) -> None:
    for s in (*SEEN.values(), *secrets):
        assert s not in text, (where, s[:6], text[:600])


def _link() -> None:
    r = HTTP.post("/admin/fanvue/link/start", headers=HOST, json={"expected_account_id": None})
    assert r.status_code == 200, r.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.json()["authorize_url"]).query).items()}
    code = FAKE.consent(CREATOR, q["code_challenge"], q["redirect_uri"])
    SEEN.update(code=code, state=q["state"])
    r = HTTP.get("/admin/fanvue/oauth/callback", params={"state": q["state"], "code": code}, follow_redirects=False)
    assert r.status_code == 303, (r.status_code, r.text)
    link_id = parse_qs(urlsplit(r.headers["location"]).query)["fanvue_link"][0]
    assert HTTP.get(f"/admin/fanvue/link/{link_id}").json() == {"state": "linked", "account_id": CREATOR}
    tokens = GrantStore(fanvue_backend.session_path(CREATOR)).load().tokens
    SEEN.update(access=tokens.access_token, refresh=tokens.refresh_token, basic=BASIC, email=EMAIL)


_link()


def case_api_access_log_strips_callback_query() -> None:
    HTTP.get("/admin/fanvue/oauth/callback", params={"state": DUMMY_STATE, "code": DUMMY_CODE},
             follow_redirects=False)
    text = _api_log()
    assert "/admin/fanvue/oauth/callback" in text, text
    assert "/admin/fanvue/oauth/callback?" not in text, text
    _clean("api access log", text, DUMMY_CODE, DUMMY_STATE)


def _uvicorn_record(full_path: str) -> logging.LogRecord:
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                             ("127.0.0.1:50000", "GET", full_path, "1.1", 303), None)


def _through_uvicorn_filters(record: logging.LogRecord) -> str:
    assert logging.getLogger("uvicorn.access").filter(record)
    return record.getMessage()


def case_uvicorn_access_record_strips_callback_query() -> None:
    for path in ("/admin/fanvue/oauth/callback", "/admin/fanvue/oauth/callback/", "/ADMIN/Fanvue/oauth/callback"):
        out = _through_uvicorn_filters(_uvicorn_record(
            f"{path}?state={DUMMY_STATE}&code={DUMMY_CODE}&error=access_denied"))
        assert f'"GET {path} HTTP/1.1" 303' in out, out
        _clean("uvicorn access", out, DUMMY_CODE, DUMMY_STATE)


def case_uvicorn_filter_keeps_other_queries_and_share_redaction() -> None:
    out = _through_uvicorn_filters(_uvicorn_record("/api/of/v2/chats?code=keep&state=keep"))
    assert "/api/of/v2/chats?code=keep&state=keep" in out, out
    out = _through_uvicorn_filters(_uvicorn_record("/share/abc.s3cr3t"))
    assert "s3cr3t" not in out and "/share/abc.<secret>" in out, out


def _actions(path: str) -> list[Action]:
    async def go() -> list[Action]:
        async with get_session() as s:
            return list((await s.execute(select(Action).where(Action.action == f"POST {path}"))).scalars())
    return asyncio.run(go())


def case_audit_row_for_fanvue_admin_has_no_body() -> None:
    r = HTTP.post("/admin/fanvue/link/start", headers=HOST,
                  json={"expected_account_id": None, DUMMY_CODE: DUMMY_STATE, "note": EMAIL})
    assert r.status_code == 200, r.text
    rows = _actions("/admin/fanvue/link/start")
    assert rows, "the Fanvue link start stays audited"
    for row in rows:
        assert row.payload_json is None, row.payload_json
        _clean("audit row", f"{row.action} {row.target_id} {row.payload_json}", DUMMY_CODE, DUMMY_STATE)


def case_app_error_row_url_strips_callback_query() -> None:
    real = fanvue_link_api._purge

    def boom(now: float) -> None:
        raise RuntimeError("purge broke")
    fanvue_link_api._purge = boom
    try:
        try:
            HTTP.get("/admin/fanvue/oauth/callback", params={"state": DUMMY_STATE, "code": DUMMY_CODE},
                     follow_redirects=False)
        except RuntimeError:
            pass
        else:
            raise AssertionError("the callback swallowed the purge error")
    finally:
        fanvue_link_api._purge = real

    async def go() -> list[AppError]:
        async with get_session() as s:
            return list((await s.execute(select(AppError).where(AppError.message == "purge broke"))).scalars())
    rows = asyncio.run(go())
    assert rows, "the unhandled callback error left an AppError row"
    for row in rows:
        assert row.url and row.url.endswith("/admin/fanvue/oauth/callback"), row.url
        _clean("AppError row", f"{row.url}\n{row.message}\n{row.stack}", DUMMY_CODE, DUMMY_STATE)


class _Reply:
    def __init__(self, status: int, body: dict) -> None:
        self.status_code, self._body, self.headers = status, body, {}
        self.content = json.dumps(body).encode()

    def json(self) -> dict:
        return self._body


class _Answer:
    def __init__(self, status: int) -> None:
        self.status = status

    def request(self, *_a, **_k) -> _Reply:
        return _Reply(self.status, {"error": f"{EMAIL} Bearer {DUMMY_BEARER} Basic {BASIC}",
                                    "message": EMAIL, "email": EMAIL})


@functools.cache
def _fanvue_errors() -> list[FanvueAPIError]:
    out = []
    for status, key in ((400, None), (401, None), (403, None), (404, None), (409, "k-1"), (500, None),
                        (503, None), (429, None)):
        api = FanvueClient(StaticGrant(DUMMY_BEARER, FAKE.client_id), _Answer(status), creator=CREATOR,
                           sleep=lambda _s: None)
        try:
            api.request("POST", "/v1/chats/{uuid}/messages", path_params={"uuid": CREATOR},
                        json={"text": EMAIL}, idempotency_key=key, shed=True)
        except FanvueAPIError as e:
            out.append(e)
        else:
            raise AssertionError(f"{status} answered without an error")
    return out


def case_fanvue_errors_carry_only_method_template_status_code() -> None:
    errors = _fanvue_errors()
    assert [e.status for e in errors] == [400, 401, 403, 404, 409, 500, 503, 429], [e.status for e in errors]
    for err in errors:
        assert err.method == "POST" and err.path_template == "/v1/chats/{uuid}/messages", vars(err)
        status, body, _ = fanvue_backend.http_error(err)
        _clean(f"error {err.status}", f"{err}\n{err!r}\n{err.code}\n{json.dumps(body)}", DUMMY_BEARER, CREATOR)


def case_run_rows_hold_no_secret() -> None:
    async def go() -> list[str | None]:
        ids = []
        for err in _fanvue_errors():
            rid = await job_queue._open_run(CREATOR, "send_message")
            await job_queue._finalize_run(rid, "error", None, repr(err)[:2000])
            ids.append(rid)
        async with get_session() as s:
            rows = (await s.execute(select(AutomationRun).where(AutomationRun.id.in_(ids)))).scalars()
            return [r.error_text for r in rows]
    texts = asyncio.run(go())
    assert len(texts) == 8 and all(texts), texts
    _clean("run rows", "\n".join(t or "" for t in texts), DUMMY_BEARER)


def case_grant_objects_repr_holds_no_token() -> None:
    store = GrantStore(fanvue_backend.session_path(CREATOR))
    grant = store.load()
    reply = TokenReply(200, {"access_token": SEEN["access"], "refresh_token": SEEN["refresh"]}, None)
    link = fanvue_link_api._Link(link_id="lid", state=DUMMY_STATE, verifier=DUMMY_CODE,
                                 redirect_uri="https://relay.example.invalid/cb", principal=None, expected=None, at=0.0)
    for obj in (grant, grant.tokens, grant.lease(), Lease(SEEN["access"]), reply, store,
                StaticGrant(SEEN["access"], FAKE.client_id), link):
        _clean(type(obj).__name__, f"{obj!r} {obj}", DUMMY_CODE, DUMMY_STATE)


def case_raw_quote_or_encoded_path_still_drops_the_callback_query() -> None:
    for full_path in (f'/admin/fanvue/oauth/callback?x="&code={DUMMY_CODE}&state={DUMMY_STATE}',
                      f"/admin/fanvue/oauth/%63allback?code={DUMMY_CODE}&state={DUMMY_STATE}"):
        out = _through_uvicorn_filters(_uvicorn_record(full_path))
        _clean("uvicorn access", out, DUMMY_CODE, DUMMY_STATE)
    url = f'https://relay.example.invalid/admin/fanvue/oauth/callback?x="&code={DUMMY_CODE}&state={DUMMY_STATE}'
    assert server.redact_url(url) == "https://relay.example.invalid/admin/fanvue/oauth/callback"


def case_callback_url_nested_in_another_query_is_left_alone() -> None:
    nested = "/api/of/v2/chats?next=/admin/fanvue/oauth/callback?code=keep&state=keep"
    assert nested in _through_uvicorn_filters(_uvicorn_record(nested))


def case_uvicorn_trace_scope_holds_no_callback_query() -> None:
    from uvicorn.middleware.message_logger import MessageLoggerMiddleware

    async def app(scope, receive, send) -> None:
        await send({"type": "http.response.start", "status": 303, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_m) -> None:
        return None

    query = f"state={DUMMY_STATE}&code={DUMMY_CODE}".encode()
    seen: list[str] = []
    trace = logging.Handler(0)
    trace.emit = lambda r: seen.append(r.getMessage())
    asgi = logging.getLogger("uvicorn.asgi")
    level = asgi.level
    asgi.addHandler(trace)
    asgi.setLevel(5)
    try:
        for path in ("/admin/fanvue/oauth/callback", "/admin/fanvue/oauth/callback/"):
            scope = {"type": "http", "method": "GET", "path": path, "raw_path": path.encode(), "query_string": query,
                     "headers": [], "client": ("127.0.0.1", 50000)}
            asyncio.run(MessageLoggerMiddleware(app)(scope, receive, send))
            assert scope["query_string"] == query
    finally:
        asgi.removeHandler(trace)
        asgi.setLevel(level)
    assert any("Started scope=" in line for line in seen), seen
    _clean("uvicorn trace", "\n".join(seen), DUMMY_CODE, DUMMY_STATE)
    for name in ("uvicorn.error", "uvicorn.asgi"):
        rec = logging.LogRecord(name, 5, __file__, 1, "%s", (f"/admin/fanvue/oauth/callback?code={DUMMY_CODE}",), None)
        assert logging.getLogger(name).filter(rec)
        _clean(name, rec.getMessage(), DUMMY_CODE)


def case_non_canonical_callback_paths_answer_404_without_echo() -> None:
    anon = _harness.make_client().__enter__()
    for path in ("/admin/fanvue/oauth/callback/", "/admin/fanvue/oauth/callback//", "/admin/fanvue/oauth/callback///",
                 "/admin/fanvue/oauth/callback%2F", "/admin/fanvue/oauth/callback%2F%2F"):
        for who, client in (("signed in", HTTP), ("anonymous", anon)):
            r = client.get(f"{path}?code={DUMMY_CODE}&state={DUMMY_STATE}", follow_redirects=False)
            assert r.status_code == 404, (who, path, r.status_code)
            _clean(f"{who} {path}", json.dumps(dict(r.headers)) + r.text, DUMMY_CODE, DUMMY_STATE)


BAD_TOKEN = f"tok\n{DUMMY_BEARER}"


class _TokenAnswer:
    def __init__(self, body: dict) -> None:
        self.body = body

    def request(self, *_a, **_k) -> _Reply:
        return _Reply(200, self.body)


def _err_text(e: BaseException) -> str:
    import traceback
    return f"{e}\n{e!r}\n{''.join(traceback.format_exception(e))}"


def case_malformed_refreshed_token_is_refused_by_a_fixed_reason() -> None:
    from fanvue_client import FanvueAPIError as Err
    path = Path(_TMP.name) / "rt" / "acct" / "fanvue_session.json"
    GrantStore(path).write_new({"access_token": "a-1", "refresh_token": "r-1", "expires_in": 60}, "cid", 1)
    store = GrantStore(path, transport=_TokenAnswer({"access_token": BAD_TOKEN, "refresh_token": "r-2",
                                                    "expires_in": 3600}),
                       app_keys=lambda: ("cid", "csec"), sleep=lambda _s: None, clock=lambda: 4e9)
    try:
        lease = store.force_refresh(store.load().lease())
    except Err as e:
        _clean("refresh refusal", _err_text(e), DUMMY_BEARER)
    else:
        raise AssertionError(f"refresh accepted a malformed token ({len(lease.token)} chars)")
    assert GrantStore(path).load().tokens.access_token == "a-1"
    try:
        GrantStore(Path(_TMP.name) / "wn" / "acct" / "fanvue_session.json").write_new(
            {"access_token": BAD_TOKEN, "refresh_token": "r-1", "expires_in": 60}, "cid", 1)
    except ValueError as e:
        _clean("write_new refusal", _err_text(e), DUMMY_BEARER)
    else:
        raise AssertionError("write_new stored a malformed token")


class _TokenScript:
    def __init__(self, *bodies: dict) -> None:
        self.bodies = list(bodies)

    def request(self, *_a, **_k) -> _Reply:
        return _Reply(200, self.bodies.pop(0))


def case_three_malformed_refresh_replies_kill_the_grant_and_a_good_one_resets_the_count() -> None:
    from fanvue_client import FanvueAuthDead, FanvueGrantBusy
    bad = {"access_token": BAD_TOKEN, "refresh_token": "r-2", "expires_in": 3600}
    good = {"access_token": "a-2", "refresh_token": "r-3", "expires_in": 3600}
    now = [4e9]

    def attempt(store: GrantStore) -> object:
        now[0] += 1000
        try:
            return store.lease()
        except (FanvueGrantBusy, FanvueAuthDead) as e:
            _clean("malformed refresh", _err_text(e), DUMMY_BEARER)
            return (type(e).__name__, e.code)

    def store(name: str, *bodies: dict) -> GrantStore:
        path = Path(_TMP.name) / name / "acct" / "fanvue_session.json"
        GrantStore(path).write_new({"access_token": "a-1", "refresh_token": "r-1", "expires_in": 60}, "cid", 1)
        return GrantStore(path, transport=_TokenScript(*bodies), app_keys=lambda: ("cid", "csec"),
                          sleep=lambda _s: None, clock=lambda: now[0])

    s = store("mal3", bad, bad, bad)
    got = [attempt(s), attempt(s), attempt(s)]
    assert got == [("FanvueGrantBusy", "refresh_retrying"), ("FanvueAuthDead", "malformed_token"),
                   ("FanvueAuthDead", "grant_dead")], got
    assert GrantStore(s.path).load().dead_at is not None
    s = store("reset", bad, bad, good, bad, bad)
    got = [attempt(s), attempt(s)]
    assert got[0] == ("FanvueGrantBusy", "refresh_retrying") and getattr(got[1], "token", None) == "a-2", got
    now[0] += 1e6
    assert attempt(s) == ("FanvueGrantBusy", "refresh_retrying")
    assert GrantStore(s.path).load().dead_at is None


def case_malformed_exchanged_token_is_refused_by_a_fixed_reason() -> None:
    link = fanvue_link_api._Link(link_id="lid", state=DUMMY_STATE, verifier="v", redirect_uri="https://r.invalid/cb",
                                 principal=None, expected=None, at=0.0)
    real = fanvue_backend.transport
    fanvue_backend.transport = _TokenAnswer({"access_token": BAD_TOKEN, "refresh_token": "r-1", "expires_in": 60,
                                             "scope": " ".join(fanvue_link_api.SCOPES)})
    try:
        fanvue_link_api._exchange(link, "c", ("cid", "csec"))
    except fanvue_link_api._Refused as e:
        assert e.reason == "malformed_token", e.reason
    else:
        raise AssertionError("the exchange accepted a malformed token")
    finally:
        fanvue_backend.transport = real


def case_requests_refusals_never_carry_the_credential() -> None:
    import requests
    from fanvue_client import token_post
    api = FanvueClient(StaticGrant(BAD_TOKEN, FAKE.client_id), requests.Session(), creator=CREATOR,
                       sleep=lambda _s: None)
    try:
        api.request("GET", "/v1/chats")
    except requests.exceptions.InvalidHeader as e:
        _clean("InvalidHeader", _err_text(e), DUMMY_BEARER, BAD_TOKEN)
    else:
        raise AssertionError("a newline bearer was sent")

    class _Refuse:
        def request(self, *_a, **_k):
            raise requests.exceptions.InvalidHeader(f"Invalid header value b'Basic {BASIC}'")
    try:
        token_post(_Refuse(), (FAKE.client_id, FAKE.client_secret), {"grant_type": "refresh_token"}, 1.0)
    except requests.exceptions.InvalidHeader as e:
        _clean("token_post InvalidHeader", _err_text(e), BASIC)
    else:
        raise AssertionError("token_post swallowed the refusal")

    class _BadJson:
        def request(self, *_a, **_k):
            raise requests.exceptions.JSONDecodeError(f"Bearer {DUMMY_BEARER}", f"Basic {BASIC}", 0)
    try:
        token_post(_BadJson(), (FAKE.client_id, FAKE.client_secret), {"grant_type": "refresh_token"}, 1.0)
    except requests.RequestException as e:
        _clean("token_post JSONDecodeError", _err_text(e), DUMMY_BEARER, BASIC)
    else:
        raise AssertionError("token_post swallowed the JSON error")


def case_unknown_media_status_becomes_a_fixed_token() -> None:
    import fanvue_ids
    from fanvue_dm import FanvueMediaNotReady
    client = fanvue_backend.get_client(CREATOR)
    alias = fanvue_ids.to_alias(CREATOR, "media", str(uuid.UUID(int=7)))
    path = Path(_TMP.name) / "status.jpg"
    path.write_bytes(b"jpeg")
    for status, token in (("created", "created"), ("processing", "processing"), ("error", "error"),
                          ("creator_private_handle", "unknown"), ("READY", "unknown"), (EMAIL, "unknown"),
                          ("a1b2c3d4e5f6a7b8", "unknown"), (None, "unknown"), (["ready"], "unknown")):
        client._await_ready = lambda *_a, s=status: s
        try:
            client.upload_media(path, content_type="image/jpeg")
        except FanvueAPIError as e:
            assert e.code == f"upload_{token}", e.code
            _clean("upload status", _err_text(e), EMAIL, "a1b2c3d4e5f6a7b8", "creator_private_handle")
        else:
            raise AssertionError("an unready upload returned")
        finally:
            del client._await_ready
        client._get = lambda *_a, s=status, **_k: {"status": s}
        try:
            client._ready_media(alias)
        except FanvueMediaNotReady as e:
            assert e.code == f"media_{token}", e.code
            _clean("dm media status", _err_text(e), EMAIL, "a1b2c3d4e5f6a7b8", "creator_private_handle")
        else:
            raise AssertionError("unready media passed")
        finally:
            del client._get


def case_python_logs_hold_no_secret() -> None:
    assert any("path=/admin/fanvue/oauth/callback" in line for line in LOGS.lines), LOGS.lines[-5:]
    _clean("python logs", "\n".join(LOGS.lines), DUMMY_CODE, DUMMY_STATE)


if __name__ == "__main__":
    _harness.run()
