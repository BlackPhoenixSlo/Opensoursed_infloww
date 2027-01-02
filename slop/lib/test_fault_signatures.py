from __future__ import annotations

import asyncio
import contextlib
import importlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from slop.lib import faults

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def service(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'relay.db'}")
    monkeypatch.syspath_prepend(str(ROOT / "service"))
    return importlib.import_module


def _spy(monkeypatch, module, name):
    spy = mock.create_autospec(getattr(module, name))
    monkeypatch.setattr(module, name, spy)
    return spy


def test_lossy_transcode_forwards_what_it_was_given(service, monkeypatch):
    et = service("event_transcoder")
    real, prior = _spy(monkeypatch, et, "transcode"), object()
    faults._transcoder_drops_1_in_10()

    async def go():
        await et.transcode({"x": 1})
        await et.transcode({"x": 2}, prior)
        for _ in range(10):
            await et.transcode({"api2_chat_message": {}}, prior)
    asyncio.run(go())
    assert real.await_args_list[:2] == [mock.call({"x": 1}), mock.call({"x": 2}, prior)]
    assert real.await_count == 11


def _dm(i: int) -> dict:
    return {"__account_id": "7", "api2_chat_message": {"id": i, "fromUser": {"id": 42}}}


def test_reordered_broadcast_keeps_each_events_own_args(service, monkeypatch):
    events = service("events")
    real = _spy(monkeypatch, events, "broadcast")
    faults._sse_fanout_reorders_within_thread()

    async def go():
        await events.broadcast({"x": 1}, ring=False)
        for i in range(1, 5):
            await events.broadcast(_dm(i))
        await events.broadcast(_dm(5), ring=False)
        await events.broadcast(_dm(6), ring=True)
    asyncio.run(go())
    assert real.await_args_list == [mock.call({"x": 1}, ring=False), *(mock.call(_dm(i)) for i in range(1, 5)),
                                    mock.call(_dm(6), ring=True), mock.call(_dm(5), ring=False)]


def test_held_broadcast_is_flushed_with_its_own_args(service, monkeypatch):
    events = service("events")
    real = _spy(monkeypatch, events, "broadcast")
    faults._sse_fanout_reorders_within_thread()

    async def go():
        loop = asyncio.get_running_loop()
        loop.call_later = lambda _s, fn, *a: loop.call_soon(fn, *a)
        for i in range(1, 6):
            await events.broadcast(_dm(i), ring=False)
        assert real.await_count == 4
        for _ in range(3):
            await asyncio.sleep(0)
    asyncio.run(go())
    assert real.await_args_list[4:] == [mock.call(_dm(5), ring=False)]


@pytest.fixture
def dead_claim(service, monkeypatch):
    ah = service("account_health")
    seen = SimpleNamespace(added=[], announced=[], told=[])

    class Session:
        async def execute(self, _q):
            await asyncio.sleep(0)
            return SimpleNamespace(scalar_one_or_none=lambda: None)

        def add(self, row):
            seen.added.append((row.account_id, row.session_dead_reason))

    @contextlib.asynccontextmanager
    async def get_session():
        yield Session()

    async def notify(account_id, reason, _at):
        seen.told.append((account_id, reason))
    monkeypatch.setattr(ah, "get_session", get_session)
    monkeypatch.setattr(ah, "_announce", lambda _s, _type, aid, **_f: seen.announced.append(aid))
    monkeypatch.setattr(ah, "mark_session_dead", ah.mark_session_dead)
    monkeypatch.setitem(sys.modules, "notifications_api", SimpleNamespace(notify_session_dead=notify))
    faults._session_dead_claim_not_atomic()
    return ah, seen


def test_dead_claim_fake_takes_current(dead_claim):
    ah, seen = dead_claim
    assert asyncio.run(ah.mark_session_dead("7", "otp", current=lambda: False)) is False
    assert (seen.added, seen.announced, seen.told) == ([], [], [])
    assert asyncio.run(ah.mark_session_dead("7", "otp", current=lambda: True)) is True
    assert (seen.added, seen.announced, seen.told) == ([("7", "otp")], ["7"], [("7", "otp")])


def test_dead_claim_fake_replaced_after_the_write_tells_nobody(dead_claim):
    ah, seen = dead_claim
    answers = iter((True, False))
    assert asyncio.run(ah.mark_session_dead("7", "otp", current=lambda: next(answers))) is True
    assert seen.added == [("7", "otp")] and seen.told == []


def test_dead_claim_fake_still_races(dead_claim):
    ah, seen = dead_claim

    async def go():
        return await asyncio.gather(ah.mark_session_dead("7", "a"), ah.mark_session_dead("7", "b", current=lambda: True))
    assert asyncio.run(go()) == [True, True] and len(seen.told) == 2


def test_error_dropping_counter_forwards_bytes(service, monkeypatch):
    counter = service("of_call_counter")
    real = _spy(monkeypatch, counter, "record")
    faults._of_counter_drops_errors()
    kw = {"rx_bytes": 10, "tx_bytes": 2, "proxied": True}
    counter.record("7", "GET", "/u", 200, **kw)
    counter.record("7", "GET", "/u", 429, **kw)
    counter.record("7", "GET", "/u", None)
    assert real.call_args_list == [mock.call("7", "GET", "/u", 200, **kw)]


def test_promo_proof_relay_forwards_prior(service, monkeypatch):
    spec = importlib.util.spec_from_file_location("promo_proof_relay", ROOT / "scripts/demo-shots/promo_proof_relay.py")
    proof = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proof)
    monkeypatch.setattr(proof, "_guard_curl_cffi", lambda: None)
    monkeypatch.setattr(proof, "_real_supervisor", lambda: None)
    for name in ("automation_executor", "employees", "server"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    et, prior = service("event_transcoder"), object()
    service("events")
    real = _spy(monkeypatch, et, "transcode")
    proof._wire(SimpleNamespace(on_event=lambda _e: lambda fn: fn, add_api_route=lambda *_a, **_k: None))

    async def go():
        await et.transcode({"x": 1})
        await et.transcode({"x": 2}, prior)
    asyncio.run(go())
    assert real.await_args_list == [mock.call({"x": 1}), mock.call({"x": 2}, prior)]
    assert proof._stats["processed"] == 2
