from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Iterable

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import permission_cache
import read_cache
from db.engine import get_session
from db.models import VaultFolderPrice

MIN_CENTS = 1000
MAX_CENTS = 20000
_REF = re.compile(r"^(vf:\d{1,18}|of:[A-Za-z0-9_-]{1,40})$")


def parse_ref(raw: object) -> str | None:
    ref = str(raw or "").strip()
    return ref if _REF.match(ref) else None


def parse_cents(raw: object) -> int | None:
    # json.loads accepts NaN / +-Infinity and int() raises on them.
    if (isinstance(raw, bool) or not isinstance(raw, (int, float))
            or (isinstance(raw, float) and not math.isfinite(raw)) or raw != int(raw)):
        return None
    cents = int(raw)
    return cents if MIN_CENTS <= cents <= MAX_CENTS else None


def highest(refs: Iterable[str], prices: dict[str, int]) -> int | None:
    got = [prices[r] for r in refs if r in prices]
    return max(got) if got else None


async def load(account_id: str) -> dict[str, int]:
    key = ("vault_folder_prices", str(account_id))
    hit, cached = read_cache.get(("vault_folder_prices",), key, ttl_s=permission_cache.TTL_S)
    if hit:
        return dict(cached)
    st = read_cache.stamp(("vault_folder_prices",))
    async with get_session() as s:
        rows = (await s.execute(select(VaultFolderPrice.folder_ref, VaultFolderPrice.price_cents)
                                .where(VaultFolderPrice.account_id == account_id))).all()
    res = {ref: int(c) for ref, c in rows}
    read_cache.store(("vault_folder_prices",), key, res, st)
    return dict(res)


async def put(account_id: str, ref: str, cents: int | None) -> None:
    async with get_session() as s:
        if cents is None:
            await s.execute(delete(VaultFolderPrice).where(
                VaultFolderPrice.account_id == account_id, VaultFolderPrice.folder_ref == ref))
        else:
            await s.execute(sqlite_insert(VaultFolderPrice)
                            .values(account_id=account_id, folder_ref=ref, price_cents=cents)
                            .on_conflict_do_update(index_elements=["account_id", "folder_ref"],
                                                   set_={"price_cents": cents, "updated_at": datetime.utcnow()}))
        await s.commit()
