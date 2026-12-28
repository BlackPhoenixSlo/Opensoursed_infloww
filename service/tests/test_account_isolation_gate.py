#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import errno
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode
from types import SimpleNamespace
from unittest.mock import patch

# Hard-bind a throwaway DB before importing any service module.
_TMP_DB = Path(tempfile.gettempdir()) / f"chatterly_isogate_{uuid.uuid4().hex}.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"
os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["SHARE_TOKEN"] = ""
os.environ.setdefault("SESSION_SECRET", "test-session-secret-do-not-use-in-prod")
os.environ.setdefault("CHATTER_SESSION_SECRET", "test-chatter-secret-do-not-use-in-prod")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password")

HERE = Path(__file__).resolve().parent
SERVICE_ROOT = HERE.parent
sys.path.insert(0, str(SERVICE_ROOT))

from starlette.responses import Response  # noqa: E402

import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import server  # noqa: E402

_MINE = "8000149"
_THEIRS = "800000075"
_NOT_AN_ACCOUNT = "8675309"
_MINE_UUID = "00000000-0000-4000-8000-0000000000a1"
_THEIRS_UUID = "00000000-0000-4000-8000-0000000000b2"
_THEIRS_ALIAS = "1500000000000001"
_MINE_UID = "Made_UP-ownCreatorUid0000000000000000000000a"
_THEIRS_UID = "Made_UP-otherCreatorUid00000000000000000000b"
_THEIRS_SHORT_UID = "MadeUpShort"


def _sandbox_accounts() -> None:
    root = Path(tempfile.gettempdir()) / f"chatterly_isogate_{uuid.uuid4().hex}"
    account_registry.SESSIONS_DIR = root
    account_registry.ACCOUNTS_DIR = root / "accounts"
    for aid in (_MINE, _THEIRS):
        (account_registry.ACCOUNTS_DIR / aid).mkdir(parents=True)


async def _gate(path: str, query: bytes = b"", *, signed_in: bool = True,
                method: str = "GET", handler_status: int = 200,
                headers: list[tuple[bytes, bytes]] | None = None) -> Response:
    from starlette.requests import Request

    request = Request({
        "type": "http", "method": method, "path": path, "raw_path": path.encode(),
        "query_string": query, "headers": headers or [], "scheme": "http",
        "server": ("test", 80), "client": ("test", 1),
    })

    async def _call_next(_req):
        return Response("allowed through", status_code=handler_status)

    token = auth._request_user.set(
        auth.AuthedUser(id_="u1", username="friend", account_ids=frozenset({_MINE, _MINE_UUID, _MINE_UID}))
        if signed_in else None
    )
    try:
        return await server._account_isolation_middleware(request, _call_next)
    finally:
        auth._request_user.reset(token)


async def _case_img_needs_sign_in() -> None:
    import httpx
    import img_api

    account_registry.upsert_account(_MINE)
    fetched: list[str] = []

    def _http_get(url: str, **_kw) -> SimpleNamespace:
        fetched.append(url)
        raise RuntimeError("reached the CDN")

    http = SimpleNamespace(get=_http_get)
    of = SimpleNamespace(http=http, timeout_s=1, account_id=_MINE)
    signed = "https://cdn2.onlyfans.com/files/a/isogate.jpg?Signature=x"
    static = "https://static2.onlyfans.com/isogate.png"
    by_hash = f"/img/by-hash/{img_api._img_hash_remember(_MINE, signed)}"
    asks = [(path, {"account_id": _MINE, **q}, hdrs)
            for path, q in (("/img", {"u": signed}), ("/img", {"u": signed, "media_id": 7}), ("/img", {"u": static}),
                            (by_hash, {}))
            for hdrs in ({}, {"x-account-id": _MINE})]
    with patch.object(server, "_load_client", lambda _aid: of), patch.object(img_api, "_DIRECT_HTTP", http):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as c:
            for path, q, hdrs in asks:
                r = await c.get(path, params=q, headers=hdrs)
                assert (r.status_code, fetched) == (401, []), \
                    f"img: signed-out {path} {q} answered {r.status_code}, fetched {fetched}"
            os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
            try:
                for path, q, hdrs in asks:
                    fetched.clear()
                    r = await c.get(path, params=q, headers=hdrs)
                    assert r.status_code == 502 and fetched, f"img: escape hatch did not open {path}: {r.status_code}"
            finally:
                del os.environ["ALLOW_ANONYMOUS_ADMIN"]

    for path in ("/img", by_hash, "/img/scrub"):
        for aid, want in ((_MINE, 200), (_THEIRS, 403)):
            res = await _gate(path, f"account_id={aid}".encode())
            assert res.status_code == want, f"img: signed-in {path} for {aid}: {res.status_code}, want {want}"
    res = await _gate("/img/scrub", signed_in=False)
    assert res.status_code == 401, f"img: signed-out /img/scrub: {res.status_code}"
    res = await _gate("/imgx", signed_in=False)
    assert res.status_code == 200, f"img: the gate escaped its prefix: {res.status_code}"


async def main() -> None:
    _sandbox_accounts()

    res = await _gate(f"/admin/vault/{_MINE}/items")
    assert res.status_code == 200, f"case1: own account was blocked: {res.status_code}"

    res = await _gate(f"/admin/vault/{_THEIRS}/items")
    assert res.status_code == 403, f"case2: cross-account request was allowed: {res.status_code}"

    res = await _gate(f"/admin/fan/{_NOT_AN_ACCOUNT}/notes")
    assert res.status_code == 200, \
        f"case3: a fan id was mistaken for an account: {res.status_code}"

    for path in (f"/api/of/v2/chats/{_THEIRS}/messages", f"/admin/messages/{_MINE}/{_THEIRS}"):
        res = await _gate(path)
        assert res.status_code == 200, f"case3b: fan who is also a Creator was refused on {path}: {res.status_code}"
    res = await _gate(f"/admin/messages/{_THEIRS}/{_MINE}")
    assert res.status_code == 403, f"case3c: other login's account in the account slot was allowed: {res.status_code}"
    for path, hdrs, query in (
        (f"/admin/messages/{_THEIRS}/{_THEIRS}", None, b""),
        (f"/api/of/v2/chats/{_THEIRS}/messages", [(b"x-account-id", _THEIRS.encode())], b""),
        (f"/api/of/v2/chats/{_THEIRS}/messages", None, f"account_id={_THEIRS}".encode()),
    ):
        res = await _gate(path, query, headers=hdrs)
        assert res.status_code == 403, \
            f"case3d: other login's account also named outside the fan slot was allowed on {path}: {res.status_code}"

    # Under fd exhaustion the gate must still refuse: iterdir needs a descriptor, stat does not.
    real_iterdir = Path.iterdir

    def _emfile_iterdir(self):
        raise OSError(24, "Too many open files", str(self))

    Path.iterdir = _emfile_iterdir
    try:
        res = await _gate(f"/admin/vault/{_THEIRS}/items")
    finally:
        Path.iterdir = real_iterdir
    assert res.status_code == 403, (
        "case4: fd exhaustion turned the isolation gate OFF — cross-account "
        f"request got {res.status_code}, expected 403"
    )

    # EACCES must propagate (deny loudly), not read as 'not an account'; assert that error.
    real_stat, raised = Path.stat, None

    def _eacces_stat(self, *a, **kw):
        raise OSError(errno.EACCES, "Permission denied", str(self))

    Path.stat = _eacces_stat
    try:
        res = await _gate(f"/admin/vault/{_THEIRS}/items")
    except OSError as e:
        raised = e
    finally:
        Path.stat = real_stat
    assert raised is not None and raised.errno == errno.EACCES, (
        "case5: an unreadable account tree was resolved to a verdict instead "
        f"of raising — got {res.status_code if raised is None else raised!r}"
    )

    # Readers must answer 'not an account', never raise (a raise is a 500 per request); writers must keep raising (case 7).
    for bad, why in (
        ("/etc", "an absolute id replaces the join and answered True for /etc"),
        ("../../../etc", "traversal escaped the account tree"),
        ("9" * 3000, "an over-long id raised ENAMETOOLONG — a 500 per request"),
        # NAME_MAX is 255 bytes: 200 emoji is 800 bytes, so a len(str) guard misses it.
        ("\U0001F642" * 200, "a multibyte id passed a character-count guard"),
        ("a\x00b", "a NUL byte passed the shape guard"),
        # Lone surrogate: Starlette's query decoder turns it into U+FFFD, so the middleware leg proves less than the reader legs.
        ("\ud800", "a lone surrogate raised out of the guard's own length check"),
        ("", "the empty id resolved to ACCOUNTS_DIR itself and answered True"),
        (".", "'.' resolved to ACCOUNTS_DIR itself"),
        ("..", "'..' resolved to the parent of the account tree"),
    ):
        assert account_registry.is_account(bad) is False, f"case6 is_account: {why}"
        assert account_registry.get_account(bad) is None, f"case6 get_account: {why}"
        assert account_registry.latest_session_path(bad) is None, \
            f"case6 latest_session_path: {why}"
        res = await _gate("/admin/vault/items",
                          urlencode({"account_id": bad}, errors="surrogatepass").encode())
        assert res.status_code == 200, f"case6 middleware: {why} -> {res.status_code}"

    assert account_registry.is_account(_MINE) is True, \
        "case6: the shape guard rejected a REAL account id"
    assert account_registry.is_account(_NOT_AN_ACCOUNT) is False, \
        "case6: a well-formed non-account id was accepted"

    res = await _gate("/admin/vault/items", urlencode({"account_id": _THEIRS}).encode())
    assert res.status_code == 403, \
        f"case6: foreign account via ?account_id= was allowed: {res.status_code}"

    account_registry.set_active_account_id("../../../etc")
    assert account_registry.get_active_account_id() is None, \
        "case6: a poisoned active.json did not fall back"
    account_registry.set_active_account_id(None)

    # Must be safe with the guard broken: disposable deep tree plus an untouched canary, never /etc (relay runs as root).
    blast = Path(tempfile.mkdtemp(prefix="chatterly_isogate_blast_"))
    canary = blast / "canary"
    canary.mkdir()
    (canary / "keep.txt").write_text("untouched")
    real_accounts_dir = account_registry.ACCOUNTS_DIR
    account_registry.ACCOUNTS_DIR = blast / "a" / "b" / "accounts"
    account_registry.ACCOUNTS_DIR.mkdir(parents=True)
    try:
        for bad in (
            str(canary),
            "../../../canary",
            "a\x00b",
            "\ud800",
            "",
            "..",
        ):
            for label, call in (
                ("save_meta", lambda: account_registry.save_meta(bad, {"id": bad})),
                ("record_session", lambda: account_registry.record_session(
                    bad, Path("session_20260101T000000Z.json"))),
                ("delete_account", lambda: account_registry.delete_account(bad)),
            ):
                try:
                    call()
                except account_registry.NotAnAccountId:
                    continue
                raise AssertionError(
                    f"case7: {label}({bad[:20]!r}) did NOT raise NotAnAccountId "
                    "— a write accepted an id that cannot name a directory in "
                    "the account tree"
                )
            assert (canary / "keep.txt").read_text() == "untouched", (
                f"case7: a writer TOUCHED the canary via {bad[:20]!r}. It "
                "refused the id, but only after doing the damage."
            )
    finally:
        account_registry.ACCOUNTS_DIR = real_accounts_dir
        shutil.rmtree(blast, ignore_errors=True)

    account_registry._IDS_CACHE = None
    settled = time.time() - 60
    os.utime(account_registry.ACCOUNTS_DIR, (settled, settled))

    ids = account_registry.account_ids()
    assert ids == {_MINE, _THEIRS}, f"case8: wrong id set: {sorted(ids)}"

    scans = 0
    real_iterdir = Path.iterdir

    def _counting_iterdir(self):
        nonlocal scans
        scans += 1
        return real_iterdir(self)

    Path.iterdir = _counting_iterdir
    try:
        for _ in range(50):
            assert account_registry.account_ids() == {_MINE, _THEIRS}
    finally:
        Path.iterdir = real_iterdir
    assert scans == 0, (
        f"case9: 50 calls cost {scans} directory scans — the cache is not "
        "holding, and this runs on EVERY request an admin makes"
    )

    # No TTL: a new account is visible on the next call and a deleted one gone at once.
    fresh = "1234567"
    (account_registry.ACCOUNTS_DIR / fresh).mkdir()
    assert fresh in account_registry.account_ids(), (
        "case10: a newly captured account was invisible — the id-set cache "
        "outlived the change it was supposed to notice"
    )
    (account_registry.ACCOUNTS_DIR / fresh).rmdir()
    assert fresh not in account_registry.account_ids(), (
        "case10: a DELETED account stayed in the master's authorised set"
    )

    real_stat = Path.stat
    (account_registry.ACCOUNTS_DIR / fresh).mkdir()
    frozen = real_stat(account_registry.ACCOUNTS_DIR)

    def _one_tick_stat(self, *a, **kw):
        return frozen if self == account_registry.ACCOUNTS_DIR else real_stat(self, *a, **kw)

    Path.stat = _one_tick_stat
    try:
        assert fresh in account_registry.account_ids()
        (account_registry.ACCOUNTS_DIR / fresh).rmdir()
        assert fresh not in account_registry.account_ids(), (
            "case10b: a DELETED account stayed authorised — mkdir+rmdir inside "
            "one timestamp tick left the cache stamp unchanged"
        )
    finally:
        Path.stat = real_stat

    def _slow_scan(self):
        for entry in real_iterdir(self):
            yield entry
            if entry.name == fresh:
                entry.rmdir()
                clock.time_ns = lambda: frozen.st_mtime_ns + account_registry._RACY_NS

    (account_registry.ACCOUNTS_DIR / fresh).mkdir()
    frozen = real_stat(account_registry.ACCOUNTS_DIR)
    account_registry._IDS_CACHE = None
    clock = SimpleNamespace(time_ns=lambda: frozen.st_mtime_ns)
    with (patch.object(Path, "stat", _one_tick_stat),
          patch.object(Path, "iterdir", _slow_scan),
          patch.object(account_registry, "time", clock)):
        assert fresh in account_registry.account_ids()
        assert fresh not in account_registry.account_ids(), "slow scan cached a deleted account"

    # A cold cache that cannot look must raise, never answer an empty set (empty reads as a verdict).
    account_registry._IDS_CACHE = None
    Path.iterdir = _emfile_iterdir
    try:
        account_registry.account_ids()
    except OSError as exc:
        assert exc.errno == errno.EMFILE, f"case11: wrong error: {exc!r}"
    else:
        raise AssertionError(
            "case11: account_ids() SWALLOWED an fd exhaustion and answered a "
            "set — a falsy default here is fail-open, not fail-closed"
        )
    finally:
        Path.iterdir = real_iterdir

    # Anonymous callers were waved through both layers: GET /admin/accounts returned 200 with no cookie.
    res = await _gate("/admin/accounts", signed_in=False)
    assert res.status_code == 401, \
        f"case12: an anonymous caller reached /admin/*: {res.status_code}"

    res = await _gate("/events", signed_in=False)
    assert res.status_code == 200, \
        f"case13: the fail-closed branch escaped its path prefix: {res.status_code}"

    os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
    try:
        res = await _gate("/admin/accounts", signed_in=False)
        assert res.status_code == 200, \
            f"case14: ALLOW_ANONYMOUS_ADMIN=1 did not re-open the gate: {res.status_code}"
    finally:
        del os.environ["ALLOW_ANONYMOUS_ADMIN"]

    await _case_img_needs_sign_in()

    res = await _gate("/admin/accounts", signed_in=True)
    assert res.status_code == 200, \
        f"case15: the gate 401'd a signed-in owner: {res.status_code}"

    for aid in (_MINE_UUID, _THEIRS_UUID, _THEIRS_ALIAS):
        (account_registry.ACCOUNTS_DIR / aid).mkdir()

    for method in ("GET", "DELETE"):
        for theirs in (_THEIRS_UUID, _THEIRS_UUID.upper()):
            for path in (f"/admin/vault/{theirs}/items", f"/admin/accounts/{theirs}"):
                res = await _gate(path, method=method)
                assert res.status_code == 403, \
                    f"case16: foreign Creator UUID {method} {path} was allowed: {res.status_code}"
        for mine in (_MINE_UUID, _MINE_UUID.upper()):
            res = await _gate(f"/admin/accounts/{mine}", method=method)
            assert res.status_code == 200, \
                f"case17: own Creator UUID {method} {mine} was blocked: {res.status_code}"

    for bad in (_THEIRS_UUID.upper(), "{" + _THEIRS_UUID + "}"):
        def _no_disk(self, *a, **kw):
            raise AssertionError(f"case18: {bad!r} touched disk at {self}")

        with patch.object(Path, "stat", _no_disk):
            try:
                account_registry.account_dir(bad)
            except account_registry.NotAnAccountId:
                pass
            else:
                raise AssertionError(f"case18: non-canonical UUID {bad!r} named an account dir")
            assert account_registry.is_account(bad) is False, \
                f"case18: non-canonical UUID {bad!r} resolved to an account"

    for method in ("GET", "DELETE"):
        res = await _gate(f"/api/of/v2/chats/{_THEIRS_UUID}", method=method, handler_status=501)
        assert res.status_code == 403, \
            f"case19: a foreign UUID {method} reached the Platform check: {res.status_code}"

    res = await _gate(f"/api/of/v2/chats/{_THEIRS_ALIAS}/messages")
    assert res.status_code == 200, \
        f"case20: a 16-digit Id alias was treated as an account id: {res.status_code}"

    for theirs in (_THEIRS_UUID, _THEIRS_UUID.upper()):
        res = await _gate("/admin/of-tracking-links", urlencode({"account_id": theirs}).encode())
        assert res.status_code == 403, \
            f"case16b: foreign Creator UUID {theirs} via ?account_id= was allowed: {res.status_code}"
    res = await _gate("/admin/of-tracking-links", urlencode({"account_id": _MINE_UUID.upper()}).encode())
    assert res.status_code == 200, f"case17b: own upper-case UUID via ?account_id= was blocked: {res.status_code}"

    for header in (_THEIRS_UUID, _THEIRS_UUID.upper(), _THEIRS, f"{_MINE_UUID},{_THEIRS_UUID}"):
        res = await _gate("/api/of/v2/chats", method="POST", handler_status=409,
                          headers=[(b"x-account-id", header.encode())])
        assert res.status_code == 403, \
            f"case21: foreign Creator {header!r} via X-Account-Id was allowed: {res.status_code}"
    for header in (_MINE_UUID, _MINE_UUID.upper(), _MINE):
        res = await _gate("/api/of/v2/chats", method="POST", headers=[(b"x-account-id", header.encode())])
        assert res.status_code == 200, \
            f"case21: own Creator {header!r} via X-Account-Id was blocked: {res.status_code}"

    for aid in (_MINE_UID, _THEIRS_UID, _THEIRS_SHORT_UID):
        (account_registry.ACCOUNTS_DIR / aid).mkdir()
    for theirs in (_THEIRS_UID, _THEIRS_SHORT_UID):
        for path, query, headers in (
            (f"/admin/vault/{theirs}/items", b"", None),
            (f"/admin/accounts/{theirs}", b"", None),
            ("/admin/of-tracking-links", urlencode({"account_id": theirs}).encode(), None),
            ("/admin/of-tracking-links", urlencode({"account_id": f"{_MINE_UID},{theirs}"}).encode(), None),
            ("/api/of/v2/chats", b"", [(b"x-account-id", theirs.encode())]),
            (f"/admin/accounts/{_MINE_UID}", b"", [(b"x-account-id", theirs.encode())]),
        ):
            res = await _gate(path, query, headers=headers)
            assert res.status_code == 403, \
                f"case24: foreign Creator uid {theirs} on {path} {query!r} {headers} was allowed: {res.status_code}"
    for path, query, headers in (
        (f"/admin/vault/{_MINE_UID}/items", b"", None),
        ("/admin/of-tracking-links", urlencode({"account_id": _MINE_UID}).encode(), None),
        ("/api/of/v2/chats", b"", [(b"x-account-id", _MINE_UID.encode())]),
    ):
        res = await _gate(path, query, headers=headers)
        assert res.status_code == 200, f"case25: own Creator uid on {path} was blocked: {res.status_code}"

    await _live_app_cases()

    print("[account_isolation_gate] all cases passed")


async def _live_app_cases() -> None:
    import _harness
    import account_health

    user = auth.AuthedUser(id_="u1", username="friend", account_ids=frozenset({_MINE, _MINE_UUID}))

    async def _deactivated(_aid):
        return True

    client = _harness.make_client()
    with (patch.object(server, "_get_request_user", lambda: user),
          patch.object(account_health, "is_deactivated", _deactivated)):
        res = client.post("/api/of/v2/chats/1/messages", json={"text": "x"},
                          headers={"X-Account-Id": _THEIRS_UUID.upper()})
        assert res.status_code == 403, \
            f"case22: live app told a stranger a foreign Creator is deactivated: {res.status_code} {res.text}"
        res = client.post("/api/of/v2/chats/1/messages", json={"text": "x"},
                          headers={"X-Account-Id": _MINE_UUID})
        assert res.status_code == 409, \
            f"case22: live app skipped the write guard for an own Creator: {res.status_code} {res.text}"
        res = client.get("/admin/of-tracking-links", params={"account_id": _THEIRS_UUID.upper()})
        assert res.status_code == 403, \
            f"case23: live app let a foreign Creator UUID through ?account_id=: {res.status_code} {res.text}"
        res = client.get("/admin/of-tracking-links", params={"account_id": f"{_MINE_UUID},{_THEIRS_UUID.upper()}"})
        assert res.status_code == 403, \
            f"case23: live app let a foreign Creator UUID through a comma ?account_id= list: {res.status_code} {res.text}"


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(account_registry.SESSIONS_DIR, ignore_errors=True)
        _TMP_DB.unlink(missing_ok=True)
    sys.exit(0)
