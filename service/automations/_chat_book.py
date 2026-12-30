from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Hashable
from typing import Any

import read_cache
from db import engine as db_engine

MAX_MESSAGES = 400_000
# A write is reported just before its COMMIT lands, so a read this close to one may still miss it: read again next time.
SETTLE_S = 10.0
_FAN_CHUNK = 400
_PASSES = 2


class _Book:
    __slots__ = ("chats", "built", "reset_at", "dirty", "size", "turn")

    def __init__(self, now: float):
        self.chats: dict[int, Any] | None = None
        self.built = 0.0
        self.reset_at = now
        self.dirty: dict[int, float] = {}
        self.size = 0
        self.turn = 0

    def drop(self) -> None:
        self.chats, self.size = None, 0

    def reset(self, now: float) -> None:
        self.drop()
        self.reset_at = now
        self.turn += 1
        self.dirty.clear()

    def settled(self, seen: dict[int, float], t0: float) -> None:
        for fid, at in seen.items():
            if at < t0 - SETTLE_S and self.dirty.get(fid) == at:
                del self.dirty[fid]


_books: dict[Hashable, _Book] = {}


def _on_messages(scopes: frozenset[tuple[str, int | None]] | None, *, delete: bool = False) -> None:
    now = time.monotonic()
    if scopes is None:
        for book in list(_books.values()):
            book.reset(now)
        return
    url = db_engine.engine.url
    for aid, fid in scopes:
        book = _books.get((url, aid))
        if book is None:
            continue
        if fid is None:
            book.reset(now)
        else:
            book.dirty[fid] = now


read_cache.register_invalidation_listener("messages", _on_messages)


def _has_room(mine: _Book, size: int, now: float) -> bool:
    for book in _books.values():
        if book is mine or now - book.built >= read_cache.TTL_S:
            book.drop()
    return size + sum(b.size for b in _books.values()) <= MAX_MESSAGES


async def chats(
    account_id: str,
    load: Callable[[set[int] | None], Awaitable[dict[int, Any]]],
    clone: Callable[[Any], Any],
    weight: Callable[[Any], int],
) -> dict[int, Any]:
    if read_cache.TTL_S <= 0:
        return await load(None)
    t0 = time.monotonic()
    book = _books.setdefault((db_engine.engine.url, str(account_id)), _Book(t0))
    turn, reset_at, held = book.turn, book.reset_at, book.chats

    if held is not None and t0 - book.built < read_cache.TTL_S:
        seen: dict[int, float] = {}
        fresh: dict[int, Any] = {}
        for _ in range(_PASSES):
            new = {fid: at for fid, at in book.dirty.items() if seen.get(fid) != at}
            seen.update(new)
            todo = sorted(new)
            for i in range(0, len(todo), _FAN_CHUNK):
                part = set(todo[i:i + _FAN_CHUNK])
                got = await load(part)
                fresh.update((fid, got.get(fid)) for fid in part)
        if book.turn != turn or book.chats is not held:
            return await load(None)
        for fid, chat in fresh.items():
            old = held.pop(fid, None)
            if chat is not None:
                held[fid] = chat
            book.size += (weight(chat) if chat is not None else 0) - (weight(old) if old is not None else 0)
        book.turn += bool(fresh)
        book.settled(seen, t0)
        return {fid: clone(held[fid]) for fid in sorted(held)}

    seen = dict(book.dirty)
    built = await load(None)
    size = sum(map(weight, built.values()))
    if book.turn != turn or t0 < reset_at + SETTLE_S or not _has_room(book, size, t0):
        if book.chats is None:
            had = len(book.dirty)
            book.settled(seen, t0)
            # An older read still running may have missed the fans just let go, so it must not become the book.
            book.turn += len(book.dirty) != had
        return built
    book.chats, book.built, book.size = built, t0, size
    book.turn += 1
    book.settled(seen, t0)
    return {fid: clone(c) for fid, c in built.items()}
