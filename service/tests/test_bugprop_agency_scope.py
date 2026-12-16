#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi.responses import HTMLResponse  # noqa: E402
from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import accounts  # noqa: E402
import agency_copy  # noqa: E402
import mcp_oauth  # noqa: E402
import permissions  # noqa: E402
import push_decide  # noqa: E402
import push_send  # noqa: E402
from employees import AgencyContext  # noqa: E402
from settings_schema import RETIRED_FENCED_ROLE_IDS, RETIRED_ROLE_IDS  # noqa: E402
from tenant_key_providers import NON_LLM_PROVIDERS  # noqa: E402

settings.register_profile(
    "npt_ci",
    max_examples=50,
    derandomize=True,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile(
    "deep",
    max_examples=500,
    derandomize=False,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "npt_ci"))

_SAFE_SEG = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=16)


def case_79667149da_client_and_redirect_validates_asked_uri_first():
    @given(
        host=_SAFE_SEG,
        reserved_key=st.sampled_from(["code", "state", "error", "iss"]),
        val=_SAFE_SEG,
    )
    def prop(host, reserved_key, val):
        bad_uri = f"https://{host}.example.com/cb?{reserved_key}={val}"
        cid = mcp_oauth.client_id(mcp_oauth.Client("legacy", (bad_uri,)))
        res = mcp_oauth._client_and_redirect(cid, bad_uri)
        assert isinstance(res, HTMLResponse)
        assert res.status_code == 400

    prop()


def case_8077216c2c_loopback_ipv6_and_any_port_redirect_ok():
    @given(
        host=st.sampled_from(["localhost", "127.0.0.1", "[::1]"]),
        p1=st.integers(min_value=1, max_value=65535),
        p2=st.integers(min_value=1, max_value=65535),
        path=_SAFE_SEG,
        bad_host=_SAFE_SEG.filter(lambda s: s != "localhost"),
    )
    def prop(host, p1, p2, path, bad_host):
        u1 = f"http://{host}:{p1}/{path}"
        u2 = f"http://{host}:{p2}/{path}"
        assert mcp_oauth.redirect_ok(u1) is True
        assert mcp_oauth.redirect_ok(u2) is True
        assert mcp_oauth._registered(u1, u2) is True
        assert mcp_oauth.redirect_ok(f"http://{bad_host}.example.com/{path}") is False

    prop()


def case_4a00a9110f_capped_body_refuses_announced_or_streamed_oversize():
    @given(
        extra=st.integers(min_value=1, max_value=4096),
        client_name=_SAFE_SEG,
    )
    def prop(extra, client_name):
        stream_read = []

        async def _stream_announced():
            stream_read.append(True)
            yield json.dumps({"client_name": client_name, "redirect_uris": ["http://localhost:8080/cb"]}).encode()

        req_announced = SimpleNamespace(
            headers={"content-length": str(mcp_oauth.MAX_FORM + extra)},
            stream=_stream_announced,
        )
        with patch.object(mcp_oauth.login_throttle, "take_client_register", lambda _r: None):
            res = asyncio.run(mcp_oauth.register(req_announced))
        assert res.status_code == 400
        assert stream_read == []

    prop()


def case_0c2cbe3f3d_removal_offer_viewer_owner_or_assigned_admin_only():
    @given(
        is_owner=st.booleans(),
        emp_id=st.one_of(st.none(), st.integers(min_value=1, max_value=500)),
        role_id=st.sampled_from(["admin", "chatter", "manager", "custom_role", "owner", ""]),
        enforced=st.booleans(),
    )
    def prop(is_owner, emp_id, role_id, enforced):
        ctx = AgencyContext(agency_user_id="owner-1", is_owner=is_owner, is_master=False, employee_id=emp_id)
        assignments = {} if emp_id is None else {str(emp_id): role_id}
        roles = {"enforce": enforced, "assignments": assignments, "roles": []}
        expected = is_owner or (emp_id is not None and role_id == "admin")
        assert permissions.removal_offer_viewer(ctx, roles) is expected

    prop()


def case_cccc3c8794_retired_fenced_roles_denied_all_pages():
    @given(
        emp_id=st.integers(min_value=1, max_value=500),
        fenced_role=st.sampled_from(sorted(RETIRED_FENCED_ROLE_IDS)),
        retired_role=st.sampled_from(sorted(RETIRED_ROLE_IDS)),
        enforced=st.booleans(),
        is_owner=st.booleans(),
    )
    def prop(emp_id, fenced_role, retired_role, enforced, is_owner):
        roles = {
            "enforce": enforced,
            "assignments": {str(emp_id): fenced_role},
            "roles": [{"id": fenced_role, "permissions": {"/messages-pro": True, "/creators/leaks": True}}],
        }
        ctx = AgencyContext(agency_user_id="owner-1", is_owner=is_owner, is_master=False, employee_id=emp_id)
        gp = permissions.granted_pages(ctx, roles)
        if is_owner:
            assert gp is None
        else:
            assert gp == set()
        roles_retired = {
            "enforce": True,
            "assignments": {str(emp_id): retired_role},
            "roles": [{"id": retired_role, "permissions": {"/messages-pro": True}}],
        }
        assert permissions._role(roles_retired, emp_id) is None

    prop()


def case_b4d444d458_tracking_links_grants_lists_read_only():
    @given(
        subpath=st.one_of(st.just(""), _SAFE_SEG.map(lambda s: f"/{s}")),
        read_method=st.sampled_from(["GET", "HEAD", "OPTIONS", "get"]),
        write_method=st.sampled_from(["POST", "PUT", "PATCH", "DELETE", "delete"]),
    )
    def prop(subpath, read_method, write_method):
        path = f"/api/of/v2/lists{subpath}"
        read_pages = permissions.route_pages(path, read_method)
        write_pages = permissions.route_pages(path, write_method)
        assert read_pages is not None and "/growth/tracking-links" in read_pages
        assert write_pages is not None and "/growth/tracking-links" not in write_pages

    prop()


def case_400f3a68b4_account_ids_skips_cache_within_racy_window():
    @given(
        names=st.lists(_SAFE_SEG, min_size=1, max_size=5, unique=True),
        age_ns=st.integers(min_value=0, max_value=4_000_000_000),
    )
    def prop(names, age_ns):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for n in names:
                (root / n).mkdir()
            st_now = root.stat().st_mtime_ns
            fake_now = st_now + age_ns
            old_cache = accounts._IDS_CACHE
            try:
                accounts._IDS_CACHE = None
                with patch.object(accounts, "ACCOUNTS_DIR", root), \
                        patch.object(accounts.time, "time_ns", return_value=fake_now):
                    got = accounts.account_ids()
                    assert got == frozenset(names)
                    if age_ns < accounts._RACY_NS:
                        assert accounts._IDS_CACHE is None
                    else:
                        assert accounts._IDS_CACHE is not None and accounts._IDS_CACHE[1] == frozenset(names)
            finally:
                accounts._IDS_CACHE = old_cache

    prop()


def case_d29fa5af1c_read_snapshot_omits_control_only_non_llm_keys():
    @given(
        uid=_SAFE_SEG,
        control_prov=st.sampled_from(sorted(NON_LLM_PROVIDERS)),
        llm_prov=st.sampled_from(["deepseek", "anthropic", "openai", "typesafe"]),
        key_val=_SAFE_SEG,
    )
    def prop(uid, control_prov, llm_prov, key_val):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "ctrl.db"
            con = sqlite3.connect(str(db_path))
            try:
                con.execute("CREATE TABLE agency_copy_version (epoch INTEGER, version INTEGER, grant_gen INTEGER)")
                con.execute("INSERT INTO agency_copy_version VALUES (1, 1, 1)")
                con.execute(
                    "CREATE TABLE user_llm_keys (user_id TEXT NOT NULL, provider TEXT NOT NULL, "
                    "api_key TEXT NOT NULL, updated_at TEXT, PRIMARY KEY (user_id, provider))"
                )
                con.execute(
                    "INSERT INTO user_llm_keys VALUES (?, ?, ?, ?)",
                    (uid, control_prov, key_val, "2026-12-01T00:00:00Z"),
                )
                con.execute(
                    "INSERT INTO user_llm_keys VALUES (?, ?, ?, ?)",
                    (uid, llm_prov, key_val, "2026-12-01T00:00:00Z"),
                )
                con.commit()
            finally:
                con.close()
            snap = agency_copy.read_snapshot(str(db_path))
            rows = json.loads(snap["sections"]["user_llm_keys"]["raw"])
            provs = {r["provider"] for r in rows}
            assert control_prov not in provs
            assert llm_prov in provs

    prop()


def case_e604de6ba1_dm_fresh_enforces_freshness_window_and_missing_ts():
    @given(
        base_ts=st.integers(min_value=1_700_000_000, max_value=1_800_000_000),
        delta_s=st.integers(min_value=-3600, max_value=3600),
        stale_extra_s=st.integers(min_value=5, max_value=7200),
        bad_ts=st.sampled_from([None, "", "not-a-date", 12345]),
    )
    def prop(base_ts, delta_s, stale_extra_s, bad_ts):
        iso = datetime.fromtimestamp(base_ts + delta_s, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        frame = {"api2_chat_message": {"createdAt": iso}}
        assert push_decide.fresh_at(push_decide.dm_at(frame), float(base_ts)) is (abs(delta_s) <= push_decide.DM_FRESH_S)
        assert push_decide.fresh_at(push_decide.dm_at({"api2_chat_message": {"createdAt": bad_ts}}), float(base_ts)) is False
        assert push_decide.fresh_at(None, float(base_ts)) is False

        sub = SimpleNamespace(id="sub-1", kind="owner", provider="web")
        notice = SimpleNamespace(account_id="acc-1", fan_id=None, tag="dm:1", kind="dm")
        seen = push_decide.Seen()
        stale_src = time.time() - push_decide.DM_FRESH_S - stale_extra_s
        job = push_send._Job(
            t0=time.monotonic(),
            sub_id="sub-1",
            notice=notice,
            attempt=0,
            durable=False,
            bound=("owner", "u1", "tok"),
            seen=seen,
            src_s=stale_src,
            platform="onlyfans",
        )
        sent_calls = []

        async def _fake_scope(_sub):
            return {"acc-1"}

        async def _fake_send(_sub, _n, _fence):
            sent_calls.append(True)
            return SimpleNamespace(status=200, retry_after=None)

        with patch.object(push_send, "_scope", _fake_scope), \
                patch.object(push_send, "_current", lambda _sid, _b: sub), \
                patch.object(push_send, "_in_group", lambda _s, _n: True), \
                patch.object(push_send.pd, "should_push", lambda *_a: True), \
                patch.object(push_send, "_off", lambda _s: False), \
                patch.object(push_send, "_send", _fake_send):
            asyncio.run(push_send._deliver(sub, job))
        assert sent_calls == []

    prop()


_harness.run()
