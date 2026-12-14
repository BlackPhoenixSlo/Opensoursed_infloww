"""vault_settings — four per-Creator vault switches: three OFF, one ON, until an owner flips them.

`folder_price_final`: a saved folder price is the final price of a paid Full AI offer (no price
Jev, no tease price, no haggle on folder-priced media). Off: Jev decides the price and the folder
price is only its input (owner 2026-11-15).
`standard_folders`: the fixed category list (`vault_standard_rules`) is created, filled from saved
analysis and shown in the vault; media in its Needs Review folder is not for sale. Off: no standard
folder is created or placed, none is listed (vault, Full AI Content folders picker) or editable
(`vault_internal_folders` 404s it), and Needs Review keeps nothing from sale. Folders and memberships
made while on are kept for the next turn-on.
`solo_sequences` (ON by default, client rule): Script Fill puts only solo media into Sequences; partner
(BG/GG) media is `not_solo` (`script_fill_decide._gate`). Off: partner media may be Filled, the other
gates still apply.

No row = all off but `solo_sequences` (on); a NULL column reads as its default (`DEFAULTS`).
Routes: `vault_ai_api` GET / PUT /admin/vault-ai/settings (owner scope).
"""
from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import permission_cache
import read_cache
from db.engine import get_session
from db.models import VaultAccountSetting

KEYS = ("folder_price_final", "standard_folders", "hide_standard_folders", "solo_sequences")
DEFAULTS = {"folder_price_final": False, "standard_folders": False, "hide_standard_folders": False,
            "solo_sequences": True}


async def load(account_id: str) -> dict[str, bool]:
    key = ("vault_settings", str(account_id))
    hit, cached = read_cache.get(("vault_account_settings",), key, ttl_s=permission_cache.TTL_S)
    if hit:
        return dict(cached)
    st = read_cache.stamp(("vault_account_settings",))
    async with get_session() as s:
        row = (await s.execute(
            select(*(getattr(VaultAccountSetting, k) for k in KEYS))
            .where(VaultAccountSetting.account_id == account_id))).first()
    res = dict(DEFAULTS) if row is None else {
        k: DEFAULTS[k] if v is None else bool(v) for k, v in zip(KEYS, row)
    }
    read_cache.store(("vault_account_settings",), key, res, st)
    return dict(res)


async def allow_generated_folders(session, account_id: str) -> None:
    settings = await session.get(VaultAccountSetting, account_id)
    if settings and settings.hide_standard_folders:
        raise HTTPException(status_code=409, detail="This vault uses the creator’s original folders.")


async def on(account_id: str, key: str) -> bool:
    return (await load(account_id))[key]


async def put(account_id: str, **changes: bool) -> dict[str, bool]:
    """Set the named switches, keep the others; returns every stored switch."""
    vals = {k: bool(v) for k, v in changes.items() if k in KEYS}
    async with get_session() as s:
        await s.execute(sqlite_insert(VaultAccountSetting)
                        .values(account_id=account_id, **vals)
                        .on_conflict_do_update(index_elements=["account_id"],
                                               set_={**vals, "updated_at": datetime.utcnow()}))
        await s.commit()
    return await load(account_id)
