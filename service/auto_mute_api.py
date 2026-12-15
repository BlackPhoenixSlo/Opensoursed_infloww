from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select

import accounts as account_registry
from auth import agency_account_ids, clamp_account_filter, require_user
from automation_registry import kind_family
from automations import auto_mute_never_buyers as amn
from db.engine import get_session
from db.models import Account, AutoMute, AutomationRun, Fan, ScheduledJob
import events
from isotime import iso_z
import manual_ppv
import platforms

router = APIRouter()

_KIND = "auto_mute_never_buyers"
_RECENT_LIMIT = 10
_UNMUTED_STATES = ("unmuted_bought", "unmuted")
_BY_HAND_STATES = ("unmuted_by_hand", "chatter", "by_hand")
_FAILED_STATES = ("failed", "unmute_failed")
_REPORTABLE_STATES = ("muted", *_UNMUTED_STATES, *_BY_HAND_STATES, *_FAILED_STATES)


def _empty() -> dict[str, Any]:
    return {
        "enabled_on_host": manual_ppv.levels_enabled(),
        "active_creators": 0, "total_creators": 0,
        "muted": 0, "unmuted": 0, "by_hand": 0, "failed": 0,
        "last_run_at": None, "recent": [],
    }


@router.get("/admin/auto-mute/status")
async def auto_mute_status(account_id: str | None = Query(None)) -> dict[str, Any]:
    user = require_user(detail="sign in as an account owner to view auto-mute status")
    ids = clamp_account_filter(account_id)
    if ids == []:
        return _empty()
    async with get_session() as s:
        if user.is_admin:
            own = set(await agency_account_ids(s, user.id))
            if account_id and account_id not in own:
                raise HTTPException(status_code=403, detail="not your account")
            ids = sorted(own) if ids is None else [a for a in ids if a in own]
            if not ids:
                return _empty()

        def _scope(q, col):
            return q.where(col.in_(ids)) if ids is not None else q

        live = set(await amn._live_ids())
        acct_ids = [
            str(a) for a in (await s.execute(_scope(select(Account.id), Account.id))).scalars().all()
            if not account_registry.is_watcher(str(a)) and platforms.kind_refusal(str(a), _KIND) is None
        ]
        active_creators = 0
        for aid in acct_ids:
            if aid not in live:
                continue
            on, _ = await amn._settings(s, aid)
            if on:
                active_creators += 1

        counts_rows = (await s.execute(
            _scope(select(AutoMute.state, func.count()).group_by(AutoMute.state), AutoMute.account_id)
        )).all()
        counts = {str(state): int(n) for state, n in counts_rows}

        last_run = (await s.execute(
            _scope(
                select(func.max(func.coalesce(AutomationRun.completed_at, AutomationRun.started_at)))
                .where(AutomationRun.kind.in_(kind_family(_KIND))),
                AutomationRun.account_id,
            )
        )).scalar_one_or_none()
        if last_run is None:
            last_run = (await s.execute(
                _scope(
                    select(func.max(ScheduledJob.run_at))
                    .where(ScheduledJob.kind.in_(kind_family(_KIND)),
                           ScheduledJob.status.in_(("done", "failed", "running"))),
                    ScheduledJob.account_id,
                )
            )).scalar_one_or_none()

        recent_rows = (await s.execute(
            _scope(
                select(AutoMute.account_id, Account.nickname, AutoMute.fan_id,
                       Fan.custom_nickname, Fan.of_display_name, Fan.of_username,
                       AutoMute.sent, AutoMute.state, AutoMute.changed_at)
                .outerjoin(Account, Account.id == AutoMute.account_id)
                .outerjoin(Fan, (Fan.account_id == AutoMute.account_id) & (Fan.fan_id == AutoMute.fan_id))
                .where(AutoMute.state.in_(_REPORTABLE_STATES))
                .order_by(AutoMute.changed_at.desc(), AutoMute.account_id.desc(), AutoMute.fan_id.desc())
                .limit(_RECENT_LIMIT),
                AutoMute.account_id,
            )
        )).all()

    return {
        "enabled_on_host": manual_ppv.levels_enabled(),
        "active_creators": active_creators,
        "total_creators": len(acct_ids),
        "muted": counts.get("muted", 0),
        "unmuted": sum(counts.get(k, 0) for k in _UNMUTED_STATES),
        "by_hand": sum(counts.get(k, 0) for k in _BY_HAND_STATES),
        "failed": sum(counts.get(k, 0) for k in _FAILED_STATES),
        "last_run_at": iso_z(last_run),
        "recent": [
            {
                "account_id": str(r[0]),
                "account_name": r[1] or str(r[0]),
                "fan_id": events.js_safe_id(int(r[2])),
                "fan_name": r[3] or r[4] or (f"@{r[5]}" if r[5] else str(r[2])),
                "sent": int(r[6]),
                "state": str(r[7]),
                "changed_at": iso_z(r[8]),
            }
            for r in recent_rows
        ],
    }
