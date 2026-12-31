from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass

from fastapi import HTTPException

from auth import assert_account_owned, get_request_user
import permission_cache
import read_cache
from db.engine import get_session

log = logging.getLogger(__name__)

_HOLDER_TABLES = ("user_accounts", "chatter_account_access")


@dataclass(frozen=True)
class AgencyContext:
    agency_user_id: str
    employee_id: int | None
    is_owner: bool
    is_master: bool


# Owner session wins over a chatter cookie; a named Creator never moves it into another Agency (Master included).
async def agency_context(*, account_id: str | None = None, db_session=None) -> AgencyContext:
    user = get_request_user()
    from chatters import get_request_chatter as _grc
    chatter = _grc() if user is None else None
    if user is None and chatter is None:
        raise HTTPException(status_code=401, detail="sign in required")
    assert_account_owned(account_id)
    if user is not None:
        return AgencyContext(
            agency_user_id=user.id,
            employee_id=None,
            is_owner=True,
            is_master=bool(user.is_admin),
        )
    if not chatter.owner_user_ids:
        raise HTTPException(status_code=403, detail="chatter is not linked to an agency")
    if account_id and db_session is None:
        if (hit := cached_agency_contexts(account_id)):
            return hit[0]
        gen = permission_cache.generation()
        agency_user_id, employee_id = await _chatter_agency_and_mirror(
            chatter.id, chatter.owner_user_ids, account_id,
        )
        ctx = await _chatter_context(chatter, agency_user_id, employee_id, db_session=None)
        permission_cache.store(_contexts_key(chatter, account_id), (ctx,), gen)
        return ctx
    employee_id = None
    if account_id:
        agency_user_id = await _chatter_agency_for_creator(
            chatter.id, chatter.owner_user_ids, account_id, db_session=db_session,
        )
    elif len(chatter.owner_user_ids) == 1:
        (agency_user_id,) = chatter.owner_user_ids
    else:
        raise HTTPException(status_code=400, detail="name a creator to choose the agency")
    return await _chatter_context(chatter, agency_user_id, employee_id, db_session=db_session)


async def _chatter_context(
    chatter, agency_user_id: str, employee_id: int | None = None, *, db_session=None,
) -> AgencyContext:
    # Lazy: employees re-exports this module; tests patch it there.
    import employees
    if employee_id is None and db_session is not None:
        employee_id = await employees.existing_employee_id(db_session, chatter.id, [agency_user_id], None)
    if employee_id is None:
        employee_id = await employees.get_or_create_mirror_employee(
            chatter.id, agency_user_id,
            display_name=chatter.display_name or chatter.username,
            color=chatter.color,
        )
    if employee_id is None:
        raise HTTPException(status_code=503, detail="mirror employee unavailable")
    return AgencyContext(
        agency_user_id=agency_user_id,
        employee_id=employee_id,
        is_owner=False,
        is_master=False,
    )


# Chatter refused 403 before agency_context so no Mirror Employee is created by an endpoint it may not use.
async def owner_context(account_id: str | None, detail: str) -> AgencyContext:
    if get_request_user() is None:
        from chatters import get_request_chatter as _grc
        if _grc() is not None:
            raise HTTPException(status_code=403, detail=detail)
    return await agency_context(account_id=account_id)


def _chatter_session():
    if get_request_user() is not None:
        return None
    from chatters import get_request_chatter as _grc
    chatter = _grc()
    return chatter if chatter is not None and chatter.owner_user_ids else None


def _contexts_key(chatter, account_id: str | None) -> tuple:
    return ("contexts", chatter.id, frozenset(chatter.owner_user_ids),
            frozenset(chatter.mirror_ids.items()), account_id or None)


def cached_agency_contexts(account_id: str | None = None) -> list[AgencyContext] | None:
    if (chatter := _chatter_session()) is None:
        return None
    if (hit := permission_cache.get(_contexts_key(chatter, account_id))) is None:
        return None
    assert_account_owned(account_id)
    return list(hit)


async def agency_contexts(*, account_id: str | None = None, db_session=None) -> list[AgencyContext]:
    if (hit := cached_agency_contexts(account_id)) is not None:
        return hit
    gen = permission_cache.generation()
    out = await _agency_contexts(account_id=account_id, db_session=db_session)
    if (chatter := _chatter_session()) is not None:
        permission_cache.store(_contexts_key(chatter, account_id), tuple(out), gen)
    return out


async def _agency_contexts(*, account_id: str | None, db_session) -> list[AgencyContext]:
    if not account_id and get_request_user() is None:
        from chatters import get_request_chatter as _grc
        chatter = _grc()
        if chatter is not None and len(chatter.owner_user_ids) > 1:
            return [await _chatter_context(chatter, agency_user_id, db_session=db_session)
                    for agency_user_id in sorted(chatter.owner_user_ids)]
    return [await agency_context(account_id=account_id, db_session=db_session)]


async def read_agency_user_id(account_id: str, *, db_session) -> str | None:
    user = get_request_user()
    if user is not None:
        return user.id
    from chatters import get_request_chatter
    chatter = get_request_chatter()
    if chatter is None:
        return None
    if (hit := cached_agency_contexts(account_id)):
        return hit[0].agency_user_id
    return await _cached_allowed_holder(db_session, chatter.id, chatter.owner_user_ids, account_id)


async def _chatter_agency_for_creator(
    chatter_id: str,
    owner_user_ids: set[str] | frozenset[str],
    account_id: str,
    db_session=None,
) -> str:
    if db_session is not None:
        return await _cached_allowed_holder(db_session, chatter_id, owner_user_ids, account_id)
    async with get_session() as s:
        agency_user_id = await _cached_allowed_holder(s, chatter_id, owner_user_ids, account_id)
    return agency_user_id


async def _chatter_agency_and_mirror(chatter_id, owner_user_ids, account_id):
    import employees
    agency_user_id = None
    try:
        async with get_session() as s:
            agency_user_id = await _cached_allowed_holder(s, chatter_id, owner_user_ids, account_id)
            employee_id = await employees.existing_employee_id(s, chatter_id, [agency_user_id], None)
    except Exception as exc:
        if agency_user_id is None:
            raise
        raise HTTPException(status_code=503, detail="mirror employee unavailable") from exc
    return agency_user_id, employee_id


async def _cached_allowed_holder(s, chatter_id, owner_user_ids, account_id) -> str:
    if read_cache.session_dirty(s, _HOLDER_TABLES):
        return await _allowed_holder(s, chatter_id, owner_user_ids, account_id)
    key = ("allowed_holder", chatter_id, frozenset(owner_user_ids), account_id)
    if (cached := permission_cache.get(key)) is not None:
        return cached
    gen = permission_cache.generation()
    holder = await _allowed_holder(s, chatter_id, owner_user_ids, account_id)
    permission_cache.store(key, holder, gen)
    return holder


async def warm_allowed_holders(account_ids: Iterable[str]) -> None:
    if (chatter := _chatter_session()) is None:
        return
    owners = frozenset(chatter.owner_user_ids)
    missing = [aid for aid in dict.fromkeys(account_ids)
               if permission_cache.get(("allowed_holder", chatter.id, owners, aid)) is None]
    if not missing:
        return
    gen = permission_cache.generation()
    try:
        async with get_session() as s:
            holders = await _allowed_holders(s, chatter.id, owners, missing)
    except Exception as exc:  # noqa: BLE001
        log.warning("batched holder read failed, each Creator reads its own: %s", type(exc).__name__)
        return
    for aid, holder in holders.items():
        permission_cache.store(("allowed_holder", chatter.id, owners, aid), holder, gen)


async def _allowed_holder(s, chatter_id, owner_user_ids, account_id) -> str:
    holder = next(iter((await _allowed_holders(s, chatter_id, owner_user_ids, [account_id])).values()), None)
    if holder is None:
        # No allowed holder despite assert_account_owned (links changed mid-request): 403, not a 5xx.
        raise HTTPException(status_code=403, detail="not your account")
    return holder


async def _allowed_holders(s, chatter_id, owner_user_ids, account_ids: list[str]) -> dict[str, str]:
    from sqlalchemy import exists, func, or_, select
    from db.models import ChatterAccountAccess, UserAccount
    has_restrictions = exists(
        select(1).where(
            ChatterAccountAccess.chatter_id == chatter_id,
            ChatterAccountAccess.user_id == UserAccount.user_id,
        )
    )
    allows_account = exists(
        select(1).where(
            ChatterAccountAccess.chatter_id == chatter_id,
            ChatterAccountAccess.user_id == UserAccount.user_id,
            ChatterAccountAccess.account_id == UserAccount.account_id,
        )
    )
    return dict((await s.execute(
        select(UserAccount.account_id, func.min(UserAccount.user_id))
        .where(
            UserAccount.account_id.in_(account_ids),
            UserAccount.user_id.in_(list(owner_user_ids)),
            or_(~has_restrictions, allows_account),
        )
        .group_by(UserAccount.account_id)
    )).all())
