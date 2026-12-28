import hashlib
import ipaddress
import json
import os
import re
from collections.abc import Iterable
from typing import NamedTuple


class PlatformMetadata(NamedTuple):
    key: str
    session_file: str
    requires_proxy: bool
    pasted_session: bool = False


ONLYFANS = PlatformMetadata("onlyfans", "latest.json", True)
FANSLY = PlatformMetadata("fansly", "fansly_session.json", True, pasted_session=True)
FANVUE = PlatformMetadata("fanvue", "fanvue_session.json", False)
PRIVACY = PlatformMetadata("privacy", "privacy_session.json", True, pasted_session=True)
LOYALFANS = PlatformMetadata("loyalfans", "loyalfans_session.json", True)

METADATA = {platform.key: platform for platform in (ONLYFANS, FANSLY, FANVUE, PRIVACY, LOYALFANS)}
PLATFORM_KEYS = tuple(METADATA)
ADMITTED_PLATFORMS = frozenset(METADATA)
USERS_COPY_ENV = "OI_USERS_COPY"
LOCAL_USERS = frozenset({"last_seen_at"})
MANAGER_PLATFORMS = ("fansly", "fanvue", "loyalfans", "privacy")
PASTED_SESSION_PLATFORMS = {
    f"POST /admin/session/{platform.key}": platform.key for platform in METADATA.values() if platform.pasted_session
}


def requires_proxy(key: str | None) -> bool:
    return key in METADATA and METADATA[key].requires_proxy


def proxy_identity(entry: dict) -> str | None:
    host = str(entry.get("host") or "").strip().rstrip(".").lower().strip("[]")
    try:
        port = int(entry.get("port"))
    except (TypeError, ValueError):
        return None
    if not host or not 0 < port < 65536:
        return None
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        pass
    user = str(entry.get("username") or "").strip() if entry.get("username") and entry.get("password") else ""
    parts = [host, port, user] if user else [host, port]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def proxy_account_ids(entry: dict) -> list[str]:
    ids = entry.get("assigned_account_ids")
    if isinstance(ids, list) and ids:
        return [str(aid) for aid in ids]
    legacy = entry.get("assigned_account_id")
    return [str(legacy)] if legacy else []


def proxy_conflicts(bindings: set[tuple[str, str, str]]) -> set[tuple[str, str]]:
    held: dict[tuple[str, str], set[str]] = {}
    for identity, platform, aid in bindings:
        held.setdefault((identity, platform), set()).add(aid)
    return {key for key, ids in held.items() if len(ids) > 1}


def users_copy(names: Iterable[str]) -> tuple[str, ...]:
    out = tuple(names)
    if bad := [c for c in out if not re.fullmatch(r"[a-z_][a-z0-9_]*", c)
               or re.search("password|totp|secret|recovery|token|key|hash", c)
               or c in LOCAL_USERS]:
        raise ValueError(f"{bad[0]!r} is not a copyable users column (secrets and cell-local columns never leave Control)")
    return out


def with_users_copy(cols: tuple[str, ...]) -> tuple[str, ...]:
    extra = tuple(dict.fromkeys(users_copy(c for c in os.environ.get(USERS_COPY_ENV, "").split(",") if c)))
    return tuple(c for c in cols if c not in extra) + extra
