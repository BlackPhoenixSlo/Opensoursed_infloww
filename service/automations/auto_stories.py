from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

import automation_executor as ax
import send_ops
import media_cotag
import platforms
from automation_registry import register
from db.engine import get_session
from db.models import ScheduledJob
from job_queue import send_anchor
from ._common import bool_knob
from automations._pools import has_media_source, pick_media_with_urls

log = logging.getLogger("of-relay.automation.auto_stories")

# The vault dupe is hash-findable only after OF finishes transcoding the upload.
_HIDE_DELAY_MINUTES = 15
_KIND, _TARGET = "story", "story"
_MAX_STORIES_PER_RUN = 50


def _pos_float(raw: object) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return float(raw)
    return None


def _pos_int(raw: object, default: int) -> int:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw >= 1:
        return int(raw)
    return default


def _story_id(result: object) -> int | None:
    value = result.get("id") if isinstance(result, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        sid = int(value)
    except ValueError:
        return None
    return sid if 0 < sid <= 2**63 - 1 else None


def _checked_story(result: object, mid: int):
    if not send_ops.cells():
        return result
    send_ops.require_id(result, "create_story")
    if isinstance(result, dict) and "story" in result:
        return {**result, "vault_id": mid}
    return {"story": result, "vault_id": mid}


def _posted_at(story: object, fallback: datetime) -> datetime:
    raw = story.get("createdAt") if isinstance(story, dict) else None
    if not isinstance(raw, str) or not raw:
        return fallback
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return fallback
    return dt.replace(tzinfo=None) if dt.tzinfo is None else dt.astimezone(timezone.utc).replace(tzinfo=None)


async def _load_cleanup_payloads(account_id: str) -> list[dict]:
    async with get_session() as s:
        raws = (await s.execute(
            select(ScheduledJob.payload_json).where(
                ScheduledJob.account_id == str(account_id),
                ScheduledJob.kind == "unsend_messages",
            )
        )).scalars().all()
    docs: list[dict] = []
    for raw in raws:
        try:
            doc = json.loads(raw or "{}")
        except ValueError:
            continue
        if isinstance(doc, dict):
            docs.append(doc)
    return docs


async def _cleanup_scheduled(
    account_id: str, story_id: int | None, hide_tgt: dict | None, *,
    story_op: str | None = None, hours_to_live: float | None = None,
    existing: list[dict] | None = None,
) -> bool:
    if story_id is None and hide_tgt is None and story_op is None:
        return False
    docs = existing if existing is not None else await _load_cleanup_payloads(account_id)
    for doc in docs:
        if story_op is not None and doc.get("story_op") == story_op:
            return True
        targets = doc.get("targets") or []
        if hours_to_live and story_id is not None:
            if any(isinstance(t, dict) and t.get("story_id") == int(story_id) for t in targets):
                return True
        elif hide_tgt is not None and doc.get("story_op") is None:
            if (not any(isinstance(t, dict) and t.get("story_id") is not None for t in targets)
                    and any(isinstance(t, dict) and t.get("hide_upload") == hide_tgt["hide_upload"] for t in targets)):
                return True
    return False


# create_story rejects a bare vault id: resolve to the full-res non-DRM CDN url, skip urlless/DRM items.
def _photo_url(client, media_id: int) -> str | None:
    try:
        it = client.vault_media_by_id(int(media_id))
    except Exception:
        log.warning("auto_stories: vault_media_by_id failed id=%r", media_id, exc_info=True)
        return None
    full = ((it.get("files") or {}).get("full") or {}) if isinstance(it, dict) else {}
    url = full.get("url")
    if url and not full.get("drm"):
        return url
    return None


async def _record_story(
    account_id: str, mid: int | None, result: object, *,
    remove_dupe: bool, hours_to_live: float | None, now: datetime,
    employee_id: int | None, replayed: bool,
    story_op: str | None = None, existing_cleanups: list[dict] | None = None,
) -> dict:
    if isinstance(result, dict) and "story" in result:
        story = result.get("story")
        upload = result.get("upload") or {}
        if mid is None and result.get("vault_id") is not None:
            mid = int(result["vault_id"])
    else:
        story, upload = result, {}
    if send_ops.is_reconciled(story):
        entry: dict = {"vault_id": mid, "story_id": None, "reconciled": True}
        if hours_to_live:
            entry["delete_skipped"] = "story_id_unknown"
        return entry
    story_id = _story_id(story) if send_ops.cells() else (story.get("id") if isinstance(story, dict) else None)
    entry = {"vault_id": mid, "story_id": story_id}

    hide_tgt = None
    if remove_dupe and mid is not None and upload.get("md5") and upload.get("size"):
        hide_tgt = {"hide_upload": {
            "md5": upload["md5"],
            "size": int(upload["size"]),
            # the source id is excluded so the original is never hidden.
            "exclude_ids": [int(mid)],
        }}

    if replayed and await _cleanup_scheduled(
        account_id, story_id, hide_tgt,
        story_op=story_op, hours_to_live=hours_to_live, existing=existing_cleanups,
    ):
        return entry
    base_at = _posted_at(story, now) if replayed else now
    extra = {"story_op": story_op} if story_op is not None else {}
    if story_id and hours_to_live:
        delete_at = base_at + timedelta(hours=hours_to_live)
        targets: list[dict] = [{"story_id": int(story_id)}]
        if hide_tgt:
            targets.append(hide_tgt)
        job_payload = {"targets": targets, **extra}
        entry["delete_job_id"] = await ax.enqueue_job(
            account_id, "unsend_messages",
            payload=job_payload,
            run_at=delete_at,
            created_by_employee_id=employee_id,
        )
        if existing_cleanups is not None:
            existing_cleanups.append(job_payload)
        entry["delete_at"] = delete_at.isoformat() + "Z"
    elif hide_tgt:
        hide_at = base_at + timedelta(minutes=_HIDE_DELAY_MINUTES)
        job_payload = {"targets": [hide_tgt], **extra}
        entry["hide_job_id"] = await ax.enqueue_job(
            account_id, "unsend_messages",
            payload=job_payload,
            run_at=hide_at,
            created_by_employee_id=employee_id,
        )
        if existing_cleanups is not None:
            existing_cleanups.append(job_payload)
        entry["hide_at"] = hide_at.isoformat() + "Z"
    return entry


def _saved_vault_id(sent: send_ops.Sent | None, meta: dict | None) -> int | None:
    if sent is not None and isinstance(sent.result, dict) and sent.result.get("vault_id") is not None:
        return int(sent.result["vault_id"])
    if isinstance(meta, dict) and meta.get("vault_id") is not None:
        return int(meta["vault_id"])
    return None


@register("auto_stories")
async def run(account_id: str, payload: dict, *, run_id: int) -> dict:
    """Post `per_run` random stories from a media POOL, scheduling each delete.

    The pool mirrors auto_posts: explicit `media_files` ids ∪ a vault folder,
    with `media_count` (falls back to `per_run`) sampled per fire. The legacy
    single-folder shape (`folder_id`) still works — it maps onto the pool's
    `media_folder_id`."""
    if reason := platforms.lacks_reason(account_id, "post_story_from_url"):
        return {"status": "skipped", "reason": reason}
    payload = payload or {}

    folder_id = payload.get("media_folder_id")
    if folder_id is None:
        folder_id = payload.get("folder_id")
    try:
        folder_id = int(folder_id) if folder_id is not None else None
    except (TypeError, ValueError):
        folder_id = None

    per_run = _pos_int(payload.get("per_run"), 1)
    count = _pos_int(payload.get("media_count"), 0) or per_run
    if send_ops.cells():
        count = min(count, _MAX_STORIES_PER_RUN)
    hours_to_live = _pos_float(payload.get("hours_to_live"))
    watermark_text = payload.get("watermark_text") or None
    remove_dupe = bool_knob(payload, "remove_vault_dupe", True)

    pool_spec = {
        "media_files": payload.get("media_files"),
        "media_folder_id": folder_id,
        "media_count": count,
    }
    if not has_media_source(pool_spec):
        return {"status": "skipped", "reason": "no_media_source"}

    dry_run = payload.get("dry_run")
    anchor = send_anchor(payload)
    in_cells = send_ops.cells()
    saved: list[send_ops.Sent | None] = []
    saved_meta: list[dict | None] = []
    if not dry_run and in_cells:
        saved = await asyncio.to_thread(
            send_ops.completed_automated_parts, account_id, _KIND, _TARGET, anchor, count, body=payload)
        if any(s is not None and send_ops.is_reconciled(s.result) for s in saved):
            saved_meta = await asyncio.to_thread(
                send_ops.automated_part_meta, account_id, _KIND, _TARGET, anchor, count, body=payload)
        else:
            saved_meta = [None] * len(saved)

    def _op_for(part: int) -> str | None:
        return send_ops.automated_op_id(account_id, _KIND, _TARGET, anchor, part=part) if in_cells and anchor else None

    employee_id = None
    now = datetime.utcnow()
    entries: dict[int, dict] = {}
    existing_cleanups: list[dict] | None = None
    if any(s is not None for s in saved):
        try:
            from employees import get_automation_employee_id
            employee_id = await get_automation_employee_id()
        except Exception:
            log.debug("automation employee lookup failed; attribution NULL", exc_info=True)
        existing_cleanups = await _load_cleanup_payloads(account_id)
        for idx, s in enumerate(saved):
            if s is None:
                continue
            mid = _saved_vault_id(s, saved_meta[idx] if idx < len(saved_meta) else None)
            entries[idx] = await _record_story(
                account_id, mid, s.result, remove_dupe=remove_dupe,
                hours_to_live=hours_to_live, now=now, employee_id=employee_id, replayed=True,
                story_op=_op_for(idx), existing_cleanups=existing_cleanups,
            )

    if saved and all(s is not None for s in saved):
        posted = [entries[i] for i in sorted(entries)]
        return {
            "status": "ok",
            "folder_id": folder_id,
            "posted": len(posted),
            "failed": 0,
            "stories": posted,
            "hours_to_live": hours_to_live,
            **({"reconciled": True} if any(e.get("reconciled") for e in posted) else {}),
        }

    if not dry_run and in_cells and any(s is None for s in saved):
        await asyncio.to_thread(send_ops.preflight_automated, account_id, _KIND, _TARGET)

    client = await asyncio.to_thread(ax._make_client, account_id)

    picked_ids, folder_urls = await asyncio.to_thread(
        pick_media_with_urls, pool_spec, client, account_id=account_id)
    resolved: list[tuple[int, str, bool]] = []
    for mid in picked_ids:
        cached_url = folder_urls.get(mid)
        url = cached_url or await asyncio.to_thread(_photo_url, client, mid)
        if url:
            resolved.append((mid, url, bool(cached_url)))
    if not resolved:
        if entries:
            posted = [entries[i] for i in sorted(entries)]
            return {
                "status": "ok",
                "folder_id": folder_id,
                "posted": len(posted),
                "failed": 0,
                "stories": posted,
                "hours_to_live": hours_to_live,
                **({"reconciled": True} if any(e.get("reconciled") for e in posted) else {}),
            }
        return {"status": "skipped", "reason": "no_usable_photos",
                "folder_id": folder_id}

    if dry_run:
        return {
            "dry_run": True, "folder_id": folder_id,
            "would_post": [mid for mid, _, _ in resolved],
            "remove_vault_dupe": remove_dupe,
            "posted": 0,
        }

    if employee_id is None and not entries:
        try:
            from employees import get_automation_employee_id
            employee_id = await get_automation_employee_id()
        except Exception:
            log.debug("automation employee lookup failed; attribution NULL", exc_info=True)

    failed = 0
    stopped = None
    holding = False
    posted_mids = {
        mid
        for idx, s in enumerate(saved)
        if (mid := _saved_vault_id(s, saved_meta[idx] if idx < len(saved_meta) else None)) is not None
    }
    remaining = iter(item for item in resolved if item[0] not in posted_mids)
    limit = min(len(saved), count) if saved else len(resolved)
    try:
        for idx in range(limit):
            if idx in entries:
                continue
            picked = next(remaining, None)
            if picked is None:
                break
            mid, url, from_cache = picked
            if not ax.begin_send():
                if not entries and not failed:
                    raise send_ops.SendRefused(503, "draining")
                stopped = "draining"
                break
            holding = True
            # of_client can't auto-tag a story (OF re-uploads, no vault id in the body), so the release-form mention is decided here.
            mention = media_cotag.story_mention(account_id, [mid])
            replayed = False

            def _post(u: str, *, _idx: int = idx, _mid: int = mid, _mention: str | None = mention):
                kw: dict = {"watermark_text": watermark_text, "mention": _mention, "return_upload": remove_dupe}
                if in_cells:
                    def _replay(stored):
                        nonlocal replayed
                        replayed = True
                        return stored
                    kw["gate"] = lambda thunk: send_ops.automated_sync(
                        account_id, _KIND, _TARGET, anchor, lambda: _checked_story(thunk(), _mid),
                        part=_idx, body=payload, revive=_replay, meta={"vault_id": _mid},
                    )
                return client.post_story_from_url(u, **kw)

            try:
                result = await asyncio.to_thread(_post, url)
            except Exception as e:  # noqa: BLE001 — one bad pick shouldn't strand the rest
                if in_cells and any(send_ops.outcome(e)):
                    raise
                from of_client import OFAPIError
                retry_ok = False
                if (from_cache and isinstance(e, OFAPIError)
                        and str(e).startswith(("download failed:", "download empty"))):
                    import relay_cache
                    relay_cache.invalidate("vault_folder_photos", str(account_id))
                    fresh_url = await asyncio.to_thread(_photo_url, client, mid)
                    if fresh_url:
                        try:
                            result = await asyncio.to_thread(_post, fresh_url)
                            retry_ok = True
                        except Exception as e2:  # noqa: BLE001
                            if in_cells and any(send_ops.outcome(e2)):
                                raise
                            e = e2
                if not retry_ok:
                    failed += 1
                    log.warning("auto_stories: post failed vault=%s: %s", mid, e)
                    ax.end_send()
                    holding = False
                    continue
            if replayed and existing_cleanups is None:
                existing_cleanups = await _load_cleanup_payloads(account_id)
            entries[idx] = await _record_story(
                account_id, mid, result, remove_dupe=remove_dupe,
                hours_to_live=hours_to_live, now=now, employee_id=employee_id, replayed=replayed,
                story_op=_op_for(idx), existing_cleanups=existing_cleanups,
            )
            ax.end_send()
            holding = False

    finally:
        if holding:
            ax.end_send()

    posted = [entries[i] for i in sorted(entries)]

    return {
        "status": "ok" if posted else "error",
        "folder_id": folder_id,
        "posted": len(posted),
        "failed": failed,
        "stories": posted,
        "hours_to_live": hours_to_live,
        **({"reconciled": True} if any(e.get("reconciled") for e in posted) else {}),
        **({"stopped": stopped, "left": len(resolved) - len(posted) - failed} if stopped else {}),
    }
