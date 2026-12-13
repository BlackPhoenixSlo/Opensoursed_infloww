#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

import time  # noqa: E402
from unittest.mock import patch  # noqa: E402

import server  # noqa: F401,E402
import accounts_admin_api  # noqa: E402

client = _harness.make_client()


def case_roster_counts_emits_stable_weak_etag_and_304_across_now():
    r_reg = client.post("/auth/register", json={"username": "nrt_etag_owner", "password": "test-password-123"})
    assert r_reg.status_code < 300, r_reg.text

    r1 = client.get("/admin/accounts/roster-counts")
    assert r1.status_code == 200, r1.status_code
    etag = r1.headers.get("etag")
    assert etag and etag.startswith('W/"'), dict(r1.headers)
    assert r1.headers.get("cache-control") == "no-store", dict(r1.headers)
    vary = (r1.headers.get("vary") or "").lower()
    assert "cookie" in vary and "x-account-id" in vary, dict(r1.headers)

    time.sleep(0.01)
    r2 = client.get("/admin/accounts/roster-counts", headers={"If-None-Match": etag})
    assert r2.status_code == 304, (r2.status_code, dict(r2.headers))
    assert r2.content == b"", r2.content
    assert r2.headers.get("etag") == etag
    assert r2.headers.get("cache-control") == "no-store"


def case_roster_etag_changes_when_counts_or_nobody_threshold_changes():
    counts = {"a1": {"unread": 1, "owe_reply": 0, "as_of": 1000}}
    watch = {"a1": {"state": "none", "waiting_since": 1_000_000}}

    with patch.object(accounts_admin_api._time_mod, "time", return_value=1_000.0 + 10.0):
        out1 = accounts_admin_api._roster_answer(counts, watch=watch)
        tag1 = accounts_admin_api._roster_etag(out1)
    with patch.object(accounts_admin_api._time_mod, "time", return_value=1_000.0 + 20.0):
        out2 = accounts_admin_api._roster_answer(counts, watch=watch)
        tag2 = accounts_admin_api._roster_etag(out2)
    assert out1["now"] != out2["now"] and tag1 == tag2

    with patch.object(accounts_admin_api._time_mod, "time", return_value=1_000.0 + 305.0):
        out3 = accounts_admin_api._roster_answer(counts, watch=watch)
        tag3 = accounts_admin_api._roster_etag(out3)
    assert tag3 != tag1, "crossing the 5-min nobody threshold must invalidate ETag"

    counts2 = {"a1": {"unread": 2, "owe_reply": 0, "as_of": 2000}}
    with patch.object(accounts_admin_api._time_mod, "time", return_value=1_000.0 + 20.0):
        tag4 = accounts_admin_api._roster_etag(accounts_admin_api._roster_answer(counts2, watch=watch))
    assert tag4 != tag1


_harness.run()
