from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import logging
import os
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import vault_ai_brief
from jsonsafe import load_json
from vault_ai_effective import U_TIER_TAGS as U_TAGS, normalize_tags

TIERS = ("U1", "U2", "U3", "U4", "U5")
MARKER = "vault_u_tier:"
BATCH = 250
OF_CHUNK = 100
REASONS = ("undescribed", "kind", "partner", "unknown")

log = logging.getLogger("of-relay.vault_u_tiers")

_TOY_ACTS = frozenset({"toy_insertion", "toy_on_clit", "riding_toy"})
_SOLO_ACTS = frozenset({"fingering", "rubbing_clit", "masturbation_orgasm", "squirt"})


def _named(v: Any) -> bool:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return False
    return any(isinstance(x, str) and x.strip().lower() not in ("", "none", "unclear") for x in v)


def tier(fields: Any, kind: str) -> str | None:
    if kind not in ("photo", "video") or not isinstance(fields, dict) or not fields:
        return None
    try:
        return _tier(fields)
    except (TypeError, ValueError):
        return None


def _partner(fields: dict[str, Any]) -> bool:
    raw_acts = {a.lower() for a in vault_ai_brief._clean(fields.get("acts"))}
    return bool(raw_acts & vault_ai_brief.PARTNER_ACTS) or vault_ai_brief._scalar(fields, "penetration").lower() == "penis"


def _tier(fields: dict[str, Any]) -> str | None:
    if _partner(fields):
        return None
    f = vault_ai_brief.settled_reading(fields)
    acts = {a.lower() for a in vault_ai_brief.claimed_acts(f)}
    penetration = vault_ai_brief.claimed_penetration(f)
    solo = bool(acts & _SOLO_ACTS) or penetration == "fingers"
    if acts & _TOY_ACTS or penetration == "toy" or (solo and _named(f.get("toys"))):
        return "U5"
    if solo:
        return "U4"
    if not vault_ai_brief.flags_known(f):
        return None
    if vault_ai_brief.is_nude(f) and vault_ai_brief.shows_genitals(f):
        return "U3"
    if vault_ai_brief.any_bare(f):
        return "U2"
    nude_claim = vault_ai_brief._scalar(f, "clothing_state").lower() == "fully_nude"
    return "U2" if nude_claim and not vault_ai_brief.wearing_something(f) else "U1"


def enabled() -> bool:
    return os.environ.get("VAULT_U_TIERS", "").strip().lower() in ("1", "true", "on", "yes")  ##ae_only


def verdict(item: Any) -> str | None:
    if item.removed_at is not None:
        return None
    if item.describe_status != "described":
        return "undescribed"
    if item.kind not in ("photo", "video"):
        return "kind"
    fields = load_json(item.ai_fields_json, {})
    got = tier(fields, item.kind)
    if got:
        return got
    try:
        return "partner" if isinstance(fields, dict) and _partner(fields) else "unknown"
    except (TypeError, ValueError):
        return "unknown"


def item_tier(item: Any) -> str | None:
    v = verdict(item)
    return v if v in TIERS else None


def _count(stats: Counter, v: str | None) -> None:
    if v in TIERS:
        stats["tagged"] += 1
    elif v:
        stats["none"] += 1
        stats["partner"] += v == "partner"


def tag_list(v: Any) -> list:
    if isinstance(v, list):
        return v
    return normalize_tags(v) if isinstance(v, str) else []


def column_tags(raw: Any) -> list:
    try:
        v = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        v = raw
    return tag_list(v)


def retag(tags: Any, want: str | None) -> list:
    kept = [t for t in tag_list(tags) if not (isinstance(t, str) and t.strip().lower() in U_TAGS)]
    return [want.lower(), *kept] if want else kept


async def _ensure(s, account_id: str) -> tuple[dict, bool]:
    from sqlalchemy import select
    from db.models import VaultFolder
    rows = (await s.scalars(select(VaultFolder).where(
        VaultFolder.account_id == account_id, VaultFolder.created_by.startswith(MARKER))
        .order_by(VaultFolder.deleted_at.is_(None), VaultFolder.deleted_at, VaultFolder.id))).all()
    by_tier = {r.created_by[len(MARKER):]: r for r in rows}
    changed = False
    for t in TIERS:
        if t in by_tier and by_tier[t].deleted_at is not None:
            by_tier[t].deleted_at = None
            changed = True
        if t not in by_tier:
            by_tier[t] = VaultFolder(account_id=account_id, name=t, created_by=MARKER + t)
            s.add(by_tier[t])
            changed = True
        elif by_tier[t].name != t:
            by_tier[t].name = t
            changed = True
    await s.flush()
    return by_tier, changed


async def _place(s, account_id: str, folders: dict, items: list, stats: Counter) -> bool:
    from sqlalchemy import delete, select
    from db.models import VaultFolderItem
    if not items:
        return False
    changed = False
    folder_ids = [f.id for f in folders.values()]
    rows = (await s.execute(select(VaultFolderItem.media_id, VaultFolderItem.folder_id).where(
        VaultFolderItem.account_id == account_id, VaultFolderItem.media_id.in_([i.media_id for i in items]),
        VaultFolderItem.folder_id.in_(folder_ids)))).all()
    existing: dict[int, set[int]] = {}
    for mid, fid in rows:
        existing.setdefault(mid, set()).add(fid)
    for item in items:
        v = verdict(item)
        _count(stats, v)
        want = v if v in TIERS else None
        wanted = {folders[want].id} if want else set()
        current = existing.get(item.media_id, set())
        if current != wanted:
            changed = True
            stats["moved"] += 1
        if current - wanted:
            await s.execute(delete(VaultFolderItem).where(
                VaultFolderItem.account_id == account_id, VaultFolderItem.media_id == item.media_id,
                VaultFolderItem.folder_id.in_(current - wanted)))
        for fid in wanted - current:
            s.add(VaultFolderItem(account_id=account_id, media_id=item.media_id, folder_id=fid))
        col = column_tags(item.tags)
        new_col = retag(col, want)
        if new_col != col:
            item.tags = json.dumps(new_col)
            changed = True
        ov = load_json(item.operator_overrides_json, {}) or {}
        if isinstance(ov, dict) and "tags" in ov:
            new_ov = retag(ov["tags"], want)
            if new_ov != tag_list(ov["tags"]):
                item.operator_overrides_json = json.dumps({**ov, "tags": new_ov})
                changed = True
    return changed


async def sync(account_id: str, stats: Counter | None = None) -> int:
    stats = Counter() if stats is None else stats
    if not enabled():
        return 0
    from sqlalchemy import select
    import vault_cache
    from db.models import Account, VaultItem
    from db.of_writer import immediate_session
    after, count, changed = -1, 0, False
    while True:
        async with immediate_session() as s:
            if await s.scalar(select(Account.id).where(Account.id == account_id)) is None:
                raise ValueError("account_not_found")
            folders, made = await _ensure(s, account_id)
            q = select(VaultItem).where(VaultItem.account_id == account_id, VaultItem.media_id > after)
            items = list((await s.scalars(q.order_by(VaultItem.media_id).limit(BATCH))).all())
            changed = await _place(s, account_id, folders, items, stats) or made or changed
        count += len(items)
        if len(items) < BATCH:
            break
        after = items[-1].media_id
    if changed:
        await vault_cache.invalidate(account_id)
    return count


async def histogram(account_id: str) -> Counter:
    from sqlalchemy import select
    from db.engine import get_session
    from db.models import VaultItem
    hist: Counter = Counter()
    after = -1
    while True:
        async with get_session() as s:
            q = select(VaultItem).where(VaultItem.account_id == account_id, VaultItem.media_id > after)
            items = list((await s.scalars(q.order_by(VaultItem.media_id).limit(BATCH))).all())
            s.expunge_all()
        for item in items:
            v = verdict(item)
            if v:
                hist[v] += 1
        if len(items) < BATCH:
            return hist
        after = items[-1].media_id


async def mirror(account_id: str) -> dict[str, int]:
    out = {"of_added": 0, "of_removed": 0, "failed": 0}
    if not enabled():
        return out
    await _mirror(account_id, out)
    return out


async def _mirror(account_id: str, out: dict[str, int]) -> None:
    from sqlalchemy import select
    import automation_executor as ax
    import vault_cache
    import vault_of_folders as vf
    from db.engine import get_session
    from db.models import VaultFolder, VaultFolderItem
    async with get_session() as s:
        folders = (await s.scalars(select(VaultFolder).where(
            VaultFolder.account_id == account_id, VaultFolder.deleted_at.is_(None),
            VaultFolder.created_by.startswith(MARKER)))).all()
        spec = sorted((f.created_by[len(MARKER):], f.id, f.of_list_id) for f in folders
                      if f.created_by[len(MARKER):] in TIERS)
        rows = (await s.execute(select(VaultFolderItem.folder_id, VaultFolderItem.media_id).where(
            VaultFolderItem.account_id == account_id,
            VaultFolderItem.folder_id.in_([fid for _, fid, _ in spec])))).all()
    members: dict[int, set[int]] = {}
    for fid, mid in rows:
        members.setdefault(fid, set()).add(int(mid))
    try:
        client = await asyncio.to_thread(ax._make_client, account_id)
    except Exception:
        log.warning("vault_u_tiers: no OF client account=%s", account_id, exc_info=True)
        out["failed"] += 1
        return
    live: dict[int, set[int]] = {}
    for name, fid, lid in spec:
        try:
            await _reconcile(client, fid, name, lid, members.get(fid, set()), out, live)
        except Exception:
            log.warning("vault_u_tiers: OF mirror failed account=%s folder=%s", account_id, name, exc_info=True)
            out["failed"] += 1
    if await vf._apply_list_membership(account_id, live) or out["of_added"] or out["of_removed"]:
        await vault_cache.invalidate(account_id)


async def _reconcile(client, fid: int, name: str, lid: int | None, want: set[int],
                     out: dict[str, int], live: dict[int, set[int]]) -> None:
    import vault_of_folders as vf
    from of_client import OFAPIError
    for _ in range(2):
        try:
            have = await vf._read_of_list_members(client, lid) if lid else set()
        except OFAPIError as e:
            if getattr(e.response, "status_code", None) != 404:
                raise
            live[int(lid)] = set()
            lid, have = None, set()
        if not lid:
            lid = await asyncio.shield(vf._create_and_bind(client, fid, name))
        cur = set(have)
        live[int(lid)] = cur
        rebound = None
        for part in vf.chunks(sorted(want - have), OF_CHUNK):
            got = (await vf._push_folder_to_of(client, fid, name, part))["of_list_id"]
            out["of_added"] += len(part)
            await asyncio.sleep(vf._PAGE_SLEEP_S)
            if got != int(lid):
                live[int(lid)] = set()
                rebound = got
                break
            cur |= set(part)
        if rebound:
            lid = rebound
            continue
        for part in vf.chunks(sorted(have - want), OF_CHUNK):
            await asyncio.to_thread(client.remove_media_from_vault_list, int(lid), part)
            out["of_removed"] += len(part)
            cur -= set(part)
            await asyncio.sleep(vf._PAGE_SLEEP_S)
        return
    raise RuntimeError(f"OF list for {name} vanished twice in one run")


async def _accounts() -> list[str]:
    import vault_collect
    return await vault_collect._live_accounts()


def lock_path() -> Path:
    from db.engine import sidecar_path
    return sidecar_path(".vault_u_tiers.lock") or Path(tempfile.gettempdir()) / "vault_u_tiers.lock"


async def run_all(account: str | None = None, *, dry_run: bool = False, do_mirror: bool = False,
                  emit: Any = print) -> int:
    if not enabled():
        emit("vault_u_tiers off: VAULT_U_TIERS is not set")
        return 0
    if not do_mirror or dry_run:
        await _run(account, dry_run, False, emit)
        return 0
    path = lock_path()
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            emit(f"vault_u_tiers busy: another --mirror run holds {path}")
            return 1
        await _run(account, False, True, emit)
    return 0


async def _run(account: str | None, dry_run: bool, do_mirror: bool, emit: Any) -> None:
    for aid in [account] if account else await _accounts():
        if dry_run:
            try:
                h = await histogram(aid)
            except Exception:
                log.exception("vault_u_tiers: dry-run failed account=%s", aid)
                emit(f"vault_u_tiers dry-run account={aid} failed=1")
                continue
            parts = [f"{t}={h[t]}" for t in TIERS] + [f"none={sum(h[r] for r in REASONS)}"]
            emit(f"vault_u_tiers dry-run account={aid} " + " ".join(parts + [f"{r}={h[r]}" for r in REASONS]))
            continue
        stats: Counter = Counter()
        try:
            await sync(aid, stats)
            if do_mirror:
                stats.update(await mirror(aid))
        except Exception:
            log.exception("vault_u_tiers: account failed account=%s", aid)
            stats["failed"] += 1
        line = f"vault_u_tiers account={aid} " + " ".join(
            f"{k}={stats[k]}" for k in ("tagged", "moved", "none", "partner", "of_added", "of_removed", "failed"))
        log.info(line)
        emit(line)


async def after_walk(account_id: str) -> None:
    await _run(account_id, False, False, lambda _line: None)


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m vault_u_tiers",
                                description="Sync U1..U5 tags + folders; --mirror also writes the OF vault lists.")
    p.add_argument("--account", help="one creator only (canary)")
    p.add_argument("--dry-run", action="store_true", help="write nothing; print the U1..U5 histogram")
    p.add_argument("--mirror", action="store_true", help="also mirror U1..U5 to OF vault lists")
    a = p.parse_args()
    raise SystemExit(asyncio.run(run_all(a.account, dry_run=a.dry_run, do_mirror=a.mirror)))


if __name__ == "__main__":
    main()
