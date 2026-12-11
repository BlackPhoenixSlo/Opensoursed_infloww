#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextvars  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

import auth  # noqa: E402
import proxies as proxy_registry  # noqa: E402
import proxies_admin_api  # noqa: E402
import proxy_health  # noqa: E402
import proxy_health_decide  # noqa: E402
import proxy_probe  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"proxy_paste_test_{uuid.uuid4().hex}"
_TMP.mkdir(parents=True, exist_ok=True)
proxy_registry.REGISTRY_PATH = _TMP / "proxies.json"

PW = "s3cretPW"

_FAIL: dict[str, str] = {}
_HANG: dict[str, threading.Event] = {}
_PROBED: list[str] = []
_DURING: dict[str, object] = {}


def _probe_of(p, timeout_s=15):
    _PROBED.append(p["label"])
    if p["label"] in _DURING:
        _DURING.pop(p["label"])()
    if p["label"] in _HANG:
        _HANG[p["label"]].wait(5)
    if p["label"] in _FAIL:
        return {"ok": False, "error": _FAIL[p["label"]]}
    return {"ok": True, "ttfb_ms": 7}


proxy_probe.probe_of = _probe_of
proxy_probe.probe = lambda p, timeout_s=15: {"ok": True, "ip": f"ip-{p['label']}", "geo": "HU"}


def _reset() -> None:
    _FAIL.clear()
    _HANG.clear()
    _PROBED.clear()
    _DURING.clear()
    proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": []}))
    proxy_registry.seed_external()


class _U:
    def __init__(self, uid):
        self.id = uid
        self.account_ids: list[str] = []
        self.is_admin = False


def as_user(user, fn, *a):
    def run():
        tok = auth._request_user.set(user)
        try:
            return fn(*a)
        finally:
            auth._request_user.reset(tok)
    return contextvars.copy_context().run(run)


def _stub_server():
    import server as _srv
    calls: list[str] = []
    _srv._invalidate_client = lambda aid=None: calls.append(f"invalidate:{aid}")
    _srv._kick_db_sync = lambda reason: calls.append(f"sync:{reason}")
    return _srv, calls


def case_every_format_parses() -> None:
    p = proxy_registry.parse_proxy_line
    assert p(f"socks5://bob:{PW}@1.2.3.4:1080", "http") == {
        "label": "1.2.3.4:1080", "host": "1.2.3.4", "port": 1080, "scheme": "socks5",
        "username": "bob", "password": PW}
    assert p(f"bob:{PW}@1.2.3.4:8080", "https") == {
        "label": "1.2.3.4:8080", "host": "1.2.3.4", "port": 8080, "scheme": "https",
        "username": "bob", "password": PW}
    assert p(f"gate.example.com:12323:bob:{PW}") == {
        "label": "gate.example.com:12323", "host": "gate.example.com", "port": 12323,
        "scheme": "http", "username": "bob", "password": PW}
    assert p(f"1.2.3.4:8080@bob:{PW}") == {
        "label": "1.2.3.4:8080", "host": "1.2.3.4", "port": 8080, "scheme": "http",
        "username": "bob", "password": PW}
    assert p("1.2.3.4:8080") == {
        "label": "1.2.3.4:8080", "host": "1.2.3.4", "port": 8080, "scheme": "http", "username": None, "password": None}
    assert p("h.example:1:bob:pa:ss")["password"] == "pa:ss"
    assert p("bob:p@ss@h.example:1")["password"] == "p@ss"
    r = p("1.2.3.4:8080@bob:1234")
    assert (r["host"], r["port"], r["password"]) == ("1.2.3.4", 8080, "1234"), r
    assert p("HTTPS://1.2.3.4:1")["scheme"] == "https"


def case_trailing_label_and_default_label() -> None:
    p = proxy_registry.parse_proxy_line
    assert p(f"  1.2.3.4:8080:bob:{PW} hu-1  ")["label"] == "hu-1"
    assert p(f"1.2.3.4:8080\tBudapest 2")["label"] == "Budapest 2"
    assert p("1.2.3.4:8080")["label"] == "1.2.3.4:8080"


def case_bad_lines_raise_with_reason() -> None:
    bad = {
        ":8080": "no host",
        "1.2.3.4:http": "port must be a number",
        "1.2.3.4:70000": "out of range",
        "1.2.3.4:0": "out of range",
        "ftp://1.2.3.4:21": "unsupported scheme",
        "1.2.3.4:8080:bob": "unrecognised format",
        "1.2.3.4": "unrecognised format",
        "bob@1.2.3.4:8080": "user:pass",
        "": "empty",
    }
    for line, why in bad.items():
        try:
            proxy_registry.parse_proxy_line(line)
        except ValueError as e:
            assert why in str(e), (line, str(e))
        else:
            raise AssertionError(f"{line!r} should not parse")
    try:
        proxy_registry.parse_proxy_line("1.2.3.4:1", "ftp")
    except ValueError as e:
        assert "unsupported scheme" in str(e)
    else:
        raise AssertionError("a bad default scheme must not parse")


def case_redact_masks_passwords() -> None:
    lines = [
        f"socks5://bob:{PW}@1.2.3.4:badport",
        f"bob:{PW}@:8080",
        f"1.2.3.4:x@bob:{PW}",
        f"1.2.3.4:x:bob:{PW} lbl",
        f"1.2.3.4:x:{PW}",
    ]
    for line in lines:
        red = proxy_registry.redact_line(line)
        assert PW not in red, (line, red)
        assert "***" in red, red
    assert proxy_registry.redact_line(f"1.2.3.4:x:bob:{PW} lbl") == "1.2.3.4:x:bob:*** lbl"
    assert proxy_registry.redact_line("1.2.3.4:x") == "1.2.3.4:x"


def case_upsert_from_line_keeps_bindings() -> None:
    _reset()
    e = proxy_registry.upsert_from_line(f"1.2.3.4:8080:bob:{PW} hu-1")
    assert e["label"] == "hu-1" and e["user_id"] is None
    proxy_registry.assign_account("hu-1", "acct1")
    proxy_registry.upsert_from_line("1.2.3.4:8080:bob:newpw hu-1")
    got = proxy_registry.get_by_label("hu-1")
    assert got["password"] == "newpw", "re-paste must refresh credentials"
    assert got["assigned_account_ids"] == ["acct1"], got
    assert proxy_registry.proxy_url(got) == "http://bob:newpw@1.2.3.4:8080"
    assert len(proxy_registry.list_proxies()) == 1


def case_upsert_line_reports_created_from_inside_the_lock() -> None:
    _reset()
    assert proxy_registry.upsert_line("1.2.3.4:8080 hu-1")[1] is True
    assert proxy_registry.upsert_line("1.2.3.4:9090 hu-1")[1] is False


def case_bulk_mixed_good_and_bad() -> None:
    _reset()
    _srv, calls = _stub_server()
    text = "\n".join([
        f"bob:{PW}@1.2.3.4:8080",
        "",
        "# a comment",
        f"5.6.7.8:9000:bob:{PW} hu-2",
        f"1.2.3.4:99999:bob:{PW}",
        f"ftp://bob:{PW}@1.2.3.4:21",
        "   9.9.9.9:3128   ",
    ])
    body = proxies_admin_api._ProxyBulkBody(text=text, scheme="socks5")
    out = as_user(None, proxies_admin_api.admin_proxies_bulk, body)
    assert [a["label"] for a in out["added"]] == ["1.2.3.4:8080", "hu-2", "9.9.9.9:3128"], out
    assert out["added"][0] == {"label": "1.2.3.4:8080", "host": "1.2.3.4", "port": 8080,
                               "scheme": "socks5", "username": "bob"}
    assert out["added"][2]["username"] is None
    assert [e["line"] for e in out["errors"]] == [5, 6], out["errors"]
    assert "out of range" in out["errors"][0]["reason"]
    assert "unsupported scheme" in out["errors"][1]["reason"]
    assert all("***" in e["text_redacted"] for e in out["errors"])
    assert PW not in json.dumps(out), "a password leaked into the bulk response"
    assert proxy_registry.get_by_label("hu-2")["password"] == PW
    assert calls == ["invalidate:None", "sync:proxy-bulk-3"], calls

    calls.clear()
    out = as_user(None, proxies_admin_api.admin_proxies_bulk, proxies_admin_api._ProxyBulkBody(text="#x\n\nnope"))
    assert out["added"] == [] and out["errors"][0]["line"] == 3
    assert calls == []


def case_bulk_ownership_mirrors_single_upsert() -> None:
    _reset()
    _srv, _ = _stub_server()
    proxy_registry.upsert_from_line("1.1.1.1:1 shared")
    out = as_user(_U("u1"), proxies_admin_api.admin_proxies_bulk, proxies_admin_api._ProxyBulkBody(
        text=f"2.2.2.2:2:bob:{PW} mine\n1.1.1.1:1:bob:{PW} shared"))
    assert [a["label"] for a in out["added"]] == ["mine"]
    assert proxy_registry.get_by_label("mine")["user_id"] == "u1"
    assert out["errors"][0]["reason"] == "shared default proxy is read-only"
    assert proxy_registry.get_by_label("shared").get("username") is None
    out = as_user(_U("u2"), proxies_admin_api.admin_proxies_bulk, proxies_admin_api._ProxyBulkBody(text="3.3.3.3:3 mine"))
    assert out["errors"][0]["reason"] == "not your proxy"
    assert proxy_registry.get_by_label("mine")["host"] == "2.2.2.2"
    seen = {p["label"] for p in as_user(_U("u1"), proxies_admin_api.admin_proxies_list)["proxies"]}
    assert "mine" in seen
    seen = {p["label"] for p in as_user(_U("u2"), proxies_admin_api.admin_proxies_list)["proxies"]}
    assert "mine" not in seen


def _bulk(text, user=None):
    return as_user(user, proxies_admin_api.admin_proxies_bulk, proxies_admin_api._ProxyBulkBody(text=text))


def case_bulk_tests_each_and_drops_new_failures() -> None:
    _reset()
    _stub_server()
    _FAIL["bad"] = "proxy refused CONNECT"
    proxy_health._state.pop("bad", None)
    out = _bulk(f"1.1.1.1:1:bob:{PW} good\n\n2.2.2.2:2:bob:{PW} bad")
    assert sorted(_PROBED) == ["bad", "good"], _PROBED
    assert [a["label"] for a in out["added"]] == ["good"], out
    assert proxy_registry.get_by_label("good")["verified_ip"] == "ip-good"
    assert proxy_registry.get_by_label("bad") is None, "a new proxy failing its test is never saved"
    assert "bad" not in proxy_health._state
    assert [e["line"] for e in out["errors"]] == [3], out["errors"]
    assert "proxy refused CONNECT" in out["errors"][0]["reason"]
    assert PW not in json.dumps(out)


def case_bulk_existing_failing_label_is_kept() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line(f"1.1.1.1:1:bob:{PW} hu-1")
    proxy_registry.assign_account("hu-1", "acct1")
    _FAIL["hu-1"] = "timeout"
    out = _bulk("1.1.1.1:1:bob:newpw hu-1")
    got = proxy_registry.get_by_label("hu-1")
    assert got is not None and got["assigned_account_ids"] == ["acct1"], got
    assert got["password"] == PW, "failing creds must never be saved over a working proxy"
    assert out["added"] == [] and out["errors"][0]["line"] == 1, out
    assert "timeout" in out["errors"][0]["reason"] and "existing proxy kept" in out["errors"][0]["reason"]


def case_bulk_keeps_a_binding_made_while_the_test_ran() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line(f"1.1.1.1:1:bob:{PW} hu-1")
    _DURING["hu-1"] = lambda: proxy_registry.assign_account("hu-1", "acct9")
    out = _bulk("1.1.1.1:1:bob:newpw hu-1")
    got = proxy_registry.get_by_label("hu-1")
    assert [a["label"] for a in out["added"]] == ["hu-1"], out
    assert got["password"] == "newpw" and got["assigned_account_ids"] == ["acct9"], got


def case_bulk_duplicate_label_reports_the_superseded_line() -> None:
    _reset()
    _stub_server()
    out = _bulk(f"1.1.1.1:1:bob:{PW} hu-1\n2.2.2.2:2:bob:{PW} hu-1")
    assert [a["label"] for a in out["added"]] == ["hu-1"], out
    assert proxy_registry.get_by_label("hu-1")["host"] == "2.2.2.2"
    assert out["errors"] == [{"line": 1, "text_redacted": proxy_registry.redact_line(f"1.1.1.1:1:bob:{PW} hu-1"),
                              "reason": "replaced by line 2 (same label)"}], out["errors"]


def case_bulk_deadline_reports_untested() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line(f"3.3.3.3:3:bob:{PW} old")
    _HANG["slow"] = _HANG["old"] = threading.Event()
    old = proxies_admin_api._BULK_TEST_DEADLINE_S
    proxies_admin_api._BULK_TEST_DEADLINE_S = 0.3
    try:
        t0 = time.monotonic()
        out = _bulk("1.1.1.1:1 fast\n2.2.2.2:2 slow\n3.3.3.3:3:bob:newpw old")
        took = time.monotonic() - t0
    finally:
        proxies_admin_api._BULK_TEST_DEADLINE_S = old
        _HANG["slow"].set()
    assert took < 2, took
    assert [a["label"] for a in out["added"]] == ["fast"], out
    assert [e["line"] for e in out["errors"]] == [2, 3], out["errors"]
    assert "kept untested" in out["errors"][0]["reason"]
    assert "existing proxy kept" in out["errors"][1]["reason"]
    slow = proxy_registry.get_by_label("slow")
    assert slow is not None and slow.get("verified_ip") is None, slow
    assert proxy_registry.get_by_label("old")["password"] == PW


def _row(label):
    return next(p for p in as_user(None, proxies_admin_api.admin_proxies_list)["proxies"] if p["label"] == label)


def case_manual_test_stores_probe_for_speed_column() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line(f"1.1.1.1:1:bob:{PW} hu-1")
    proxy_health._state.pop("hu-1", None)
    out = as_user(None, proxies_admin_api.admin_proxies_test, "hu-1")
    assert out["ok"] and out["ttfb_ms"] == 7, out
    assert _row("hu-1")["health"]["probe"]["ttfb_ms"] == 7, _row("hu-1")["health"]
    _FAIL["hu-1"] = "timeout"
    as_user(None, proxies_admin_api.admin_proxies_test, "hu-1")
    h = _row("hu-1")["health"]
    assert h["probe"] == {"ok": False, "ttfb_ms": None, "error": "timeout"}, h
    assert not h.get("down"), "a manual test must not mark the proxy down"


def case_manual_test_of_a_proxy_deleted_meanwhile_leaves_no_state() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line(f"1.1.1.1:1:bob:{PW} hu-1")
    proxy_health._state.pop("hu-1", None)

    def delete():
        proxy_registry.remove("hu-1")
        proxy_health.forget("hu-1")
    _DURING["hu-1"] = delete
    as_user(None, proxies_admin_api.admin_proxies_test, "hu-1")
    assert "hu-1" not in proxy_health._state, proxy_health._state.get("hu-1")


def case_list_rows_always_carry_user_id_and_fresh_ttfb() -> None:
    _reset()
    _stub_server()
    proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": [
        {"label": "old", "scheme": "http", "host": "1.1.1.1", "port": 1}]}))
    proxy_health._state.pop("old", None)
    row = _row("old")
    assert "user_id" in row and row["user_id"] is None, row
    assert row["ttfb_ms"] is None, row


def case_failover_counts_on_shared_proxies_are_site_owner_only() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line("1.1.1.1:1 shared")
    proxy_registry.upsert({**proxy_registry.parse_proxy_line("2.2.2.2:2 mine"), "user_id": "u1"})
    for label in ("shared", "mine"):
        proxy_health._state[label] = {**proxy_health_decide.blank(), "failed_over": 3, "failed_over_at": 9.0}
    rows = {p["label"]: p["health"] for p in as_user(_U("u1"), proxies_admin_api.admin_proxies_list)["proxies"]}
    assert "failed_over" not in rows["shared"] and "failed_over_at" not in rows["shared"], rows["shared"]
    assert rows["mine"]["failed_over"] == 3, rows["mine"]
    assert _row("shared")["health"]["failed_over"] == 3


def case_upsert_owned_checks_the_owner_against_the_entry_it_writes() -> None:
    _reset()
    real = proxy_registry._load_for_write

    def raced():
        data = real()
        if proxy_registry.by_label(data, "x") is None:
            data["proxies"].append({**proxy_registry.parse_proxy_line("9.9.9.9:9 x"), "user_id": "u2"})
        return data
    proxy_registry._load_for_write = raced
    try:
        entry = proxy_registry.parse_owned_line("2.2.2.2:2 x", owner="u1")
        try:
            proxy_registry.upsert_owned(entry, "u1")
            raise AssertionError("another owner's label was overwritten")
        except PermissionError as exc:
            assert str(exc) == "not your proxy", exc
    finally:
        proxy_registry._load_for_write = real
    assert proxy_registry.upsert_owned(proxy_registry.parse_proxy_line("1.2.3.4:1 hu-1"), "u1")[0]["user_id"] == "u1"
    proxy_registry.upsert_from_line("3.3.3.3:3 shared")
    for line, want in (("1.2.3.4:2 hu-1", "not your proxy"), ("3.3.3.3:4 shared", "shared default proxy is read-only")):
        try:
            proxy_registry.upsert_owned(proxy_registry.parse_proxy_line(line), "u2")
            raise AssertionError(line)
        except PermissionError as exc:
            assert str(exc) == want, (line, exc)
    assert proxy_registry.get_by_label("hu-1")["port"] == 1 and proxy_registry.get_by_label("shared")["port"] == 3

def case_bulk_verdict_table() -> None:
    v = proxies_admin_api._bulk_verdict
    for args, want in (
        ((False, True, False), (True, None)),
        ((False, True, True), (True, None)),
        ((False, False, False, "boom"), (False, "test failed: boom")),
        ((False, False, True), (False, "test failed: no answer (existing proxy kept)")),
        ((True, False, False), (True, "not tested in time; kept untested")),
        ((True, False, True), (False, "not tested in time (existing proxy kept)")),
    ):
        assert v(*args) == want, (args, v(*args))


def case_bulk_failing_proxy_whose_trace_ran_out_of_time_is_not_saved() -> None:
    _reset()
    _stub_server()
    _FAIL["bad"] = "proxy refused CONNECT"
    gate, real = threading.Event(), proxy_probe.probe

    def slow_trace(p, timeout_s=15):
        gate.wait(5)
        return real(p, timeout_s)
    proxy_probe.probe = slow_trace
    old = proxies_admin_api._BULK_TEST_DEADLINE_S
    proxies_admin_api._BULK_TEST_DEADLINE_S = 0.3
    try:
        out = _bulk(f"2.2.2.2:2:bob:{PW} bad")
    finally:
        proxies_admin_api._BULK_TEST_DEADLINE_S = old
        gate.set()
        proxy_probe.probe = real
    assert proxy_registry.get_by_label("bad") is None, "a proxy failing its OF test is never saved"
    assert out["added"] == [] and "proxy refused CONNECT" in out["errors"][0]["reason"], out


def case_another_owners_proxy_is_not_found_for_test_and_delete() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert({**proxy_registry.parse_proxy_line("2.2.2.2:2 mine"), "user_id": "u1"})
    for route in (proxies_admin_api.admin_proxies_test, proxies_admin_api.admin_proxies_remove):
        try:
            as_user(_U("u2"), route, "mine")
            raise AssertionError(f"{route.__name__} reached another owner's proxy")
        except proxies_admin_api.HTTPException as exc:
            assert exc.status_code == 404, (route.__name__, exc.status_code)
    assert proxy_registry.get_by_label("mine") is not None


def case_list_quality_reads_ok_only_once_a_speed_probe_measured_it() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line("1.1.1.1:1 hu-1")
    proxy_health._state.pop("hu-1", None)
    assert _row("hu-1").get("quality") is None, _row("hu-1")
    proxy_health.note_speed(proxy_registry.get_by_label("hu-1"), {"small_ms": 120})
    assert _row("hu-1")["quality"] == "ok", _row("hu-1")
    proxy_registry.upsert({**proxy_registry.get_by_label("hu-1"), "quality": "slow"})
    assert _row("hu-1")["quality"] == "slow"


def case_an_endpoint_edit_by_form_or_paste_forgets_the_old_endpoints_health() -> None:
    import proxy_quality
    for edit in (lambda: as_user(None, proxies_admin_api.admin_proxies_upsert,
                                 proxies_admin_api._ProxyBody(label="hu-1", host="2.2.2.2", port=2)),
                 lambda: _bulk("2.2.2.2:2 hu-1")):
        _reset()
        _stub_server()
        proxy_registry.upsert_from_line("1.1.1.1:1 hu-1")
        proxy_health._state["hu-1"] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "down"}
        proxy_quality._speed["hu-1"] = {"streak": 1, "exit": "4:aaaa"}
        edit()
        assert proxy_registry.get_by_label("hu-1")["host"] == "2.2.2.2"
        assert not proxy_health.snapshot("hu-1")["down"], proxy_health._state.get("hu-1")
        assert "hu-1" not in proxy_quality._speed



def case_a_paste_or_form_without_auth_over_an_authed_label_saves_and_probes_no_credentials() -> None:
    seen, real = [], proxy_probe.probe_of
    proxy_probe.probe_of = lambda p, timeout_s=15: seen.append(proxy_registry.proxy_url(p)) or real(p, timeout_s)
    try:
        for edit in (lambda: as_user(None, proxies_admin_api.admin_proxies_upsert,
                                     proxies_admin_api._ProxyBody(label="hu-1", host="2.2.2.2", port=2)),
                     lambda: _bulk("2.2.2.2:2 hu-1")):
            _reset()
            _stub_server()
            proxy_registry.upsert_from_line(f"1.1.1.1:1:bob:{PW} hu-1")
            seen.clear()
            edit()
            got = proxy_registry.get_by_label("hu-1")
            assert proxy_registry.proxy_url(got) == "http://2.2.2.2:2", got
            assert all(u == "http://2.2.2.2:2" for u in seen), seen
    finally:
        proxy_probe.probe_of = real


def case_an_endpoint_edit_clears_the_old_verified_ip() -> None:
    _reset()
    proxy_registry.upsert_from_line("1.1.1.1:1 hu-1")
    proxy_registry.record_verification("hu-1", ip="203.0.113.1", geo="HU", ok=True)
    proxy_registry.upsert({**proxy_registry.get_by_label("hu-1"), "notes": "x"})
    assert proxy_registry.get_by_label("hu-1")["verified_ip"] == "203.0.113.1"
    proxy_registry.upsert_line("2.2.2.2:2 hu-1")
    got = proxy_registry.get_by_label("hu-1")
    assert got["verified_ip"] is None and got["verified_geo"] is None and got["verified_at"] is None, got


def _raced(label, change):
    real = proxy_registry._load_for_write

    def load():
        data = real()
        if change(data, proxy_registry.by_label(data, label)) is not False:
            proxy_registry.save(data)
        return data
    proxy_registry._load_for_write = load
    return real


def _status(fn, *a):
    try:
        fn(*a)
    except proxies_admin_api.HTTPException as exc:
        return exc.status_code
    return 200


def case_form_add_and_delete_check_the_owner_under_the_registry_lock() -> None:
    _reset()
    _stub_server()
    real = _raced("x", lambda data, p: p is None and data["proxies"].append(
        {**proxy_registry.parse_proxy_line("9.9.9.9:9 x"), "user_id": "u2"}))
    try:
        got = _status(as_user, _U("u1"), proxies_admin_api.admin_proxies_upsert,
                      proxies_admin_api._ProxyBody(label="x", host="2.2.2.2", port=2))
    finally:
        proxy_registry._load_for_write = real
    assert got == 403 and proxy_registry.get_by_label("x")["host"] == "9.9.9.9", got
    proxy_registry.upsert({**proxy_registry.parse_proxy_line("3.3.3.3:3 mine"), "user_id": "u1"})
    real = _raced("mine", lambda data, p: p and p.update(user_id="u2"))
    try:
        got = _status(as_user, _U("u1"), proxies_admin_api.admin_proxies_remove, "mine")
    finally:
        proxy_registry._load_for_write = real
    assert got == 403 and proxy_registry.get_by_label("mine") is not None, got


def case_a_capped_bulk_row_never_overwrites_a_label_added_meanwhile() -> None:
    _reset()
    _stub_server()
    _HANG["slow"] = threading.Event()
    old, real = proxies_admin_api._BULK_TEST_DEADLINE_S, None
    proxies_admin_api._BULK_TEST_DEADLINE_S = 0.3
    try:
        real = _raced("slow", lambda data, p: p is None and data["proxies"].append(
            proxy_registry.parse_proxy_line(f"5.5.5.5:5:bob:{PW} slow")))
        out = _bulk("2.2.2.2:2 slow")
    finally:
        proxy_registry._load_for_write = real
        proxies_admin_api._BULK_TEST_DEADLINE_S = old
        _HANG["slow"].set()
    assert proxy_registry.get_by_label("slow")["host"] == "5.5.5.5", proxy_registry.get_by_label("slow")
    assert out["added"] == [] and out["errors"][0]["line"] == 1, out


def case_a_test_result_for_a_replaced_endpoint_writes_no_verified_ip() -> None:
    _reset()
    _stub_server()
    proxy_registry.upsert_from_line("1.1.1.1:1 hu-1")
    _DURING["hu-1"] = lambda: proxy_registry.upsert_line("2.2.2.2:2 hu-1")
    as_user(None, proxies_admin_api.admin_proxies_test, "hu-1")
    got = proxy_registry.get_by_label("hu-1")
    assert got["host"] == "2.2.2.2" and got["verified_ip"] is None and got["verified_at"] is None, got


_harness.run()
