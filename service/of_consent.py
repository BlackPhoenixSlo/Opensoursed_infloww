from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

from db.engine import read_only_sync_engine

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from db.models import OfConsentAccept

log = logging.getLogger("of-relay.of_consent")

# OF answers a media send without consent 400 "Consent not accepted" for some Creators; on unless the owner turned it off.
FIELD = "isConsentAccepted"


def auto_accept(account_id: str | None) -> bool:
    if not account_id:
        return False
    try:
        from sqlalchemy import text

        with read_only_sync_engine().connect() as conn:
            value = conn.execute(text(
                "SELECT enabled FROM of_consent_accepts WHERE account_id = :a "
                "ORDER BY id DESC LIMIT 1"), {"a": str(account_id)}).scalar()
        return enabled(value)
    except Exception:
        log.exception("of_consent: read failed (account=%s): sending without consent", account_id)
        return False


def _has_media(body: dict) -> bool:
    return bool(body.get("mediaFiles"))


def tag_refusal(detail: object, payload: dict) -> None:
    from consent_notices import MARK, is_refusal

    if isinstance(detail, dict) and is_refusal(detail.get("upstream_status"), detail.get("upstream_body")):
        detail.update(error="consent_required", message=MARK,
                      consent_retryable=_has_media(payload) and FIELD not in payload)


def apply(body: dict, account_id: str | None, *, force: bool = False) -> None:
    if _has_media(body) and (force or auto_accept(account_id)):
        body[FIELD] = True


def enabled(value: bool | int | None) -> bool:
    return value is None or bool(value)


async def current(s: AsyncSession, account_id: str) -> OfConsentAccept | None:
    from sqlalchemy import select

    from db.models import OfConsentAccept
    return (await s.execute(
        select(OfConsentAccept).where(OfConsentAccept.account_id == str(account_id))
        .order_by(OfConsentAccept.id.desc()).limit(1))).scalar_one_or_none()


async def record(s: AsyncSession, account_id: str, enabled: bool, *, user_id: str | None,
                 username: str | None, employee_id: int | None, at: datetime) -> OfConsentAccept:
    from db.models import OfConsentAccept
    row = OfConsentAccept(account_id=str(account_id), enabled=bool(enabled), user_id=user_id,
                          username=username, employee_id=employee_id, at=at)
    s.add(row)
    await s.flush()
    log.info("of_consent account=%s enabled=%s user=%s employee=%s", account_id, enabled,
             user_id, employee_id)
    return row
