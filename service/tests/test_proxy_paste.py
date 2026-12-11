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
import proxy_probe  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"proxy_paste_test_{uuid.uuid4().hex}"
_TMP.mkdir(parents=True, exist_ok=True)
proxy_registry.REGISTRY_PATH = _TMP / "proxies.json"

PW = "s3cretPW"

_FAIL: dict[str, str] = {}
_HANG: dict[str, threading.Event] = {}
_PROBED: list[str] = []


def _probe_of(p, timeout_s=15):
    _PROBED.append(p["label"])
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
        "label": "1.2.3.4:8080", "host": "1.2.3.4", "port": 8080, "scheme": "http"}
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
    proxy_health._state["bad"] = {"down": True}
    out = _bulk(f"1.1.1.1:1:bob:{PW} good\n\n2.2.2.2:2:bob:{PW} bad")
    assert sorted(_PROBED) == ["bad", "good"], _PROBED
    assert [a["label"] for a in out["added"]] == ["good"], out
    assert proxy_registry.get_by_label("good")["verified_ip"] == "ip-good"
    assert proxy_registry.get_by_label("bad") is None, "a new proxy failing its test must be removed"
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
    assert got["password"] == "newpw"
    assert out["added"] == [] and out["errors"][0]["line"] == 1, out
    assert "timeout" in out["errors"][0]["reason"]


def case_bulk_deadline_reports_untested() -> None:
    _reset()
    _stub_server()
    _HANG["slow"] = threading.Event()
    old = proxies_admin_api._BULK_TEST_DEADLINE_S
    proxies_admin_api._BULK_TEST_DEADLINE_S = 0.3
    try:
        t0 = time.monotonic()
        out = _bulk("1.1.1.1:1 fast\n2.2.2.2:2 slow")
        took = time.monotonic() - t0
    finally:
        proxies_admin_api._BULK_TEST_DEADLINE_S = old
        _HANG["slow"].set()
    assert took < 2, took
    assert [a["label"] for a in out["added"]] == ["fast"], out
    assert [e["line"] for e in out["errors"]] == [2], out["errors"]
    assert "not tested" in out["errors"][0]["reason"]
    slow = proxy_registry.get_by_label("slow")
    assert slow is not None and slow.get("verified_ip") is None, slow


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


_harness.run()
