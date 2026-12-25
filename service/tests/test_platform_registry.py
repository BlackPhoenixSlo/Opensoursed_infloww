#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

import ast  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts  # noqa: E402
import fansly_backend  # noqa: E402
import fanvue_backend  # noqa: E402
import platform_metadata  # noqa: E402
import platforms  # noqa: E402
import privacy_backend  # noqa: E402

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
                          ("myspace", platforms.UnknownPlatform("myspace"))]:
            accounts.get_platform = lambda aid, k=key: k
            assert platforms.for_account("acc_1") == want, (key, platforms.for_account("acc_1"))
        for name in ("send_message", "get_chats", "no_such_method"):
            assert platforms.refusal_for_account("acc_1", name) == "platform_unknown:myspace", name
    finally:
        accounts.get_platform = orig


def case_keys_and_session_files():
    assert platforms.ALL == (platforms.ONLYFANS, platforms.FANSLY, platforms.FANVUE, platforms.PRIVACY), platforms.ALL
    assert platforms.KEYS == ("onlyfans", "fansly", "fanvue", "privacy"), platforms.KEYS
    assert platforms.SESSION_FILES == ("latest.json", "fansly_session.json", "fanvue_session.json",
                                       "privacy_session.json"), platforms.SESSION_FILES
    assert (platforms.ONLYFANS.label, platforms.FANSLY.label, platforms.FANVUE.label, platforms.PRIVACY.label) == (
        "OF", "Fansly", "Fanvue", "privacy.com.br")


def case_privacy_entry_names_its_backend_login_and_proxy_choice():
    p = platforms.PRIVACY
    assert (p.backend, p.login, p.bind_login_proxy, p.free_follow) == (
        privacy_backend, "remote_login_privacy", False, False), p


def case_backends_are_fansly_fanvue_and_privacy():
    assert platforms.ONLYFANS.backend is None
    assert platforms.backends() == (fansly_backend, fanvue_backend, privacy_backend), platforms.backends()


CONTRACT = ("get_client", "drop", "ws", "revenue_tick", "check_sendable", "APIError", "Shim")


def case_every_backend_exposes_the_contract():
    for mod in platforms.backends():
        missing = [n for n in CONTRACT if not hasattr(mod, n)]
        assert not missing, (mod.__name__, missing)
        assert isinstance(mod.Shim, type) and issubclass(mod.APIError, Exception), mod.__name__


def case_lack_values_equal_names():
    assert {m.name for m in platforms.Lack} == set(LACK_REASONS), [m.name for m in platforms.Lack]
    for m in platforms.Lack:
        assert m.value == m.name and m == m.name, m
    assert platforms.ONLYFANS.lacks == frozenset()
    assert platforms.FANSLY.lacks == frozenset(platforms.Lack) - {platforms.Lack.THREAD_PEEK}, platforms.FANSLY.lacks
    assert platforms.PRIVACY.lacks == frozenset(platforms.Lack), platforms.PRIVACY.lacks


def case_lack_reason_is_lower_case_platform_lacks():
    for m in platforms.Lack:
        assert platforms.lack_reason(m) == LACK_REASONS[m.name], (m, platforms.lack_reason(m))


def case_free_follow_only_on_fansly():
    assert [p.key for p in platforms.ALL if p.free_follow] == ["fansly"]


_SERVICE = Path(__file__).resolve().parents[1]
ALLOWED = {
    "platform_metadata.py", "platforms.py", "accounts.py", "fansly_backend.py", "fanvue_backend.py", "fanvue_webhook_api.py", "fansly_revenue.py", "remote_login_fansly.py",
    "privacy_backend.py", "privacy_revenue.py", "remote_login_privacy.py",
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
    "deploy/fleet/fleet.py": (29, "Fanvue OAuth app keyring + webhook route; pasted-session intake paths"),
    "service/accounts_admin_api.py": (21, "per-platform session-paste routes + Fanvue unlink hook; derive: one /admin/session/{platform}"),
    "service/audit_log.py": (2, "Fanvue webhook + OAuth bodies kept out of the audit log"),
    "service/automations/_outbound_guard.py": (1, "competitor-name content filter, not a platform switch"),
    "service/automations/mass_premade.py": (4, "local named fansly holds broadcast_gated()"),
    "service/automations/scrape_chats.py": (3, "Fanvue request-priority token"),
    "service/automations/send_mass_message.py": (11, "local named fansly holds broadcast_gated()"),
    "service/cell_mode.py": (1, "signed Fanvue webhook passes the Cell route guard"),
    "service/chatters.py": (1, "chatters blocked from the Fanvue OAuth admin"),
    "service/db/models.py": (7, "Fanvue-only tables"),
    "service/db_retention.py": (2, "Fanvue webhook retention window"),
    "service/img_api.py": (18, "CDN host allowlist + Privacy media branch; derive: per-platform cdn_hosts"),
    "service/of_restricted_words.py": (1, "word in OnlyFans' banned-word list"),
    "service/of_stats_api.py": (3, "Fanvue-only stats endpoints"),
    "service/of_tracking_api.py": (4, "Fanvue backend errors caught"),
    "service/own_data.py": (4, "export of Fanvue/Privacy-only tables"),
    "service/permissions.py": (40, "per-manager page tables; derive: one page map per MANAGER_PLATFORMS entry"),
    "service/remote_login_api.py": (1, "proxy-choice help text"),
    "service/secrets_store.py": (13, "Fanvue OAuth app secrets"),
    "service/send_ops.py": (15, "Privacy daily mass quota"),
    "service/server.py": (27, "Fanvue OAuth/webhook routes; one-off role-widening migrations"),
    "service/settings_api.py": (14, "one-off role-widening migrations; manager-flag docs"),
    "service/settings_schema.py": (42, "per-manager *_PAGE_OF tables; derive with permissions.py"),
}


def _home(rel: str, keys: tuple[str, ...]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel in _HOME or any(name.startswith((f"{k}_", f"remote_login_{k}")) for k in keys)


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
    word = re.compile(r"(?<![a-z])(%s)(?![a-z])" % "|".join(map(re.escape, keys)))
    tree = ast.parse(source)
    skip = _docstrings(tree)
    return {n.lineno for n in ast.walk(tree)
            if id(n) not in skip and any(word.search(t.lower()) for t in _texts(n))}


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


_harness.run()


def test_app_manager_platforms_match_the_registry():
    src = (Path(__file__).resolve().parents[2] / "app/lib/featureFlags.ts").read_text()
    listed = re.search(r"MANAGER_PLATFORMS = \[([^\]]*)\]", src)
    assert listed, "app/lib/featureFlags.ts lost MANAGER_PLATFORMS"
    assert tuple(re.findall(r'"([a-z0-9_]+)"', listed.group(1))) == platform_metadata.MANAGER_PLATFORMS
