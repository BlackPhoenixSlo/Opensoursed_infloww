#!/usr/bin/env python3
from __future__ import annotations

import _harness  # MUST be first: binds temp DB

import asyncio
import os
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

_CACHE_DIR = Path(tempfile.gettempdir()) / f"img_cache_test_{uuid.uuid4().hex}"
os.environ["IMG_CACHE_DIR"] = str(_CACHE_DIR)

import server  # noqa: E402 — after _harness (DB) + IMG_CACHE_DIR are bound
import img_api  # noqa: E402
import _agency_fixtures as fx  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import ChatterFolderAccess, VaultItem  # noqa: E402

_HOST_PATH = "https://cdn2.onlyfans.com/files/a/ab/abc123deadbeef/source.jpg"
_URL_SIG_A = _HOST_PATH + "?Policy=AAA&Signature=sig-one&Key-Pair-Id=K1"
_URL_SIG_B = _HOST_PATH + "?Policy=BBB&Signature=sig-two&Key-Pair-Id=K2"
_URL_SIG_C = _HOST_PATH + "?Expires=999&Signature=sig-three"
_ACCT = "acct-1"


def case_resigned_url_shares_entry():
    img_api._img_cache_write(_URL_SIG_A, "image/jpeg", b"the-image-bytes", _ACCT)
    hit = img_api._img_cache_lookup(_URL_SIG_B, _ACCT)
    assert hit is not None, "re-signed URL missed the cache (key not signature-stripped)"
    bin_p, ct = hit
    assert ct == "image/jpeg", f"content-type lost: {ct!r}"
    assert bin_p.read_bytes() == b"the-image-bytes", "served bytes differ from written bytes"
    keys = {img_api._img_cache_key(u, _ACCT) for u in (_URL_SIG_A, _URL_SIG_B, _URL_SIG_C)}
    assert len(keys) == 1, f"signatures produced different keys: {keys}"


def case_key_is_signature_agnostic():
    k_a = img_api._img_cache_key(_URL_SIG_A, _ACCT)
    k_b = img_api._img_cache_key(_URL_SIG_B, _ACCT)
    assert k_a == k_b, "cache key must not depend on which signature fetched it"
    other = "https://cdn2.onlyfans.com/files/z/zz/other/source.jpg?Signature=x"
    assert img_api._img_cache_key(other, _ACCT) != k_a, "distinct assets collided on one key"


def case_send_to_many_writes_once():
    url = "https://cdn2.onlyfans.com/files/m/mm/mass-shared/source.jpg?Signature=s0"
    for i in range(100):
        signed = url.replace("s0", f"s{i}")
        img_api._img_cache_write(signed, "image/jpeg", b"shared-bytes", _ACCT)
    h = img_api._img_cache_key(url, _ACCT)
    bin_p, _ = img_api._img_cache_paths(h)
    sub = bin_p.parent
    bins = [p for p in sub.iterdir() if p.name == bin_p.name]
    assert len(bins) == 1, f"expected exactly one .bin for the shared image, found {len(bins)}"
    assert bin_p.read_bytes() == b"shared-bytes"


def case_touch_keeps_hot_entry_warm():
    url = "https://cdn2.onlyfans.com/files/h/hh/hot-asset/source.jpg?Signature=hot"
    img_api._img_cache_write(url, "image/jpeg", b"hot", _ACCT)
    h = img_api._img_cache_key(url, _ACCT)
    bin_p, ct_p = img_api._img_cache_paths(h)
    import time as _t
    aged = _t.time() - (img_api._IMG_CACHE_TTL_S - 1)
    os.utime(bin_p, (aged, aged))
    os.utime(ct_p, (aged, aged))
    img_api._img_cache_touch(bin_p, ct_p)
    fresh_mtime = bin_p.stat().st_mtime
    assert fresh_mtime > aged + 1000, "touch did not refresh a stale-but-served entry's mtime"
    img_api._img_cache_evict_once()
    assert bin_p.is_file(), "evictor reclaimed a freshly-served (touched) entry"


def case_cold_entry_still_evicts():
    url = "https://cdn2.onlyfans.com/files/c/cc/cold-asset/source.jpg?Signature=cold"
    img_api._img_cache_write(url, "image/jpeg", b"cold", _ACCT)
    h = img_api._img_cache_key(url, _ACCT)
    bin_p, ct_p = img_api._img_cache_paths(h)
    import time as _t
    expired = _t.time() - (img_api._IMG_CACHE_TTL_S + 60)
    os.utime(bin_p, (expired, expired))
    os.utime(ct_p, (expired, expired))
    img_api._img_cache_evict_once()
    assert not bin_p.is_file(), "evictor failed to reclaim a cold, expired entry"


def case_over_budget_evicts_the_oldest():
    import time as _t
    now = _t.time()
    urls = [f"https://cdn2.onlyfans.com/files/b/bb/budget-{i}/clip.mp4?Signature=b" for i in range(3)]
    paths = []
    for i, url in enumerate(urls):
        img_api._img_cache_write(url, "video/mp4", b"x" * 1000, _ACCT)
        bin_p, ct_p = img_api._img_cache_paths(img_api._img_cache_key(url, _ACCT))
        os.utime(bin_p, (now - 3000 + i, now - 3000 + i))
        paths.append((bin_p, ct_p))
    total = sum(p.stat().st_size for p in _CACHE_DIR.rglob("*.bin"))
    real = img_api._IMG_CACHE_BUDGET_BYTES
    img_api._IMG_CACHE_BUDGET_BYTES = total - 1500
    try:
        assert img_api._img_cache_evict_once() == 2
    finally:
        img_api._IMG_CACHE_BUDGET_BYTES = real
    assert [b.is_file() or c.is_file() for b, c in paths] == [False, False, True], paths
    assert sum(p.stat().st_size for p in _CACHE_DIR.rglob("*.bin")) == total - 2000


def case_unsend_is_cache_free():
    src = (Path(__file__).resolve().parents[1] / "automations" / "unsend_messages.py").read_text()
    forbidden = ("_img_cache_", "_pin_sent_media", "_pinned_media",
                 "_img_cache_evict", "_pin_prune", "_pinned_keys")
    hits = [tok for tok in forbidden if tok in src]
    assert not hits, f"unsend_messages.py must contain zero cache code; found {hits}"


def case_a_served_image_is_private_so_no_cdn_keeps_it():
    url = "https://cdn2.onlyfans.com/files/p/pp/private-asset/source.jpg?Signature=p"
    img_api._img_cache_write(url, "image/jpeg", b"mine", _ACCT)
    cc = img_api._serve_if_cached(url, "HIT", _ACCT).headers["cache-control"]
    assert cc.startswith("private, max-age=604800"), cc
    assert "public" not in cc, cc


def case_a_pinned_static_host_image_is_served_from_cache():
    url = "https://static2.onlyfans.com/files/s/ss/pinned-static/source.jpg"
    upstream = SimpleNamespace(status_code=200, content=b"pinned-bytes", headers={"Content-Type": "image/jpeg"})
    real = img_api._load_client, img_api._DIRECT_HTTP
    img_api._load_client = lambda aid: SimpleNamespace(timeout_s=5, http=SimpleNamespace(get=lambda *a, **k: upstream))
    img_api._DIRECT_HTTP = SimpleNamespace(get=lambda *a, **k: (_ for _ in ()).throw(AssertionError("refetched")))
    try:
        img_api._pin_one_media_blocking("acct-1", "m-static", [url])
        r = _harness.make_client().get("/img", params={"u": url}, headers={"X-Account-Id": "acct-1"})
    finally:
        img_api._load_client, img_api._DIRECT_HTTP = real
    assert (r.status_code, r.headers.get("x-img-cache"), r.content) == (200, "HIT", b"pinned-bytes"), r.headers


def case_resign_preserves_chat_media_and_skips_hidden_vault_media():
    _harness.bootstrap()
    ids = fx.seed_two_agencies()
    account_id = ids["creator_a"]
    now = datetime.utcnow()
    hidden, non_vault = 104, 105

    async def seed():
        async with get_session() as s:
            s.add(ChatterFolderAccess(chatter_id=ids["chatter_a"], account_id=account_id,
                                     folder_id=12, folder_name="f12", created_at=now))
            s.add(VaultItem(account_id=account_id, media_id=hidden, kind="photo", created_at=now,
                            of_folder_ids="[123]", raw_json="{}", search_text="photo"))

    asyncio.run(seed())
    fx.store_blob(ids["agency_a_owner"], "roles", {"enforce": False})
    owner, chatter = fx.login_owner("agency_a_owner"), fx.login_chatter("chatter_a")
    client = SimpleNamespace(account_id=account_id, http=Mock(), timeout_s=1)
    cdn = "https://cdn3.onlyfans.com/img-test"
    for actor, mid, path, status, refresh in (
        (chatter, non_vault, "chat", 200, True),
        (chatter, hidden, "hidden-expired", 403, False),
        (chatter, hidden, "hidden-valid", 200, False),
        (owner, hidden, "owner", 200, True),
    ):
        url = f"{cdn}/{path}.jpg?Signature=old"
        fresh = url.replace("=old", "=fresh")
        client.http.get.side_effect = lambda fetched, **_: SimpleNamespace(
            status_code=200 if fetched == fresh or path == "hidden-valid" else 403,
            headers={"Content-Type": "image/jpeg"},
            iter_content=lambda **_: iter([b"cdn bytes"]),
            close=lambda: None,
        )
        with patch.object(img_api, "_get_client", return_value=client), patch.object(
            img_api, "_gate_request_account", return_value=account_id
        ), patch.object(img_api.cdn_resign, "resign", return_value=fresh) as resign:
            r = actor.get("/img", params={"account_id": account_id, "media_id": mid, "u": url})
            assert r.status_code == status, (path, r.status_code, r.text)
            if refresh:
                resign.assert_awaited_once_with(account_id, mid, url, client, img_api.IMG_RESIGN)
            else:
                resign.assert_not_awaited()
            if status == 200:
                assert r.content == b"cdn bytes"


_harness.run(
    case_resign_preserves_chat_media_and_skips_hidden_vault_media,
    case_a_pinned_static_host_image_is_served_from_cache,
    case_a_served_image_is_private_so_no_cdn_keeps_it,
    case_resigned_url_shares_entry,
    case_key_is_signature_agnostic,
    case_send_to_many_writes_once,
    case_touch_keeps_hot_entry_warm,
    case_cold_entry_still_evicts,
    case_over_budget_evicts_the_oldest,
    case_unsend_is_cache_free,
)
