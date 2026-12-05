#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

import sys  # noqa: E402
import types  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "privacy"))

import privacy_client  # noqa: E402
import privacy_shim  # noqa: E402
from test_platform_capability import UNREACHED, failures, scan, verdict, verdict_counts  # noqa: E402

backend = types.ModuleType("privacy_backend")
backend.APIError = privacy_client.PrivacyAPIError
backend.Shim = privacy_shim.PrivacyShimClient
backend.check_sendable = privacy_shim.check_sendable


def case_privacy_shim_holds_the_surface():
    surface, routes = scan()
    problems = failures((backend,), surface, routes, UNREACHED)
    print(f"privacy_backend: {len(surface)} names, {len(routes)} route-reached; "
          + ", ".join(f"{k} {n}" for k, n in verdict_counts(backend.Shim, surface).items()))
    assert not problems, f"{len(problems)} capability failures:\n  " + "\n  ".join(problems)


def case_built_reads_and_blocked_writes():
    surface, _ = scan()
    built = sorted(n for n in surface if verdict(backend.Shim, n) == "built")
    assert built == ["__dict__", "account_id", "egress_ip", "get_messages", "list_chats", "me", "proxy_label",
                     "proxy_url"], built
    assert {verdict(backend.Shim, n) for n in ("send_message", "block_user", "unblock_user", "mark_chat_read",
                                                "transactions")} == {"blocked"}
    assert not [n for n in surface if verdict(backend.Shim, n) == "live_check"]


def case_unreached_reasons_name_privacy():
    for name, why in UNREACHED["privacy_backend"].items():
        assert "privacy.com.br" in why, (name, why)


if __name__ == "__main__":
    _harness.run()
