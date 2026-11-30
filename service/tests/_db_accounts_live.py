from __future__ import annotations


async def live_account_ids() -> list[str]:
    import account_health
    from sqlalchemy import select
    from db.engine import get_session
    from db.models import Account

    async with get_session() as s:
        ids = [r[0] for r in (await s.execute(select(Account.id).order_by(Account.id))).all()]
    hidden = await account_health.deactivated_ids() | set(await account_health.dead_session_map())
    return [a for a in ids if a not in hidden]


def install() -> None:
    import transaction_ingest
    transaction_ingest.live_account_ids = live_account_ids
