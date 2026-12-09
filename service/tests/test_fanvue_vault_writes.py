#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_vault_writes_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import requests  # noqa: E402
import sqlalchemy as sa  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
from db.models import Account, Chatter, ChatterFolderAccess, ChatterUser, User, UserAccount  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
import fanvue_vault  # noqa: E402
from fake_fanvue import FakeFanvue, _Response, _uuid  # noqa: E402
import fanvue_client  # noqa: E402
from fanvue_client import P3, FanvueAPIError, FanvueRateLimited, FanvueUnreachable, FanvueUnwanted  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
from fanvue_vault import VaultMixin  # noqa: E402
from side_effect_gate import classify, method_reason  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402,F401
import vault_of_folders  # noqa: E402
import vault_runs  # noqa: E402
from fansly_shim import FanslyBlocked, FanslyUnsupported  # noqa: E402
from fastapi import HTTPException  # noqa: E402

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
PART_ROUTE = "route:GET /creators/{}/media/uploads/{}/parts/{}/url"
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep


OWNER, CHATTER = uuid.uuid4().hex, uuid.uuid4().hex


async def _seed() -> None:
    now = datetime.utcnow()
    async with get_session() as s:
        owner = User(id=OWNER, username="fanvue_vaulter", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova"),
                   Chatter(id=CHATTER, username="fv_chatter", password="pw", display_name="Fv",
                           created_at=now, last_seen_at=now)])
        await s.flush()
        s.add_all([UserAccount(user_id=owner.id, account_id=A),
                   ChatterUser(chatter_id=CHATTER, user_id=OWNER, created_at=now)])
    await seed_pre_enforcement_install()

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_vaulter", "password": "pw"}).status_code == 200
H = {"X-Account-Id": A}
C = FAKE.creators[A]


def _writes(start: int) -> list[tuple]:
    return [(c[0], c[1]) for c in FAKE.calls[start:] if c[0] != "GET"]


def _media(n: int) -> tuple[int, str]:
    key = str(uuid.uuid4())
    FAKE.add_vault_media(A, key, datetime(2026, 11, 1, tzinfo=timezone.utc).replace(minute=n % 60))
    alias = fanvue_ids.to_alias(A, "media", key)
    asyncio.run(vault_runs.upsert_page(A, [{"id": alias, "type": "photo"}]))
    return alias, key


def _folder_alias(name: str) -> int:
    return fanvue_ids.to_alias(A, "vault_folder", name)


def _admin(method: str, path: str, **body):
    url = f"/admin/vault-ai/of-folders{path}"
    if method == "DELETE":
        return _http.delete(url, headers=H, params={"account_id": A, **body})
    return _http.post(url, headers=H, json={"account_id": A, **body})


def _folders() -> dict[str, int]:
    r = _http.get("/api/of/v2/vault/lists", headers=H, params={"limit": 50, "refresh": True})
    assert r.status_code == 200, r.text
    return {f["name"]: f["id"] for f in r.json()["list"]}


def _status(r, code: int, detail: str) -> None:
    assert r.status_code == code and detail in r.text, (r.status_code, r.text)


def _upload(name: str, data: bytes, ct: str = "image/jpeg"):
    return _http.post("/api/of/v2/upload", headers=H, files={"file": (name, data, ct)})


def _vault_ids(**params) -> set[int]:
    r = _http.get("/api/of/v2/vault/media", headers=H, params={"limit": 50, **params})
    assert r.status_code == 200, r.text
    return {i["id"] for i in r.json()["list"]}


def _retired(alias: int) -> bool:
    t = fanvue_ids._T
    with fanvue_ids._db().connect() as con:
        row = con.execute(sa.select(t.c.uuid, t.c.tombstoned_at).where(t.c.account_id == A, t.c.alias == alias)).one()
    for clear in (False, True):
        if clear:
            fanvue_ids.clear_cache()
        try:
            fanvue_ids.to_uuid(A, "vault_folder", alias)
        except fanvue_ids.UnknownAlias:
            continue
        return False
    return row.tombstoned_at is not None and row.uuid.startswith(fanvue_ids._RETIRED)


def _max_alias() -> int:
    with fanvue_ids._db().connect() as con:
        return con.execute(sa.select(sa.func.max(fanvue_ids._T.c.alias)).where(
            fanvue_ids._T.c.account_id == A, fanvue_ids._T.c.alias < fanvue_ids.COUNTER_HI)).scalar()


def _shared_used() -> int:
    buckets = fanvue_backend.get_client(A).api.admission()._buckets
    return sum(sum(buckets[k].used) for k in ("actor", "creator") if k in buckets)


def _route_used() -> int:
    bucket = fanvue_backend.get_client(A).api.admission()._buckets.get(PART_ROUTE)
    return sum(bucket.used) if bucket else 0


def case_upload_and_folder_writes_are_built_and_posts_stay_blocked_with_platform_lacks():
    shim = fanvue_backend.Shim
    for name in ("upload_media", "create_vault_list", "rename_vault_list", "delete_vault_list",
                 "add_media_to_vault_list", "remove_media_from_vault_list"):
        assert classify(shim, name) == ("built", None), (name, classify(shim, name))
    for name in ("create_post", "delete_post"):
        assert classify(shim, name)[0] == "blocked", name
        assert method_reason(shim, name) == f"platform_lacks:{name}", method_reason(shim, name)


def case_a_route_upload_lands_in_the_fake_vault_and_the_vault_read_lists_its_alias():
    FAKE.upload_part_size = 4
    try:
        data = b"fanvue-proof-bytes"
        start, shared, parts = len(FAKE.calls), _shared_used(), _route_used()
        r = _http.post("/api/of/v2/upload", headers=H, files={"file": ("proof shot.jpg", data, "image/jpeg")})
        assert r.status_code == 200, r.text
        got = r.json()
        alias = got["media_id"]
        assert got["ready"] and got["vault_id"] == alias and got["send_with"] == [alias], got
        m_uuid = fanvue_ids.to_uuid(A, "media", alias)
        up = next(u for u in FAKE.uploads.values() if u["mediaUuid"] == m_uuid)
        assert b"".join(up["parts"][n][1] for n in sorted(up["parts"])) == data
        row = next(v for v in C.vault if v["uuid"] == m_uuid)
        assert (row["status"], row["mediaType"], row["name"]) == ("ready", "image", "proof_shot.jpg"), row
        n = -(-len(data) // 4)
        calls = FAKE.calls[start:]
        assert [c[1] for c in calls if c[0] == "PUT"] == [f"/{up_id}/{i}" for up_id in [next(
            k for k, u in FAKE.uploads.items() if u is up)] for i in range(1, n + 1)], calls
        part_gets = [c for c in calls if c[0] == "GET" and c[1].endswith("/url")]
        assert len(part_gets) == n and _route_used() - parts == n, (part_gets, _route_used())
        api_calls = [c for c in calls if c[0] != "PUT" and not c[1].endswith("/url")]
        assert _shared_used() - shared == len(api_calls), (api_calls, _shared_used() - shared)
        listed = _http.get("/api/of/v2/vault/media", headers=H, params={"limit": 5})
        assert listed.status_code == 200 and listed.json()["list"][0]["id"] == alias, listed.text
    finally:
        FAKE.upload_part_size = type(FAKE).upload_part_size


def case_upload_parts_never_debit_the_shared_budget_however_many_parts():
    client = fanvue_backend.get_client(A)
    path = Path(_TMP.name) / "many.bin"
    for size in (5, 40):
        path.write_bytes(b"x" * size)
        FAKE.upload_part_size = 5
        try:
            shared, parts = _shared_used(), _route_used()
            client.upload_media(path, content_type="video/mp4")
        finally:
            FAKE.upload_part_size = type(FAKE).upload_part_size
        assert (_shared_used() - shared, _route_used() - parts) == (3, size // 5), (size, _shared_used() - shared)


def case_a_document_upload_answers_501_before_any_request():
    start = len(FAKE.calls)
    r = _upload("notes.pdf", b"%PDF-1.4", "application/pdf")
    assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:document_upload"), r.text
    assert FAKE.calls[start:] == []


def case_a_failed_transcode_or_rejected_part_raises_and_adds_nothing_usable():
    path = Path(_TMP.name) / "bad.jpg"
    path.write_bytes(b"jpeg")
    FAKE.upload_status = "error"
    try:
        r = _upload("bad.jpg", path.read_bytes())
    finally:
        FAKE.upload_status = type(FAKE).upload_status
    _status(r, 502, "upload_error")
    errored = C.vault[-1]
    assert errored["status"] == "error", errored
    alias = fanvue_ids.to_alias(A, "media", errored["uuid"])
    assert alias not in _vault_ids(refresh=True), alias
    start = len(FAKE.calls)
    FAKE._signed_put = lambda url, **kw: _Response(403, raw=b"")
    try:
        r = _upload("bad.jpg", b"jpeg")
    finally:
        del FAKE._signed_put
    _status(r, 502, "upload_part_failed")
    assert not [c for c in FAKE.calls[start:] if c[0] == "PATCH"]


def case_a_failed_part_is_retried_resigned_on_expiry_and_earlier_parts_are_not_resent():
    data = b"abcdefghijkl"
    FAKE.upload_part_size = 4
    FAKE.fail(403, path="part:1")
    FAKE.fail(503, path="part:2")
    FAKE.fail(requests.Timeout("slow cdn"), path="part:3")
    vault, start = len(C.vault), len(FAKE.calls)
    left, real_leave = [], fanvue_vault.leave
    fanvue_vault.leave = lambda request, **kw: left.append(1) or real_leave(request, **kw)
    try:
        r = _upload("retry.jpg", data)
    finally:
        FAKE.upload_part_size = type(FAKE).upload_part_size
        fanvue_vault.leave = real_leave
    assert r.status_code == 200, r.text
    up = next(u for u in FAKE.uploads.values() if u["mediaUuid"] == fanvue_ids.to_uuid(A, "media", r.json()["id"]))
    calls = FAKE.calls[start:]
    puts = [c[1].rsplit("/", 1)[1] for c in calls if c[0] == "PUT"]
    signs = [c[1].rsplit("/", 2)[1] for c in calls if c[0] == "GET" and c[1].endswith("/url")]
    assert (puts, signs) == (["1", "1", "2", "2", "3", "3"], ["1", "1", "2", "3"]), (puts, signs)
    assert len(left) == 6, left
    assert len(C.vault) == vault + 1 and b"".join(up["parts"][n][1] for n in (1, 2, 3)) == data


def case_a_part_that_keeps_failing_gives_up_after_three_retries_as_unreachable():
    FAKE.fail(requests.ConnectionError("down"), path="part:1", times=4)
    start = len(FAKE.calls)
    r = _upload("down.jpg", b"jpeg")
    _status(r, 502, "fanvue_unreachable")
    assert [c[0] for c in FAKE.calls[start:]].count("PUT") == 4
    path = Path(_TMP.name) / "down.jpg"
    path.write_bytes(b"jpeg")
    FAKE.fail(requests.ConnectionError("down"), path="part:1", times=4)
    client = fanvue_backend.get_client(A)
    try:
        client.upload_media(path)
    except FanvueUnreachable as e:
        assert e.of_client is client, e
    else:
        raise AssertionError("upload survived an unreachable CDN")


def case_the_readiness_poll_backs_off_at_p3_until_ready():
    client = fanvue_backend.get_client(A)
    path = Path(_TMP.name) / "slow.jpg"
    path.write_bytes(b"jpeg")
    slept, sleep = [], client.api.sleep
    client.api.sleep = lambda s: (slept.append(s), sleep(s))
    p3 = client.api.admission()._buckets["actor"].used[P3]
    FAKE.upload_ready_after = 4
    try:
        got = client.upload_media(path, content_type="image/jpeg")
    finally:
        FAKE.upload_ready_after, client.api.sleep = type(FAKE).upload_ready_after, sleep
    assert got["ready"] and slept == [1.0, 2.0, 4.0, 8.0], slept
    assert client.api.admission()._buckets["actor"].used[P3] - p3 == 4


def case_the_readiness_poll_stops_at_its_deadline_even_after_a_long_admission_wait():
    client = fanvue_backend.get_client(A)
    path = Path(_TMP.name) / "stuck.jpg"
    path.write_bytes(b"jpeg")
    for jump, polls in ((0.0, 4), (25.0, 2)):
        slept, sleep = [], client.api.sleep
        client.api.sleep = lambda s: (slept.append(s), sleep(s + (jump if len(slept) == 3 else 0.0)))
        FAKE.upload_ready_after = 1000
        start = len(FAKE.calls)
        try:
            client.upload_media(path, content_type="image/jpeg", poll_timeout_s=20)
        except FanvueAPIError as e:
            assert e.code == "upload_processing" and e.of_client is client, e
        else:
            raise AssertionError("a stuck upload returned")
        finally:
            FAKE.upload_ready_after, client.api.sleep = type(FAKE).upload_ready_after, sleep
        gets = [c for c in FAKE.calls[start:] if c[0] == "GET" and c[1].startswith("/v1/media/")]
        assert len(gets) == polls and sum(slept) <= 20.0 + jump, (jump, gets, slept)


def _stuck_upload(client, name: str, timeout_s: float) -> float:
    path = Path(_TMP.name) / name
    path.write_bytes(b"jpeg")
    FAKE.upload_ready_after = 1000
    t0 = client.api.clock()
    try:
        client.upload_media(path, content_type="image/jpeg", poll_timeout_s=timeout_s)
    except FanvueAPIError as e:
        assert e.code == "upload_processing" and e.of_client is client, e
    else:
        raise AssertionError("a stuck upload returned")
    finally:
        FAKE.upload_ready_after = type(FAKE).upload_ready_after
    return client.api.clock() - t0


def case_the_readiness_deadline_bounds_admission_waits_and_the_get_timeout():
    client = fanvue_backend.get_client(A)
    admission, sleep = client.api.admission(), client.api.sleep
    client.api.sleep = lambda s: (sleep(s), setattr(admission, "slots_blocked_until", client.api.clock() + 60))
    start = len(FAKE.calls)
    try:
        elapsed = _stuck_upload(client, "blocked.jpg", 2.0)
    finally:
        client.api.sleep, admission.slots_blocked_until = sleep, 0.0
    assert elapsed <= 2.5 and not [c for c in FAKE.calls[start:] if c[1].startswith("/v1/media/")], elapsed

    transport, timeouts = client.api.transport, []
    real = transport.request

    def hang(method, url, **kw):
        if "/v1/media/" not in url:
            return real(method, url, **kw)
        timeouts.append(kw["timeout"])
        CLOCK.sleep(kw["timeout"])
        raise requests.Timeout("hung")
    transport.request = hang
    try:
        elapsed = _stuck_upload(client, "hung.jpg", 2.0)
    finally:
        del transport.request
    assert elapsed <= 2.5 and timeouts and max(timeouts) <= 1.5, (elapsed, timeouts)


def case_a_profile_image_refuses_before_any_request():
    start = len(FAKE.calls)
    r = _http.post("/api/of/v2/users/me/profile-image", headers=H, data={"kind": "avatar"},
                   files={"file": ("me.jpg", b"jpeg", "image/jpeg")})
    assert r.status_code == 501 and "platform_lacks:update_profile" in r.text, r.text
    assert FAKE.calls[start:] == []


def case_a_fresh_route_upload_files_into_a_folder_while_the_mirror_has_rows():
    _media(3)
    r = _upload("fresh.jpg", b"fresh-bytes")
    assert r.status_code == 200, r.text
    alias = r.json()["media_id"]
    r = _admin("POST", "", name="Fresh upload folder", media_ids=[alias])
    assert r.status_code == 200 and r.json()["added"] == 1, r.text
    assert C.folders["Fresh upload folder"]["media"] == [fanvue_ids.to_uuid(A, "media", alias)]


def case_folder_create_rename_add_remove_delete_each_change_the_fake_and_read_back():
    (m1, u1), (m2, u2) = _media(1), _media(2)
    r = _admin("POST", "", name="Proof folder", media_ids=[m1])
    assert r.status_code == 200 and r.json()["added"] == 1, r.text
    fid = r.json()["id"]
    assert C.folders["Proof folder"]["media"] == [u1] and _folders()["Proof folder"] == fid

    asyncio.run(_grant_chatter(fid))
    r = _admin("POST", f"/{fid}/rename", name="Proof renamed")
    assert r.status_code == 200 and r.json()["list_id"] == fid, r.text
    assert "Proof folder" not in C.folders and C.folders["Proof renamed"]["media"] == [u1]
    assert _folders()["Proof renamed"] == fid == _folder_alias("Proof renamed") and "Proof folder" not in _folders()
    chatter = _harness.make_client()
    assert chatter.post("/chatter/login", json={"username": "fv_chatter", "password": "pw"}).status_code == 200
    seen = chatter.get("/api/of/v2/vault/lists", headers=H, params={"limit": 50, "refresh": True})
    assert seen.status_code == 200 and [(f["id"], f["name"]) for f in seen.json()["list"]] == [
        (fid, "Proof renamed")], seen.text

    r = _admin("POST", f"/{fid}/add", media_ids=[m2, m1])
    assert r.status_code == 200 and r.json()["added"] == 1, r.text
    assert C.folders["Proof renamed"]["media"] == [u1, u2]
    assert _vault_ids(list_id=fid, refresh=True) == {m1, m2}

    r = _admin("POST", f"/{fid}/remove", media_ids=[m1])
    assert r.status_code == 200, r.text
    assert C.folders["Proof renamed"]["media"] == [u2] and _vault_ids(list_id=fid, refresh=True) == {m2}

    r = _admin("DELETE", f"/{fid}")
    assert r.status_code == 200, r.text
    assert "Proof renamed" not in C.folders and "Proof renamed" not in _folders()
    assert any(v["uuid"] == u2 for v in C.vault) and _retired(fid)

    r = _admin("POST", "", name="Proof renamed")
    assert r.status_code == 200 and r.json()["id"] not in (None, fid), r.text
    seen = chatter.get("/api/of/v2/vault/lists", headers=H, params={"limit": 50, "refresh": True})
    assert seen.status_code == 200 and seen.json()["list"] == [], seen.text


async def _grant_chatter(fid: int) -> None:
    async with get_session() as s:
        s.add(ChatterFolderAccess(chatter_id=CHATTER, account_id=A, folder_id=fid, folder_name="Proof folder",
                                  created_at=datetime.utcnow()))


def case_a_deleted_folders_id_is_never_reissued_by_recreate_or_rename_in_either_creation_order():
    client = fanvue_backend.get_client(A)
    gone = client.create_vault_list("Recreated")["id"]
    client.delete_vault_list(gone)
    again = client.create_vault_list("Recreated")["id"]
    assert again > gone and _retired(gone) and fanvue_ids.to_uuid(A, "vault_folder", again) == "Recreated"

    for n, gone_first in enumerate((True, False)):
        names = [f"Gone {n}", f"Kept {n}"] if gone_first else [f"Kept {n}", f"Gone {n}"]
        ids = {name: client.create_vault_list(name)["id"] for name in names}
        gone, kept = ids[f"Gone {n}"], ids[f"Kept {n}"]
        top = _max_alias()
        client.delete_vault_list(gone)
        assert client.rename_vault_list(kept, f"Gone {n}") == {"id": kept, "name": f"Gone {n}"}
        assert _retired(gone) and fanvue_ids.to_uuid(A, "vault_folder", kept) == f"Gone {n}"
        assert client.create_vault_list(f"Next {n}")["id"] > top

    stale = _folder_alias("Removed on Fanvue")
    kept = client.create_vault_list("Kept stale")["id"]
    top = _max_alias()
    assert client.rename_vault_list(kept, "Removed on Fanvue")["id"] == kept
    assert _retired(stale) and _folder_alias("Removed on Fanvue") == kept
    assert client.create_vault_list("After stale")["id"] > top


def case_a_same_name_create_or_listing_during_a_delete_never_gets_the_old_id():
    client = fanvue_backend.get_client(A)
    transport, deleted, resume = client.api.transport, threading.Event(), threading.Event()
    real = transport.request

    def held(method, url, **kw):
        r = real(method, url, **kw)
        if method == "DELETE" and url.endswith("/vault/folders/Raced"):
            deleted.set()
            resume.wait(10)
        return r

    def listed():
        FAKE.add_vault_folder(A, "Raced", datetime(2026, 11, 2, tzinfo=timezone.utc))
        return {f["name"]: f["id"] for f in client.vault_lists(limit=50)["list"]}["Raced"]
    transport.request = held
    chatter = _harness.make_client()
    assert chatter.post("/chatter/login", json={"username": "fv_chatter", "password": "pw"}).status_code == 200
    try:
        for racer in (lambda: client.create_vault_list("Raced")["id"], listed):
            deleted.clear(), resume.clear()
            old = client.create_vault_list("Raced")["id"]
            asyncio.run(_grant_chatter(old))
            deleter = threading.Thread(target=client.delete_vault_list, args=(old,))
            deleter.start()
            assert deleted.wait(10)
            got: list[int] = []
            raced = threading.Thread(target=lambda: got.append(racer()))
            raced.start()
            raced.join(1.0)
            blocked = not got
            resume.set()
            deleter.join(10), raced.join(10)
            assert blocked and got and got[0] != old and _retired(old), (blocked, got, old)
            assert fanvue_ids.to_uuid(A, "vault_folder", got[0]) == "Raced"
            seen = chatter.get("/api/of/v2/vault/lists", headers=H, params={"limit": 50, "refresh": True})
            assert seen.status_code == 200 and "Raced" not in {f["name"] for f in seen.json()["list"]}, seen.text
            client.delete_vault_list(got[0])
    finally:
        resume.set()
        del transport.request


def _hold(transport, method: str, tail: str, before: bool = False):
    real, reached, resume = transport.request, threading.Event(), threading.Event()

    def held(m, url, **kw):
        hit = m == method and url.split("?")[0].endswith(tail) and (
            tail != "/v1/media" or (kw.get("params") or {}).get("folderName"))
        if hit and before:
            reached.set(), resume.wait(10)
        r = real(m, url, **kw)
        if hit and not before:
            reached.set(), resume.wait(10)
        return r
    transport.request = held
    return reached, resume


def case_a_folder_read_racing_a_delete_and_recreate_never_returns_the_replacements_media():
    client = fanvue_backend.get_client(A)
    old = client.create_vault_list("Reread")["id"]
    m_old, _ = _media(11)
    client.add_media_to_vault_list(old, [m_old])
    reached, resume = _hold(client.api.transport, "GET", "/v1/media", before=True)
    got: list = []

    def read():
        try:
            got.append(client.vault_media(list_id=old, limit=50))
        except fanvue_ids.UnknownAlias as e:
            got.append(e)
    reader = threading.Thread(target=read)
    try:
        reader.start()
        assert reached.wait(10)
        client.delete_vault_list(old)
        FAKE.add_vault_folder(A, "Reread", datetime(2026, 11, 3, tzinfo=timezone.utc))
        FAKE.add_vault_media(A, str(uuid.uuid4()), datetime(2026, 11, 3, tzinfo=timezone.utc), folders=("Reread",))
    finally:
        resume.set()
        reader.join(10)
        del client.api.transport.request
    assert len(got) == 1 and isinstance(got[0], fanvue_ids.UnknownAlias), got
    assert _retired(old)


def case_a_listing_holds_the_folder_lock_from_detail_read_to_alias_mint():
    client = fanvue_backend.get_client(A)
    old = client.create_vault_list("Listed")["id"]
    reached, resume = _hold(client.api.transport, "GET", "/vault/folders/Listed")
    rows: list[dict] = []
    lister = threading.Thread(target=lambda: rows.append(
        {f["name"]: f["id"] for f in client.vault_lists(limit=50)["list"]}))
    deleter = threading.Thread(target=client.delete_vault_list, args=(old,))
    try:
        lister.start()
        assert reached.wait(10)
        deleter.start()
        deleter.join(1.0)
        blocked = deleter.is_alive()
    finally:
        resume.set()
        lister.join(10), deleter.join(10)
        del client.api.transport.request
    assert blocked and rows and rows[0]["Listed"] == old, (blocked, rows, old)
    assert _retired(old) and "Listed" not in C.folders


def case_an_abandoned_status_get_keeps_its_admission_slot_until_it_returns():
    api = fanvue_backend.get_client(A).api
    admission, (_, key) = api.admission(), _media(12)
    reached, resume = _hold(api.transport, "GET", f"/v1/media/{key}", before=True)
    before = admission.in_flight
    try:
        api.request("GET", "/v1/media/{uuid}", path_params={"uuid": key}, prio=P3, deadline=api.clock() + 0.2)
    except FanvueUnreachable:
        pass
    else:
        raise AssertionError("a hung status check returned")
    finally:
        held = admission.in_flight
        resume.set()
        for worker in [t for t in threading.enumerate() if t.name == "fanvue-deadline-call"]:
            worker.join(10)
        del api.transport.request
    assert reached.is_set() and held == before + 1 and admission.in_flight == before, (before, held,
                                                                                        admission.in_flight)


def case_a_slow_lease_counts_against_the_deadline_and_the_call_is_wall_bounded():
    api = fanvue_backend.get_client(A).api
    m, key = _media(7)
    CLOCK.skipped += fanvue_client.WINDOW_S
    store, transport = api.grant_store, api.transport
    lease, real = store.lease, transport.request
    timeouts, start = [], len(FAKE.calls)
    transport.request = lambda method, url, **kw: (timeouts.append(kw["timeout"]), real(method, url, **kw))[1]
    try:
        for lag, sent in ((3.0, False), (1.5, True)):
            store.lease = lambda lag=lag: (CLOCK.sleep(lag), lease())[1]
            try:
                api.request("GET", "/v1/media/{uuid}", path_params={"uuid": key}, prio=P3, deadline=api.clock() + 2.0)
            except FanvueUnwanted:
                assert not sent
            else:
                assert sent
        assert len(timeouts) == 1 and timeouts[0] <= 0.5 + 1e-6, timeouts
        assert [c[1] for c in FAKE.calls[start:]] == [f"/v1/media/{key}"], FAKE.calls[start:]
    finally:
        del store.lease, transport.request

    gate = threading.Event()

    def hung(method, url, **kw):
        gate.wait(5)
        raise requests.Timeout("hung")
    transport.request = hung
    t0 = time.monotonic()
    try:
        api.request("GET", "/v1/media/{uuid}", path_params={"uuid": key}, prio=P3, deadline=api.clock() + 0.2)
    except FanvueUnreachable:
        pass
    else:
        raise AssertionError("a hung status check returned")
    finally:
        gate.set()
        del transport.request
    assert time.monotonic() - t0 < 1.0, time.monotonic() - t0


def case_an_admission_slot_wait_never_overshoots_a_tiny_deadline():
    admission = fanvue_client.Admission()
    admission.in_flight = fanvue_client.IN_FLIGHT
    plan = fanvue_client._Plan("GET", "/v1/media/{uuid}", None, None, 0)
    t0 = time.monotonic()
    try:
        admission.admit(P3, plan, time.monotonic, time.sleep, 0.001)
    except FanvueRateLimited as e:
        assert e.code == "admission", e
    else:
        raise AssertionError("a full slot pool admitted")
    assert time.monotonic() - t0 < 0.05, time.monotonic() - t0


def case_fansly_folder_writes_keep_the_requested_count_and_the_502_wrapper():
    fansly = _uuid(0xF, 1)
    account_registry.save_meta(fansly, {"id": fansly, "platform": "fansly", "nickname": "Fay"})
    assert vault_of_folders._added(fansly, {"success": True, "added": 1}, [1, 2, 3]) == 3
    assert vault_of_folders._added(A, {"success": True, "added": 1}, [1, 2, 3]) == 1
    for err in (FanslyBlocked("x: not wired"), FanslyUnsupported("x: no-op")):
        def fail(err=err):
            raise err
        try:
            asyncio.run(vault_of_folders._folder_write(fansly, "of_add_failed", fail))
        except HTTPException as e:
            assert e.status_code == 502 and e.detail["error"] == "of_add_failed", e.detail
        else:
            raise AssertionError("a Fansly folder error passed through")


def case_a_folder_add_over_100_media_splits_into_100_per_post():
    client = fanvue_backend.get_client(A)
    folder = client.create_vault_list("Big folder")
    media = [_media(i) for i in range(150)]
    start = len(FAKE.calls)
    got = client.add_media_to_vault_list(folder["id"], [a for a, _ in media])
    posts = [c for c in FAKE.calls[start:] if c[0] == "POST"]
    assert [len(c[2]["mediaUuids"]) for c in posts] == [100, 50] and got["added"] == 150, posts
    assert C.folders["Big folder"]["media"] == [u for _, u in media]


def case_a_folder_delete_that_would_clear_media_refuses_before_any_request():
    folder = fanvue_backend.get_client(A).create_vault_list("Keep folder")
    start = len(FAKE.calls)
    r = _admin("DELETE", f"/{folder['id']}", clear_media=True)
    assert (r.status_code, r.json()["detail"]) == (501, "platform_lacks:clear_media"), r.text
    assert _writes(start) == [] and "Keep folder" in C.folders


def case_create_and_delete_post_answer_501_with_zero_fake_writes():
    FAKE.add_post(A, p_uuid := str(uuid.uuid4()), datetime.now(timezone.utc), text="kept")
    pid = fanvue_ids.to_alias(A, "post", p_uuid)
    posts, start = len(C.posts), len(FAKE.calls)
    r = _http.post("/api/of/v2/posts", headers=H, json={"text": "wall post"})
    assert r.status_code == 501 and "platform_lacks:create_post" in r.text, r.text
    r = _http.delete(f"/api/of/v2/posts/{pid}", headers=H)
    assert r.status_code == 501 and "platform_lacks:delete_post" in r.text, r.text
    assert FAKE.calls[start:] == [] and len(C.posts) == posts


def case_the_built_post_calls_have_the_documented_creator_route_shape():
    client = fanvue_backend.get_client(A)
    (m1, u1), (m2, u2) = _media(3), _media(4)
    start = len(FAKE.calls)
    got = VaultMixin.create_post(client, "<b>hi</b> there", media_files=[m1, m2], price=5,
                                 previews=[m2])
    call = FAKE.calls[start]
    assert call[:2] == ("POST", f"/v1/creators/{A}/posts"), call
    assert call[2] == {"text": "hi there", "audience": "subscribers", "mediaUuids": [u1, u2], "price": 500,
                       "mediaPreviewUuid": u2}, call[2]
    p_uuid = fanvue_ids.to_uuid(A, "post", got["id"])
    assert next(p for p in C.posts if p["uuid"] == p_uuid)["mediaUuids"] == [u1, u2]
    VaultMixin.delete_post(client, got["id"])
    assert FAKE.calls[-1][:2] == ("DELETE", f"/v1/creators/{A}/posts/{p_uuid}")
    assert all(p["uuid"] != p_uuid for p in C.posts)


_harness.run()
