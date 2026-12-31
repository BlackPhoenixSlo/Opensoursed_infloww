from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from collections.abc import Iterable
from typing import Any, Literal, NamedTuple

from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Select, delete, desc, func, or_, select, text, union
from sqlalchemy.orm import aliased

import commit_cache
import events
import login_sessions
from account_security import clear_two_factor_values, link_login, revoke_if_unlinked, revoke_sessions
from db.engine import get_session
from db.models import (
    Action, Chatter, ChatterAccountAccess, ChatterUser, Employee, EmployeeAccountAccess, EmployeeGroup, User,
    UserAccount,
)
from auth import get_request_user
from agency_copy import FLOOR_MSG, is_floor_error
import audit_labels
from cell_mode import role
from agency_scope import agency_account_ids
from agency_context import (  # noqa: F401
    AgencyContext, _chatter_agency_for_creator, agency_context, agency_contexts, cached_agency_contexts, owner_context,
)
from audit_log import (  # noqa: F401
    _AUDIT_SKIP_PREFIXES, BACKGROUND_WRITES, _safe_snapshot, audit_action, audit_middleware,
)
from isotime import iso_z
from settings_schema import BUILT_IN_ROLE_IDS

log = logging.getLogger("of-relay.employees")

router = APIRouter()

def _floor_refusal() -> HTTPException:
    return HTTPException(status_code=503, detail={
        "error": FLOOR_MSG,
        "message": "control was restored: no Employee is created until every Cell reports its highest Employee id",
    })


async def _refuse_while_floor_pending() -> None:
    if role() != "control":
        return
    async with get_session() as s:
        if (await s.execute(text("SELECT pending FROM employee_floor"))).scalar() == 1:
            raise _floor_refusal()

# Counts ACTIVE rows only: soft-deleted employees stay for audit history; 0/unset disables the cap.
def _max_employees() -> int:
    import runtime_switches
    return int(runtime_switches.value("MAX_EMPLOYEES_PER_USER"))


def _employee_limit(active_count: int, message: str) -> HTTPException:
    return HTTPException(status_code=409, detail={
        "code": "employee_limit",
        "message": message,
        "limit": _max_employees(),
        "active": active_count,
    })

_DEFAULT_COLORS = [
    "#8b5cf6",
    "#22d3ee",
    "#f59e0b",
    "#ef4444",
    "#10b981",
    "#ec4899",
    "#84cc16",
    "#06b6d4",
]



async def _load_owned_employee(s, employee_id: int) -> Employee:
    e = await s.get(Employee, employee_id)
    if e is None or e.deleted_at is not None:
        raise HTTPException(status_code=404, detail=f"no employee with id {employee_id}")
    user = get_request_user()
    if user is not None and e.user_id != user.id:
        raise HTTPException(status_code=404, detail=f"no employee with id {employee_id}")
    return e



class _EmployeeCreateBody(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=64)
    color: str | None = Field(None, description="Hex color; defaults to a cycled palette entry")
    is_active: bool = True


class _EmployeeUpdateBody(BaseModel):
    display_name: str | None = Field(None, min_length=1, max_length=64)
    color: str | None = None
    is_active: bool | None = None


@router.get("/admin/employees")
async def list_employees(include_disabled: bool = Query(True)) -> dict[str, Any]:
    """Every employee row owned by the signed-in friend. The browser picker
    reads this on first load.

    Default returns all rows so the Settings → Employees table can show
    both active and disabled (with a strikethrough). Pass
    `?include_disabled=false` for the inline picker dropdown.

    `chatter_id` is exposed so the owner's "Who's chatting?" picker can
    hide auto-created per-(chatter, owner) mirror rows (the picker is
    "which member of my team is at the keyboard," not "impersonate a
    chatter"). Callers like the orphan-tip assign dropdown still want
    them visible so they can attribute revenue to a chatter.

    An unauthenticated request is refused 401 by
    `server._account_isolation_middleware` before it gets here; only with
    ALLOW_ANONYMOUS_ADMIN=1 does it reach this handler, and then it sees every
    owner's roster but never the system Automation sentinel.

    `account_ids` is each Employee's Creator access: None for all Creators
    (the wildcard row), else the granted Creator ids (docs/spec/phase-05,
    Interfaces), and `group_id` its Employee group (null for none; item 4,
    set by Batch edit group). A chatter-only session is refused 403 by the chatter admin
    gate (`chatters._CHATTER_BLOCKED_ADMIN_PREFIXES`): Manage employees is
    owner-only at the Relay, not only in the menu (phase-05 story 13).

    ASSUMPTION: the refusal covers every chatter, also on
    `?include_disabled=false` (the Messages filter's Employee dropdown, which
    for a chatter then lists no Employees), because the list served a chatter
    every Agency's roster. Rung 2: ticket 30's "a chatter gets 403". Overturned
    if chatters need a roster, which would then be scoped to their Agencies.

    ASSUMPTION: the gate sits in chatters.py and permissions.py, outside the
    spec's Owns list, because a handler-only check left the middleware's
    carve-out admitting the chatter it then refused. Rung 3 (house precedent:
    every other owner-only /admin surface is a blocked prefix). Overturned if
    Owns is binding, in which case the handler calls `chatters.assert_owner()`.
    """
    user = get_request_user()
    if user is not None:
        await _ensure_login_mirrors(user.id)
        await get_owner_employee_id(user)
        from settings_api import ensure_role_presets
        await ensure_role_presets(user.id)
    async with get_session() as s:
        stmt = select(Employee).where(Employee.deleted_at.is_(None)).order_by(Employee.created_at)
        if not include_disabled:
            stmt = stmt.where(Employee.is_active == True)  # noqa: E712
        if user is not None and not user.is_admin:
            stmt = stmt.where(Employee.user_id == user.id)
        else:
            # Master/unauthed (ALLOW_ANONYMOUS_ADMIN=1): every owner's roster minus the system Automation sentinel (user_id IS NULL).
            stmt = stmt.where(Employee.user_id.isnot(None))
        rows = (await s.execute(stmt)).scalars().all()
        roster = await _employee_access(s, rows)
        out = []
        for e in rows:
            kind = "login" if is_login(e) else "owner" if e.chatter_id else "name"
            active, creators, facts = roster[e.id]
            if not include_disabled and not active:
                continue
            row = {
                "id": e.id,
                "display_name": e.display_name,
                "color": e.color,
                "is_active": active,
                "chatter_id": e.chatter_id if kind == "login" else None,
                "kind": kind,
                "user_id": e.user_id,
                "created_at": e.created_at.isoformat() if e.created_at else None,
                "account_ids": creators,
                "group_id": e.group_id,
            }
            if kind == "login":
                row["username"] = facts.username
                row["last_login_at"] = iso_z(facts.last_seen)
                row["two_factor"] = facts.two_factor
            out.append(row)
        return {"employees": out}


async def _ensure_login_mirrors(owner_user_id: str) -> None:
    async with get_session() as s:
        missing = (await s.execute(
            select(Chatter.id, Chatter.username, Chatter.display_name, Chatter.color)
            .join(ChatterUser, ChatterUser.chatter_id == Chatter.id)
            .where(ChatterUser.user_id == owner_user_id)
            .where(~select(Employee.id).where(
                Employee.chatter_id == Chatter.id, Employee.user_id == owner_user_id,
            ).exists())
        )).all()
    for cid, username, display_name, color in missing:
        await get_or_create_mirror_employee(
            cid, owner_user_id, display_name=display_name or username, color=color,
        )


class LoginFacts(NamedTuple):
    username: str | None = None
    linked: bool = False
    allowed: tuple[str, ...] = ()
    last_seen: datetime | None = None
    two_factor: bool = False


async def _login_facts(s, mirrors: list) -> dict[tuple[str, str], LoginFacts]:
    if not mirrors:
        return {}
    chatter_ids = list({e.chatter_id for e in mirrors})
    by_login = {cid: (username, last_seen, bool(secret)) for cid, username, last_seen, secret in (await s.execute(
        select(Chatter.id, Chatter.username, Chatter.last_seen_at, Chatter.totp_secret)
        .where(Chatter.id.in_(chatter_ids))
    )).all()}
    links = set((await s.execute(
        select(ChatterUser.chatter_id, ChatterUser.user_id).where(ChatterUser.chatter_id.in_(chatter_ids))
    )).all())
    allowed: dict[tuple[str, str], list[str]] = {}
    for cid, uid, aid in (await s.execute(
        select(ChatterAccountAccess.chatter_id, ChatterAccountAccess.user_id, ChatterAccountAccess.account_id)
        .where(ChatterAccountAccess.chatter_id.in_(chatter_ids))
        .order_by(ChatterAccountAccess.account_id)
    )).all():
        allowed.setdefault((cid, uid), []).append(aid)
    out: dict[tuple[str, str], LoginFacts] = {}
    for e in mirrors:
        key = (e.chatter_id, e.user_id)
        username, last_seen, two_factor = by_login.get(e.chatter_id, (None, None, False))
        out[key] = LoginFacts(username, key in links, tuple(allowed.get(key, ())), last_seen, two_factor)
    return out


def _creator_access(ids: list[str | None]) -> list[str] | None:
    return None if None in ids else [i for i in ids if i is not None]


async def _employee_access(s, rows: list[Employee]) -> dict[int, tuple[bool, list[str] | None, LoginFacts]]:
    access: dict[int, list[str | None]] = {}
    if rows:
        for eid, aid in (await s.execute(
            select(EmployeeAccountAccess.employee_id, EmployeeAccountAccess.account_id)
            .where(EmployeeAccountAccess.employee_id.in_([e.id for e in rows]))
            .order_by(EmployeeAccountAccess.account_id)
        )).all():
            access.setdefault(eid, []).append(aid)
    logins = await _login_facts(s, [e for e in rows if is_login(e)])
    out = {}
    for e in rows:
        login = is_login(e)
        facts = logins.get((e.chatter_id, e.user_id), LoginFacts())
        creators = (list(facts.allowed) or None) if login else _creator_access(access.get(e.id, []))
        out[e.id] = (bool(e.is_active and (not login or facts.linked)), creators, facts)
    return out


async def agency_employee_ids(agency_ids: list[str]) -> set[int]:
    async with get_session() as s:
        return set((await s.scalars(select(Employee.id).where(Employee.user_id.in_(agency_ids)))).all())


async def teammate_ids(agency_user_id: str, employee_id: int) -> set[int]:
    async with get_session() as s:
        rows = (await s.execute(select(Employee).where(Employee.user_id == agency_user_id))).scalars().all()
        owned = await agency_account_ids(s, agency_user_id)
        roster = await _employee_access(s, rows)

    by_id = {}
    for e in rows:
        active, ids, _ = roster[e.id]
        if active:
            by_id[e.id] = owned if ids is None or (e.chatter_id and not is_login(e)) else owned & set(ids)
    mine = by_id.get(employee_id, set())
    return {employee_id} | {eid for eid, c in by_id.items() if c & mine}


def _brief(e: Employee) -> dict[str, Any]:
    return {
        "id": e.id,
        "display_name": e.display_name,
        "color": e.color,
        "is_active": e.is_active,
    }


async def _active_count(s, user_id: str) -> int:
    return (await s.execute(
        select(func.count(Employee.id)).where(
            Employee.user_id == user_id,
            Employee.is_active == True,  # noqa: E712
        )
    )).scalar_one()


@router.post("/admin/employees")
async def create_employee(body: _EmployeeCreateBody = Body(...)) -> dict[str, Any]:
    """Create one, owned by the signed-in friend. No de-dupe on
    display_name — Tim and Tim coexist if you want them to. The picker
    disambiguates by id."""
    user = get_request_user()
    async with get_session() as s:
        # Unauthed callers (legacy curl, Automation tooling) are exempt from the quota.
        cap = _max_employees()
        if user is not None and cap > 0:
            active_count = await _active_count(s, user.id)
            if active_count >= cap:
                raise _employee_limit(active_count, (
                    f"employee cap reached ({active_count}/{cap}). "
                    f"Disable an existing chatter or ask the founder to raise "
                    f"the employee seats in Settings → System."
                ))
        if not body.color:
            base_q = select(Employee)
            if user is not None:
                base_q = base_q.where(Employee.user_id == user.id)
            count = (await s.execute(base_q)).scalars().all()
            body_color = _DEFAULT_COLORS[len(count) % len(_DEFAULT_COLORS)]
        else:
            body_color = _normalize_color(body.color)

        e = Employee(
            display_name=body.display_name.strip(),
            color=body_color,
            is_active=body.is_active,
            user_id=user.id if user is not None else None,
        )
        s.add(e)
        from sqlalchemy.exc import IntegrityError
        try:
            await s.flush()
        except IntegrityError as exc:
            if is_floor_error(exc):
                raise _floor_refusal() from None
            raise
        return _brief(e)


@router.patch("/admin/employees/{employee_id}")
async def update_employee(
    employee_id: int, body: _EmployeeUpdateBody = Body(...)
) -> dict[str, Any]:
    """Rename, recolor, or toggle active. Empty body = no-op."""
    async with get_session() as s:
        e = await _load_owned_employee(s, employee_id)
        # Re-enabling counts as creating: same quota, so toggling is_active can't dodge it.
        cap = _max_employees()
        if (
            body.is_active is True
            and e.is_active is False
            and e.user_id
            and cap > 0
        ):
            active_count = await _active_count(s, e.user_id)
            if active_count >= cap:
                raise _employee_limit(active_count, (
                    f"cannot re-enable: employee cap reached "
                    f"({active_count}/{cap})."
                ))
        if body.display_name is not None:
            e.display_name = body.display_name.strip()
        if body.color is not None:
            e.color = _normalize_color(body.color)
        if body.is_active is not None:
            e.is_active = body.is_active
            if not body.is_active:
                _refuse_owner_row(e, "deactivated")
                await _unlink_login(s, e)
            if body.is_active and is_login(e) and e.user_id:
                await _relink_login(s, e)
        return _brief(e)


@router.get("/admin/employees/{employee_id}/access")
async def list_employee_access(employee_id: int) -> dict[str, Any]:
    """Which accounts this employee can touch. `account_ids` may contain
    `None` — that's the wildcard "every account" row from §1 of 04. The UI
    surfaces it as an "all accounts" toggle and treats it as exclusive of
    any explicit ids."""
    async with get_session() as s:
        await _load_owned_employee(s, employee_id)
        rows = (await s.execute(
            select(EmployeeAccountAccess.account_id)
            .where(EmployeeAccountAccess.employee_id == employee_id)
        )).all()
        ids = [r[0] for r in rows]
        return {
            "employee_id": employee_id,
            "account_ids": ids,
            "wildcard": None in ids,
        }


class _EmployeeAccessBody(BaseModel):
    account_ids: list[str | None] = Field(
        default_factory=list,
        description="Account ids to grant. Include `null` for the wildcard.",
    )
    wildcard: bool | None = Field(
        None,
        description="If true, replaces the list with a single NULL (all-accounts) row.",
    )


@router.put("/admin/employees/{employee_id}/access")
async def set_employee_access(
    employee_id: int, body: _EmployeeAccessBody = Body(...)
) -> dict[str, Any]:
    """Replace the full access set in one shot. Idempotent. We delete +
    re-insert rather than diff because the table is tiny (one row per
    granted account) and atomic replacement makes the intent obvious in
    the audit log."""
    async with get_session() as s:
        e = await _load_owned_employee(s, employee_id)
        _refuse_owner_row(e, "limited to some Creators")
        if is_login(e):
            return await _set_login_access(s, e, body)

        if body.wildcard:
            target: list[str | None] = [None]
        else:
            seen: set[str | None] = set()
            target = []
            for a in body.account_ids:
                key = a if a else None
                if key in seen:
                    continue
                seen.add(key)
                target.append(key)

        await s.execute(
            delete(EmployeeAccountAccess).where(
                EmployeeAccountAccess.employee_id == employee_id
            )
        )
        for aid in target:
            s.add(EmployeeAccountAccess(employee_id=employee_id, account_id=aid))
        await s.flush()
        return {
            "employee_id": employee_id,
            "account_ids": target,
            "wildcard": None in target,
        }


@router.delete("/admin/employees/{employee_id}")
async def delete_employee(employee_id: int, remove: bool = Query(False)) -> dict[str, Any]:
    """Deactivates; `remove=true` also drops the row from every roster. The row
    is never hard-deleted: messages, sales and actions keep pointing at it."""
    async with get_session() as s:
        e = await _load_owned_employee(s, employee_id)
        _refuse_owner_row(e, "deleted")
        e.is_active = False
        if remove:
            e.deleted_at = datetime.utcnow()
        await _unlink_login(s, e)
        return {"ok": True, "id": employee_id, "is_active": False, "deleted": remove}


async def _unlink_login(s, e: Employee) -> None:
    if not (is_login(e) and e.user_id):
        return
    await s.execute(delete(ChatterUser).where(
        ChatterUser.chatter_id == e.chatter_id, ChatterUser.user_id == e.user_id,
    ))
    events.on_commit(s, "assignment_changed", agency=e.user_id)
    await revoke_if_unlinked(s, e.chatter_id)


def _refuse_owner_row(e: Employee, what: str) -> None:
    if e.chatter_id and not is_login(e):
        raise HTTPException(status_code=400, detail=f"the owner can't be {what}")


async def _relink_login(s, e: Employee) -> None:
    chatter = await s.get(Chatter, e.chatter_id)
    if chatter is None:
        raise HTTPException(status_code=409, detail="this employee's login no longer exists")
    await link_login(s, chatter, e.user_id)


async def _replace_login_access(s, chatter_id: str, owner_id: str, ids) -> None:
    await s.execute(delete(ChatterAccountAccess).where(
        ChatterAccountAccess.chatter_id == chatter_id, ChatterAccountAccess.user_id == owner_id,
    ))
    for aid in ids:
        s.add(ChatterAccountAccess(
            chatter_id=chatter_id, user_id=owner_id, account_id=aid, created_at=datetime.utcnow(),
        ))


async def _refuse_foreign(s, owner_id: str, ids) -> None:
    owned = await agency_account_ids(s, owner_id)
    foreign = [a for a in ids if a not in owned]
    if foreign:
        raise HTTPException(status_code=403, detail=f"account {foreign[0]!r} is not one of yours")


async def _set_login_access(s, e: Employee, body: "_EmployeeAccessBody") -> dict[str, Any]:
    # Empty set is refused, not stored: an empty allowlist reads back as every Creator.
    wildcard = bool(body.wildcard) or any(not a for a in body.account_ids)
    ids = sorted({a for a in body.account_ids if a})
    if not wildcard and not ids:
        raise HTTPException(
            status_code=400,
            detail="an employee needs at least one Creator; deactivate them to remove all access",
        )
    if not wildcard:
        await _refuse_foreign(s, e.user_id, ids)
    await _replace_login_access(s, e.chatter_id, e.user_id, [] if wildcard else ids)
    await s.flush()
    events.on_commit(s, "assignment_changed", agency=e.user_id)
    return {"employee_id": e.id, "account_ids": [None] if wildcard else ids, "wildcard": wildcard}



SETUP_KEYS = ("display_name", "role_id", "account_ids", "group_id")


class EmployeeSetup(BaseModel):
    display_name: str | None = Field(None, max_length=64)
    role_id: str | None = Field(None, max_length=64)
    account_ids: list[str] | None = None
    group_id: int | None = None

    def given(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in SETUP_KEYS if k in self.model_fields_set}


async def _held_role_ids(owner_id: str) -> set[str]:
    from settings_api import read_blob, ensure_role_presets
    await ensure_role_presets(owner_id)
    async with get_session() as s:
        blob = await read_blob(s, owner_id, "roles")
    roles = blob.get("roles") if isinstance(blob.get("roles"), list) else []
    return {r["id"] for r in roles if isinstance(r, dict) and isinstance(r.get("id"), str)} | (BUILT_IN_ROLE_IDS - {"owner"})


async def validate_employee_setup(owner_id: str, setup: dict[str, Any]) -> dict[str, Any]:
    out = dict(setup)
    if "display_name" in out:
        out["display_name"] = (out["display_name"] or "").strip()[:64] or None
    if out.get("role_id"):
        if out["role_id"] not in await _held_role_ids(owner_id):
            raise HTTPException(status_code=400, detail=f"no role {out['role_id']!r} in your Role Settings")
    elif "role_id" in out:
        out["role_id"] = None
    async with get_session() as s:
        if out.get("account_ids"):
            ids = sorted(set(out["account_ids"]))
            await _refuse_foreign(s, owner_id, ids)
            out["account_ids"] = ids
        elif "account_ids" in out:
            out["account_ids"] = None
        if out.get("group_id") is not None:
            g = await s.get(EmployeeGroup, out["group_id"])
            if g is None or g.agency_user_id != owner_id:
                raise HTTPException(status_code=404, detail="no such employee group")
    return out


async def apply_employee_setup(owner_id: str, employee_id: int, setup: dict[str, Any]) -> None:
    async with get_session() as s:
        e = await s.get(Employee, employee_id)
        if e is None or e.user_id != owner_id:
            raise HTTPException(status_code=404, detail="employee not found")
        if setup.get("display_name"):
            e.display_name = setup["display_name"]
        if "group_id" in setup:
            e.group_id = setup["group_id"]
        if "account_ids" in setup and is_login(e):
            await _replace_login_access(s, e.chatter_id, owner_id, setup["account_ids"] or [])
            events.on_commit(s, "assignment_changed", agency=owner_id)
    if "role_id" in setup:
        from settings_api import read_blob, write_blob
        async with get_session() as s:
            blob = await read_blob(s, owner_id, "roles")
            assignments = dict(blob.get("assignments") or {})
            assignments[str(employee_id)] = setup["role_id"] or "chatter"
            await write_blob(s, owner_id, "roles", {"version": 1, **blob, "assignments": assignments})
            events.on_commit(s, "permissions_changed", agency=owner_id)


async def setup_login_employee(owner_id: str, chatter_id: str, setup: dict[str, Any]) -> int | None:
    async with get_session() as s:
        c = await s.get(Chatter, chatter_id)
    if c is None:
        return None
    emp_id = await get_or_create_mirror_employee(
        chatter_id, owner_id, display_name=setup.get("display_name") or c.display_name or c.username,
        color=c.color,
    )
    if emp_id is not None:
        async with get_session() as s:
            e = await s.get(Employee, emp_id)
            if e is not None and e.deleted_at is not None:
                e.deleted_at, e.is_active = None, True
    if emp_id is not None and setup:
        await apply_employee_setup(owner_id, emp_id, setup)
    if emp_id is not None:
        from settings_api import give_role_to_unroled
        await give_role_to_unroled(owner_id, [emp_id])
    return emp_id


def _owner_or_403():
    user = get_request_user()
    if user is None:
        raise HTTPException(status_code=403, detail="sign in as the agency owner")
    return user


class _CreateLoginBody(EmployeeSetup):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


@router.post("/admin/employees/login")
async def create_employee_login(body: _CreateLoginBody = Body(...)) -> dict[str, Any]:
    """Add employee, the Infloww way: the owner makes the login (username +
    password) and hands it over; it is linked to this Agency at once with its
    role, Creators and group. Owner-only (chatters are refused at the gate)."""
    from auth import _normalize_username, _validate_password, _validate_username
    user = _owner_or_403()
    username = _normalize_username(body.username)
    _validate_username(username)
    _validate_password(body.password)
    setup = await validate_employee_setup(user.id, body.given())
    await _refuse_while_floor_pending()
    now = datetime.utcnow()
    import uuid
    cid = uuid.uuid4().hex
    from sqlalchemy.exc import IntegrityError
    async with get_session() as s:
        s.add(Chatter(
            id=cid, username=username, password=body.password,  # plaintext, as every login here (owner decision)
            display_name=setup.get("display_name"), created_at=now, last_seen_at=now,
        ))
        try:
            await s.flush()
        except IntegrityError:
            raise HTTPException(status_code=409, detail="username already taken")
        s.add(ChatterUser(chatter_id=cid, user_id=user.id, created_at=now))
    emp_id = await setup_login_employee(user.id, cid, setup)
    return {"ok": True, "employee_id": emp_id, "chatter_id": cid, "username": username}


@router.put("/admin/employees/{employee_id}/setup")
async def put_employee_setup(employee_id: int, body: EmployeeSetup = Body(...)) -> dict[str, Any]:
    """Edit employee: name, role, Creators and group in one save."""
    user = _owner_or_403()
    async with get_session() as s:
        e = await _load_owned_employee(s, employee_id)
        _refuse_owner_row(e, "edited here")
        owner_id = e.user_id
    setup = await validate_employee_setup(owner_id, body.given())
    await apply_employee_setup(owner_id, employee_id, setup)
    return {"ok": True, "employee_id": employee_id, **setup}


class _PasswordBody(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


async def _sole_agency_login(s, employee_id: int, what: str) -> Chatter:
    # Refuse a login that also works for another Agency: its credentials (and 2FA) are not this owner's to reset.
    e = await _load_owned_employee(s, employee_id)
    if not is_login(e):
        raise HTTPException(status_code=400, detail="this employee has no login")
    links = set((await s.execute(
        select(ChatterUser.user_id).where(ChatterUser.chatter_id == e.chatter_id)
    )).scalars().all())
    if e.user_id not in links:
        raise HTTPException(status_code=409, detail=f"activate this employee before resetting their {what}")
    if links - {e.user_id}:
        raise HTTPException(
            status_code=409,
            detail=f"this login also works for another agency, so only they can reset its {what}",
        )
    c = await s.get(Chatter, e.chatter_id)
    if c is None:
        raise HTTPException(status_code=409, detail="this employee's login no longer exists")
    return c


@router.post("/admin/employees/{employee_id}/password")
async def reset_employee_password(employee_id: int, body: _PasswordBody = Body(...)) -> dict[str, Any]:
    """Reset password: the owner sets a new password on an Employee's login.
    Owner-only (a chatter session is refused at the gate). Refused when the
    login also works for another Agency (`_sole_agency_login`). Every session
    of the login signs out."""
    from auth import _validate_password
    _owner_or_403()
    _validate_password(body.password)
    async with get_session() as s:
        c = await _sole_agency_login(s, employee_id, "password")
        c.password = body.password
        await revoke_sessions(s, "chatter", c.id)
    return {"ok": True, "employee_id": employee_id}


@router.get("/admin/employees/{employee_id}/sessions")
async def list_employee_sessions(employee_id: int) -> dict[str, Any]:
    """`{sessions}`: the devices an Employee's login is signed in on. Owner-only,
    refused like Reset password for a login another Agency shares."""
    login_sessions.require_enabled()
    _owner_or_403()
    async with get_session() as s:
        c = await _sole_agency_login(s, employee_id, "devices")
        return {"sessions": await login_sessions.listed(s, "chatter", c.id, c.sessions_valid_after, None)}


@router.post("/admin/employees/{employee_id}/sessions/{sid}/logout")
async def log_out_employee_session(employee_id: int, sid: str) -> dict[str, Any]:
    """Log out one device of an Employee's login; their other devices stay signed in."""
    login_sessions.require_enabled()
    _owner_or_403()
    async with get_session() as s:
        c = await _sole_agency_login(s, employee_id, "devices")
        if not await login_sessions.log_out(s, "chatter", c.id, sid=sid):
            raise HTTPException(status_code=404, detail="no such device")
    return {"ok": True, "employee_id": employee_id}


@router.post("/admin/employees/{employee_id}/2fa/reset")
async def reset_employee_two_factor(employee_id: int) -> dict[str, Any]:
    """Reset 2FA (Security (organization)): 2FA off on an Employee's login, who
    is signed out everywhere and sets it up again at the next sign-in when the
    Agency requires it (Infloww's employee_relogin_two_factor). Owner-only,
    refused like Reset password for a login another Agency shares."""
    _owner_or_403()
    async with get_session() as s:
        c = await _sole_agency_login(s, employee_id, "two-factor authentication")
        for key, value in clear_two_factor_values().items():
            setattr(c, key, value)
        await revoke_sessions(s, "chatter", c.id)
    return {"ok": True, "employee_id": employee_id}



@router.get("/admin/audit")
async def list_audit(
    employee_id: int | None = Query(None),
    account_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    include_background: bool = Query(False),
    kind: Literal[audit_labels.AUDIT_KINDS] | None = Query(None),
) -> dict[str, Any]:
    """Paginated `actions` rows, filterable by employee + account and by
    time: `from` (inclusive) and `to` (exclusive), each an ISO datetime (a
    zone offset or Z is converted to UTC) or a date (a `to` date includes
    that whole UTC day); 422 when unreadable. Each row carries `label`, the
    action's name for people (audit_labels.action_label), or null.

    The app's own background writes (`BACKGROUND_WRITES`: error reports) are
    left out unless `include_background=true`; perf-log flushes are never
    recorded. `kind` keeps only actions of that group of
    audit_labels rows (`named`: any labelled action). Filtered in SQL, so a
    page is a page of what is shown.

    Scoped to the signed-in friend: only actions whose `account_id` is in
    their `user_accounts` set OR whose `employee_id` is one they own.
    Filter parameters (`employee_id`, `account_id`) are intersected with
    that scope — they can never widen it. A master (is_admin) and unauthed
    callers see everything (master oversight / back-compat for internal curl
    flows); the optional `employee_id`/`account_id` filters still apply.
    """
    user = get_request_user()
    async with get_session() as s:
        stmt = select(Action).order_by(desc(Action.at), desc(Action.id)).limit(limit).offset(offset)
        if not include_background:
            stmt = stmt.where(*(Action.action.not_like(f"{audit_action(m, p)}%") for m, p in BACKGROUND_WRITES))
        if kind is not None:
            likes, pattern = audit_labels.kind_match(kind)
            stmt = stmt.where(or_(*(Action.action.like(p, escape="\\") for p in likes)),
                              Action.action.regexp_match(pattern))
        if from_ is not None:
            stmt = stmt.where(Action.at >= _audit_bound(from_, "from"))
        if to is not None:
            stmt = stmt.where(Action.at < _audit_bound(to, "to"))
        if user is not None and not user.is_admin:
            owned_emp_ids = (await s.execute(
                select(Employee.id).where(Employee.user_id == user.id)
            )).scalars().all()
            owned_emp_set = set(owned_emp_ids)
            if not user.account_ids and not owned_emp_set:
                return {"actions": [], "limit": limit, "offset": offset}
            if employee_id is not None:
                if employee_id not in owned_emp_set:
                    return {"actions": [], "limit": limit, "offset": offset}
                stmt = stmt.where(Action.employee_id == employee_id)
            if account_id is not None:
                if account_id not in user.account_ids:
                    return {"actions": [], "limit": limit, "offset": offset}
                stmt = stmt.where(Action.account_id == account_id)
            if employee_id is None and account_id is None:
                if limit + offset <= _PER_OWNER_DEPTH:
                    stmt = _newest_per_owner(stmt, limit, offset, user.account_ids, owned_emp_set)
                else:
                    stmt = stmt.where(or_(Action.account_id.in_(user.account_ids), Action.employee_id.in_(owned_emp_set)))
        else:
            if employee_id is not None:
                stmt = stmt.where(Action.employee_id == employee_id)
            if account_id is not None:
                stmt = stmt.where(Action.account_id == account_id)
        rows = (await s.execute(stmt)).scalars().all()
        return {
            "actions": [
                {
                    "id": a.id,
                    "employee_id": a.employee_id,
                    "account_id": a.account_id,
                    "action": a.action,
                    "label": audit_labels.action_label(a.action),
                    "target_type": a.target_type,
                    "target_id": a.target_id,
                    "payload": _safe_loads(a.payload_json),
                    "at": a.at.isoformat() if a.at else None,
                    "via": a.via,
                }
                for a in rows
            ],
            "limit": limit,
            "offset": offset,
        }


_PER_OWNER_DEPTH = 2000


# "account IN (..) OR employee IN (..)" makes SQLite read and sort everything the owner ever did; a page only needs the newest of each.
def _newest_per_owner(stmt: Select, limit: int, offset: int, account_ids: Iterable[str], employee_ids: Iterable[int]) -> Select:
    row = aliased(Action)
    newest = stmt.with_only_columns(Action.id).limit(limit + offset).offset(None)

    def rows(column, ids):
        owner = func.json_each(json.dumps(list(ids))).table_valued("value")
        mine = newest.where(column == owner.c.value).correlate(owner).scalar_subquery()
        return select(row.id, row.at).select_from(owner).join(row, row.id.in_(mine))

    found = union(rows(Action.account_id, account_ids), rows(Action.employee_id, employee_ids)).subquery()
    page = select(found.c.id).order_by(desc(found.c.at), desc(found.c.id)).limit(limit).offset(offset)
    return select(Action).where(Action.id.in_(page.scalar_subquery())).order_by(desc(Action.at), desc(Action.id))


def _audit_bound(value: str, name: str) -> datetime:
    try:
        if len(value) == 10:
            day = datetime.fromisoformat(value)
            return day + timedelta(days=1) if name == "to" else day
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{name}: expected an ISO date or datetime") from None
    return at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at



_automation_missing_warned: bool = False

_chatter_header_ignored_warned: bool = False


def _warn_chatter_header_ignored_once() -> None:
    global _chatter_header_ignored_warned
    if _chatter_header_ignored_warned:
        return
    _chatter_header_ignored_warned = True
    log.warning(
        "X-Employee-Id from chatter client ignored — audit pipeline "
        "auto-resolves (chatter_id, account_owner) → Employee.id."
    )


async def may_act_as(user, employee_id: int) -> bool:
    async def _load() -> tuple | None:
        async with get_session() as s:
            row = (await s.execute(select(Employee.user_id).where(Employee.id == employee_id))).one_or_none()
        return None if row is None else tuple(row)

    owner = await commit_cache.read(("employee_owner", employee_id), _load, ("employees",))
    return owner is not None and (owner[0] == user.id or user.is_admin)


async def resolve_outbound_employee_id(
    request: Request,
    account_id: str | None,
) -> int | None:
    emp_id_raw = request.headers.get("x-employee-id")
    user = get_request_user()
    # A header naming someone else's row is a spoof and falls back to the owner.
    if user is not None:
        if emp_id_raw and emp_id_raw.isdigit():
            emp_id = int(emp_id_raw)
            if await may_act_as(user, emp_id):
                return emp_id
        return await get_owner_employee_id(user)
    from chatters import get_request_chatter as _grc
    chatter = _grc()
    if chatter is not None:
        if emp_id_raw:
            _warn_chatter_header_ignored_once()
        employee_id = remembered_chatter_employee(request, chatter, account_id)
        if employee_id is None:
            employee_id = await resolve_chatter_employee_id(
                chatter_id=chatter.id,
                owner_user_ids=chatter.owner_user_ids,
                account_id=account_id,
                display_name=chatter.display_name or chatter.username,
                color=chatter.color,
            )
        remember_chatter_employee(request, chatter, account_id, employee_id)
        return employee_id
    if emp_id_raw and emp_id_raw.isdigit():
        return int(emp_id_raw)
    return None


def remember_chatter_employee(request: Request, chatter, account_id: str | None,
                              employee_id: int | None) -> None:
    # request.state, never a module or ContextVar cache, so it cannot cross requests.
    # Callers pass an employee_id resolved for the same agency as resolve_chatter_employee_id.
    if employee_id is not None:
        request.state.chatter_employee = (chatter.id, account_id, employee_id)


def remembered_chatter_employee(request: Request, chatter, account_id: str | None) -> int | None:
    noted = getattr(request.state, "chatter_employee", None)
    if noted is not None and noted[0] == chatter.id and noted[1] == account_id:
        return noted[2]
    return None


async def resolve_chatter_employee_id(
    chatter_id: str,
    owner_user_ids: set[str] | frozenset[str],
    account_id: str | None,
    *,
    display_name: str | None,
    color: str | None,
) -> int | None:
    # Cross-grant edge: alphabetically first owner_id wins, for stable attribution.
    if not account_id:
        log.debug("chatter→emp: no account_id (chatter=%s)", chatter_id)
        return None
    if not owner_user_ids:
        log.warning(
            "chatter→emp: chatter has zero linked owners (chatter=%s) — "
            "register a link via /admin/chatters/link",
            chatter_id,
        )
        return None
    import permission_cache
    hkey = ("chatter_holder", chatter_id, account_id, tuple(sorted(owner_user_ids)))
    owner_id = permission_cache.get(hkey)
    if owner_id is None:
        gen = permission_cache.generation()
        try:
            async with get_session() as s:
                holders = await _sorted_holder_owner_ids(s, account_id, owner_user_ids)
        except Exception:
            log.exception(
                "chatter→emp: resolution failed (chatter=%s account=%s)",
                chatter_id, account_id,
            )
            return None
        if not holders:
            log.warning(
                "chatter→emp: no owner in chatter's linked set holds "
                "account=%s (chatter=%s, owners=%s) — chatter.account_ids "
                "is inconsistent with user_accounts table",
                account_id, chatter_id, sorted(owner_user_ids),
            )
            return None
        owner_id = holders[0]
        permission_cache.store(hkey, owner_id, gen)
    return await get_or_create_mirror_employee(
        chatter_id, owner_id, display_name=display_name, color=color,
    )


async def _sorted_holder_owner_ids(
    s, account_id: str, owner_user_ids: set[str] | frozenset[str],
) -> list[str]:
    rows = (await s.execute(
        select(UserAccount.user_id).where(
            UserAccount.account_id == account_id,
            UserAccount.user_id.in_(list(owner_user_ids)),
        )
    )).scalars().all()
    return sorted(rows)


OWNER_KEY_PREFIX = "owner:"


def owner_employee_key(owner_id: str) -> str:
    return f"{OWNER_KEY_PREFIX}{owner_id}"


def is_login(e: Employee) -> bool:
    return bool(e.chatter_id) and not e.chatter_id.startswith(OWNER_KEY_PREFIX)


async def get_owner_employee_id(user) -> int | None:
    return await _ensure_owner_employee(user.id, getattr(user, "username", None))


async def _ensure_owner_employee(owner_id: str, username: str | None) -> int | None:
    return await get_or_create_mirror_employee(
        owner_employee_key(owner_id), owner_id, display_name=username or "Owner", color=None,
    )


async def seed_agency_rows(owner_id: str, username: str | None) -> None:
    from settings_api import _login_employee_ids, ensure_role_presets, give_role_to_unroled

    await _ensure_owner_employee(owner_id, username)
    await _ensure_login_mirrors(owner_id)
    await ensure_role_presets(owner_id)
    async with get_session() as s:
        logins = await _login_employee_ids(s, owner_id)
    await give_role_to_unroled(owner_id, logins)


async def backfill_agency_rows() -> int:
    from settings_api import migrate_role_enforcement_once
    await migrate_role_enforcement_once()
    async with get_session() as s:
        owners = (await s.execute(select(User.id, User.username).order_by(User.id))).all()
    for owner_id, username in owners:
        await seed_agency_rows(owner_id, username)
    return len(owners)


def _own_mirror_id(chatter_id: str, owner_user_id: str) -> int | None:
    from chatters import get_request_chatter
    me = get_request_chatter()
    return me.mirror_ids.get(owner_user_id) if me is not None and me.id == chatter_id else None


async def mirror_id(s, chatter_id: str, owner_user_id: str) -> int | None:
    if (known := _own_mirror_id(chatter_id, owner_user_id)) is not None:
        return known
    return (await s.execute(
        select(Employee.id).where(
            Employee.chatter_id == chatter_id,
            Employee.user_id == owner_user_id,
        ).order_by(Employee.id).limit(1)
    )).scalars().first()


async def existing_employee_id(s, chatter_key: str, owner_user_ids: Iterable[str],
                               account_id: str | None) -> int | None:
    owners = sorted(owner_user_ids)
    if len(owners) > 1:
        owners = await _sorted_holder_owner_ids(s, account_id, owners) if account_id else []
    if not owners:
        return None
    if (known := _own_mirror_id(chatter_key, owners[0])) is not None:
        return known
    import permission_cache
    mkey = ("mirror_emp", chatter_key, owners[0])
    if (cached := permission_cache.get(mkey)) is not None:
        return cached
    gen = permission_cache.generation()
    found = await mirror_id(s, chatter_key, owners[0])
    if found is not None:
        permission_cache.store(mkey, found, gen)
    return found


async def get_or_create_mirror_employee(
    chatter_id: str,
    owner_user_id: str,
    *,
    display_name: str | None,
    color: str | None,
) -> int | None:
    if (known := _own_mirror_id(chatter_id, owner_user_id)) is not None:
        return known
    # SELECT/INSERT/catch IntegrityError, not ON CONFLICT: uq_employees_chatter_owner is missing on boxes built via create_all (silent insert failure, NULL attribution).
    import permission_cache
    mkey = ("mirror_emp", chatter_id, owner_user_id)
    if (cached := permission_cache.get(mkey)) is not None:
        return cached
    gen = permission_cache.generation()
    try:
        async with get_session() as s:
            existing = await mirror_id(s, chatter_id, owner_user_id)
            if existing is not None:
                permission_cache.store(mkey, existing, gen)
                return existing
            if role() == "data":
                log.warning("chatter→emp: no Mirror Employee for chatter=%s owner=%s on this data Cell; "
                            "only control writes it", chatter_id, owner_user_id)
                return None

            from sqlalchemy.exc import IntegrityError
            new_row = Employee(
                display_name=(display_name or "Chatter")[:64],
                color=color,
                is_active=True,
                created_at=datetime.utcnow(),
                user_id=owner_user_id,
                chatter_id=chatter_id,
            )
            s.add(new_row)
            try:
                await s.flush()
                log.info(
                    "chatter→emp: created mirror Employee id=%s "
                    "(chatter=%s owner=%s display=%r)",
                    new_row.id, chatter_id, owner_user_id,
                    new_row.display_name,
                )
                created = new_row.id
            except IntegrityError as exc:
                await s.rollback()
                if is_floor_error(exc):
                    log.warning("chatter→emp: Mirror Employee not created (chatter=%s owner=%s): %s",
                                chatter_id, owner_user_id, FLOOR_MSG)
                    return None
                existing = await mirror_id(s, chatter_id, owner_user_id)
                if existing is None:
                    log.error(
                        "chatter→emp: IntegrityError on insert but no "
                        "matching row found post-rollback (chatter=%s "
                        "owner=%s) — schema may be missing the partial "
                        "unique index uq_employees_chatter_owner",
                        chatter_id, owner_user_id,
                    )
                return existing
        if not chatter_id.startswith(OWNER_KEY_PREFIX):
            from settings_api import give_role_to_unroled
            try:
                await give_role_to_unroled(owner_user_id, [created])
            except Exception:
                log.exception("chatter→emp: Employee id=%s has NO ROLE (default role write failed): "
                              "refused every page until one is assigned", created)
        return created
    except Exception:
        log.exception(
            "chatter→emp: get-or-create failed (chatter=%s owner=%s)",
            chatter_id, owner_user_id,
        )
        return None


async def json_object(request: Request, status_code: int) -> dict[str, Any]:
    try:
        body = json.loads(await request.body())
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=status_code, detail="expected a JSON object")
    return body


def _warn_automation_missing_once() -> None:
    global _automation_missing_warned
    if _automation_missing_warned:
        return
    _automation_missing_warned = True
    log.warning("Automation fallback unavailable — migration 0011 not run.")


async def get_automation_employee_id() -> int:
    import permission_cache
    # Skipped under pytest: fixtures swap DBs and a cached id from the wrong DB would misattribute action rows.
    in_test = "PYTEST_CURRENT_TEST" in os.environ
    key = ("automation_emp_id",)
    if not in_test and (hit := permission_cache.get(key)) is not None:
        row = hit[0]
    else:
        gen = permission_cache.generation()
        async with get_session() as s:
            row = (await s.execute(
                select(Employee.id).where(
                    Employee.display_name == "Automation",
                    Employee.is_active == False,  # noqa: E712 — SQL equality, not Python is-comparison
                )
            )).scalar_one_or_none()
        if not in_test:
            permission_cache.store(key, (row,), gen)
    if row is None:
        raise LookupError(
            "Automation employee not found. Migration 0011 must run before "
            "this helper. Caller should handle this gracefully."
        )
    return row


def _safe_loads(s: str | None) -> Any:
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        return s


def _normalize_color(c: str) -> str:
    c = c.strip().lower().lstrip("#")
    if re.fullmatch(r"[0-9a-f]{3}", c):
        c = "".join(ch * 2 for ch in c)
    if not re.fullmatch(r"[0-9a-f]{6}", c):
        raise HTTPException(status_code=400, detail=f"invalid color {c!r}, expected #RRGGBB")
    return "#" + c
