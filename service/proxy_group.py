from __future__ import annotations

from typing import Any


def is_pool(p: dict[str, Any] | None) -> bool:
    return bool(p and p.get("pool"))


def same_group(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    if not a or not b or is_pool(a) != is_pool(b):
        return False
    return is_pool(a) or a.get("user_id") == b.get("user_id")


def failover_group(data: dict[str, Any], source: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [p for p in data["proxies"] if same_group(p, source) and not p.get("assigned_session")]
