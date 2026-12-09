from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

import llm_client
import send_ops
from sqlalchemy import case, func, select

from automations import pic_rating
from automations._prompt_rules import onplatform_guardrail
from automations.fan_state import fan_state
from automations.full_ai_writers import (
    PURPOSE, WriteResult, strip_labels, strip_quotes, walk,
)
from automations.wcfi_settings import REPLY_TEMPERATURE
from automations.welcome_chatter_for_info import _load_persona
from db.engine import get_session
from db.models import AiDecision, Fan
from jsonsafe import load_dict

log = logging.getLogger(__name__)

ROW = "rerate"
OVERRIDES = frozenset({"chat", "sext", "sell_now", "tease"})
KEEPS = frozenset({"stop", "offer_details"})
_RECONCILE_ROWS = 5
_RETRY_GAP = timedelta(minutes=10)
_MAX_TRIES = 3
SEND_KIND = "full_ai_live"


def on() -> bool:
    return os.environ.get("FULL_AI_RERATE", "1").strip().lower() not in ("0", "off", "false", "no")


@dataclass(frozen=True)
class Rerate:
    pic_id: int
    bucket: str
    read: pic_rating.PicRead
    words: str
    prev: dict[str, Any]
    probs: dict[str, float] | None = None
    at: str = field(default_factory=pic_rating.now_iso)

    def descs(self) -> list[str]:
        return [self.read.desc, str(self.prev.get("desc") or "")]

    def leaks(self, parts: list[str]) -> bool:
        return pic_rating.leaks("\n".join(parts), self.descs())

    def record(self) -> dict:
        return pic_rating.rating_record(self.bucket, self.read.desc, self.read.fields, self.at,
                                        pic_rating.record_extra(self.probs, self.read.raw))

    def json(self) -> dict[str, Any]:
        return {"pic_id": str(self.pic_id), "bucket": self.bucket, "score": pic_rating.SCORES[self.bucket],
                "record": self.record()}


def overrides(d) -> bool:
    return d.route in OVERRIDES and d.row not in KEEPS


def _pic(rows: list, seen: set[str]) -> int | None:
    first = len(rows) - len(pic_rating.current_turn(rows))
    return next((i for i in range(len(rows) - 1, first - 1, -1) if rows[i].direction == "in"
                 and rows[i].media_count and str(rows[i].message_id) not in seen
                 and pic_rating.has_photo(rows[i].raw_json)), None)


def send_anchor(pic_id: int) -> str:
    return f"rerate:{pic_id}"


async def _claimed(account_id: str, fan_id: int, pic_id: int) -> bool:
    reply = case((func.json_valid(AiDecision.reply_json), AiDecision.reply_json), else_="{}")
    async with get_session() as s:
        prior = await s.scalar(select(AiDecision.id).where(
            AiDecision.account_id == str(account_id), AiDecision.fan_id == int(fan_id),
            AiDecision.mode == "live", AiDecision.route_row == ROW,
            AiDecision.status.in_(("sending", "sent", "unconfirmed")),
            func.json_extract(reply, "$.rerate.pic_id") == str(pic_id)).limit(1))
    return prior is not None or await asyncio.to_thread(
        send_ops.started_automated, account_id, SEND_KIND, str(fan_id), send_anchor(pic_id))


class MinorPic(Exception):
    pass


async def _fan(account_id: str, fan_id: int) -> Fan | None:
    async with get_session() as s:
        return await s.get(Fan, (str(account_id), int(fan_id)))


async def _screen_photo(account_id: str, fan_id: int, f: Fan, prev: dict, m, words: str,
                        client, cache: dict) -> Rerate | None:
    pic_id = int(m.message_id)
    cached = cache.get("read")
    if cached and cache.get("gate") == pic_rating.GATE:
        return Rerate(pic_id, cache["bucket"], pic_rating.PicRead(**cached), words, prev, cache.get("probs"))
    now = datetime.utcnow()
    last = pic_rating.parse_iso(cache.get("at"))
    if not cached and last is not None and now - last < _RETRY_GAP:
        return None
    if not await pic_rating.keys_ready(account_id):
        return None
    image = await pic_rating.fetch_image(client, pic_rating.photo_url(m.raw_json))
    j = await pic_rating.judge(account_id, image, fan_id=fan_id, words=words) if image else pic_rating.Judged()
    if pic_rating.age_gate(j.read, account_id, fan_id):
        raise MinorPic
    tries = cache.get("tries", 0) + 1
    verdict = pic_rating.pic_verdict(f, j.bucket if j.read else None)
    if not isinstance(verdict, pic_rating.Rate) and (j.bucket is not None or tries >= _MAX_TRIES):
        await pic_rating.update_state(account_id, fan_id, lambda f: {
            pic_rating.STATE_KEY: pic_rating.seen_patch(f, pic_id, pic_rating.STATE_KEY)})
    else:
        def patch(f: Fan) -> dict:
            entries = fan_state(f, pic_rating.STATE_KEY).get("rerate_verdicts") or {}
            entry = {"at": now.isoformat(), "tries": tries}
            if isinstance(verdict, pic_rating.Rate) and j.read is not None:
                entry.update(read={k: v for k, v in asdict(j.read).items() if k not in ("image", "face")}, bucket=verdict.bucket,
                             probs=j.probs, gate=pic_rating.GATE)
            return {pic_rating.STATE_KEY: {"rerate_verdicts": {**entries, str(pic_id): entry}}}
        await pic_rating.update_state(account_id, fan_id, patch)
    if isinstance(verdict, pic_rating.Rate) and j.read is not None:
        return Rerate(pic_id, verdict.bucket, j.read, words, prev, j.probs)
    return None


async def screen(account_id: str, fan_id: int, rows: list, client: Any) -> Rerate | None:
    if not on() or client is None:
        return None
    f = await _fan(account_id, fan_id)
    if f is None or (prev := pic_rating.last_rating(f)) is None:
        return None
    i = _pic(rows, pic_rating.seen_ids(f))
    if i is None:
        return None
    m, words = rows[i], pic_rating.his_turn(rows, i)
    pid = int(m.message_id)
    if await _claimed(account_id, fan_id, pid):
        return None
    cache = fan_state(f, pic_rating.STATE_KEY).get("rerate_verdicts") or {}
    return await _screen_photo(account_id, fan_id, f, prev, m, words, client, cache.get(str(pid)) or {})


async def write(facts, rr: Rerate, deadline: float) -> WriteResult:
    msgs = pic_rating.rating_messages(
        await _load_persona(facts.account_id), onplatform_guardrail(facts.platform_label.upper()), rr.bucket,
        rr.read.desc, rr.words, facts.lang or "en", rr.read.fields, rr.prev)

    async def try_once(writer: str, timeout: float) -> tuple[str, str | None]:
        r = await llm_client.chat(model=writer, messages=msgs, purpose=PURPOSE, account_id=facts.account_id,
                                  fan_id=facts.fan_id, temperature=REPLY_TEMPERATURE, timeout_s=timeout,
                                  max_attempts=1)
        text = strip_quotes(strip_labels((r.content or "").strip()))
        return text, ("leak" if text and pic_rating.leaks(text, rr.descs()) else None)

    return await walk(facts.config, facts.config["writers"], deadline, try_once)


async def land(s, account_id: str, fan_id: int, pic_id: int, record: dict) -> bool:
    f = await pic_rating.locked_fan(s, account_id, fan_id)
    if f is None or pic_rating.flagged(f) or str(pic_id) in pic_rating.seen_ids(f):
        return False
    patches = pic_rating.rating_patch(f, record)
    patches[pic_rating.STATE_KEY].update(pic_rating.seen_patch(f, pic_id, pic_rating.STATE_KEY))
    pic_rating.apply_patches(f, patches)
    return True


async def reconcile(account_id: str, fan_id: int) -> int:
    n = 0
    async with get_session() as s:
        rows = (await s.execute(select(AiDecision).where(
            AiDecision.account_id == str(account_id), AiDecision.fan_id == int(fan_id),
            AiDecision.route_row == ROW, AiDecision.status == "unconfirmed")
            .order_by(AiDecision.id.desc()).limit(_RECONCILE_ROWS))).scalars().all()
        for r in rows:
            reply = load_dict(r.reply_json)
            pending = reply.get("rerate")
            if not isinstance(pending, dict):
                continue
            pic, record = str(pending.get("pic_id") or ""), pending.get("record")
            parts = reply.get("parts") or []
            if not isinstance(parts, list) or not all(isinstance(p, dict) and isinstance(p.get("text"), str)
                                                       and p["text"] for p in parts):
                continue
            if (pic.isdecimal() and isinstance(record, dict)
                    and await asyncio.to_thread(pic_rating.landed_parts, account_id, SEND_KIND, fan_id,
                                                send_anchor(int(pic)), [p["text"] for p in parts], match_text=True)
                    and await land(s, account_id, fan_id, int(pic), record)):
                n += 1
    if n:
        log.info("full_ai rerate reconciled account=%s fan=%s n=%d", account_id, fan_id, n)
    return n
