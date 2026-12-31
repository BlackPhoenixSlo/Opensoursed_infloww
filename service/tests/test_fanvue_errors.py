#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_errors_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"e" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from email.utils import formatdate  # noqa: E402

import requests  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import account_health  # noqa: E402
import fanvue_backend  # noqa: E402
import secrets_store  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountHealth, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A, B = sorted(FAKE.creators)
C, D, E, F, G, H, K = (f"00000000-0000-4000-8000-000{x}00000001" for x in "cdef978")
FAKE.add_creator(C, "revoked_rae", "Revoked Rae", "revoked@example.invalid")
FAKE.add_creator(D, "scoped_sky", "Scoped Sky", "scoped@example.invalid")
FAKE.add_creator(E, "active_ada", "Active Ada", "active@example.invalid")
FAKE.add_creator(F, "bundle_bo", "Bundle Bo", "bundle@example.invalid")
FAKE.add_creator(H, "stale_sue", "Stale Sue", "stale@example.invalid")
FAKE.add_creator(K, "deleted_dee", "Deleted Dee", "deleted@example.invalid")
GRANTLESS = G
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_RAW = "raw-fanvue-body-must-not-leak"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(G, {"id": G, "platform": "fanvue", "nickname": G})
for _aid in (A, B, C, D, E, F, H, K):
    account_registry.save_meta(_aid, {"id": _aid, "platform": "fanvue", "nickname": _aid})
    _verifier = f"verifier-{_aid}-{'x' * 20}"
    _challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
    _tokens = FAKE.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
        data={"grant_type": "authorization_code", "code": FAKE.consent(_aid, _challenge, _REDIRECT),
              "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
    GrantStore(fanvue_backend.session_path(_aid)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
secrets_store.set_many({"FANVUE_CLIENT_ID": FAKE.client_id, "FANVUE_CLIENT_SECRET": FAKE.client_secret})


CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
fanvue_backend.cdn = FAKE.cdn


async def _seed() -> None:
    async with get_session() as s:
        owner_a = User(id=uuid.uuid4().hex, username="fanvue_errors_a", password="pw")
        owner_b = User(id=uuid.uuid4().hex, username="fanvue_errors_b", password="pw")
        owner_h = User(id=uuid.uuid4().hex, username="fanvue_errors_h", password="pw")
        s.add_all([owner_a, owner_b, owner_h, *(Account(id=a, nickname=a) for a in (A, B, C, D, E, F, G, H, K))])
        await s.flush()
        s.add_all([UserAccount(user_id=owner_a.id, account_id=a) for a in (A, C, D, E, F, G, K)]
                  + [UserAccount(user_id=owner_b.id, account_id=B), UserAccount(user_id=owner_h.id, account_id=H)])

asyncio.run(_seed())


def _login(name: str):
    http = _harness.make_client().__enter__()
    assert http.post("/auth/login", json={"username": name, "password": "pw"}).status_code == 200
    return http


HTTP_A, HTTP_B, HTTP_H = _login("fanvue_errors_a"), _login("fanvue_errors_b"), _login("fanvue_errors_h")
BODIES: list[str] = []


def _get(path: str, aid: str = A, http=HTTP_A, **params):
    r = http.get(path, headers={"X-Account-Id": aid}, params=params)
    BODIES.append(r.text)
    return r


def _fan(aid: str = A) -> int:
    r = _get("/api/of/v2/chats", aid, limit=10)
    assert r.status_code == 200, (r.status_code, r.text)
    return r.json()["list"][0]["withUser"]["id"]


FAN = _fan()


def _messages(aid: str = A, fan: int | None = None):
    return _get(f"/api/of/v2/chats/{fan if fan is not None else FAN}/messages", aid, limit=10)


def _dead(aid: str) -> bool:
    return asyncio.run(account_health.is_session_dead(aid))


def _dead_reason(aid: str) -> str | None:
    async def read() -> str | None:
        async with get_session() as s:
            row = await s.get(AccountHealth, aid)
            return row.session_dead_reason if row else None
    return asyncio.run(read())


def _untouched(before, aid: str = A) -> None:
    assert fanvue_backend.get_client(aid) is before, "a non-dead-grant error evicted the cached client"
    assert not _dead(aid), "a non-dead-grant error flagged the Creator"


def _reauth(r) -> None:
    assert (r.status_code, r.json()) == (502, {"detail": {"error": "reauth_required",
                                                          "message": "Reconnect Fanvue"}}), (r.status_code, r.text)


def _seed_chat(aid: str) -> int:
    fan = next(iter(FAKE.creators[A].fans))
    FAKE.add_fan(aid, fan, f"fan_{aid[-4:]}", "Orchid Wanderer")
    FAKE.add_message(aid, fan, f"{aid[:-8]}{aid[-8:-1]}2", datetime(2026, 11, 20, tzinfo=timezone.utc),
                     from_creator=False, text="hi")
    return _fan(aid)


def case_a_revoked_grant_answers_reauth_required_evicts_the_client_and_flags_the_creator():
    alias = _seed_chat(C)
    before = fanvue_backend.get_client(C)
    assert not _dead(C)
    FAKE.revoke(C)
    _reauth(_messages(C, alias))
    assert fanvue_backend.get_client(C) is not before
    assert _dead(C)


def case_tracking_links_on_a_dead_grant_answer_reauth_required_not_an_empty_answer():
    for path in ("/admin/of-tracking-links", "/admin/of-tracking-links/earnings", "/admin/of-tracking-links/1/fans"):
        _reauth(_get(path, C, account_id=C))


def case_a_header_less_read_of_the_active_creator_flags_it_too():
    before = fanvue_backend.get_client(E)
    assert account_registry.set_active_account_id(E)
    FAKE.revoke(E)
    r = HTTP_A.get("/api/of/v2/chats", params={"limit": 10})
    BODIES.append(r.text)
    _reauth(r)
    assert fanvue_backend.get_client(E) is not before
    assert _dead(E)


def case_a_missing_scope_is_a_dead_grant_too():
    before = fanvue_backend.get_client(D)
    FAKE.fail(403, {"error": "Insufficient scopes"})
    _reauth(_get("/api/of/v2/chats", D, limit=10))
    assert fanvue_backend.get_client(D) is not before
    assert _dead_reason(D) == "missing_scope"


def case_a_creator_with_no_grant_file_answers_reauth_required_and_is_flagged():
    assert not fanvue_backend.session_path(GRANTLESS).exists()
    _reauth(_get("/api/of/v2/chats", GRANTLESS, limit=10))
    assert _dead(GRANTLESS)


def case_a_grant_file_deleted_under_a_cached_client_answers_like_a_missing_one():
    assert _get("/api/of/v2/users/me", K).status_code == 200
    fanvue_backend.session_path(K).unlink()
    _reauth(_get("/api/of/v2/chats", K, limit=10))
    assert _dead_reason(K) == "no_grant"
    _reauth(_get("/api/of/v2/chats", K, limit=10))


def case_an_app_config_error_answers_503_and_flags_nothing():
    before = fanvue_backend.get_client(A)
    FAKE.fail(401, {"error": "invalid_client", "message": _RAW})
    r = _messages()
    assert r.status_code == 503, (r.status_code, r.text)
    assert r.json()["detail"]["error"] == "fanvue_app_not_configured", r.text
    _untouched(before)


def case_a_rate_limit_answers_503_with_a_clamped_retry_after_and_flags_nothing():
    before = fanvue_backend.get_client(A)
    for sent, lo, hi in (("45", 45, 45), ("999999", 120, 120), ("0", 1, 1), ("-5", 1, 1),
                         (formatdate(time.time() + 30, usegmt=True), 25, 30), (f"soon {A}", 1, 1), (None, 1, 1)):
        FAKE.fail(429, {"error": "Too many requests", "message": _RAW},
                  headers={"Retry-After": sent} if sent is not None else None, times=1 if sent == "999999" else 2)
        r = _messages()
        CLOCK.skipped += 10**6
        assert r.status_code == 503, (sent, r.status_code, r.text)
        assert lo <= int(r.headers["retry-after"]) <= hi, (sent, r.headers.get("retry-after"))
        assert r.json() == {"detail": {"upstream_status": 429, "upstream_body": "rate_limited",
                                       "message": "Fanvue is busy, try again in a minute"}}, r.text
    _untouched(before)


def case_not_found_answers_404():
    before = fanvue_backend.get_client(A)
    FAKE.fail(404, {"error": "not_found", "message": _RAW})
    r = _messages()
    assert (r.status_code, r.json()) == (404, {"detail": {"upstream_status": 404, "upstream_body": "not_found",
                                                          "message": "Not found on Fanvue"}}), (r.status_code, r.text)
    _untouched(before)


def case_an_unknown_alias_and_a_known_alias_of_another_kind_answer_404():
    before = fanvue_backend.get_client(A)
    r = _messages(fan=123456789012345)
    gone = "This isn't on this creator's Fanvue anymore. Refresh the page."
    assert (r.status_code, r.json()) == (404, {"detail": {"upstream_status": 404, "upstream_body": "unknown_alias",
                                                          "message": gone}}), (r.status_code, r.text)
    mass = _get("/api/of/v2/schedules").json()["list"][0]["id"]
    r = _messages(fan=mass)
    assert r.status_code == 404, (r.status_code, r.text)
    _untouched(before)


def case_any_other_error_answers_502_with_fanvues_status_and_a_safe_code_only():
    before = fanvue_backend.get_client(A)
    for body, code in (({"error": "invalid_body", "message": f"{_RAW} {A}"}, "invalid_body"),
                       ({"error": "Server_Exploded", "message": f"{_RAW} {A}"}, "upstream_error"),
                       ({"error": ["invalid_body"]}, "upstream_error"),
                       ({"error": f"{_RAW} {A}"}, "upstream_error"),
                       ({"error": f"teapot {FAN} {B}"}, "upstream_error"),
                       ({"error": f"gone_{B.replace('-', '')}"}, "upstream_error"),
                       ({"error": "deadbeef0123"}, "upstream_error"),
                       ({"error": "x" * 41}, "upstream_error"),
                       ("<html>oops</html>", "upstream_error")):
        FAKE.fail(500, body)
        r = _messages()
        assert (r.status_code, r.json()) == (502, {"detail": {"upstream_status": 500, "upstream_body": code,
                                                              "message": "Fanvue returned an error"}}), \
            (body, r.status_code, r.text)
    _untouched(before)


def case_every_upstream_code_carries_a_plain_message():
    from fanvue_notes import NOTES_PATH
    for exc, want in ((fanvue_backend.FanvueUnavailable("PUT", NOTES_PATH, None, "note_moving"),
                       "The fan's note keeps changing on Fanvue, try again"),
                      (fanvue_backend.FanvueMediaNotReady("GET", "/v1/media/{uuid}", 200, "media_processing"),
                       "Fanvue is still processing this media, try again in a minute"),
                      (fanvue_backend.FanvueUnavailable("GET", "/v1/users/me", 503, None),
                       "Fanvue is unavailable right now, try again soon"),
                      *((fanvue_backend.FanvueUnavailable("GET", "/v1/chats/lists/custom", 200, code), want)
                        for code, want in (
                            ("dynamic_list_unavailable", "Couldn't read the whole list on Fanvue. Try again."),
                            ("subscriber_page_incomplete", "Couldn't read the whole list on Fanvue. Try again."),
                            ("subscriber_without_uuid", "Couldn't read the whole list on Fanvue. Try again."),
                            ("walk_cursor_cycle", "Couldn't read all of it from Fanvue. Try again."),
                            ("walk_page_cap", "This is too much to read from Fanvue in one go."))),
                      *((fanvue_backend.APIError("POST", "/v1/chats/mass-messages", None, code),
                         "Couldn't prepare this message. Nothing was sent.")
                        for code in ("preparation_failed", "op_body_mismatch"))):
        assert fanvue_backend.http_error(exc)[1]["detail"]["message"] == want, (exc, want)


def case_an_accepted_post_with_no_id_answers_502_uncertain_with_no_retry_after():
    for path, code in ((fanvue_backend.DM_PATH, "no_message_uuid"), (fanvue_backend.MASS_PATH, "no_mass_uuid")):
        status, body, headers = fanvue_backend.http_error(fanvue_backend.FanvueUnavailable("POST", path, 201, code))
        detail = body["detail"]
        assert (status, headers, detail["upstream_status"], detail["upstream_body"], detail["op_state"]) == \
            (502, {}, 201, code, "uncertain"), (code, status, body, headers)
        assert "may have sent" in detail["message"] and "try again" not in detail["message"].lower(), detail


def _unreachable(method: str, path: str, cause: Exception):
    exc = fanvue_backend.FanvueUnreachable(method, path, None, "fanvue_unreachable")
    exc.__cause__ = cause
    return exc


def case_a_fan_send_with_an_unknown_outcome_reads_uncertain_and_only_a_fan_send_does():
    b, dm, mass = fanvue_backend, fanvue_backend.DM_PATH, fanvue_backend.MASS_PATH
    read_timeout, connect_timeout = requests.ReadTimeout("x"), requests.ConnectTimeout("x")
    for path, place in ((dm, "Check the chat"), (mass, "Check sent mass messages")):
        for exc, upstream, said in (
                (b.APIError("POST", path, 500, None), 500, "upstream_error"),
                (b.APIError("POST", path, 503, "invalid_body"), 503, "invalid_body"),
                (b.FanvueUnavailable("POST", path, 503, None, retry_after="9"), 503, "upstream_error"),
                (b.FanvueInProgress("POST", path, 409, None), 409, "upstream_error"),
                (_unreachable("POST", path, read_timeout), None, "fanvue_unreachable"),
                (_unreachable("POST", path, requests.ConnectionError("reset")), None, "fanvue_unreachable")):
            assert b.http_error(exc) == (502, {"detail": {
                "upstream_status": upstream, "upstream_body": said, "op_state": "uncertain",
                "message": f"Fanvue may have sent this. {place} before sending again."}}, {}), (exc, b.http_error(exc))
        assert b.http_error(_unreachable("POST", path, connect_timeout)) == (502, {"detail": {
            "error": "fanvue_unreachable", "message": "Can't reach Fanvue right now",
            "upstream_status": "proxy_unreachable"}}, {}), path
        for status in (400, 403, 409, 422):
            got = b.http_error(b.APIError("POST", path, status, None))
            assert got == (502, {"detail": {"upstream_status": status, "upstream_body": "upstream_error",
                                            "message": "Fanvue returned an error"}}, {}), got
        for code in ("preparation_failed", "op_body_mismatch"):
            assert "op_state" not in b.http_error(b.APIError("POST", path, None, code))[1]["detail"], (path, code)
        assert b.http_error(b.FanvueAuthDead("POST", path, 401))[1] == {"detail": b.REAUTH_REQUIRED}
    for code in ("admission", "admission_shed"):
        for method, path, upstream in (("POST", dm, 429), ("POST", mass, None), ("GET", dm, None)):
            status, body, headers = b.http_error(b.FanvueRateLimited(method, path, None, code, retry_after="1"))
            assert (status, body["detail"]["upstream_status"], headers) == (503, upstream, {"Retry-After": "1"}), \
                (method, path, body)
    for method, path in (("GET", dm), ("GET", mass), ("DELETE", mass), ("POST", "/v1/chats/{user_uuid}/typing"),
                         ("POST", "/v1/posts"), ("POST", "/oauth2/token")):
        assert b.http_error(b.APIError(method, path, 500, None)) == (502, {"detail": {
            "upstream_status": 500, "upstream_body": "upstream_error", "message": "Fanvue returned an error"}}, {})
        for cause in (read_timeout, connect_timeout):
            assert b.http_error(_unreachable(method, path, cause)) == (502, {"detail": b.UNREACHABLE}, {}), path


def case_a_transport_error_answers_502_fanvue_unreachable_and_flags_nothing():
    before = fanvue_backend.get_client(A)
    for exc in (requests.Timeout(f"read timed out {_RAW}"), requests.ConnectionError(f"refused {_RAW}")):
        FAKE.fail(exc)
        r = _messages()
        assert r.status_code == 502 and r.json()["detail"]["error"] == "fanvue_unreachable", (r.status_code, r.text)
    _untouched(before)


def case_unsupported_and_blocked_keep_their_501_reasons():
    before = fanvue_backend.get_client(A)
    r = _get("/api/of/v2/schedules/later/chat", limit=50)
    assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:schedules_later_chat"), r.text
    r = _get("/api/of/v2/payouts/chargebacks")
    assert (r.status_code, r.json()["detail"]) == (501, "not_built:chargebacks"), r.text
    _untouched(before)


def case_a_dead_grant_inside_the_dashboard_bundle_answers_the_same_shape_and_flags():
    before = fanvue_backend.get_client(F)
    FAKE.revoke(F)
    r = HTTP_A.get("/admin/screens/dashboard", params={"accounts": F})
    assert r.status_code == 200, (r.status_code, r.text)
    profile = next(a for a in r.json()["answers"] if a.get("read") == "profile" and a.get("accountId") == F)
    assert (profile["status"], profile["detail"]) == (502, {"error": "reauth_required",
                                                             "message": "Reconnect Fanvue"}), profile
    BODIES.append(json.dumps({"detail": profile["detail"]}))
    assert fanvue_backend.get_client(F) is not before
    assert _dead(F)


def case_a_rate_limit_inside_the_bundle_maps_per_read_and_flags_nothing():
    before = fanvue_backend.get_client(A)
    FAKE.fail(429, {"error": "slow_down", "message": _RAW}, path="/v1/users/me", times=2)
    r = HTTP_A.get("/admin/screens/dashboard", params={"accounts": A})
    profile = next(a for a in r.json()["answers"] if a.get("read") == "profile" and a.get("accountId") == A)
    assert (profile["status"], profile["detail"]) == (503, {"upstream_status": 429, "upstream_body": "rate_limited",
                                                            "message": "Fanvue is busy, try again in a minute"}), \
        profile
    _untouched(before)


def case_a_stale_dashboard_hit_whose_background_refresh_meets_a_dead_grant_flags_the_creator():
    def profile(r):
        assert r.status_code == 200, (r.status_code, r.text)
        return next(a for a in r.json()["answers"] if a.get("read") == "profile" and a.get("accountId") == H)

    import relay_cache
    import screens_api
    before = fanvue_backend.get_client(H)
    assert profile(HTTP_H.get("/admin/screens/dashboard")).get("body"), "warm read failed"
    time.sleep(screens_api.SHARE_S + 0.2)
    FAKE.revoke(H)
    relay_cache.invalidate_account(H)
    assert profile(HTTP_H.get("/admin/screens/dashboard")).get("refreshing") is True, "not a stale hit"
    deadline = time.monotonic() + 5
    while not _dead(H) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _dead(H), "a stale hit's background refresh met a dead grant and flagged nothing"
    assert fanvue_backend.get_client(H) is not before


def case_a_failed_fanvue_media_fetch_answers_a_fixed_body():
    url = next(iter(FAKE.cdn_files))
    for exc in (requests.ConnectionError(f"Max retries exceeded with url: {url} {_RAW}"),
                RuntimeError(f"boom {url} {A}")):
        FAKE.fail(exc, path=urlsplit(url).path)
        r = _get("/img", u=url)
        assert (r.status_code, r.json()) == (502, {"detail": {"error": "fanvue_unreachable",
                                                              "message": "Can't reach Fanvue right now"}}), r.text
        assert url not in r.text and "fake/" not in r.text, r.text


def case_a_failed_fanvue_small_clip_refetch_answers_the_same_fixed_body():
    url = "https://media.fanvue.com/fake/clip-refetch.mp4"
    FAKE.cdn_files[url] = b"x" * 20
    path = urlsplit(url).path
    FAKE.fail(206, path=path, headers={"Content-Range": "bytes 0-1/20", "Content-Length": "2"})
    FAKE.fail(requests.ConnectionError(f"Max retries exceeded with url: {url} {A}"), path=path)
    r = HTTP_A.get("/img", headers={"X-Account-Id": A, "Range": "bytes=0-1"}, params={"u": url})
    BODIES.append(r.text)
    assert (r.status_code, r.json()) == (502, {"detail": {"error": "fanvue_unreachable",
                                                          "message": "Can't reach Fanvue right now"}}), r.text
    assert url not in r.text and A not in r.text, r.text


def case_wall_media_on_fanvue_answers_not_built_before_any_upstream_read():
    n = len(FAKE.requests)
    r = _get("/admin/vault/wall-media", account_id=A)
    assert (r.status_code, r.json().get("detail")) == (501, "not_built:list_posts"), r.text
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_a_foreign_agency_gets_403_on_a_501_route_before_any_platform_answer():
    n = len(FAKE.requests)
    for path in ("/api/of/v2/vault/media", "/api/of/v2/schedules/later/chat", "/admin/vault/wall-media",
                 "/api/of/v2/vault/media/123", "/api/of/v2/vault/lists", "/api/of/v2/lists", "/api/of/v2/lists/123",
                 "/api/of/v2/lists/123/users", "/api/of/v2/payouts/chargebacks", "/api/of/v2/subscriptions/subscribers/top",
                 "/api/of/v2/earnings/chart", "/api/of/v2/payouts/stats", "/api/of/v2/subscriptions/subscribers/chart",
                 "/api/of/v2/insights/fan-retention", "/api/of/v2/insights/spending", "/admin/of-tracking-links",
                 "/admin/of-tracking-links/earnings", "/admin/of-tracking-links/1/fans"):
        r = _get(path, A, HTTP_B, limit=10, account_id=A)
        assert r.status_code == 403, (path, r.status_code, r.text)
    assert FAKE.requests[n:] == [], FAKE.requests[n:]


def case_no_error_body_carries_fanvues_raw_body_or_any_uuid():
    errors = [b for b in BODIES if '"detail"' in b]
    assert errors, BODIES
    assert not any(_RAW in b for b in errors), [b for b in errors if _RAW in b]
    assert not any(_UUID.search(b) for b in errors), [b for b in errors if _UUID.search(b)]


if __name__ == "__main__":
    _harness.run()
