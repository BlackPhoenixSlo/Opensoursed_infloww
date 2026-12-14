from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterable
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, StringConstraints

from agency_copy import caller, db_path
from cell_mode import read_placement
from creator_reservations import CALL_TIMEOUT_S, _immediate
from platform_metadata import ADMITTED_PLATFORMS

router = APIRouter()
Binding = tuple[str, str, str]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


IDENTITY_VERSION = 2


class Update(BaseModel):
    phase: Literal["prepare", "commit"]
    current: set[tuple[Digest, str, str]]
    added: set[tuple[Digest, str, str]] = frozenset()
    revision: str | None = None
    report_conflicts: bool = False
    identity_version: int = 1


def install(path: str) -> None:
    with _immediate(path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS proxy_binding_inventory ("
                   "identity TEXT NOT NULL, platform TEXT NOT NULL, account_id TEXT NOT NULL, cell TEXT NOT NULL,"
                   "PRIMARY KEY (identity, platform, account_id, cell))")
        db.execute("CREATE TABLE IF NOT EXISTS proxy_binding_cells ("
                   "cell TEXT PRIMARY KEY, generation INTEGER, revision TEXT, version INTEGER NOT NULL DEFAULT 1)")
        cols = {row[1] for row in db.execute("PRAGMA table_info(proxy_binding_cells)")}
        if "version" not in cols:
            db.execute("ALTER TABLE proxy_binding_cells ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        db.commit()


def seed_legacy(path: str, cell: str, bindings: Iterable[Binding], *, identity_version: int = IDENTITY_VERSION) -> int:
    install(path)
    rows = [(identity, platform, aid, cell) for identity, platform, aid in sorted(set(bindings))]
    with _immediate(path) as db:
        db.execute("DELETE FROM proxy_binding_inventory WHERE cell = ?", (cell,))
        db.executemany("INSERT OR IGNORE INTO proxy_binding_inventory VALUES (?, ?, ?, ?)", rows)
        db.execute("INSERT INTO proxy_binding_cells (cell, generation, revision, version) VALUES (?, 0, NULL, ?)"
                   " ON CONFLICT(cell) DO UPDATE SET generation = COALESCE(proxy_binding_cells.generation, 0),"
                   " revision = NULL, version = excluded.version",
                   (cell, identity_version))
        db.commit()
    return len(rows)


def _owned(db, cell: str, placement: dict, binding: Binding, *, new: bool = False) -> bool:
    _, platform, aid = binding
    if platform not in ADMITTED_PLATFORMS or not aid:
        return False
    owner = placement["accounts"].get(f"{platform}:{aid}")
    if owner is not None:
        return owner == cell
    return placement.get("intake") == cell and db.execute(
        "SELECT 1 FROM creator_reservations WHERE platform = ? AND account_id = ? AND cell = ?"
        " AND (NOT ? OR state = 'active' OR expires_at > ?)",
        (platform, aid, cell, new, time.time()),
    ).fetchone() is not None


def update(path: str, cell: str, body: Update) -> dict:
    with _immediate(path) as db:
        try:
            placement = read_placement()
        except (OSError, ValueError):
            raise HTTPException(503, "proxy_binding_inventory_pending") from None
        generation = placement["generation"]
        active = {sid for sid, spec in placement["cells"].items()
                  if spec["role"] == "data" and not spec.get("legacy")}
        if cell not in active:
            raise HTTPException(403, "proxy_binding_not_owned")
        current = {row for row in body.current if _owned(db, cell, placement, row)}
        held = set(db.execute("SELECT identity, platform, account_id FROM proxy_binding_inventory WHERE cell = ?",
                              (cell,)))
        if body.phase == "commit":
            ready = db.execute("SELECT revision FROM proxy_binding_cells WHERE cell = ?", (cell,)).fetchone()
            if (not body.revision or not body.revision.startswith(f"{generation}:")
                    or ready != (body.revision,) or not current <= held):
                raise HTTPException(409, "proxy_binding_snapshot_changed")
            db.executemany("DELETE FROM proxy_binding_inventory WHERE identity = ? AND platform = ?"
                           " AND account_id = ? AND cell = ?", [(*row, cell) for row in held - current])
            db.execute("UPDATE proxy_binding_cells SET generation = ?, revision = NULL, version = ? WHERE cell = ?",
                       (generation, body.identity_version, cell))
            db.commit()
            return {}
        if any(not _owned(db, cell, placement, row, new=True) for row in body.added):
            raise HTTPException(403, "proxy_binding_not_owned")
        if body.added:
            ready = {row[0] for row in db.execute(
                "SELECT cell FROM proxy_binding_cells WHERE generation = ? AND version = ?",
                (generation, body.identity_version))}
            if active - ready - {cell}:
                raise HTTPException(503, "proxy_binding_inventory_pending")
            legacy_owners = {sid for sid, spec in placement["cells"].items()
                             if spec["role"] == "data" and spec.get("legacy")
                             and sid in placement["accounts"].values()}
            if legacy_owners:
                reported = {row[0] for row in db.execute(
                    "SELECT cell FROM proxy_binding_cells WHERE generation IS NOT NULL")}
                if legacy_owners - reported:
                    raise HTTPException(503, "proxy_binding_inventory_pending")
        db.executemany("INSERT OR IGNORE INTO proxy_binding_inventory VALUES (?, ?, ?, ?)",
                       [(*row, cell) for row in current])
        conflicts = set()
        for identity, platform, aid in sorted(body.added):
            holders = db.execute("SELECT account_id, cell FROM proxy_binding_inventory"
                                 " WHERE identity = ? AND platform = ? AND account_id != ?", (identity, platform, aid))
            # Active Cells can have prepared claims that have yet to reach their local registry.
            if any(holder in active or _owned(db, holder, placement, (identity, platform, account_id))
                   or (account_id == "" and placement["cells"].get(holder, {}).get("legacy")
                       and any(owner == holder and key.startswith(f"{platform}:")
                               for key, owner in placement["accounts"].items()))
                   for account_id, holder in holders):
                if not body.report_conflicts:
                    raise HTTPException(409, "proxy_binding_conflict")
                conflicts.add((identity, platform))
                continue
            db.execute("INSERT OR IGNORE INTO proxy_binding_inventory VALUES (?, ?, ?, ?)",
                       (identity, platform, aid, cell))
        if conflicts:
            return {"conflicts": sorted(conflicts)}
        revision = f"{generation}:{uuid.uuid4().hex}"
        db.execute("INSERT INTO proxy_binding_cells (cell, generation, revision, version) VALUES (?, NULL, ?, ?)"
                   " ON CONFLICT(cell) DO UPDATE SET revision = excluded.revision, version = excluded.version",
                   (cell, revision, body.identity_version))
        db.commit()
        return {"revision": revision}


@router.post("/fleet/proxy-bindings")
def take_proxy_bindings(body: Update, authorization: Annotated[str | None, Header()] = None) -> dict:
    cell = caller(authorization)
    if cell is None:
        raise HTTPException(403, "proxy_binding_not_owned")
    from db.engine import sync_database_url

    return update(db_path(sync_database_url()), cell, body)


def send(phase: Literal["prepare", "commit"], current: set[Binding], added: set[Binding] | frozenset[Binding] = frozenset(),
         revision: str | None = None, *, report_conflicts: bool = False) -> dict:
    url = os.environ.get("OI_CELL_CONTROL_URL", "").rstrip("/")
    if not url:
        raise HTTPException(503, "proxy_binding_control_unavailable")
    try:
        response = httpx.post(f"{url}/fleet/proxy-bindings", timeout=CALL_TIMEOUT_S,
                              headers={"Authorization": f"Bearer {os.environ.get('OI_CELL_COPY_KEY', '')}"},
                              json={"phase": phase, "current": sorted(current), "added": sorted(added),
                                    "revision": revision, "report_conflicts": report_conflicts,
                                    "identity_version": IDENTITY_VERSION})
    except httpx.HTTPError:
        raise HTTPException(503, "proxy_binding_control_unavailable") from None
    if response.status_code == 409:
        raise HTTPException(409, "proxy_binding_conflict")
    if response.status_code == 403:
        raise HTTPException(403, "proxy_binding_not_owned")
    if response.status_code != 200:
        raise HTTPException(503, "proxy_binding_control_unavailable")
    return response.json()
