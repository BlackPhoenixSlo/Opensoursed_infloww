from __future__ import annotations

import asyncio
import collections
import contextlib
import sys
import time
from typing import Any, Callable, Coroutine, NamedTuple

from sqlalchemy import or_, select

import db.engine  # noqa: F401
import read_cache

MAX_ENTRIES = 200_000
MAX_INFLIGHT = 8
WARM_CHUNK = 2_000
REWARM_COOLDOWN_S = 30.0


class FanNames(NamedTuple):
    custom_nickname: str | None
    of_display_name: str | None
    of_username: str | None


class _Entry(NamedTuple):
    val: FanNames | None
    ver: int


class _State:
    __slots__ = (
        "url",
        "cache",
        "dirty",
        "key_gen",
        "nick_gen",
        "id_gen",
        "soft_ver",
        "hard_ver",
        "del_seq",
        "drop_complete_seq",
        "complete",
        "complete_ver",
        "need_warm",
        "last_warm_at",
        "warm_waiters",
        "inflight",
        "warm_slot",
    )

    def __init__(self, url: Any) -> None:
        self.url = url
        self.cache: collections.OrderedDict[tuple[str, int], _Entry] = collections.OrderedDict()
        self.dirty: set[tuple[str, int]] = set()
        self.key_gen: dict[tuple[str, int], int] = {}
        self.nick_gen: dict[tuple[str, int], int] = {}
        self.id_gen: dict[tuple[str, int], int] = {}
        self.soft_ver = 0
        self.hard_ver = 0
        self.del_seq = 0
        self.drop_complete_seq = 0
        self.complete = False
        self.complete_ver = -1
        self.need_warm = False
        self.last_warm_at = 0.0
        self.warm_waiters: list[set[tuple[str, int]]] = []
        self.inflight: dict[tuple[Any, ...], asyncio.Task[tuple[FanNames | None, bool]]] = {}
        self.warm_slot: dict[tuple[Any, ...], asyncio.Task[int]] = {}


_s = _State(None)


def _db_url() -> Any:
    return sys.modules["db.engine"].engine.url


def _replace_state(url: Any) -> _State:
    global _s
    _s = _State(url)
    return _s


def _sync_url() -> _State:
    url = _db_url()
    if _s.url != url:
        return _replace_state(url)
    return _s


def _live(st: _State, url0: Any = None) -> bool:
    return _s is st and _db_url() == (st.url if url0 is None else url0)


def _task_live(task: asyncio.Task[Any] | None, loop: asyncio.AbstractEventLoop) -> bool:
    return task is not None and not task.done() and task.get_loop() is loop


def _record_warm_waiter(st: _State, key: tuple[str, int]) -> None:
    for waiter in st.warm_waiters:
        if len(waiter) >= MAX_ENTRIES:
            st.soft_ver += 1
        else:
            waiter.add(key)


def _put(st: _State, key: tuple[str, int], val: FanNames | None, ver: int) -> None:
    if val is None and st.complete and ver == st.complete_ver:
        st.cache.pop(key, None)
        return
    if key in st.cache:
        st.cache[key] = _Entry(val, ver)
        st.cache.move_to_end(key)
        return
    if len(st.cache) >= MAX_ENTRIES:
        st.cache.popitem(last=False)
        st.complete = False
    st.cache[key] = _Entry(val, ver)


def _bump_map(st: _State, m: dict[tuple[str, int], int], key: tuple[str, int], *, reset_all: bool = False) -> None:
    if key not in m and len(m) >= MAX_ENTRIES:
        m.clear()
        if reset_all:
            st.dirty.clear()
            st.hard_ver += 1
            st.soft_ver += 1
        else:
            st.hard_ver += 1
    m[key] = m.get(key, 0) + 1


def _mark_dirty(st: _State, key: tuple[str, int]) -> None:
    _bump_map(st, st.key_gen, key, reset_all=True)
    if len(st.dirty) >= MAX_ENTRIES:
        st.dirty.clear()
        st.soft_ver += 1
    else:
        st.dirty.add(key)
    _record_warm_waiter(st, key)


def _clear_entries(st: _State) -> None:
    st.hard_ver += 1
    st.cache.clear()
    st.dirty.clear()
    st.key_gen.clear()
    st.nick_gen.clear()
    st.id_gen.clear()
    st.complete = False
    st.need_warm = True


def _apply_delete(st: _State, scopes: frozenset[tuple[str, int | None]] | None) -> None:
    st.del_seq += 1
    if scopes is None:
        _clear_entries(st)
        return
    for aid, fid in scopes:
        if fid is None:
            st.hard_ver += 1
            for k in [k for k in st.cache if k[0] == aid]:
                st.cache.pop(k, None)
            for k in [k for k in st.dirty if k[0] == aid]:
                st.dirty.discard(k)
            st.complete = False
        else:
            key = (aid, fid)
            st.cache.pop(key, None)
            st.dirty.discard(key)
            _bump_map(st, st.key_gen, key, reset_all=True)
            _bump_map(st, st.nick_gen, key)


def _on_fans_tag(
    scopes: frozenset[tuple[str, int | None]] | None,
    *,
    delete: bool,
    on_unscoped: Callable[[_State], None],
    per_key: Callable[[_State, tuple[str, int]], None],
) -> None:
    st = _s
    if delete:
        _apply_delete(st, scopes)
        return
    if scopes is None:
        on_unscoped(st)
        return
    for aid, fid in scopes:
        if fid is None:
            on_unscoped(st)
        else:
            per_key(st, (aid, fid))


def _bump_soft(st: _State) -> None:
    st.soft_ver += 1


def _drop_complete(st: _State) -> None:
    st.complete = False
    st.drop_complete_seq += 1


def _mark_nick_dirty(st: _State, key: tuple[str, int]) -> None:
    _bump_map(st, st.nick_gen, key)
    _mark_dirty(st, key)


def _mark_id_dirty(st: _State, key: tuple[str, int]) -> None:
    _bump_map(st, st.id_gen, key)
    _mark_dirty(st, key)


def _on_custom_nickname(scopes: frozenset[tuple[str, int | None]] | None, *, delete: bool = False) -> None:
    _on_fans_tag(scopes, delete=delete, on_unscoped=_bump_soft, per_key=_mark_nick_dirty)


def _on_fans_identity(scopes: frozenset[tuple[str, int | None]] | None, *, delete: bool = False) -> None:
    _on_fans_tag(scopes, delete=delete, on_unscoped=_drop_complete, per_key=_mark_id_dirty)


read_cache.register_invalidation_listener("fans.custom_nickname", _on_custom_nickname)
read_cache.register_invalidation_listener("fans.identity", _on_fans_identity)


def dm_write_token(account_id: str, fan_id: int) -> tuple[Any, ...]:
    st = _s
    key = (str(account_id), int(fan_id))
    return (
        st,
        st.url,
        st.hard_ver,
        st.soft_ver,
        st.nick_gen.get(key, 0),
        st.drop_complete_seq,
        st.id_gen.get(key, 0),
        key in st.dirty,
    )


def observe_of_names(
    account_id: str,
    fan_id: int,
    of_display_name: str | None,
    of_username: str | None,
    *,
    token: tuple[Any, ...] | None = None,
) -> None:
    if not (of_display_name or of_username):
        return
    st = _s
    if not _live(st):
        return
    key = (str(account_id), int(fan_id))
    _record_warm_waiter(st, key)
    entry = st.cache.get(key)
    can_clear_dirty = False
    if token is not None:
        t_st, t_url, hard0, soft0, nick0, drop0, id0, was_dirty = token
        can_clear_dirty = (
            not was_dirty
            and t_st is st
            and _live(st, t_url)
            and st.hard_ver == hard0
            and st.soft_ver == soft0
            and st.nick_gen.get(key, 0) == nick0
            and st.drop_complete_seq == drop0
            and 0 <= st.id_gen.get(key, 0) - id0 <= 2
        )
    if entry is None or entry.val is None or entry.ver != st.soft_ver or (key in st.dirty and not can_clear_dirty):
        _mark_dirty(st, key)
        return
    old = entry.val
    dn = of_display_name or old.of_display_name
    un = of_username or old.of_username
    new_val = FanNames(old.custom_nickname, dn, un)
    if new_val != old:
        _put(st, key, new_val, entry.ver)
    if can_clear_dirty:
        st.dirty.discard(key)


def mark_needs_warm() -> None:
    _s.need_warm = True


def _cached(st: _State, key: tuple[str, int]) -> tuple[bool, FanNames | None]:
    if key in st.dirty:
        return False, None
    entry = st.cache.get(key)
    if entry is not None:
        if entry.ver == st.soft_ver:
            st.cache.move_to_end(key)
            return True, entry.val
        return False, None
    if st.complete and st.soft_ver == st.complete_ver:
        return True, None
    return False, None


def _peek_val(key: tuple[str, int], st: _State | None = None) -> FanNames | None:
    cur = _s if st is None else st
    if not _live(cur):
        return None
    entry = cur.cache.get(key)
    return entry.val if entry is not None else None


def _dedup_task(
    store: dict[tuple[Any, ...], asyncio.Task[Any]],
    key: tuple[Any, ...],
    factory: Callable[[], Coroutine[Any, Any, Any]],
) -> asyncio.Task[Any]:
    loop = asyncio.get_running_loop()
    task = store.get(key)
    if not _task_live(task, loop):
        task = asyncio.create_task(factory())
        store[key] = task

        def _done(t: asyncio.Task[Any]) -> None:
            if store.get(key) is t:
                store.pop(key, None)
            if not t.cancelled():
                t.exception()

        task.add_done_callback(_done)
    return task


async def warm(session) -> int:
    from db.models import Fan

    st = _sync_url()
    url0 = st.url
    del0 = st.del_seq
    soft0 = st.soft_ver
    drop0 = st.drop_complete_seq
    my_dirty: set[tuple[str, int]] = set()
    st.warm_waiters.append(my_dirty)
    try:
        rows = (await session.execute(
            select(Fan.account_id, Fan.fan_id, Fan.custom_nickname, Fan.of_display_name, Fan.of_username)
            .where(or_(Fan.custom_nickname.is_not(None), Fan.of_display_name.is_not(None), Fan.of_username.is_not(None)))
            .limit(MAX_ENTRIES + 1)
        )).all()
        if not _live(st, url0):
            return 0
        complete = len(rows) <= MAX_ENTRIES
        capped = rows[:MAX_ENTRIES]
        new_cache: collections.OrderedDict[tuple[str, int], _Entry] = collections.OrderedDict()
        for idx, (aid, fid, cn, dn, un) in enumerate(capped):
            new_cache[(str(aid), int(fid))] = _Entry(FanNames(cn, dn, un), soft0)
            if idx + 1 < len(capped) and (idx + 1) % WARM_CHUNK == 0:
                await asyncio.sleep(0)
                if not _live(st, url0):
                    return 0
        if not _live(st, url0):
            return 0
        if st.del_seq != del0:
            _clear_entries(st)
            return 0
        st.hard_ver += 1
        st.cache = new_cache
        st.dirty.clear()
        st.key_gen.clear()
        st.nick_gen.clear()
        st.id_gen.clear()
        st.complete = complete and st.drop_complete_seq == drop0
        st.complete_ver = soft0
        st.need_warm = False
        st.last_warm_at = time.monotonic()
        for k in my_dirty:
            st.dirty.add(k)
            st.key_gen[k] = 1
        return len(st.cache)
    finally:
        with contextlib.suppress(ValueError):
            st.warm_waiters.remove(my_dirty)


async def _run_warm() -> int:
    from db.engine import get_session

    try:
        async with get_session() as s:
            return await warm(s)
    except Exception:
        _s.need_warm = True
        raise


def start_warm() -> asyncio.Task[int]:
    st = _sync_url()
    loop = asyncio.get_running_loop()
    if not _task_live(st.warm_slot.get(("warm",)), loop):
        st.last_warm_at = time.monotonic()
    return _dedup_task(st.warm_slot, ("warm",), _run_warm)


async def _fetch_one(
    account_id: str,
    fan_id: int,
    st: _State,
    url0: Any,
    hard0: int,
    soft0: int,
    kg0: int,
) -> tuple[FanNames | None, bool]:
    from db.engine import get_session
    from db.models import Fan

    async with get_session() as s:
        row = (await s.execute(
            select(Fan.custom_nickname, Fan.of_display_name, Fan.of_username)
            .where(Fan.account_id == account_id, Fan.fan_id == fan_id)
        )).first()
    val = FanNames(row[0], row[1], row[2]) if (row is not None and (row[0] or row[1] or row[2])) else None
    key = (account_id, fan_id)
    if (
        _live(st, url0)
        and st.hard_ver == hard0
        and st.soft_ver == soft0
        and st.key_gen.get(key, 0) == kg0
    ):
        _put(st, key, val, soft0)
        st.dirty.discard(key)
        return val, True
    return val, False


def peek(account_id: str, fan_id: int) -> FanNames | None:
    return _peek_val((account_id, fan_id))


def size() -> int:
    return len(_s.cache) if _live(_s) else 0


async def lookup(account_id: str, fan_id: int, *, timeout_s: float) -> tuple[FanNames | None, bool]:
    deadline = time.monotonic() + timeout_s
    key = (account_id, fan_id)
    loop = asyncio.get_running_loop()
    for attempt in range(2):
        st = _sync_url()
        hit, val = _cached(st, key)
        if hit:
            return val, False
        if attempt == 0 and st.need_warm:
            if not _task_live(st.warm_slot.get(("warm",)), loop) and (
                st.last_warm_at == 0.0 or time.monotonic() - st.last_warm_at >= REWARM_COOLDOWN_S
            ):
                start_warm()
        url0 = st.url
        hard0 = st.hard_ver
        soft0 = st.soft_ver
        kg0 = st.key_gen.get(key, 0)
        fkey = (account_id, fan_id, hard0, soft0, kg0)
        if not _task_live(st.inflight.get(fkey), loop) and len(st.inflight) >= MAX_INFLIGHT:
            return _peek_val(key, st), True
        task = _dedup_task(
            st.inflight,
            fkey,
            lambda: _fetch_one(account_id, fan_id, st, url0, hard0, soft0, kg0),
        )
        rem = deadline - time.monotonic()
        if rem <= 0:
            return _peek_val(key, st), True
        try:
            got, fresh = await asyncio.wait_for(asyncio.shield(task), timeout=rem)
        except TimeoutError:
            return _peek_val(key, st), True
        if not _live(st, url0):
            return None, False
        same_key = st.hard_ver == hard0 and st.key_gen.get(key, 0) == kg0
        if fresh and same_key and st.soft_ver == soft0:
            return got, False
        if attempt == 0 and deadline - time.monotonic() > 0:
            continue
        if same_key:
            return got, False
        return _peek_val(key, st), True
    return _peek_val(key), True


async def reset() -> None:
    st = _s
    loop = asyncio.get_running_loop()
    tasks: list[asyncio.Task[Any]] = [*st.inflight.values(), *st.warm_slot.values()]
    _replace_state(None)
    for t in tasks:
        if t.get_loop() is loop:
            t.cancel()
    for t in tasks:
        if t.get_loop() is loop:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
