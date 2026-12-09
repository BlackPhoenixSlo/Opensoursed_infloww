from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

import run_slot
from db.engine import get_session
from db.models import Fan, Message
from llm_client import LLMCapExceeded, LLMKeyError
from of_shapes import still_url
from side_effect_gate import burst_refusal

from . import _language, pic_rating, wcfi_decide, wcfi_offers
from . import welcome_chatter_for_info as wc
from ._bubbles import _strip_html
from ._inbound import TURN_NEUTRAL_KINDS
from ._model_wait import freed_chat
from .fan_state import fan_state, put_fan_state
from .rhythm import INLINE_MAX_S

if TYPE_CHECKING:
    from .welcome_chatter_for_info import _Turn

log = logging.getLogger("of-relay.automation.welcome_chatter_for_info.rate")

TTL = timedelta(hours=48)
_PIC_TRIES = 3
_PICS_PER_PASS = 4
_PIC_RETRY_GAP = timedelta(minutes=10)

PRICE_FLOOR_CENTS = 300


def state_of(f) -> dict:
    return fan_state(f, pic_rating.STATE_KEY)


def active(st: dict) -> bool:
    return bool(st.get("close_at")) and not st.get("done_at")


SETTLED = frozenset({"sent", "already", "owned", "ineligible", "uncertain", "failed", "stale_payload"})


def discount_settled(outcome: str) -> bool:
    return outcome in SETTLED


def discount_offer(price_cents: int, pct: int, caption: str) -> tuple[int, int, str] | None:
    if price_cents <= PRICE_FLOOR_CENTS:
        return None
    cents = max(PRICE_FLOOR_CENTS, int(round(price_cents * (100 - pct) / 100)))
    real = round((price_cents - cents) * 100 / price_cents)
    if cents >= price_cents or real <= 0:
        return None
    return cents, real, caption.replace("{pct}", str(real))


@dataclass(frozen=True)
class Read:
    paid: bool = False
    turns: int = 0
    pic_id: int | None = None
    last_in_at: datetime | None = None
    flagged: bool = False


def _anchor_at(st: dict) -> datetime | None:
    asks = [x for x in (pic_rating.parse_iso(st.get("rate_asked_at")), pic_rating.parse_iso(st.get("reask_at"))) if x is not None]
    return max(asks) if asks else pic_rating.parse_iso(st.get("close_at"))


def newer(st: dict, created_at: datetime) -> bool:
    floors = [x for x in (pic_rating.parse_iso(st.get("reask_at")), pic_rating.parse_iso(st.get("rated_at"))) if x is not None]
    return not floors or created_at > max(floors)


def follow(f: Fan | None, st: dict, now: datetime) -> bool:
    if not st.get("done_at") or st.get("done_reason") in (pic_rating.FLAGGED, pic_rating.FLAGGED_MINOR, "full_ai"):
        return False
    r = pic_rating.last_rating(f)
    at = pic_rating.parse_iso(r.get("at")) if r else None
    return at is not None and now - at <= TTL


def _minor(f, st: dict, rows: list, now: datetime, *, due: bool = False) -> bool:
    seen = pic_rating.seen_ids(f)
    return pic_rating.minor_before_rating(
        pic_rating.current_turn(rows) if follow(f, st, now) else rows, due=due or replay_of(st) is not None,
        pic=lambda r: str(r.message_id) not in seen and newer(st, r.created_at))


async def minor_before_rating(t: _Turn, key: str, anchor: datetime | None, *, due: bool) -> bool:
    rows = (await _rows_after(t.cfg.account_id, t.c.fan_id, anchor) if anchor is not None
            else await pic_rating.load_turn(t.cfg.account_id, t.c.fan_id))
    return _minor(t.f, fan_state(t.f, key), rows, t.now, due=due)


async def reads(account_id: str, fans: dict[int, Fan], now: datetime | None = None) -> dict[int, Read]:
    now = now or datetime.utcnow()
    by_fan = {fid: st for fid, f in fans.items()
              if (active(st := state_of(f)) or follow(f, st, now)) and pic_rating.parse_iso(st.get("close_at"))}
    if not by_fan:
        return {}
    since = min(pic_rating.parse_iso(st["close_at"]) for st in by_fan.values())
    close_ids = [int(st["close_msg_id"]) for st in by_fan.values() if str(st.get("close_msg_id") or "").isdigit()]
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.fan_id, Message.message_id, Message.direction, Message.media_count,
                   Message.raw_json, Message.created_at, Message.automation_kind, Message.body)
            .where(Message.account_id == str(account_id), Message.fan_id.in_(list(by_fan)),
                   Message.is_unsent.is_(False), Message.created_at > since)
            .order_by(Message.fan_id, Message.created_at, Message.message_id)
        )).all()
        paid = {int(r[0]) for r in (await s.execute(
            select(Message.message_id).where(Message.account_id == str(account_id),
                                             Message.message_id.in_(close_ids), Message.is_paid.is_(True))
        )).all()} if close_ids else set()
    grouped: dict[int, list] = {}
    for r in rows:
        grouped.setdefault(int(r.fan_id), []).append(r)
    out: dict[int, Read] = {}
    for fid, st in by_fan.items():
        close_at, anchor = pic_rating.parse_iso(st["close_at"]), _anchor_at(st)
        seen = pic_rating.seen_ids(fans[fid])
        mine = [r for r in grouped.get(fid, []) if r.created_at > close_at]
        after = [r for r in mine if r.created_at > anchor
                 and not (r.direction == "out" and r.automation_kind in TURN_NEUTRAL_KINDS)]
        photo_rows = pic_rating.current_turn(mine) if follow(fans[fid], st, now) else mine
        pic = next((r for r in reversed(photo_rows) if r.direction == "in" and r.media_count and newer(st, r.created_at)
                    and str(r.message_id) not in seen and pic_rating.has_photo(r.raw_json)), None)
        ins = [r.created_at for r in after if r.direction == "in"]
        out[fid] = Read(
            paid=str(st.get("close_msg_id") or "").isdigit() and int(st["close_msg_id"]) in paid,
            turns=wcfi_decide.fan_turns(r.direction for r in after),
            pic_id=None if pic is None else int(pic.message_id),
            last_in_at=max(ins) if ins else None,
            flagged=_minor(fans[fid], st, mine, now))
    return out


def snap_of(read: Read, *, bought: bool, expired: bool, discount_pending: bool, ask_satisfied: bool,
            after: int, pending: bool = False) -> wcfi_decide.RateSnap:
    return wcfi_decide.RateSnap(
        bought=read.paid or bought, expired=expired, discount_pending=discount_pending, ask_satisfied=ask_satisfied,
        pic=read.pic_id is not None, turns=read.turns, after=after, pending=pending)


def snap_for_fan(f: Fan | None, read: Read | None, *, now: datetime, content_payer: bool, on: bool,
                 after: int) -> wcfi_decide.RateSnap | None:
    st = state_of(f)
    if pic_rating.parse_iso(st.get("close_at")) is None:
        return None
    read = read or Read()
    pending = replay_of(st) is not None
    if not active(st):
        if on and (read.pic_id is not None or pending) and follow(f, st, now):
            return wcfi_decide.RateSnap(
                bought=False, expired=False, discount_pending=False, ask_satisfied=True, pic=read.pic_id is not None,
                turns=read.turns, after=after, follow=True, pending=pending)
        return None
    moved = max(x for x in (_anchor_at(st), read.last_in_at) if x is not None)
    return snap_of(read, bought=content_payer, expired=not on or now - moved > TTL,
                   discount_pending=bool(st.get("rated_at")),
                   ask_satisfied=bool(st.get("rate_asked_at") or st.get("reask_at") or pic_rating.is_rated(f)), after=after, pending=pending)


async def _merge(account_id: str, fan_id: int, patch: dict, key: str = pic_rating.STATE_KEY) -> dict:
    return (await pic_rating.update_state(account_id, fan_id, {key: patch})).get(key, {})


async def save_keys(t: _Turn, patches: pic_rating.PatchBuilder) -> None:
    got = await pic_rating.update_state(t.cfg.account_id, t.c.fan_id, patches)
    if got:
        for key, state in got.items():
            put_fan_state(t.f, key, state)
    else:
        pic_rating.apply_patches(t.f, patches(t.f) if callable(patches) else patches)


async def save(t: _Turn, patch: dict, key: str = pic_rating.STATE_KEY) -> dict:
    await save_keys(t, {key: patch})
    return fan_state(t.f, key)


def close_state(cfg, reason: str) -> dict | None:
    return {"close_reason": reason} if cfg.rate_on else None


async def stamp_in(s, fan: Fan, rate: dict, now: datetime, close: dict) -> None:
    rec = wcfi_offers.record(fan.fan_id, close)
    if rec is not None and rec["msg_id"] is None:
        now = await wcfi_offers.recover_msg(s, fan.account_id, rec) or now
    mid = None if rec is None else rec["msg_id"]
    kept = {k: v for k, v in state_of(fan).items() if k in ("rating", "history", "seen", "rerate_verdicts")}
    put_fan_state(fan, pic_rating.STATE_KEY, {**kept, **rate, "close_at": now.isoformat(),
                                   "close_msg_id": None if mid is None else str(mid)})


async def enter(t: _Turn) -> bool:
    if not t.cfg.rate_on or t.close_outcome not in ("sent", "already"):
        return False
    async with get_session() as s:
        st = state_of(await s.get(Fan, (str(t.cfg.account_id), int(t.c.fan_id))))
    if not active(st):
        return False
    put_fan_state(t.f, pic_rating.STATE_KEY, st)
    t.out.kind = "rate_wait"
    return True


async def _active_fans(account_id: str, fan_ids=None) -> dict[int, Fan]:
    q = select(Fan).where(Fan.account_id == str(account_id), Fan.custom_fields.like(f'%"{pic_rating.STATE_KEY}"%'))
    if fan_ids is not None:
        q = q.where(Fan.fan_id.in_([int(x) for x in fan_ids]))
    async with get_session() as s:
        rows = (await s.execute(q)).scalars().all()
        s.expunge_all()
    return {int(f.fan_id): f for f in rows if active(state_of(f))}


def graduation_listed(fan: Fan | None, entry: tuple[str | None, datetime]) -> bool:
    reason, at = entry
    st = state_of(fan)
    return st.get("graduation_skip_at") == at.isoformat() and reason == (st.get("close_reason") or "info")


async def _close(account_id: str, fan_id: int, st: dict, kind: str) -> None:
    now = datetime.utcnow()
    inserted = await wc._skip_and_collect(account_id, fan_id, st.get("close_reason") or "info", at=now)
    await _merge(account_id, fan_id, {"done_at": now.isoformat(), "done_reason": kind, "photo_verdicts": None,
                                    "graduation_skip_at": now.isoformat() if inserted else None})


async def release(account_id: str, fan_ids) -> int:
    ids = list(fan_ids)
    if not ids:
        return 0
    fans = await _active_fans(account_id, ids)
    for fid, f in fans.items():
        await _close(account_id, fid, state_of(f), "full_ai")
    return len(fans)


async def sweep(account_id: str, now: datetime, fan_ids=None) -> int:
    fans = await _active_fans(account_id, fan_ids)
    if not fans:
        return 0
    from . import full_ai_owner_io
    claimed, _ = await full_ai_owner_io.stand_down(account_id, list(fans), lane=wc._PURPOSE)
    n = await release(account_id, claimed)
    rest = {fid: f for fid, f in fans.items() if fid not in claimed}
    rd = await reads(account_id, rest)
    payers = await wc.content_payer_fans(account_id, set(rest))
    for fid, f in rest.items():
        if rd.get(fid) and rd[fid].flagged:
            continue
        snap = snap_for_fan(f, rd.get(fid), now=now, content_payer=fid in payers, on=True, after=1)
        if snap is not None and (snap.bought or snap.expired):
            await _close(account_id, fid, state_of(f), "graduated")
            n += 1
    return n


async def step(t: _Turn, action: str) -> bool:
    if action == "graduate":
        await _end(t, "graduated")
        return True
    if action == "finish":
        if not state_of(t.f).get("discount_due", True) or await _discount(t):
            await _end(t, "rated")
        return True
    if action == "ask":
        return await _ask(t)
    if action == "rate":
        return await _rate(t)
    if action == "rerate":
        ready, pic = await screen_pending(t, pic_rating.parse_iso(state_of(t.f).get("close_at")), pic_rating.STATE_KEY)
        if ready and pic is not None and await rate_pic(t, *pic) == "rerated":
            t.out.kind = "rerated"
        return True
    return False


async def _end(t, kind: str) -> None:
    t.out.kind = kind
    if t.cfg.dry_run:
        return
    await _close(t.cfg.account_id, t.c.fan_id, state_of(t.f), kind)
    t.out.newly_skiplisted += 1


async def _ask(t) -> bool:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return True
    await _send_and_stamp(t, [t.cfg.settings.rate_ask_line],
                          f"wcfi_rate_ask:{t.c.fan_id}:{state_of(t.f).get('close_at')}",
                          lambda _fan, now: {pic_rating.STATE_KEY: {"rate_asked_at": now}})
    if t.sent_ok:
        t.out.kind = "rate_asked"
    return True


async def _send_and_stamp(t: _Turn, parts: list[str], anchor: str, stamp, *, ledger: bool = False) -> bool:
    await wc._turn_mark_read(t)
    landed: list[int] = []
    try:
        await wc._turn_send_bubbles(t, parts, landed, anchor=anchor, ledger=ledger)
    finally:
        if landed and len(landed) == len(parts):
            await save_keys(t, lambda fan: stamp(fan, pic_rating.now_iso()))
        if landed:
            await wc._mark_reply_sent(t.cfg.account_id, t.c.fan_id, t.now)
            t.out.replies_sent += 1
    return len(landed) == len(parts)


async def _seen(t, pic_id: int, why: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    await save_keys(t, lambda fan: {key: pic_rating.seen_patch(fan, pic_id, key)})
    log.info("welcome rate pic not rated (%s) account=%s fan=%s msg=%s", why, t.cfg.account_id,
             t.c.fan_id, pic_id)


async def flag(t, key: str, reason: str = pic_rating.FLAGGED, *, why: str | None = None) -> None:
    t.out.kind = "rate_flagged"
    if t.cfg.dry_run:
        return
    aid, fid = t.cfg.account_id, t.c.fan_id
    async with get_session() as s:
        await pic_rating.flag_fan(s, aid, fid, t.now, key=key, reason=reason)
    why = why or ("says he is under 18" if reason == pic_rating.FLAGGED_MINOR else "photo unavailable")
    log.warning("welcome rate flagged for a human (%s; paused, nothing stored) account=%s fan=%s", why, aid, fid)
    t.out.newly_skiplisted += 1


async def _rate(t) -> bool:
    ready, pic = await screen_pending(t, pic_rating.parse_iso(state_of(t.f).get("close_at")), pic_rating.STATE_KEY)
    if not ready:
        return True
    if pic is None:
        return False
    done = await rate_pic(t, *pic)
    if done == "rerated" or (done == "rated" and await _discount(t)):
        await _end(t, "rated")
    return done != "skipped"


async def _unavailable(t: _Turn, verdicts: dict, attachment: str, key: str) -> None:
    if t.cfg.dry_run:
        return
    pending = verdicts.get(attachment) or {}
    last = pic_rating.parse_iso(pending.get("screened_at"))
    if last is not None and t.now - last < _PIC_RETRY_GAP:
        return
    tries = pending.get("tries", 0) + 1
    if tries >= _PIC_TRIES:
        await flag(t, key)
        return
    verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
    await save(t, {"photo_verdicts": verdicts}, key)


Pic = tuple[int, str, str | None, str, dict[str, Any] | None, dict[str, Any] | None]


def _resting(verdict: dict | None, now: datetime) -> bool:
    last = pic_rating.parse_iso((verdict or {}).get("screened_at"))
    return last is not None and now - last < _PIC_RETRY_GAP


def replay_of(st: dict) -> dict | None:
    p = st.get("pending_rating") or {}
    return p if p.get("parts") and p.get("rec") else None


def _verdict(v: list) -> tuple[str | None, str, dict[str, Any] | None, dict[str, Any] | None]:
    bucket, desc, fields, extra = [*v, "", None, None][:4]
    return (bucket, desc or "", fields if isinstance(fields, dict) else None,
            extra if isinstance(extra, dict) else None)


async def _rows_after(account_id: str, fan_id: int, anchor: datetime) -> list:
    async with get_session() as s:
        return list((await s.execute(
            select(Message.message_id, Message.direction, Message.body, Message.media_count, Message.raw_json,
                   Message.created_at, Message.automation_kind)
            .where(Message.account_id == str(account_id), Message.fan_id == int(fan_id),
                   Message.is_unsent.is_(False), Message.created_at > anchor)
            .order_by(Message.created_at, Message.message_id))).all())


async def screen_pending(t: _Turn, anchor: datetime | None, key: str, *,
                         face: bool = False) -> tuple[bool, Pic | None]:
    if anchor is None:
        return True, None
    aid, fid = t.cfg.account_id, t.c.fan_id
    st = fan_state(t.f, key)
    seen = pic_rating.seen_ids(t.f)
    verdicts = dict(st.get("photo_verdicts") or {})
    rows = await _rows_after(aid, fid, anchor)
    if not any(r.direction == "in" for r in rows):
        return replay_of(st) is None, None
    if (p := replay_of(st)) is not None:
        pid = int(p["pic_id"])
        live_turn = any(r.direction == "in" and r.message_id == pid for r in pic_rating.current_turn(rows))
        if str(pid) not in seen:
            if live_turn or await asyncio.to_thread(pic_rating.landed_parts, aid, wc._turn_keys(t)[0], fid,
                                                    _rating_anchor(fid, pid), p["parts"][:1]):
                return True, (pid, "", p.get("bucket"), "", None, None)
        await _seen(t, pid, "stale_turn", key)
        return False, None
    if follow(t.f, st, t.now):
        rows = pic_rating.current_turn(rows)

    checked = 0
    pic = None
    for n in range(len(rows) - 1, -1, -1):
        r = rows[n]
        if (r.direction != "in" or not r.media_count or str(r.message_id) in seen
                or not newer(st, r.created_at)):
            continue
        photos = list(pic_rating.photos_of(r.raw_json))
        if not photos:
            continue
        words = _strip_html(r.body).strip()
        for i, photo in enumerate(photos):
            attachment = f"{r.message_id}:{i}:{photo.get('id', '')}"
            verdict = verdicts.get(attachment)
            if isinstance(verdict, list) and not pic_rating.gated(verdict):
                verdict = None
            if verdict is None or isinstance(verdict, dict):
                if not t.cfg.rate_keys or checked >= _PICS_PER_PASS or _resting(verdict, t.now):
                    return False, None
                checked += 1
                image = await pic_rating.fetch_image(t.client, still_url(photo))
                if image is None:
                    await _unavailable(t, verdicts, attachment, key)
                    return False, None
                j = await pic_rating.judge(aid, image, fan_id=fid, words=words)
                if pic_rating.age_gate(j.read, aid, fid):
                    await flag(t, key, pic_rating.FLAGGED_MINOR, why="photo may show someone under 18")
                    return False, None
                tries = (verdict or {}).get("tries", 0) + 1
                if j.bucket is None and tries < _PIC_TRIES:
                    if not t.cfg.dry_run:
                        verdicts[attachment] = {"tries": tries, "screened_at": t.now.isoformat()}
                        await save(t, {"photo_verdicts": verdicts}, key)
                    return False, None
                keep = j.read is not None and j.bucket in pic_rating.FLATTERING
                extra = pic_rating.record_extra(j.probs, j.read.raw if keep else None)
                if face and (seen_face := pic_rating.face_view(j.read)):
                    extra["face"] = seen_face
                verdict = verdicts[attachment] = [j.bucket, j.read.desc[:600] if keep else "",
                                                  dict(j.read.fields) if keep else None, extra, pic_rating.GATE]
                if not t.cfg.dry_run:
                    await save(t, {"photo_verdicts": verdicts}, key)
            if pic is None:
                pic = (int(r.message_id), words, *_verdict(verdict))
    return True, pic


def _rating_anchor(fan_id: int, pic_id: int) -> str:
    return f"wcfi_rate:{fan_id}:{pic_id}"


async def rate_pic(t: _Turn, pic_id: int, words: str, bucket: str | None, desc: str,
                   fields: dict[str, Any] | None = None, extra: dict[str, Any] | None = None,
                   key: str = pic_rating.STATE_KEY, *, rerate: bool = False) -> str:
    fid = t.c.fan_id
    pending = replay_of(fan_state(t.f, key))
    if pending is not None and pending["pic_id"] == str(pic_id):
        if t.cfg.dry_run:
            t.out.kind, t.out.replies_sent = "dry_run", 1
            return "dry_run"
        pending = {**pending, "tries": pending.get("tries", 0) + 1,
                   "first": pending["first"] and not pic_rating.is_rated(t.f)}
        await save(t, {"pending_rating": pending}, key)
    else:
        prepared = await _prepare(t, pic_id, words, bucket, desc, fields, extra, key, rerate)
        if isinstance(prepared, str):
            return prepared
        pending = prepared

    def stamp(fan: Fan, now: str) -> dict[str, dict]:
        patches = pic_rating.rating_patch(fan, pending["rec"])
        patches[key] = {**patches.get(key, {}), **pic_rating.seen_patch(fan, pic_id, key), "rated_at": now,
                        "discount_due": pending["first"]}
        return patches

    if not await _send_and_stamp(t, pending["parts"], _rating_anchor(fid, pic_id), stamp, ledger=True):
        if pending["tries"] >= _PIC_TRIES:
            await _seen(t, pic_id, "send_failed", key)
        return "unsent"
    return "rated" if pending["first"] else "rerated"


async def _prepare(t: _Turn, pic_id: int, words: str, bucket: str | None, desc: str,
                   fields: dict[str, Any] | None, extra: dict[str, Any] | None, key: str,
                   rerate: bool = False) -> dict | str:
    verdict = pic_rating.pic_verdict(t.f, bucket, reasked=bool(fan_state(t.f, key).get("reask_at")))
    if verdict is pic_rating.PicAction.REASK:
        return await _reask(t, pic_id, key)
    if verdict is pic_rating.PicAction.SKIP:
        await _seen(t, pic_id, bucket or "no_answer", key)
        return "skipped"
    pending = fan_state(t.f, key).get("pending_rating") or {}
    tries = pending.get("tries", 0) if pending.get("pic_id") == str(pic_id) else 0
    if tries >= _PIC_TRIES:
        await _seen(t, pic_id, "rate_exhausted", key)
        return "skipped"
    pending = {"pic_id": str(pic_id), "bucket": bucket, "tries": tries}
    if not t.cfg.dry_run:
        pending["tries"] += 1
        await save(t, {"pending_rating": pending}, key)
    package = (extra or {}).get("kind") == "package"
    parts = await write_rating(t, verdict.bucket, desc, words, fields=fields, prev=verdict.prev,
                               face=(extra or {}).get("face") if package else None)
    if not parts:
        if pending["tries"] < _PIC_TRIES and not t.cfg.dry_run:
            return "blocked"
        await _seen(t, pic_id, "write_failed", key)
        return "skipped"
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    pending = {**pending, "parts": parts, "first": verdict.first and not rerate,
               "rec": pic_rating.rating_record(verdict.bucket, desc, fields or pic_rating.blank_fields(),
                                               pic_rating.now_iso(), extra)}
    await save(t, {"pending_rating": pending}, key)
    return pending


async def _reask(t: _Turn, pic_id: int, key: str) -> str:
    if t.cfg.dry_run:
        t.out.kind, t.out.replies_sent = "dry_run", 1
        return "dry_run"
    await _send_and_stamp(t, [t.cfg.settings.rate_unclear_line], f"wcfi_rate_reask:{t.c.fan_id}:{pic_id}",
                          lambda fan, now: {key: {**pic_rating.seen_patch(fan, pic_id, key), "reask_at": now}})
    if not t.sent_ok:
        return "unsent"
    t.out.kind = "rate_reasked"
    return "reasked"


async def write_rating(t: _Turn, bucket: str, desc: str, words: str, *, fields: dict[str, Any] | None = None,
                       purpose: str | None = None, lang: str | None = None,
                       prev: dict[str, Any] | None = None, face: dict[str, Any] | None = None) -> list[str] | None:
    cfg = t.cfg
    purpose = purpose or wc._PURPOSE
    lang = lang or _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
    try:
        res = await freed_chat(
            budget_s=INLINE_MAX_S, model=cfg.model,
            messages=pic_rating.rating_messages(cfg.persona, cfg.guardrail, bucket, desc, words, lang, fields, prev,
                                                face),
            purpose=purpose, account_id=cfg.account_id, fan_id=t.c.fan_id,
            temperature=cfg.settings.reply_temperature)
    except (run_slot.SlotLost, LLMCapExceeded, LLMKeyError):
        raise
    except Exception:
        log.warning("welcome rate writer failed account=%s fan=%s", cfg.account_id, t.c.fan_id, exc_info=True)
        return None
    raw, _ = await wc._turn_tag_and_finalize(t, (res.content or "").strip(), "skip", lang, purpose=purpose)
    descs = [desc, str((prev or {}).get("desc") or "")]
    if not pic_rating.leaks(raw, descs):
        parts = await wc._turn_shape(t, raw, lang, None, multiline=True)
        if not parts or not pic_rating.leaks("\n".join(parts), descs):
            return parts
    t.out.kind = "rate_leak"
    log.warning("welcome rate writer echoed its input, dropped account=%s fan=%s", cfg.account_id, t.c.fan_id)
    return None


async def write_face(t: _Turn, face: dict[str, Any] | None, words: str, *, purpose: str | None = None,
                     lang: str | None = None) -> list[str]:
    cfg = t.cfg
    purpose = purpose or wc._PURPOSE
    lang = lang or _language.resolve_language(cfg.account_lang, getattr(t.f, "language", None))
    try:
        res = await freed_chat(
            budget_s=INLINE_MAX_S, model=cfg.model,
            messages=pic_rating.face_messages(cfg.persona, cfg.guardrail, face, words, lang),
            purpose=purpose, account_id=cfg.account_id, fan_id=t.c.fan_id,
            temperature=cfg.settings.reply_temperature)
    except (run_slot.SlotLost, LLMCapExceeded, LLMKeyError):
        raise
    except Exception:
        log.warning("welcome face line writer failed account=%s fan=%s", cfg.account_id, t.c.fan_id, exc_info=True)
        return []
    raw, _ = await wc._turn_tag_and_finalize(t, (res.content or "").strip(), "skip", lang, purpose=purpose)
    if pic_rating.leaks(raw, []):
        return []
    parts = await wc._turn_shape(t, raw, lang, None) or []
    return [] if pic_rating.leaks("\n".join(parts), []) else parts


async def _paid(account_id: str, st: dict) -> bool:
    mid = str(st.get("close_msg_id") or "")
    if not mid.isdigit():
        return False
    async with get_session() as s:
        return bool((await s.execute(select(Message.is_paid).where(
            Message.account_id == str(account_id), Message.message_id == int(mid)))).scalar())


class _DiscountStamps:
    label = "discount PPV"

    def __init__(self, t):
        self.t = t
        self.msg_id: str | None = None

    async def read(self) -> tuple[bool, datetime | None]:
        async with get_session() as s:
            fan = await s.get(Fan, (str(self.t.cfg.account_id), int(self.t.c.fan_id)))
        st = state_of(fan)
        return bool(st.get("discount_at")), pic_rating.parse_iso(st.get("discount_sending_at"))

    async def start(self, at: datetime | None, ppv: Any, *, tries: int = 0) -> None:
        await save(self.t, {"discount_sending_at": at.isoformat() if at else None, "discount_tries": tries,
                            "discount_payload": ppv.held() if ppv is not None else None})

    async def still_due(self) -> bool:
        return not await _paid(self.t.cfg.account_id, state_of(self.t.f))

    async def done(self, now: datetime, msg_id, _ppv: Any) -> None:
        self.msg_id = None if msg_id is None else str(msg_id)
        await save(self.t, {"discount_at": now.isoformat(timespec="seconds"), "discount_msg_id": self.msg_id,
                             "discount_sending_at": None, "discount_payload": None})

    def anchor(self, at: datetime) -> str:
        return f"rate_discount:{at.isoformat()}"


async def _operator_since_rating(t, st: dict) -> bool:
    at = pic_rating.parse_iso(st.get("rated_at")) or pic_rating.parse_iso(st.get("close_at"))
    if at is None:
        return False
    q = select(Message.message_id).where(
        Message.account_id == t.cfg.account_id, Message.fan_id == t.c.fan_id, Message.created_at >= at,
        Message.direction == "out", Message.automation_kind.is_(None), Message.mass_run_id.is_(None),
        Message.is_unsent.is_(False))
    if t.sent_ids:
        q = q.where(Message.message_id.notin_(t.sent_ids))
    async with get_session() as s:
        return (await s.execute(q.limit(1))).scalar() is not None


async def _discount(t) -> bool:
    aid, fid, st = t.cfg.account_id, t.c.fan_id, state_of(t.f)
    if st.get("discount_at") or await _operator_since_rating(t, st):
        return True
    if await _paid(aid, st):
        return True
    close = fan_state(t.f, wcfi_offers.STATE_KEY)
    if held := st.get("discount_payload"):
        media, cents, text = held["media_ids"], held["price_cents"], held["text"]
    else:
        media = [int(x) for x in close.get("media_ids") or []]
        offer = discount_offer(int(close.get("price_cents") or 0), t.cfg.settings.rate_discount_pct,
                               t.cfg.settings.rate_discount_caption)
        if offer is None or not media:
            return True
        cents, _, text = offer
    if reason := burst_refusal(aid, fid, [{"media_files": media, "price": cents / 100}]):
        t.out.kind, t.out.refused = "refused", reason
        return False
    bundle, close_mid = wcfi_offers.bundle_close(close, st.get("close_msg_id"))
    ppv = wc._ClosingPPV(text, media, cents, bundle=bundle, tries=int(st.get("discount_tries") or 0))

    ready, _ = await screen_pending(t, pic_rating.parse_iso(st.get("close_at")), pic_rating.STATE_KEY)
    if not ready:
        return False

    outcome = await wc._send_closing_ppv(t.client, aid, fid, ppv, dry_run=t.cfg.dry_run,
                                         check_turn=lambda: wc._check_turn(t), stamps=_DiscountStamps(t),
                                         revalidate=wc._bundle_recheck(t, ppv, hold=False, exclude_message_id=close_mid))
    if outcome == "sent":
        t.out.replies_sent += 1
        t.sent_ok = True
    elif outcome == "dry_run":
        t.out.kind, t.out.replies_sent = "dry_run", 1
    elif outcome in ("failed", "unsent"):
        t.out.errors += 1
    log.info("welcome rate discount PPV %s account=%s fan=%s price_cents=%d", outcome, aid, fid, cents)
    return discount_settled(outcome)
