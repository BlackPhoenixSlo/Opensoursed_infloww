#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import signal  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts  # noqa: E402
import chat_window  # noqa: E402
import platforms  # noqa: E402
import relay_cache  # noqa: E402
from unread_total_decide import WINDOW_KEY  # noqa: E402

TTL, SWR = 600.0, 600.0
MINE, THEIRS = "rs-mine", "rs-theirs"
ROOT = Path(tempfile.mkdtemp(prefix="relay_cache_restart_"))
SNAP = ROOT / "chatterly.list_windows.json"
accounts.SESSIONS_DIR = ROOT / "sessions"
accounts.ACCOUNTS_DIR = accounts.SESSIONS_DIR / "accounts"
accounts.MIGRATED_MARKER = accounts.SESSIONS_DIR / ".migrated"


def _account(aid: str, session: bool = True) -> str:
    accounts.upsert_account(aid)
    if session:
        (accounts.ACCOUNTS_DIR / aid / platforms.SESSION_FILES[0]).write_text("{}")
    return aid


for _aid in (MINE, THEIRS):
    _account(_aid)

OF_CALLS: list[str] = []


def _window(aid: str) -> dict:
    return {"list": [{"withUser": {"id": 11, "name": f"fan of {aid}"}, "unreadMessagesCount": 2}],
            "hasMore": True, "asked_at": 1, "fetched_at": 2}


def _fetcher(aid: str):
    async def fetch():
        OF_CALLS.append(aid)
        return {**_window(aid), "fresh": True}
    return fetch


async def _read(aid: str):
    return await relay_cache.get_or_fetch("list_chats", aid, WINDOW_KEY, TTL, _fetcher(aid),
                                          stale_while_revalidate=SWR)


def _restart(offset_s: float = 1e6) -> None:
    for store in (relay_cache._cache, relay_cache._held, relay_cache._locks, relay_cache._written,
                  relay_cache._failed, relay_cache._ns_grace):
        store.clear()
    relay_cache._revalidating.clear()
    relay_cache._unconfirmed.clear()
    real = time.monotonic
    relay_cache.time = types.SimpleNamespace(monotonic=lambda: real() + offset_s, time=time.time)


def _warm(*aids: str) -> None:
    _restart(0)
    relay_cache.time = time
    for aid in aids:
        relay_cache.put("list_chats", aid, WINDOW_KEY, _window(aid), TTL)


async def _restore(path: Path = SNAP) -> int:
    return await chat_window.restore_windows(SWR, path)


class _env:
    def __init__(self, **kv: str):
        self.kv, self.prev = kv, {}

    def __enter__(self):
        for k, v in self.kv.items():
            self.prev[k] = os.environ.get(k)
            os.environ[k] = v

    def __exit__(self, *_):
        for k, v in self.prev.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def _restored(aid: str):
    return relay_cache.peek("list_chats", aid, WINDOW_KEY)


async def _settle() -> None:
    for _ in range(50):
        if OF_CALLS and not relay_cache._revalidating:
            return
        await asyncio.sleep(0.01)


def _shift_saved(seconds: float) -> None:
    raw = json.loads(SNAP.read_text())
    for w in raw["windows"]:
        w["expires_wall"] -= seconds
    SNAP.write_text(json.dumps(raw))


async def case_held_window_served_after_restart_without_of_call():
    OF_CALLS.clear()
    _warm(MINE)
    assert chat_window.save_windows(SWR, SNAP) == 1
    _restart()
    assert await _restore() == 1
    assert not SNAP.exists(), "a consumed snapshot must not be loaded twice"
    assert _restored(MINE) == _window(MINE)
    assert chat_window.held_window(MINE) is None, "unconfirmed until OF answers"
    got = await _read(MINE)
    assert got == _window(MINE), got
    assert OF_CALLS == [], f"cold OF read after restart: {OF_CALLS}"
    await _settle()
    assert OF_CALLS == [MINE], f"the first read after boot revalidates once: {OF_CALLS}"


async def case_stale_window_served_then_revalidated():
    OF_CALLS.clear()
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    _shift_saved(TTL + SWR - 100)
    _restart()
    assert await _restore() == 1
    got = await _read(MINE)
    assert got == _window(MINE) and OF_CALLS == [], (got, OF_CALLS)
    await _settle()
    assert OF_CALLS == [MINE], f"SWR revalidate expected once: {OF_CALLS}"
    assert (await _read(MINE)).get("fresh") is True


async def case_window_past_ttl_plus_swr_dropped():
    OF_CALLS.clear()
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    _shift_saved(TTL + SWR + 1)
    _restart()
    assert await _restore() == 0
    assert chat_window.held_window(MINE) is None
    assert relay_cache.peek_held("list_chats", MINE, WINDOW_KEY) is None
    await _read(MINE)
    assert OF_CALLS == [MINE], OF_CALLS


async def case_dead_entry_not_saved():
    _warm(MINE)
    relay_cache._cache[("list_chats", MINE, WINDOW_KEY)] = (_window(MINE), time.monotonic() - SWR - 1)
    assert chat_window.save_windows(SWR, SNAP) == 0
    _restart()
    assert await _restore() == 0


async def case_only_the_badge_window_is_saved():
    _warm()
    relay_cache.put("list_chats", MINE, (10, 0, "recent", "unread", None, None), _window(MINE), TTL)
    relay_cache.put("get_chat", MINE, (11,), {"x": 1}, TTL)
    assert chat_window.save_windows(SWR, SNAP) == 0


async def case_deleted_or_readded_account_never_served():
    gone, readded = f"rs-gone-{uuid.uuid4().hex[:6]}", f"rs-readd-{uuid.uuid4().hex[:6]}"
    _account(gone)
    _account(readded)
    _warm(MINE, gone, readded)
    assert chat_window.save_windows(SWR, SNAP) == 3
    import shutil
    shutil.rmtree(accounts.ACCOUNTS_DIR / gone)
    meta = accounts.load_meta(readded)
    accounts.save_meta(readded, {**meta, "created_at": "2099-01-01T00:00:00+00:00"})
    _restart()
    assert await _restore() == 1
    assert _restored(gone) is None
    assert _restored(readded) is None
    assert _restored(MINE) is not None


async def case_other_actor_refused_before_the_cache():
    import auth
    import server
    from starlette.requests import Request
    from starlette.responses import Response

    _warm(THEIRS)
    chat_window.save_windows(SWR, SNAP)
    _restart()
    assert await _restore() == 1
    reached = []

    async def _call_next(_req):
        reached.append(1)
        return Response("handler", status_code=200)

    request = Request({"type": "http", "method": "GET", "path": "/api/of/v2/chats", "raw_path": b"/api/of/v2/chats",
                       "query_string": b"", "headers": [(b"x-account-id", THEIRS.encode())], "scheme": "http",
                       "server": ("test", 80), "client": ("test", 1)})
    token = auth._request_user.set(auth.AuthedUser(id_="u1", username="other", account_ids=frozenset({MINE})))
    try:
        res = await server._account_isolation_middleware(request, _call_next)
    finally:
        auth._request_user.reset(token)
    assert res.status_code == 403 and not reached, (res.status_code, reached)


async def case_missing_or_corrupt_snapshot_is_cold_start():
    _restart()
    SNAP.unlink(missing_ok=True)
    assert await _restore() == 0
    for body in ("{not json", json.dumps({"v": 999, "windows": []}), json.dumps([1, 2]),
                 json.dumps({"v": 1, "windows": [{"aid": MINE}, {"aid": 5, "value": {}, "expires_wall": "x"},
                                                  {"aid": MINE, "value": [], "expires_wall": time.time() + 9}]})):
        SNAP.write_text(body)
        assert await _restore() == 0, body
        assert not SNAP.exists()
    assert chat_window.held_window(MINE) is None
    (ROOT / "a-file").write_text("")
    _warm(MINE)
    assert chat_window.save_windows(SWR, ROOT / "a-file" / "snap.json") == 0


async def case_bounds_hold_on_restore():
    bound = [f"rs-bound-{i}" for i in range(6)]
    for aid in bound:
        _account(aid)
    _warm(*bound)
    assert chat_window.save_windows(SWR, SNAP) == 6
    cap = relay_cache._MAX_ENTRIES
    relay_cache._MAX_ENTRIES = 3
    try:
        _restart()
        await _restore()
        assert len(relay_cache._cache) + len(relay_cache._held) <= 3, len(relay_cache._cache)
    finally:
        relay_cache._MAX_ENTRIES = cap


async def case_restore_never_overwrites_a_live_window():
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    newer = {**_window(MINE), "fetched_at": 99}
    _restart()
    relay_cache.put("list_chats", MINE, WINDOW_KEY, newer, TTL)
    assert await _restore() == 0
    assert chat_window.held_window(MINE) is newer


async def case_snapshot_path_never_hits_a_db():
    from db.engine import perf_db_path, sidecar_path
    url = os.environ["CHATTERLY_DB_URL"]
    db = Path(url.split("///", 1)[1])
    snap = chat_window.snapshot_path()
    assert snap is not None and snap.parent == db.parent, snap
    assert snap not in (db, perf_db_path(url)), snap
    assert snap.suffix == ".json"
    for odd in ("sqlite:////d/x.perf_events.db", "sqlite:////d/x.list_windows.json", "sqlite:////d/noext"):
        assert sidecar_path(".list_windows.json", odd) not in (Path(odd[10:]), perf_db_path(odd))
    try:
        sidecar_path(".json", "sqlite:////d/x.json")
        raise AssertionError("sidecar equal to the DB path was allowed")
    except ValueError:
        pass
    assert sidecar_path(".x", "postgresql://h/db") is None


_REPO = Path(__file__).resolve().parents[2]
_SHAPE_PRODUCERS = (
    ("service/server.py", ("_assemble_chats_page", "list_chats", "held_chats", "_chat_rows_out")),
    ("service/chats_page.py", ("assemble_chats_page",)),
    ("service/event_transcoder.py", ("_inbox_patcher",)),
    ("service/chat_window.py", ("held_window", "_map_rows", "save_windows", "restore_windows")),
    ("service/unread_total_decide.py", ("window_rows",)),
    ("service/accounts_admin_api.py", ("fold_held_roster_window", "_held_roster_count")),
    ("service/of_reads.py", ("list_chats",)),
    ("fanvue/fanvue_chats.py", ("list_chats", "_chat_row")),
    ("fansly/fansly_shim.py", ("list_chats", "of_chat_row", "of_chats_page")),
    ("privacy/privacy_shim.py", ("list_chats", "of_chat_row")),
)


def _fingerprint() -> str:
    import ast
    import hashlib
    parts = [repr(WINDOW_KEY)]
    for rel, names in _SHAPE_PRODUCERS:
        found = {n.name: ast.dump(n) for n in ast.walk(ast.parse((_REPO / rel).read_text()))
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names}
        assert set(found) == set(names), f"{rel}: shape producer missing {set(names) - set(found)}"
        parts += [found[n] for n in names]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


SHAPE_BY_VERSION = {1: "cdb8c343e256616a", 2: "7eb4740f6d615a28"}


async def case_window_shape_change_needs_a_version_bump():
    fp = _fingerprint()
    assert SHAPE_BY_VERSION.get(chat_window._SNAPSHOT_V) == fp, (
        f"window shape code changed: bump chat_window._SNAPSHOT_V and add {{{chat_window._SNAPSHOT_V + 1}: {fp!r}}}"
        " to SHAPE_BY_VERSION")


def _row(fan: int, unread: int, muted: bool | None = None) -> dict:
    row = {"withUser": {"id": fan}, "unreadMessagesCount": unread}
    return row if muted is None else {**row, "isMutedNotifications": muted}


async def _first_badge_read(aid: str) -> list[tuple[int, int]]:
    import badge_reads
    import read_flip
    published: list[tuple[int, int]] = []
    now_unread = [_row(1, 1), _row(4, 1), _row(5, 1)]
    orig_list, orig_pub = badge_reads._list_unread, read_flip.publish
    badge_reads._list_unread = lambda a, pages_max=2: badge_reads._List(
        now_unread, False, False, 1, badge_reads._clock(), 0)
    read_flip.publish = lambda a, fan, unread, at=None: published.append((fan, unread))
    try:
        with badge_reads._lock:
            badge_reads._sets.pop(aid, None)
            badge_reads._first_read_events.pop(aid, None)
        await badge_reads._read(aid, "poll")
    finally:
        badge_reads._list_unread, read_flip.publish = orig_list, orig_pub
    return sorted(published)


async def case_boot_read_flips_only_real_changes():
    _warm()
    relay_cache.put("list_chats", MINE, WINDOW_KEY,
                    {"list": [_row(1, 0), _row(2, 3, False), _row(3, 0), _row(4, 1, False)],
                     "hasMore": True, "asked_at": 1, "fetched_at": 2}, TTL)
    chat_window.save_windows(SWR, SNAP)
    _restart()
    assert await _restore() == 1
    assert await _first_badge_read(MINE) == [], "a restored window is no read baseline until OF confirms it"
    _restart()
    assert await _first_badge_read(THEIRS) == []


async def _term_then_shutdown(server, during_drain=lambda: None) -> None:
    prev = signal.signal(signal.SIGTERM, lambda *_: None)
    try:
        await server._close_streams_on_term()
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0.05)
    finally:
        signal.signal(signal.SIGTERM, prev)
    assert not chat_window.snapshot_path().exists(), "saved before the drain"
    during_drain()
    await server._save_chat_list_windows()


def _cell_boot(on: bool = True):
    import server
    from unittest.mock import patch
    return patch.object(server, "_CELL_BOOT", on)


async def case_shutdown_saves_and_boot_restores():
    import server

    _warm(MINE)
    with _cell_boot():
        await _term_then_shutdown(server)
        snap = chat_window.snapshot_path()
        assert snap.exists(), "shutdown did not save the held windows"
        _restart()
        await server._restore_chat_list_windows()
    assert _restored(MINE) == _window(MINE)
    assert not snap.exists()


async def case_window_dropped_during_drain_not_restored():
    import server

    _warm(MINE, THEIRS)
    with _cell_boot():
        await _term_then_shutdown(server, lambda: relay_cache.invalidate_account(THEIRS))
        _restart()
        await server._restore_chat_list_windows()
    assert _restored(THEIRS) is None
    assert _restored(MINE) is not None


async def case_single_box_never_touches_the_snapshot():
    import server
    from db import account_purge
    from unittest.mock import patch
    startup = next(h for h in server.app.router.on_startup if h.__name__ == "_start_event_pumps")
    snap = chat_window.snapshot_path()
    touched = []

    async def unreadable():
        raise RuntimeError("purge table unreadable")
    _warm(MINE)
    with _cell_boot(False), patch.object(chat_window, "snapshot_path", lambda: touched.append(1)):
        await server._save_chat_list_windows()
        assert not snap.exists(), "single box wrote the snapshot"
        snap.write_text(json.dumps({"v": 1, "windows": []}))
        _restart()
        await server._restore_chat_list_windows()
        before = set(server._bg_tasks)
        try:
            with patch.object(account_purge, "load_pending", unreadable):
                await startup()
        finally:
            tasks = server._bg_tasks - before
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    try:
        assert snap.exists(), "single box read or dropped the snapshot"
        assert touched == [] and _restored(MINE) is None, touched
    finally:
        snap.unlink(missing_ok=True)


class _Drained(BaseException):
    pass


async def case_stop_saves_before_the_automation_drain():
    import automation_executor
    import server
    from unittest.mock import patch
    seen = []

    async def drain(*_a, **_k):
        seen.append(chat_window.snapshot_path().exists())
        raise _Drained
    _warm(MINE)
    try:
        with _cell_boot(), patch.object(automation_executor, "drain", drain):
            await server._stop_event_pumps()
    except _Drained:
        pass
    finally:
        chat_window.snapshot_path().unlink(missing_ok=True)
    assert seen == [True], seen


async def case_swr_revalidate_runs_at_background_priority():
    assert await _swr_priority(unconfirmed=True) == [("background", "background")]
    assert await _swr_priority(unconfirmed=False) == [("user", "user")]


async def _swr_priority(*, unconfirmed: bool) -> list:
    import relay_coalesce
    import server
    from starlette.requests import Request
    seen = []

    async def fetch():
        seen.append((relay_coalesce.priority_class(), server._current_priority()))
        return _window(MINE)
    _warm()
    relay_cache.put("list_chats", MINE, WINDOW_KEY, _window(MINE), -1, unconfirmed=unconfirmed)
    request = Request({"type": "http", "method": "GET", "path": "/api/of/v2/chats", "raw_path": b"/api/of/v2/chats",
                       "query_string": b"", "headers": [(b"x-account-id", MINE.encode())], "scheme": "http",
                       "server": ("test", 80), "client": ("test", 1)})
    token = server._request_ctx.set(request)
    try:
        assert server._current_priority() == "user"
        await relay_cache.get_or_fetch("list_chats", MINE, WINDOW_KEY, TTL, fetch, stale_while_revalidate=SWR)
    finally:
        server._request_ctx.reset(token)
    for _ in range(50):
        if seen and not relay_cache._revalidating:
            break
        await asyncio.sleep(0.01)
    return seen


async def case_killed_write_temps_swept():
    for drop in (lambda: chat_window.drop_snapshot(SNAP), lambda: chat_window._consume(SNAP)):
        SNAP.write_text("{}")
        tmp = SNAP.with_name(f".{SNAP.name}.abc123")
        tmp.write_text("{")
        drop()
        assert not tmp.exists() and not SNAP.exists()


async def case_dead_disconnected_or_purging_creator_not_restored():
    import account_health
    from db import account_purge
    off, dead, purging = (_account(f"rs-{k}-{uuid.uuid4().hex[:6]}", session=k != "off") for k in ("off", "dead", "purge"))
    _warm(MINE, off, dead, purging)
    assert chat_window.save_windows(SWR, SNAP) == 4
    await account_health.mark_session_dead(dead, "test")
    account_purge._pending.add(purging)
    try:
        _restart()
        assert await _restore() == 1
        assert [a for a in (MINE, off, dead, purging) if relay_cache.peek("list_chats", a, WINDOW_KEY)] == [MINE]
    finally:
        account_purge._pending.discard(purging)


async def case_failed_first_fetch_drops_restored_window_never_holds_it():
    import server  # noqa: F401 — registers the list_chats held window
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    with _env(OI_LEGACY_CELL="1"):
        _restart()
        assert await _restore() == 1
        tried = []

        async def down():
            tried.append(1)
            raise RuntimeError("OF down")
        assert await relay_cache.get_or_fetch("list_chats", MINE, WINDOW_KEY, TTL, down,
                                              stale_while_revalidate=SWR) == _window(MINE)
        for _ in range(50):
            if tried and not relay_cache._revalidating:
                break
            await asyncio.sleep(0.01)
        relay_cache._next_sweep_at = 0
        relay_cache._maintain(keep=("", "", ()))
        assert relay_cache.peek("list_chats", MINE, WINDOW_KEY) is None
        assert relay_cache.peek_held("list_chats", MINE, WINDOW_KEY) is None
        relay_cache.put("list_chats", MINE, WINDOW_KEY, _window(MINE), -(SWR + 1))
        relay_cache._next_sweep_at = 0
        relay_cache._maintain(keep=("", "", ()))
        assert relay_cache.peek_held("list_chats", MINE, WINDOW_KEY) is not None, "a confirmed window is held"


async def case_over_cap_eviction_never_holds_a_restored_window():
    import server  # noqa: F401 — registers the list_chats held window
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    cap = relay_cache._MAX_ENTRIES
    with _env(OI_LEGACY_CELL="1"):
        _restart()
        assert await _restore() == 1
        key = ("list_chats", MINE, WINDOW_KEY)
        assert relay_cache.peek_held(*key) is None, "deadline path never serves an unconfirmed window"
        relay_cache._MAX_ENTRIES = 5
        try:
            for i in range(6):
                relay_cache.put("other", MINE, (i,), {"n": i}, TTL)
        finally:
            relay_cache._MAX_ENTRIES = cap
        assert key not in relay_cache._cache and key not in relay_cache._held, "evicted, not held"
        assert key not in relay_cache._unconfirmed and relay_cache.peek_held(*key) is None


async def case_patch_drops_a_restored_window_instead_of_editing_it():
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    _restart()
    assert await _restore() == 1
    relay_cache.patch("list_chats", MINE, lambda _k, v: {**v, "list": [{**v["list"][0], "unreadMessagesCount": 3}]})
    assert _restored(MINE) is None and not relay_cache.is_unconfirmed("list_chats", MINE, WINDOW_KEY)
    OF_CALLS.clear()
    assert (await _read(MINE)).get("fresh") is True and OF_CALLS == [MINE]


async def case_roster_count_ignores_restored_window_until_confirmed():
    import accounts_admin_api
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    _restart()
    assert await _restore() == 1
    folded = []

    async def fold(aid, me):
        folded.append(aid)
        return {"unread": 9}
    orig = accounts_admin_api.fold_held_roster_window, accounts_admin_api._load_client
    accounts_admin_api.fold_held_roster_window = fold
    accounts_admin_api._load_client = lambda aid: types.SimpleNamespace(user_id=7)
    try:
        assert chat_window.held_window(MINE) is None
        assert await accounts_admin_api._held_roster_count(MINE) == accounts_admin_api._roster_last.get(MINE)
        assert folded == []
        OF_CALLS.clear()
        await _read(MINE)
        await _settle()
        assert await accounts_admin_api._held_roster_count(MINE) == {"unread": 9} and folded == [MINE]
    finally:
        accounts_admin_api.fold_held_roster_window, accounts_admin_api._load_client = orig


async def case_cells_save_and_restore_only_owned_creators():
    _warm(MINE, THEIRS)
    assert chat_window.save_windows(SWR, SNAP) == 2
    with _env(OI_CELL_MAP=str(ROOT / "no-map.json"), OI_CELL_ROLE="data", OI_ACCOUNTS=f"onlyfans:{MINE}"):
        _restart()
        assert await _restore() == 1 and chat_window.held_window(THEIRS) is None
        _warm(MINE, THEIRS)
        assert chat_window.save_windows(SWR, SNAP) == 1
        assert [w["aid"] for w in json.loads(SNAP.read_text())["windows"]] == [MINE]
    with _env(OI_CELL_MAP=str(ROOT / "no-map.json"), OI_CELL_ROLE="control", OI_ACCOUNTS=""):
        assert chat_window.save_windows(SWR, SNAP) == 0 and not SNAP.exists()
        _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    with _env(OI_CELL_MAP=str(ROOT / "no-map.json"), OI_CELL_ROLE="control", OI_ACCOUNTS=""):
        _restart()
        assert await _restore() == 0 and not SNAP.exists()


async def case_unremovable_snapshot_restores_nothing():
    class _Stuck(type(SNAP)):
        def unlink(self, missing_ok=False):
            raise PermissionError("read-only")
    _warm(MINE)
    chat_window.save_windows(SWR, SNAP)
    _restart()
    assert await _restore(_Stuck(SNAP)) == 0
    assert chat_window.held_window(MINE) is None and relay_cache.peek("list_chats", MINE, WINDOW_KEY) is None
    SNAP.unlink()


async def case_non_finite_or_bool_expiry_rejected():
    for wall in (float("nan"), float("inf"), float("-inf"), True):
        SNAP.write_text(json.dumps({"v": 1, "windows": [{"aid": MINE, "created_at": accounts.load_meta(MINE)["created_at"],
                                                         "expires_wall": wall, "value": _window(MINE)}]}))
        _restart()
        assert await _restore() == 0, wall
        assert relay_cache.peek("list_chats", MINE, WINDOW_KEY) is None, wall


async def case_empty_or_oversized_snapshot_not_kept():
    SNAP.write_text("old")
    _warm()
    assert chat_window.save_windows(SWR, SNAP) == 0 and not SNAP.exists(), "an empty save leaves no file"
    _warm(MINE)
    cap = chat_window._SNAPSHOT_MAX_BYTES
    chat_window._SNAPSHOT_MAX_BYTES = 10
    try:
        assert chat_window.save_windows(SWR, SNAP) == 0 and not SNAP.exists()
        SNAP.write_text(" " * 11)
        _restart()
        assert await _restore() == 0 and not SNAP.exists()
    finally:
        chat_window._SNAPSHOT_MAX_BYTES = cap
    _warm(MINE)
    assert chat_window.save_windows(SWR, SNAP) == 1
    assert "\n" not in SNAP.read_text() and ": " not in SNAP.read_text()
    SNAP.unlink()


async def case_cap_counts_the_bytes_on_disk():
    _warm()
    relay_cache.put("list_chats", MINE, WINDOW_KEY, {**_window(MINE), "list": [{"withUser": {"id": 11, "name": "Zoë 💋💋"}}]}, TTL)
    class _Frozen:
        monotonic = staticmethod(lambda: 1000.0)
        time = staticmethod(lambda: 2_000_000_000.0)
    relay_cache.time = _Frozen
    assert chat_window.save_windows(SWR, SNAP) == 1
    on_disk = SNAP.stat().st_size
    cap = chat_window._SNAPSHOT_MAX_BYTES
    try:
        chat_window._SNAPSHOT_MAX_BYTES = on_disk
        assert chat_window.save_windows(SWR, SNAP) == 1 and SNAP.stat().st_size == on_disk
        chat_window._SNAPSHOT_MAX_BYTES = on_disk - 1
        assert chat_window.save_windows(SWR, SNAP) == 0 and not SNAP.exists()
    finally:
        chat_window._SNAPSHOT_MAX_BYTES = cap
        relay_cache.time = time


async def case_boot_restores_only_once_the_purge_list_loaded():
    import server
    from db import account_purge
    from unittest.mock import patch
    startup = next(h for h in server.app.router.on_startup if h.__name__ == "_start_event_pumps")
    restores = []

    async def restore():
        restores.append(1)

    async def unreadable():
        raise RuntimeError("purge table unreadable")
    snap = chat_window.snapshot_path()
    for load, want in ((unreadable, []), (account_purge.load_pending, [1])):
        before = set(server._bg_tasks)
        restores.clear()
        snap.write_text("{}")
        try:
            with patch.object(server, "_restore_chat_list_windows", restore), _cell_boot(), \
                    patch.object(account_purge, "load_pending", load):
                await startup()
            assert restores == want, (load.__name__, restores)
            assert snap.exists() == bool(want), "a skipped restore must not leave the snapshot behind"
        finally:
            snap.unlink(missing_ok=True)
            tasks = server._bg_tasks - before
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    _harness.run()
