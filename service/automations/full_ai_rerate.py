from __future__ import annotations

import html
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import llm_client
from sqlalchemy import select

from automations import wcfi_rate
from automations._bubbles import _strip_html
from automations._prompt_rules import onplatform_guardrail
from automations.fan_state import fan_state, put_fan_state
from automations.full_ai_writers import (
    _REPLY_TEMPERATURE, PURPOSE, WriteResult, _load_persona, strip_labels, strip_quotes, walk,
)
from db.engine import get_session
from db.models import AiDecision, Fan, Message
from jsonsafe import load_dict

log = logging.getLogger(__name__)

ROW = "rerate"
FLAGGED = "flagged"
OVERRIDES = frozenset({"chat", "sext", "sell_now", "tease"})
KEEPS = frozenset({"stop", "offer_details"})
_RECONCILE_ROWS = 5


def on() -> bool:
    return os.environ.get("FULL_AI_RERATE", "1").strip().lower() not in ("0", "off", "false", "no")


@dataclass(frozen=True)
class Rerate:
    pic_id: int
    bucket: str
    read: wcfi_rate.PicRead
    words: str
    prev: dict[str, Any]
    at: str = field(default_factory=wcfi_rate.now_iso)

    def descs(self) -> list[str]:
        return [self.read.desc, str(self.prev.get("desc") or "")]

    def leaks(self, parts: list[str]) -> bool:
        return wcfi_rate.leaks("\n".join(parts), self.descs())

    def json(self) -> dict[str, Any]:
        return {"pic_id": str(self.pic_id), "bucket": self.bucket, "score": wcfi_rate.SCORES[self.bucket],
                "record": wcfi_rate.rating_record(self.bucket, self.read, self.at)}


def overrides(d) -> bool:
    return d.route in OVERRIDES and d.row not in KEEPS


def _pic(rows: list, seen: set[str]) -> int | None:
    for i in range(len(rows) - 1, -1, -1):
        m = rows[i]
        if m.direction != "in":
            return None
        if m.media_count and str(m.message_id) not in seen and wcfi_rate.has_photo(m.raw_json):
            return i
    return None


async def _mark_seen(account_id: str, fan_id: int, f: Fan | None, pic_id: int,
                     patches: dict[str, dict] | None = None) -> None:
    patches = patches or {}
    seen = [*(wcfi_rate.state_of(f).get("seen") or []), str(pic_id)]
    patches[wcfi_rate.STATE_KEY] = {**patches.get(wcfi_rate.STATE_KEY, {}), "seen": seen}
    await wcfi_rate._merge_keys(account_id, fan_id, patches)


async def _fan(account_id: str, fan_id: int) -> Fan | None:
    async with get_session() as s:
        return await s.get(Fan, (str(account_id), int(fan_id)))


async def screen(account_id: str, fan_id: int, rows: list, client: Any) -> Rerate | str | None:
    if not on() or client is None:
        return None
    f = await _fan(account_id, fan_id)
    prev = wcfi_rate.last_rating(f)
    if prev is None:
        return None
    i = _pic(rows, {str(x) for x in wcfi_rate.state_of(f).get("seen") or []})
    if i is None:
        return None
    m, words = rows[i], wcfi_rate.his_turn(rows, i)
    if wcfi_rate.under_18(words):
        await wcfi_rate.flag_fan(account_id, fan_id, datetime.utcnow())
        await _mark_seen(account_id, fan_id, f, m.message_id)
        log.warning("full_ai rerate flagged for a human (says he is under 18; paused) account=%s fan=%s",
                    account_id, fan_id)
        return FLAGGED
    if not await wcfi_rate.keys_ready(account_id):
        return None
    image = await wcfi_rate.fetch_image(client, wcfi_rate.photo_url(m.raw_json))
    if image is None:
        return None
    j = await wcfi_rate.judge(account_id, image, fan_id=fan_id, words=words)
    if j.read is None or j.bucket not in wcfi_rate.FLATTERING:
        return None
    return Rerate(int(m.message_id), j.bucket, j.read, words, prev)


async def write(facts, deadline: float) -> WriteResult:
    rr: Rerate = facts.rerate
    msgs = wcfi_rate.rating_messages(
        await _load_persona(facts.account_id), onplatform_guardrail(facts.platform_label.upper()), rr.bucket,
        rr.read.desc, rr.words, facts.lang or "en", rr.read.fields, rr.prev)

    async def try_once(writer: str, timeout: float) -> tuple[str, str | None]:
        r = await llm_client.chat(model=writer, messages=msgs, purpose=PURPOSE, account_id=facts.account_id,
                                  fan_id=facts.fan_id, temperature=_REPLY_TEMPERATURE, timeout_s=timeout,
                                  max_attempts=1)
        text = strip_quotes(strip_labels((r.content or "").strip()))
        return text, ("leak" if text and wcfi_rate.leaks(text, rr.descs()) else None)

    return await walk(facts.config, facts.config["writers"], deadline, try_once)


async def land(s, account_id: str, fan_id: int, pending: dict) -> bool:
    f = (await s.execute(select(Fan).where(
        Fan.account_id == str(account_id), Fan.fan_id == int(fan_id)))).scalar_one_or_none()
    pic = str(pending.get("pic_id") or "")
    seen = [str(x) for x in wcfi_rate.state_of(f).get("seen") or []]
    if f is None or not pic or pic in seen or not isinstance(pending.get("record"), dict):
        return False
    patches = wcfi_rate.rating_patch(f, pending["record"])
    patches[wcfi_rate.STATE_KEY]["seen"] = [*seen, pic]
    for key, patch in patches.items():
        put_fan_state(f, key, {**fan_state(f, key), **patch})
    return True


def _norm(text: str | None) -> str:
    return " ".join(html.unescape(_strip_html(text)).split()).lower()


async def _burst_landed(s, account_id: str, fan_id: int, row: AiDecision, parts: list) -> bool:
    texts = {_norm(p.get("text")) for p in parts if isinstance(p, dict)} - {""}
    if not texts or row.anchor_created_at is None:
        return False
    bodies = (await s.execute(select(Message.body).where(
        Message.account_id == str(account_id), Message.fan_id == int(fan_id), Message.direction == "out",
        Message.is_unsent.is_(False), Message.created_at >= row.anchor_created_at))).scalars()
    return texts <= {_norm(b) for b in bodies}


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
            if (isinstance(pending, dict) and "whole" not in pending
                    and await _burst_landed(s, account_id, fan_id, r, reply.get("parts") or [])
                    and await land(s, account_id, fan_id, pending)):
                n += 1
    if n:
        log.info("full_ai rerate reconciled account=%s fan=%s n=%d", account_id, fan_id, n)
    return n
