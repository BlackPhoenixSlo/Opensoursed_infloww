from __future__ import annotations

from sqlalchemy import func, select

from db.models import UserAccount


def account_ids_json(user_id):
    return select(func.json_group_array(UserAccount.account_id)).where(UserAccount.user_id == user_id).scalar_subquery()


async def agency_account_ids(s, user_id: str) -> set[str]:
    return set((await s.execute(
        select(UserAccount.account_id).where(UserAccount.user_id == user_id)
    )).scalars().all())
