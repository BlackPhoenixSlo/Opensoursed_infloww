from __future__ import annotations

import os
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    web_origin: str
    api_origin: str
    host_suffix: str
    body_hosts: tuple[str, ...]
    telemetry: frozenset[tuple[str, str]]
    profile: str
    default_port: int | None
    capture_port: int
    plan: str
    required_routes: tuple[str, ...]
    required_states: tuple[str, ...]
    placeholders: frozenset[str]
    out_routes: tuple[str, ...]
    link_pages: tuple[str, ...]
    user_media_labels: frozenset[str] | None
    telemetry_prefixes: frozenset[tuple[str, str]]
    thread_query: str | None
    thread_prefix: tuple[str, ...]
    thread_verifiable: bool
    blocked_gets: frozenset[tuple[str, str]] = frozenset()

    @property
    def root(self) -> Path:
        return Path.home() / "Downloads" / f"{self.key}-live-capture"

    @property
    def api_host(self) -> str:
        return urllib.parse.urlsplit(self.api_origin).hostname or ""

    def owns(self, url: str) -> bool:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        return host == self.host_suffix or host.endswith("." + self.host_suffix)

    @property
    def plan_path(self) -> Path:
        return Path(__file__).resolve().parent / self.plan

    def harvests_links(self, pid: str) -> bool:
        return any(pid.startswith(p) if p.endswith("/") else pid == p for p in self.link_pages)


FANSLY_ROUTES = (
    "/home", "/{username}", "/{username}/media", "/{username}/media/pictures", "/{username}/followers",
    "/{username}/following", "/post/{postId}", "/messages", "/messages/{groupId}", "/creator/chat",
    "/notifications", "/creator", "/creator/vault", "/creator/vault/{albumId}",
    "/creator/stats/overview", "/creator/stats/content", "/creator/stats/audience",
    "/creator/stats/earnings", "/creator/stats/streams", "/creator/wallet/payouts",
    "/creator/wallet/history", "/creator/payout/documentation", "/creator/plans",
    "/creator/trackinglinks", "/creator/subscribers", "/creator/followers", "/creator/topsupporters",
    "/creator/uploads", "/creator/management", "/creator/streaming", "/creator/coperformers",
    "/creator/coperformers/requests", "/creator/coperformers/new", "/creator/coperformers/new/manual",
    "/creator/coperformers/new/request", "/creator/coperformers/new/sign",
    "/creator/coperformers/{coperformerId}", "/scheduled", "/lists", "/lists/{listId}", "/bookmarks",
    "/lists/blocked_accounts", "/lists/muted_accounts", "/lists/vip_accounts",
    "/lists/dm_permission_bypass", "/bookmarks/2007", "/subscriptions", "/settings/account", "/settings/profile",
    "/settings/notifications", "/settings/display", "/settings/payments", "/settings/privacy",
    "/settings/sessions", "/settings/connections", "/settings/about",
)

FANSLY_STATES = (
    "home/state-avatar-menu", "home/state-balance-menu", "home/state-post-create",
    "profile/state-post-menu", "profile/state-edit", "profile/state-wall-manage",
    "profile/state-locked-text-story", "messages/state-broadcast-composer",
    "messages/state-broadcast-queue", "messages/state-broadcast-history", "messages/thread/state-menu",
    "messages/thread/state-reaction-picker", "messages/thread/state-notes-edit",
    "messages/thread/state-list-select", "messages/thread/state-message-schedule",
    "messages/thread/state-read-receipts", "creator/vault/state-album-create", "creator/vault/state-upload",
    "creator/stats/audience/state-fan-detail", "creator/plans/state-tier-create",
    "creator/plans/state-promotion-create", "creator/plans/state-promotion-edit",
    "creator/plans/state-gift-code-create", "creator/trackinglinks/state-create",
    "creator/management/state-session-create", "lists/list/state-edit", "lists/list/state-add-account",
    "lists/list/state-row-menu", "settings/account/state-password-change",
    "settings/account/state-email-change", "settings/account/state-2fa",
    "settings/account/state-username-change", "settings/payments/state-add-payment-method",
    "settings/sessions/state-session-close",
)

FANVUE_ROUTES = (
    "/home", "/feed", "/{username}", "/myprofile/edit", "/myprofile/edit/profile-info",
    "/myprofile/edit/social-media", "/myprofile/edit/intro-video", "/myprofile/edit/gender",
    "/myprofile/creator-onboarding", "/create", "/create/story", "/post/{postUuid}",
    "/post/{postUuid}/edit", "/post/{postUuid}/tips", "/story/{storyUuid}", "/vault", "/queue",
    "/queue/{isoDay}", "/drops", "/drops/new", "/drops/contents", "/media-links",
    "/media/{mediaUuid}/collaborators", "/messages", "/messages/new", "/mass-messages",
    "/settings/creator/automated-messages", "/settings/creator/automated-messages/{automatedMessage}",
    "/lists", "/lists/{smartList}", "/lists/custom/{uuid}", "/lists/smart/{uuid}", "/lists/smart/new",
    "/lists/smart/new/preview", "/following", "/subscriptions", "/insights", "/insights/top-spenders",
    "/insights/ai-chatbot-fans", "/account-health", "/notifications/all", "/notifications/comments",
    "/notifications/follows", "/notifications/likes", "/notifications/purchases",
    "/notifications/subscriptions", "/notifications/tips", "/notifications/polls",
    "/notifications/promotions", "/notifications/account-health", "/notifications/payouts",
    "/notifications/at-risk", "/tracking-links", "/growth/links", "/growth/campaigns",
    "/growth/campaigns/{id}", "/promotions", "/creator-promotions", "/checkout/links",
    "/checkout/links/new", "/affiliate-links", "/affiliate-links/browse", "/agency-tracking",
    "/agency-tracking/links", "/agency-tracking/events", "/my-ai", "/my-ai/personality", "/my-ai/chat",
    "/my-ai/call", "/my-ai/voice", "/my-ai/voice/design", "/my-ai/voice/clone", "/my-ai/chat/manage-fans",
    "/my-ai/chat/upsell-content", "/my-ai/chat/bundles", "/my-ai/chat/reply-delay",
    "/my-ai/chat/active-hours", "/my-ai/chat/follow-ups", "/my-ai/chat/extra-instructions",
    "/my-ai/chat/sell-exclusions", "/my-ai/chat/writing-style", "/my-ai/scripts", "/apps",
    "/apps/installed", "/apps/{appUuid}", "/connect-manager", "/fanvue-rewards",
    "/fanvue-rewards/how-it-works", "/wallet", "/dev", "/settings", "/settings/account",
    "/settings/account/info", "/settings/account/change-my-password", "/settings/account/delete-my-account",
    "/settings/account/enable-two-factor-authentication", "/settings/account/linked-accounts",
    "/settings/account/third-party-apps", "/settings/notifications", "/settings/notifications/email",
    "/settings/notifications/email-preferences", "/settings/notifications/marketing",
    "/settings/notifications/push", "/settings/notifications/site", "/settings/privacy-and-safety",
    "/settings/privacy-and-safety/block-by-country", "/settings/privacy-and-safety/blocked-users",
    "/settings/privacy-and-safety/cookies", "/settings/creator", "/settings/creator/creator-profile",
    "/settings/creator/subscription-and-promotions", "/settings/creator/experience-actions",
    "/settings/creator/comment-controls", "/settings/creator/tracking-links", "/settings/payments",
    "/settings/payments/history", "/settings/payments/subscriptions", "/settings/payments/wallet",
    "/settings/payouts", "/settings/payouts/earnings-and-payouts",
    "/settings/payouts/earnings-and-payouts/list", "/settings/payouts/history", "/settings/payouts/methods",
    "/settings/payouts/reports", "/settings/payouts/request", "/settings/payouts/security",
    "/settings/payouts/vat", "/settings/refer-a-friend", "/settings/connect-management",
    "/settings/manager", "/settings/manager/roles/new", "/settings/manager/roles/{roleUuid}",
    "/settings/dashboard", "/settings/leaderboard", "/settings/language", "/settings/help-and-support",
)
FANVUE_STATES = (
    "home/state-avatar-menu", "home/state-create-menu", "home/state-earnings-period",
    "home/state-whats-new", "home/state-loading", "home/state-phone-nav", "home/state-dark",
    "feed/state-post-menu", "profile/state-post-menu", "profile/state-media-tab",
    "profile/state-avatar-fullscreen", "profile/state-cover-fullscreen", "create/state-vault-picker",
    "create/state-schedule", "create/state-price", "create/state-poll", "create/state-poll-duration",
    "create/state-emoji", "create/state-caption-tone", "create/story/state-vault-picker", "post/state-menu",
    "vault/state-folders-menu", "vault/state-folder-create", "vault/state-folder-actions",
    "vault/state-folder-rename", "vault/state-view-list", "vault/state-view-dense", "vault/state-media-tab",
    "vault/state-edit-media", "vault/state-record-audio", "vault/state-ai-voice", "vault/state-phone",
    "queue/state-schedule-post", "queue/state-schedule-message", "queue/state-post-menu",
    "queue/state-message-menu", "drops/state-day-menu", "media-links/state-vault-picker",
    "messages/state-filters", "messages/state-sort", "messages/state-list-filter",
    "messages/state-custom-list-filter", "messages/state-archived", "messages/state-filtered-empty",
    "messages/state-phone", "messages/thread/state-menu", "messages/thread/state-message-menu",
    "messages/thread/state-fan-info", "messages/thread/state-fan-insights",
    "messages/thread/state-templates", "messages/thread/state-template-create",
    "messages/thread/state-vault-picker", "messages/thread/state-price", "messages/thread/state-emoji",
    "messages/thread/state-gallery", "messages/thread/state-notes", "messages/thread/state-unsend-confirm",
    "messages/thread/state-phone", "messages/thread/state-dark", "messages/new/state-select-lists",
    "messages/new/state-exclude", "messages/new/state-schedule", "messages/new/state-vault-picker",
    "messages/new/state-price", "messages/new/state-preview", "mass-messages/state-filter",
    "mass-messages/state-date-presets", "mass-messages/state-date-custom",
    "mass-messages/state-unsend-confirm", "settings/creator/automated-messages/detail/state-vault-picker",
    "settings/creator/automated-messages/detail/state-wait", "lists/state-filter", "lists/state-sort",
    "lists/state-row-menu", "lists/state-type-tooltip", "lists/state-delete-confirm",
    "lists/custom/state-menu", "lists/smart/state-rename", "lists/smart/new/state-filters",
    "lists/smart/new/state-fans-sort", "lists/smart/new/state-match-mode",
    "lists/smart/new/state-spend-period", "insights/state-chip-subscribers", "insights/state-chip-content",
    "insights/state-chip-monthly-earnings", "insights/state-date-presets", "insights/state-date-custom",
    "insights/state-earnings-view", "insights/state-content-bundles", "insights/state-chart-tooltip",
    "insights/state-info-tooltip", "insights/state-phone", "insights/state-dark",
    "insights/top-spenders/state-date-presets", "account-health/state-warning-info",
    "account-health/state-appeal", "notifications/all/state-filter", "tracking-links/state-create",
    "tracking-links/state-edit", "tracking-links/state-sort", "tracking-links/state-date-filter",
    "growth/links/state-sheet", "creator-promotions/state-free-trial", "creator-promotions/state-bundle",
    "checkout/links/state-payments-tab", "checkout/links/state-subscriptions-tab",
    "checkout/links/state-row-menu", "checkout/links/state-drawer", "affiliate-links/browse/state-sort",
    "my-ai/chat/state-activate", "my-ai/scripts/state-new", "connect-manager/state-invite",
    "settings/account/linked-accounts/state-create",
    "settings/payouts/earnings-and-payouts/state-earnings-tab",
    "settings/payouts/earnings-and-payouts/state-filter",
    "settings/payouts/earnings-and-payouts/state-chargeback-info",
    "settings/payouts/earnings-and-payouts/state-withdrawal-info",
    "settings/payouts/earnings-and-payouts/state-payouts-drawer",
    "settings/payouts/earnings-and-payouts/list/state-timeframe",
    "settings/payouts/earnings-and-payouts/list/state-type", "settings/payouts/history/state-drawer",
    "settings/payouts/history/state-provider", "settings/payouts/methods/state-add",
    "settings/payouts/reports/state-date-range", "settings/refer-a-friend/state-chart-range",
)


FANSLY = Site(
    key="fansly", name="Fansly",
    web_origin="https://fansly.com",
    api_origin="https://apiv3.fansly.com",
    host_suffix="fansly.com",
    body_hosts=("apiv3.fansly.com", "fansly.com", "api.klipy.com"),
    telemetry=frozenset({
        ("api-iam.intercom.io", "/messenger/web/ping"),
        ("g2ytx5gg.messenger.intercom-chat.com", "/messenger/web/ping"),
        ("metrics.fansly.com", "/event/track/v1/"),
    }),
    profile="/tmp/fansly-chrome-profile",
    default_port=9222,
    capture_port=9231,
    plan="mirror_plan.json",
    required_routes=FANSLY_ROUTES,
    required_states=FANSLY_STATES,
    placeholders=frozenset({"username", "groupId", "albumId", "listId", "postId", "coperformerId"}),
    out_routes=("/explore", "/fyp", "/search", "/tag", "/tags", "/affiliates", "/leaderboard",
                "/application", "/live", "/legal", "/tos", "/terms", "/privacy", "/cookies", "/dmca", "/admin"),
    link_pages=("creator", "settings/"),
    user_media_labels=frozenset({"cdn3", "mediav2"}),
    telemetry_prefixes=frozenset(),
    thread_query=None,
    thread_prefix=("messages",),
    thread_verifiable=True,
)

FANVUE = Site(
    key="fanvue", name="Fanvue",
    web_origin="https://www.fanvue.com",
    api_origin="https://api.fanvue.com",
    host_suffix="fanvue.com",
    body_hosts=("api.fanvue.com", "fanvue.com"),
    telemetry=frozenset({
        ("www.fanvue.com", "/activity/events"),
        ("api2.amplitude.com", "/2/httpapi"),
        ("api2.amplitude.com", "/batch"),
        ("api.eu.amplitude.com", "/2/httpapi"),
        ("api.eu.amplitude.com", "/batch"),
        ("o1059622.ingest.sentry.io", "/api/6048544/envelope/"),
        ("analytics.production.data.primer.io", "/sdk-logs"),
        ("live.ravelin.click", "/z/err"),
        ("live.ravelin.click", "/z"),
        ("api-iam.intercom.io", "/messenger/web/ping"),
        ("www.google-analytics.com", "/g/collect"),
        ("region1.google-analytics.com", "/g/collect"),
        ("www.facebook.com", "/tr/"),
        ("analytics.tiktok.com", "/api/v2/pixel"),
    }),
    profile=str(Path.home() / ".cache" / "capture-rig" / "fanvue-chrome-profile"),
    default_port=None,
    capture_port=9261,
    plan="mirror_plan.fanvue.json",
    required_routes=FANVUE_ROUTES,
    required_states=FANVUE_STATES,
    placeholders=frozenset({"username", "postUuid", "storyUuid", "isoDay", "mediaUuid", "automatedMessage",
                            "smartList", "uuid", "id", "appUuid", "roleUuid"}),
    out_routes=("/discover", "/signin", "/signup", "/logout", "/oauth", "/security", "/payment-widget",
                "/payment-status", "/payment-processing", "/payment-success", "/payment-declined",
                "/payment-terminated", "/complaints-policy", "/ai-creator-course", "/fanvue-points",
                "/my-collection", "/shorts", "/manager", "/invite", "/team-member", "/creator", "/experiences",
                "/app-store", "/not-found", "/healthz"),
    link_pages=("home", "settings", "settings/"),
    user_media_labels=frozenset({"media"}),
    telemetry_prefixes=frozenset({
        ("sockjs-eu.pusher.com", "/pusher/app/"),
        ("api.onesignal.com", "/apps/"),
        ("firebaseinstallations.googleapis.com", "/v1/projects/"),
        ("fcmregistrations.googleapis.com", "/v1/projects/"),
    }),
    thread_query="chat",
    thread_prefix=("messages",),
    thread_verifiable=True,
)

MYM = Site(
    key="mym", name="MYM",
    web_origin="https://creators.mym.fans",
    api_origin="https://styx.mym.fans",
    host_suffix="mym.fans",
    body_hosts=("styx.mym.fans", "api.mym.fans", "creators.mym.fans", "public.mym.fans", "mym.fans"),
    telemetry=frozenset({
        ("sentry.mym-service.tech", "/api/10/envelope/"),
        ("sentry.mym-service.tech", "/api/11/envelope/"),
        ("sentry.mym-service.tech", "/api/20/envelope/"),
        ("mympierreqvocc.dataplane.rudderstack.com", "/v1/page"),
        ("mympierreqvocc.dataplane.rudderstack.com", "/v1/track"),
        ("mympierreqvocc.dataplane.rudderstack.com", "/v1/identify"),
        ("mympierreqvocc.dataplane.rudderstack.com", "/v1/batch"),
        ("www.google-analytics.com", "/g/collect"),
        ("region1.google-analytics.com", "/g/collect"),
        ("analytics.google.com", "/g/collect"),
        ("www.facebook.com", "/tr/"),
        ("consent.cookiefirst.com", "/track-api-call.json"),
        ("api.cookiefirst.com", "/prod/consent"),
    }),
    profile=str(Path.home() / ".cache" / "capture-rig" / "mym-chrome-profile"),
    default_port=None,
    capture_port=9263,
    plan="mirror_plan.mym.json",
    required_routes=(),
    required_states=(),
    placeholders=frozenset({"groupId", "postId", "albumId", "listId", "coperformerId"}),
    out_routes=("/app/login",),
    link_pages=(),
    user_media_labels=None,
    telemetry_prefixes=frozenset(),
    thread_query=None,
    thread_prefix=("app", "chat"),
    thread_verifiable=False,
    blocked_gets=frozenset({("/app/login", "logout")}),
)

SITES = {s.key: s for s in (FANSLY, FANVUE, MYM)}

RESERVED_PORTS = {port: site.key for site in SITES.values()
                  for port in (site.default_port, site.capture_port) if port is not None}


def port_refusal(site: Site, port: int) -> str | None:
    owner = RESERVED_PORTS.get(port)
    if owner is not None and owner != site.key:
        return f"port :{port} is reserved for {owner}"
    return None


def current() -> Site:
    key = os.environ.get("CAPTURE_SITE") or "fansly"
    if key not in SITES:
        raise SystemExit(f"CAPTURE_SITE={key!r} is not one of: {', '.join(SITES)}")
    return SITES[key]


if __name__ == "__main__":
    s = current()
    sys.stdout.write(f"{s.profile}\n{s.web_origin}/\n{s.default_port or ''}\n")
