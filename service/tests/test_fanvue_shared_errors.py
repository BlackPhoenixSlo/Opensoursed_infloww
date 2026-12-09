#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_g3_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"g" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import ast  # noqa: E402
import asyncio  # noqa: E402
import contextlib  # noqa: E402
import importlib  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

from sqlalchemy import delete  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import audiences  # noqa: E402
import fansly_backend  # noqa: E402
import fansly_shim  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_ids  # noqa: E402
import mass_broadcast_cache  # noqa: E402
import of_paging  # noqa: E402
import platforms  # noqa: E402
import relay_shim  # noqa: E402
import side_effect_gate  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, MassBroadcastCache, User, UserAccount  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "fanvue"))
import fanvue_shim  # noqa: E402
from fake_fanvue import FakeFanvue  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402

FAKE = FakeFanvue.seeded()
A = sorted(FAKE.creators)[0]
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()
_DAY = datetime(2026, 11, 1, tzinfo=timezone.utc)

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": A})
_verifier = f"verifier-{A}-{'x' * 20}"
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request(
    "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
    data={"grant_type": "authorization_code", "code": FAKE.consent(A, _challenge, _REDIRECT),
          "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep
fanvue_backend.cdn = FAKE.cdn


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_g3", password="pw")
        s.add_all([owner, Account(id=A, nickname=A)])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())

HTTP = _harness.make_client().__enter__()
assert HTTP.post("/auth/login", json={"username": "fanvue_g3", "password": "pw"}).status_code == 200
FANS = [f"00000000-0000-4000-8000-000a{i + 0x100:08x}" for i in range(60)]
for _i, _fan in enumerate(FANS):
    FAKE.add_fan(A, _fan, f"g3_fan_{_i}", f"G3 Fan {_i}")


def _list(n: int) -> tuple[str, int]:
    key = f"00000000-0000-4000-8000-000b{n:08x}"
    FAKE.add_custom_list(A, key, f"G3 {n}", _DAY, tuple(FANS))
    return key, fanvue_ids.to_alias(A, "list", key)


@contextlib.contextmanager
def _vanishes_after_first_page(key: str):
    path, real = f"/v1/chats/lists/custom/{key}", FAKE.handle

    def handle(method, url, **kw):
        r = real(method, url, **kw)
        if urlsplit(url).path == path:
            FAKE.creators[A].custom_lists.pop(key, None)
        return r
    FAKE.handle = handle
    try:
        yield
    finally:
        del FAKE.handle


@contextlib.contextmanager
def _built_mass_history():
    def mass_message_history(self, **_k):
        self._walk("/v1/chats/mass-messages", {"size": 50}, lambda m: True)
        return {"items": [{"id": 7, "date": datetime.now(timezone.utc).isoformat(), "text": "hi"}],
                "hasMore": False}
    real = fanvue_backend.Shim.__dict__["mass_message_history"]
    fanvue_backend.Shim.mass_message_history = mass_message_history
    try:
        yield
    finally:
        fanvue_backend.Shim.mass_message_history = real


async def _uncache() -> None:
    mass_broadcast_cache._WALKS.clear()
    async with get_session() as s:
        await s.execute(delete(MassBroadcastCache).where(MassBroadcastCache.account_id == A))


def _mass(method: str):
    path = "/admin/mass-messages/refresh" if method == "POST" else "/admin/mass-messages"
    return HTTP.request(method, path, headers={"X-Account-Id": A})


def case_a_fanvue_404_and_5xx_on_a_read_and_a_write_route_answer_the_house_shape_never_500():
    with _built_mass_history():
        for method in ("GET", "POST"):
            for status, body, want in ((404, {"error": "not_found"}, (404, "not_found")),
                                       (500, {"error": "Server_Exploded"}, (502, "upstream_error")),
                                       (503, {"error": "invalid_body"}, (502, "invalid_body"))):
                asyncio.run(_uncache())
                FAKE.fail(status, body, path="/v1/chats/mass-messages", times=2)
                r = _mass(method)
                FAKE._fails.clear()
                assert (r.status_code, r.json()["detail"]["upstream_status"], r.json()["detail"]["upstream_body"]) \
                    == (want[0], status, want[1]), (method, status, r.status_code, r.text)


def case_a_fanvue_error_with_a_cached_snapshot_serves_it_like_fanslys():
    with _built_mass_history():
        asyncio.run(_uncache())
        assert _mass("GET").status_code == 200
        mass_broadcast_cache._WALKS.clear()
        for method in ("GET", "POST"):
            FAKE.fail(500, {"error": "boom"}, path="/v1/chats/mass-messages", times=2)
            r = _mass(method)
            FAKE._fails.clear()
            assert r.status_code == 200, (method, r.status_code, r.text)
            assert [i["id"] for i in r.json()["items"]] == [7] and r.json()["incomplete"] is True, r.json()


def case_a_fanvue_404_and_5xx_on_the_list_members_read_answer_the_house_shape():
    key, alias = _list(1)
    for status, body, want in ((404, {"error": "not_found"}, (404, "not_found")),
                               (500, {"error": "Server_Exploded"}, (502, "upstream_error"))):
        FAKE.fail(status, body, path=f"/v1/chats/lists/custom/{key}")
        n = len(FAKE.requests)
        r = HTTP.get(f"/api/of/v2/lists/{alias}/users", headers={"X-Account-Id": A}, params={"limit": 20})
        FAKE._fails.clear()
        assert (r.status_code, r.json()) == (want[0], {"detail": {"upstream_status": status,
                                                                  "upstream_body": want[1]}}), (status, r.text)
        assert FAKE.requests[n]["path"] == f"/v1/chats/lists/custom/{key}", FAKE.requests[n:]


def case_a_fanvue_404_and_5xx_on_a_real_write_route_answer_the_house_shape_after_the_upstream_call():
    chats = HTTP.get("/api/of/v2/chats", headers={"X-Account-Id": A}, params={"limit": 10}).json()["list"]
    fan = chats[0]["withUser"]["id"]
    for status, body, want in ((404, {"error": "not_found"}, (404, "not_found")),
                               (500, {"error": "Server_Exploded"}, (502, "upstream_error"))):
        FAKE.fail(status, body)
        n = len(FAKE.requests)
        r = HTTP.post(f"/api/of/v2/chats/{fan}/mark-as-read", headers={"X-Account-Id": A})
        FAKE._fails.clear()
        assert (r.status_code, r.json()) == (want[0], {"detail": {"upstream_status": status,
                                                                  "upstream_body": want[1]}}), (status, r.text)
        sent = [(q["method"], q["path"]) for q in FAKE.requests[n:]]
        assert sent == [("PATCH", f"/v1/chats/{fanvue_ids.to_uuid(A, 'fan', fan)}")], sent


def case_a_list_gone_mid_walk_raises_the_shared_list_gone_and_the_route_answers_501_like_fansly():
    key, alias = _list(2)
    with _vanishes_after_first_page(key):
        r = HTTP.get(f"/api/of/v2/lists/{alias}/users", headers={"X-Account-Id": A},
                     params={"limit": 20, "offset": 40})
    assert r.status_code == 501 and r.json()["error"] == "fanvue", r.text
    assert "is not on Fanvue" in r.json()["detail"] and key not in r.text, r.text


def case_a_list_gone_mid_walk_is_handled_at_the_paging_and_gate_sites_like_fanslys():
    client = fanvue_backend.get_client(A)
    key, alias = _list(3)
    with _vanishes_after_first_page(key):
        try:
            of_paging.list_audience(client, alias, list_page=platforms.FANVUE.list_page)
        except relay_shim.ListGone as e:
            assert audiences.lacks_reason(e) == "platform_lacks:list_users_in:unknown_list"
        else:
            raise AssertionError("a list gone mid-walk read as an audience")
    key, alias = _list(4)
    with _vanishes_after_first_page(key):
        audience = side_effect_gate.broadcast_audience(client, A, alias)
    assert audience is not None and not audience.complete and not audience.member_ids, audience


def case_a_first_page_404_is_still_not_found_not_list_gone():
    r = HTTP.get(f"/api/of/v2/lists/{fanvue_ids.to_alias(A, 'list', '00000000-0000-4000-8000-000bffffffff')}/users",
                 headers={"X-Account-Id": A})
    assert r.status_code == 404, r.text


def case_list_gone_and_the_marker_factory_live_only_in_the_shared_relay_module():
    old = {fansly_shim: ("ListGone", "marker_calls", "platform_live_check", "refusing_marker"),
           fanvue_shim: ("ListGone", "refusing_marker"), of_paging: ("ListGone",),
           fansly_backend: ("ListGone",), fanvue_backend: ("ListGone",)}
    for module, names in old.items():
        assert not [n for n in names if hasattr(module, n)], (module.__name__, [n for n in names if hasattr(module, n)])
    assert fansly_shim.platform_unsupported.__module__ == fanvue_shim.platform_blocked.__module__ == "relay_shim"
    sources = [p for d in ("service", "fansly", "fanvue", "scripts") for p in (ROOT / d).rglob("*.py")
               if "node_modules" not in p.parts]
    for p in sources:
        tree = ast.parse(p.read_text())
        defs = {n.name for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef))}
        if p.name != "relay_shim.py" and "tests" not in p.parts:
            assert not defs & {"ListGone", "refusing_marker", "_refusing_marker"}, (p, defs)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and {a.name for a in n.names} & {"ListGone", "marker_calls",
                                                                             "platform_live_check", "refusing_marker"}:
                assert n.module == "relay_shim", (p, n.lineno, n.module)
            if isinstance(n, ast.Attribute) and n.attr in ("ListGone", "marker_calls"):
                assert isinstance(n.value, ast.Name) and n.value.id == "relay_shim", (p, n.lineno)


def _platform_of() -> dict[type, str]:
    out = {platforms.API_ERRORS[0]: "onlyfans"}
    for p in platforms.ALL:
        if p.backend is not None:
            out |= {cls: p.key for cls in platforms.backend_errors(p.backend)}
    return out


def _platforms_named(tree: ast.AST) -> Callable[[ast.expr], str | None]:
    roots = _platform_of()
    bound: dict[str, object] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                with contextlib.suppress(ImportError):
                    bound[a.asname or a.name.split(".")[0]] = importlib.import_module(a.asname and a.name
                                                                                      or a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            with contextlib.suppress(ImportError):
                module = importlib.import_module(n.module)
                bound |= {a.asname or a.name: getattr(module, a.name, None) for a in n.names}

    def platform(e: ast.expr) -> str | None:
        if isinstance(e, ast.Name):
            obj = bound.get(e.id)
        elif isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id in bound:
            obj = getattr(bound[e.value.id], e.attr, None)
        elif isinstance(e, ast.Attribute):
            return "a backend" if e.attr in ("APIError", "ERRORS") else None
        else:
            return None
        if isinstance(obj, tuple):
            return next((roots[c] for c in obj if c in roots), None)
        return roots.get(obj) if isinstance(obj, type) else None
    return platform


def case_the_registry_tuple_holds_every_backends_errors_and_the_relay_maps_each():
    import server
    assert platforms.API_ERRORS[0].__name__ == "OFAPIError"
    every = [cls for b in platforms.backends() for cls in platforms.backend_errors(b)]
    assert list(platforms.API_ERRORS[1:]) == every and fanvue_backend.UnknownAlias in every
    assert all(cls in server.app.exception_handlers for cls in every)


def case_no_production_tuple_lists_errors_of_two_platforms_by_hand():
    for p in (ROOT / "service").rglob("*.py"):
        if "tests" in p.parts or "migrations" in p.parts:
            continue
        tree = ast.parse(p.read_text())
        platform = _platforms_named(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.Tuple):
                named = {k for e in n.elts if (k := platform(e))}
                assert len(named) < 2, (str(p.relative_to(ROOT)), n.lineno, sorted(named))


def case_no_g3_catch_site_names_a_platform_error_in_a_tuple():
    for rel in ("service/of_paging.py", "service/server.py", "service/side_effect_gate.py"):
        tree = ast.parse((ROOT / rel).read_text())
        platform = _platforms_named(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.ExceptHandler) and isinstance(n.type, ast.Tuple):
                named = [ast.unparse(e) for e in n.type.elts if platform(e)]
                assert not named, (rel, n.lineno, named)


if __name__ == "__main__":
    _harness.run()
