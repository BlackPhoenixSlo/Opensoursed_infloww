from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import of_paging
from of_client import OFClient, OFDeniedError
from send_tripwire import CellHeld


class _Resp:
    def __init__(self, status_code: int, payload=None, *, bad_json: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload


class _HttpErr(Exception):
    def __init__(self, status_code: int, payload=None, *, bad_json: bool = False):
        super().__init__(f"HTTP {status_code}")
        self.response = _Resp(status_code, payload, bad_json=bad_json)


def test_of_client_uses_500_chunk_and_default_stays_100():
    assert OFClient.LIST_ADD_BATCH == 500
    seen_of: list[int] = []
    of_like = SimpleNamespace(
        LIST_ADD_BATCH=OFClient.LIST_ADD_BATCH,
        add_users_to_lists=lambda body: (seen_of.append(len(next(iter(body.values())))), body)[1],
    )
    ok, fb = of_paging.batch_add_users(of_like, 99, list(range(1, 1202)))
    assert seen_of == [500, 500, 201] and len(ok) == 1201 and fb == []

    seen_other: list[int] = []
    other = SimpleNamespace(
        add_users_to_lists=lambda body: (seen_other.append(len(next(iter(body.values())))), body)[1],
    )
    ok2, fb2 = of_paging.batch_add_users(other, 99, list(range(1, 251)))
    assert seen_other == [100, 100, 50] and len(ok2) == 250 and fb2 == []

    seen_override: list[int] = []
    ok3, fb3 = of_paging.batch_add_users(
        SimpleNamespace(
            LIST_ADD_BATCH=500,
            add_users_to_lists=lambda body: (seen_override.append(len(next(iter(body.values())))), body)[1],
        ),
        99, list(range(1, 121)), chunk_size=50,
    )
    assert seen_override == [50, 50, 20] and len(ok3) == 120 and fb3 == []


def test_400_with_bad_ids_strips_and_retries_once():
    calls: list[list[int]] = []

    def add(body):
        ids = list(body["42"])
        calls.append(ids)
        if len(calls) == 1:
            raise _HttpErr(400, {"errors": {"42": {"2": ["User not found"], "4": ["User not found"], "999": ["User not found"]}}})
        return {"42": [u for u in ids if u != 5]}

    client = SimpleNamespace(LIST_ADD_BATCH=500, add_users_to_lists=add)
    ok, fb = of_paging.batch_add_users(client, 42, [1, 2, 3, 4, 5])
    assert calls == [[1, 2, 3, 4, 5], [1, 3, 5]]
    assert ok == [1, 3]
    assert fb == [2, 4, 5]


def test_400_all_bad_or_malformed_or_wrong_list_does_not_retry():
    for err in (
        _HttpErr(400, {"errors": {"42": {"1": ["User not found"], "2": ["User not found"]}}}),
        _HttpErr(400, None, bad_json=True),
        _HttpErr(400, {"errors": {"999": {"1": ["User not found"]}}}),
        _HttpErr(400, {"error": "oops"}),
        _HttpErr(422, {"errors": {"42": {"1": ["User not found"]}}}),
    ):
        calls = 0

        def add(_body, _e=err):
            nonlocal calls
            calls += 1
            raise _e

        ok, fb = of_paging.batch_add_users(SimpleNamespace(add_users_to_lists=add), 42, [1, 2])
        assert calls == 1 and ok == [] and fb == [1, 2]


def test_second_400_falls_back_without_third_try():
    calls = 0

    def add(_body):
        nonlocal calls
        calls += 1
        raise _HttpErr(400, {"errors": {"42": {"1": ["User not found"]}}})

    ok, fb = of_paging.batch_add_users(SimpleNamespace(add_users_to_lists=add), 42, [1, 2, 3])
    assert calls == 2 and ok == [] and fb == [1, 2, 3]


def test_non_fallback_error_on_first_or_retry_propagates():
    for exc in (_HttpErr(429), _HttpErr(500), TimeoutError("curl 28"), CellHeld(SimpleNamespace(why="held")), OFDeniedError("denied")):
        calls = 0

        def add(_body, _exc=exc):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise _HttpErr(400, {"errors": {"42": {"1": ["User not found"]}}})
            raise _exc

        raised = False
        try:
            of_paging.batch_add_users(SimpleNamespace(add_users_to_lists=add), 42, [1, 2, 3])
        except Exception as got:
            raised = got is exc
        assert raised, exc


def test_list_add_batch_none_falls_back_to_default():
    seen: list[int] = []
    client = SimpleNamespace(
        LIST_ADD_BATCH=None,
        add_users_to_lists=lambda body: (seen.append(len(next(iter(body.values())))), body)[1],
    )
    assert of_paging.list_add_batch_size(client) == of_paging.LIST_PAGE
    ok, fb = of_paging.batch_add_users(client, 7, list(range(1, 251)))
    assert seen == [100, 100, 50] and len(ok) == 250 and fb == []


def test_split_rejected_ids_separates_unlistable_from_other():
    err = _HttpErr(400, {"errors": {"42": {
        "1": ["User not found"],
        "2": "Unable to add user to user list",
        "3": ["Temporarily locked"],
        "99": ["User not found"],
    }}})
    dead, other = of_paging.split_rejected_ids(err, 42, [1, 2, 3, 4])
    assert dead == {1, 2} and other == {3}


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
