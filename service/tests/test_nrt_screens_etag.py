#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

import time  # noqa: E402

import server  # noqa: F401,E402

client = _harness.make_client()


def _register_owner():
    r_reg = client.post("/auth/register", json={"username": "nrt_screens_owner", "password": "test-password-123"})
    assert r_reg.status_code < 300, r_reg.text


def case_screens_inbox_emits_stable_weak_etag_and_304_while_clock_status_stays_uncached():
    _register_owner()

    r1 = client.get("/admin/screens/inbox?cursor=0", headers={"Accept-Encoding": "gzip"})
    assert r1.status_code == 200, r1.text
    etag = r1.headers.get("etag")
    assert etag and etag.startswith('W/"'), dict(r1.headers)
    assert r1.headers.get("cache-control") == "no-store", dict(r1.headers)

    time.sleep(0.01)
    r2 = client.get("/admin/screens/inbox?cursor=0", headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
    assert r2.status_code == 304, (r2.status_code, dict(r2.headers))
    assert r2.content == b""
    assert r2.headers.get("etag") == etag
    assert r2.headers.get("cache-control") == "no-store"

    c1 = client.get("/admin/shifts/clock-status", headers={"Accept-Encoding": "gzip"})
    assert c1.status_code == 200, c1.text
    assert "etag" not in c1.headers, dict(c1.headers)


def case_gzip_and_identity_produce_matching_weak_etag_for_bundle_subreads():
    r_gz = client.get("/admin/settings/applied", headers={"Accept-Encoding": "gzip"})
    r_id = client.get("/admin/settings/applied", headers={"Accept-Encoding": "identity"})
    assert r_gz.status_code == 200 and r_id.status_code == 200
    assert r_gz.headers.get("etag") == r_id.headers.get("etag")

    r_304 = client.get(
        "/admin/settings/applied",
        headers={"Accept-Encoding": "gzip", "If-None-Match": r_id.headers["etag"]},
    )
    assert r_304.status_code == 304, (r_304.status_code, dict(r_304.headers))


def case_sub_answer_etag_skips_bodies_over_the_client_cap():
    import screens_api
    read = screens_api.Read("chats", "a1", "/admin/chats/", {}, lambda: None)
    small = screens_api._answer(screens_api._Done(read, {"list": []}))
    big = screens_api._answer(screens_api._Done(read, {"list": ["x" * screens_api.ANSWER_ETAG_MAX_BYTES]}))
    assert small.get("etag", "").startswith('W/"'), small
    assert "etag" not in big and big["body"]["list"], big.keys()


_harness.run()
