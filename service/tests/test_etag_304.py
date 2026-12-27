#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

import asyncio  # noqa: E402

import etag_wire  # noqa: E402
import server  # noqa: E402

client = _harness.make_client()


def case_weak_etag_and_if_none_match():
    t1 = etag_wire.weak_etag(b'{"a":1}')
    t2 = etag_wire.weak_etag(b'{"a":1}')
    t3 = etag_wire.weak_etag(b'{"a":2}')
    assert t1 == t2 and t1.startswith('W/"') and t1 != t3
    assert etag_wire.if_none_match_hits(t1, t1)
    assert etag_wire.if_none_match_hits(t1[2:], t1)
    assert etag_wire.if_none_match_hits(f'W/"other", {t1}', t1)
    assert etag_wire.if_none_match_hits("*", t1)
    assert not etag_wire.if_none_match_hits(t3, t1)
    assert not etag_wire.if_none_match_hits(None, t1)
    for header, etag in ((None, ""), ("", ""), ('W/"abc", ', ""), (None, "W/")):
        assert not etag_wire.if_none_match_hits(header, etag), (header, etag)


def case_path_allowlist_excludes_sensitive_and_screens():
    assert etag_wire.is_eligible_path("/admin/accounts")
    assert etag_wire.is_eligible_path("/admin/accounts/roster-counts")
    assert etag_wire.is_eligible_path("/api/of/v2/chats/1/messages")
    assert etag_wire.is_eligible_path("/health")
    assert etag_wire.is_eligible_path("/admin/screens/inbox")
    assert etag_wire.is_eligible_path("/admin/screens/chat")
    for excluded in (
        "/auth/me",
        "/chatter/me",
        "/events",
        "/admin/shifts/clock-status",
        "/admin/secrets",
        "/admin/stats/chat-export",
        "/admin/vault-ai/download/info",
        "/fleet/whois",
        "/share/links/abc",
        "/livez",
    ):
        assert not etag_wire.is_eligible_path(excluded), excluded


def case_get_json_emits_weak_etag_and_returns_304_on_match():
    r_reg = client.post("/auth/register", json={"username": "etag_owner", "password": "test-password-123"})
    assert r_reg.status_code < 300, r_reg.text

    lines: list[str] = []
    log_q = server._api_log_queue
    real_put = log_q.put_nowait

    def tee(line: str) -> None:
        lines.append(line)
        real_put(line)

    log_q.put_nowait = tee
    try:
        r1 = client.get("/admin/employees", headers={"Accept-Encoding": "gzip"})
        assert r1.status_code == 200, r1.status_code
        etag = r1.headers.get("etag")
        assert etag and etag.startswith('W/"'), dict(r1.headers)
        assert r1.headers.get("cache-control") == "no-store", dict(r1.headers)
        vary = (r1.headers.get("vary") or "").lower()
        assert "cookie" in vary and "x-account-id" in vary, dict(r1.headers)

        r2 = client.get("/admin/employees", headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
        assert r2.status_code == 304, (r2.status_code, dict(r2.headers))
        assert r2.content == b"", r2.content
        assert r2.headers.get("etag") == etag
        assert r2.headers.get("cache-control") == "no-store"
    finally:
        del log_q.put_nowait

    emp_lines = [ln for ln in lines if "/admin/employees" in ln]
    assert len(emp_lines) == 2 and " 200 " in emp_lines[0] and " 304 " in emp_lines[1], emp_lines

    r_miss = client.get("/admin/employees", headers={"Accept-Encoding": "gzip", "If-None-Match": 'W/"deadbeef"'})
    assert r_miss.status_code == 200
    assert r_miss.json() == r1.json()

    r_explicit = client.get("/admin/accounts")
    assert r_explicit.status_code == 200
    assert r_explicit.headers.get("cache-control") == "no-store"
    assert "etag" not in r_explicit.headers


def case_gzipped_large_json_returns_deterministic_etag_and_304():
    payload = {"rows": [{"id": i, "name": f"fan-{i}", "text": "hello " * 20} for i in range(60)]}

    @server.app.get("/admin/accounts/__etag_test_big")
    def _big():
        return payload

    r1 = client.get("/admin/accounts/__etag_test_big", headers={"Accept-Encoding": "gzip"})
    assert r1.status_code == 200
    assert r1.headers.get("content-encoding") == "gzip", dict(r1.headers)
    etag = r1.headers.get("etag")
    assert etag and etag.startswith('W/"')
    assert "accept-encoding" in (r1.headers.get("vary") or "").lower()

    r2 = client.get("/admin/accounts/__etag_test_big", headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
    assert r2.status_code == 304
    assert r2.content == b""

    payload["rows"].append({"id": 999, "name": "new", "text": "changed"})
    r3 = client.get("/admin/accounts/__etag_test_big", headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
    assert r3.status_code == 200
    assert r3.headers.get("etag") != etag
    assert len(r3.json()["rows"]) == 61


def case_a_304_compresses_nothing():
    import zlib
    from unittest.mock import patch

    body = {"rows": [{"id": i, "text": "hello " * 20} for i in range(200)]}

    @server.app.get("/admin/accounts/__etag_test_count")
    def _count():
        return body

    fed: list[int] = []
    real = zlib.compressobj

    class Counting:
        def __init__(self, *a, **kw):
            self._z = real(*a, **kw)

        def compress(self, data):
            fed.append(len(data))
            return self._z.compress(data)

        def flush(self, *a):
            return self._z.flush(*a)

    gz = {"Accept-Encoding": "gzip"}
    with patch.object(zlib, "compressobj", Counting):
        r1 = client.get("/admin/accounts/__etag_test_count", headers=gz)
        assert r1.status_code == 200 and sum(fed) > 20_000, (r1.status_code, fed)
        fed.clear()
        r2 = client.get("/admin/accounts/__etag_test_count", headers={**gz, "If-None-Match": r1.headers["etag"]})
    assert r2.status_code == 304 and not r2.content, r2.status_code
    assert not fed, f"a 304 compressed {sum(fed)} bytes"
    assert r1.headers["etag"] == etag_wire.json_etag(body), "seeded and served tags must agree"


def _through_etag(*messages, if_none_match=None):
    sent = []

    async def app(scope, receive, send):
        for msg in messages:
            await send(msg)

    async def send(msg):
        sent.append(msg)

    headers = [(b"if-none-match", if_none_match.encode())] if if_none_match else []
    scope = {"type": "http", "method": "GET", "path": "/admin/accounts", "headers": headers}
    asyncio.run(etag_wire.JsonEtag(app)(scope, None, send))
    return sent


def case_an_empty_preset_etag_is_replaced_not_matched():
    start = {"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json"), (b"etag", b"")]}
    body = {"type": "http.response.body", "body": b'{"a":1}'}
    for inm in (None, '""', None, '""'):
        first, last = _through_etag(start, body, if_none_match=inm)
        assert first["status"] == 200 and last == body, (inm, first, last)
        assert dict(first["headers"])[b"etag"].decode() == etag_wire.weak_etag(body["body"])
    assert len(start["headers"]) == 2, "the route's own header list must stay as it was"


def case_a_split_body_is_never_tagged():
    start = {"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]}
    part = {"type": "http.response.body", "body": b'{"a":', "more_body": True}
    rest = {"type": "http.response.body", "body": b"1}"}
    for inm in (None, etag_wire.weak_etag(b'{"a":1}'), "*"):
        assert _through_etag(start, part, rest, if_none_match=inm) == [start, part, rest], inm


def case_a_file_sent_by_path_is_never_tagged():
    start = {"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]}
    path = {"type": "http.response.pathsend", "path": "/tmp/a.json"}
    for inm in (None, etag_wire.weak_etag(b""), "*"):
        assert _through_etag(start, path, if_none_match=inm) == [start, path], inm


def case_auth_and_errors_stay_no_store_without_etag():
    r_auth = client.get("/auth/me")
    assert r_auth.status_code == 200
    assert r_auth.headers.get("cache-control") == "no-store"
    assert "etag" not in r_auth.headers

    anon = _harness.make_client()
    r_unauth = anon.get("/admin/accounts")
    assert r_unauth.status_code == 401
    assert r_unauth.headers.get("cache-control") == "no-store"
    assert "etag" not in r_unauth.headers


_harness.run()
