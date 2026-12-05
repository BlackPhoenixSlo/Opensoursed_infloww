from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Callable, Coroutine, Iterable, Mapping
from dataclasses import dataclass
from datetime import timezone
from typing import TYPE_CHECKING, Any

from isotime import parse_iso

if TYPE_CHECKING:
    import platforms
    from audience_include import AudiencePolicy

log = logging.getLogger(__name__)

PLATFORM_LACKS_PREFIX = "platform_lacks:"
PLATFORM_UNKNOWN_PREFIX = "platform_unknown:"

_ABSENT = object()
_MARKERS = (("unsupported", "platform_unsupported"), ("blocked", "platform_blocked"),
            ("live_check", "platform_live_check"))


def classify(client: Any, name: str) -> tuple[str, str | None]:
    attr = getattr(client, name, _ABSENT)
    if attr is _ABSENT:
        return "missing", f"{name} is not on this platform"
    for verdict, marker in _MARKERS:
        reason = getattr(attr, marker, None)
        if reason:
            return verdict, reason
    return "built", None


def refusal(client: Any, name: str) -> str | None:
    return classify(client, name)[1]


@dataclass(frozen=True)
class FanTarget:
    fan_id: str


@dataclass(frozen=True)
class ListTarget:
    list_id: str


Target = FanTarget | ListTarget


@dataclass(frozen=True)
class ListAudience:
    list_id: str
    member_ids: frozenset[str]
    complete: bool


LIVE_CHECK_ENV = "PLATFORM_LIVE_CHECK"
LIVE_CHECK_LANES: frozenset[str] = frozenset({"priority_mass"})
UI_HELD_LIVE_CHECKS: frozenset[str] = frozenset({
    "send_mass_message", "schedule_mass_message", "cancel_scheduled_mass_message"})
_LIST_TARGET_METHODS = frozenset({"delete_list"})
_WARNED: set[str] = set()
_BAD_PART = re.compile(r"[:=\s]")


def _parse_grant(entry: str) -> tuple[str, str, Target] | None:
    aid, method, target = (entry.split(":", 2) + ["", ""])[:3]
    kind, _, tid = target.partition("=")
    if not (aid and method and tid) or method != method.lower() or any(
            _BAD_PART.search(p) for p in (aid, method, tid)):
        return None
    if kind == "fan" and method not in _LIST_TARGET_METHODS:
        return aid, method, FanTarget(tid)
    if kind == "list" and method in _LIST_TARGET_METHODS:
        return aid, method, ListTarget(tid)
    return None


def _grants() -> list[tuple[str, str, Target]]:
    out = []
    for entry in os.environ.get(LIVE_CHECK_ENV, "").split(","):
        if not (entry := entry.strip()):
            continue
        if (grant := _parse_grant(entry)) is not None:
            out.append(grant)
        elif entry not in _WARNED:
            _WARNED.add(entry)
            log.warning("%s entry %r ignored: needs <aid>:<method>:fan=<id> or <aid>:delete_list:list=<id>",
                        LIVE_CHECK_ENV, entry)
    return out


def live_check_targets(account_id: str, method: str) -> frozenset[Target]:
    return frozenset(t for a, m, t in _grants() if a == account_id and m == method)


def live_check_methods(account_id: str) -> frozenset[str]:
    return frozenset(m for a, m, _ in _grants() if a == account_id)


def live_check(account_id: str, method: str, audience: frozenset[str] | ListAudience) -> str | None:
    grants = [(m, t) for a, m, t in _grants() if a == account_id]
    targets = {t for m, t in grants if m == method}
    if isinstance(audience, ListAudience):
        if audience.complete is not True or not isinstance(audience.member_ids, frozenset):
            return _lacks(method)
        members = audience.member_ids
        fans = {t.fan_id for _, t in grants if isinstance(t, FanTarget)}
        if ListTarget(audience.list_id) in targets and members <= fans:
            return None
    elif isinstance(audience, frozenset):
        members = audience
    else:
        return _lacks(method)
    if len(members) == 1 and FanTarget(next(iter(members))) in targets:
        return None
    return _lacks(method)


def _lacks(method: str) -> str:
    return f"{PLATFORM_LACKS_PREFIX}{method}"


def live_check_gated(account_id: str, method: str) -> bool:
    from platforms import for_account

    return is_live_check_name(for_account(account_id), method)


def live_check_lit(account_id: str, method: str) -> bool:
    from platforms import for_account

    if method in UI_HELD_LIVE_CHECKS and for_account(account_id).backend is not None:
        return True
    return live_check_gated(account_id, method)


def granted_live_checks(account_id: str) -> list[str]:
    return sorted(m for m in live_check_methods(account_id) if live_check_lit(account_id, m))


def _ungranted(account_id: str, method: str, target: Target | None) -> str | None:
    targets = live_check_targets(account_id, method)
    return None if (target in targets if target is not None else targets) else _lacks(method)


def live_check_ungranted(account_id: str, method: str, target: Target | None = None) -> str | None:
    return _ungranted(account_id, method, target) if live_check_gated(account_id, method) else None


def live_check_fan(account_id: str, method: str, fan_id: int) -> str | None:
    return live_check(account_id, method, frozenset({str(fan_id)})) if live_check_gated(account_id, method) else None


def _list_target(list_id: Any) -> ListTarget | None:
    return None if list_id is None else ListTarget(str(list_id))


def delete_list_ungranted(account_id: str, list_id: Any = None) -> str | None:
    return live_check_ungranted(account_id, "delete_list", _list_target(list_id))


def delete_list_refusal(account_id: str, list_id: Any, client: Any,
                        read: Callable[[], ListAudience]) -> str | None:
    verdict, reason = classify(client, "delete_list")
    if verdict != "live_check" and reason:
        return reason
    if not live_check_gated(account_id, "delete_list"):
        return None
    return _ungranted(account_id, "delete_list", _list_target(list_id)) or live_check(account_id, "delete_list", read())


def delete_list_checked(account_id: str, list_id: Any, client: Any,
                        read: Callable[[], ListAudience]) -> str | None:
    if reason := delete_list_refusal(account_id, list_id, client, read):
        return reason
    client.delete_list(list_id)
    return None


def is_live_check_name(platform: platforms.Platform, name: str) -> bool:
    if platform.backend is None:
        return False
    return name in LIVE_CHECK_LANES or classify(platform.backend.Shim, name)[0] == "live_check"


def branch_refusal(account_id: str, method: str, branch: str) -> str | None:
    from platforms import UnknownPlatform, for_account, unknown_reason

    platform = for_account(account_id)
    if isinstance(platform, UnknownPlatform):
        return unknown_reason(platform.key)
    backend = platform.backend
    blocked = getattr(getattr(backend.Shim, method, None), "platform_blocked_branches", {}) if backend else {}
    return f"{PLATFORM_LACKS_PREFIX}{method}:{branch}" if branch in blocked else None


def send_refusal(platform: platforms.Platform, payload: Mapping[str, Any], *,
                 would_cotag: bool = False) -> str | None:
    from platforms import UnknownPlatform, unknown_reason

    if isinstance(platform, UnknownPlatform):
        return unknown_reason(platform.key)
    if platform.backend is None:
        return None
    return platform.backend.Shim.send_refusal(
        {**payload, "tagged_users": payload.get("tagged_users") or would_cotag})


_SEND_MASS, _SCHEDULE_MASS = BROADCAST_METHODS = ("send_mass_message", "schedule_mass_message")
_BROADCAST_KEYED = (
    ("recipients", ("included_users", "fan_ids", "user_ids", "list_ids",
                    "recent_chat_hours", "recent_chat_limit", "unread_limit")),
    ("exclude_lists", ("excluded_users", "excluded_user_lists", "exclude_list_ids")),
    ("filters", ("online_only", "filters", "min_total_spent", "min_tipped",
                 "subscribed_over_days", "expired_over_days")),
    ("media", ("price", "media_files", "media_folder_id", "previews")),
    ("funnel", ("funnel_id", "funnel_name", "funnel")),
    ("extras", ("locked_text", "tagged_users", "giphy_id")),
)
_AUDIENCE_LISTS, _AUTOFENCE = "audience_lists", "autofence"
BROADCAST_BRANCHES = (_AUDIENCE_LISTS, *(b for b, _ in _BROADCAST_KEYED), _AUTOFENCE)
_SCHEDULE_BRANCHES = ("save_for_later", "scheduled_date")
BROADCAST_REFUSALS = frozenset({*(_lacks(f"{m}:{b}") for m in BROADCAST_METHODS for b in BROADCAST_BRANCHES),
                                *(_lacks(f"{_SCHEDULE_MASS}:{b}") for b in _SCHEDULE_BRANCHES)})


def scheduled_for_ms(value: Any) -> int | None:
    at = parse_iso(value)
    if at is None:
        return None
    ms = round(at.replace(tzinfo=timezone.utc).timestamp() * 1000)
    return ms if ms > time.time() * 1000 else None


def numeric_list_id(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    return isinstance(v, int) or (isinstance(v, str) and v.isascii() and v.isdigit())


def _broadcast_branch(args: Mapping[str, Any], audience_policy: AudiencePolicy | None, method: str) -> str | None:
    lists = args.get("user_lists")
    if not (isinstance(lists, (list, tuple)) and len(lists) == 1 and numeric_list_id(lists[0])):
        return _AUDIENCE_LISTS
    for branch, keys in _BROADCAST_KEYED:
        if any(args.get(k) for k in keys):
            return branch
    if (audience_policy is not None and audience_policy.mode == "enforce"
            and not audience_policy.paused and audience_policy.healthy):
        return _AUTOFENCE
    if method == _SCHEDULE_MASS:
        if args.get("save_for_later"):
            return "save_for_later"
        if scheduled_for_ms(args.get("scheduled_date")) is None:
            return "scheduled_date"
    return None


def broadcast_branch_refusal(args: Mapping[str, Any], audience_policy: AudiencePolicy | None, *,
                             method: str) -> str | None:
    if branch := _broadcast_branch(args, audience_policy, method):
        return _lacks(f"{method}:{branch}")
    return _lacks("unsend_mass_message") if args.get("unsend_after_hours") else None


CANCEL_SCHEDULED_MASS = "cancel_scheduled_mass_message"
CANCEL_AUDIENCE_UNKNOWN = _lacks(f"{CANCEL_SCHEDULED_MASS}:audience_unknown")
BROADCAST_CALLER_REFUSALS = frozenset({*(_lacks(f"{m}:{b}") for m in BROADCAST_METHODS
                                         for b in ("cell_mode", "list_incomplete", "contact_guard", "audience_empty")),
                                       CANCEL_AUDIENCE_UNKNOWN, _lacks(f"{CANCEL_SCHEDULED_MASS}:cell_mode")})


def write_refusal(account_id: str, method: str) -> str | None:
    from platforms import for_account

    backend = for_account(account_id).backend
    if backend is None or classify(backend.Shim, method)[0] in ("built", "live_check"):
        return None
    return _lacks(method)


def broadcast_gated(account_id: str) -> bool:
    from platforms import for_account

    return for_account(account_id).backend is not None


def broadcast_cell_refusal(method: str) -> str | None:
    import send_ops

    return _lacks(f"{method}:cell_mode") if send_ops.cells() else None


def broadcast_refusal(account_id: str, args: Mapping[str, Any], audience_policy: AudiencePolicy | None, *,
                      method: str) -> str | None:
    return write_refusal(account_id, method) or broadcast_cell_refusal(method) or broadcast_branch_refusal(args, audience_policy, method=method)


def broadcast_audience(client: Any, account_id: str, list_id: Any) -> ListAudience | None:
    from of_paging import ListGone, list_audience
    from platforms import for_account

    try:
        return list_audience(client, list_id, list_page=for_account(account_id).list_page)
    except ListGone:
        return None


def broadcast_audience_refusal(account_id: str, audience: ListAudience | None,
                               excluded: Iterable[Any], *, method: str,
                               require_recipients: bool) -> str | None:
    if audience is None:
        return _lacks(method)
    if not audience.complete:
        return _lacks(f"{method}:list_incomplete")
    if live_check_gated(account_id, method) and (reason := live_check(account_id, method, audience)):
        return reason
    if require_recipients and not audience.member_ids:
        return _lacks(f"{method}:audience_empty")
    if n := len(audience.member_ids & {str(x) for x in excluded}):
        return _lacks(f"{method}:contact_guard:{n}")
    return None


def broadcast_reread(client: Any, account_id: str, list_id: Any, excluded: Iterable[Any], *,
                     method: str, require_recipients: bool) -> str | None:
    return broadcast_audience_refusal(account_id, broadcast_audience(client, account_id, list_id), excluded,
                                      method=method, require_recipients=require_recipients)


def before_broadcast(client: Any, account_id: str, list_id: Any,
                     resolve: Callable[[], Coroutine[Any, Any, dict]], *,
                     method: str, require_recipients: bool) -> Callable[[str], str | None]:
    loop = asyncio.get_running_loop()

    def check(_group_id: str) -> str | None:
        audience = broadcast_audience(client, account_id, list_id)
        refresh = asyncio.run_coroutine_threadsafe(resolve(), loop)
        try:
            excluded = refresh.result(timeout=30)["excluded_users"]
        except TimeoutError:
            refresh.cancel()
            raise
        return broadcast_audience_refusal(account_id, audience, excluded, method=method,
                                          require_recipients=require_recipients)

    return check


def burst_refusal(account_id: str, fan_id: int, parts: Iterable[Mapping[str, Any]] = ()) -> str | None:
    from audiences import lacks_reason
    from platforms import UnknownPlatform, for_account, unknown_reason
    import media_cotag

    platform = for_account(account_id)
    if isinstance(platform, UnknownPlatform):
        return unknown_reason(platform.key)
    backend = platform.backend
    if backend is None:
        return None
    if reason := write_refusal(account_id, "send_message"):
        return reason
    if reason := live_check_fan(account_id, "send_message", fan_id):
        return reason
    for part in parts:
        media = list(part.get("media_files") or [])
        if reason := send_refusal(platform, part, would_cotag=media_cotag.would_cotag(account_id, media)):
            return reason
        try:
            backend.check_sendable(media_files=media, price=part.get("price") or 0, previews=part.get("previews"))
        except backend.APIError as e:
            if reason := lacks_reason(e):
                return reason
            raise
    return None


def burst_run_reason(refused: str | None, sent: int) -> dict[str, str]:
    if refused is None:
        return {}
    if sent:
        return {"status": "partial", "reason": f"partial:{refused}"}
    return {"reason": refused}


def refuse_if_platform_lacks(account_id: str, name: str, what: str) -> None:
    from platforms import refusal_for_account

    raise_if_refused(refusal_for_account(account_id, name), what)


def raise_if_refused(reason: str | None, what: str) -> None:
    if reason is not None:
        from fastapi import HTTPException

        detail = reason if reason.startswith(PLATFORM_UNKNOWN_PREFIX) else f"{what}: not on this platform"
        raise HTTPException(status_code=501, detail=detail)
