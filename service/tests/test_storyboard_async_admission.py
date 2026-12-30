#!/usr/bin/env python3
from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import inspect  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from urllib.parse import urlencode  # noqa: E402

import anyio.to_thread  # noqa: E402
import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"storyboard_async_test_{uuid.uuid4().hex}"
os.environ["STORYBOARD_DIR"] = str(_TMP / "storyboard")
os.environ["STORYBOARD_BUILD_CONCURRENCY"] = "2"

import admission  # noqa: E402
import server  # noqa: E402
import storyboard  # noqa: E402

_APP = FastAPI()
_APP.include_router(storyboard.router)
_APP.include_router(storyboard.stats_router)


@contextlib.contextmanager
def _rig(*, cap: int = 2, wait_s: float = 10.0, dl_fn=None, extract_fn=None):
    real_lane = admission.STORYBOARD_BUILD
    real_dl = storyboard._storyboard_download
    real_extract = storyboard._storyboard_extract_batch
    admission.STORYBOARD_BUILD = lane = admission.Lane("storyboard_build", "NO_SUCH_ENV", cap, wait_s)
    if dl_fn is not None:
        storyboard._storyboard_download = dl_fn
    if extract_fn is not None:
        storyboard._storyboard_extract_batch = extract_fn
    try:
        yield lane
    finally:
        admission.STORYBOARD_BUILD = real_lane
        storyboard._storyboard_download = real_dl
        storyboard._storyboard_extract_batch = real_extract


def _vid(name: str) -> str:
    return f"https://cdn2.onlyfans.com/files/v/vv/{name}/clip.mp4?Policy=P&Signature=s1&Key-Pair-Id=K"


def case_scrub_burst_holds_no_waiter_threads():
    lock = threading.Lock()
    builds: list[str] = []
    live_builds = 0
    peak_builds = 0
    hold_started = threading.Event()
    release_first = threading.Event()

    def _fake_dl(request, u, src_path, session_id=None, media_id=None):
        nonlocal live_builds, peak_builds
        with lock:
            builds.append(u)
            live_builds += 1
            peak_builds = max(peak_builds, live_builds)
        src_path.parent.mkdir(parents=True, exist_ok=True)
        src_path.write_bytes(b"mp4")
        hold_started.set()
        release_first.wait(timeout=2.0)
        time.sleep(0.03)
        return True

    def _fake_extract(src_path, dest, indices, dur):
        nonlocal live_builds
        try:
            for idx in indices:
                (dest / f"{idx}.jpg").write_bytes(b"\xff\xd8\xff\xd9")
            return True
        finally:
            with lock:
                live_builds -= 1

    async def _go():
        lim = anyio.to_thread.current_default_thread_limiter()
        lim.total_tokens = 64
        peak_borrowed = 0
        done = asyncio.Event()

        async def _sample():
            nonlocal peak_borrowed
            while not done.is_set():
                peak_borrowed = max(peak_borrowed, lim.borrowed_tokens)
                await asyncio.sleep(0.005)

        vids = [_vid(f"burst_{v}") for v in range(6)]
        sampler = asyncio.create_task(_sample())
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP), base_url="http://test") as client:
                tasks = [
                    asyncio.create_task(client.get(f"/img/scrub?{urlencode({'u': u, 'i': fi, 'dur': 12})}"))
                    for u in vids
                    for fi in range(6)
                ]
                for _ in range(100):
                    if hold_started.is_set():
                        break
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.08)
                borrowed_while_queued = lim.borrowed_tokens
                peak_borrowed = max(peak_borrowed, borrowed_while_queued)
                release_first.set()
                resps = await asyncio.gather(*tasks)
        finally:
            done.set()
            await sampler
        return resps, borrowed_while_queued, peak_borrowed

    with _rig(cap=2, wait_s=10.0, dl_fn=_fake_dl, extract_fn=_fake_extract) as lane:
        resps, borrowed_while_queued, peak_borrowed = asyncio.run(_go())

    assert all(r.status_code == 200 for r in resps), [r.status_code for r in resps]
    assert len(builds) == 6, f"expected 1 build per video (6), got {len(builds)}"
    assert peak_builds <= 2, f"concurrent builds exceeded cap=2: {peak_builds}"
    assert borrowed_while_queued <= 2, (
        f"36 concurrent /img/scrub requests borrowed {borrowed_while_queued} AnyIO threads while queued (cap=2)"
    )
    assert lane.busy == 0 and lane.rejected == 0
    stats = storyboard.admin_storyboard_stats()
    assert stats.get("inflight") == 0, stats


def case_cancel_and_error_release_slot_and_unblock_waiters():
    calls = {"err": 0, "cancel": 0}
    lock = threading.Lock()

    def _err_dl(request, u, src_path, session_id=None, media_id=None):
        with lock:
            calls["err"] += 1
        time.sleep(0.05)
        return False

    with _rig(cap=2, wait_s=5.0, dl_fn=_err_dl) as lane:
        async def _go_err():
            u = _vid("broken_clip")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP), base_url="http://test") as client:
                return await asyncio.gather(*(
                    client.get(f"/img/scrub?{urlencode({'u': u, 'i': fi, 'dur': 12})}")
                    for fi in range(6)
                ))

        resps = asyncio.run(_go_err())
        assert all(r.status_code == 502 for r in resps), [r.status_code for r in resps]
        assert calls["err"] == 1, f"failed storyboard should not trigger 6 duplicate downloads: {calls['err']}"
        assert lane.busy == 0 and storyboard.admin_storyboard_stats().get("inflight") == 0

    def _ok_dl(request, u, src_path, session_id=None, media_id=None):
        with lock:
            calls["cancel"] += 1
        src_path.parent.mkdir(parents=True, exist_ok=True)
        src_path.write_bytes(b"mp4")
        return True

    def _ok_extract(src_path, dest, indices, dur):
        for idx in indices:
            (dest / f"{idx}.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        return True

    with _rig(cap=1, wait_s=5.0, dl_fn=_ok_dl, extract_fn=_ok_extract) as lane:
        assert lane.enter("saturate")

        async def _go_cancel():
            u = _vid("cancel_queued")
            h = storyboard._video_path_hash(u)
            t1 = asyncio.create_task(storyboard._ensure_storyboard_frame_async(object(), u, h, 0, hint_duration=12.0))
            await asyncio.sleep(0.03)
            t2 = asyncio.create_task(storyboard._ensure_storyboard_frame_async(object(), u, h, 1, hint_duration=12.0))
            await asyncio.sleep(0.03)
            t1.cancel()
            try:
                await t1
            except asyncio.CancelledError:
                pass
            lane.exit()
            return await asyncio.wait_for(t2, timeout=3.0)

        try:
            ok = asyncio.run(_go_cancel())
        except BaseException:
            if lane.busy:
                lane.exit()
            raise
        assert ok is True
        assert calls["cancel"] == 1
        assert lane.busy == 0 and storyboard.admin_storyboard_stats().get("inflight") == 0


def case_scrub_endpoints_are_async():
    assert inspect.iscoroutinefunction(storyboard.proxy_image_scrub), "proxy_image_scrub must be async def"
    assert inspect.iscoroutinefunction(storyboard.cancel_storyboard_build), "cancel_storyboard_build must be async def"

    async def _go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP), base_url="http://test") as client:
            r = await client.post(f"/img/scrub/cancel?{urlencode({'u': _vid('c'), 'sid': 'hover-1'})}")
            return r.status_code, r.json()

    st, body = asyncio.run(_go())
    assert st == 200 and body == {"ok": True, "found": False}, (st, body)


def case_cancel_of_hover_a_never_fails_hover_b():
    lock = threading.Lock()
    downloads: dict[str, int] = {}

    class _FakeCdnResp:
        def __init__(self, chunks: list[bytes], chunk_delay_s: float) -> None:
            self._chunks = chunks
            self._chunk_delay_s = chunk_delay_s
            self.status_code = 200
            self.headers = {"content-length": str(sum(len(c) for c in chunks))}

        def iter_content(self, chunk_size: int = 262144):
            for c in self._chunks:
                if self._chunk_delay_s:
                    time.sleep(self._chunk_delay_s)
                yield c

        def close(self) -> None:
            pass

    class _FakeCdnClient:
        account_id = "acct-sb"
        timeout_s = 30

        def __init__(self, get_fn) -> None:
            self.http = self
            self._get_fn = get_fn

        def get(self, u, timeout=None, stream=False, headers=None):
            return self._get_fn(u)

    def _ok_extract(src_path, dest, indices, dur):
        for idx in indices:
            (dest / f"{idx}.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        return True

    def _run_case(name: str, *, mode: str):
        u = _vid(f"cross_hover_{name}")
        first_entered = threading.Event()
        release_chunk = threading.Event()

        def _get(url: str):
            with lock:
                downloads[name] = downloads.get(name, 0) + 1
                n = downloads[name]
            if n == 1:
                first_entered.set()
                if mode == "slow_first_byte":
                    time.sleep(0.55)
                    return _FakeCdnResp([b"A" * 1024, b"B" * 1024, b"C" * 1024], 0.01)
                return _FakeCdnResp([b"A" * 1024, b"B" * 1024, b"C" * 1024, b"D" * 1024], 0.08)
            return _FakeCdnResp([b"OK" * 512], 0.0)

        real_get_client = server._get_client
        server._get_client = lambda req: _FakeCdnClient(_get)
        try:
            with _rig(cap=2, wait_s=10.0, extract_fn=_ok_extract) as lane:
                async def _go():
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP), base_url="http://test") as client:
                        tasks_a = [
                            asyncio.create_task(
                                client.get(f"/img/scrub?{urlencode({'u': u, 'i': fi, 'dur': 12, 'sid': f'sid-a-{name}'})}")
                            )
                            for fi in range(12)
                        ]
                        for _ in range(100):
                            if first_entered.is_set():
                                break
                            await asyncio.sleep(0.01)
                        assert first_entered.is_set(), f"{name}: hover A never started download"

                        if mode == "b_waiting":
                            tasks_b = [
                                asyncio.create_task(
                                    client.get(f"/img/scrub?{urlencode({'u': u, 'i': fi, 'dur': 12, 'sid': f'sid-b-{name}'})}")
                                )
                                for fi in range(12)
                            ]
                            await asyncio.sleep(0.04)
                            rc = await client.post(f"/img/scrub/cancel?{urlencode({'u': u, 'sid': f'sid-a-{name}'})}")
                            assert rc.status_code == 200 and rc.json() == {"ok": True, "found": True}, rc.json()
                        elif mode == "b_after_cancel":
                            rc = await client.post(f"/img/scrub/cancel?{urlencode({'u': u, 'sid': f'sid-a-{name}'})}")
                            assert rc.status_code == 200 and rc.json() == {"ok": True, "found": True}, rc.json()
                            tasks_b = [
                                asyncio.create_task(
                                    client.get(f"/img/scrub?{urlencode({'u': u, 'i': fi, 'dur': 12, 'sid': f'sid-b-{name}'})}")
                                )
                                for fi in range(12)
                            ]
                        else:
                            rc = await client.post(f"/img/scrub/cancel?{urlencode({'u': u, 'sid': f'sid-a-{name}'})}")
                            assert rc.status_code == 200 and rc.json() == {"ok": True, "found": True}, rc.json()
                            await asyncio.sleep(0.2)
                            tasks_b = [
                                asyncio.create_task(
                                    client.get(f"/img/scrub?{urlencode({'u': u, 'i': fi, 'dur': 12, 'sid': f'sid-b-{name}'})}")
                                )
                                for fi in range(12)
                            ]

                        resps_a = await asyncio.gather(*tasks_a)
                        resps_b = await asyncio.gather(*tasks_b)
                        return [r.status_code for r in resps_a], [r.status_code for r in resps_b]

                st_a, st_b = asyncio.run(_go())
                assert st_b == [200] * 12, f"{name} ({mode}): hover B failed after hover A cancel: {st_b}"
                assert lane.busy == 0 and storyboard.admin_storyboard_stats().get("inflight") == 0
                assert downloads[name] == 2, f"{name}: expected 2 downloads (A cancelled + B built), got {downloads[name]}"
                return st_a
        finally:
            server._get_client = real_get_client

    _run_case("waiting", mode="b_waiting")
    _run_case("after_cancel", mode="b_after_cancel")
    _run_case("slow_first_byte", mode="slow_first_byte")

    u_multi = _vid("cross_hover_multi_cancel")
    seen_sids: list[str] = []
    started_sids: dict[str, threading.Event] = {s: threading.Event() for s in ("sid-1", "sid-2", "sid-b")}

    def _multi_dl(request, u, src_path, session_id=None, media_id=None):
        with lock:
            seen_sids.append(str(session_id))
        ev = storyboard._storyboard_register_session(session_id) if session_id else None
        try:
            if session_id in started_sids:
                started_sids[session_id].set()
            if session_id in ("sid-1", "sid-2"):
                ev.wait(timeout=2.0)
                if ev.is_set():
                    return None
                return False
            src_path.parent.mkdir(parents=True, exist_ok=True)
            src_path.write_bytes(b"mp4")
            return True
        finally:
            if session_id:
                storyboard._storyboard_release_session(session_id)

    with _rig(cap=2, wait_s=10.0, dl_fn=_multi_dl, extract_fn=_ok_extract) as lane:
        async def _go_multi():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP), base_url="http://test") as client:
                t1 = asyncio.create_task(client.get(f"/img/scrub?{urlencode({'u': u_multi, 'i': 0, 'dur': 12, 'sid': 'sid-1'})}"))
                while not started_sids["sid-1"].is_set():
                    await asyncio.sleep(0.01)
                t2 = asyncio.create_task(client.get(f"/img/scrub?{urlencode({'u': u_multi, 'i': 1, 'dur': 12, 'sid': 'sid-2'})}"))
                await asyncio.sleep(0.02)
                tb = [
                    asyncio.create_task(client.get(f"/img/scrub?{urlencode({'u': u_multi, 'i': fi, 'dur': 12, 'sid': 'sid-b'})}"))
                    for fi in range(12)
                ]
                await asyncio.sleep(0.02)
                await client.post(f"/img/scrub/cancel?{urlencode({'u': u_multi, 'sid': 'sid-1'})}")
                for _ in range(100):
                    if started_sids["sid-2"].is_set() or started_sids["sid-b"].is_set():
                        break
                    await asyncio.sleep(0.01)
                if started_sids["sid-2"].is_set():
                    await client.post(f"/img/scrub/cancel?{urlencode({'u': u_multi, 'sid': 'sid-2'})}")
                await asyncio.gather(t1, t2)
                return [r.status_code for r in await asyncio.gather(*tb)]

        st_b_multi = asyncio.run(_go_multi())
        assert st_b_multi == [200] * 12, f"hover B failed after 2 consecutive cancelled hovers: {st_b_multi} sids={seen_sids}"
        assert seen_sids == ["sid-1", "sid-2", "sid-b"], f"expected 2 cancelled rounds before B led, got {seen_sids}"
        assert lane.busy == 0 and storyboard.admin_storyboard_stats().get("inflight") == 0

    u_solo = _vid("solo_cancel")
    solo_calls = 0
    solo_started = threading.Event()

    def _solo_get(url: str):
        nonlocal solo_calls
        with lock:
            solo_calls += 1
        solo_started.set()
        return _FakeCdnResp([b"A" * 1024, b"B" * 1024, b"C" * 1024, b"D" * 1024], 0.08)

    real_get_client = server._get_client
    server._get_client = lambda req: _FakeCdnClient(_solo_get)
    try:
        with _rig(cap=2, wait_s=10.0, extract_fn=_ok_extract) as lane:
            async def _go_solo():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_APP), base_url="http://test") as client:
                    tasks = [
                        asyncio.create_task(client.get(f"/img/scrub?{urlencode({'u': u_solo, 'i': fi, 'dur': 12, 'sid': 'sid-solo'})}"))
                        for fi in range(6)
                    ]
                    for _ in range(100):
                        if solo_started.is_set():
                            break
                        await asyncio.sleep(0.01)
                    await asyncio.sleep(0.03)
                    await client.post(f"/img/scrub/cancel?{urlencode({'u': u_solo, 'sid': 'sid-solo'})}")
                    return [r.status_code for r in await asyncio.gather(*tasks)]

            st_solo = asyncio.run(_go_solo())
            assert st_solo == [502] * 6, st_solo
            assert solo_calls == 1, f"cancelled sid's own followers must not restart download: {solo_calls}"
            assert lane.busy == 0 and storyboard.admin_storyboard_stats().get("inflight") == 0
    finally:
        server._get_client = real_get_client


_harness.run(
    case_scrub_endpoints_are_async,
    case_scrub_burst_holds_no_waiter_threads,
    case_cancel_and_error_release_slot_and_unblock_waiters,
    case_cancel_of_hover_a_never_fails_hover_b,
)
