#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import automation_executor as ax  # noqa: E402
import automations.auto_stories  # noqa: E402,F401
from automation_executor import run_once  # noqa: E402
from automations._pools import pick_media  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account  # noqa: E402
import relay_cache  # noqa: E402


def _photo(mid: int) -> dict:
    return {"id": mid, "type": "photo", "files": {"full": {"url": f"https://cdn/{mid}.jpg"}}}


class _CountingVaultOF:
    def __init__(self, photos: list[dict]):
        self.user_id = "999"
        self._photos = photos
        self._by_id = {int(p["id"]): p for p in photos}
        self.vault_media_calls = 0
        self.by_id_calls = 0
        self.posted_urls: list[str] = []
        self._next = 900000

    def vault_media(self, **kw):
        self.vault_media_calls += 1
        return {"list": self._photos}

    def vault_media_by_id(self, media_id):
        self.by_id_calls += 1
        return self._by_id.get(int(media_id)) or _photo(int(media_id))

    def post_story_from_url(self, url, *, return_upload=False, **kw):
        self._next += 1
        self.posted_urls.append(url)
        story = {"id": self._next, "isReady": False}
        return {"story": story, "upload": {}} if return_upload else story


async def _seed(aid: str) -> None:
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))


async def case_auto_stories_skips_by_id_and_caches_folder_pull():
    relay_cache._cache.clear()
    aid = "nau_as_reuse"
    await _seed(aid)
    fake = _CountingVaultOF([_photo(101), _photo(102), _photo(103), _photo(104)])
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    r1 = await run_once(aid, "auto_stories", payload={"folder_id": 42, "per_run": 3, "remove_vault_dupe": False})
    assert r1["status"] == "ok" and r1["posted"] == 3, r1
    assert len(fake.posted_urls) == 3 and all(u.startswith("https://cdn/") for u in fake.posted_urls)
    assert fake.vault_media_calls == 1, f"expected 1 vault_media call, got {fake.vault_media_calls}"
    assert fake.by_id_calls == 0, f"expected 0 vault_media_by_id calls, got {fake.by_id_calls}"

    r2 = await run_once(aid, "auto_stories", payload={"folder_id": 42, "per_run": 2, "remove_vault_dupe": False})
    assert r2["status"] == "ok" and r2["posted"] == 2, r2
    assert fake.vault_media_calls == 1, f"expected cached folder pull (1 total), got {fake.vault_media_calls}"
    assert fake.by_id_calls == 0, fake.by_id_calls


async def case_explicit_media_files_still_resolve_via_by_id():
    relay_cache._cache.clear()
    aid = "nau_as_explicit"
    await _seed(aid)
    fake = _CountingVaultOF([_photo(201), _photo(202)])
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    r = await run_once(aid, "auto_stories", payload={"media_files": [201, 202], "per_run": 2, "remove_vault_dupe": False})
    assert r["status"] == "ok" and r["posted"] == 2, r
    assert fake.vault_media_calls == 0 and fake.by_id_calls == 2, (fake.vault_media_calls, fake.by_id_calls)


async def case_pick_media_shares_folder_cache_across_callers():
    relay_cache._cache.clear()
    aid = "nau_as_pool_share"
    fake = _CountingVaultOF([_photo(301), _photo(302), _photo(303)])
    p1 = pick_media({"media_folder_id": 88, "media_count": 2}, fake, account_id=aid)
    p2 = pick_media({"media_folder_id": 88, "media_count": 2}, fake, account_id=aid)
    assert len(p1) == 2 and len(p2) == 2, (p1, p2)
    assert fake.vault_media_calls == 1, f"expected 1 vault_media call across 2 pulls, got {fake.vault_media_calls}"


async def case_expired_cached_cdn_url_invalidates_and_retries_once():
    from of_client import OFAPIError
    relay_cache._cache.clear()
    aid = "nau_as_cdn_retry"
    await _seed(aid)
    stale = {"id": 401, "type": "photo", "files": {"full": {"url": "https://cdn/stale-401.jpg"}}}
    fresh = {"id": 401, "type": "photo", "files": {"full": {"url": "https://cdn/fresh-401.jpg"}}}
    fake = _CountingVaultOF([stale])
    fake._by_id[401] = fresh
    orig_post = fake.post_story_from_url

    def _post(url, **kw):
        if "stale-401" in url:
            raise OFAPIError(f"download failed: 403 for {url}")
        return orig_post(url, **kw)

    fake.post_story_from_url = _post
    ax._make_client = lambda _a: fake  # type: ignore[attr-defined]

    r = await run_once(aid, "auto_stories", payload={"folder_id": 99, "per_run": 1, "remove_vault_dupe": False})
    assert r["status"] == "ok" and r["posted"] == 1 and r["failed"] == 0, r
    assert fake.posted_urls == ["https://cdn/fresh-401.jpg"], fake.posted_urls
    assert fake.by_id_calls == 1, fake.by_id_calls
    assert relay_cache.peek_fresh("vault_folder_photos", aid, (99,)) is None

    import vault_cache
    orig_vm = fake.vault_media

    def _vm_with_invalidation(**kw):
        res = orig_vm(**kw)
        vault_cache.mark_stale(aid)
        return res

    fake.vault_media = _vm_with_invalidation
    pick_media({"media_folder_id": 99, "media_count": 1}, fake, account_id=aid)
    assert relay_cache.peek_fresh("vault_folder_photos", aid, (99,)) is None


if __name__ == "__main__":
    _harness.run(
        case_auto_stories_skips_by_id_and_caches_folder_pull,
        case_explicit_media_files_still_resolve_via_by_id,
        case_pick_media_shares_folder_cache_across_callers,
        case_expired_cached_cdn_url_invalidates_and_retries_once,
    )
