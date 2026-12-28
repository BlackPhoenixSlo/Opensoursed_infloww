#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

import ast  # noqa: E402
import asyncio  # noqa: E402
import dataclasses  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import accounts  # noqa: E402
import fansly_backend  # noqa: E402
import fanvue_backend  # noqa: E402
import img_api  # noqa: E402
import loyalfans_backend  # noqa: E402
import permissions  # noqa: E402
import platform_metadata  # noqa: E402
import platforms  # noqa: E402
import privacy_backend  # noqa: E402
import settings_api  # noqa: E402
import settings_schema  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from of_client import OF_CDN_SUFFIXES  # noqa: E402

LACK_REASONS = {
    "REFERRALS": "platform_lacks:referrals",
    "WALL_MEDIA": "platform_lacks:wall_media",
    "SERVER_SCHEDULE": "platform_lacks:server_schedule",
    "NEAR_SCHEDULE_MEDIA": "platform_lacks:near_schedule_media",
    "HISTORY_UNREAD_GATE": "platform_lacks:history_unread_gate",
    "ONLINE_SUBSCRIBERS": "platform_lacks:online_subscribers",
    "UNREAD_TOTAL": "platform_lacks:unread_total",
    "SHARED_REFRESH": "platform_lacks:shared_refresh",
    "TIP_LEDGER": "platform_lacks:tip_ledger",
    "PURCHASE_LINKAGE": "platform_lacks:purchase_linkage",
    "RENEWAL_STATE": "platform_lacks:renewal_state",
    "LAPSE_DETECTION": "platform_lacks:lapse_detection",
    "RETURN_DETECTION": "platform_lacks:return_detection",
    "PROMOTION_TYPE": "platform_lacks:promotion_type",
    "THREAD_PEEK": "platform_lacks:thread_peek",
}


def case_get_and_require_resolve_every_key():
    for key, want in [(None, platforms.ONLYFANS), ("", platforms.ONLYFANS), ("  ", platforms.ONLYFANS),
                      ("onlyfans", platforms.ONLYFANS), ("OnlyFans", platforms.ONLYFANS),
                      (" onlyfans ", platforms.ONLYFANS), ("fansly", platforms.FANSLY),
                      ("privacy", platforms.PRIVACY), ("Privacy", platforms.PRIVACY),
                      ("loyalfans", platforms.LOYALFANS), ("LoyalFans", platforms.LOYALFANS),
                      (["onlyfans"], platforms.ONLYFANS), ({"key": "fansly"}, platforms.ONLYFANS),
                      (42, platforms.ONLYFANS)]:
        assert platforms.get(key) is want and platforms.require(key) is want, (key, platforms.get(key))
    unknown = platforms.get("myspace")
    assert isinstance(unknown, platforms.UnknownPlatform) and unknown not in platforms.ALL, unknown
    assert (unknown.key, unknown.label, unknown.backend, unknown.lacks) == (
        "myspace", "Unknown platform", None, frozenset(platforms.Lack)), unknown
    try:
        platforms.require("myspace")
    except ValueError as e:
        assert isinstance(e, platforms.UnknownPlatformKey) and str(e) == "platform_unknown:myspace", e
    else:
        raise AssertionError("require('myspace') must raise")


def case_for_account_reads_get_platform_at_call_time():
    orig = accounts.get_platform
    try:
        for key, want in [(None, platforms.ONLYFANS), ("onlyfans", platforms.ONLYFANS),
                          ("fansly", platforms.FANSLY), ("privacy", platforms.PRIVACY),
                          ("loyalfans", platforms.LOYALFANS), ("myspace", platforms.UnknownPlatform("myspace"))]:
            accounts.get_platform = lambda aid, k=key: k
            assert platforms.for_account("acc_1") == want, (key, platforms.for_account("acc_1"))
        for name in ("send_message", "get_chats", "no_such_method"):
            assert platforms.refusal_for_account("acc_1", name) == "platform_unknown:myspace", name
    finally:
        accounts.get_platform = orig


def case_keys_and_session_files():
    assert platforms.ALL == (platforms.ONLYFANS, platforms.FANSLY, platforms.FANVUE, platforms.PRIVACY,
                             platforms.LOYALFANS), platforms.ALL
    assert platforms.KEYS == ("onlyfans", "fansly", "fanvue", "privacy", "loyalfans"), platforms.KEYS
    assert platforms.SESSION_FILES == ("latest.json", "fansly_session.json", "fanvue_session.json",
                                       "privacy_session.json", "loyalfans_session.json"), platforms.SESSION_FILES
    assert (platforms.ONLYFANS.label, platforms.FANSLY.label, platforms.FANVUE.label, platforms.PRIVACY.label,
            platforms.LOYALFANS.label) == ("OF", "Fansly", "Fanvue", "privacy.com.br", "LoyalFans")


def case_privacy_entry_names_its_backend_login_and_proxy_choice():
    p = platforms.PRIVACY
    assert (p.backend, p.login, p.bind_login_proxy, p.free_follow) == (
        privacy_backend, "remote_login_privacy", False, False), p


def case_loyalfans_entry_names_what_is_true_of_the_site():
    p = platforms.LOYALFANS
    assert (p.backend, p.login, p.bind_login_proxy, p.free_follow, p.usd_ledger, p.dm_tip_books_sale) == (
        loyalfans_backend, "remote_login_loyalfans", False, False, True, False), p
    assert p.open_kinds == frozenset()
    assert (p.unread_is_ours, p.unread_follows_api, p.hooks_once_per_message, p.dm_send_ledger,
            p.heals_sends_by_time, p.adjacent_message_ids) == (True, False, True, True, False, False), p


def case_no_platform_both_owns_its_unread_state_and_follows_the_sites():
    assert not [p.key for p in platforms.ALL if p.unread_is_ours and p.unread_follows_api]


def case_a_platform_with_two_unread_sources_cannot_be_built():
    for p, other in ((platforms.FANVUE, {"unread_is_ours": True}), (platforms.LOYALFANS, {"unread_follows_api": True})):
        try:
            dataclasses.replace(p, **other)
        except ValueError:
            continue
        raise AssertionError(f"{p.key} was built with two sources")


def case_a_platform_that_owns_its_unread_needs_the_pollers_settled_mark():
    try:
        dataclasses.replace(platforms.PRIVACY, unread_is_ours=True)
    except ValueError:
        return
    raise AssertionError("built without backend.settled_before")


def case_backends_are_fansly_fanvue_privacy_and_loyalfans():
    assert platforms.ONLYFANS.backend is None
    assert platforms.backends() == (fansly_backend, fanvue_backend, privacy_backend,
                                    loyalfans_backend), platforms.backends()


CONTRACT = ("get_client", "drop", "ws", "revenue_tick", "check_sendable", "APIError", "Shim")


def case_every_backend_exposes_the_contract():
    for mod in platforms.backends():
        missing = [n for n in CONTRACT if not hasattr(mod, n)]
        assert not missing, (mod.__name__, missing)
        assert isinstance(mod.Shim, type) and issubclass(mod.APIError, Exception), mod.__name__


def case_pasted_session_routes_come_from_the_registry():
    __import__("server")
    import accounts_admin_api
    from fastapi import APIRouter, FastAPI, HTTPException
    from pydantic import BaseModel

    from audit_log import credential_write

    routes = {(m, r.path): r for r in accounts_admin_api.router.routes for m in r.methods}
    for route, key in platform_metadata.PASTED_SESSION_PLATFORMS.items():
        backend = platforms.get(key).backend
        assert isinstance(backend.PasteBody, type) and callable(backend.paste_session), key
        assert {"nickname", "make_active"} <= set(backend.PasteBody.model_fields), key
        r = routes[tuple(route.split(" ", 1))]
        assert r.endpoint.__name__ == f"bootstrap_{key}_session", route
        assert credential_write in [d.call for d in r.dependant.dependencies], route

    class _MymSessionBody(BaseModel):
        accountId: str
        nickname: str | None = None
        make_active: bool = True

    class Refused(ValueError):
        pass

    def paste_session(body):
        if body.accountId == "bad":
            raise Refused("not this one")
        return body.accountId, {"token": "t"}

    fake = type("mym_backend", (), {"PasteBody": _MymSessionBody, "paste_session": staticmethod(paste_session),
                                    "SessionRefused": Refused})
    router = APIRouter()
    accounts_admin_api.paste_route(router, "mym", fake)
    (r,) = router.routes
    assert (r.path, r.methods, r.endpoint.__name__) == ("/admin/session/mym", {"POST"}, "bootstrap_mym_session")
    assert credential_write in [d.call for d in r.dependant.dependencies]
    app = FastAPI()
    app.include_router(router)
    body = app.openapi()["paths"]["/admin/session/mym"]["post"]["requestBody"]
    assert body["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/_MymSessionBody"}, body
    calls = []
    orig = accounts_admin_api._link_pasted
    accounts_admin_api._link_pasted = lambda *a, **kw: calls.append((a, kw)) or {"ok": True}
    try:
        assert r.endpoint(_MymSessionBody(accountId="42", nickname="n")) == {"ok": True}
        assert calls == [(("mym", fake, {"token": "t"}, "42"), {"nickname": "n", "make_active": True})], calls
        try:
            r.endpoint(_MymSessionBody(accountId="bad"))
        except HTTPException as e:
            assert (e.status_code, e.detail) == (400, "not this one"), e
        else:
            raise AssertionError("SessionRefused must answer 400")
    finally:
        accounts_admin_api._link_pasted = orig


def case_lack_values_equal_names():
    assert {m.name for m in platforms.Lack} == set(LACK_REASONS), [m.name for m in platforms.Lack]
    for m in platforms.Lack:
        assert m.value == m.name and m == m.name, m
    assert platforms.ONLYFANS.lacks == frozenset()
    assert platforms.FANSLY.lacks == frozenset(platforms.Lack) - {platforms.Lack.THREAD_PEEK}, platforms.FANSLY.lacks
    assert platforms.PRIVACY.lacks == frozenset(platforms.Lack), platforms.PRIVACY.lacks
    assert platforms.LOYALFANS.lacks == frozenset(platforms.Lack), platforms.LOYALFANS.lacks


def case_lack_reason_is_lower_case_platform_lacks():
    for m in platforms.Lack:
        assert platforms.lack_reason(m) == LACK_REASONS[m.name], (m, platforms.lack_reason(m))


def case_free_follow_only_on_fansly():
    assert [p.key for p in platforms.ALL if p.free_follow] == ["fansly"]


def case_img_hosts_come_from_backends():
    assert img_api._ALLOWED_CDN_SUFFIXES == OF_CDN_SUFFIXES + tuple(
        s for b in platforms.backends() for s in getattr(b, "CDN_SUFFIXES", ())), img_api._ALLOWED_CDN_SUFFIXES
    assert img_api._ALLOWED_CDN_SUFFIXES == OF_CDN_SUFFIXES + (".fansly.com", ".fanvue.com")
    for b in platforms.backends():
        for attr in ("CDN_SUFFIXES", "MEDIA_HOSTS", "PUBLIC_MEDIA_HOSTS"):
            decl = getattr(b, attr, ())
            assert not isinstance(decl, str) and all(isinstance(h, str) and "." in h for h in decl), (b.__name__, attr)
        assert all(s.startswith(".") for s in getattr(b, "CDN_SUFFIXES", ())), b.__name__
    own = [b for b in platforms.backends() if getattr(b, "MEDIA_HOSTS", ())]
    for b in own:
        assert isinstance(b.Shim, type) and isinstance(b.AUTH_HOST, str), b.__name__
        assert callable(b.media_url_ok) and callable(b.fetch_media), b.__name__
    hosts = [h for b in own for h in b.MEDIA_HOSTS]
    assert len(hosts) == len(set(hosts)), hosts
    assert not [h for h in hosts if h.endswith(img_api._ALLOWED_CDN_SUFFIXES)], hosts
    names = {b.__name__ for b in platforms.backends()}
    tree = ast.parse((_SERVICE / "img_api.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & names, imported & names


IMG_DECISIONS = {
    "https://cdn2.onlyfans.com/files/a.jpg": "ok",
    "https://static2.onlyfans.com/a.jpg": "ok",
    "https://public.onlyfans.com/a.jpg": "ok",
    "https://x.ofcdn.com/a.jpg": "ok",
    "https://a.mycdn.dev/a.jpg": "ok",
    "https://onlyfans.com.evil.example/a.jpg": "host not allowed",
    "https://evilonlyfans.com/a.jpg": "host not allowed",
    "https://cdn3.fansly.com/a.jpg": "ok",
    "https://fansly.com/a.jpg": "host not allowed",
    "https://evilfansly.com/a.jpg": "host not allowed",
    "https://media.fanvue.com/a.jpg": "ok",
    "https://fanvue.com/a.jpg": "host not allowed",
    "https://image.privacy.com.br/w64/x": "ok",
    "https://cdn.privacy.com.br/static/a.png": "ok",
    "https://service.privacy.com.br/media/image/chat/view/c1?roomId=r1&messageId=m1": "ok",
    "https://service.privacy.com.br/profile/Users": "host not allowed",
    "http://image.privacy.com.br/w64/x": "host not allowed",
    "https://x.privacy.com.br/a.webp": "host not allowed",
    "https://evil.example/a.jpg": "host not allowed",
    "ftp://cdn2.onlyfans.com/a.jpg": "bad scheme",
}


class _Passed(Exception):
    pass


def _img_decision(u: str) -> str:
    def passed(*_a, **_k):
        raise _Passed

    saved = (img_api._gate_request_account, img_api._get_client, img_api._serve_if_cached)
    img_api._gate_request_account = img_api._get_client = img_api._serve_if_cached = passed
    try:
        asyncio.run(img_api.proxy_image(SimpleNamespace(headers={}, query_params={}), u=u, media_id=None))
    except _Passed:
        return "ok"
    except HTTPException as e:
        return e.detail
    finally:
        img_api._gate_request_account, img_api._get_client, img_api._serve_if_cached = saved
    raise AssertionError(u)


def case_img_allows_and_refuses_the_same_hosts_per_platform():
    got = {u: _img_decision(u) for u in IMG_DECISIONS}
    assert got == IMG_DECISIONS, {u: d for u, d in got.items() if d != IMG_DECISIONS[u]}


_SERVICE = Path(__file__).resolve().parents[1]
ALLOWED = {
    "platform_metadata.py", "platforms.py", "accounts.py", "fansly_backend.py", "fanvue_backend.py", "fanvue_webhook_api.py", "fansly_revenue.py", "remote_login_fansly.py",
    "privacy_backend.py", "privacy_revenue.py", "remote_login_privacy.py",
    "loyalfans_backend.py", "remote_login_loyalfans.py",
    "accounts_admin_api.py",
    "automations/_outbound_guard.py",
    "of_restricted_words.py",
}


def _is_get_platform_call(n: ast.AST) -> bool:
    if not isinstance(n, ast.Call):
        return False
    f = n.func
    return ((isinstance(f, ast.Name) and f.id == "get_platform")
            or (isinstance(f, ast.Attribute) and f.attr == "get_platform"))


def _entry_names(p: platforms.Platform) -> list[str]:
    return [n for n, v in vars(platforms).items() if v is p and n.isupper()]


def _probes() -> tuple[set[str], set[str]]:
    others = [p for p in platforms.ALL if p is not platforms.ONLYFANS]
    words = {w.lower() for p in others for w in (p.key, p.label)}
    return words, {n for p in others for n in _entry_names(p)}


def scan(source: str) -> list[int]:
    words, names = _probes()
    hits: set[int] = set()
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.lower() in words:
            hits.add(n.lineno)
        elif ((isinstance(n, ast.Name) and n.id in names)
              or (isinstance(n, ast.Attribute) and n.attr in names)):
            hits.add(n.lineno)
        elif isinstance(n, ast.Compare) and any(
                _is_get_platform_call(o) for o in (n.left, *n.comparators)):
            hits.add(n.lineno)
    return sorted(hits)


def scan_tree(root: Path = _SERVICE) -> dict[tuple[str, str], list[int]]:
    found: dict[tuple[str, str], list[int]] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith("tests/") or rel in ALLOWED:
            continue
        src = path.read_text(encoding="utf-8")
        lines = src.splitlines()
        for ln in scan(src):
            found.setdefault((rel, lines[ln - 1].strip()), []).append(ln)
    return found


def case_scan_passes_on_todays_tree():
    found = scan_tree()
    assert not found, "\n  ".join(
        ["Platform-key comparison outside the registry; ask platforms instead:",
         *(f"{rel}:{ln}  {text}" for (rel, text), lns in found.items() for ln in lns)])


_ROOT = _SERVICE.parent
_HOME = {"service/platforms.py", "service/platform_metadata.py"}
SHARED_MENTIONS = {
    "deploy/fleet/fleet.py": (28, "Fanvue OAuth app keyring, link/callback routes + webhook route"),
    "service/accounts_admin_api.py": (4, "Fanvue unlink hook"),
    "service/audit_log.py": (2, "Fanvue webhook + OAuth bodies kept out of the audit log"),
    "service/automations/_outbound_guard.py": (1, "competitor-name content filter, not a platform switch"),
    "service/automations/mass_premade.py": (4, "local named fansly holds broadcast_gated()"),
    "service/automations/scrape_chats.py": (3, "Fanvue request-priority token"),
    "service/automations/send_mass_message.py": (11, "local named fansly holds broadcast_gated()"),
    "service/cell_mode.py": (1, "signed Fanvue webhook passes the Cell route guard"),
    "service/chatters.py": (1, "chatters blocked from the Fanvue OAuth admin"),
    "service/db/models.py": (9, "Fanvue-only tables"),
    "service/db_retention.py": (4, "Fanvue webhook retention window"),
    "service/of_restricted_words.py": (1, "word in OnlyFans' banned-word list"),
    "service/of_stats_api.py": (3, "Fanvue-only stats endpoints"),
    "service/of_tracking_api.py": (4, "Fanvue backend errors caught"),
    "service/own_data.py": (4, "export of Fanvue/Privacy-only tables"),
    "service/permissions.py": (1, "Fanvue webhook route left unmapped (UNMAPPED)"),
    "service/remote_login_api.py": (1, "proxy-choice help text"),
    "service/secrets_store.py": (13, "Fanvue OAuth app secrets"),
    "service/send_ops.py": (15, "Privacy daily mass quota"),
    "service/server.py": (27, "Fanvue OAuth/webhook routes; one-off role-widening migrations"),
    "service/settings_api.py": (13, "one-off role-widening migrations; manager-flag docs"),
    "service/settings_schema.py": (4, "with_fanvue keeps its name: public-sync settings_api patch context"),
}


def _home(rel: str, keys: tuple[str, ...]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel in _HOME or any(name.startswith(f"{k}_") or name == f"remote_login_{k}.py" for k in keys)


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body:
            b = n.body[0]
            if isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant) and isinstance(b.value.value, str):
                out.add(id(b.value))
    return out


def _texts(n: ast.AST) -> list[str]:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return [n.value]
    if isinstance(n, ast.Name):
        return [n.id]
    if isinstance(n, ast.Attribute):
        return [n.attr]
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [n.name]
    if isinstance(n, ast.arg):
        return [n.arg]
    if isinstance(n, ast.alias):
        return [n.name, n.asname or ""]
    if isinstance(n, ast.ImportFrom):
        return [n.module or ""]
    if isinstance(n, ast.keyword):
        return [n.arg or ""]
    return []


def mention_lines(source: str, keys: tuple[str, ...]) -> set[int]:
    word = re.compile(r"(?=(%s))" % "|".join(map(re.escape, keys)), re.I)

    def named(t: str) -> bool:
        for m in word.finditer(t):
            s, e = m.start(1), m.end(1)
            starts = s == 0 or not t[s - 1].isalpha() or (
                t[s].isupper() and (t[s - 1].islower() or (s + 1 < len(t) and t[s + 1].islower())))
            if starts and (e == len(t) or not t[e].islower()):
                return True
        return False

    tree = ast.parse(source)
    skip = _docstrings(tree)
    return {n.lineno for n in ast.walk(tree) if id(n) not in skip and any(named(t) for t in _texts(n))}


def shared_mentions(root: Path = _ROOT, keys: tuple[str, ...] = ()) -> dict[str, int]:
    keys = keys or tuple(k for k in platforms.KEYS if k != platforms.ONLYFANS.key)
    found = {}
    for base in ("service", "deploy/fleet"):
        for path in sorted((root / base).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or "/tests/" in rel or "/migrations/" in rel or _home(rel, keys):
                continue
            n = len(mention_lines(path.read_text(encoding="utf-8"), keys))
            if n:
                found[rel] = n
    return found


def mention_problems(found: dict[str, int], allowed: dict[str, tuple[int, str]]) -> list[str]:
    out = [f"{rel}: {n} line(s) name a platform; derive from the registry or add an entry with a reason"
           for rel, n in found.items() if rel not in allowed]
    out += [f"{rel}: {found[rel]} > {cap} lines naming a platform; derive it, or raise the cap with a reason"
            for rel, (cap, _) in allowed.items() if found.get(rel, 0) > cap]
    out += [f"{rel}: no platform names left; drop its entry" for rel in allowed if rel not in found]
    return out


def case_platform_names_stay_in_their_own_modules():
    present = {rel: v for rel, v in SHARED_MENTIONS.items() if (_ROOT / rel).exists()}
    problems = mention_problems(shared_mentions(), present)
    assert not problems, "\n  ".join(["Platform names in shared code (docs/platform-recipe.md):", *problems])


def case_platform_mention_guard_catches_a_new_key():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "service").mkdir()
        (root / "deploy/fleet").mkdir(parents=True)
        (root / "service/mym_backend.py").write_text('SESSION = "mym"\n')
        (root / "service/server.py").write_text(
            '"""mym is a platform."""\n# mym\nif key == "mym":\n    route = "/admin/mym_link"\n')
        found = shared_mentions(root, ("mym",))
        assert found == {"service/server.py": 2}, found
        assert mention_problems(found, {}) == [
            "service/server.py: 2 line(s) name a platform; derive from the registry or add an entry with a reason"]
        assert mention_problems(found, {"service/server.py": (2, "r")}) == []
        assert mention_problems(found, {"service/server.py": (1, "r")})[0].startswith("service/server.py: 2 > 1")
        assert mention_problems({}, {"service/server.py": (2, "r")}) == [
            "service/server.py: no platform names left; drop its entry"]
        assert mention_problems(found, {"service/server.py": (3, "r")}) == []
        assert _home("service/remote_login_mym.py", ("mym",)) and not _home("service/remote_login_mym_x.py", ("mym",))
        assert mention_lines("class MymThing:\n    pass\nx = myMym\ny = mymx\n", ("mym",)) == {1, 3}
        assert mention_lines("x = MyM\ny = LoyalFans\nz = MyMClient()\nw = XMLFanVue\nv = mymx\n",
                             ("mym", "loyalfans", "fanvue")) == {1, 2, 3, 4}


def case_manager_pages_come_from_page_modules_and_match_the_app_nav():
    nav_ts = (_ROOT / "app/lib/navData.ts").read_text()
    for key in platform_metadata.MANAGER_PLATFORMS:
        pages = importlib.import_module(f"{key}_pages").PAGES
        assert settings_schema.MANAGER_PAGES[key] is pages and (pages or key == platforms.LOYALFANS.key), key
        for page, (label, prefixes, of) in pages.items():
            assert isinstance(label, str) and isinstance(prefixes, tuple) and of in permissions.PAGE_MAP, page
        if not pages:
            assert re.search(rf"^  {key}: \{{.* pages: \[\],", nav_ts, re.M), f"app/lib/navData.ts gives {key} pages"
            continue
        assert {permissions._PAGE_PLATFORM[p] for p in pages} == {key}, key
        const = f"export const {key.upper()}_PAGES = ["
        assert const in nav_ts, f"app/lib/navData.ts lacks {const}"
        block = nav_ts.split(const, 1)[1].split("] as const;", 1)[0]
        rows = re.findall(r'\{ label: "([^"]+)", href: "([^"]+)", of: "([^"]+)" \}', block)
        assert [(h, label, of) for label, h, of in rows] == [(p, v[0], v[2]) for p, v in pages.items()], key
    assert list(settings_schema.MANAGER_PAGES) == list(platform_metadata.MANAGER_PLATFORMS)


_GOLDEN = Path(__file__).with_name("test_platform_registry.page_grants.golden.json")


def manager_page_rows() -> dict:
    manager = permissions._PAGE_PLATFORM
    return {
        "PLATFORM_PAGE_OF": [[p, of] for p, of in settings_schema.PLATFORM_PAGE_OF.items()],
        "_PAGE_PLATFORM": [[p, key] for p, key in manager.items()],
        "PAGE_MAP": [[p, label, list(prefixes)] for p, (label, prefixes) in permissions.PAGE_MAP.items()
                     if p in manager],
        "READ_ONLY_GRANTS": [[p, sorted(g)] for p, g in permissions.READ_ONLY_GRANTS.items() if p in manager],
        "with_fanvue": {
            **{f"BUILT_IN_ROLE_DEFAULTS.{r}": [p for p in d["pages"] if p in manager]
               for r, d in settings_schema.BUILT_IN_ROLE_DEFAULTS.items()},
            **{f"ROLE_PRESETS.{d['id']}": [p for p in d["pages"] if p in manager] for d in settings_api.ROLE_PRESETS},
        },
    }


def case_manager_page_rows_equal_the_pre_split_golden():
    if os.environ.get("WRITE_GOLDEN"):
        _GOLDEN.write_text(json.dumps(manager_page_rows(), indent=1) + "\n", encoding="utf-8")
    got, want = manager_page_rows(), json.loads(_GOLDEN.read_text(encoding="utf-8"))
    pinned = {p for p, _ in want["_PAGE_PLATFORM"]}
    got = {name: {k: [p for p in rows[k] if p in pinned] for k in want[name] if k in rows}
           if isinstance(rows, dict) else [r for r in rows if r[0] in pinned] for name, rows in got.items()}
    for name in want:
        assert got[name] == want[name], name
    assert list(got) == list(want)


def case_app_manager_platforms_match_the_registry():
    src = (Path(__file__).resolve().parents[2] / "app/lib/featureFlags.ts").read_text()
    listed = re.search(r"MANAGER_PLATFORMS = \[([^\]]*)\]", src)
    assert listed, "app/lib/featureFlags.ts lost MANAGER_PLATFORMS"
    items = [t.strip() for t in listed.group(1).split(",") if t.strip()]
    assert all(re.fullmatch(r'"[a-z0-9_]+"', t) for t in items), items
    assert tuple(t.strip('"') for t in items) == platform_metadata.MANAGER_PLATFORMS


_harness.run()
