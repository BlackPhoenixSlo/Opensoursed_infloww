from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from agency_context import read_agency_user_id
from auth import assert_account_owned, get_request_user
import cell_mode
import session_stamps
import signed_cookie
from session_stamps import now_ms
from automations import _reserved_scripts as reserved
from db.engine import get_session
from db.models import SavedReply, SavedReplySequence
from db.of_writer import immediate_session
from of_rich_text import of_text, plain_length
import permissions
from infloww_dump import parse_step, sequence_dates
from saved_replies_api import CONDITIONAL_MAX, IDS_MAX, NOTES_MAX, TAG_MAX, sync_sequences, text_reason
from script_links import IN_CHUNK, delete_replies
from xlsx_io import read_xlsx, write_xlsx

router = APIRouter(prefix="/admin/saved-replies", tags=["scripts"])
log = logging.getLogger("of-relay.scripts-import")

NAME_MAX = 64
EXCEL_TEXT_MAX, EXCEL_NOTE_MAX = 1000, 246
SHEET_ROWS_MAX = 1000
COLUMNS = ("name", "text", "note")
_HEADER_ALIASES = {"notes": "note"}
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_UPLOAD = 5 * 1024 * 1024
_MAX_COPY_SOURCES = 5
# Two identical imports/copies at once would both miss the other's new scripts (no unique key) and create them twice.
_BULK_LOCKS: dict[str, asyncio.Lock] = {}


def _key(name: str | None) -> str:
    return (name or "").strip().lower()


def _columns(header: dict[int, str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, h in sorted(header.items()):
        k = h.strip().lower()
        k = _HEADER_ALIASES.get(k, k)
        if k in COLUMNS and k not in found:
            found[k] = i
    return found or {c: i for i, c in enumerate(COLUMNS)}


def _reason(tag: str, name: str, text: str, note: str) -> str | None:
    if not name:
        return "name is required"
    if not plain_length(text):
        return "text is required"
    for label, n, limit in (("name", len(name), NAME_MAX), ("tag", len(tag), TAG_MAX),
                            ("text", plain_length(text), EXCEL_TEXT_MAX), ("note", len(note), EXCEL_NOTE_MAX)):
        if n > limit:
            return f"{label} longer than {limit} characters"
    return None


def parse_workbook(data: bytes) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sheet, rows in read_xlsx(data):
        filled = [(n, r) for n, r in enumerate(rows, start=1) if any(c.strip() for c in r.values())]
        if len(filled) > SHEET_ROWS_MAX + 1:
            raise ValueError(f"Exceeded maximum allowed rows ({SHEET_ROWS_MAX}) in sheet {sheet!r}.")
        if not filled:
            continue
        cols = _columns(filled[0][1])
        for n, r in filled[1:]:
            cell = {c: (r.get(cols[c], "") if c in cols else "").strip() for c in COLUMNS}
            if any(cell.values()):
                out.append({"sheet": sheet, "row": n, **cell})
    return out


@router.get("/import-template")
async def import_template() -> Response:
    data = write_xlsx([list(COLUMNS)], "Tag 1")
    return Response(content=data, media_type=_XLSX,
                    headers={"Content-Disposition": 'attachment; filename="Script Templates.xlsx"'})


@router.post("/import")
async def import_scripts(account_id: str = Query(...), file: UploadFile = File(...)) -> dict[str, Any]:
    assert_account_owned(account_id)
    data = await file.read(_MAX_UPLOAD + 1)
    if len(data) > _MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="the file is larger than 5 MB")
    try:
        rows = parse_workbook(data)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if not rows:
        raise HTTPException(status_code=422, detail="the file holds no scripts")
    failed: list[dict[str, Any]] = []
    added = 0
    async with get_session() as s:
        have = {_key(t) for t in (await s.execute(
            select(SavedReply.title).where(SavedReply.account_id == account_id,
                                           ~reserved.is_reserved(SavedReply.script_id)))).scalars() if t}
        for r in rows:
            tag = r["sheet"].strip()
            text = of_text(r["text"])
            reason = _reason(tag, r["name"], text, r["note"])
            if reason is None and _key(r["name"]) in have:
                reason = "duplicate name"
            if reason:
                failed.append({"sheet": r["sheet"], "row": r["row"], "name": r["name"], "reason": reason})
                continue
            have.add(_key(r["name"]))
            s.add(SavedReply(account_id=account_id, title=r["name"], text=text,
                             tags_json=json.dumps([tag] if tag else []), notes=r["note"] or None))
            added += 1
        await s.commit()
    return {"total": len(rows), "success_count": added, "fail_count": len(failed), "failed": failed}


# `assert_account_owned("")` passes, so an empty id must never reach it.
_AccountId = Annotated[str, Field(min_length=1)]


class _CarriedReply(BaseModel):
    account_id: _AccountId
    title: str | None = None
    text: str
    gif_id: str | None = None
    gif_url: str | None = None
    script_id: str | None = None
    script_step: int | None = None
    tags_json: str | None = None
    notes: str | None = None
    conditional: str | None = None
    price_cents: int | None = 0
    locked_text: bool = False
    has_media: bool = False


class _CarriedSequence(BaseModel):
    account_id: _AccountId
    name: str
    description: str | None = None
    created_by: str | None = None
    position: int | None = None


class _CopyBody(BaseModel):
    from_account_ids: list[_AccountId] = Field(..., min_length=1, max_length=_MAX_COPY_SOURCES)
    to_account_ids: list[_AccountId] = Field(default_factory=list)
    all_creators: bool = False
    ids: list[int] | None = Field(None, max_length=IDS_MAX)
    replies: list[_CarriedReply] | None = None
    sequences: list[_CarriedSequence] = Field(default_factory=list)
    filter_agency: bool = False
    agency_token: str | None = None
    agency_tokens: list[str] | None = None


_COPY_TOKEN_TTL_MS = 15 * 60 * 1000


def _copy_token_secret() -> bytes:
    if cell_mode.cells_on():
        fleet_secret = os.environ.get("FLEET_SECRET", "").strip()
        if fleet_secret:
            return hashlib.sha256(b"copy-token:" + fleet_secret.encode("utf-8")).digest()
    return session_stamps.SESSION_SECRET


def _carry_digest(account_id: str, replies: list[dict[str, Any]], sequences: list[dict[str, Any]]) -> str:
    norm_r = [_CarriedReply.model_validate(r).model_dump() for r in replies if r.get("account_id") == account_id]
    norm_s = [_CarriedSequence.model_validate(m).model_dump() for m in sequences if m.get("account_id") == account_id]
    blob = json.dumps({"a": account_id, "r": norm_r, "s": norm_s}, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def _multi_agency_chatter():
    if get_request_user() is not None:
        return None
    try:
        from chatters import get_request_chatter
    except ImportError:
        return None
    chatter = get_request_chatter()
    return chatter if chatter is not None and len(chatter.owner_user_ids) > 1 else None


async def _require_scripts_route(path: str, account_ids: list[str]) -> None:
    pages = permissions.route_pages(path, "POST")
    if not pages or not account_ids:
        return
    refusal, _ = await permissions.route_refusal(pages, "POST", path, account_ids)
    if refusal is not None:
        raise refusal


def _make_copy_token(chatter_id: str, account_id: str, agency_id: str, digest: str) -> str:
    raw = json.dumps({"c": chatter_id, "a": account_id, "g": agency_id, "h": digest, "t": now_ms()},
                     separators=(",", ":")).encode()
    blob = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return signed_cookie.make(_copy_token_secret(), blob)


def _parse_copy_token(token: str, chatter_id: str) -> tuple[str, str, str] | None:
    fields = signed_cookie.parse(_copy_token_secret(), token, 1)
    if fields is None:
        return None
    try:
        blob = fields[0]
        data = json.loads(base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4)))
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("c") != chatter_id:
        return None
    account_id, agency_id, digest, issued = data.get("a"), data.get("g"), data.get("h"), data.get("t")
    if not (isinstance(account_id, str) and isinstance(agency_id, str)
            and isinstance(digest, str) and isinstance(issued, int)):
        return None
    if abs(now_ms() - issued) > _COPY_TOKEN_TTL_MS:
        return None
    return account_id, agency_id, digest


async def _enforce_same_agency(
    s: Any, from_ids: list[str], targets: list[str], *,
    all_creators: bool, filter_agency: bool, carried: bool, tokens: list[str],
    carried_replies: list[dict[str, Any]] = (), carried_sequences: list[dict[str, Any]] = (),
) -> list[str]:
    chatter = _multi_agency_chatter()
    if chatter is None:
        return targets
    if carried:
        by_acc: dict[str, tuple[str, str]] = {}
        for tok in tokens:
            parsed = _parse_copy_token(tok, chatter.id)
            if parsed is not None:
                by_acc[parsed[0]] = (parsed[1], parsed[2])
        if any(a not in by_acc for a in from_ids):
            raise HTTPException(status_code=403, detail="cannot copy scripts across agencies")
        for a in from_ids:
            want_digest = _carry_digest(a, list(carried_replies), list(carried_sequences))
            if not hmac.compare_digest(by_acc[a][1], want_digest):
                raise HTTPException(status_code=403, detail="cannot copy scripts across agencies")
        src_agencies = {by_acc[a][0] for a in from_ids}
    else:
        src_agencies = {await read_agency_user_id(a, db_session=s) for a in from_ids}
    if len(src_agencies) != 1 or None in src_agencies:
        raise HTTPException(status_code=403, detail="cannot copy scripts across agencies")
    (agency_id,) = src_agencies
    if all_creators or filter_agency:
        same = [t for t in targets if await read_agency_user_id(t, db_session=s) == agency_id]
        if all_creators and not same:
            raise HTTPException(status_code=422, detail="no target creators")
        return same
    for t in targets:
        if await read_agency_user_id(t, db_session=s) != agency_id:
            raise HTTPException(status_code=403, detail="cannot copy scripts across agencies")
    return targets


class _SourceBody(BaseModel):
    account_id: _AccountId
    ids: list[int] | None = Field(None, max_length=IDS_MAX)


async def _copy_sources(s, from_ids: list[str], ids: list[int] | None) -> tuple[list[dict], list[dict]]:
    q = select(SavedReply).where(SavedReply.account_id.in_(from_ids), ~reserved.is_reserved(SavedReply.script_id))
    rows: dict[int, SavedReply] = {}
    if ids is None:
        rows = {r.id: r for r in (await s.execute(q)).scalars()}
    else:
        # In chunks: SQLite's bound-variable cap.
        ids = sorted(set(ids))
        for at in range(0, len(ids), IN_CHUNK):
            rows.update((r.id, r) for r in (await s.execute(
                q.where(SavedReply.id.in_(ids[at:at + IN_CHUNK])))).scalars())
        for acc in from_ids:
            names = sorted({r.script_id for r in rows.values() if r.account_id == acc and r.script_id})
            for at in range(0, len(names), IN_CHUNK):
                rows.update((r.id, r) for r in (await s.execute(q.where(
                    SavedReply.account_id == acc, SavedReply.script_id.in_(names[at:at + IN_CHUNK])))).scalars())
    rank = {acc: i for i, acc in enumerate(from_ids)}
    ordered = sorted(rows.values(), key=lambda r: (rank[r.account_id], r.script_id or "", r.script_step or 0, r.id))
    sources = [{"account_id": r.account_id, "title": r.title, "text": r.text,
                "gif_id": r.gif_id, "gif_url": r.gif_url, "script_id": r.script_id,
                "script_step": r.script_step, "tags_json": r.tags_json, "notes": r.notes,
                "conditional": r.conditional, "price_cents": r.price_cents,
                "locked_text": bool(r.locked_text),
                "has_media": bool(json.loads(r.media_json or "[]"))}
               for r in ordered]
    metas = [{"account_id": m.account_id, "name": m.name, "description": m.description,
              "created_by": m.created_by, "position": m.position}
             for m in (await s.execute(select(SavedReplySequence).where(
                 SavedReplySequence.account_id.in_(from_ids)))).scalars()]
    return sources, metas


@router.post("/copy-source")
async def copy_source(body: _SourceBody = Body(...)) -> dict[str, Any]:
    assert_account_owned(body.account_id)
    await _require_scripts_route("/admin/saved-replies/copy-source", [body.account_id])
    chatter = _multi_agency_chatter()
    async with get_session() as s:
        replies, sequences = await _copy_sources(s, [body.account_id], body.ids)
        token = None
        if chatter is not None:
            agency_id = await read_agency_user_id(body.account_id, db_session=s)
            if agency_id:
                digest = _carry_digest(body.account_id, replies, sequences)
                token = _make_copy_token(chatter.id, body.account_id, agency_id, digest)
    out: dict[str, Any] = {"replies": replies, "sequences": sequences}
    if token is not None:
        out["agency_token"] = token
    return out


async def _land(targets: list[str], sources: list[dict], metas: list[dict]) -> dict[str, int]:
    copied = skipped = media_dropped = 0
    bringer: dict[str, str] = {}
    for src in sources:
        if src["script_id"]:
            bringer.setdefault(src["script_id"], src["account_id"])
    src_metas = {(m["account_id"], m["name"]): m for m in metas}
    for target in targets:
        async with _BULK_LOCKS.setdefault(target, asyncio.Lock()):
            async with immediate_session() as s:
                held = (await s.execute(select(SavedReply).where(
                    SavedReply.account_id == target, ~reserved.is_reserved(SavedReply.script_id)))).scalars().all()
                have = {_key(r.title) if r.title else "\0" + r.text for r in held}
                held_seqs = {r.script_id for r in held if r.script_id}
                meta_names = set((await s.execute(select(SavedReplySequence.name).where(
                    SavedReplySequence.account_id == target))).scalars())
                for src in sources:
                    script_id = src["script_id"]
                    k = _key(src["title"]) if src["title"] else "\0" + src["text"]
                    if script_id:
                        new = script_id not in held_seqs and bringer[script_id] == src["account_id"]
                    else:
                        new = k not in have
                    if not new:
                        skipped += 1
                        continue
                    have.add(k)
                    if src["has_media"]:
                        media_dropped += 1
                    s.add(SavedReply(
                        account_id=target, title=src["title"], text=src["text"],
                        gif_id=src["gif_id"], gif_url=src["gif_url"],
                        script_id=script_id, script_step=src["script_step"],
                        tags_json=src["tags_json"], notes=src["notes"], conditional=src["conditional"],
                        price_cents=0 if src["has_media"] else (src["price_cents"] or 0),
                        locked_text=bool(src.get("locked_text")) and not src["has_media"],
                    ))
                    copied += 1
                    if script_id and script_id not in meta_names:
                        meta_names.add(script_id)
                        sm = src_metas.get((src["account_id"], script_id))
                        if sm is not None:
                            s.add(SavedReplySequence(
                                account_id=target, name=script_id, description=sm["description"],
                                created_by=sm["created_by"], position=sm["position"]))
    return {"copied": copied, "skipped": skipped, "media_dropped": media_dropped}


@router.post("/copy")
async def copy_scripts(body: _CopyBody = Body(...)) -> dict[str, Any]:
    """Share (from a Creator to others) / Import (from others to this Creator).

    A sequence is the unit of a copy: a selected script of a source's sequence brings that whole sequence (every
    step and "N.M" option, in (step, id) order), so a copy never leaves a target a partial sequence. A target that
    already uses the sequence's name keeps its own (its edits and deletions win): the source's is skipped whole.
    Sources sharing a name: the first in `from_account_ids` (the user's pick order) brings it, the others' are
    skipped. A script outside a sequence is skipped when its key (title, case-blind, or "\\0"+text for an untitled
    one) is already there; keys are added mid-run so two sources can't both land. A re-share is a no-op.
    `all_creators` resolves the targets to the owned roster (`owned_account_ids`) less the sources, and is refused
    (422) beside `to_account_ids`; each resolved id still passes `assert_account_owned`.

    Share-to-all is COMMITTED PER TARGET Creator, so a failure part-way leaves the finished targets persisted and a
    re-run is a no-op for them (the UI disables Confirm for the request's life — no task table). Each target is
    read and written under its `_BULK_LOCKS` lock (one at a time, never nested), so two identical copies at once
    can't both miss the other's rows. A copied sequence the target lacks also carries its source's header, once
    (a `SavedReplySequence` on unique (account_id, name); the target's other sequences are not reordered)."""
    from_ids = list(dict.fromkeys(body.from_account_ids))
    if body.all_creators and body.to_account_ids:
        raise HTTPException(status_code=422, detail="all_creators and to_account_ids are exclusive")
    if body.all_creators:
        from accounts_admin_api import owned_account_ids
        targets = [t for t in owned_account_ids() if t not in from_ids]
    else:
        targets = list(dict.fromkeys(body.to_account_ids))
    if not targets:
        raise HTTPException(status_code=422, detail="no target creators")
    carried = body.replies is not None
    if (carried or "sequences" in body.model_fields_set) and not cell_mode.cells_on():
        raise HTTPException(status_code=422, detail="carried replies and sequences require Cells")
    if carried and any(r.account_id not in from_ids for r in [*body.replies, *body.sequences]):
        raise HTTPException(status_code=422, detail="carried replies must come from from_account_ids")
    # Carried: the source Cell checked the actor on copy-source, and this Cell's actor ids hold only its own Creators.
    named = targets if carried else [*from_ids, *targets]
    cell_mode.assert_owned_here(named)
    for acc in set(named):
        assert_account_owned(acc)
    carried_r = [r.model_dump() for r in body.replies] if carried else []
    carried_s = [m.model_dump() for m in body.sequences] if carried else []
    async with get_session() as s:
        tokens = [t for t in [body.agency_token, *(body.agency_tokens or [])] if t]
        targets = await _enforce_same_agency(s, from_ids, targets, all_creators=body.all_creators,
                                             filter_agency=body.filter_agency, carried=carried, tokens=tokens,
                                             carried_replies=carried_r, carried_sequences=carried_s)
        perm_ids = targets if carried else [*from_ids, *targets]
        await _require_scripts_route("/admin/saved-replies/copy", list(dict.fromkeys(perm_ids)))
        if carried:
            sources = [r for r in carried_r if not reserved.is_reserved_name(r["script_id"] or "")]
            metas = [m for m in carried_s if not reserved.is_reserved_name(m["name"])]
        else:
            sources, metas = await _copy_sources(s, from_ids, body.ids)
    return await _land(targets, sources, metas)


@router.get("/overview")
async def saved_replies_overview() -> dict[str, Any]:
    """All-models view (read-only): per owned Creator, each sequence's step count and each
    tag's script count, by SQL GROUP BY only — no script text/bodies loaded.

    Shape: {accounts:[{id, nickname, scripts}], sequences:[{name, per_account:{id:count}}],
    tags:[{name, per_account:{id:count}}]}. A tag is counted once per script that carries it
    (a script in two tags counts in both); generated scripts are excluded, as everywhere
    on this page. Same /admin/saved-replies prefix, so the Scripts Role gate applies; every
    account is resolved through `owned_account_ids`, each owned."""
    from accounts_admin_api import owned_account_ids
    import accounts as account_registry
    import relay_coalesce
    ids = owned_account_ids()
    for aid in ids:
        assert_account_owned(aid)
    accounts = [{"id": aid, "nickname": (account_registry.get_account(aid) or {}).get("nickname")}
                for aid in ids]
    if not ids:
        return {"accounts": accounts, "sequences": [], "tags": []}

    async def _load() -> dict[str, Any]:
        async with get_session() as s:
            seq_rows = (await s.execute(
                select(SavedReply.account_id, SavedReply.script_id, func.count())
                .where(SavedReply.account_id.in_(ids), SavedReply.script_id.is_not(None),
                       ~reserved.is_reserved(SavedReply.script_id))
                .group_by(SavedReply.account_id, SavedReply.script_id))).all()
            tag_rows = (await s.execute(
                select(SavedReply.account_id, SavedReply.tags_json, func.count())
                .where(SavedReply.account_id.in_(ids), ~reserved.is_reserved(SavedReply.script_id))
                .group_by(SavedReply.account_id, SavedReply.tags_json))).all()
        sequences: dict[str, dict[str, int]] = {}
        for aid, name, n in seq_rows:
            sequences.setdefault(name, {})[aid] = n
        tags: dict[str, dict[str, int]] = {}
        scripts: dict[str, int] = {}
        for aid, tags_json, n in tag_rows:
            scripts[aid] = scripts.get(aid, 0) + n
            for t in json.loads(tags_json or "[]"):
                per = tags.setdefault(t, {})
                per[aid] = per.get(aid, 0) + n
        return {"accounts": [{**a, "scripts": scripts.get(a["id"], 0)} for a in accounts],
                "sequences": [{"name": nm, "per_account": per} for nm, per in sorted(sequences.items())],
                "tags": [{"name": nm, "per_account": per} for nm, per in sorted(tags.items())]}

    return await relay_coalesce.coalesce_fresh(("saved_replies_overview", tuple(sorted(ids))), _load)


SEQ_NAME_MAX, BULK_BY_MAX, BULK_DESC_MAX = 64, 128, 6500
BULK_ROWS_MAX = 5000


class _BulkStep(BaseModel):
    step: str | int | float
    text: str | None = None
    notes: str | None = None
    name: str | None = None
    conditional: str | None = None
    price: float | None = None
    tags: list[str] = Field(default_factory=list)


class _BulkSequence(BaseModel):
    name: str
    order: int | None = None
    created_by: str | None = None
    created_on: str | int | float | None = None
    modified_on: str | int | float | None = None
    description: str | None = None
    steps: list[_BulkStep] = Field(default_factory=list)


class _BulkScript(BaseModel):
    name: str | None = None
    text: str | None = None
    notes: str | None = None
    price: float | None = None


class _BulkTag(BaseModel):
    name: str
    order: int | None = None
    scripts: list[_BulkScript] = Field(default_factory=list)


class _BulkBody(BaseModel):
    sequences: list[_BulkSequence] = Field(default_factory=list)
    tags: list[_BulkTag] = Field(default_factory=list)
    mode: Literal["skip", "replace"] = "skip"
    dry_run: bool = False


def _script_reason(name: str, raw: str, text: str, notes: str, price: float | None) -> str | None:
    if (why := text_reason(raw, text)) is not None:
        return why
    for label, n, limit in (("name", len(name), NAME_MAX), ("notes", len(notes), NOTES_MAX)):
        if n > limit:
            return f"{label} longer than {limit} characters"
    if price is not None and price < 0:
        return "price below 0"
    return None


def _parse_sequence(q: _BulkSequence) -> tuple[str | None, list[tuple[int, _BulkStep, str]]]:
    name = q.name.strip()
    why = None
    if not name:
        why = "name is required"
    elif len(name) > SEQ_NAME_MAX:
        why = f"name longer than {SEQ_NAME_MAX} characters"
    elif reserved.is_reserved_name(name):
        why = f"name is reserved ({reserved.PREFIX} and digits only names a generated sequence)"
    elif len(q.created_by or "") > BULK_BY_MAX or len(q.description or "") > BULK_DESC_MAX:
        why = "created_by or description too long"
    elif not q.steps:
        why = "no steps"
    if why:
        return why, []
    steps: dict[tuple[int, int], tuple[_BulkStep, str]] = {}
    for st in q.steps:
        at = parse_step(st.step)
        if at is None:
            return f"step {st.step!r}: must be N or N.M with N >= 1", []
        if at in steps:
            return f"step {st.step!r}: twice", []
        raw = st.text or ""
        text = of_text(raw)
        why = _script_reason((st.name or "").strip(), raw, text, (st.notes or "").strip(), st.price)
        if why is None and len((st.conditional or "").strip()) > CONDITIONAL_MAX:
            why = f"conditional longer than {CONDITIONAL_MAX} characters"
        if why is None and any(len(t.strip()) > TAG_MAX for t in st.tags):
            why = f"tag name longer than {TAG_MAX} characters"
        if why:
            return f"step {st.step}: {why}", []
        steps[at] = (st, text)
    return None, [(at[0], st, text) for at, (st, text) in sorted(steps.items())]


def _tag_script_reason(tag: str, name: str, raw: str, text: str, notes: str, price: float | None) -> str | None:
    if len(tag) > TAG_MAX:
        return f"tag name longer than {TAG_MAX} characters"
    if not name and not text.strip():
        return "name and text are empty"
    return _script_reason(name, raw, text, notes, price)


@router.post("/bulk")
async def bulk_import(account_id: str = Query(...), body: _BulkBody = Body(...)) -> dict[str, Any]:
    """One chunk of an Infloww library into one Creator, in one transaction, ownership checked once.

    A sequence is created whole (its meta row in `saved_reply_sequences`: position = `order`, Created by,
    description, dates; one script per step, `script_step` = N of "N" / "N.M", options in M order) or not at
    all: any bad step fails the whole sequence with the reason. One whose name the Creator already uses
    (some script carries it) is `skip`ped untouched, or with `replace` its scripts are deleted and the
    payload's put in their place (meta updated). A tag's script is matched on (name, case-blind; text): a
    script that exists already (a sequence step included) gets the tag added, else it is created; so a
    re-run creates nothing, except a tag script whose name or text was edited in the app since: no match,
    so it is created again beside the edited one (the dump has no script id to match on). A tag named ""
    holds untagged scripts: created with no tag, an existing match is skipped. Media is not importable (never in the payload); price is kept. `dry_run` counts
    and rolls back. Same Role gate as the Excel import (the Scripts page's `/admin/saved-replies/`); `replace`
    also needs the Delete scripts permission."""
    assert_account_owned(account_id)
    if body.mode == "replace":
        # Replace deletes a sequence's scripts: needs the Delete scripts permission, which the route pattern cannot see.
        await permissions.require_action("delete-script", account_id)
    rows_in = sum(len(q.steps) for q in body.sequences) + sum(len(t.scripts) for t in body.tags)
    if rows_in > BULK_ROWS_MAX:
        raise HTTPException(status_code=413, detail=f"more than {BULK_ROWS_MAX} scripts in one request")
    async with _BULK_LOCKS.setdefault(account_id, asyncio.Lock()):
        return await _bulk_import(account_id, body)


async def _bulk_import(account_id: str, body: _BulkBody) -> dict[str, Any]:
    seq = {"total": len(body.sequences), "created": 0, "skipped": 0, "replaced": 0, "failed": 0}
    steps = {"total": sum(len(q.steps) for q in body.sequences), "created": 0, "deleted": 0}
    tagged = {"total": sum(len(t.scripts) for t in body.tags), "created": 0, "tagged": 0, "skipped": 0,
              "failed": 0}
    skipped_names: list[str] = []
    failed: list[dict[str, Any]] = []
    now = datetime.utcnow()
    ready: list[tuple[_BulkSequence, str, list]] = []
    in_payload: set[str] = set()
    for q in body.sequences:
        name = q.name.strip()
        why, parsed = _parse_sequence(q)
        if why is None and name in in_payload:
            why = "name twice in this request"
        if why:
            seq["failed"] += 1
            failed.append({"kind": "sequence", "name": name, "reason": why})
            continue
        in_payload.add(name)
        ready.append((q, name, parsed))
    tag_ready: list[tuple[str, _BulkScript, str, str, str]] = []
    for t in body.tags:
        tag = t.name.strip()
        for sc in t.scripts:
            name, text, notes = (sc.name or "").strip(), of_text(sc.text or ""), (sc.notes or "").strip()
            why = _tag_script_reason(tag, name, sc.text or "", text, notes, sc.price)
            if why:
                tagged["failed"] += 1
                failed.append({"kind": "tag_script", "tag": tag, "name": name, "reason": why})
                continue
            tag_ready.append((tag, sc, name, text, notes))
    session = immediate_session if body.mode == "replace" and ready else get_session
    async with session() as s:
        dry_run = await s.begin_nested() if body.dry_run else None
        have = set((await s.execute(select(SavedReply.script_id).where(
            SavedReply.account_id == account_id, SavedReply.script_id.is_not(None)).distinct())).scalars())
        metas = {m.name: m for m in (await s.execute(select(SavedReplySequence).where(
            SavedReplySequence.account_id == account_id))).scalars()}
        for q, name, parsed in ready:
            if name in have and body.mode == "skip":
                seq["skipped"] += 1
                skipped_names.append(name)
                continue
            if name in have:
                steps["deleted"] += await delete_replies(s, account_id, SavedReply.script_id == name)
                seq["replaced"] += 1
            else:
                seq["created"] += 1
            created, modified = sequence_dates(q.created_on, q.modified_on, now)
            meta = metas.get(name)
            if meta is None:
                meta = metas[name] = SavedReplySequence(account_id=account_id, name=name)
                s.add(meta)
            meta.position, meta.created_by = q.order, (q.created_by or "").strip() or None
            meta.description = (q.description or "").strip() or None
            meta.created_at, meta.updated_at = created, modified
            for n, st, text in parsed:
                s.add(SavedReply(
                    account_id=account_id, title=(st.name or "").strip() or None, text=text,
                    price_cents=int(round((st.price or 0) * 100)), script_id=name, script_step=n,
                    tags_json=json.dumps(list(dict.fromkeys(t.strip() for t in st.tags if t.strip()))),
                    notes=(st.notes or "").strip() or None,
                    conditional=(st.conditional or "").strip() or None,
                    created_at=created, updated_at=modified,
                ))
                steps["created"] += 1
            have.add(name)
        await s.flush()
        index: dict[tuple[str, str], SavedReply] = {}
        for row in (await s.execute(
                select(SavedReply)
                .where(SavedReply.account_id == account_id, ~reserved.is_reserved(SavedReply.script_id))
                .order_by(SavedReply.id))).scalars():
            index.setdefault((_key(row.title), row.text), row)
        for tag, sc, name, text, notes in tag_ready:
            row = index.get((_key(name), text))
            if row is not None:
                tags = json.loads(row.tags_json or "[]")
                if not tag or tag in tags:
                    tagged["skipped"] += 1
                else:
                    row.tags_json = json.dumps([*tags, tag])
                    tagged["tagged"] += 1
                continue
            row = index[(_key(name), text)] = SavedReply(
                account_id=account_id, title=name or None, text=text,
                price_cents=int(round((sc.price or 0) * 100)), tags_json=json.dumps([tag] if tag else []),
                notes=notes or None)
            s.add(row)
            tagged["created"] += 1
        await sync_sequences(s, account_id)
        if dry_run is not None:
            await dry_run.rollback()
    return {"dry_run": body.dry_run, "mode": body.mode, "sequences": seq, "steps": steps,
            "tag_scripts": tagged, "skipped": skipped_names, "failed": failed}
