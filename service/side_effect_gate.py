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
NOT_BUILT_PREFIX = "not_built:"
NATIVE_AUTOMATION_PREFIX = "native_automation:"
REFUSAL_PREFIXES = (PLATFORM_LACKS_PREFIX, NOT_BUILT_PREFIX)
WRITE_REFUSED_STATUS = frozenset({400, 404, 410, 422})

_ABSENT = object()
_MARKERS = (("unsupported", "platform_unsupported"), ("blocked", "platform_blocked"),
            ("live_check", "platform_live_check"))


def reads_native_automations(account_id: str) -> bool:
    import platforms

    return hasattr(getattr(platforms.for_account(account_id).backend, "Shim", None), "native_triggers")


async def native_automation_skip(account_id: str, client: Any, kind: str, audiences: tuple[str | None, ...] = (None,),
                                 *, exempt_fans: Iterable[int] = ()) -> str | None:
    read = getattr(type(client), "native_triggers", None)
    if read is None:
        return None
    from platforms import for_account

    mapping = getattr(for_account(account_id).backend, "NATIVE_TRIGGERS", {})
    triggers = [t for a in audiences for t in mapping.get((kind, a), ())]
    if not triggers:
        return None
    exempt = {str(int(f)) for f in exempt_fans}
    if exempt and exempt <= live_check_fans(account_id, "send_message"):
        return None
    try:
        on = await asyncio.to_thread(read, client)
    except Exception as exc:
        from account_health import is_session_dead_error

        if is_session_dead_error(exc):
            raise
        log.warning("native automation read failed account=%s kind=%s: %s", account_id, kind, type(exc).__name__)
        return f"{NATIVE_AUTOMATION_PREFIX}unknown"
    hit = next((t for t in triggers if t in on), None)
    if hit is None:
        return None
    log.warning("native automation on account=%s kind=%s trigger=%s; skipping ours", account_id, kind, hit)
    return f"{NATIVE_AUTOMATION_PREFIX}{hit}"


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


def method_reason(client: Any, name: str) -> str:
    if classify(client, name)[0] == "live_check":
        return _held(name)
    return getattr(getattr(client, name, None), "refusal_reason", None) or _lacks(name)


class GatedClient:
    def __init__(self, shim: type, load: Callable[[], Any], account_id: str):
        self._shim, self._load, self._account_id, self._client = shim, load, account_id, None

    @property
    def __class__(self) -> type:
        return self._shim

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("__"):
            verdict, reason = classify(self._shim, name)
            if verdict in ("unsupported", "blocked"):
                return getattr(self._shim, name)
            if verdict == "live_check" and not live_check_targets(self._account_id, name):
                return _ungranted_live_check(name, reason)
        if self._client is None:
            self._client = self._load()
        return getattr(self._client, name)


def gated_client(account_id: str, load: Callable[[], Any]) -> Any:
    from platforms import for_account

    platform = for_account(account_id)
    return GatedClient(platform.backend.Shim, load, account_id) if platform.refusal_detail_is_reason else load()


def _ungranted_live_check(name: str, reason: str | None) -> Callable[..., Any]:
    from relay_shim import LiveCheckRefused

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise LiveCheckRefused(_held(name))
    refuse.platform_live_check = reason
    return refuse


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
_LIST_TARGET_METHODS = frozenset({"delete_list", "send_mass_message", "unsend_mass_message"})
_LIST_ONLY_METHODS = frozenset({"delete_list"})
_FAN_TARGET_METHODS = frozenset({"send_message"})
_WARNED: set[str] = set()
_BAD_PART = re.compile(r"[:=\s]")


def _parse_grant(entry: str) -> tuple[str, str, Target] | None:
    aid, method, target = (entry.split(":", 2) + ["", ""])[:3]
    kind, _, tid = target.partition("=")
    if not (aid and method and tid) or method != method.lower() or any(
            _BAD_PART.search(p) for p in (aid, method, tid)):
        return None
    if kind == "fan" and method not in _LIST_ONLY_METHODS:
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
            log.warning("%s entry %r ignored: needs <aid>:<method>:fan=<id> or <aid>:<method>:list=<id> for %s",
                        LIVE_CHECK_ENV, entry, "/".join(sorted(_LIST_TARGET_METHODS)))
    return out


def live_check_targets(account_id: str, method: str) -> frozenset[Target]:
    return frozenset(t for a, m, t in _grants() if a == account_id and m == method)


def live_check_fans(account_id: str, method: str) -> frozenset[str]:
    return frozenset(t.fan_id for t in live_check_targets(account_id, method) if isinstance(t, FanTarget)
                     and t.fan_id.isascii() and t.fan_id.isdigit() and str(int(t.fan_id)) == t.fan_id)


def live_check_methods(account_id: str) -> frozenset[str]:
    return frozenset(m for a, m, _ in _grants() if a == account_id)


def live_check(account_id: str, method: str, audience: frozenset[str] | ListAudience) -> str | None:
    grants = [(m, t) for a, m, t in _grants() if a == account_id]
    targets = {t for m, t in grants if m == method}
    if isinstance(audience, ListAudience):
        if audience.complete is not True or not isinstance(audience.member_ids, frozenset):
            return _held(method)
        members = audience.member_ids
        if method in _LIST_ONLY_METHODS:
            fans = {t.fan_id for _, t in grants if isinstance(t, FanTarget)}
            return None if ListTarget(audience.list_id) in targets and members <= fans else _held(method)
        if method in _LIST_TARGET_METHODS and ListTarget(audience.list_id) not in targets:
            return _held(method)
    elif isinstance(audience, frozenset) and method not in _LIST_TARGET_METHODS:
        members = audience
    else:
        return _held(method)
    if len(members) == 1 and FanTarget(next(iter(members))) in targets:
        return None
    return _held(method)


def _lacks(method: str) -> str:
    return f"{PLATFORM_LACKS_PREFIX}{method}"


def _held(method: str) -> str:
    return f"{NOT_BUILT_PREFIX}{method}"


def live_check_gated(account_id: str, method: str) -> bool:
    from platforms import for_account

    return is_live_check_name(for_account(account_id), method)


def live_check_lit(account_id: str, method: str) -> bool:
    from platforms import for_account

    backend = for_account(account_id).backend
    if method in UI_HELD_LIVE_CHECKS and backend is not None:
        return classify(backend.Shim, method)[0] in ("built", "live_check")
    return live_check_gated(account_id, method)


def granted_live_checks(account_id: str) -> list[str]:
    return sorted(m for m in live_check_methods(account_id) if live_check_lit(account_id, m))


def _ungranted(account_id: str, method: str, target: Target | None) -> str | None:
    targets = live_check_targets(account_id, method)
    return None if (target in targets if target is not None else targets) else _held(method)


def fan_target(method: str, fan_id: Any) -> FanTarget | None:
    return FanTarget(str(fan_id)) if method in _FAN_TARGET_METHODS else None


def live_check_ungranted(account_id: str, method: str, target: Target | None = None) -> str | None:
    return _ungranted(account_id, method, target) if live_check_gated(account_id, method) else None


def live_check_fan(account_id: str, method: str, fan_id: int) -> str | None:
    return live_check(account_id, method, frozenset({str(fan_id)})) if live_check_gated(account_id, method) else None


def fan_refusal(account_id: str, method: str, fan_id: int | str | None) -> str | None:
    if live_check_gated(account_id, method):
        return _held(method) if fan_id is None else live_check(account_id, method, frozenset({str(fan_id)}))
    from platforms import lacks_reason

    return lacks_reason(account_id, method)


def dm_refusal(account_id: str, fan_id: int | str, payload: Mapping[str, Any], *,
               would_cotag: bool = False) -> str | None:
    from platforms import for_account

    platform = for_account(account_id)
    if reason := send_refusal(platform, payload, would_cotag=would_cotag):
        return reason
    if (method := dm_method(platform, payload)) == "send_message":
        return None
    return live_check_fan(account_id, method, fan_id) or platform.backend.Shim.alias_refusal(account_id, payload)


def dm_method(platform: platforms.Platform, payload: Mapping[str, Any]) -> str:
    route = getattr(platform.backend.Shim, "dm_method", None) if platform.backend is not None else None
    return route(payload) if route else "send_message"


def part_droppable(platform: platforms.Platform, reason: str | None) -> bool:
    if not reason:
        return False
    drops = getattr(platform.backend.Shim, "PART_DROPS", ()) if platform.backend is not None else ()
    return reason.startswith(NOT_BUILT_PREFIX) or reason in drops


def _list_target(list_id: Any) -> ListTarget | None:
    return None if list_id is None else ListTarget(str(list_id))


def delete_list_ungranted(account_id: str, list_id: Any = None) -> str | None:
    return live_check_ungranted(account_id, "delete_list", _list_target(list_id))


def _delete_read(client: Any, account_id: str, list_id: Any) -> ListAudience:
    from of_paging import list_audience
    from platforms import for_account

    platform = for_account(account_id)
    if platform.own_list_audience:
        return client.delete_audience(list_id)
    return list_audience(client, list_id, list_page=platform.list_page)


def delete_list_refusal(account_id: str, list_id: Any, client: Any) -> str | None:
    verdict, reason = classify(client, "delete_list")
    if verdict != "live_check" and reason:
        return method_reason(client, "delete_list")
    if not live_check_gated(account_id, "delete_list"):
        return None
    return _ungranted(account_id, "delete_list", _list_target(list_id)) or \
        live_check(account_id, "delete_list", _delete_read(client, account_id, list_id))


def delete_list_checked(account_id: str, list_id: Any, client: Any) -> str | None:
    if reason := delete_list_refusal(account_id, list_id, client):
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
_UNSEND_MASS = "unsend_mass_message"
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


def _broadcast_branch(args: Mapping[str, Any], audience_policy: AudiencePolicy | None, method: str,
                      allowed: frozenset[str], fan_ids: bool) -> str | None:
    lists = args.get("user_lists")
    if fan_ids:
        if lists:
            return _AUDIENCE_LISTS
        args = {k: v for k, v in args.items()
                if k not in ("included_users", "fan_ids", "user_ids", "excluded_users")}
    elif not (isinstance(lists, (list, tuple)) and len(lists) == 1 and numeric_list_id(lists[0])):
        return _AUDIENCE_LISTS
    excluded = args.get("excluded_user_lists")
    if isinstance(excluded, (list, tuple)) and not all(map(numeric_list_id, excluded)):
        return _AUDIENCE_LISTS
    for branch, keys in _BROADCAST_KEYED:
        if branch not in allowed and any(args.get(k) for k in keys):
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
                             method: str, allowed: frozenset[str] = frozenset(),
                             fan_ids: bool = False) -> str | None:
    if branch := _broadcast_branch(args, audience_policy, method, allowed, fan_ids):
        return _lacks(f"{method}:{branch}")
    if "media" in allowed and args.get("media_folder_id") is not None:
        return _lacks(f"{method}:media")
    return _lacks(_UNSEND_MASS) if args.get("unsend_after_hours") and "unsend" not in allowed else None


def broadcast_allowed(account_id: str) -> frozenset[str]:
    from platforms import for_account

    backend = for_account(account_id).backend
    return getattr(backend.Shim, "BROADCAST_BRANCHES_ALLOWED", frozenset()) if backend is not None else frozenset()


def mass_unsend_ungranted(account_id: str, list_id: Any) -> str | None:
    from platforms import lacks_reason

    if live_check_gated(account_id, _UNSEND_MASS):
        return _ungranted(account_id, _UNSEND_MASS, _list_target(list_id))
    return lacks_reason(account_id, _UNSEND_MASS)


def mass_unsend_refusal(account_id: str, queue_id: Any) -> str | None:
    import send_ops

    if not live_check_gated(account_id, _UNSEND_MASS):
        return None
    if (sent := send_ops.sent_mass_audience(account_id, queue_id)) is None:
        return _held(_UNSEND_MASS)
    list_id, recipients = sent
    return live_check(account_id, _UNSEND_MASS, ListAudience(list_id, recipients, True))


def hard_lacks(account_id: str, method: str) -> str | None:
    from platforms import lacks_reason, unknown_refusal

    if unknown_refusal(account_id) is None and live_check_gated(account_id, method):
        return None
    return lacks_reason(account_id, method)


CANCEL_SCHEDULED_MASS = "cancel_scheduled_mass_message"
CANCEL_AUDIENCE_UNKNOWN = _lacks(f"{CANCEL_SCHEDULED_MASS}:audience_unknown")
BROADCAST_CALLER_REFUSALS = frozenset({*(_lacks(f"{m}:{b}") for m in BROADCAST_METHODS
                                         for b in ("cell_mode", "list_incomplete", "contact_guard", "audience_empty",
                                                   "audience_changed")),
                                       CANCEL_AUDIENCE_UNKNOWN, _lacks(f"{CANCEL_SCHEDULED_MASS}:cell_mode")})


def write_refusal(account_id: str, method: str) -> str | None:
    from platforms import for_account

    backend = for_account(account_id).backend
    if backend is None or classify(backend.Shim, method)[0] in ("built", "live_check"):
        return None
    return method_reason(backend.Shim, method)


def broadcast_gated(account_id: str) -> bool:
    from platforms import for_account

    return for_account(account_id).backend is not None


def broadcast_cell_refusal(method: str) -> str | None:
    import send_ops

    return _lacks(f"{method}:cell_mode") if send_ops.legacy_front() else None


def broadcast_refusal(account_id: str, args: Mapping[str, Any], audience_policy: AudiencePolicy | None, *,
                      method: str) -> str | None:
    from platforms import for_account

    allowed = broadcast_allowed(account_id)
    if reason := (write_refusal(account_id, method) or broadcast_cell_refusal(method)
                  or broadcast_branch_refusal(args, audience_policy, method=method, allowed=allowed,
                                              fan_ids=for_account(account_id).mass_fan_ids)):
        return reason
    if "unsend" in allowed and args.get("unsend_after_hours"):
        return mass_unsend_ungranted(account_id, args["user_lists"][0])
    return None


def broadcast_audience(client: Any, account_id: str, list_id: Any) -> ListAudience | None:
    from audiences import AudienceRefusal, lacks_reason
    from of_paging import list_audience
    from platforms import for_account
    from relay_shim import ListGone

    platform = for_account(account_id)
    try:
        if platform.own_list_audience:
            return client.list_audience(list_id)
        return list_audience(client, list_id, list_page=platform.list_page, reraise=lambda e: bool(lacks_reason(e)))
    except ListGone:
        return None
    except Exception as e:
        if reason := lacks_reason(e):
            raise AudienceRefusal(reason) from e
        raise


class WireRefused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def bound_mass_body(account_id: str, text: str, user_lists: Any, *, excluded_user_lists: Any = (), price: Any = 0,
                    media_files: Any = None, previews: Any = None) -> bytes | None:
    from audiences import lacks_reason
    from platforms import for_account

    platform = for_account(account_id)
    if not platform.binds_op_body:
        return None
    try:
        return platform.backend.Shim.mass_wire_body(account_id, text, user_lists,
                                                    excluded_user_lists=excluded_user_lists, price=price,
                                                    media_files=media_files, previews=previews)[0]
    except Exception as e:
        if reason := lacks_reason(e):
            raise WireRefused(reason) from e
        raise


def net_members(audience: ListAudience, dropped: Iterable[ListAudience]) -> frozenset[str]:
    return audience.member_ids.difference(*(a.member_ids for a in dropped))


class BroadcastCheck:
    def __init__(self, check: Callable[[str], tuple[str | None, frozenset[str] | None]]):
        self._check = check
        self.recipients: frozenset[str] | None = None

    def __call__(self, group_id: str) -> str | None:
        from audiences import AudienceRefusal

        try:
            reason, recipients = self._check(group_id)
        except AudienceRefusal as e:
            return e.reason
        if reason is None:
            self.recipients = recipients
        return reason


def broadcast_audience_refusal(account_id: str, audience: ListAudience | None,
                               excluded: Iterable[Any], *, method: str,
                               require_recipients: bool,
                               excluded_lists: Iterable[ListAudience | None] = ()) -> str | None:
    lists = (audience, *excluded_lists)
    if any(a is None for a in lists):
        return _lacks(f"{method}:list_gone")
    if not all(a.complete for a in lists):
        return _lacks(f"{method}:list_incomplete")
    if live_check_gated(account_id, method) and (reason := live_check(account_id, method, audience)):
        return reason
    members = net_members(audience, lists[1:])
    if require_recipients and not members:
        return _lacks(f"{method}:audience_empty")
    if n := len(members & {str(x) for x in excluded}):
        return _lacks(f"{method}:contact_guard:{n}")
    return None


def broadcast_reread(client: Any, account_id: str, list_id: Any, excluded: Iterable[Any], *,
                     method: str, require_recipients: bool, excluded_lists: Iterable[Any] = ()) -> str | None:
    from audiences import AudienceRefusal

    try:
        audience = broadcast_audience(client, account_id, list_id)
        dropped = [broadcast_audience(client, account_id, x) for x in excluded_lists]
    except AudienceRefusal as e:
        return e.reason
    return broadcast_audience_refusal(account_id, audience, excluded, method=method,
                                      require_recipients=require_recipients, excluded_lists=dropped)


def before_broadcast(client: Any, account_id: str, list_id: Any,
                     resolve: Callable[[], Coroutine[Any, Any, dict]], *,
                     method: str, require_recipients: bool,
                     excluded_lists: Iterable[Any] = ()) -> BroadcastCheck:
    excluded_lists = tuple(excluded_lists)
    loop = asyncio.get_running_loop()

    def excluded() -> Any:
        refresh = asyncio.run_coroutine_threadsafe(resolve(), loop)
        try:
            return refresh.result(timeout=30)["excluded_users"]
        except TimeoutError:
            refresh.cancel()
            raise

    def single_walk(_group_id: str) -> tuple[str | None, frozenset[str] | None]:
        audience = broadcast_audience(client, account_id, list_id)
        dropped = [broadcast_audience(client, account_id, x) for x in excluded_lists]
        reason = broadcast_audience_refusal(account_id, audience, excluded(), method=method,
                                            require_recipients=require_recipients, excluded_lists=dropped)
        return reason, None if reason else net_members(audience, dropped)

    def check(_group_id: str) -> tuple[str | None, frozenset[str] | None]:
        seen = broadcast_audience(client, account_id, list_id)
        if seen is None or not seen.complete:
            return broadcast_audience_refusal(account_id, seen, (), method=method,
                                              require_recipients=require_recipients), None
        dropped = [broadcast_audience(client, account_id, x) for x in excluded_lists]
        guard = excluded()
        audience = broadcast_audience(client, account_id, list_id)
        if audience != seen or [broadcast_audience(client, account_id, x) for x in excluded_lists] != dropped:
            return _lacks(f"{method}:audience_changed"), None
        reason = broadcast_audience_refusal(account_id, audience, guard, method=method,
                                            require_recipients=require_recipients, excluded_lists=dropped)
        return reason, None if reason else net_members(audience, dropped)

    from platforms import for_account

    return BroadcastCheck(check if for_account(account_id).own_list_audience else single_walk)


def burst_refusal(account_id: str, fan_id: int, parts: Iterable[Mapping[str, Any]] = ()) -> str | None:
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
        if reason := (dm_refusal(account_id, fan_id, part, would_cotag=media_cotag.would_cotag(account_id, media))
                      or _unsendable(backend, part, media)):
            return reason
    return None


def _unsendable(backend: Any, part: Mapping[str, Any], media: list) -> str | None:
    from audiences import lacks_reason

    try:
        backend.check_sendable(media_files=media, price=part.get("price") or 0, previews=part.get("previews"))
    except backend.APIError as e:
        if reason := lacks_reason(e):
            return reason
        raise
    return None


def part_refusal(account_id: str, part: Mapping[str, Any]) -> str | None:
    from platforms import UnknownPlatform, for_account, unknown_reason
    import media_cotag

    platform = for_account(account_id)
    if isinstance(platform, UnknownPlatform):
        return unknown_reason(platform.key)
    if platform.backend is None:
        return None
    media = list(part.get("media_files") or [])
    return (send_refusal(platform, part, would_cotag=media_cotag.would_cotag(account_id, media))
            or _unsendable(platform.backend, part, media))


def burst_run_reason(refused: str | None, sent: int) -> dict[str, str]:
    if refused is None:
        return {}
    if sent:
        return {"status": "partial", "reason": f"partial:{refused}"}
    return {"reason": refused}


def refuse_if_platform_lacks(account_id: str, name: str, what: str) -> None:
    from platforms import lacks_reason

    raise_if_refused(lacks_reason(account_id, name), what, account_id=account_id)


def refuse_if_fan_lacks(account_id: str, name: str, fan_id: int | str | None, what: str) -> None:
    raise_if_refused(fan_refusal(account_id, name, fan_id), what, account_id=account_id)


def refusal_detail(reason: str, account_id: str, prose: Any) -> Any:
    from platforms import for_account

    if reason.startswith(PLATFORM_UNKNOWN_PREFIX) or for_account(account_id).refusal_detail_is_reason:
        return reason
    return prose


def raise_if_refused(reason: str | None, what: str, *, account_id: str) -> None:
    if reason is not None:
        from fastapi import HTTPException

        raise HTTPException(status_code=501, detail=refusal_detail(reason, account_id, f"{what}: not on this platform"))


def refuse_up_front(account_id: str, method: str, what: str, fields: Mapping[str, Any] | None = None) -> None:
    from platforms import for_account, lacks_reason

    platform = for_account(account_id)
    if not platform.refusal_detail_is_reason:
        return
    unbuilt = getattr(platform.backend.Shim, "UNBUILT_FIELDS", {}).get(method, ())
    reason = lacks_reason(account_id, method) or next(
        (f"{NOT_BUILT_PREFIX}{f}" for f in unbuilt if (fields or {}).get(f)), None)
    raise_if_refused(reason, what, account_id=account_id)


def refuse_if_job_refused(account_id: str, kind: str) -> None:
    from platforms import job_refusal

    raise_if_refused(job_refusal(account_id, kind), kind, account_id=account_id)
