#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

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
