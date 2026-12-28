from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta, timezone
from time import time as _clock

import sqlalchemy as sa

from accounts import UUID_SHAPE
from db.models import FanvueId, Message

KINDS = frozenset({"fan", "message", "media", "list", "mass", "post", "promotion", "vault_folder", "tracking_link", "user"})
_LITERAL_KINDS = frozenset({"vault_folder"})
MESSAGE_LO, MESSAGE_HI = 1_500_000_000_000_000, 5_000_000_000_000_000
COUNTER_LO, COUNTER_HI = 100_000_000_000_000, 1_000_000_000_000_000
_PER_MS = 1000
_RETIRED = "\x1fretired:"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

_T = FanvueId.__table__
_lock = threading.RLock()
_by_key: dict[tuple[str, str, str], int] = {}
_by_alias: dict[tuple[str, int], tuple[str, str]] = {}
_engine: sa.Engine | None = None


class UnknownAlias(LookupError):
    pass


def _db() -> sa.Engine:
    global _engine
    if _engine is None:
        from db.engine import null_pool_sync_engine

        _engine = null_pool_sync_engine()
    return _engine


@contextlib.contextmanager
def _write_lock_before_read() -> Iterator[sa.Connection]:
    with _db().connect() as con:
        con = con.execution_options(isolation_level="AUTOCOMMIT")
        con.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            with contextlib.suppress(Exception):
                con.exec_driver_sql("ROLLBACK")
            raise
        con.exec_driver_sql("COMMIT")


def clear_cache() -> None:
    with _lock:
        _by_key.clear()
        _by_alias.clear()


def forget(account: str) -> None:
    account = str(account)
    with _lock:
        for cache in (_by_key, _by_alias):
            for key in [k for k in cache if k[0] == account]:
                del cache[key]


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown Fanvue id kind {kind!r}")
    return kind


def _key(kind: str, key: str) -> str:
    key = str(key)
    if not key or key.startswith(_RETIRED):
        raise ValueError(f"bad Fanvue key {key!r}")
    return key.lower() if kind not in _LITERAL_KINDS and UUID_SHAPE.fullmatch(key) else key


def _remember(account: str, kind: str, key: str, alias: int) -> int:
    _by_key[(account, kind, key)] = alias
    _by_alias[(account, alias)] = (kind, key)
    return alias


def _stored(con, account: str, kind: str, key: str) -> int | None:
    return con.execute(sa.select(_T.c.alias).where(
        _T.c.account_id == account, _T.c.kind == kind, _T.c.uuid == key)).scalar()


def _span(con, account: str, lo: int, hi: int) -> tuple[int | None, int | None]:
    return tuple(con.execute(sa.select(sa.func.min(_T.c.alias), sa.func.max(_T.c.alias)).where(
        _T.c.account_id == account, _T.c.alias >= lo, _T.c.alias < hi)).one())


def _next_message(con, account: str, sent_at_ms: int | None, older: bool) -> int:
    if sent_at_ms is None:
        raise ValueError("a new Fanvue message alias needs its send time")
    base = int(sent_at_ms) * _PER_MS
    if not (MESSAGE_LO <= base and base + _PER_MS <= MESSAGE_HI):
        raise ValueError(f"Fanvue send time {sent_at_ms} ms is outside the message alias range")
    low, high = _span(con, account, base, base + _PER_MS)
    if low is None:
        return base + _PER_MS // 2
    alias = low - 1 if older else high + 1
    if not base <= alias < base + _PER_MS:
        raise ValueError(f"Fanvue message alias bucket at {sent_at_ms} ms is full")
    return alias


def _next_counter(con, account: str) -> int:
    top = _span(con, account, COUNTER_LO, COUNTER_HI)[1]
    # Purge deletes the old rows: a removed Creator added again must not hand out her former numbers.
    alias = COUNTER_LO + int(_clock()) * 1000 if top is None else top + 1
    if alias >= COUNTER_HI:
        raise ValueError(f"Fanvue alias counter of {account} is exhausted")
    return alias


def _assign(account: str, kind: str, wanted: list[tuple[str, int | None]], older: bool) -> dict[str, int]:
    out = {key: _by_key[(account, kind, key)] for key, _ in wanted if (account, kind, key) in _by_key}
    if len(out) == len({key for key, _ in wanted}):
        return out
    fresh: dict[str, int] = {}
    with _write_lock_before_read() as con:
        for key, sent_at_ms in wanted:
            if key in out:
                continue
            alias = _stored(con, account, kind, key)
            if alias is None:
                if kind == "message":
                    alias = _next_message(con, account, sent_at_ms, older)
                else:
                    alias = _next_counter(con, account)
                con.execute(_T.insert().values(account_id=account, kind=kind, uuid=key, alias=alias))
            out[key] = fresh[key] = alias
    for key, alias in fresh.items():
        _remember(account, kind, key, alias)
    return out


def to_alias(account: str, kind: str, uuid: str, *, sent_at_ms: int | None = None) -> int:
    account = str(account)
    kind = _kind(kind)
    key = _key(kind, uuid)
    with _lock:
        return _assign(account, kind, [(key, sent_at_ms)], False)[key]


def lookup(account: str, kind: str, uuid: str) -> int | None:
    account = str(account)
    kind = _kind(kind)
    key = _key(kind, uuid)
    with _lock:
        alias = _by_key.get((account, kind, key))
        if alias is None:
            with _db().connect() as con:
                alias = _stored(con, account, kind, key)
            if alias is not None:
                _remember(account, kind, key, alias)
    return alias


def message_aliases(account: str, page: Iterable[tuple[str, int]], *, older: bool = False) -> list[int]:
    account = str(account)
    page = [(_key("message", u), int(ms)) for u, ms in page]
    rows = sorted(set(page), key=lambda r: (r[1], r[0]), reverse=older)
    with _lock:
        got = _assign(account, "message", rows, older)
    return [got[key] for key, _ in page]


def messages_since(account: str, sent_at_ms: int) -> set[int]:
    with _db().connect() as con:
        return set(con.execute(sa.select(_T.c.alias).where(
            _T.c.account_id == str(account), _T.c.kind == "message",
            _T.c.alias >= max(int(sent_at_ms) * _PER_MS, MESSAGE_LO))).scalars())


def to_uuid(account: str, kind: str, alias: int) -> str:
    account, kind, alias = str(account), _kind(kind), int(alias)
    if not -(2 ** 63) <= alias < 2 ** 63:
        raise UnknownAlias(f"no Fanvue {kind} alias {alias} for {account}")
    with _lock:
        hit = _by_alias.get((account, alias))
        if hit is None:
            with _db().connect() as con:
                row = con.execute(sa.select(_T.c.kind, _T.c.uuid).where(
                    _T.c.account_id == account, _T.c.alias == alias)).first()
            if row is not None:
                hit = (row[0], row[1])
                _remember(account, hit[0], hit[1], alias)
    if hit is None or hit[0] != kind or hit[1].startswith(_RETIRED):
        raise UnknownAlias(f"no Fanvue {kind} alias {alias} for {account}")
    return hit[1]


def tombstone(account: str, kind: str, uuid: str) -> None:
    kind = _kind(kind)
    with _write_lock_before_read() as con:
        con.execute(_T.update().where(_T.c.account_id == str(account), _T.c.kind == kind,
                                      _T.c.uuid == _key(kind, uuid), _T.c.tombstoned_at.is_(None))
                    .values(tombstoned_at=datetime.now(timezone.utc).replace(tzinfo=None)))


def tombstoned(account: str, aliases: Iterable[int]) -> set[int]:
    aliases = [int(a) for a in aliases]
    if not aliases:
        return set()
    with _db().connect() as con:
        return set(con.execute(sa.select(_T.c.alias).where(
            _T.c.account_id == str(account), _T.c.alias.in_(aliases), _T.c.kind == "message",
            _T.c.tombstoned_at.is_not(None))).scalars())


def note_block(account: str, fan: str) -> str | None:
    with _db().connect() as con:
        return con.execute(sa.select(_T.c.note_block).where(
            _T.c.account_id == str(account), _T.c.kind == "fan", _T.c.uuid == _key("fan", fan))).scalar()


def set_note_block(account: str, fan: str, block: str | None, *, expect: str | None) -> bool:
    with _write_lock_before_read() as con:
        return con.execute(_T.update().where(
            _T.c.account_id == str(account), _T.c.kind == "fan", _T.c.uuid == _key("fan", fan),
            _T.c.note_block.is_not_distinct_from(expect)).values(note_block=block)).rowcount == 1


def _retire(con, account: str, kind: str, key: str) -> int | None:
    alias = _stored(con, account, kind, key)
    if alias is not None:
        con.execute(_T.update().where(_T.c.account_id == account, _T.c.alias == alias).values(
            uuid=f"{_RETIRED}{alias}", tombstoned_at=datetime.now(timezone.utc).replace(tzinfo=None)))
        _by_alias.pop((account, alias), None)
    _by_key.pop((account, kind, key), None)
    return alias


def retire(account: str, kind: str, key: str) -> None:
    account, kind = str(account), _kind(kind)
    key = _key(kind, key)
    with _lock, _write_lock_before_read() as con:
        _retire(con, account, kind, key)


def repoint(account: str, kind: str, old: str, new: str) -> int:
    account, kind = str(account), _kind(kind)
    old, new = _key(kind, old), _key(kind, new)
    with _lock:
        with _write_lock_before_read() as con:
            alias = _stored(con, account, kind, old)
            if alias is None:
                raise UnknownAlias(f"no Fanvue {kind} {old!r} for {account}")
            if new != old:
                _retire(con, account, kind, new)
            con.execute(_T.update().where(_T.c.account_id == account, _T.c.alias == alias)
                        .values(uuid=new, tombstoned_at=None))
        _by_key.pop((account, kind, old), None)
        return _remember(account, kind, new, alias)


def chat_holds(account: str, fan: int, message: int) -> bool:
    t = Message.__table__
    with _db().connect() as con:
        return con.execute(sa.select(t.c.message_id).where(
            t.c.account_id == str(account), t.c.fan_id == fan, t.c.message_id == message)).first() is not None


def iso_ms(text: str) -> int:
    return (datetime.fromisoformat(text.replace("Z", "+00:00")) - _EPOCH) // timedelta(milliseconds=1)


def sent_ms(alias: int) -> int:
    alias = int(alias)
    if not MESSAGE_LO <= alias < MESSAGE_HI:
        raise ValueError(f"{alias} is not a Fanvue message alias")
    return alias // _PER_MS
