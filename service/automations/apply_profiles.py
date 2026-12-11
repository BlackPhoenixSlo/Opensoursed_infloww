from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Literal, NamedTuple

from sqlalchemy import and_, exists, func, literal, or_, select, true
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import automation_executor as ax
import platforms
from automation_registry import register
from db.engine import get_session
from db.models import Blacklist, Fan, FanProfile
from of_client import OFClient
from ._common import build_facts_note, coerce_ids
from ._fan_notes import NOTE_FACT_COLS
from .names import strip_spend_tier

log = logging.getLogger("of-relay.automation.apply_profiles")

# OF's note textarea maxlength.
_NOTES_MAX = 200
_COOLDOWN = timedelta(hours=24)
_DEFAULT_LIMIT = 500
_CHUNK = 500
_STOP_AFTER_FAILED = 3

_OF_PUSH_SUPPORTED = True

Outcome = Literal["ok", "refused", "failed"]
_OK: Outcome = "ok"
_REFUSED: Outcome = "refused"
_FAILED: Outcome = "failed"

_SLASH_RE = re.compile(r"/{2,}")
_WS_RE = re.compile(r"\s+")


def _clean_nickname(s: str | None) -> str:
    if not s:
        return ""
    parts = [p.strip() for p in strip_spend_tier(s).split("/")]
    parts = [p for p in parts if any(ch.isalnum() for ch in p)]
    return _WS_RE.sub(" ", "/".join(parts)).strip()


def _facts_note(prof: "_Prof") -> str:
    return build_facts_note(prof.facts, _NOTES_MAX, short_bio=prof.short_bio)


def _within_cooldown(last_applied_at: datetime | None, now: datetime) -> bool:
    if last_applied_at is None:
        return False
    return (now - last_applied_at) < _COOLDOWN


def _is_due(stamp: str | None, target: str, last_applied_at: datetime | None, now: datetime) -> bool:
    return (stamp or "") != target or not _within_cooldown(last_applied_at, now)


class _Plan(NamedTuple):
    skip: str | None
    nick: str = ""
    notes: str = ""
    nick_due: bool = False
    note_due: bool = False


def _plan(prof: "_Prof", force_ids: set[int], now: datetime) -> _Plan:
    target_nick = _clean_nickname(prof.nickname)
    target_notes = _facts_note(prof)
    if not target_nick and not target_notes:
        return _Plan("empty")
    forced = prof.fan_id in force_ids
    nick_due = forced or _is_due(prof.last_applied_nickname, target_nick, prof.last_applied_at, now)
    note_due = forced or _is_due(prof.last_applied_notes, target_notes, prof.last_applied_at, now)
    if not nick_due and not note_due:
        return _Plan("cooldown")
    return _Plan(None, target_nick, target_notes, nick_due, note_due)


_FACT_COLS = tuple(getattr(Fan, c) for c in NOTE_FACT_COLS)


class _Prof:
    __slots__ = ("fan_id", "nickname", "short_bio", "last_applied_at",
                 "last_applied_nickname", "last_applied_notes", "facts")

    def __init__(self, row: FanProfile, fan) -> None:
        self.fan_id = int(row.fan_id)
        self.nickname = row.nickname
        self.short_bio = row.short_bio or ""
        self.last_applied_at = row.last_applied_at
        self.last_applied_nickname = row.last_applied_nickname
        self.last_applied_notes = row.last_applied_notes
        self.facts = {
            "job": (fan.occupation or "").strip(),
            "hobbies": (fan.hobbies or "").strip(),
            "relationship": (fan.relationship_status or "").strip(),
            "fetishes": (fan.fetishes or "").strip(),
            "recent_events": (fan.recent_events or "").strip(),
        }


def _filled(col):
    return func.trim(func.coalesce(col, "")) != ""


def _maybe_due_where(account_id: str, force_ids: set[int], now: datetime):
    at = FanProfile.last_applied_at
    has_text = or_(_filled(FanProfile.nickname), _filled(FanProfile.short_bio),
                   *(_filled(c) for c in _FACT_COLS[:-1]),
                   func.trim(func.coalesce(Fan.recent_events, "")).not_in(("", "[]")))
    due = or_(at.is_(None), at <= now - _COOLDOWN,
              FanProfile.last_applied_nickname.is_(None), FanProfile.last_applied_notes.is_(None),
              FanProfile.last_generated_at > at, FanProfile.fan_id.in_(sorted(force_ids)))
    # at < now: rows this run stamped (a failed part stays NULL) must not come back in a later page.
    return and_(FanProfile.account_id == account_id,
                ~exists().where(Blacklist.fan_id == FanProfile.fan_id),
                has_text, or_(at.is_(None), at < now), due)


def _after(cursor: tuple[datetime | None, int] | None):
    if cursor is None:
        return true()
    at, fan_id = cursor
    col = FanProfile.last_applied_at
    if at is None:
        return or_(col.is_not(None), FanProfile.fan_id > fan_id)
    return or_(col > at, and_(col == at, FanProfile.fan_id > fan_id))


def _from_profiles(stmt):
    return stmt.select_from(FanProfile).outerjoin(
        Fan, and_(Fan.account_id == FanProfile.account_id, Fan.fan_id == FanProfile.fan_id))


async def _candidates(account_id: str, force_ids: set[int], now: datetime,
                      cursor: tuple[datetime | None, int] | None, n: int) -> list[_Prof]:
    async with get_session() as s:
        rows = (await s.execute(
            _from_profiles(select(FanProfile, *_FACT_COLS))
            .where(_maybe_due_where(account_id, force_ids, now), _after(cursor))
            .order_by(FanProfile.last_applied_at.asc().nulls_first(), FanProfile.fan_id)
            .limit(n)
        )).all()
    return [_Prof(r[0], r) for r in rows]


async def _count_after(account_id: str, force_ids: set[int], now: datetime,
                       cursor: tuple[datetime | None, int] | None, cap: int) -> int:
    rows = (_from_profiles(select(literal(1)))
            .where(_maybe_due_where(account_id, force_ids, now), _after(cursor))
            .limit(cap).subquery())
    async with get_session() as s:
        return int((await s.execute(select(func.count()).select_from(rows))).scalar_one())


async def _apply(account_id: str, fan_id: int, target_nick: str,
                 target_notes: str, now: datetime, *, nick: Outcome | None,
                 note: Outcome | None) -> None:
    prof_set: dict = {"last_applied_at": now}
    if nick is not None:
        prof_set["last_applied_nickname"] = None if nick == _FAILED else target_nick
    if note is not None:
        prof_set["last_applied_notes"] = None if note == _FAILED else target_notes
        prof_set["notes_applied_successfully"] = bool(target_notes) and note == _OK
    # applied_notes is sticky: an empty target never clears a previously chosen note.
    if target_notes:
        prof_set["applied_notes"] = target_notes

    # Never writes fans.generated_nickname: gen_info owns it, and writing here would race a regen and clobber a fresher nickname.
    fan_set: dict = {
        "applied_notes": target_notes or None,
        "applied_notes_at": now,
        "updated_at": now,
    }

    async with get_session() as s:
        await s.execute(
            sqlite_insert(FanProfile)
            .values(account_id=str(account_id), fan_id=int(fan_id), **prof_set)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"], set_=prof_set
            )
        )
        await s.execute(
            sqlite_insert(Fan)
            .values(account_id=str(account_id), fan_id=int(fan_id), **fan_set)
            .on_conflict_do_update(
                index_elements=["account_id", "fan_id"], set_=fan_set
            )
        )


async def _push_one(fn, fan_id: int, value: str | None, what: str) -> Outcome | None:
    if value is None:
        return None
    if not value:
        return _OK
    try:
        await asyncio.to_thread(fn, fan_id, value)
        return _OK
    except Exception as e:
        if platforms.write_refused(e):
            log.info("apply_profiles_push_%s_skipped fan=%s (%s)", what, fan_id, type(e).__name__)
            return _REFUSED
        log.warning("apply_profiles_push_%s_failed fan=%s", what, fan_id, exc_info=True)
        return _FAILED


def _offline(value: str | None) -> Outcome | None:
    return None if value is None else _FAILED if value else _OK


# None = part not due. displayName works for any fan, notice only for subscribers (404 otherwise): separate calls so a 404 can't swallow the nickname write.
async def _push_to_of(client: OFClient | None, fan_id: int, nick: str | None,
                      notes: str | None) -> tuple[Outcome | None, Outcome | None]:
    if client is None:
        return _offline(nick), _offline(notes)
    nk = await _push_one(client.set_fan_custom_name, fan_id, nick, "nick")
    if nk == _FAILED:
        return nk, None
    return nk, await _push_one(client.set_fan_note, fan_id, notes, "note")


async def _write_mirror(account_id: str, fan_id: int, *, nick: str, notes: str,
                        now: datetime) -> None:
    set_: dict = {"updated_at": now}
    if nick:
        set_["custom_nickname"] = nick
    if notes:
        set_["notes"] = notes
    if len(set_) == 1:
        return
    async with get_session() as s:
        await s.execute(
            sqlite_insert(Fan)
            .values(account_id=str(account_id), fan_id=int(fan_id), **set_)
            .on_conflict_do_update(index_elements=["account_id", "fan_id"], set_=set_)
        )


@register("apply_profiles")
async def run(account_id: str, payload: dict, *, run_id: int) -> dict:
    if reason := platforms.unknown_refusal(account_id):
        return {"status": "skipped", "reason": reason}
    payload = payload or {}
    limit = int(payload.get("limit") or _DEFAULT_LIMIT)
    force_ids = coerce_ids(payload.get("force_ids"))

    push_requested = bool(payload.get("push_to_of"))
    of_client_obj = None
    if push_requested and _OF_PUSH_SUPPORTED:
        try:
            if platforms.for_account(str(account_id)).backend is None:
                of_client_obj = OFClient.from_account(account_id)
            else:
                of_client_obj = await asyncio.to_thread(ax._make_client, str(account_id))
        except Exception:
            log.warning("apply_profiles push_to_of: no client for %s", account_id, exc_info=True)
    pushed_to_of = of_client_obj is not None

    now = datetime.utcnow()

    seen = 0
    taken = 0
    applied = 0
    skips = {"empty": 0, "cooldown": 0}
    errors = 0
    refused = 0
    failed = 0
    failed_in_a_row = 0
    not_reached = 0
    pushed_nick = 0
    pushed_note = 0
    pushed_fan_ids: list[int] = []

    cursor: tuple[datetime | None, int] | None = None
    stopped = False
    while taken < limit and not stopped:
        want = min(_CHUNK, limit - taken)
        page = await _candidates(account_id, force_ids, now, cursor, want)
        for prof in page:
            cursor = (prof.last_applied_at, prof.fan_id)
            seen += 1
            plan = _plan(prof, force_ids, now)
            if plan.skip:
                skips[plan.skip] += 1
                continue
            taken += 1
            nk: Outcome | None = _OK if plan.nick_due else None
            nt: Outcome | None = _OK if plan.note_due else None
            try:
                if push_requested:
                    nk, nt = await _push_to_of(of_client_obj, prof.fan_id,
                                               plan.nick if plan.nick_due else None,
                                               plan.notes if plan.note_due else None)
                await _apply(account_id, prof.fan_id, plan.nick, plan.notes, now, nick=nk, note=nt)
                if of_client_obj is not None:
                    nick_ok = bool(plan.nick) and nk == _OK
                    note_ok = bool(plan.notes) and nt == _OK
                    pushed_nick += int(nick_ok)
                    pushed_note += int(note_ok)
                    if nick_ok or note_ok:
                        pushed_fan_ids.append(prof.fan_id)
                    await _write_mirror(account_id, prof.fan_id,
                                        nick=plan.nick if nick_ok else "",
                                        notes=plan.notes if note_ok else "", now=now)
                applied += int(_FAILED not in (nk, nt))
            except Exception:
                errors += 1
                log.warning("apply_profiles_apply_failed account=%s fan=%s",
                            account_id, prof.fan_id, exc_info=True)
            if of_client_obj is not None:
                refused += int(_REFUSED in (nk, nt))
                failed += int(_FAILED in (nk, nt))
                failed_in_a_row = failed_in_a_row + 1 if _FAILED in (nk, nt) else 0
                if failed_in_a_row >= _STOP_AFTER_FAILED:
                    stopped = True
                    break
        if len(page) < want:
            break
    if stopped and taken < limit:
        not_reached = await _count_after(account_id, force_ids, now, cursor, limit - taken)

    if pushed_nick or pushed_note:
        try:
            import relay_cache  # noqa: PLC0415 — lazy, optional in-process dep
            relay_cache.invalidate("list_chats", account_id)
            for fid in pushed_fan_ids:
                relay_cache.invalidate_user(str(account_id), fid)
        except Exception:
            log.debug("apply_profiles relay_cache invalidate skipped", exc_info=True)

    return {
        **({"status": "partial"} if failed or not_reached or errors else {}),
        **({"reason": "no_client"} if push_requested and of_client_obj is None else {}),
        "profiles_seen": seen,
        "applied": applied,
        "skipped_cooldown": skips["cooldown"],
        "skipped_empty": skips["empty"],
        "errors": errors,
        "refused": refused,
        "failed": failed,
        "not_reached": not_reached,
        "pushed_to_of": pushed_to_of,
        "pushed_nick": pushed_nick,
        "pushed_note": pushed_note,
    }
