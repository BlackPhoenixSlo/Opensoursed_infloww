from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import ModuleType
from typing import Any, Mapping

import accounts
import fansly_backend
import fanvue_backend
import loyalfans_backend
import privacy_backend
import platform_metadata
from automation_registry import canonical_kind
from of_client import OFAPIError, OFDeniedError
from side_effect_gate import (NOT_BUILT_PREFIX, PLATFORM_LACKS_PREFIX, PLATFORM_UNKNOWN_PREFIX, WRITE_REFUSED_STATUS,
                              method_reason, refusal)


class Lack(str, Enum):
    REFERRALS = "REFERRALS"
    WALL_MEDIA = "WALL_MEDIA"
    SERVER_SCHEDULE = "SERVER_SCHEDULE"
    NEAR_SCHEDULE_MEDIA = "NEAR_SCHEDULE_MEDIA"
    HISTORY_UNREAD_GATE = "HISTORY_UNREAD_GATE"
    UNREAD_TOTAL = "UNREAD_TOTAL"
    ONLINE_SUBSCRIBERS = "ONLINE_SUBSCRIBERS"
    SHARED_REFRESH = "SHARED_REFRESH"
    TIP_LEDGER = "TIP_LEDGER"
    PURCHASE_LINKAGE = "PURCHASE_LINKAGE"
    RENEWAL_STATE = "RENEWAL_STATE"
    LAPSE_DETECTION = "LAPSE_DETECTION"
    RETURN_DETECTION = "RETURN_DETECTION"
    PROMOTION_TYPE = "PROMOTION_TYPE"
    THREAD_PEEK = "THREAD_PEEK"


def lack_reason(lack: Lack) -> str:
    return f"{PLATFORM_LACKS_PREFIX}{lack.value.lower()}"


@dataclass(frozen=True)
class Platform:
    key: str
    label: str
    session_file: str
    backend: ModuleType | None
    lacks: frozenset[Lack]
    login: str
    free_follow: bool = False
    bind_login_proxy: bool = True
    list_page: int | None = None
    confirms_empty_active_roster: bool = False
    absence_ends_subscription: bool = False
    retry_unconfirmed_list_adds: bool = False
    mass_walk_flags_need_walk: bool = False
    manual_mass_fan_hold: bool = False
    open_kinds: frozenset[str] | None = None
    refusal_detail_is_reason: bool = False
    dead_session_probe: bool = True
    pointer_session: bool = False
    creator_id_is_uuid: bool = False
    caches_vault_reads: bool = True
    serves_insights: bool = False
    claimers_gated_by_count: bool = True
    relinks_sales_by_price: bool = True
    hooks_once_per_message: bool = False
    unread_follows_api: bool = False
    unread_is_ours: bool = False
    send_reads_chat: bool = False
    consent_relink: bool = False
    fenced_delete: bool = False
    binds_op_body: bool = False
    dm_send_ledger: bool = False
    mass_fan_ids: bool = False
    own_list_audience: bool = False
    unsends_mass_by_record: bool = False
    inline_feed_extras: bool = False
    adjacent_message_ids: bool = True
    lacks_live_window: bool = False
    counts_folder_adds: bool = False
    floors_refresh: bool = False
    poller_sweeps_chats: bool = False
    names_unreadable_folder: bool = False
    restricts_chats: bool = True
    pins_lead_wall: bool = False
    promo_create_replaces: bool = False
    strict_promo_terms: bool = False
    spend_from_ledger: bool = False
    pushes_fan_nickname: bool = False
    usd_ledger: bool = True
    lang: str = "en"
    of_word_list: bool = True
    prompt_label: str = "OnlyFans"
    offplatform_rivals: bool = False
    heals_sends_by_time: bool = True
    reports_uncounted_sales: bool = False
    reads_history_in_parts: bool = False
    own_media_only: bool = False
    refuses_closed_kinds_early: bool = False
    dm_tip_books_sale: bool = True

    def __post_init__(self) -> None:
        if self.unread_follows_api and self.unread_is_ours:
            raise ValueError(f"{self.key}: unread has one source")
        if self.unread_is_ours and not callable(getattr(self.backend, "settled_before", None)):
            raise ValueError(f"{self.key}: unread_is_ours needs backend.settled_before")

    @property
    def requires_proxy(self) -> bool:
        return platform_metadata.requires_proxy(self.key)

    @property
    def needs_bound_proxy_after_login(self) -> bool:
        import cell_mode

        return self.requires_proxy and not self.bind_login_proxy and cell_mode.cells_on()

    @property
    def allowlists_kinds(self) -> bool:
        return self.open_kinds is not None

    @property
    def list_member_limit(self) -> int | None:
        return self.list_page - 1 if self.list_page is not None else None


@dataclass(frozen=True)
class UnknownPlatform(Platform):
    label: str = "Unknown platform"
    session_file: str = ""
    backend: ModuleType | None = None
    lacks: frozenset[Lack] = frozenset(Lack)
    login: str = ""
    usd_ledger: bool = False


class UnknownPlatformKey(ValueError):
    def __init__(self, key: str):
        self.key = key
        self.reason = unknown_reason(key)
        super().__init__(self.reason)


def unknown_reason(key: str) -> str:
    return f"{PLATFORM_UNKNOWN_PREFIX}{key}"


ONLYFANS = Platform(platform_metadata.ONLYFANS.key, "OF", platform_metadata.ONLYFANS.session_file, None, frozenset(),
                   login="remote_login_onlyfans", pushes_fan_nickname=True, pointer_session=True)
FANSLY = Platform(platform_metadata.FANSLY.key, "Fansly", fansly_backend.SESSION_FILENAME, fansly_backend,
                  frozenset(Lack) - {Lack.THREAD_PEEK}, login="remote_login_fansly", free_follow=True, bind_login_proxy=False,
                  list_page=fansly_backend.Shim.LIST_PAGE, confirms_empty_active_roster=True,
                  retry_unconfirmed_list_adds=True, mass_walk_flags_need_walk=True,
                  manual_mass_fan_hold=True, reports_uncounted_sales=True, prompt_label="Fansly")
FANVUE = Platform(platform_metadata.FANVUE.key, "Fanvue", fanvue_backend.SESSION_FILENAME, fanvue_backend,
                  frozenset(Lack) - {Lack.NEAR_SCHEDULE_MEDIA, Lack.PURCHASE_LINKAGE, Lack.REFERRALS,
                                    Lack.TIP_LEDGER, Lack.THREAD_PEEK}, login="",
                  bind_login_proxy=False, free_follow=False, list_page=fanvue_backend.Shim.LIST_PAGE,
                  confirms_empty_active_roster=False, absence_ends_subscription=True, retry_unconfirmed_list_adds=True,
                  mass_walk_flags_need_walk=True, manual_mass_fan_hold=True, names_unreadable_folder=True,
                  open_kinds=frozenset({"scheduled_send", "full_ai_chat", "unsend_messages",
                                        "send_mass_message", "smart_list_sync", "apply_profiles",
                                        "scrape_chats", "scrape_fan",
                                        "welcome_chatter_for_info", "birthday_message", "send_followup",
                                        "nudge_online_fire", "reply_mass_funnel", "promo_reactivate", "autoreply",
                                        "priority_mass", "send_welcome", "purchase_followup", "customs_watch",
                                        "expiry_message", "expired_message", "resubscribe_message"}),
                  refusal_detail_is_reason=True, dead_session_probe=False, creator_id_is_uuid=True,
                  caches_vault_reads=False, serves_insights=True, claimers_gated_by_count=False,
                  relinks_sales_by_price=False, hooks_once_per_message=True,
                  unread_follows_api=True, send_reads_chat=True, consent_relink=True,
                  fenced_delete=True, binds_op_body=True, own_list_audience=True,
                  unsends_mass_by_record=True, adjacent_message_ids=False, lacks_live_window=True,
                  counts_folder_adds=True, floors_refresh=True, poller_sweeps_chats=True, restricts_chats=False,
                  pins_lead_wall=True, promo_create_replaces=True,
                  strict_promo_terms=True, spend_from_ledger=True, inline_feed_extras=True,
                  prompt_label="Fanvue")
PRIVACY = Platform(platform_metadata.PRIVACY.key, "privacy.com.br", privacy_backend.SESSION_FILENAME, privacy_backend,
                   frozenset(Lack), login="remote_login_privacy", bind_login_proxy=False,
                   usd_ledger=False, lang="pt", of_word_list=False, prompt_label="privacy.com.br",
                   offplatform_rivals=True, dm_send_ledger=True, mass_fan_ids=True, manual_mass_fan_hold=True,
                   reports_uncounted_sales=True)
LOYALFANS = Platform(platform_metadata.LOYALFANS.key, "LoyalFans", loyalfans_backend.SESSION_FILENAME,
                     loyalfans_backend, frozenset(Lack), login="remote_login_loyalfans", bind_login_proxy=False,
                     open_kinds=frozenset(), refusal_detail_is_reason=True, dead_session_probe=False,
                     caches_vault_reads=False, claimers_gated_by_count=False, relinks_sales_by_price=False,
                     hooks_once_per_message=True, unread_is_ours=True, dm_send_ledger=True,
                     heals_sends_by_time=False, manual_mass_fan_hold=True,
                     adjacent_message_ids=False, lacks_live_window=True, restricts_chats=False,
                     of_word_list=False, prompt_label="LoyalFans", dm_tip_books_sale=False,
                     reports_uncounted_sales=True, reads_history_in_parts=True, own_media_only=True,
                     refuses_closed_kinds_early=True)

ALL: tuple[Platform, ...] = (ONLYFANS, FANSLY, FANVUE, PRIVACY, LOYALFANS)
KEYS = platform_metadata.PLATFORM_KEYS
SESSION_FILES: tuple[str, ...] = tuple(p.session_file for p in ALL)

_BY_KEY = {p.key: p for p in ALL}


def get(key: object) -> Platform:
    if not isinstance(key, str) or not (norm := key.strip().lower()):
        return ONLYFANS
    return _BY_KEY.get(norm) or UnknownPlatform(key)


def _known(p: Platform) -> Platform:
    if isinstance(p, UnknownPlatform):
        raise UnknownPlatformKey(p.key)
    return p


def require(key: object) -> Platform:
    return _known(get(key))


def for_account(aid: str) -> Platform:
    return get(accounts.get_platform(aid))


def require_account(aid: str) -> Platform:
    return _known(for_account(aid))


def lack_refusal(aid: str, lack: Lack) -> str | None:
    return lack_reason(lack) if lack in for_account(aid).lacks else None


def unknown_refusal(aid: str) -> str | None:
    p = for_account(aid)
    return unknown_reason(p.key) if isinstance(p, UnknownPlatform) else None


UNPROVEN_KIND = f"{NOT_BUILT_PREFIX}unproven_kind"


KIND_NEEDS: dict[str, str] = {"auto_follow": "follow_user", "s4s_check": "get_post",
                              "nudge_online": "iter_online_subscribers", "auto_mute_never_buyers": "mute_chat"}
WALL_KIND_NEEDS: dict[str, str] = {"auto_posts": "create_post", "auto_stories": "post_story_from_url"}


def kind_refusal(aid: str, kind: str) -> str | None:
    kind = canonical_kind(kind)
    p = for_account(aid)
    if kind == "mass_premade" and p.mass_fan_ids:
        return f"{PLATFORM_LACKS_PREFIX}send_mass_message"
    needs = lacks_reason(aid, KIND_NEEDS[kind]) if kind in KIND_NEEDS else None
    if not p.allowlists_kinds:
        return needs
    if kind in WALL_KIND_NEEDS and (reason := lacks_reason(aid, WALL_KIND_NEEDS[kind])):
        return reason
    if kind not in p.open_kinds:
        return needs or UNPROVEN_KIND
    return needs


def early_kind_refusal(aid: str, kind: str) -> str | None:
    p = for_account(aid)
    return kind_refusal(aid, kind) if p.open_kinds is not None and p.refuses_closed_kinds_early else None


def job_refusal(aid: str, kind: str) -> str | None:
    return unknown_refusal(aid) or kind_refusal(aid, kind)


SWEEP_LACKS: dict[str, Lack] = {"purchase_followup": Lack.PURCHASE_LINKAGE, "customs_watch": Lack.TIP_LEDGER,
                                "expiry_message": Lack.RENEWAL_STATE, "expired_message": Lack.LAPSE_DETECTION,
                                "resubscribe_message": Lack.RETURN_DETECTION}


def sweep_lack_refusal(aid: str, kind: str) -> str | None:
    lack = SWEEP_LACKS.get(canonical_kind(kind))
    return lack_refusal(aid, lack) if lack is not None else None


def sweep_refusal(aid: str, kind: str) -> str | None:
    return job_refusal(aid, kind) or sweep_lack_refusal(aid, kind)


def renewal_withheld(aid: str) -> bool:
    hook = getattr(for_account(aid).backend, "renewal_withheld", None)
    return bool(hook and hook(aid))


def usd_ledger(aid: str) -> bool:
    return for_account(aid).usd_ledger


def of_word_list(aid: str) -> bool:
    return for_account(aid).of_word_list


def prompt_label(aid: str) -> str:
    return for_account(aid).prompt_label


def lacks_for_account(aid: str, lack: Lack) -> bool:
    return lack in for_account(aid).lacks


def refusal_for_account(aid: str, name: str) -> str | None:
    if reason := unknown_refusal(aid):
        return reason
    p = for_account(aid)
    return None if p.backend is None else refusal(p.backend.Shim, name)


def lacks_reason(aid: str, name: str) -> str | None:
    if reason := refusal_for_account(aid, name):
        backend = for_account(aid).backend
        return reason if reason.startswith(PLATFORM_UNKNOWN_PREFIX) or backend is None else method_reason(backend.Shim, name)
    return None


def backends() -> tuple[ModuleType, ...]:
    return tuple(p.backend for p in ALL if p.backend is not None)


def backend_errors(backend: ModuleType) -> tuple[type[Exception], ...]:
    return getattr(backend, "ERRORS", (backend.APIError,))


API_ERRORS: tuple[type[Exception], ...] = (OFAPIError, *(cls for b in backends() for cls in backend_errors(b)))
PRE_SEND_REFUSALS: tuple[type[Exception], ...] = tuple(
    cls for b in backends() for cls in getattr(b, "PRE_SEND_REFUSALS", ()))


def promo_terms_refusal(account_id: str, terms: Mapping[str, Any]) -> str | None:
    check = getattr(for_account(account_id).backend, "promo_terms_refusal", None)
    return check(terms) if check else None


def pre_send_refused(exc: BaseException) -> bool:
    return isinstance(exc, PRE_SEND_REFUSALS) or any(
        hook(exc) for backend in backends() if (hook := getattr(backend, "pre_send_refused", None)))


def set_admission_priority(account_id: str, workload: str):
    admit = getattr(for_account(account_id).backend, "set_admission_priority", None)
    return admit(workload) if admit else None


def rejected_write(exc: BaseException) -> tuple[str, float | None] | None:
    return next((hit for b in backends() if hasattr(b, "rejected") and (hit := b.rejected(exc))), None)


def session_dead_reason(exc: BaseException) -> str | None:
    return next((hit for b in backends()
                 if (hook := getattr(b, "session_dead_reason", None)) and (hit := hook(exc))), None)


def cdn_suffixes() -> tuple[str, ...]:
    return tuple(s for b in backends() for s in getattr(b, "CDN_SUFFIXES", ()))


def media_backend(host: str) -> ModuleType | None:
    return next((b for b in backends() if host in getattr(b, "MEDIA_HOSTS", ())), None)


def public_media_hosts() -> frozenset[str]:
    return frozenset(h for b in backends() for h in getattr(b, "PUBLIC_MEDIA_HOSTS", ()))


def own_media_only(aid: str) -> bool:
    return for_account(aid).own_media_only


def own_media_client(client: object) -> bool:
    return any(isinstance(client, p.backend.Shim) for p in ALL if p.own_media_only)


def names_secret_media(url: str) -> bool:
    return any(p.backend.names_media_host(url) for p in ALL if p.own_media_only)


def forget_account(aid: str) -> None:
    for b in backends():
        if hook := getattr(b, "forget_account", None):
            hook(aid)


def unreachable_detail(client: object) -> Any:
    return next((d for b in backends() if isinstance(client, b.Shim) and (d := getattr(b, "UNREACHABLE", None))), None)


def http_error(exc: BaseException) -> tuple[int, dict[str, Any], dict[str, str]] | None:
    return next((hit for b in backends() if hasattr(b, "http_error") and isinstance(exc, backend_errors(b))
                 and (hit := b.http_error(exc))), None)


def reconnect_message(exc: BaseException) -> str | None:
    status, body, _ = http_error(exc) or (None, {}, {})
    detail = body.get("detail")
    return detail["message"] if status == 401 and isinstance(detail, dict) else None


def _of_status(exc: BaseException) -> int | None:
    return getattr(getattr(exc, "response", None), "status_code", None) if isinstance(exc, OFAPIError) else None


def write_refused(exc: BaseException) -> bool:
    if any(b.write_refused(exc) for b in backends()):
        return True
    return not isinstance(exc, OFDeniedError) and _of_status(exc) in WRITE_REFUSED_STATUS
