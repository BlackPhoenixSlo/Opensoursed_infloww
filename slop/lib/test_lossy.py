import asyncio

import pytest

from slop.lib import lossy

N = 20_000


@pytest.mark.parametrize("seed", [1, 2, 7, 1234])
def test_abort_rate_between_1_and_5_percent(seed):
    aborted = sum(lossy.pick(seed, n)[0] for n in range(N))
    assert 0.01 * N <= aborted <= 0.05 * N


@pytest.mark.parametrize("seed", [1, 99])
def test_jitter_spans_0_to_800_ms(seed):
    jit = [lossy.pick(seed, n)[1] for n in range(N)]
    assert min(jit) == 0 and max(jit) == lossy.JITTER_MS == 800
    assert all(isinstance(j, int) for j in jit)


@pytest.mark.parametrize("seed", range(20))
def test_every_33_requests_lose_one(seed):
    assert sum(lossy.pick(seed, n)[0] for n in range(33)) == 1


def test_same_seed_same_picks():
    assert [lossy.pick(3, n) for n in range(500)] == [lossy.pick(3, n) for n in range(500)]


def test_other_seed_other_picks():
    assert [lossy.pick(3, n) for n in range(500)] != [lossy.pick(4, n) for n in range(500)]


@pytest.mark.parametrize("url, hit", [
    ("http://127.0.0.1:3011/api/of/v2/chats/5/messages", True),
    ("http://127.0.0.1:3011/api/of/v2/chats?limit=25", True),
    ("http://127.0.0.1:3011/api/img?u=x", True),
    ("http://127.0.0.1:3011/api/build-id", True),
    ("http://127.0.0.1:3011/admin/perflog/ingest", False),
    ("http://127.0.0.1:3011/events", False),
    ("http://127.0.0.1:3011/admin/screens/chat", False),
])
def test_only_api_requests_are_lossy(url, hit):
    assert lossy.lossy(url) == hit


class _Cdp:
    def __init__(self, broken: set[str]):
        self.broken, self.sent = broken, []

    async def send(self, method, params):
        self.sent.append(method)
        if method in self.broken:
            raise RuntimeError("Invalid InterceptionId")


def _paused(rid="1", path="/api/of/v2/chats", **extra):
    return {"requestId": rid, "request": {"url": f"http://127.0.0.1:3011{path}", "method": "GET"}, **extra}


def test_failed_continue_is_recorded_and_failed_explicitly():
    loss, cdp = lossy.Loss(1), _Cdp({"Fetch.continueRequest"})
    loss.n = next(n for n in range(33) if not lossy.pick(1, n)[0])
    asyncio.run(loss._paused(cdp, _paused()))
    assert loss.stats()["failed"] == ["request /api/of/v2/chats: RuntimeError"]
    assert cdp.sent == ["Fetch.continueRequest", "Fetch.failRequest"]


def test_response_stage_holds_the_saved_jitter_then_continues():
    loss, cdp = lossy.Loss(1), _Cdp(set())
    loss._held["7"] = 0
    asyncio.run(loss._paused(cdp, _paused("7", responseStatusCode=200)))
    assert cdp.sent == ["Fetch.continueResponse"] and "7" not in loss._held and loss.stats()["failed"] == []
