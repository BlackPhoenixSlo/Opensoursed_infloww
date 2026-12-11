from __future__ import annotations

from db.engine import get_session
from db.models import Message, Transaction
from sqlalchemy import and_, or_, select


# Phone keyboards emit curly/variant apostrophes; patterns spell a straight one, so unfolded text hid "can’t afford" from the broke-fan brake.
_SMART_PUNCT = str.maketrans({
    "’": "'", "‘": "'", "‛": "'", "′": "'", "`": "'",
    "ʼ": "'", "＇": "'", "՚": "'", "ꞌ": "'", "᾿": "'",
    "“": '"', "”": '"',
    "–": "-", "—": "-",
})


def norm_text(text: str | None) -> str:
    return (text or "").translate(_SMART_PUNCT)


# A subscription is not a purchase: never read lifetime_spend_cents (it counts subs/rebills); messages + ledger kinds only.
async def content_payer_fans(account_id: str, fan_ids) -> set[int]:
    ids = [int(x) for x in fan_ids]
    if not ids:
        return set()
    async with get_session() as s:
        rows = (await s.execute(
            select(Message.fan_id).where(
                Message.account_id == str(account_id),
                Message.fan_id.in_(ids),
                Message.is_unsent.is_(False),
                or_(
                    # No price filter on tips: OF puts a tip's dollars in tipAmount, so price_cents is 0 on every tip row.
                    and_(Message.is_tip.is_(True), Message.direction == "in"),
                    # is_paid means bought; never key a purchase off purchased_at, few rows carry it.
                    and_(Message.direction == "out", Message.is_paid.is_(True),
                         Message.price_cents > 0),
                ),
            )
        )).all()
        ledger = (await s.execute(
            select(Transaction.fan_id).where(
                Transaction.account_id == str(account_id),
                Transaction.fan_id.in_(ids),
                Transaction.kind.in_(("ppv_message", "ppv_post", "tip")),
                # 'pending' means payout not cleared, not unpaid: exclude only statuses where money went back.
                Transaction.status.notin_(("chargedback", "refunded", "refund_pending")),
            )
        )).all()
    return {int(r[0]) for r in rows} | {int(r[0]) for r in ledger}
