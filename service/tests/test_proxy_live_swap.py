from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import proxies  # noqa: E402

_TICK = [10**18]


def _entry(label: str, ids: list[str]) -> dict:
    return {"label": label, "scheme": "http", "host": f"{label}.invalid", "port": 8080, "assigned_account_ids": ids}


def _external(text: str) -> None:
    proxies.REGISTRY_PATH.write_text(text)
    _TICK[0] += 10**9
    os.utime(proxies.REGISTRY_PATH, ns=(_TICK[0], _TICK[0]))


def _write(*entries: dict) -> None:
    _external(json.dumps({"proxies": list(entries)}))


class _Switched:
    def __enter__(self) -> list[list[str]]:
        self.seen: list[list[str]] = []
        proxies._switch_listeners.append(self.seen.append)
        return self.seen

    def __exit__(self, *_: object) -> None:
        proxies._switch_listeners.remove(self.seen.append)


def _fresh() -> None:
    proxies.REGISTRY_PATH = Path(tempfile.mkdtemp(prefix="proxy_live_")) / "proxies.json"
    proxies._last_good_text = None
    proxies._torn_logged = False
    _write(_entry("a", ["1", "2"]), _entry("b", []))
    proxies.seed_external()


def case_external_write_fires_once() -> None:
    _fresh()
    with _Switched() as seen:
        _write(_entry("a", ["1"]), _entry("b", ["2"]))
        proxies.poll_external()
        proxies.poll_external()
    assert seen == [["2"]], seen


def case_own_save_does_not_double_fire() -> None:
    _fresh()
    with _Switched() as seen:
        proxies.save({"proxies": [_entry("a", ["1"]), _entry("b", ["2"])]})
        proxies.poll_external()
    assert seen == [["2"]], seen


def case_unpolled_external_write_then_save_fires_both() -> None:
    _fresh()
    with _Switched() as seen:
        _write(_entry("a", ["1"]), _entry("b", ["2"]))
        proxies.save({"proxies": [_entry("a", []), _entry("b", ["1", "2"])]})
        proxies.poll_external()
    assert seen == [["1", "2"]], seen


def case_torn_file_waits_for_recovery() -> None:
    _fresh()
    with _Switched() as seen:
        _external('{"proxies": [{"lab')
        proxies.poll_external()
        assert seen == [], seen
        proxies.poll_external()
        assert seen == [], seen
        _write(_entry("a", []), _entry("b", ["1", "2"]))
        proxies.poll_external()
    assert seen == [["1", "2"]], seen


def case_unchanged_stat_skips_the_read() -> None:
    _fresh()
    real, reads = proxies.registry, []

    def counted():
        reads.append(1)
        return real()
    proxies.registry = counted
    try:
        proxies.poll_external()
    finally:
        proxies.registry = real
    assert reads == [], reads


def case_unseeded_poll_only_seeds() -> None:
    _fresh()
    proxies._last_egress = None
    with _Switched() as seen:
        _write(_entry("a", ["1"]), _entry("b", ["2"]))
        proxies.poll_external()
        assert seen == [], seen
        _write(_entry("a", []), _entry("b", ["1", "2"]))
        proxies.poll_external()
    assert seen == [["1"]], seen


def case_missing_file_fires_nothing() -> None:
    _fresh()
    with _Switched() as seen:
        proxies.REGISTRY_PATH.unlink()
        proxies.poll_external()
    assert seen == [], seen


_harness.run()
