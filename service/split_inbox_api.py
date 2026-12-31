from __future__ import annotations

import asyncio
import json
import logging
from contextlib import AsyncExitStack
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt, StrictStr, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import cell_mode
import commit_cache
import split_inbox
from auth import assert_account_owned
from chatters import assert_owner
from db.engine import get_session
from db.models import AccountAiConfig
from settings_api import read_blob, write_blob

log = logging.getLogger("of-relay.split_inbox_api")

router = APIRouter()


def _validate_config(cfg: dict) -> dict:
    try:
        return split_inbox.clean(cfg)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


async def _upsert(s, account_id: str, cfg: dict) -> None:
    now = datetime.utcnow()
    payload = json.dumps(cfg)
    await s.execute(
        sqlite_insert(AccountAiConfig)
        .values(account_id=account_id, utc_offset=0, split_inbox_json=payload, updated_at=now)
        .on_conflict_do_update(
            index_elements=["account_id"],
            set_={"split_inbox_json": payload, "updated_at": now})
    )


def _split_view(account_id: str, config: dict[str, Any], chatter_id: str | None) -> dict[str, Any]:
    if chatter_id is None:
        return {"account_id": account_id, "config": config, "my_group": None}
    return {"account_id": account_id,
            "config": {k: v for k, v in config.items() if k != "chatter_groups"},
            "my_group": split_inbox.bound_group(config, chatter_id)}


_INFLIGHT: set[asyncio.Task] = set()


def _keep(task: asyncio.Task) -> None:
    _INFLIGHT.add(task)

    def _drop(t: asyncio.Task) -> None:
        _INFLIGHT.discard(t)
        if not t.cancelled():
            t.exception()
    task.add_done_callback(_drop)


class SplitInboxBatch:
    def __init__(self, account_ids: list[str], admit=None) -> None:
        self._ids = list(dict.fromkeys(str(a) for a in account_ids))
        self._admit = admit
        self._explicit_task: asyncio.Task | None = None
        self._defaults_task: asyncio.Task | None = None

    async def _load_explicit(self) -> tuple[dict[str, dict[str, Any]], list[str], dict[str, int], str | None]:
        ids = await self._admit(self._ids) if self._admit is not None else self._ids
        if not ids:
            return {}, [], {}, split_inbox.acting_chatter_id()
        since = {aid: split_inbox.generation(aid) for aid in ids}
        async with get_session() as s:
            rows = dict((await s.execute(
                select(AccountAiConfig.account_id, AccountAiConfig.split_inbox_json)
                .where(AccountAiConfig.account_id.in_(ids))
            )).all())
        chatter_id = split_inbox.acting_chatter_id()
        explicit = {
            aid: _split_view(
                aid,
                split_inbox.heal(aid, split_inbox.parse(rows[aid]), since=since[aid], inherited=False),
                chatter_id,
            )
            for aid in ids if rows.get(aid)
        }
        bare = [aid for aid in ids if aid not in explicit]
        return explicit, bare, since, chatter_id

    async def _load_defaults(self, bare: list[str], since: dict[str, int],
                             chatter_id: str | None) -> dict[str, dict[str, Any]]:
        async with get_session() as s:
            defaults = await split_inbox._defaults(s, bare)
        return {
            aid: _split_view(
                aid,
                split_inbox.heal(aid, defaults.get(aid, split_inbox.unset()),
                                 since=since[aid], inherited=True),
                chatter_id,
            )
            for aid in bare
        }

    async def get(self, account_id: str) -> dict[str, Any]:
        aid = str(account_id)
        if self._explicit_task is None:
            self._explicit_task = asyncio.create_task(self._load_explicit())
            _keep(self._explicit_task)
        explicit, bare, since, chatter_id = await asyncio.shield(self._explicit_task)
        if aid in explicit:
            return explicit[aid]
        if aid in bare:
            if self._defaults_task is None:
                self._defaults_task = asyncio.create_task(self._load_defaults(bare, since, chatter_id))
                _keep(self._defaults_task)
            views = await asyncio.shield(self._defaults_task)
            return views[aid]
        return await get_split_inbox(aid)


@router.get("/admin/split-inbox")
async def get_split_inbox(account_id: str = Query(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    generation = split_inbox.generation(account_id)

    async def _load() -> tuple[dict[str, Any], bool]:
        async with get_session() as s:
            return (await split_inbox.resolve(s, [account_id]))[account_id]
    cfg, inherited = await commit_cache.read(("split_inbox", account_id), _load,
                                             ("account_ai_config", "user_accounts", "user_settings"))
    config = split_inbox.heal(account_id, cfg, since=generation, inherited=inherited)
    return _split_view(account_id, config, split_inbox.acting_chatter_id())


class _ConfigBody(BaseModel):
    account_id: str
    config: dict


@router.put("/admin/split-inbox")
async def put_split_inbox(body: _ConfigBody = Body(...)) -> dict[str, Any]:
    assert_owner()
    assert_account_owned(body.account_id)
    clean = _validate_config(body.config)
    async with split_inbox.save_lock(body.account_id):
        async with get_session() as s:
            await _upsert(s, body.account_id, clean)
        split_inbox.remember(body.account_id, clean)
    log.info("split_inbox_saved account=%s groups=%d moves=%d bound=%d",
             body.account_id, clean["group_count"], len(clean["assignments"]), len(clean["chatter_groups"]))
    return {"account_id": body.account_id, "config": clean}


_Group = Annotated[StrictInt, Field(ge=1, le=split_inbox.MAX_GROUPS)]


class _EditBody(BaseModel):
    account_ids: list[Annotated[StrictStr, StringConstraints(min_length=1)]] = Field(min_length=1)
    group_count: _Group | None = None
    chatter_groups: dict[str, _Group | None] = {}
    assignments: dict[str, _Group | None] | None = None
    as_default: bool = False


async def _save_default(s, user_id: str, configs: dict[str, dict]) -> dict:
    previous = await read_blob(s, user_id, split_inbox.DEFAULT_TAB)
    grants = await split_inbox.granted(sorted({cid for cfg in configs.values() for cid in cfg["chatter_groups"]}))
    default = split_inbox.derive_default(configs, grants, split_inbox.parse(previous)["group_count"])
    await write_blob(s, user_id, split_inbox.DEFAULT_TAB, default)
    return default


async def _refresh_default(owner_id: str) -> None:
    try:
        await split_inbox.default_changed(owner_id)
    except Exception:
        log.exception("split_inbox_default_refresh_failed owner=%s", owner_id)


def _stale_group(cfg: dict, edit: dict) -> int | None:
    n = edit["group_count"] or cfg["group_count"]
    picked = [g for g in (*edit["chatter_groups"].values(), *edit["assignments"].values()) if g is not None]
    return next((g for g in picked if g > n), None)


@router.patch("/admin/split-inbox")
async def patch_split_inbox(body: _EditBody = Body(...)) -> dict[str, Any]:
    owner = assert_owner()
    ids = list(dict.fromkeys(body.account_ids))
    if body.assignments is not None and len(ids) > 1:
        raise HTTPException(422, "assignments apply to one account at a time")
    cell_mode.assert_owned_here(ids)
    for aid in ids:
        assert_account_owned(aid)
    if body.as_default and cell_mode.cells_on() and not cell_mode.is_control():
        raise cell_mode.refusal(409, "agency_write_on_data_cell", route="PATCH /admin/split-inbox")
    granted = await split_inbox.granted([cid for cid, g in body.chatter_groups.items() if g is not None])
    edits = {aid: {"group_count": body.group_count, "assignments": body.assignments or {},
                   "chatter_groups": {cid: g for cid, g in body.chatter_groups.items()
                                      if g is None or aid in granted[cid]}}
             for aid in ids}
    async with AsyncExitStack() as stack:
        for aid in sorted(ids):
            await stack.enter_async_context(split_inbox.save_lock(aid))
        if body.as_default:
            await stack.enter_async_context(split_inbox.save_lock(f"default:{owner.id}"))
        async with get_session() as s:
            current = {aid: cfg for aid, (cfg, _) in (await split_inbox.resolve(s, ids)).items()}
            for aid in ids:
                if (g := _stale_group(current[aid], edits[aid])) is not None:
                    msg = f"Split Inbox changed elsewhere: Inbox {g} no longer exists. Review the settings and save again."
                    detail = {"error": "split_inbox_stale_group", "message": msg} if cell_mode.cells_on() else msg
                    raise HTTPException(409, detail)
            configs = {aid: split_inbox.apply(current[aid], edits[aid]) for aid in ids}
            for aid, cfg in configs.items():
                await _upsert(s, aid, cfg)
            if body.as_default:
                await _save_default(s, owner.id, configs)
        for aid, cfg in configs.items():
            split_inbox.remember(aid, cfg)
        if body.as_default:
            await _refresh_default(owner.id)
    log.info("split_inbox_edited accounts=%d groups=%s bound=%d moves=%d default=%s",
             len(ids), body.group_count, len(body.chatter_groups), len(body.assignments or {}), body.as_default)
    return {"configs": configs}


class _DefaultBody(BaseModel):
    configs: dict[Annotated[StrictStr, StringConstraints(min_length=1)], dict] = Field(min_length=1)


@router.put("/admin/split-inbox/default")
async def put_split_inbox_default(body: _DefaultBody = Body(...)) -> dict[str, Any]:
    owner = assert_owner()
    for aid in body.configs:
        assert_account_owned(aid)
    configs = {aid: _validate_config(cfg) for aid, cfg in body.configs.items()}
    async with split_inbox.save_lock(f"default:{owner.id}"):
        async with get_session() as s:
            default = await _save_default(s, owner.id, configs)
        await _refresh_default(owner.id)
    log.info("split_inbox_default_saved accounts=%d groups=%d", len(configs), default["group_count"])
    return {"default": default}
