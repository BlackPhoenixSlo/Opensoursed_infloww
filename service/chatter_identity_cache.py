from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from chatters import ChatterIdentity


class CachedIdentity:

    __slots__ = ("identity", "sessions_valid_after", "actors_valid_after", "last_seen_at", "revoked")

    def __init__(self, identity: "ChatterIdentity", sessions_valid_after: datetime | None,
                 actors_valid_after: datetime | None, last_seen_at: datetime, revoked: frozenset[int]):
        self.identity = identity
        self.sessions_valid_after = sessions_valid_after
        self.actors_valid_after = actors_valid_after
        self.last_seen_at = last_seen_at
        self.revoked = revoked


_gen = 0


def generation() -> int:
    return _gen


def invalidate() -> None:
    global _gen
    _gen += 1
