from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Container, Literal, Mapping, NamedTuple, Protocol, Sequence


class Row(Protocol):
    order_id: str
    status: str
    gross: int
    net: int | None


_PLAIN_KIND = {"subscription": "subscription", "message": "ppv_message", "post": "ppv_post"}
FAN_PAID = frozenset({*_PLAIN_KIND, "tip", "renewal"})


def kind_of(source: str, tip_context: object, experience_uuid: object, joined: bool = False) -> str:
    if source == "tip":
        return "tip_post" if tip_context == "post" else "tip"
    if source == "renewal":
        return "renewal:experience" if experience_uuid else "rebill" if joined else "renewal:untied"
    return _PLAIN_KIND.get(source) or f"{source}:unbanked"


REVERSED = {"refund": "refunded", "chargeback": "chargedback"}


class Reversal(Protocol):
    order_id: str
    parent: str
    status: str
    gross: int


class Held(NamedTuple):
    status: str
    gross: int
    net: int | None
    reversal: str | None = None
    partials: tuple[tuple[str, int, str], ...] = ()


class Op(NamedTuple):
    action: Literal["insert", "patch_status", "partial_reverse", "reverse", "fetch_parent", "count"]
    row: Any
    lifetime_delta: int = 0
    drift: bool = False
    key: str = ""
    status: str = ""


def _banked(gross: int, partials: tuple[tuple[str, int, str], ...]) -> int:
    return max(0, gross - sum(amount for _, amount, _ in partials))


def _reversed_by(partials: tuple[tuple[str, int, str], ...]) -> str:
    return REVERSED["chargeback"] if any(st == REVERSED["chargeback"] for _, _, st in partials) else REVERSED["refund"]


def _reverse(rev: Reversal, prev: Held | None, unbanked: Container[str]) -> tuple[Op | None, Held | None]:
    if prev is None:
        if rev.parent in unbanked:
            return Op("count", rev, key="reversal:of_unbanked"), None
        return Op("fetch_parent", rev), None
    if prev.reversal == rev.order_id or any(oid == rev.order_id for oid, _, _ in prev.partials):
        return None, None
    if prev.status in REVERSED.values():
        return Op("count", rev, key="reversal:duplicate"), None
    remaining = _banked(prev.gross, prev.partials)
    delta = min(-rev.gross, remaining)
    partials = (*prev.partials, (rev.order_id, delta, rev.status))
    if delta < remaining:
        return Op("partial_reverse", rev, -delta), prev._replace(partials=partials)
    status = _reversed_by(partials)
    return Op("reverse", rev, -delta, status=status), prev._replace(status=status, reversal=rev.order_id)


def plan(rows: Sequence[Row], held: dict[str, Held], reversals: Sequence[Reversal] = (),
         queued: Mapping[str, Sequence[Reversal]] | None = None, unbanked: Container[str] = frozenset()) -> list[Op]:
    state, queued = dict(held), queued or {}
    ops: list[Op] = []
    for row in rows:
        prev = state.get(row.order_id)
        if prev is None:
            ops.append(Op("insert", row, row.gross))
        elif prev.status == "pending" and row.status == "cleared":
            banked = _banked(row.gross, prev.partials)
            status = _reversed_by(prev.partials) if prev.partials and not banked else row.status
            ops.append(Op("patch_status", row, banked - _banked(prev.gross, prev.partials),
                          (row.gross, row.net) != (prev.gross, prev.net), status=status))
        else:
            continue
        state[row.order_id] = Held(ops[-1].status or row.status, row.gross, row.net,
                                   partials=prev.partials if prev else ())
        if prior := queued.get(row.order_id):
            reversals = [*prior, *reversals]
    for rev in reversals:
        op, after = _reverse(rev, prev := state.get(rev.parent), unbanked)
        if op is not None:
            ops.append(op)
        if after is not None:
            state[rev.parent] = after
    return ops


CALL_REQUESTS = 5
SLOTS = (("by_id", 1), ("recent", 2), ("trailing", CALL_REQUESTS), ("backfill", CALL_REQUESTS))
RECENT, TRAILING, BACKFILL_DAY = timedelta(hours=2), timedelta(days=7), timedelta(days=1)
REACH_MAX = timedelta(days=90)
WALK_EVERY = timedelta(seconds=900)
PENDING_AGE = TRAILING
ABANDONED_FOR = timedelta(days=1)
IDS_MAX = 100
PARENT_REJECTS = 3
_CURSOR_KEPT = frozenset({401, 403, 429})
MIN_PIECE = timedelta(seconds=1)


class Walk(NamedTuple):
    start: datetime | None
    end: datetime | None
    ids: tuple[str, ...] = ()
    cursor: str | None = None
    rejects: int = 0
    piece: tuple[datetime, datetime] | None = None
    pending: bool = False
    woken: bool = False
    cursors: frozenset[str] = frozenset()
    cycles: int = 0
    retried: frozenset[str] = frozenset()

    @property
    def bounds(self) -> tuple[datetime | None, datetime | None]:
        return self.piece or (self.start, self.end)


@dataclass
class Windows:
    floor: datetime
    backfill_end: datetime
    walked_to: datetime
    walked_at: datetime | None = None
    by_id_at: datetime | None = None
    pending_after: str | None = None
    open: dict[str, Walk] = field(default_factory=dict)
    parents: dict[str, dict[str, Any]] = field(default_factory=dict)
    missed: set[str] = field(default_factory=set)
    unbanked: set[str] = field(default_factory=set)
    suspect: dict[str, int] = field(default_factory=dict)
    dropped: set[str] = field(default_factory=set)
    parents_at: datetime | None = None
    woken: dict[str, bool] = field(default_factory=dict)
    woken_last: bool = False
    woken_lost: int = 0
    abandoned: dict[str, datetime] = field(default_factory=dict)

    @classmethod
    def first(cls, now: datetime) -> Windows:
        return cls(floor=now - REACH_MAX, backfill_end=now, walked_to=now)


def by_id_due(w: Windows, now: datetime) -> bool:
    return "by_id" not in w.open and (w.by_id_at is None or now - w.by_id_at >= WALK_EVERY)


def abandoned(w: Windows, now: datetime) -> frozenset[str]:
    for oid in [oid for oid, until in w.abandoned.items() if until <= now]:
        del w.abandoned[oid]
    return frozenset(w.abandoned)


def parent_ids(w: Windows, now: datetime) -> tuple[str, ...]:
    retry = w.parents_at is None or now - w.parents_at >= WALK_EVERY
    skip = abandoned(w, now)
    return tuple(p for p in w.parents if p not in w.suspect and p not in skip
                 and (retry or p not in w.missed))[:IDS_MAX]


def pending_turn(w: Windows, now: datetime) -> bool:
    return by_id_due(w, now) and not woken_first(w) and not parent_ids(w, now)


def woken_first(w: Windows) -> bool:
    return bool(w.woken) and not w.woken_last


def note(w: Windows, ids: Sequence[str]) -> None:
    for oid in ids:
        if oid in w.woken:
            continue
        if len(w.woken) < IDS_MAX:
            w.woken[oid] = False
        else:
            w.woken_lost += 1


def failed(w: Windows, slot: str, status: int | None) -> int:
    walk = w.open.get(slot)
    if walk is None or not walk.woken or status in _CURSOR_KEPT:
        return 0
    del w.open[slot]
    for oid in walk.ids:
        del w.woken[oid]
    return len(walk.ids)


def orphans(w: Windows) -> int:
    return len(w.missed.intersection(w.parents)) + len(w.dropped)


def next_walk(w: Windows, slot: str, now: datetime, ids: Sequence[str] = ()) -> Walk | None:
    if (walk := w.open.get(slot)) is not None:
        return walk
    if slot == "by_id":
        if woken_first(w):
            walk = Walk(None, None, tuple(w.woken), woken=True)
        elif parents := parent_ids(w, now):
            walk = Walk(None, None, parents)
        elif pending_turn(w, now) and (pending := tuple(ids[:IDS_MAX])):
            w.pending_after = pending[-1] if len(pending) >= IDS_MAX else None
            walk = Walk(None, None, pending, pending=True)
        else:
            if pending_turn(w, now) and w.pending_after is not None:
                w.pending_after, w.by_id_at = None, now
            if w.suspect:
                walk = Walk(None, None, (next(iter(w.suspect)),))
            elif w.woken:
                walk = Walk(None, None, tuple(w.woken), woken=True)
            else:
                return None
        w.woken_last = walk.woken
    elif slot == "recent":
        walk = Walk(now - RECENT, now)
    elif slot == "trailing":
        if w.walked_at is not None and now - w.walked_at < WALK_EVERY:
            return None
        walk = Walk(max(now - REACH_MAX, min(now - TRAILING, w.walked_to)), now)
    elif w.backfill_end > w.floor:
        walk = Walk(w.backfill_end - BACKFILL_DAY, w.backfill_end)
    else:
        return None
    w.open[slot] = walk
    return walk


def answered(w: Windows, slot: str, now: datetime, next_cursor: str | None, got: Container[str] = ()) -> int:
    walk = w.open[slot]
    if walk.woken:
        w.woken.update((oid, True) for oid in walk.ids if oid in got)
    if next_cursor:
        w.open[slot] = walk._replace(cursor=next_cursor, cursors=walk.cursors | {next_cursor},
                                     cycles=walk.cycles if next_cursor in walk.retried else 0)
        return 0
    if walk.piece is not None and walk.piece[0] > walk.start:
        w.open[slot] = walk._replace(cursor=None, cursors=frozenset(), piece=(walk.start, walk.piece[0]), cycles=0,
                                     retried=frozenset())
        return 0
    del w.open[slot]
    if walk.woken:
        return sum(not w.woken.pop(oid) for oid in walk.ids)
    if slot == "by_id":
        missed(w, walk, now)
        if walk.pending and w.pending_after is None:
            w.by_id_at = now
    elif slot == "trailing":
        w.walked_to, w.walked_at = walk.end, now
    elif slot == "backfill":
        w.backfill_end = walk.start
    return 0


def _split(walk: Walk, **kw: Any) -> Walk | None:
    lo, hi = walk.bounds
    if lo is None or hi is None or hi - lo < 2 * MIN_PIECE:
        return None
    return walk._replace(cursor=None, cursors=frozenset(), piece=(lo + (hi - lo) / 2, hi), cycles=0,
                         retried=frozenset(), **kw)


def cycled(w: Windows, slot: str, now: datetime) -> str:
    walk = w.open[slot]
    if (piece := _split(walk)) is not None:
        w.open[slot] = piece
        return "window_split"
    if not walk.cycles:
        w.open[slot] = walk._replace(cursor=None, cursors=frozenset(), cycles=1, retried=walk.retried | walk.cursors)
        return "cursor_cycle"
    if slot == "by_id" and len(walk.ids) > 1:
        half = walk.ids[:len(walk.ids) // 2]
        if walk.pending:
            w.pending_after = half[-1]
        w.open[slot] = walk._replace(ids=half, cursor=None, cursors=frozenset(), cycles=0, retried=frozenset())
        return "batch_split"
    if slot == "by_id" and not walk.woken:
        w.abandoned.update(dict.fromkeys(walk.ids, now + ABANDONED_FOR))
    answered(w, slot, now, None)
    return "cycle_abandoned"


def rejected(w: Windows, slot: str, now: datetime, status: int | None) -> str | None:
    walk = w.open.get(slot)
    if walk is None or status is None or not 400 <= status < 500 or status in _CURSOR_KEPT:
        return None
    if walk.cursor is not None and not walk.rejects:
        w.open[slot] = walk._replace(cursor=None, cursors=frozenset(), rejects=1)
        return "cursor_rejected"
    if slot == "by_id":
        del w.open[slot]
        if walk.pending:
            w.by_id_at, w.pending_after = now, None
        elif walk.woken:
            for oid in walk.ids:
                del w.woken[oid]
        elif len(walk.ids) > 1 or walk.ids[0] not in w.suspect:
            w.suspect.update((pid, 0) for pid in walk.ids if pid in w.parents)
        elif (n := w.suspect[walk.ids[0]] + 1) >= PARENT_REJECTS:
            w.dropped.add(walk.ids[0])
            forget(w, walk.ids[0])
        else:
            del w.suspect[walk.ids[0]]
            w.suspect[walk.ids[0]] = n
        return "by_id_dropped"
    if walk.cursor is None:
        return None
    if (piece := _split(walk, rejects=walk.rejects + 1)) is None:
        answered(w, slot, now, None)
        return "piece_skipped"
    w.open[slot] = piece
    return "window_split"


def missed(w: Windows, walk: Walk, now: datetime) -> None:
    gone = [pid for pid in walk.ids if pid in w.parents]
    if gone and (w.parents_at is None or not w.missed.isdisjoint(gone)):
        w.parents_at = now
    for pid in gone:
        w.missed.add(pid)
        w.suspect.pop(pid, None)
        w.parents[pid] = w.parents.pop(pid)


def forget(w: Windows, pid: str) -> None:
    w.parents.pop(pid, None)
    w.missed.discard(pid)
    w.suspect.pop(pid, None)
