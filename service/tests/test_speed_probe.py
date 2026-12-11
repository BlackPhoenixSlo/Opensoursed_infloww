#!/usr/bin/env python3
import _harness  # noqa: F401

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import speed_probe as sp  # noqa: E402

SERVICE_PROBE = Path(sp.__file__).resolve()
SECRET = {"host": "203.0.113.9", "port": 8000, "username": "puser", "password": "hunter2pw"}


def entry(label, ids, pool=True):
    return {"label": label, "assigned_account_ids": ids, **({"pool": True} if pool else {}), **SECRET}


def free_entry(label, **kw):
    return {**entry(label, []), "pool": True, **kw}


def ids_on(p):
    return [str(i) for i in p.get("assigned_account_ids") or []]


def routes_of(p):
    u = f"http://{p['username']}:{p['password']}@{p['host']}:{p['port']}"
    return {"http": u, "https": u}


def fake_get(small_ms, big_ms, fail=None):
    def session():
        def get(url, routes, timeout):
            if fail:
                raise fail
            return (big_ms, sp.BIG_BYTES, None) if "1000000" in url else (small_ms, 100, None)
        return get
    return session


def ip_get(ips):
    it = iter(ips)

    def session():
        def get(url, routes, timeout):
            return (100, sp.BIG_BYTES, next(it)) if "1000000" in url else (100, 100, next(it))
        return get
    return session


class ProxyError(Exception):
    pass


def status_get(code):
    class Resp:
        status_code, content, headers = code, b"busy", {}

    class Session:
        def get(self, url, proxies, timeout):
            return Resp()

    def session():
        s = Session()
        return lambda url, routes, timeout: sp.curl_get(s, url, routes, timeout)
    return session


def capped_session():
    def get(url, routes, timeout):
        time.sleep(3)
        return 1, 1, None
    return get


def bound_row(session, verified=None, cap_s=sp.CAP_S):
    return sp.probe_all([{**entry("infloww-aaaa1111", ["1"]), "verified_ip": verified}], ids_on, routes_of, session,
                        cap_s=cap_s)[0]


def idle_row(session, verified):
    return sp.probe_all([free_entry("infloww-bbbb2222", verified_ip=verified)], ids_on, routes_of, session)[0]


def one_probe(ips):
    return sp.probe_one(ip_get(ips)(), {}, time.monotonic() + 30)


def fail_on_big(exc):
    def get(url, routes, timeout):
        if "1000000" in url:
            raise exc
        return 100, 100, None
    return get


def case_probe_skips_unbound_and_hides_credentials():
    rows = sp.probe_all([entry("infloww-aaaa1111", ["1"]), entry("infloww-bbbb2222", [], pool=False),
                         entry("http://puser:hunter2pw@203.0.113.9:8000", ["2"])],
                        ids_on, routes_of, fake_get(200, 100))
    assert [r["ids"] for r in rows] == [["1"], ["2"]]
    assert rows[0] == {"label": "infloww-aaaa1111", "ids": ["1"], "small_ms": 200, "mbit": 80.0}
    assert rows[1]["label"].startswith("user-")
    text = json.dumps(rows)
    assert not any(s in text for s in ("puser", "hunter2pw", "203.0.113.9"))


def case_probe_error_is_class_name_only():
    rows = sp.probe_all([entry("infloww-aaaa1111", ["1"])], ids_on, routes_of,
                        fake_get(0, 0, ProxyError("http://puser:hunter2pw@203.0.113.9:8000 refused")))
    assert rows == [{"label": "infloww-aaaa1111", "ids": ["1"], "error": "ProxyError"}]


def case_probe_hard_cap():
    t = time.monotonic()
    rows = sp.probe_all([entry("infloww-aaaa1111", ["1"])], ids_on, routes_of, capped_session, cap_s=0.2)
    assert time.monotonic() - t < 2.5 and rows[0]["error"] == "cap"


def case_free_pool_sample_is_capped_seeded_and_skips_reserved():
    pool = [free_entry(f"infloww-{i:08x}") for i in range(30)]
    reserved = [free_entry("infloww-own00000", user_id="u"), free_entry("infloww-leg00000", assigned_session="s.json"),
                {**entry("infloww-cust0000", [])}]
    a = sp.free_pool(pool + reserved, ids_on)
    assert len(a) == sp.FREE_SAMPLE and a == sp.free_pool(pool + reserved, ids_on)
    assert not {p["label"] for p in a} & {p["label"] for p in reserved}
    assert len(sp.free_pool(pool[:5], ids_on)) == 5


def case_probe_all_marks_free_rows_and_hides_credentials():
    rows = sp.probe_all([entry("infloww-aaaa1111", ["1"]), free_entry("infloww-bbbb2222")], ids_on, routes_of,
                        fake_get(200, 100))
    assert rows == [{"label": "infloww-aaaa1111", "ids": ["1"], "small_ms": 200, "mbit": 80.0},
                    {"label": "infloww-bbbb2222", "free": True, "small_ms": 200, "mbit": 80.0}]
    assert not any(s in json.dumps(rows) for s in ("puser", "hunter2pw", "203.0.113.9"))


def case_pool_counts():
    entries = [entry("infloww-aaaa1111", ["1"]), free_entry("infloww-bbbb2222"),
               free_entry("infloww-own00000", user_id="u"), entry("infloww-cust0000", [], pool=False)]
    assert sp.pool_counts(entries, ids_on) == {"total": 4, "bound": 1, "free": 1, "other": 2}


def case_service_file_loads_isolated_without_proxies_or_curl():
    code = ("import importlib.util as u, sys; s = u.spec_from_file_location('sp', sys.argv[1]); "
            "m = u.module_from_spec(s); s.loader.exec_module(m); "
            "assert not {'proxies', 'curl_cffi'} & set(sys.modules); assert m.quality({'error': 'cap'}) is None")
    r = subprocess.run([sys.executable, "-I", "-c", code, str(SERVICE_PROBE)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def case_piped_without_relay_modules_prints_error_and_exits_zero():
    for svc in ("", "/nonexistent"):
        r = subprocess.run([sys.executable, "-I", "-"], stdin=SERVICE_PROBE.open(), capture_output=True, text=True,
                           env={**os.environ, "PH_SVC": svc}, cwd=tempfile.mkdtemp(), timeout=30)
        assert r.returncode == 0, svc
        assert json.loads(r.stdout.strip().splitlines()[-1]) == {"error": "ModuleNotFoundError"}, (svc, r.stdout)


def case_quality_reading():
    for make, kind in (
            (lambda: bound_row(fake_get(0, 0, ProxyError("refused"))), "dead"),
            (lambda: bound_row(fake_get(0, 0, TimeoutError())), "dead"),
            (lambda: bound_row(capped_session, cap_s=0.2), None),
            (lambda: bound_row(status_get(429)), None),
            (lambda: bound_row(status_get(403)), None),
            (lambda: bound_row(status_get(503)), None),
            (lambda: bound_row(ip_get(["198.51.100.1", "198.51.100.2", "198.51.100.1"])), "rotating"),
            (lambda: idle_row(ip_get(["198.51.100.1"] * 3), "198.51.100.9"), "rotating"),
            (lambda: idle_row(ip_get(["198.51.100.1"] * 3), "2001:db8::1"), "clean"),
            (lambda: bound_row(fake_get(200, 2000)), "slow"),
            (lambda: bound_row(fake_get(200, 100)), "clean"),
            (lambda: bound_row(fake_get(700, 100)), "clean"),
            (lambda: {"error": "ProxyError", "exit_changed": True}, "dead"),
            (lambda: {"small_ms": 2760, "mbit": 1.4, "exit_changed": True}, "rotating")):
        got = make()
        assert sp.quality(got) == kind, (got, kind)


def case_probe_one_carries_hashed_family_exit_and_sweep_rows_do_not():
    v4, v4b, v6 = one_probe(["198.51.100.7"] * 3), one_probe(["198.51.100.8"] * 3), one_probe(["2001:db8::7"] * 3)
    assert re.fullmatch(r"4:[0-9a-f]{16}", v4["exit_id"]) and re.fullmatch(r"6:[0-9a-f]{16}", v6["exit_id"])
    assert v4["exit_id"] == one_probe(["198.51.100.7"] * 3)["exit_id"] != v4b["exit_id"]
    text = json.dumps([v4, v4b, v6])
    assert not any(ip in text for ip in ("198.51.100.7", "198.51.100.8", "2001:db8::7"))
    assert "exit_id" not in one_probe([None] * 3)
    rows = sp.probe_all([entry("infloww-aaaa1111", ["1"]), free_entry("infloww-bbbb2222")], ids_on, routes_of,
                        ip_get(["198.51.100.7"] * 6))
    assert not any("exit_id" in r for r in rows)


def case_every_probe_result_counts_body_bytes_and_sweep_rows_do_not():
    for get, want in ((fake_get(200, 100)(), {"small_ms": 200, "mbit": 80.0, "bytes": 1_000_200}),
                      (fake_get(0, 0, ProxyError("refused"))(), {"error": "ProxyError", "bytes": 0}),
                      (fail_on_big(TimeoutError()), {"error": "TimeoutError", "bytes": 200}),
                      (status_get(429)(), {"error": "http_429", "bytes": 4})):
        assert sp.probe_one(get, {}, time.monotonic() + 30) == want, want
        rows = sp.probe_all([entry("infloww-aaaa1111", ["1"]), free_entry("infloww-bbbb2222")], ids_on, routes_of,
                            lambda: get)
        assert rows and not any("bytes" in r for r in rows), rows


def case_quality_against_previous_exit():
    for ips, prev_ips, kind in ((["198.51.100.1"] * 3, ["198.51.100.2"] * 3, "rotating"),
                                (["198.51.100.1"] * 3, ["198.51.100.1"] * 3, "clean"),
                                (["198.51.100.1"] * 3, ["2001:db8::1"] * 3, "clean"),
                                (["2001:db8::1"] * 3, ["2001:db8::2"] * 3, "rotating"),
                                (["198.51.100.1"] * 3, None, "clean"),
                                (["198.51.100.1"] * 3, [None] * 3, "clean")):
        prev = one_probe(prev_ips).get("exit_id") if prev_ips else None
        assert sp.quality(one_probe(ips), prev_exit=prev) == kind, (ips, prev_ips)


def case_quality_error_beats_previous_exit_change():
    prev = one_probe(["198.51.100.2"] * 3)["exit_id"]
    assert sp.quality({"error": "ProxyError"}, prev_exit=prev) == "dead"
    assert sp.quality({"error": "cap"}, prev_exit=prev) is None


def case_request_raising_after_deadline_reads_cap():
    def get(url, routes, timeout):
        time.sleep(0.1)
        raise TimeoutError()
    res = sp.probe_one(get, {}, time.monotonic() + 0.05)
    assert res.get("error") == "cap" and sp.quality(res) is None
    assert sp.probe_one(get, {}, time.monotonic() + 30)["error"] == "TimeoutError"


def case_no_request_starts_after_deadline_and_late_answers_read_cap():
    calls = []

    def get(url, routes, timeout):
        calls.append(url)
        time.sleep(0.06)
        return 10.0, 100, "198.51.100.2"
    assert sp.probe_one(get, {}, time.monotonic() - 1) == {"error": "cap", "bytes": 0} and calls == []
    assert sp.probe_one(get, {}, time.monotonic() + 0.03) == {"error": "cap", "bytes": 100} and len(calls) == 1

    def late_503(url, routes, timeout):
        time.sleep(0.06)
        raise sp.HttpStatus("http_503")
    assert sp.probe_one(late_503, {}, time.monotonic() + 0.03) == {"error": "cap", "bytes": 0}


def case_probe_many_runs_each_job_against_one_deadline_and_caps_the_rest():
    seen = []

    def probe(entry, deadline):
        seen.append(round(deadline - start, 1))
        if entry == "slow":
            time.sleep(3)
        return {"small_ms": 100, "mbit": 50.0, "who": entry}
    start = time.monotonic()
    out = sp.probe_many(["a", "slow", "b"], probe, workers=2, cap_s=0.3)
    assert time.monotonic() - start < 2.5
    assert out == [{"small_ms": 100, "mbit": 50.0, "who": "a"}, {"error": "cap", "bytes": 0},
                   {"small_ms": 100, "mbit": 50.0, "who": "b"}]
    assert seen == [0.3, 0.3, 0.3]


def case_probe_many_rejects_an_answer_that_lands_after_the_deadline():
    def probe(entry, deadline):
        time.sleep(0.5 if entry == "late" else 0)
        return {"who": entry, "bytes": 7}
    assert sp.probe_many(["late", "a"], probe, workers=2, cap_s=0.3) == [{"error": "cap", "bytes": 7},
                                                                         {"who": "a", "bytes": 7}]


def case_probe_many_takes_its_deadline_from_the_given_clock():
    seen = []
    out = sp.probe_many(["a", "b"], lambda job, deadline: seen.append(deadline) or {"who": job}, workers=2, cap_s=5,
                        clock=lambda: 1000.0)
    assert out == [{"who": "a"}, {"who": "b"}] and seen == [1005.0, 1005.0], (out, seen)


OLD_RELAY_PROXIES = '''
def load():
    secret = {"host": "203.0.113.9", "port": 8000, "username": "puser", "password": "hunter2pw"}
    return {"proxies": [{"label": "infloww-aaaa1111", "pool": True, "assigned_account_ids": ["7"], **secret},
                        {"label": "infloww-bbbb2222", "pool": True, **secret}]}


def _ids_on(p):
    return [str(i) for i in p.get("assigned_account_ids") or []]


def proxies_dict_for_requests(p):
    u = f"http://{p['username']}:{p['password']}@{p['host']}:{p['port']}"
    return {"http": u, "https": u}
'''

STUB_CURL = '''
import time


class _Resp:
    status_code = 200
    headers = {"cf-meta-ip": "198.51.100.4"}

    def __init__(self, n):
        self.content = b"x" * n


class Session:
    def get(self, url, proxies, timeout):
        time.sleep(0.01)
        return _Resp(int(url.rsplit("=", 1)[1]))
'''


def case_piped_into_old_relay_prints_probe_rows():
    tmp_path = Path(tempfile.mkdtemp())
    (tmp_path / "proxies.py").write_text(OLD_RELAY_PROXIES)
    (tmp_path / "curl_cffi").mkdir()
    (tmp_path / "curl_cffi" / "__init__.py").write_text("")
    (tmp_path / "curl_cffi" / "requests.py").write_text(STUB_CURL)
    r = subprocess.run(["python3", "-I", "-"], stdin=SERVICE_PROBE.open(), capture_output=True, text=True,
                       env={**os.environ, "PH_SVC": str(tmp_path)}, timeout=60)
    assert r.returncode == 0, r.stderr
    rows = json.loads(r.stdout.strip().splitlines()[-1])
    assert [(x["label"], x.get("ids"), x.get("free")) for x in rows] == [
        ("infloww-aaaa1111", ["7"], None), ("infloww-bbbb2222", None, True)]
    assert all("mbit" in x and "error" not in x and "marked" not in x and "exit_id" not in x for x in rows)
    assert not any(s in r.stdout for s in ("puser", "hunter2pw", "203.0.113.9", "198.51.100.4"))


def case_bound_custom_proxy_gets_the_small_url_only_and_is_graded_on_latency():
    urls = []

    def session():
        def get(url, routes, timeout):
            urls.append(url)
            return (200, sp.BIG_BYTES, None) if url == sp.BIG_URL else (200, 100, None)
        return get
    rows = sp.probe_all([entry("own", ["1"], pool=False)], ids_on, routes_of, session)
    assert set(urls) == {sp.SMALL_URL}, urls
    assert rows == [{"label": rows[0]["label"], "ids": ["1"], "small_ms": 200, "small_only": True}], rows
    assert sp.level(rows[0]) == "ok" and sp.level({**rows[0], "small_ms": 700}) == "watch"
    assert sp.level({"small_ms": 200}) == "alert" and sp.level({"small_ms": 200, "mbit": None}) == "alert"


def case_probe_all_flags_marked_entries_only_and_hides_credentials():
    rows = sp.probe_all([{**entry("infloww-aaaa1111", ["1"]), "pool": True, "quality": "slow"},
                         {**entry("infloww-cccc3333", ["2"]), "pool": True},
                         free_entry("infloww-bbbb2222", quality="dead", quality_since="2026-12-09T21:30:00Z"),
                         free_entry("infloww-dddd4444", quality=None),
                         free_entry("infloww-eeee5555", quality="bogus")],
                        ids_on, routes_of, fake_get(200, 100))
    assert {r["label"]: r.get("marked") for r in rows} == {
        "infloww-aaaa1111": True, "infloww-cccc3333": None, "infloww-bbbb2222": True,
        "infloww-dddd4444": None, "infloww-eeee5555": None}
    assert not any(s in json.dumps(rows) for s in ("puser", "hunter2pw", "203.0.113.9", "quality"))


if __name__ == "__main__":
    _harness.run()
