from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import fanvue_ids
from atomic_json import write_atomic
from event_transcode_decide import REPLAY
from fanvue_client import (BATCH_CHATS_PER_POINT, P1, P2, PURSE, FanvueAPIError, FanvueCursorLost, FanvueNotFound,
                           FanvueRateLimited, Purse)
from fanvue_shim import PAGE_MAX, BatchPage

log = logging.getLogger(__name__)

TICK_S = 10.0
IDLE_TICK_S = 30.0
IDLE_AFTER_S = 300.0
UNREAD_EVERY_S = 60.0
GAP_EVERY_S = 60.0
GAP_MAX_READS = 3
GAP_LIMITED_PER_READ = 2
BATCH_TICK_POINTS = 5
TICK_POINTS = 1 + BATCH_TICK_POINTS
BASE_POINTS = 6 * TICK_POINTS + 1
LIST_PAGES = 4
SWEEP_AFTER_S = 30.0
ROTATE_EVERY_S = 60.0
_THREAD_PATH = "/v1/chats/{user_uuid}/messages"
TYPING_EVERY_S = 10.0
CURSOR_FILENAME = "fanvue_poll_cursors.json"
TRACKED_PER_CHAT = 2 * PAGE_MAX
ADOPTED_KEPT = 4096
PRUNE_SKEW_MS = 5_000
_ANCHOR_REJECTED = frozenset({400, 404, 422})


@dataclass(frozen=True)
class _Cursor:
    base: tuple[int, int] | None
    edge_ms: int
    edge: frozenset[int]


@dataclass
class _Wait:
    fan: int
    ms: int
    payload: dict | None
    live: bool
    sent: int = 0
    gap: bool = False
    gap_reads: int = 0
    limited: int = 0


@dataclass(eq=False)
class _Ping:
    at: float | None = None


class FanvuePoller:
    def __init__(self, client: Any, *, clock: Callable[[], float], sleep: Callable[[float], Awaitable[Any]],
                 priority: contextvars.ContextVar[int],
                 dead_error: Callable[[BaseException], BaseException | None], cursor_path: Path,
                 committed: Callable[[list[int]], Awaitable[set[int]]], in_flight: Callable[[], set[int]],
                 history: Callable[[int, list[dict]], Awaitable[None]],
                 read_state: Callable[[], Awaitable[Callable[[list[dict]], Awaitable[None]]]],
                 gone: Callable[[dict[int, int]], Awaitable[None]],
                 retry: Callable[[], Awaitable[Any]]) -> None:
        self.client = client
        self.connected_at: float | None = None
        self._clock, self._sleep, self._priority, self._dead_error = clock, sleep, priority, dead_error
        self._cursor_path, self._committed, self._in_flight, self._history = cursor_path, committed, in_flight, history
        self._read_state, self._gone, self._retry = read_state, gone, retry
        self._stop = asyncio.Event()
        self._heads: dict[int, int] = {}
        self._cursors: dict[int, _Cursor] | None = None
        self._published_doc: dict = {}
        self._horizon_ms: int | None = None
        self._seed: set[int] | None = None
        self._deep = self._pages = 1
        self._emitted: set[int] = set()
        self._handled: dict[int, dict[int, int]] = {}
        self._yielded: set[int] = set()
        self._adopted: dict[int, tuple[int, int]] = {}
        self._pending: dict[int, _Wait] = {}
        self._solo: dict[int, int | None] = {}
        self._floors: dict[int, int] = {}
        self._closing: dict[int, int] = {}
        self._shedding = False
        self._shed: set[int] = set()
        self._starved: dict[int, dict[int, int]] = {}
        self._purse = Purse(0, BASE_POINTS)
        self._per_walk, self._owed = False, 0
        self._scan = 0
        self._found_at = clock()
        self._users: dict[int, dict] = {}
        self._gap_read: dict[int, float] = {}
        self._unread_at: float | None = None
        self._unread_tried: float | None = None
        self._resweep: dict[int, float] = {}
        self._rotated_at = clock()
        self._rotation = 0
        self._busy_at = clock()
        self._typed: dict[int, _Ping] = {}
        self._posting = threading.Condition()
        self._halted = False
        self._in_post = 0

    async def events(self) -> AsyncIterator[dict]:
        while not self._stop.is_set():
            try:
                async for frame in self._tick():
                    yield frame
                if self.connected_at is None:
                    self.connected_at = self._clock()
            except Exception as e:
                self.connected_at = None
                if (dead := self._dead_error(e)) is not None:
                    raise dead from e
                log.warning("fanvue_poll_tick_failed account=%s", self.client.account_id, exc_info=True)
            try:
                await self._retry()
            except Exception:
                log.warning("fanvue_webhook_retry_failed account=%s", self.client.account_id, exc_info=True)
            await self._nap()

    async def send_typing(self, fan_id: Any) -> bool:
        if self._stop.is_set():
            return False
        fan, now = int(fan_id), self._clock()
        self._typed = {f: p for f, p in self._typed.items() if p.at is None or now - p.at < TYPING_EVERY_S}
        if fan in self._typed:
            return True
        ping = self._typed[fan] = _Ping()
        task = asyncio.ensure_future(self._at(P1, self._post_typing, fan, ping))
        task.add_done_callback(lambda t: self._pinged(fan, ping, t))
        try:
            return await asyncio.shield(task)
        except (FanvueAPIError, fanvue_ids.UnknownAlias):
            log.debug("fanvue_typing_skipped account=%s fan=%s", self.client.account_id, fan, exc_info=True)
            return False

    def _post_typing(self, fan: int, ping: _Ping) -> bool:
        with self._posting:
            if self._halted:
                return False
            self._in_post += 1
        try:
            self.client.typing(fan)
            return True
        finally:
            ping.at = self._clock()
            with self._posting:
                self._in_post -= 1
                self._posting.notify_all()

    def _pinged(self, fan: int, ping: _Ping, task: asyncio.Future) -> None:
        e = None if task.cancelled() else task.exception()
        if self._typed.get(fan) is ping and (_shed(e) or ping.at is None):
            del self._typed[fan]

    def claim(self, alias: int, fan: int, at: int) -> bool:
        if alias in self._yielded or alias in self._adopted:
            return False
        self._adopted[alias] = (fan, at)
        if len(self._adopted) > ADOPTED_KEPT:
            old = next(iter(self._adopted))
            del self._adopted[old]
            log.warning("fanvue_poll_adoption_dropped account=%s msg=%s", self.client.account_id, old)
        return True

    def release_claim(self, alias: int) -> None:
        self._adopted.pop(alias, None)
        self._yielded.discard(alias)

    def nudge_sweep(self) -> None:
        self._rotated_at = float("-inf")

    def _passed(self, fan: int, alias: int, at: int) -> bool:
        cur = self._cursors.get(fan)
        return cur is not None and (alias in cur.edge or at + PRUNE_SKEW_MS < cur.edge_ms)

    def _handle(self, fan: int, at: int, alias: int) -> None:
        self._emitted.add(alias)
        self._handled.setdefault(fan, {})[alias] = at

    def _yield_live(self, alias: int) -> bool:
        if self._adopted.pop(alias, None) is not None or alias not in self._pending:
            self._pending.pop(alias, None)
            return False
        self._yielded.add(alias)
        return True

    def stop(self) -> None:
        self._stop.set()
        with self._posting:
            self._halted = True
            self._posting.wait_for(lambda: self._in_post == 0)

    async def _nap(self) -> None:
        stop = asyncio.ensure_future(self._stop.wait())
        idle = self._clock() - self._busy_at >= IDLE_AFTER_S
        nap = asyncio.ensure_future(self._sleep(IDLE_TICK_S if idle else TICK_S))
        try:
            await asyncio.wait({stop, nap}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            nap.cancel()

    async def _at(self, prio: int, fn: Callable[..., Any], *args: Any, purse: Purse | None = None, blocking: int = 0,
                  **kw: Any) -> Any:
        def run() -> Any:
            self._priority.set(prio)
            if purse is not None:
                purse.blocking = blocking
                PURSE.set(purse)
            return fn(*args, **kw)
        return await asyncio.to_thread(run)

    async def _tick(self) -> AsyncIterator[dict]:
        if self._cursors is None:
            self._cursors, self._pending, self._floors = await asyncio.to_thread(self._load)
            self._solo.update((fan, None) for fan in self._floors)
            self._published_doc = self._doc()
            self._heads = {fan: max(c.edge) for fan, c in self._cursors.items()}
        self._purse, self._shedding = Purse(TICK_POINTS, BASE_POINTS), False
        async for frame in self._settle():
            yield frame
        rows = await self._list()
        chats = {r["withUser"]["id"]: r for r in rows if r.get("lastMessage") and isinstance(r["withUser"]["id"], int)}
        self._users.update((fan, r["withUser"]) for fan, r in chats.items())
        heads = {fan: r["lastMessage"]["id"] for fan, r in chats.items()}
        heads_at = [fanvue_ids.iso_ms(at) for r in chats.values() if (at := r["lastMessage"].get("createdAt"))]
        if self._seed is None:
            self._horizon_ms = max(heads_at, default=0)
            older = await asyncio.to_thread(
                fanvue_ids.messages_since, self.client.account_id, self._horizon_ms) if heads_at else set()
            self._seed = older | set(heads.values())
        if (self._unread_at is None or self._clock() - self._unread_at >= UNREAD_EVERY_S) and self._room() >= 1:
            async for frame in self._unread():
                yield frame
        changed = [fan for fan, head in heads.items() if fan not in self._solo and self._heads.get(fan) != head]
        if changed or self._solo:
            self._busy_at = self._clock()
        if changed:
            changed = await self._proven(changed, max(heads_at, default=0))
        known = [fan for fan in changed if fan in self._cursors and self._cursors[fan].base is not None]
        cold = [fan for fan in changed if fan not in known]
        room = max(1, min(self._purse.left, self._room()))
        if self._pages >= self._deep:
            self._deep = 1
        first, shed, self._shed = True, self._shed, set()
        for group, since in sorted(((known, True), (cold, False)), key=lambda g: shed.isdisjoint(g[0])):
            if len(group) > room * BATCH_CHATS_PER_POINT:
                self._deep = max(self._deep, self._pages)
            group = group[:room * BATCH_CHATS_PER_POINT]
            room -= -(-len(group) // BATCH_CHATS_PER_POINT)
            for i in range(0, len(group), PAGE_MAX):
                chunk = group[i:i + PAGE_MAX]
                if self._shedding or -(-len(chunk) // BATCH_CHATS_PER_POINT) > self._purse.left:
                    break
                async for frame in self._batch(chunk, since, heads, first):
                    yield frame
                first = False
        async for frame in self._solos(heads):
            yield frame
        async for frame in self._sweep(set(changed)):
            yield frame

    async def _list(self) -> list[dict]:
        rows: list[dict] = []
        for n in range(LIST_PAGES):
            settle = await self._read_state()
            try:
                page = await self._at(P2, self.client.list_chats, limit=PAGE_MAX, offset=n * PAGE_MAX,
                                      purse=self._purse if n == 0 else Purse(0, BASE_POINTS), blocking=int(n == 0))
            except FanvueRateLimited as e:
                if n == 0 or not _shed(e):
                    raise
                break
            await settle(page["list"])
            fresh = page["list"] if n == 0 else [r for r in page["list"] if self._new(r)]
            rows += fresh
            self._pages = n + 1
            if not fresh or not page.get("hasMore"):
                break
            if n + 1 >= self._deep and not (self._new(fresh[-1]) and
                                            self._heads.get(fresh[-1]["withUser"]["id"]) != fresh[-1]["lastMessage"]["id"]):
                break
        return rows + await self._discover()

    async def _discover(self) -> list[dict]:
        if self._clock() - self._found_at < ROTATE_EVERY_S:
            return []
        n = max(self._pages, self._scan)
        settle = await self._read_state()
        try:
            page = await self._at(P2, self.client.list_chats, limit=PAGE_MAX, offset=n * PAGE_MAX,
                                  purse=Purse(0, BASE_POINTS))
        except FanvueCursorLost:
            self._scan = 0
            return []
        except FanvueAPIError as e:
            self._kept(e, "discover", None)
            return []
        self._found_at = self._clock()
        await settle(page["list"])
        rows = [r for r in page["list"] if r.get("lastMessage") and isinstance(r["withUser"]["id"], int)]
        tied = any(fanvue_ids.iso_ms(r["lastMessage"]["createdAt"]) >= (self._horizon_ms or 0) for r in rows
                   if r["lastMessage"].get("createdAt"))
        self._scan = n + 1 if page.get("hasMore") and tied else 0
        moved = [r for r in rows if self._heads.get(r["withUser"]["id"]) != r["lastMessage"]["id"]]
        unknown = [r["lastMessage"]["id"] for r in moved if r["withUser"]["id"] not in self._cursors]
        stored = await self._committed(unknown) if unknown else set()
        return [r for r in moved if r["withUser"]["id"] in self._cursors or r["lastMessage"]["id"] not in stored]

    def _new(self, row: dict) -> bool:
        at = (row.get("lastMessage") or {}).get("createdAt")
        return self._horizon_ms is not None and bool(at) and fanvue_ids.iso_ms(at) > self._horizon_ms

    def _room(self) -> int:
        return self.client.api.spare(P2, "GET", _THREAD_PATH)

    def _afford(self, cost: int) -> bool:
        purse = PURSE.get()
        room = self._room()
        return purse is None or room >= cost and (cost <= purse.left or room >= cost + purse.reserve)

    async def _proven(self, changed: list[int], newest: int) -> list[int]:
        try:
            masses = await self._at(P2, self.client.recent_masses, purse=self._purse, blocking=1)
        except FanvueAPIError as e:
            self._kept(e, "masses", changed)
            for fan in changed:
                self._walk(fan)
            return []
        mark = max((at for m in masses if (at := _mass_ms(m, newest)) is not None), default=None)
        proven = []
        for fan in changed:
            if mark is not None and mark >= self._floor(fan):
                self._walk(fan)
            else:
                proven.append(fan)
        return proven

    def _floor(self, fan: int) -> int:
        cur = self._cursors.get(fan)
        return cur.edge_ms if cur is not None else self._horizon_ms or 0

    def _walk(self, fan: int, bound: int | None = None, force: bool = False) -> None:
        if fan not in self._floors:
            self._floors[fan] = min(self._closing.pop(fan, self._floor(fan)), self._floor(fan))
        if force or fan not in self._solo:
            self._solo[fan] = bound

    def _walked(self, fan: int) -> None:
        self._solo.pop(fan, None)
        if (floor := self._floors.pop(fan, None)) is not None:
            self._closing[fan] = min(floor, self._closing.get(fan, floor))

    def _reached(self, fan: int, at: int) -> bool:
        cur = self._cursors.get(fan)
        return cur is not None and at < cur.edge_ms or at < self._floors.get(fan, self._floor(fan))

    def _restarve(self) -> set[int]:
        for fan, rows in self._starved.items():
            self._walk(fan, max(rows.values()) + 1, force=True)
        return set(self._starved)

    def _released(self, frames: list[tuple[int, dict]]):
        for alias, frame in frames:
            if self._yield_live(alias):
                self._busy_at = self._clock()
                yield frame
                self._pending[alias].sent += 1

    def _kept(self, e: FanvueAPIError, what: str, fans: Any) -> None:
        if self._dead_error(e) is not None:
            raise e
        if _shed(e):
            return
        log.warning("fanvue_poll_%s_failed account=%s chats=%s", what, self.client.account_id, fans, exc_info=True)

    async def _unread(self) -> AsyncIterator[dict]:
        fresh = self._unread_tried is None or self._clock() - self._unread_tried >= UNREAD_EVERY_S
        if fresh:
            self._unread_tried = self._clock()
        try:
            n = await self._at(P2, self.client.unread_chats, purse=Purse(1, BASE_POINTS) if fresh else self._purse,
                               blocking=int(fresh))
        except FanvueAPIError as e:
            self._kept(e, "unread", None)
            return
        self._unread_at = self._clock()
        yield {"chat_messages": n}
        if not n:
            return
        settle = await self._read_state()
        try:
            page = await self._at(P2, self.client.list_chats, limit=PAGE_MAX, filter="unread",
                                  purse=Purse(0, BASE_POINTS))
        except FanvueAPIError as e:
            self._kept(e, "unread", None)
            return
        await settle(page["list"])

    async def _batch(self, fans: list[int], since: bool, heads: dict[int, int], block: bool) -> AsyncIterator[dict]:
        try:
            got = await self._at(P2, self._read, fans, since, purse=self._purse, blocking=int(block))
        except FanvueAPIError as e:
            self._kept(e, "batch", fans)
            if _shed(e):
                self._shedding = True
                self._shed.update(fans)
                return
            for f in fans:
                self._walk(f)
            return
        for f in got.failed:
            self._walk(f)
        frames, unseen = await self._landed(got, got.more, heads)
        for f in unseen:
            self._walk(f, force=True)
        for frame in self._released(frames):
            yield frame

    async def _landed(self, got: dict[int, list[dict]], more: set[int],
                      heads: dict[int, int]) -> tuple[list[tuple[int, dict]], set[int]]:
        self._page(got, more)
        self._restarve()
        await self._persist()
        try:
            return await self._take(got, heads)
        finally:
            self._starved.clear()

    def _page(self, got: dict[int, list[dict]], more: set[int]) -> None:
        for fan, rows in got.items():
            oldest = min(((fanvue_ids.iso_ms(r["createdAt"]), r["id"]) for r in rows), default=None)
            if oldest is not None and (fan in more or len(rows) >= PAGE_MAX) and not self._reached(fan, oldest[0]):
                bound = oldest[0] + 1
                self._walk(fan, oldest[0] if self._solo.get(fan) == bound else bound, force=True)
            else:
                self._walked(fan)

    def _thread(self, fan: int, before_ms: int | None) -> tuple[dict[int, list[dict]], set[int]]:
        self._per_walk, self._owed = True, 0
        rows, more = self.client.thread_page(fan, before_ms=before_ms, media_for=self._media_for)
        return {fan: rows}, {fan} if more else set()

    async def _solos(self, heads: dict[int, int]) -> AsyncIterator[dict]:
        stalled: set[int] = set()
        while todo := [f for f in self._solo if f not in stalled]:
            for fan in todo:
                if fan not in self._solo:
                    continue
                bound = self._solo[fan]
                try:
                    got, more = await self._at(P2, self._thread, fan, bound, purse=self._purse)
                except FanvueNotFound as e:
                    self._kept(e, "thread", [fan])
                    self._walked(fan)
                    continue
                except FanvueAPIError as e:
                    self._kept(e, "thread", [fan])
                    if _shed(e):
                        return
                    stalled.add(fan)
                    self._solo[fan] = self._solo.pop(fan)
                    continue
                stalled |= set(self._starved)
                frames, _unseen = await self._landed(got, more,
                                                     {fan: heads[fan]} if bound is None and fan in heads else {})
                for frame in self._released(frames):
                    yield frame

    async def _sweep(self, busy: set[int]) -> AsyncIterator[dict]:
        for alias, wait in sorted(self._pending.items(), key=lambda kv: self._gap_read.get(kv[1].fan, -GAP_EVERY_S)):
            fan = wait.fan
            if not wait.gap or fan in self._solo or self._clock() - self._gap_read.get(fan, -GAP_EVERY_S) < GAP_EVERY_S:
                continue
            self._gap_read[fan] = self._clock()
            try:
                got, _more = await self._at(P2, self._thread, fan, wait.ms + 1, purse=self._purse)
            except FanvueNotFound as e:
                self._kept(e, "gap", [fan])
                self._pending.pop(alias, None)
                log.error("ALERT fanvue_poll_gap_dropped account=%s chat=%s msg=%s reason=not_found",
                          self.client.account_id, fan, alias)
                continue
            except FanvueAPIError as e:
                self._kept(e, "gap", [fan])
                if isinstance(e, FanvueRateLimited):
                    if not _shed(e):
                        wait.limited += 1
                    break
                wait.gap_reads += 1
                continue
            if fan in self._starved:
                del self._gap_read[fan]
            else:
                wait.gap_reads += 1
            try:
                frames, _unseen = await self._take(got, {})
            finally:
                self._starved.clear()
            for frame in self._released(frames):
                yield frame
        now = self._clock()
        due = [f for f, t in self._resweep.items() if f not in busy and f not in self._solo
               and now - t >= SWEEP_AFTER_S][:BATCH_CHATS_PER_POINT]
        turn: list[int] = []
        if now - self._rotated_at >= ROTATE_EVERY_S:
            quiet = sorted(f for f in self._cursors if f not in busy and f not in self._solo and f not in due)
            at = self._rotation % len(quiet) if quiet else 0
            turn = (quiet[at:] + quiet[:at])[:BATCH_CHATS_PER_POINT]
        group = due + turn
        anchored = [f for f in group if self._cursors[f].base is not None]
        for fans, since in ((anchored, True), ([f for f in group if f not in anchored], False)):
            if not fans:
                continue
            try:
                got = await self._at(P2, self._read, fans, since, purse=self._purse)
            except FanvueAPIError as e:
                self._kept(e, "sweep", fans)
                if isinstance(e, FanvueRateLimited):
                    break
                return
            for f in fans:
                self._resweep.pop(f, None)
            frames, _unseen = await self._landed(got, got.more, {})
            for frame in self._released(frames):
                yield frame
        if turn:
            self._rotated_at, self._rotation = now, at + len(turn)

    def _doc(self) -> dict:
        return {"cursors": {str(fan): {"base": list(c.base) if c.base else None, "ms": c.edge_ms, "edge": sorted(c.edge)}
                            for fan, c in self._cursors.items()},
                "gaps": {str(a): [w.fan, w.ms] for a, w in self._pending.items() if w.gap},
                "walks": {str(fan): floor for fan, floor in (self._closing | self._floors).items()}}

    def _load(self) -> tuple[dict[int, _Cursor], dict[int, _Wait], dict[int, int]]:
        try:
            raw = json.loads(self._cursor_path.read_text())
            cursors = {int(fan): _Cursor(tuple(map(int, c["base"])) if c["base"] else None, int(c["ms"]),
                                         frozenset(map(int, c["edge"]))) for fan, c in raw["cursors"].items()}
            gaps = {int(alias): _Wait(int(fan), int(at), None, False, sent=2, gap=True)
                    for alias, (fan, at) in raw["gaps"].items()}
            walks = {int(fan): int(floor) for fan, floor in raw.get("walks", {}).items()}
            return cursors, gaps, walks
        except FileNotFoundError:
            return {}, {}, {}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            log.warning("fanvue_poll_cursors_unreadable account=%s", self.client.account_id, exc_info=True)
            return {}, {}, {}

    def _media_for(self, fan: int, row: dict) -> bool:
        alias, at = row["id"], fanvue_ids.iso_ms(row["createdAt"])
        if alias in self._emitted or alias in self._adopted or row.get("isFromQueue") or not self._live(fan, alias, at):
            return False
        if self._per_walk and self._owed or self._afford(1):
            self._owed += 1
            return True
        self._starved.setdefault(fan, {})[alias] = at
        return False

    def _read(self, fans: list[int], since: bool) -> BatchPage:
        self._per_walk = False
        base = min((self._cursors[f].base for f in fans), key=lambda b: b[1])[0] if since else None
        try:
            return self.client.messages_batch(fans, since_id=base, media_for=self._media_for)
        except (FanvueAPIError, fanvue_ids.UnknownAlias) as e:
            if base is None or getattr(e, "status", 400) not in _ANCHOR_REJECTED:
                raise
        stale = [f for f in fans if self._cursors[f].base[0] == base]
        log.warning("fanvue_poll_anchor_rejected account=%s chats=%s", self.client.account_id, stale)
        for f in stale:
            self._cursors[f] = replace(self._cursors[f], base=None)
        got = self._read(stale, False)
        if rest := [f for f in fans if f not in stale]:
            more = self._read(rest, True)
            got.update(more)
            got.more |= more.more
            got.failed |= more.failed
        return got

    def _live(self, fan: int, alias: int, at: int) -> bool:
        return alias not in self._seed and self._after_connect(fan, alias, at)

    def _after_connect(self, fan: int, alias: int, at: int) -> bool:
        cur = self._cursors.get(fan)
        if cur is not None and (at < cur.edge_ms or (at == cur.edge_ms and alias in cur.edge)):
            return False
        return self._horizon_ms is None or at >= self._horizon_ms

    async def _take(self, got: dict[int, list[dict]], heads: dict[int, int]) -> tuple[list[tuple[int, dict]], set[int]]:
        frames: list[tuple[int, dict]] = []
        history: dict[int, list[dict]] = {}
        unseen: dict[int, int] = {}
        for fan, rows in got.items():
            for row in rows:
                alias, at = row["id"], fanvue_ids.iso_ms(row["createdAt"])
                if alias in self._starved.get(fan, ()):
                    continue
                if (wait := self._pending.get(alias)) is not None and wait.gap:
                    self._handle(fan, at, alias)
                    history.setdefault(fan, []).append(row)
                    continue
                if self._adopted.pop(alias, None) is not None:
                    self._handle(fan, at, alias)
                    self._yielded.add(alias)
                    continue
                if alias in self._emitted:
                    continue
                self._handle(fan, at, alias)
                # echo_row skips isFromQueue (mass) rows, so a live frame of one never commits.
                if self._live(fan, alias, at) and not row.get("isFromQueue"):
                    frame = frame_of(self.client.account_id, fan, self._users.get(fan) or {"id": fan}, row)
                    self._pending[alias] = _Wait(fan, at, frame, True)
                    frames.append((alias, frame))
                else:
                    self._pending.setdefault(alias, _Wait(fan, at, row, False))
                    history.setdefault(fan, []).append(row)
            if (head := heads.get(fan)) is None:
                continue
            if head in {r["id"] for r in rows}:
                self._heads[fan] = head
            else:
                unseen[fan] = head
        if history:
            stored = await self._committed([r["id"] for rows in history.values() for r in rows])
            await self._confirmed(stored)
            for fan, rows in history.items():
                if rows := [r for r in rows if r["id"] not in stored]:
                    await self._history(fan, rows)
                    for r in rows:
                        self._pending[r["id"]].sent += 1
        if unseen:
            stored = await self._committed(list(unseen.values()))
            self._heads |= {fan: head for fan, head in unseen.items() if head in stored}
        return frames, {fan for fan, head in unseen.items() if self._heads.get(fan) != head}

    async def _confirmed(self, stored: set[int]) -> None:
        if landed := {alias: self._pending.pop(alias).fan for alias in stored if alias in self._pending}:
            await self._gone(landed)

    async def _settle(self) -> AsyncIterator[dict]:
        if self._pending:
            queued = self._in_flight()
            await self._confirmed(await self._committed(list(self._pending)))
            for alias, wait in list(self._pending.items()):
                if wait.gap and wait.gap_reads + wait.limited // GAP_LIMITED_PER_READ >= GAP_MAX_READS:
                    del self._pending[alias]
                    log.error("ALERT fanvue_poll_gap_expired account=%s chat=%s msg=%s",
                              self.client.account_id, wait.fan, alias)
                elif wait.gap or alias in queued:
                    continue
                elif wait.sent >= 2:
                    wait.gap = True
                    log.warning("fanvue_poll_gap account=%s chat=%s msg=%s", self.client.account_id, wait.fan, alias)
                elif wait.live:
                    if wait.sent:
                        yield {**wait.payload, REPLAY: True}
                    elif self._yield_live(alias):
                        yield wait.payload
                    else:
                        continue
                    wait.sent += 1
                else:
                    await self._history(wait.fan, [wait.payload])
                    wait.sent += 1
        held = {w.fan for w in self._pending.values() if not w.gap}
        self._closing = {fan: floor for fan, floor in self._closing.items() if fan in held}
        self._advance()
        await self._persist()
        self._prune()

    async def _persist(self) -> None:
        if (doc := self._doc()) == self._published_doc:
            return
        try:
            await asyncio.to_thread(write_atomic, self._cursor_path, doc)
        except OSError:
            log.warning("fanvue_poll_cursors_unwritten account=%s", self.client.account_id, exc_info=True)
        else:
            self._published_doc = doc

    def _advance(self) -> None:
        held: dict[int, int] = {}
        for wait in self._pending.values():
            if wait.gap:
                continue
            held[wait.fan] = min(wait.ms, held.get(wait.fan, wait.ms))
        for fan, ids in self._handled.items():
            done = {a: at for a, at in ids.items() if fan not in held or at < held[fan]}
            if fan in self._solo or not done:
                continue
            top = max(done.values())
            edge = frozenset(a for a, at in done.items() if at == top)
            cur = self._cursors.get(fan)
            if cur is not None and (top < cur.edge_ms or (top == cur.edge_ms and edge <= cur.edge)):
                continue
            self._resweep[fan] = self._clock()
            if cur is not None and top == cur.edge_ms:
                self._cursors[fan] = _Cursor(cur.base, top, cur.edge | edge)
                continue
            below = [(at, a) for a, at in done.items() if at < top]
            if cur is not None:
                below.append((cur.edge_ms, max(cur.edge)))
            base = max(below, default=None)
            self._cursors[fan] = _Cursor((base[1], base[0]) if base else None, top, edge)

    def _prune(self) -> None:
        for alias, (fan, at) in list(self._adopted.items()):
            if self._passed(fan, alias, at):
                del self._adopted[alias]
        for fan in list(self._handled):
            if fan in self._solo:
                continue
            ids = self._handled[fan]
            floor = self._published_doc["cursors"].get(str(fan))
            drop = {a for a, at in ids.items() if floor is not None and at + 2 * PRUNE_SKEW_MS < floor["ms"]}
            kept = sorted((at, a) for a, at in ids.items() if a not in drop)
            drop.update(a for _at, a in kept[:-TRACKED_PER_CHAT])
            for a in drop:
                del ids[a]
                self._emitted.discard(a)
                self._yielded.discard(a)
            if not ids:
                del self._handled[fan]


def _shed(e: BaseException | None) -> bool:
    return isinstance(e, FanvueRateLimited) and e.code == "admission_shed"



def _mass_ms(m: dict, newest: int) -> int | None:
    if at := m.get("publishedAt"):
        return fanvue_ids.iso_ms(at)
    if (at := m.get("scheduledAt")) and fanvue_ids.iso_ms(at) <= newest:
        return fanvue_ids.iso_ms(at)
    if m.get("status") != "SCHEDULED" and (at := m.get("createdAt")):
        return fanvue_ids.iso_ms(at)
    return None


def frame_of(account_id: str, fan: int, user: dict, row: dict) -> dict:
    frame: dict[str, Any] = {"id": row["id"], "text": row["text"], "createdAt": row["createdAt"]}
    if row["fromUser"]["id"] == account_id:
        frame |= {"chatUserId": fan, "toUser": {"id": fan}}
        if row["price"] > 0:
            frame["price"] = row["price"]
    else:
        frame["fromUser"] = {k: user.get(k) for k in ("id", "name", "username", "avatar")}
    if row["mediaCount"]:
        frame |= {"media": row["media"], "mediaCount": row["mediaCount"]}
    if row.get("isFromQueue") is False:
        frame["isFromQueue"] = False
    return {"api2_chat_message": frame}
