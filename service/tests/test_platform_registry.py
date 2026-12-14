#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

import ast  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts  # noqa: E402
import fansly_backend  # noqa: E402
import fanvue_backend  # noqa: E402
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
    "AI_MEDIA_DESCRIBE": "platform_lacks:ai_media_describe",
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


_harness.run()
