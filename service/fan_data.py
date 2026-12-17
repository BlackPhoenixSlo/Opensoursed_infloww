from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import String, cast, func, or_, select, text

from attribution_backfill import TRACKED_STATUSES
from automations._common import build_facts_note
from db.engine import get_session
from db.models import Fan, FanProfile, Transaction

# Each load runs on its OWN session: never share an AsyncSession across branches.
_DEFAULT_LIMIT = 5000

_HEADER = [
    "fan_name", "fan_id", "chat_id", "nickname", "short_bio", "bullet_points",
    "Q1", "Q2", "Q3", "Tease1", "Tease2", "Tease3",
    "total_spend", "message_count", "last_updated", "note_on_of",
]


@dataclass
class _Row:
    fan_id: int
    fan_name: str
    nickname: str
    short_bio: str
    bullet_points: str
    q1: str
    q2: str
    q3: str
    tease1: str
    tease2: str
    tease3: str
    total_spend_cents: int | None
    message_count: int
    last_updated: str
    note_on_of: str


def _s(v: object) -> str:
    return "" if v is None else str(v)


async def _load_profiles(account_id: str, limit: int, offset: int = 0, q: str = "") -> tuple[list[FanProfile], dict[int, Fan]]:
    needle = q.strip()
    async with get_session() as s:
        if not needle:
            pos_stmt = (
                select(FanProfile, Fan)
                .select_from(Fan)
                .join(FanProfile, (FanProfile.account_id == Fan.account_id) & (FanProfile.fan_id == Fan.fan_id))
                .where(Fan.account_id == account_id, text("fans.lifetime_spend_cents > 0"))
                .order_by(Fan.lifetime_spend_cents.desc(), Fan.fan_id.asc())
                .offset(offset)
                .limit(limit)
            )
            pairs = list((await s.execute(pos_stmt)).all())
            if len(pairs) < limit:
                if offset == 0 or pairs:
                    rem_offset = 0
                else:
                    total_pos = int((await s.execute(
                        select(func.count())
                        .select_from(Fan)
                        .join(FanProfile, (FanProfile.account_id == Fan.account_id) & (FanProfile.fan_id == Fan.fan_id))
                        .where(Fan.account_id == account_id, text("fans.lifetime_spend_cents > 0"))
                    )).scalar() or 0)
                    rem_offset = max(0, offset - total_pos)
                rem_limit = limit - len(pairs)
                zero_stmt = (
                    select(FanProfile, Fan)
                    .outerjoin(Fan, (Fan.account_id == FanProfile.account_id) & (Fan.fan_id == FanProfile.fan_id))
                    .where(
                        FanProfile.account_id == account_id,
                        or_(Fan.fan_id.is_(None), Fan.lifetime_spend_cents.is_(None), Fan.lifetime_spend_cents <= 0),
                    )
                    .order_by(func.coalesce(Fan.lifetime_spend_cents, 0).desc(), FanProfile.fan_id.asc())
                    .offset(rem_offset)
                    .limit(rem_limit)
                )
                pairs.extend((await s.execute(zero_stmt)).all())
        else:
            pat = f"%{needle}%"
            stmt = (
                select(FanProfile, Fan)
                .outerjoin(Fan, (Fan.account_id == FanProfile.account_id) & (Fan.fan_id == FanProfile.fan_id))
                .where(FanProfile.account_id == account_id)
                .where(or_(
                    Fan.of_display_name.ilike(pat), Fan.of_username.ilike(pat), FanProfile.original_name.ilike(pat),
                    FanProfile.nickname.ilike(pat), Fan.generated_nickname.ilike(pat), Fan.custom_nickname.ilike(pat),
                    FanProfile.short_bio.ilike(pat), FanProfile.q1.ilike(pat), FanProfile.q2.ilike(pat),
                    FanProfile.q3.ilike(pat), cast(FanProfile.fan_id, String).ilike(pat),
                ))
                .order_by(func.coalesce(Fan.lifetime_spend_cents, 0).desc(), FanProfile.fan_id.asc())
                .offset(offset)
                .limit(limit)
            )
            pairs = (await s.execute(stmt)).all()
    return [p for p, _ in pairs], {int(f.fan_id): f for _, f in pairs if f is not None}


# Cleared AND pending count (pending ~7 days, as on every earnings read); chargebacks/refunds out; fan_id NULL rows (sub rebills) dropped.
async def _load_spend(account_id: str, fan_ids: list[int] | None = None) -> dict[int, int | None]:
    if fan_ids == []:
        return {}
    chunks = [None] if fan_ids is None else [fan_ids[i:i + 900] for i in range(0, len(fan_ids), 900)]
    out: dict[int, int | None] = {}
    async with get_session() as s:
        for chunk in chunks:
            q = (select(Transaction.fan_id, func.sum(Transaction.amount_cents), func.count(Transaction.currency.distinct()))
                 .where(Transaction.account_id == account_id, Transaction.status.in_(TRACKED_STATUSES), Transaction.fan_id.is_not(None))
                 .group_by(Transaction.fan_id))
            if chunk is not None:
                q = q.where(Transaction.fan_id.in_(chunk))
            out.update({int(fid): int(total or 0) if n == 1 else None for fid, total, n in (await s.execute(q)).all()})
    return out


def _build_rows(
    profiles: list[FanProfile],
    fans: dict[int, Fan],
    spend: dict[int, int | None],
) -> list[_Row]:
    out: list[_Row] = []
    for p in profiles:
        fid = int(p.fan_id)
        fan = fans.get(fid)
        fan_name = ""
        if fan is not None:
            fan_name = _s(fan.of_display_name) or _s(fan.of_username)
        fan_name = fan_name or _s(p.original_name) or str(fid)
        nickname = _s(p.nickname)
        if not nickname and fan is not None:
            nickname = _s(fan.generated_nickname) or _s(fan.custom_nickname)
        last_updated = ""
        if p.last_generated_at is not None:
            last_updated = p.last_generated_at.isoformat()
        elif fan is not None and fan.updated_at is not None:
            last_updated = fan.updated_at.isoformat()
        facts = {} if fan is None else {
            "hobbies": _s(fan.hobbies),
            "job": _s(fan.occupation),
            "relationship": _s(fan.relationship_status),
            "fetishes": _s(fan.fetishes),
            "recent_events": _s(fan.recent_events),
        }
        bullets = build_facts_note(facts, max_len=2000, short_bio=_s(p.short_bio))
        # "added" iff the note is on OF: fans.notes is mirrored only when the notice push succeeds; non-subscribers (404) stay "not added".
        note_on_of = "added" if (fan is not None and _s(fan.notes).strip()) else "not added"
        out.append(_Row(
            fan_id=fid,
            fan_name=fan_name,
            nickname=nickname,
            short_bio=_s(p.short_bio),
            bullet_points=bullets,
            q1=_s(p.q1), q2=_s(p.q2), q3=_s(p.q3),
            tease1=_s(p.tease1), tease2=_s(p.tease2), tease3=_s(p.tease3),
            total_spend_cents=spend.get(fid, 0),
            message_count=int(p.message_count_at_gen or 0),
            last_updated=last_updated,
            note_on_of=note_on_of,
        ))
    return out


async def build_fan_data(account_id: str, limit: int = _DEFAULT_LIMIT, offset: int = 0, q: str = "") -> list[dict]:
    profiles, fans = await _load_profiles(account_id, limit, offset, q)
    spend = await _load_spend(account_id, [int(p.fan_id) for p in profiles])
    out: list[dict] = []
    for r in _build_rows(profiles, fans, spend):
        fan = fans.get(int(r.fan_id))
        out.append({
            "account_id": account_id,
            "fan_name": r.fan_name, "fan_id": r.fan_id, "chat_id": r.fan_id,
            "nickname": r.nickname, "short_bio": r.short_bio,
            "bullet_points": r.bullet_points,
            "q1": r.q1, "q2": r.q2, "q3": r.q3,
            "tease1": r.tease1, "tease2": r.tease2, "tease3": r.tease3,
            "total_spend": None if r.total_spend_cents is None else round(r.total_spend_cents / 100.0, 2),
            "message_count": r.message_count,
            "last_updated": r.last_updated, "note_on_of": r.note_on_of,
            "language": (fan.language if fan is not None else None),
            "_rank": int((fan.lifetime_spend_cents if fan is not None else 0) or 0),
        })
    return out
