from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any

import sends_inflight
from atomic_json import write_atomic
from event_transcode_decide import REPLAY
from loyalfans_ids import fan_key, message_key
from loyalfans_session import UNAVAILABLE, LoyalFansAPIError
from loyalfans_shim import LoyalFansShimClient

log = logging.getLogger("of-relay.loyalfans.poll")

WALK_EVERY_S = 10.0
RING_GAP_S = 2.0
COUNT_EVERY_S = 60.0
FAILED_TICK_S = (20.0, 300.0)
FAILED_CHAT_S = (60.0, 900.0)
LAG_MS = 300_000
SENT_AFTER_UID_S = 1
CAP = 30
THREAD_ROOM = 9
STARVED_S = 60.0
GONE_TRIES = 8
NEVER = float("-inf")
_BUSY = frozenset({408, 429, UNAVAILABLE})


@dataclass
class _State:
    uid: str
    floor: int
    next: int
    handed: dict[str, tuple[str, int]] = field(default_factory=dict)
    owed: dict[str, int] = field(default_factory=dict)
    first: set[str] = field(default_factory=set)
    mine: set[str] = field(init=False)
    sent: dict[str, _Sent] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.mine = set(self.first)

    def doc(self, ahead: dict[str, tuple[str, int]] | None = None) -> dict[str, Any]:
        return {"uid": self.uid, "floor": self.floor, "next": self.next,
                "handed": {uid: list(at) for uid, at in {**self.handed, **(ahead or {})}.items()},
                "owed": dict(self.owed),
                "first": sorted(self.first)}

    def prune(self) -> None:
        self.handed = {uid: (fan, ms) for uid, (fan, ms) in self.handed.items()
                       if _second(ms) >= _second(min(self.floor, self.owed.get(fan, self.floor)))}
        self.first &= self.handed.keys()
        self.mine &= self.handed.keys()


@dataclass
class _Chat:
    since: float
    user: dict[str, Any] | None = None
    last: str | None = None
    last_ms: int = 0
    last_born: int = 0
    fresh: bool = False
    read: bool = False
    due: float = NEVER
    wait: float = FAILED_CHAT_S[0]
    gone: int = 0


class _Stage(Enum):
    HELD = auto()
    LIVE = auto()
    REPLAYED = auto()
    HISTORY = auto()
    ALERTED = auto()


@dataclass
class _Sent:
    fan: str
    alias: int
    row: dict[str, Any]
    frame: dict[str, Any]
    stage: _Stage = _Stage.LIVE
    due: float = NEVER
    wait: float = FAILED_CHAT_S[0]


@dataclass
class _Walk:
    newest: int | None
    at: float
    token: str | None = None
    met: set[str] = field(default_factory=set)


@dataclass
class _Live:
    state: _State | None = None
    doc: dict[str, Any] | None = None
    saved: dict[str, Any] | None = None
    gone: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def write(self, path: Path) -> None:
        with self.lock:
            if (doc := self.doc) != self.saved and not self.gone:
                write_atomic(path, doc, compact=True)
                self.saved = doc


_LIVE: dict[Path, _Live] = {}


def wait_for_room(client: LoyalFansShimClient) -> None:
    asked = time.monotonic()
    while client.calls_last_minute() > CAP - THREAD_ROOM and time.monotonic() - asked < STARVED_S:
        time.sleep(1.0)


def forget(path: Path) -> None:
    if (live := _LIVE.pop(path, None)) is not None:
        with live.lock:
            live.gone = True
            path.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                path.parent.rmdir()


def _second(ms: int) -> int:
    return ms // 1000


def _parsed(raw: bytes) -> _State:
    doc = json.loads(raw)
    return _State(str(doc["uid"]), int(doc["floor"]), int(doc["next"]),
                  {message_key(uid): (fan_key(fan), int(ms)) for uid, (fan, ms) in doc["handed"].items()},
                  {fan_key(fan): int(ms) for fan, ms in doc["owed"].items()},
                  {message_key(uid) for uid in doc.get("first", [])})


def settled_before(path: Path, account_id: str) -> int | None:
    try:
        state = _parsed(path.read_bytes())
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, KeyError, AttributeError, LoyalFansAPIError) as e:
        log.warning("loyalfans_poll_state_unreadable, nothing is known settled: %s", type(e).__name__)
        return None
    if state.uid != account_id:
        log.warning("loyalfans_poll_state_of_another_creator, nothing is known settled")
        return None
    return (_second(min([state.floor, *state.owed.values()])) - SENT_AFTER_UID_S) * 1000


def frame_of(own: bool, user: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    frame = {k: row[k] for k in ("id", "text", "createdAt", "price", "isFree", "isOpened", "isTip", "tipAmount")
             if k in row}
    if own:
        frame |= {"chatUserId": user["id"], "toUser": {"id": user["id"]}}
    else:
        frame["fromUser"] = {k: user.get(k) for k in ("id", "name", "username", "avatar")}
    if row["mediaCount"]:
        frame |= {"media": row["media"], "mediaCount": row["mediaCount"]}
    return {"api2_chat_message": frame}


class LoyalFansPoller:
    def __init__(self, client: LoyalFansShimClient, *, state_path: Path,
                 dead_error: Callable[[BaseException], BaseException | None],
                 committed: Callable[[list[int]], Awaitable[set[int]]], in_flight: Callable[[], set[int]],
                 history: Callable[[int, list[dict[str, Any]]], Awaitable[None]],
                 heard: Callable[[], None] = lambda: None,
                 listen: Callable[[Callable[[], None]], Awaitable[Any]] | None = None,
                 clock: Callable[[], float] = time.monotonic, now: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.client = client
        self.connected_at: float | None = None
        self._path, self._dead_error = state_path, dead_error
        self._committed, self._in_flight, self._history = committed, in_flight, history
        self._heard, self._listen = heard, listen
        self._clock, self._now, self._sleep = clock, now, sleep
        self._stop, self._rung = asyncio.Event(), asyncio.Event()
        self._ear: asyncio.Future[Any] | None = None
        self._state: _State | None = None
        self._live = _LIVE.setdefault(state_path, _Live())
        self._open: _Walk | None = None
        self._chats: dict[str, _Chat] = {}
        self._let_go: dict[str, str | None] = {}
        self._walked_at = self._paged_at = self._counted_at = self._read_at = NEVER
        self._freshest_next = True

    def stop(self) -> None:
        self._stop.set()
        self._stop_listening()

    def ring(self) -> None:
        self._rung.set()

    def _start_listening(self) -> None:
        if self._listen is not None and self._ear is None and not self._stop.is_set():
            self._ear = asyncio.ensure_future(self._listen(self.ring))

    def _stop_listening(self) -> None:
        if self._ear is not None:
            self._ear.cancel()

    async def send_typing(self, _fan: Any) -> bool:
        return False

    async def events(self) -> AsyncIterator[dict[str, Any]]:
        try:
            async with contextlib.aclosing(self._events()) as events:
                async for event in events:
                    yield event
        finally:
            self._stop_listening()

    async def _events(self) -> AsyncIterator[dict[str, Any]]:
        await self._load()
        pause = FAILED_TICK_S[0]
        while not self._stop.is_set():
            heard, read = self._paged_at, self._read_at
            try:
                async for event in self._tick():
                    yield event
            except Exception as e:
                self.connected_at = None
                if (dead := self._dead_error(e)) is not None:
                    raise dead from e
                log.warning("loyalfans_poll_tick_failed: %s", e, exc_info=not isinstance(e, LoyalFansAPIError))
                await self._nap(pause)
                pause = min(2 * pause, FAILED_TICK_S[1])
                continue
            if self._paged_at != heard:
                pause = FAILED_TICK_S[0]
                if self.connected_at is None:
                    self.connected_at = self._clock()
                self._start_listening()
            if self._read_at == read:
                await self._rest()

    async def _rest(self) -> None:
        left = max(1.0, self._walked_at + WALK_EVERY_S - self._clock())
        if not self._room_for_a_ring():
            return await self._nap(left)
        await self._nap(left, self._rung)
        if self._rung.is_set() and (gap := self._walked_at + RING_GAP_S - self._clock()) > 0:
            await self._nap(gap)

    def _room_for_a_ring(self) -> bool:
        return self.client.calls_last_minute() < CAP - THREAD_ROOM

    async def _nap(self, seconds: float, *early: asyncio.Event) -> None:
        waits = [asyncio.ensure_future(event.wait()) for event in (self._stop, *early)]
        waits.append(asyncio.ensure_future(self._sleep(seconds)))
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()

    async def _load(self) -> None:
        self._account = await asyncio.to_thread(lambda: self.client.account_id)
        try:
            state = self._live.state or _parsed(await asyncio.to_thread(self._path.read_bytes))
        except FileNotFoundError:
            return
        except (ValueError, TypeError, KeyError, AttributeError, LoyalFansAPIError) as e:
            log.warning("loyalfans_poll_state_unreadable, starting afresh: %s", type(e).__name__)
            return
        if state.uid != self._account:
            log.warning("loyalfans_poll_state_of_another_creator, starting afresh")
            await asyncio.to_thread(forget, self._path)
            self._live = _LIVE.setdefault(self._path, _Live())
            return
        self._state = self._live.state = state
        self._chats = {fan: _Chat(self._clock()) for fan in state.owed}

    async def _save(self, ahead: dict[str, tuple[str, int]] | None = None) -> None:
        if self._state is None:
            return
        self._live.state.prune()
        self._live.doc = self._live.state.doc(ahead)
        try:
            await asyncio.to_thread(self._live.write, self._path)
        except OSError:
            log.warning("loyalfans_poll_state_unwritten", exc_info=True)

    def _room(self, limit: float, last: float) -> bool:
        return self.client.calls_last_minute() <= limit or self._clock() - last >= STARVED_S

    async def _tick(self) -> AsyncIterator[dict[str, Any]]:
        async for frame in self._settle():
            yield frame
        await self._walk()
        if self._clock() - self._counted_at >= COUNT_EVERY_S and self.client.calls_last_minute() < CAP:
            self._counted_at = self._clock()
            yield {"chat_messages": await asyncio.to_thread(self.client.unread_total)}
        if (fan := self._next_chat()) is not None and self._room(CAP - THREAD_ROOM, self._read_at):
            async for frame in self._read(fan):
                yield frame

    def _due(self) -> bool:
        since = self._clock() - self._walked_at
        if since >= WALK_EVERY_S:
            return self._room(CAP - 1, self._paged_at)
        return self._rung.is_set() and since >= RING_GAP_S and self._room_for_a_ring()

    async def _walk(self) -> None:
        before, looked = self._paged_at, False
        try:
            while True:
                due = self._due()
                if due and not looked:
                    looked = True
                    self._rung.clear()
                    self._walked_at = self._clock()
                    await self._page(None)
                elif self._open and self._may_go_on(self._open):
                    await self._page(self._open)
                    if due:
                        return
                else:
                    return
        finally:
            if self._paged_at != before:
                await self._save()

    def _may_go_on(self, walk: _Walk) -> bool:
        if self._next_chat() is None:
            return self._room(CAP - THREAD_ROOM, walk.at)
        return self._read_at > walk.at and self._room(NEVER, walk.at)

    async def _page(self, walk: _Walk | None) -> None:
        asked = self._clock()
        try:
            rows, following = await asyncio.to_thread(self.client.inbox_page, walk and walk.token)
            if walk is not None and following in walk.met:
                raise LoyalFansAPIError("LoyalFans inbox: the same page_token came twice")
        except Exception as e:
            if walk is not None:
                walk.at = asked
                if getattr(e, "status_code", None) not in _BUSY:
                    self._open = None
            raise
        self._paged_at = asked
        times = [r["ms"] for r in rows if r["ms"] is not None]
        newest = max(times, default=None)
        if self._state is None:
            return self._begin(rows, newest)
        self._note(rows)
        if walk is None:
            if self._open is not None:
                return
            walk = self._open = _Walk(newest, asked)
        if following is None or times and _second(newest) < _second(self._state.floor):
            self._state.floor = max(self._state.floor, self._state.next)
            if walk.newest is not None:
                self._state.next = walk.newest - LAG_MS
            self._open = None
            return
        walk.at, walk.token = asked, following
        walk.met.add(following)

    def _begin(self, rows: list[dict[str, Any]], newest: int | None) -> None:
        floor = int(self._now() * 1000) - LAG_MS if newest is None else newest
        handed = {r["message_uid"]: (r["fan_uid"], r["ms"]) for r in rows if r["ms"] is not None and r["ms"] == newest}
        self._state = self._live.state = _State(self._account, floor, floor, handed, first=set(handed))

    def _note(self, rows: list[dict[str, Any]]) -> None:
        state = self._state
        for r in rows:
            fan, uid, ms = r["fan_uid"], r["message_uid"], r["ms"]
            if uid is None:
                continue
            chat = self._chats.get(fan)
            _, handed = state.handed.get(uid, (fan, -1))
            if _second(ms) >= _second(state.floor) and _second(ms) > _second(handed) and uid != self._let_go.get(fan):
                state.owed.setdefault(fan, state.floor)
                if chat is None:
                    chat = self._chats[fan] = _Chat(self._clock())
                if (chat.last, _second(chat.last_ms)) != (uid, _second(ms)):
                    chat.fresh, chat.read, chat.gone = True, False, 0
            if chat is not None:
                chat.user, chat.last, chat.last_ms, chat.last_born = r["user"], uid, ms, r["born_ms"]

    def _next_chat(self) -> str | None:
        fresh = [fan for fan, c in self._chats.items() if c.fresh]
        due = [fan for fan, c in self._chats.items() if not c.read and c.due <= self._clock()]
        freshest = max(fresh, key=lambda fan: self._chats[fan].last_ms, default=None)
        longest = min(due, key=lambda fan: self._chats[fan].since, default=None)
        first, second = (freshest, longest) if self._freshest_next else (longest, freshest)
        return second if first is None else first

    async def _read(self, fan: str) -> AsyncIterator[dict[str, Any]]:
        state, chat = self._state, self._chats[fan]
        self._freshest_next = not self._freshest_next
        self._read_at = chat.since = self._clock()
        chat.fresh = False
        try:
            rows, user = await asyncio.to_thread(self._thread, fan, state.owed[fan], chat.user)
        except Exception as e:
            if self._dead_error(e) is not None or getattr(e, "status_code", None) in _BUSY:
                raise
            self._put_off(fan, e, gone=getattr(e, "status_code", None) == 404)
            return
        chat.user = user
        rows = [r for r in reversed(rows) if r["uid"] not in state.mine]
        if rows:
            self._heard()
        flying = self._in_flight() if rows else set()
        stored = await self._committed([r["message"]["id"] for r in rows]) if rows else set()
        try:
            if rows:
                await self._save({r["uid"]: (fan, r["ms"]) for r in rows})
            for r in rows:
                uid, message = r["uid"], r["message"]
                handed = uid in state.handed
                if message["id"] not in stored:
                    state.handed[uid] = (fan, r["ms"])
                if not (handed and message["id"] in stored):
                    frame = frame_of(message["fromUser"]["id"] == self._account, user, message)
                    held = self._ours_pending(fan, message)
                    if not (held or handed and message["id"] in flying):
                        yield frame
                    state.sent[uid] = _Sent(fan, message["id"], message, frame, _Stage.HELD if held else _Stage.LIVE)
                state.handed[uid] = (fan, r["ms"])
                state.mine.add(uid)
            shown = chat.last is None or chat.last in state.handed or _second(chat.last_born) < _second(state.owed[fan])
            if shown and chat.last is not None:
                _, handed = state.handed.get(chat.last, (fan, -1))
                state.handed[chat.last] = (fan, max(handed, chat.last_ms))
        finally:
            await self._save()
        if shown:
            chat.read, chat.wait = True, FAILED_CHAT_S[0]
        else:
            self._put_off(fan, "the thread does not show the inbox message", gone=True)

    def _ours_pending(self, fan: str, message: dict[str, Any]) -> bool:
        return (message["fromUser"]["id"] == self._account
                and sends_inflight.pending(self._account, self.client.fan_alias(fan)))

    def _thread(self, fan: str, since: int, user: dict[str, Any] | None) -> tuple[list[dict], dict[str, Any]]:
        rows = self.client.thread_since(fan, since)
        alias = self.client.fan_alias(fan)
        if user is None:
            user = self.client.get_user(alias) if rows else {"id": alias}
        for r in rows:
            r["message"]["id"] = int(r["message"]["id"])
        return rows, {**user, "id": int(alias)}

    def _put_off(self, fan: str, why: object, *, gone: bool) -> None:
        chat = self._chats[fan]
        chat.gone = chat.gone + 1 if gone else 0
        if chat.gone >= GONE_TRIES:
            log.error("ALERT loyalfans_poll_chat_gone chat=%s tries=%d", self.client.fan_alias(fan), chat.gone)
            self._let_go[fan] = chat.last
            del self._chats[fan]
            return
        log.warning("loyalfans_poll_chat_put_off wait=%ds: %s", chat.wait, why)
        chat.due = self._clock() + chat.wait
        chat.wait = min(2 * chat.wait, FAILED_CHAT_S[1])

    async def _hand_over(self, s: _Sent) -> None:
        try:
            await self._history(int(self.client.fan_alias(s.fan)), [s.row])
        except Exception as e:
            log.warning("loyalfans_poll_history_failed msg=%s: %s", s.alias, type(e).__name__)

    async def _settle(self) -> AsyncIterator[dict[str, Any]]:
        if self._state is None:
            return
        if sent := self._state.sent:
            flying = self._in_flight()
            stored = await self._committed([s.alias for s in sent.values()])
            until = self._clock() + WALK_EVERY_S
            for uid, s in list(sent.items()):
                if s.stage is not _Stage.HELD and s.alias in stored:
                    del sent[uid]
                elif s.alias in flying or self._ours_pending(s.fan, s.row):
                    continue
                elif s.stage is _Stage.HELD:
                    yield s.frame
                    s.stage = _Stage.LIVE
                elif s.stage is _Stage.LIVE:
                    yield {**s.frame, REPLAY: True}
                    s.stage = _Stage.REPLAYED
                elif s.stage is _Stage.HISTORY:
                    log.error("ALERT loyalfans_poll_gap msg=%s", s.alias)
                    s.stage = _Stage.ALERTED
                elif s.due <= self._clock() < until:
                    await self._hand_over(s)
                    if s.stage is _Stage.REPLAYED:
                        s.stage = _Stage.HISTORY
                    s.due = self._clock() + s.wait
                    s.wait = min(2 * s.wait, FAILED_CHAT_S[1])
        waiting = {s.fan for s in self._state.sent.values()}
        if done := [fan for fan, c in self._chats.items() if c.read and fan not in waiting]:
            for fan in done:
                del self._chats[fan], self._state.owed[fan]
            await self._save()
