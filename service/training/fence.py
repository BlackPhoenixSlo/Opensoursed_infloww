from __future__ import annotations

ALLOWED_PREFIXES = (
    "/admin/training",
    "/hire/",
    "/admin/settings/applied",
    "/livez", "/healthz", "/readyz",
)
# Exact: /chatter/me/accounts and /chatter/me/folder-access name Creators and folders.
ALLOWED_EXACT = frozenset({"/chatter/me", "/chatter/logout", "/chatter/login", "/auth/me", "/auth/logout"})
DETAIL = "Trainee accounts can only use Training"


def allowed(path: str) -> bool:
    return path in ALLOWED_EXACT or any(path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/")
                                        for p in ALLOWED_PREFIXES)

