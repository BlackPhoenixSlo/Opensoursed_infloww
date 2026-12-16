from __future__ import annotations

import _harness

import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402

import tempfile  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import actor_token  # noqa: E402

KEYS = ("OI_CELL_ROLE", "OI_CELL_ACTOR_KEY_FILE", "OI_CELL_ACTOR_PUBKEY")


@contextlib.contextmanager
def _role(role: str, *, key: bool, pub: str | None = None):
    old = {k: os.environ.get(k) for k in KEYS}
    with tempfile.TemporaryDirectory() as t:
        made = actor_token.new_key(Path(t))
        os.environ["OI_CELL_ROLE"] = role
        os.environ.pop("OI_CELL_ACTOR_KEY_FILE", None)
        os.environ.pop("OI_CELL_ACTOR_PUBKEY", None)
        if key:
            os.environ["OI_CELL_ACTOR_KEY_FILE"] = str(Path(t) / "actor_ed25519.pem")
        if pub is not None:
            os.environ["OI_CELL_ACTOR_PUBKEY"] = pub or made
        try:
            yield made, Path(t)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v


def _refused(needle: str) -> None:
    try:
        actor_token.configure("acme")
    except SystemExit as e:
        assert needle in str(e.code), e.code
        return
    raise AssertionError(f"configure passed; expected a refusal naming {needle!r}")


def case_env_unset_imports_nothing_new() -> None:
    import auth
    import chatters  # noqa: F401
    assert auth._ACTOR is None


def case_round_trip_and_claims() -> None:
    with _role("control", key=True):
        actor_token.configure("acme")
        now = time.time()
        tok = actor_token.mint("user", "u1", ggen=7, now=now)
        c, why = actor_token.verify(tok, now)
        assert why == "" and c == actor_token.Claims("acme", "user", "u1", "u1", False, int(now), int(now) + 86400, 7,
                                                     iat_ms=int(now * 1000)), c
        imp, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=7, eff_id="u2", now=now), now)
        assert imp.ro is True and imp.eff_id == "u2"
        capped, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=7, eff_id="u2", now=now,
                                                        until=int(now) + 60), now)
        assert capped.exp == int(now) + 60, "impersonation TTL must cap the token"
        assert imp.exp - imp.iat <= actor_token.LEGACY_TTL_S, "a stopped impersonation must not outlive 15 min"

        def signed(**over) -> str:
            body = {"v": actor_token.VERSION, "agency": "acme", "kind": "user", "id": "u1", "eff_id": "u1",
                    "ro": False, "iat": int(now), "exp": int(now) + 86400, "ggen": 7, **over}
            raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
            return f"{actor_token._b64(raw)}.{actor_token._b64(actor_token._private.sign(raw))}"
        assert actor_token.verify(signed(), now)[0] is not None
        assert actor_token.verify(signed(accounts=["a1"]), now)[1] == "actor_invalid", "long pass with legacy accounts"
        assert actor_token.verify(signed(eff_id="u2", ro=True), now)[1] == "actor_invalid", "long impersonation pass"
        assert actor_token.verify(signed(accounts=["a1"], exp=int(now) + 900), now)[0] is not None
        held, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=7, now=now, tok=(3, "mcp", "read")), now)
        assert held.tok == (3, "mcp", "read"), held
        assert json.loads(actor_token._unb64(tok.split(".")[0]))["v"] == 1, "plain cookies keep the old version"
        claim = {"tok": {"id": 3, "name": "mcp", "access": "read"}}
        assert actor_token.verify(signed(**claim), now)[1] == "actor_invalid", "tok on the old version"
        assert actor_token.verify(signed(v=actor_token.TOK_VERSION), now)[1] == "actor_invalid", "new version, no tok"
        assert actor_token.verify(signed(v=actor_token.TOK_VERSION, **claim), now)[0].tok == (3, "mcp", "read")
        assert actor_token.verify(tok, int(now) + 86399)[0] is not None, "a chatter pass lasts a day"
        assert actor_token.verify(tok, int(now) + 86400)[1] == "actor_expired"
        assert actor_token.verify(tok, now - 120)[1] == "actor_invalid", "issued in the future"
        p, s = tok.split(".")
        forged = actor_token._b64(json.dumps({**json.loads(actor_token._unb64(p)), "id": "root"}).encode())
        assert actor_token.verify(f"{forged}.{s}", now)[1] == "actor_invalid"
        for junk in ("", "x", "a.b.c", f"{p}.", "%%%.%%%"):
            assert actor_token.verify(junk, now)[1] == "actor_invalid", junk
        actor_token.configure("other")
        assert actor_token.verify(tok, now)[1] == "actor_invalid", "another Agency's token"


def case_data_cell_verifies_but_cannot_mint() -> None:
    with _role("control", key=True) as (pub, _d):
        actor_token.configure("acme")
        tok = actor_token.mint("chatter", "c1", ggen=1)
    with _role("data", key=False, pub=pub):
        actor_token.configure("acme")
        assert actor_token.DATA and actor_token.verify(tok)[0].kind == "chatter"
        try:
            actor_token.mint("user", "u1", ggen=1)
        except RuntimeError:
            pass
        else:
            raise AssertionError("a data Cell minted a token")


def case_key_refusals() -> None:
    with _role("data", key=True):
        _refused("only the Control cell may hold the Actor token private key")
    with _role("control", key=True, pub=actor_token._b64(b"\x01" * 32)):
        _refused("does not match")
    with _role("data", key=False, pub="not-a-key"):
        _refused("not an Ed25519 public key")
    with _role("data", key=False):
        actor_token.configure("acme")
        assert actor_token.verify("a.b")[1] == "actor_invalid", "no key: every token refused"


def case_refusal_is_hard_only_on_data_cells() -> None:
    with _role("data", key=False, pub=""):
        actor_token.configure("acme")
        r = actor_token.refused("/admin/chats/recent", "actor_stale")
        assert r is not None and r.status_code == 401 and json.loads(r.body) == {"detail": {"error": "actor_stale"}}
        assert r.headers["cache-control"] == "no-store"
        assert actor_token.refused("/health", "actor_stale") is not None, "a stale pass on /health must renew"
        for p in ("/livez", "/fleet/agency-copy", "/share/x", "/t/x", "/auth/me", "/chatter/me"):
            assert actor_token.refused(p, "actor_stale") is None, p
    with _role("control", key=True):
        actor_token.configure("acme")
        assert actor_token.refused("/admin/chats/recent", "actor_stale") is None


def case_control_call_token_is_its_own_kind() -> None:
    with _role("control", key=True):
        actor_token.configure("acme")
        now = time.time()
        tok = actor_token.mint_call("leak-creator", now=now)
        assert actor_token.call_ok(f"Bearer {tok}", "leak-creator", now)
        assert not actor_token.call_ok(f"Bearer {tok}", "other", now)
        assert not actor_token.call_ok(f"Bearer {tok}", "leak-creator", now + actor_token.CALL_TTL_S)
        assert not actor_token.call_ok(None, "leak-creator", now)
        assert actor_token.verify(tok, now)[0] is None
        user = actor_token.mint("user", "u1", ggen=1, now=now)
        assert not actor_token.call_ok(f"Bearer {user}", "leak-creator", now)
        actor_token.configure("other-agency")
        assert not actor_token.call_ok(f"Bearer {tok}", "leak-creator", now)


def case_only_control_signs_cell_calls() -> None:
    with _role("data", key=False, pub="") as (made, _t):
        actor_token.configure("acme")
        try:
            actor_token.mint_call("leak-creator")
            raise AssertionError("a data Cell signed a Cell call")
        except RuntimeError:
            pass


def case_grant_change_ends_an_open_stream_without_its_frame() -> None:
    import asyncio
    import agency_copy
    import events
    with _role("control", key=True) as (pub, _d):
        actor_token.configure("acme")
        claims, _ = actor_token.verify(actor_token.mint("chatter", "c1", ggen=7))
    old = agency_copy._held

    class _Req:
        headers: dict = {}

        async def is_disconnected(self) -> bool:
            return False

    async def drive() -> float:
        gen = events.sse_stream(_Req(), "all", accounts=frozenset(), agencies=frozenset({"o1"}), actor=claims, since_gen=7)
        await gen.__anext__()
        await gen.__anext__()
        agency_copy._held = (time.time(), 8)
        t0 = time.monotonic()
        with contextlib.suppress(StopAsyncIteration):
            while time.monotonic() - t0 < 5:
                await asyncio.wait_for(gen.__anext__(), 5)
        return time.monotonic() - t0

    with _role("data", key=False, pub=pub):
        actor_token.configure("acme")
        agency_copy._held = (time.time(), 7)
        try:
            took = asyncio.run(drive())
        finally:
            agency_copy._held = old
    assert took < 2.5, f"stream outlived a grant_gen bump by {took:.1f} s (no frame sent)"


def case_pass_revocation_splits_the_same_second_by_ms() -> None:
    from datetime import datetime, timezone
    import session_stamps
    with _role("control", key=True):
        actor_token.configure("acme")
        stamp = datetime(2026, 12, 12, 10, 0, 0, 500000)
        t = stamp.replace(tzinfo=timezone.utc).timestamp()
        before, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=1, now=t - 0.2), t)
        after, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=1, now=t + 0.2), t)
        assert before.iat == after.iat, (before, after)
        assert session_stamps.session_revoked(before.iat_ms, stamp, False), "pass minted before the revoke in its second lived"
        assert not session_stamps.session_revoked(after.iat_ms, stamp, False), "pass minted after the revoke in its second refused"


def case_pass_revocation_ignores_the_host_timezone() -> None:
    from datetime import datetime, timezone
    import session_stamps
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Ljubljana"
    time.tzset()
    try:
        revoked_at = datetime.utcnow()
        iat = int(time.time()) - 1800
        assert session_stamps.session_revoked(iat * 1000, revoked_at, False), "a pass minted before revocation outlived it (UTC+1 host)"
        assert not session_stamps.session_revoked((iat + 3600) * 1000, revoked_at, False)
        spring = datetime(2026, 3, 29, 3, 10)
        before = int(datetime(2026, 3, 29, 2, 30, tzinfo=timezone.utc).timestamp())
        assert session_stamps.session_revoked(before * 1000, spring, False), "DST spring-forward hour: a pass from before the revoke lived"
        assert not session_stamps.session_revoked((before + 3600) * 1000, spring, False)
    finally:
        os.environ.pop("TZ", None)
        if old is not None:
            os.environ["TZ"] = old
        time.tzset()


def case_renew_reloads_a_chatter_cached_at_an_older_gen() -> None:
    import asyncio
    from unittest.mock import patch

    import chatter_identity_cache as ic
    import chatters
    from datetime import datetime
    from starlette.requests import Request
    from starlette.responses import Response

    def ident(accounts: set[str]):
        return chatters.ChatterIdentity("c1", "ann", None, None, frozenset({"o1"}), frozenset(accounts))

    async def gen(_s):
        return 6

    async def load(_cid):
        return ic.CachedIdentity(ident({"a2"}), None, None, datetime(2026, 1, 1), frozenset())
    doc = {"accounts": {"onlyfans:a1": "L", "onlyfans:a2": "L"}, "cells": {"L": {"legacy": True}}}
    with _role("control", key=True):
        actor_token.configure("acme")
        renew = next(r.endpoint for r in actor_token.router().routes if r.path == "/auth/actor")
        req = Request({"type": "http", "method": "POST", "path": "/auth/actor", "query_string": b"", "headers": []})
        req.state.chatter_gen = 5
        with patch.object(chatters, "get_request_chatter", return_value=ident({"a1", "a2"})), \
                patch.object(chatters, "load_identity", load), patch.object(actor_token, "grant_gen", gen), \
                patch.object(actor_token, "_placement", return_value=doc):
            body = asyncio.run(renew(req, resp := Response()))
        tok = resp.headers["set-cookie"].split(";")[0].partition("=")[2]
        claims, _ = actor_token.verify(tok)
        assert body["ggen"] == 6 and claims.accounts == frozenset({"a2"}), (body, claims)


def _iat_split():
    from datetime import datetime, timezone
    stamp = datetime(2026, 12, 16, 10, 0, 0, 500000)
    t = stamp.replace(tzinfo=timezone.utc).timestamp()
    return stamp, t


def case_chatter_pass_before_actors_valid_after_refused() -> None:
    import asyncio
    from datetime import datetime
    from unittest.mock import patch

    import chatter_identity_cache as ic
    import chatters
    stamp, t = _iat_split()
    with _role("control", key=True):
        actor_token.configure("acme")
        old, _ = actor_token.verify(actor_token.mint("chatter", "c1", ggen=1, now=t - 0.2), t)
        new, _ = actor_token.verify(actor_token.mint("chatter", "c1", ggen=1, now=t + 0.2), t)
    ident = chatters.ChatterIdentity("c1", "ann", None, None, frozenset({"o1"}), frozenset({"a1"}))

    def seen(valid_after):
        async def load(_cid):
            return ic.CachedIdentity(ident, None, valid_after, datetime(2026, 1, 1), frozenset())
        out = []
        with patch.object(chatters, "load_identity", load):
            for claims in (old, new):
                ic.invalidate()
                out.append(asyncio.run(actor_token.chatter_identity(claims)) is not None)
        ic.invalidate()
        return out
    assert seen(stamp) == [False, True], "pass minted before the device logout lived, or a fresh renew was refused"
    assert seen(None) == [True, True], "no actors_valid_after must refuse nothing"


def case_owner_pass_before_actors_valid_after_refused() -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch

    import agency_copy
    import auth
    stamp, t = _iat_split()
    with _role("control", key=True):
        actor_token.configure("acme")
        old, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=1, now=t - 0.2), t)
        new, _ = actor_token.verify(actor_token.mint("user", "u1", ggen=1, now=t + 0.2), t)

    def applied(valid_after, claims) -> bool:
        row = SimpleNamespace(id="u1", username="own", sessions_valid_after=None, actors_valid_after=valid_after,
                              is_admin=False, created_at=stamp)

        class _S:
            async def execute(self, _q):
                return SimpleNamespace(scalars=lambda: [row])

        async def ids(*_a):
            return frozenset({"a1"})

        async def missing(*_a):
            return False
        with patch.object(auth, "account_ids_for", ids), patch.object(agency_copy, "owner_missing", missing):
            return asyncio.run(auth.apply_actor(_S(), claims))
    assert not applied(stamp, old), "owner pass minted before the device logout lived"
    assert applied(stamp, new), "fresh renew after the device logout refused"
    assert applied(None, old), "no actors_valid_after must refuse nothing"


def case_bump_actors_sets_actors_valid_after() -> None:
    import asyncio
    import login_sessions

    class _S:
        def __init__(self):
            self.sent = []

        async def execute(self, q):
            self.sent.append(q)

    for kind, table in (("user", "users"), ("chatter", "chatters")):
        s = _S()
        asyncio.run(login_sessions.bump_actors(s, kind, "p1"))
        assert len(s.sent) == 1 and s.sent[0].table.name == table, s.sent
        assert "actors_valid_after" in s.sent[0].compile().params, s.sent[0].compile().params


_harness.run()
