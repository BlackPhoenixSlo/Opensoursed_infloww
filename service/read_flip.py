from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Literal, NamedTuple, Protocol

import chat_window
import relay_cache
from isotime import parse_iso

log = logging.getLogger("relay.read_flip")

FLIP_SETTLE_MS = 5000
FLIP_KEEP_MS = 60_000
ACK_WAIT_S = 30.0


@dataclass
class _Flip:
    in_flight: int = 0
    landed_ms: int = 0


class MarkAll(Protocol):
    def __call__(self, *, on_batch: Callable[[list[Any]], None], wanted: Callable[[Any], bool]) -> Any: ...


class _Stopped(Exception):
    pass


_lock = threading.Lock()
_flips: dict[str, dict[int | None, _Flip]] = {}
_pruned: dict[str, int] = {}
_walks: dict[str, tuple[threading.Event, int]] = {}
_upstream: dict[tuple[str, int], tuple[datetime, int]] = {}
_replied: dict[tuple[str, int], int] = {}
_dm_seen: dict[tuple[str, int], tuple[int, int]] = {}


def landed(result: Any) -> bool:
    return not (isinstance(result, dict) and result.get("success") is False)


def acked_fans(result: Any) -> list[int] | None:
    if not (isinstance(result, dict) and result.get("partial")):
        return None
    return [int(f) for f in result.get("acked_fan_ids") or [] if str(f).lstrip("-").isdigit()]


async def _stored_unread(aid: str, fans: set[int]) -> dict[int, int]:
    from db.engine import get_session as _gs
    from db.models import Chat as _Chat
    from sqlalchemy import select as _select
    async with _gs() as s:
        return {f: n for f, n in (await s.execute(_select(_Chat.fan_id, _Chat.unread_count).where(
            _Chat.account_id == aid, _Chat.fan_id.in_(fans)))).all() if n is not None}


def starts_read(aid: str, row: dict, before: datetime | None) -> bool:
    if str(((row.get("lastMessage") or {}).get("fromUser") or {}).get("id")) == aid:
        return True
    head = Head.from_row(row)
    return bool(before and head and head.last_message_at and head.last_message_at < before)


async def _lay_ours(aid: str, resp: dict) -> dict:
    import accounts
    import events_persist
    import unread_total_decide as utd
    rows = resp.get("list") or []
    queued_before_read = {str(m) for m in events_persist.queued_message_ids(aid)}
    before = accounts.read_before(aid)
    try:
        local = await _stored_unread(aid, {f for r in rows if (f := utd.window_fan_id(r)) is not None})
    except Exception:
        log.warning("mirror_unread read failed account=%s", aid, exc_info=True)
        return resp

    def lay(row: dict) -> dict:
        fan, last = utd.window_fan_id(row), row.get("lastMessage") or {}
        n = local.get(fan)
        if n is None and starts_read(aid, row, before):
            n = 0
        if str(last.get("id")) in queued_before_read and str((last.get("fromUser") or {}).get("id")) == str(fan):
            n = max(1, n or 0)
        return row if n is None else {**row, "unreadMessagesCount": n, "hasUnreadMessages": n > 0, "hasUnread": n > 0}
    return {**resp, "list": [lay(r) for r in rows]}


async def mirror_unread(aid: str, resp: dict) -> dict:
    if unread_is_ours(aid):
        return await _lay_ours(aid, resp)
    rows = resp.get("list") or []
    fans = {f for r in rows if isinstance(f := (r.get("withUser") or {}).get("id"), int)}
    if not fans or not follows_api(aid):
        return resp
    try:
        local = await _stored_unread(aid, fans)
    except Exception:
        log.warning("mirror_unread read failed account=%s", aid, exc_info=True)
        return resp
    if not local:
        return resp
    return {**resp, "list": [r if (n := local.get((r.get("withUser") or {}).get("id"))) is None
                             else {**r, "unreadMessagesCount": n, "hasUnreadMessages": n > 0} for r in rows]}


async def set_local_unread(account_id: str, *, fan_id: int | None, value: int, at: int | None = None,
                           still: Callable[[], bool] | None = None) -> bool:
    try:
        from db.engine import get_session as _gs
        from db.models import CHAT_REV_BUMP, Chat as _Chat, Fan as _Fan
        from sqlalchemy import exists as _exists, select as _select, update as _update
        from sqlalchemy.dialects.sqlite import insert as _insert
        async with _gs() as s:
            stmt = _update(_Chat).where(_Chat.account_id == account_id).values(unread_count=value, rev=CHAT_REV_BUMP)
            if fan_id is not None:
                stmt = stmt.where(_Chat.fan_id == fan_id)
            if value == 0 and at is not None:
                cut = datetime.utcfromtimestamp(at / 1000)
                stmt = stmt.where(~_exists().where(
                    _Fan.account_id == _Chat.account_id, _Fan.fan_id == _Chat.fan_id,
                    _Fan.last_message_received_at > cut))
            rev_fences_polls = follows_api(account_id)
            unmoved = False
            if fan_id is not None and not rev_fences_polls:
                have = (await s.execute(_select(_Chat.unread_count).where(
                    _Chat.account_id == account_id, _Chat.fan_id == fan_id))).first()
                unmoved = have is None or have[0] == value
            if still is not None and not still():
                return False
            landed = True
            if not unmoved:
                res = await s.execute(stmt)
                # A flip on a chat with no row yet seeds it, so a poll fetched before the flip cannot insert its stale count; a seed that hits an existing row means the newer-message cut refused it.
                if fan_id is not None and not res.rowcount and rev_fences_polls:
                    landed = bool((await s.execute(
                        _insert(_Chat).values(account_id=account_id, fan_id=fan_id, unread_count=value)
                        .on_conflict_do_nothing(index_elements=["account_id", "fan_id"]))).rowcount)
                await s.commit()
            if landed:
                import messages as _messages_mod
                _messages_mod.forget_reconciled_chat(account_id, fan_id)
            return landed
    except Exception:
        log.warning("set_local_unread(%s, fan=%s) failed — best-effort", account_id, fan_id,
                    exc_info=True)
        return False


def bust_chat_list_and_badges(aid: str, chat_id: int | None = None, *, lists: bool = True) -> None:
    # A WS-driven bust may lag or never come: bust here so TTL'd caches do not serve the pre-write snapshot.
    try:
        if lists:
            relay_cache.invalidate("list_chats", aid)
        relay_cache.invalidate("roster_count", aid)
        match = None if chat_id is None else (lambda ex, c=int(chat_id): ex == (c,))
        relay_cache.invalidate("get_chat", aid, match=match)
    except Exception:  # noqa: BLE001
        log.warning("chat list bust failed (account=%s chat=%s)", aid, chat_id, exc_info=True)


def reply_landed(aid: str, fan_id: int, message: Any) -> None:
    import accounts_admin_api
    from event_transcoder import reply_window_patcher

    try:
        patch = reply_window_patcher(aid, fan_id, message)
        if patch is None:
            bust_chat_list_and_badges(aid, fan_id)
            return
        relay_cache.patch("list_chats", aid, patch)
        relay_cache.invalidate("roster_count", aid)
        relay_cache.invalidate("get_chat", aid, match=lambda ex, c=int(fan_id): ex == (c,))
    except Exception:  # noqa: BLE001
        log.warning("reply window patch failed (account=%s chat=%s)", aid, fan_id, exc_info=True)
        bust_chat_list_and_badges(aid, fan_id)
        return
    accounts_admin_api.amber_refresh(aid)


def now_ms() -> int:
    return int(time.time() * 1000)


async def write(aid: str, fan_id: int | None, call: Callable[[], Any], *,
                only_if_unread: bool = False) -> tuple[Any, int]:
    import badge_reads  # noqa: PLC0415 — deferred: badge_reads imports this module
    at = now_ms()
    intent = badge_reads.record_intent(aid, fan_id, at=at, only_if_unread=only_if_unread)
    flip = _begin(aid, fan_id) if follows_api(aid) else None
    try:
        result = await asyncio.to_thread(call)
    except BaseException:
        badge_reads.retire(intent)
        raise
    finally:
        if flip is not None:
            _land(aid, flip)
    (badge_reads.landed if landed(result) else badge_reads.retire)(intent)
    return result, at


def follows_api(aid: str) -> bool:
    import platforms  # noqa: PLC0415 — deferred: keeps this module's import light for the automations
    try:
        return platforms.for_account(aid).unread_follows_api
    except Exception:  # noqa: BLE001
        return False


def unread_is_ours(aid: str) -> bool:
    import platforms  # noqa: PLC0415 — deferred: keeps this module's import light for the automations
    return platforms.for_account(aid).unread_is_ours


def _begin(aid: str, fan_id: int | None) -> _Flip:
    with _lock:
        flip = _flips.setdefault(str(aid), {}).setdefault(fan_id, _Flip())
        flip.in_flight += 1
        return flip


def _land(aid: str, flip: _Flip) -> None:
    with _lock:
        flip.in_flight -= 1
        flip.landed_ms = now_ms()
        _prune_held(str(aid))


def _prune_held(aid: str) -> None:
    flips = _flips.get(aid)
    if flips is None:
        return
    cut = now_ms() - FLIP_KEEP_MS
    if (walk := _walks.get(aid)) is not None:
        cut = min(cut, walk[1])
    for fan in [f for f, x in flips.items() if x.in_flight <= 0 and x.landed_ms < cut]:
        _pruned[aid] = max(_pruned.get(aid, 0), flips.pop(fan).landed_ms)
    if not flips:
        _flips.pop(aid, None)


def _newer(aid: str, fan_id: int, since: int) -> bool:
    aid = str(aid)
    with _lock:
        _prune_held(aid)
        if since <= _pruned.get(aid, 0):
            return True
        flips = _flips.get(aid, {})
        return any((f := flips.get(k)) is not None and (f.in_flight > 0 or f.landed_ms >= since)
                   for k in (fan_id, None))


@dataclass(frozen=True)
class Fence:
    asked_at: int
    revs: dict[int, int]


class Head(NamedTuple):
    last_message_id: int
    last_message_at: datetime | None
    last_message_preview: str

    @classmethod
    def from_row(cls, row: dict) -> Head | None:
        lm = row.get("lastMessage") or {}
        if lm.get("id") is None:
            return None
        return cls(int(lm["id"]), parse_iso(lm.get("createdAt"), utc=False), (lm.get("text") or "")[:120])


Mode = Literal["poll", "inbox"]


async def capture(aid: str) -> Fence | None:
    if not follows_api(aid):
        return None
    from db.engine import get_session as _gs
    from db.models import Chat as _Chat
    from sqlalchemy import select as _select
    asked_at = now_ms()
    async with _gs() as s:
        revs = dict((await s.execute(_select(_Chat.fan_id, _Chat.rev).where(_Chat.account_id == aid))).all())
    return Fence(asked_at, revs)


async def snapshot(aid: str) -> Callable[[list[dict]], Awaitable[None]]:
    fence = await capture(aid)

    async def settle(rows: list[dict]) -> None:
        if fence is not None:
            await follow_platform_unread(aid, rows, fence, "poll")
    return settle


async def follow_platform_unread(aid: str, rows: list[dict], fence: Fence, mode: Mode) -> list[int]:
    api: dict[int, tuple[Head, int]] = {}
    listed: dict[int, int | None] = {}
    for r in rows:
        fan, up = (r.get("withUser") or {}).get("id"), Head.from_row(r)
        if isinstance(fan, int) and up is not None and fan in fence.revs:
            lag, listed[fan] = _lagging(aid, fan, up)
            if not lag:
                api[fan] = (up, int(r.get("unreadMessagesCount") or 0))
    if not api:
        return []
    try:
        from db.engine import get_session as _gs
        from db.models import Chat as _Chat
        from sqlalchemy import select as _select
        async with _gs() as s:
            local = (await s.execute(_select(
                _Chat.fan_id, _Chat.last_message_id, _Chat.last_message_at, _Chat.unread_count).where(
                _Chat.account_id == aid, _Chat.fan_id.in_(list(api))))).all()
    except Exception:
        log.warning("follow_platform_unread read failed account=%s", aid, exc_info=True)
        return []
    newer, adopt, behind = await _upstream_newer(aid, {f: (Head(h, at, ""), api[f][0]) for f, h, at, _n in local
                                                if h is not None and h != api[f][0].last_message_id},
                                                 {f for f, h, _at, _n in local if listed.get(f) == h
                                                  or _new_since_reply(aid, f, api[f][0].last_message_id)})
    moved = []
    for fan, head, _at, n in local:
        up, count = api[fan]
        take = fan in adopt or (mode == "inbox" and (head is None or fan in newer))
        follow = (head == up.last_message_id or fan in behind) and (n or 0) != count
        if not (take or follow):
            continue
        if await _settle_chat(aid, fan, count, fence, up if take else None,
                              still=lambda f=fan: not _newer(aid, f, fence.asked_at - FLIP_SETTLE_MS)):
            _after_flip(aid, fan, count, fence.asked_at, lists=mode == "poll")
            moved.append(fan)
    return moved


async def _settle_chat(aid: str, fan: int, unread: int, fence: Fence, head: Head | None, *,
                       still: Callable[[], bool]) -> bool:
    try:
        from db.engine import get_session as _gs
        from db.models import CHAT_REV_BUMP, Chat as _Chat
        from sqlalchemy import update as _update
        async with _gs() as s:
            stmt = (_update(_Chat)
                    .where(_Chat.account_id == aid, _Chat.fan_id == fan, _Chat.rev == fence.revs[fan])
                    .values(unread_count=unread, rev=CHAT_REV_BUMP, **(head._asdict() if head else {})))
            if not still():
                return False
            res = await s.execute(stmt)
            await s.commit()
            if res.rowcount > 0:
                import messages as _messages_mod
                _messages_mod.forget_reconciled_chat(aid, fan)
            return res.rowcount > 0
    except Exception:
        log.warning("poll settle failed account=%s fan=%s", aid, fan, exc_info=True)
        return False


def _lagging(aid: str, fan: int, up: Head) -> tuple[bool, int | None]:
    if up.last_message_at is None:
        return False, None
    rank = (up.last_message_at, up.last_message_id)
    with _lock:
        seen = _upstream.get((aid, fan))
        if seen is not None and rank < seen:
            return True, seen[1]
        _upstream[(aid, fan)] = rank
    return False, None if seen is None else seen[1]


def on_dm(aid: str, fan_id: int, message_id: int) -> None:
    if follows_api(aid):
        with _lock:
            _dm_seen[(str(aid), int(fan_id))] = (int(message_id), now_ms())


def _new_since_reply(aid: str, fan: int, mid: int) -> bool:
    with _lock:
        dm, sent = _dm_seen.get((aid, fan)), _replied.get((aid, fan))
    return dm is not None and sent is not None and dm[0] == mid and dm[1] >= sent


async def _upstream_newer(aid: str, heads: dict[int, tuple[Head, Head]],
                          past_ours: set[int]) -> tuple[set[int], set[int], set[int]]:
    # Fanvue's head replaces ours only when it is newer by (time, id), never on alias size or direction alone. Our reply's time is Relay clock and cannot order a DM, so a stored DM takes over our reply only on clock-free evidence (past_ours: it reached us after the reply started, or Fanvue listed the reply first); otherwise only its count follows. _lagging compares Fanvue-clock heads only.
    if not heads:
        return set(), set(), set()
    try:
        from db.engine import get_session as _gs
        from db.models import Message as _Message
        from sqlalchemy import select as _select, tuple_ as _tuple
        keys = [(f, h.last_message_id) for f, pair in heads.items() for h in pair]
        async with _gs() as s:
            known = {(f, m): (at, d) for f, m, at, d in (await s.execute(
                _select(_Message.fan_id, _Message.message_id, _Message.created_at, _Message.direction).where(
                    _Message.account_id == aid, _tuple(_Message.fan_id, _Message.message_id).in_(keys)))).all()}
    except Exception:
        log.warning("own head read failed account=%s", aid, exc_info=True)
        return set(), set(), set()

    def rank(f: int, h: Head) -> tuple[datetime, int] | None:
        at = h.last_message_at or (known.get((f, h.last_message_id)) or (None, None))[0]
        return None if at is None else (at, h.last_message_id)
    newer = {f for f, (ours, up) in heads.items()
             if (o := rank(f, ours)) is not None and (u := rank(f, up)) is not None and u > o}

    def way(f: int, h: Head) -> str | None:
        return (known.get((f, h.last_message_id)) or (None, None))[1]
    adopt = ({f for f in newer if way(f, heads[f][0]) == "in" and way(f, heads[f][1]) == "out"}
             | {f for f in past_ours & heads.keys() if way(f, heads[f][0]) == "out" and way(f, heads[f][1]) == "in"})
    behind = {f for f, (ours, up) in heads.items() if way(f, ours) == "out" and way(f, up)}
    return newer, adopt, behind


def mark_all_in_background(aid: str, mark_all: MarkAll) -> None:
    with _lock:
        if aid in _walks:
            return
        stop, started = _walks[aid] = (threading.Event(), now_ms())
    loop = asyncio.get_running_loop()

    def wanted(fan: Any) -> bool:
        if stop.is_set():
            raise _Stopped
        return isinstance(fan, int) and not _newer(aid, fan, started)

    def on_batch(fans: list[Any]) -> None:
        ack = None
        try:
            if fans:
                ack = asyncio.run_coroutine_threadsafe(
                    _ack_walk(aid, [f for f in fans if isinstance(f, int)], started), loop)
                ack.result(timeout=ACK_WAIT_S)
        except Exception:
            if ack is not None:
                ack.cancel()
            log.warning("mark-all ack failed account=%s fans=%d", aid, len(fans), exc_info=True)
        if stop.is_set():
            raise _Stopped

    def run() -> None:
        try:
            result = mark_all(on_batch=on_batch, wanted=wanted)
            log.info("mark-all walk done account=%s result=%r", aid, result)
        except _Stopped:
            log.info("mark-all walk stopped account=%s", aid)
        except BaseException:
            log.warning("mark-all walk failed account=%s", aid, exc_info=True)
        finally:
            with _lock:
                _walks.pop(aid, None)

    threading.Thread(target=run, name=f"mark-all-read-{aid}", daemon=True).start()


async def _ack_walk(aid: str, fans: list[int], at: int) -> None:
    for fan in fans:
        if await set_local_unread(aid, fan_id=fan, value=0, at=at, still=lambda f=fan: not _newer(aid, f, at)):
            _after_flip(aid, fan, 0, at)
            _land(aid, _begin(aid, fan))


async def follow_pushed(aid: str, fan: int, unread: int, at: int) -> bool:
    if not await set_local_unread(aid, fan_id=fan, value=unread, at=at, still=lambda: not _newer(aid, fan, at)):
        return False
    _after_flip(aid, fan, unread, at)
    return True


def stop_walks() -> None:
    with _lock:
        walks = list(_walks.values())
    for stop, _started in walks:
        stop.set()


def publish(aid: str, fan_id: int | None, unread: int, at: int | None = None) -> None:
    try:
        import events  # noqa: PLC0415 — deferred: keeps this module's import light for the automations
        fid = "all" if fan_id is None else events.js_safe_id(int(fan_id))
        events.publish({"chat_read_changed": {"fan_id": fid, "unread": unread,
                                              "at": at if at is not None else now_ms()},
                        "__account_id": str(aid)})
    except Exception:  # noqa: BLE001
        log.warning("chat_read_changed publish failed (account=%s fan=%s)", aid, fan_id, exc_info=True)


def after_reply(aid: str, fan_id: int, at: int) -> None:
    import badge_reads
    import unread_total

    if follows_api(aid):
        with _lock:
            _replied[(str(aid), int(fan_id))] = min(at, now_ms())
        _land(aid, _begin(aid, fan_id))
    unread_total.on_reply(aid, fan_id, at)
    badge_reads.on_reply(aid, fan_id, at)
    if not unread_total.ENABLED:
        return
    import accounts_admin_api
    import unread_total_decide as utd

    me = accounts_admin_api.amber_creator_id(aid)
    _apply_amber_arrival(aid, fan_id, utd.ECHO, at,
                         None if me is None else lambda row: utd.reply_row(row, me, at))


def _apply_amber_arrival(aid: str, fan: int, kind: str, at: int,
                         row_change: Callable[[dict], dict] | None) -> None:
    try:
        import accounts_admin_api
        import badge_reads
        import unread_total_decide as utd

        badge_reads.note_arrival(aid, fan, kind, at)
        if row_change is not None:
            arrivals = badge_reads.arrivals(aid).get(fan, {})
            if max(arrivals.items(), key=utd.arrival_order, default=None) == (kind, at):
                chat_window.patch_window(aid, {fan: row_change})
        accounts_admin_api.amber_refresh(aid)
    except Exception:
        log.warning("amber move failed account=%s fan=%s kind=%s", aid, fan, kind, exc_info=True)


def _move_unread_total(aid: str, fan_id: int | None, unread: int, at: int | None) -> None:
    import unread_total  # noqa: PLC0415 — deferred: keeps this module's import light for the automations
    unread_total.on_read_flip(aid, fan_id, unread, at)


def arrival_kind(unread: int) -> str:
    import unread_total_decide as utd

    return utd.UNREAD if unread else utd.READ


def _move_amber(aid: str, fan_id: int | None, unread: int, at: int | None) -> None:
    import unread_total  # noqa: PLC0415 — deferred: keeps this module's import light for the automations
    if not unread_total.ENABLED or fan_id is None:
        return
    import unread_total_decide as utd

    flip_at = at if at is not None else unread_total._clock()
    _apply_amber_arrival(aid, fan_id, arrival_kind(unread), flip_at, lambda row: utd.unread_row(row, unread))


def _after_flip(aid: str, fid: int | None, unread: int, at: int | None, *, lists: bool = True) -> None:
    import badge_reads  # noqa: PLC0415 — deferred: badge_reads imports this module
    # Before the bust: unread_total and Amber read/patch the cached window it drops.
    _move_unread_total(aid, fid, unread, at)
    badge_reads.on_read_flip(aid, fid, unread, at)
    _move_amber(aid, fid, unread, at)
    bust_chat_list_and_badges(aid, fid, lists=lists)
    publish(aid, fid, unread, at)


def ours_cleared(aid: str, fan_id: int | None, at: int) -> None:
    _after_flip(aid, fan_id, 0, at, lists=False)


async def clear_seen(page_stored: Awaitable[None], aid: str, fan_id: int, rows: list[dict], at: int) -> None:
    from db import of_writer
    from unread_ours import write_seen
    await page_stored
    newest = max(((sent, int(m["id"])) for m in rows if m.get("id") and (sent := parse_iso(m.get("createdAt")))),
                 default=None)
    if newest is None:
        return
    seen = {"account_id": aid, "fan_id": fan_id, "created_at": newest[0], "message_id": newest[1]}
    try:
        if await of_writer.write(write_seen, seen, key=(aid, fan_id)):
            ours_cleared(aid, fan_id, at)
    except Exception as e:  # noqa: BLE001
        log.warning("clear on thread read failed account=%s fan=%s: %s", aid, fan_id, e)


COUNTER_LAG_MS = 90_000


async def clear_all_ours(aid: str, at: int) -> None:
    from db import of_writer
    from unread_ours import write_all_read
    if await of_writer.write(write_all_read, (aid, at), key=("all_read", aid)):
        ours_cleared(aid, None, at)


async def clear_ours(aid: str, fan_id: int) -> None:
    import messages
    from db import of_writer
    from unread_ours import write_read
    at = now_ms()
    messages.forget_reconciled_chat(aid, fan_id)
    if await of_writer.write(write_read, (aid, fan_id), key=(aid, fan_id)):
        ours_cleared(aid, fan_id, at)


async def mark_all_ours(aid: str) -> None:
    import accounts
    import platforms
    at = now_ms()
    before = await asyncio.to_thread(platforms.for_account(aid).backend.settled_before, aid)
    await clear_all_ours(aid, at)
    if before is not None:
        await asyncio.to_thread(accounts.keep_read_before, aid, before)


async def after_write(aid: str, fan_id: int | None, unread: int, result: Any, *, at: int | None = None) -> bool:
    if not landed(result):
        log.info("read flip not landed account=%s fan=%s unread=%s result=%r", aid, fan_id, unread, result)
        return False
    acked = acked_fans(result) if fan_id is None else None
    for fid in ([fan_id] if acked is None else acked):
        await set_local_unread(aid, fan_id=fid, value=unread, at=at)
        _after_flip(aid, fid, unread, at)
    if acked is not None:
        log.info("read flip partial account=%s acked=%d result=%r", aid, len(acked), result)
    return acked is None
