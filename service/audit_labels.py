from __future__ import annotations

import re


# First match wins: put a specific path above the general one.
_ACTION_LABELS: tuple[tuple[str, str, str, str], ...] = (
    ("PUT", "/admin/settings/roles", "Changed role settings", "setup"),
    ("PUT", "/admin/system/switches/{x}", "Changed a runtime switch", "setup"),
    ("PUT", "/admin/settings/{tab}", "Saved settings", "setup"),
    ("POST", "/admin/employees", "Added an employee", "team"),
    ("POST", "/admin/employees/login", "Added an employee with a login", "team"),
    ("PUT", "/admin/employees/{id}/setup", "Edited an employee", "team"),
    ("PUT", "/admin/employees/{id}/access", "Changed an employee's creators", "team"),
    ("POST", "/admin/employees/{id}/password", "Reset an employee's password", "team"),
    ("POST", "/admin/employees/{id}/2fa/reset", "Reset an employee's 2FA", "team"),
    ("POST", "/admin/employees/{id}/sessions/{sid}/logout", "Logged out an employee's device", "team"),
    ("POST", "/admin/employees/{id}/transfer", "Transferred an employee", "team"),
    ("PATCH", "/admin/employees/{id}", "Edited an employee", "team"),
    ("DELETE", "/admin/employees/{id}", "Deactivated an employee", "team"),
    ("POST", "/admin/chatters/link", "Linked an employee login", "team"),
    ("POST", "/auth/sessions/{sid}/logout", "Logged out a device", "setup"),
    ("POST", "/auth/sessions/revoke-others", "Logged out other devices", "setup"),
    ("POST", "/admin/chatters/invite", "Invited an employee", "team"),
    ("POST", "/admin/shifts", "Created a shift", "team"),
    ("POST", "/admin/shifts/clock-in", "Clocked in", "team"),
    ("POST", "/admin/shifts/clock-out", "Clocked out", "team"),
    ("PATCH", "/admin/shifts/clock-events/{id}", "Edited a clock record", "team"),
    ("POST", "/admin/shifts/{id}/cancel", "Deleted a shift", "team"),
    ("PATCH", "/admin/shifts/{id}", "Edited a shift", "team"),
    ("POST", "/admin/session/bootstrap", "Linked a creator session", "setup"),
    ("PATCH", "/admin/accounts/{id}", "Edited a creator", "setup"),
    ("DELETE", "/admin/accounts/{id}", "Removed a creator", "setup"),
    ("POST", "/admin/proxies", "Added a proxy", "setup"),
    ("DELETE", "/admin/proxies/{label}", "Removed a proxy", "setup"),
    ("POST", "/admin/automation-rules", "Created an automation", "setup"),
    ("PATCH", "/admin/automation-rules/{id}", "Edited an automation", "setup"),
    ("DELETE", "/admin/automation-rules/{id}", "Deleted an automation", "setup"),
    ("POST", "/admin/automation-rules/switch", "Switched an automation", "setup"),
    ("POST", "/api/of/v2/chats/{id}/messages", "Sent a message", "sends"),
    ("POST", "/api/of/v2/chats/messages", "Sent a message", "sends"),
    ("DELETE", "/api/of/v2/messages/queue/{id}", "Unsent a mass message", "named"),
    ("POST", "/api/of/v2/messages/queue", "Sent a mass message", "sends"),
    ("DELETE", "/api/of/v2/messages/{id}", "Unsent a message", "named"),
    ("POST", "/api/of/v2/posts", "Published a post", "posts"),
    ("PUT", "/api/of/v2/posts/{id}", "Edited a post", "posts"),
    ("PUT", "/api/of/v2/queue/posts/{id}", "Edited a queued post", "posts"),
    ("DELETE", "/api/of/v2/posts/{id}", "Deleted a post", "posts"),
    ("POST", "/api/of/v2/scheduled-sends", "Scheduled a message", "named"),
    ("DELETE", "/api/of/v2/scheduled-sends/{id}", "Cancelled a scheduled message", "named"),
    ("PUT", "/api/of/v2/subscriptions/{id}/note", "Edited a fan note", "fans"),
    ("PUT", "/api/of/v2/subscriptions/{id}/custom-name", "Renamed a fan", "fans"),
    ("", "clock.in", "Clocked in", "team"),
    ("", "clock.out", "Clocked out", "team"),
    ("", "clock.auto_out", "Clocked out for inactivity", "team"),
    ("", "clock.owner_edit", "Edited a clock record", "team"),
    ("", "shift.create", "Created a shift", "team"),
    ("", "shift.edit", "Edited a shift", "team"),
    ("", "shift.cancel", "Deleted a shift", "team"),
    ("", "sales.reassign", "Reassigned a sale", "team"),
    ("", "s4s.request_send", "Sent an S4S request", "s4s"),
    ("", "s4s.request_cancel", "Cancelled an S4S request", "s4s"),
    ("", "s4s.request_expire", "An S4S request expired", "s4s"),
    ("", "s4s.slot_cancel", "Cancelled an S4S slot", "s4s"),
    ("", "s4s.profile_update", "Edited the S4S profile", "s4s"),
)


def _pattern(method: str, path: str) -> re.Pattern[str]:
    head = f"{method} " if method else ""
    return re.compile(re.escape(head) + re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(path)) + r"$")


_LABEL_PATTERNS = tuple((_pattern(m, p), label) for m, p, label, _ in _ACTION_LABELS)

AUDIT_KINDS = ("sends", "posts", "fans", "team", "setup", "s4s", "named")


def action_label(action: str) -> str | None:
    return next((label for pat, label in _LABEL_PATTERNS if pat.match(action)), None)


def kind_match(kind: str) -> tuple[tuple[str, ...], str]:
    rows = [(m, p) for m, p, _, k in _ACTION_LABELS if kind in ("named", k)]
    likes = tuple(sorted({re.sub(r"\{[a-z_]+\}", "%", re.sub(r"([\\%_])", r"\\\1", (f"{m} " if m else "") + p))
                          for m, p in rows}))
    return likes, "^(?:" + "|".join(_pattern(m, p).pattern for m, p in rows) + ")"
