from __future__ import annotations

import logging
import random

import relay_cache

log = logging.getLogger("of-relay.automation.pools")

_FOLDER_PHOTOS_NS = "vault_folder_photos"
_FOLDER_PHOTOS_TTL_S = 300.0


def int_list(raw: object) -> list[int]:
    out: list[int] = []
    if isinstance(raw, list):
        for v in raw:
            try:
                out.append(int(v))
            except (TypeError, ValueError):
                continue
    return out


def pos_float(raw: object, *, allow_bool: bool = True) -> float | None:
    if isinstance(raw, (int, float)) and (allow_bool or not isinstance(raw, bool)) and raw > 0:
        return float(raw)
    return None


def of_entity_id(result: object) -> int | None:
    value = result.get("id") if isinstance(result, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        eid = int(value)
    except ValueError:
        return None
    return eid if 0 < eid <= 2**63 - 1 else None


def pick_text(item: dict) -> str:
    texts = item.get("texts")
    if isinstance(texts, list):
        opts = [t.strip() for t in texts if isinstance(t, str) and t.strip()]
        if opts:
            return random.choice(opts)
    return (item.get("text") or "").strip()


def has_media_source(item: dict) -> bool:
    return bool(int_list(item.get("media_files")) or item.get("media_folder_id") is not None)


def _folder_photos(client, folder_id: int, *, account_id: str | None = None) -> list[tuple[int, str]]:
    from contextlib import nullcontext
    fid = int(folder_id)
    aid = str(account_id) if account_id is not None else None
    if aid is not None:
        cached = relay_cache.peek_fresh(_FOLDER_PHOTOS_NS, aid, (fid,))
        if isinstance(cached, list) and cached:
            return list(cached)
    for _ in range(2):
        with (relay_cache.write_fence(_FOLDER_PHOTOS_NS, aid, (fid,))
              if aid is not None else nullcontext()) as fence:
            page = client.vault_media(type="photo", list_id=fid,
                                      limit=48, field="recent", sort="desc")
            items = page.get("list") or page.get("items") or []
            out: list[tuple[int, str]] = []
            for it in items:
                full = ((it.get("files") or {}).get("full") or {})
                url = full.get("url")
                if url and not full.get("drm"):
                    try:
                        out.append((int(it.get("id")), str(url)))
                    except (TypeError, ValueError):
                        continue
            if not out:
                return []
            if aid is not None:
                if not relay_cache.fence_holds(fence):
                    continue
                relay_cache.put(_FOLDER_PHOTOS_NS, aid, (fid,), out,
                                ttl_seconds=_FOLDER_PHOTOS_TTL_S, fence=fence)
            return out
    return []



def pick_media_with_urls(
    item: dict, client=None, *, account_id: str | None = None,
) -> tuple[list[int], dict[int, str]]:
    pool = int_list(item.get("media_files"))
    urls: dict[int, str] = {}
    folder_id = item.get("media_folder_id")
    if folder_id is not None and client is not None:
        try:
            for mid, url in _folder_photos(client, int(folder_id), account_id=account_id):
                urls[mid] = url
                if mid not in pool:
                    pool.append(mid)
        except Exception:
            log.warning("pick_media: folder pull failed folder=%r", folder_id, exc_info=True)
    if not pool:
        return [], urls
    try:
        count = int(item.get("media_count") or 1)
    except (TypeError, ValueError):
        count = 1
    count = max(1, min(count, len(pool)))
    return random.sample(pool, count), urls


def pick_media(item: dict, client=None, *, account_id: str | None = None) -> list[int]:
    return pick_media_with_urls(item, client, account_id=account_id)[0]
