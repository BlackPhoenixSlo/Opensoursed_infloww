from __future__ import annotations

from typing import Any


def is_pool(p: dict[str, Any] | None) -> bool:
    return bool(p and p.get("pool"))


def group_key(p: dict[str, Any]) -> tuple[bool, Any]:
    return (True, None) if is_pool(p) else (False, p.get("user_id"))


def same_group(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    return bool(a and b) and group_key(a) == group_key(b)


def failover_group(data: dict[str, Any], source: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [p for p in data["proxies"] if same_group(p, source) and not p.get("assigned_session")]
