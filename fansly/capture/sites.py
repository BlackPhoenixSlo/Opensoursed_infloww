from __future__ import annotations

import os
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

SKELETON_SELECTOR = '[class*="skeleton"], .el-skeleton, [class*="shimmer"]'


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
    session_paths: tuple[str, ...] = ()
    secret_names: tuple[str, ...] = ()
    skeleton_selector: str = SKELETON_SELECTOR
    read_posts: frozenset[tuple[str, str]] = frozenset()
    profile_reads: tuple[str, ...] = ()
    strict: bool = False
    thread_pages: tuple[str, ...] = ()
    thread_read: str | None = None
    chat_lists: tuple[str, ...] = ()
    inbox_list: str | None = None
    dark_key: str | None = None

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


PRIVACY_ROUTES = (
    "/", "/accountstatus", "/agendado", "/banco", "/becomecreator", "/chat", "/colecoes", "/creator-hub", "/follow",
    "/live", "/lixeira", "/meeting", "/myprivacy", "/mywallet", "/notificacao", "/posts/{postId}",
    "/postsarquivados", "/profile/{username}", "/referrals", "/settings/chat-settings", "/settings/creator",
    "/settings/language", "/settings/my-profile", "/settings/personal", "/settings/privacy", "/settings/refer",
    "/settings/security-menu", "/settings/subscription", "/settings/theme",
    "/settings/partners", "/settings/restrictions", "/promotion", "/calendar", "/collabs", "/notes",
    "/content-leak-report", "/documentos", "/bug-report",
    "/subscriptions", "/topcreators", "/vault", "/verificacao-identidade", "/{username}/live", "/{username}/tips",
)
PRIVACY_STATES = (
    "home/state-main-menu", "home/state-avatar-menu", "home/state-balance", "home/state-search",
    "home/state-post-create", "home/state-composer-poll", "home/state-composer-quiz",
    "home/state-composer-schedule", "home/state-composer-price", "home/state-composer-preview-media",
    "home/state-composer-comments-toggle", "home/state-composer-vault-picker", "home/state-composer-upload",
    "home/state-composer-audio", "home/state-post-menu", "home/state-post-edit", "home/state-post-delete-confirm",
    "home/state-media-viewer", "home/state-em-alta-carousel", "home/state-notifications-menu",
    "home/state-support-bubble", "home/state-cookie-banner", "home/state-loading", "home/state-phone-menu",
    "home/state-dark", "profile/state-bio-menu", "profile/state-edit", "profile/state-post-menu",
    "profile/state-plans", "profile/state-media-viewer", "post/state-menu", "post/state-comments",
    "chat/state-filters", "chat/state-new-message", "chat/state-new-message-recipients",
    "chat/state-new-message-price", "chat/state-schedule", "chat/state-schedule-day", "chat/state-settings",
    "chat/state-welcome-editor", "chat/state-search", "chat/state-empty-filter", "chat/state-phone-floating-menu",
    "chat/state-thread", "chat/state-thread-menu", "chat/state-thread-vault-picker", "chat/state-thread-paid-media",
    "chat/state-thread-video-call", "chat/state-thread-media-request", "chat/state-thread-gif-picker",
    "chat/state-thread-emoji-picker", "chat/state-thread-audio", "chat/state-thread-media-viewer",
    "chat/state-thread-fan-panel", "myprivacy/state-extrato", "myprivacy/state-extrato-period",
    "myprivacy/state-extrato-payment-method", "myprivacy/state-extrato-entry-type",
    "myprivacy/state-extrato-status", "myprivacy/state-extrato-empty", "myprivacy/state-sale-detail",
    "myprivacy/state-resumo", "myprivacy/state-resumo-international", "myprivacy/state-info-tooltip",
    "myprivacy/state-subscribers", "myprivacy/state-superfans", "myprivacy/state-stats", "myprivacy/state-live",
    "myprivacy/state-accesses", "banco/state-international", "banco/state-withdrawals", "banco/state-pix-key",
    "banco/state-withdraw", "vault/state-filter", "vault/state-item-menu", "vault/state-select",
    "vault/state-media-viewer", "vault/state-upload", "vault/state-empty", "colecoes/state-create",
    "agendado/state-calendar-day", "agendado/state-post-menu", "follow/state-tab", "notificacao/state-mimo-filter",
    "notificacao/state-type-tab", "notificacao/state-empty", "mywallet/state-recharge",
    "settings/security/state-2fa", "settings/security/state-password", "settings/state-affiliates",
    "settings/state-cards", "settings/state-delete-account",
)

PRIVACY = Site(
    key="privacy", name="Privacy",
    web_origin="https://privacy.com.br",
    api_origin="https://service.privacy.com.br",
    host_suffix="privacy.com.br",
    body_hosts=("service.privacy.com.br", "privacy.com.br"),
    telemetry=frozenset({
        ("privacy.com.br", "/cdn-cgi/zaraz/t"),
        ("privacy.com.br", "/api/log-exception"),
        ("www.google.com", "/ccm/collect"),
        ("ad.doubleclick.net", "/ccm/s/collect"),
        ("privacy.com.br", "/api/track"),
        ("service.privacy.com.br", "/event-logger-queue-receiver/queued-message/send"),
    }),
    profile=str(Path.home() / ".cache" / "capture-rig" / "privacy-chrome-profile"),
    default_port=None,
    capture_port=9265,
    plan="mirror_plan.privacy.json",
    required_routes=PRIVACY_ROUTES,
    required_states=PRIVACY_STATES,
    placeholders=frozenset({"username", "postId"}),
    out_routes=("/auth", "/v2/auth", "/login", "/redefinesenha", "/cadastro", "/strangler", "/qr", "/tiktok",
                "/age-verification", "/age-verification-callback", "/me/acquisitions", "/checkout", "/admin",
                "/api", "/help", "/termos", "/privacidade", "/about", "/brand", "/contato", "/howitworks",
                "/centroTransparencia", "/dmca", "/usc2257", "/sw.js", "/manifest.webmanifest"),
    link_pages=("chat", "myprivacy", "settings", "settings/"),
    user_media_labels=frozenset({"image", "video"}),
    telemetry_prefixes=frozenset({("privacy.com.br", "/securemetric/")}),
    thread_query=None,
    thread_prefix=("chat",),
    thread_verifiable=True,
    session_paths=("/auth*", "/v2/auth", "/login", "/redefinesenha", "/cadastro", "/Strangler/Login",
                   "/strangler/Signout", "/strangler/Authorize", "/qr", "/tiktok"),
)

LOYALFANS_ROUTES = (
    "/profile", "/messages", "/messages/w/{slug}", "/mass-message-statistics", "/schedule", "/fans/subscribers",
    "/fans/followers", "/manage-labels", "/analytics/dashboard", "/profile/subscription-discounts",
    "/{username}", "/settings/profile", "/settings/account", "/settings/account/settings",
    "/settings/account/security", "/settings/account/security/2fa", "/settings/account/security/password",
    "/settings/account/delegated-account", "/settings/privacy/account-privacy", "/settings/messages",
    "/settings/messages/messages-settings", "/settings/messages/messages-prices",
    "/settings/messages/message-price-rules", "/settings/messages/individual-prices",
    "/settings/messages/messages-automation", "/settings/earnings", "/settings/earnings/summary",
    "/settings/earnings/statements", "/settings/earnings/payout-status", "/settings/earnings/payout-method",
    "/settings/notifications/email", "/settings/notifications/internal", "/settings/notifications/push",
    "/settings/display",
)
LOYALFANS_STATES = (
    "home/state-main-menu", "home/state-phone-menu", "home/state-dark", "home/state-notifications-menu",
    "home/state-messages-menu", "home/state-media-cloud", "home/state-media-cloud-new-folder",
    "home/state-media-cloud-item-menu", "home/state-media-cloud-select", "home/state-mass-message",
    "home/state-mass-message-send-to", "home/state-mass-message-price", "home/state-mass-message-schedule",
    "home/state-post-create", "home/state-post-create-pricing", "home/state-post-create-schedule",
    "messages/state-filters", "messages/state-unread", "messages/state-more-menu", "messages/state-phone", "messages/state-dark", "messages/thread/state-options",
    "messages/thread/state-info-sidebar", "messages/thread/state-private-notes",
    "messages/thread/state-individual-price", "messages/thread/state-message-menu",
    "messages/thread/state-message-delete", "messages/thread/state-emoji-picker",
    "messages/thread/state-media-cloud-picker", "messages/thread/state-locked-media", "messages/thread/state-phone",
    "messages/thread/state-dark", "schedule/state-filters", "schedule/state-add", "schedule/state-phone",
    "fans/followers/state-filter", "fans/state-create-list", "manage-labels/state-create", "analytics/state-period",
    "subscription-discounts/state-create",
    "settings/account/delegated-account/state-add", "settings/messages/messages-automation/state-add",
    "settings/earnings/statements/state-period", "settings/profile/state-phone",
)

LOYALFANS = Site(
    key="loyalfans", name="LoyalFans",
    web_origin="https://www.loyalfans.com",
    api_origin="https://www.loyalfans.com",
    host_suffix="loyalfans.com",
    body_hosts=("www.loyalfans.com", "loyalfans.com"),
    telemetry=frozenset({
        ("www.google-analytics.com", "/g/collect"),
        ("region1.google-analytics.com", "/g/collect"),
        ("analytics.google.com", "/g/collect"),
        ("pagead2.googlesyndication.com", "/ccm/collect"),
        ("www.googletagmanager.com", "/td"),
        ("stream-log.dditscdn.com", "/v1/ngs/report"),
        ("log.dditscdn.com", "/v1/ngs/report"),
    }),
    profile=str(Path.home() / ".cache" / "capture-rig" / "loyalfans-chrome-profile"),
    default_port=None,
    capture_port=9273,
    plan="mirror_plan.loyalfans.json",
    required_routes=LOYALFANS_ROUTES,
    required_states=LOYALFANS_STATES,
    placeholders=frozenset({"username", "slug", "listId", "labelId", "shortId", "postSlug"}),
    out_routes=("/login", "/register", "/auth", "/reset", "/oauth", "/social-authentication", "/account-confirmation",
                "/confirmation", "/reactivate-account", "/newsletter", "/set-payout-method", "/setup", "/application",
                "/studio", "/away", "/redirect", "/api", "/assets", "/ngsw-worker.js"),
    link_pages=(),
    user_media_labels=frozenset({"public-cdn2", "lcm-cdn2", "cdn2"}),
    telemetry_prefixes=frozenset({
        ("firebaseinstallations.googleapis.com", "/v1/projects/"),
        ("fcmregistrations.googleapis.com", "/v1/projects/"),
    }),
    thread_query=None,
    thread_prefix=("messages",),
    thread_verifiable=True,
    session_paths=("/api/v1/logout", "/api/v1/messages/mark-conversation",
                   "/api/v1/messages/mark-conversations-as-read", "/api/v2/messages/gallery",
                   "/api/v2/messages/get-message",
                   "/api/v2/friendship/follow",
                   "/api/v2/friendship/request", "/api/v2/friendship/cancel-friend-request",
                   "/api/v2/friendship/confirm-friend-request", "/api/v2/friendship/reject-friend-request",
                   "/api/v2/auth/confirm", "/account-confirmation", "/oauth", "/reactivate-account",
                   "/socket.io", "/api/v1/messages/with", "*/idv/session", "*/age-verification/session",
                   "*/setup/account-sync", "/api/alternative-pay", "/api/v1/confirm-email-unsubscribe",
                   "/api/v1/check-email-unsubscribe", "/api/v1/sign/campaign", "/api/v1/chat/history", "/api/v2/away",
                   "/api/v2/charge", "/api/v2/download", "*/idv/status", "*/exports", "/api/v2/tracking-links/export",
                   "*/conversions/export"),
    read_posts=frozenset({
        ("www.loyalfans.com", "/api/v2/system-status"),
        ("www.loyalfans.com", "/api/v2/delegate/get-delegated-to"),
        ("www.loyalfans.com", "/api/v2/suggestions"),
        ("www.loyalfans.com", "/api/v2/stories/highlights"),
        ("www.loyalfans.com", "/api/v2/scheduled-events/future"),
        ("www.loyalfans.com", "/api/v2/subscriptions-campaigns"),
        ("www.loyalfans.com", "/api/v2/settings/security/2fa"),
        ("www.loyalfans.com", "/api/v1/settings/security/social-accounts"),
        ("www.loyalfans.com", "/api/v2/delegate/get-delegated"),
        ("www.loyalfans.com", "/api/v2/stories"),
        ("www.loyalfans.com", "/api/v1/timeline"),
        ("www.loyalfans.com", "/api/v2/posts/person-tags/release-forms/list"),
        ("www.loyalfans.com", "/api/v2/settings/message-pricing/individual/list"),
        ("www.loyalfans.com", "/api/v2/funds/earnings/months"),
        ("www.loyalfans.com", "/api/v2/funds/earnings/summary"),
        ("www.loyalfans.com", "/api/v2/funds/transactions-history/list"),
        ("www.loyalfans.com", "/api/v1/funds/payments-history"),
        ("www.loyalfans.com", "/api/v2/settings/payout-method/status"),
        ("www.loyalfans.com", "/api/v1/funds/transaction-history/list"),
        ("www.loyalfans.com", "/api/v1/settings/referrals"),
        ("www.loyalfans.com", "/api/v2/messages"),
        ("www.loyalfans.com", "/api/v2/messages/mass-message/stats"),
        ("www.loyalfans.com", "/api/v2/scheduled-events"),
        ("www.loyalfans.com", "/api/v2/scheduled-events/list"),
        ("www.loyalfans.com", "/api/v2/user-lists"),
        ("www.loyalfans.com", "/api/v2/user-lists/users"),
        ("www.loyalfans.com", "/api/v2/timeline/label/list"),
        ("www.loyalfans.com", "/api/v2/analytics"),
        ("www.loyalfans.com", "/api/v2/marketing-content/list"),
        ("www.loyalfans.com", "/api/v2/purchases"),
        ("www.loyalfans.com", "/api/v2/purchases/labels"),
        ("www.loyalfans.com", "/api/v2/social/feed"),
        ("www.loyalfans.com", "/api/v2/creators"),
        ("www.loyalfans.com", "/api/v2/advanced-search/top"),
        ("www.loyalfans.com", "/api/v2/newsfeed/photos"),
        ("www.loyalfans.com", "/api/v2/newsfeed/videos"),
        ("www.loyalfans.com", "/api/v2/shoutouts-requests"),
        ("www.loyalfans.com", "/api/v2/my-images-store"),
        ("www.loyalfans.com", "/api/v2/analytics/reports"),
        ("www.loyalfans.com", "/api/v2/analytics/reports/list"),
        ("www.loyalfans.com", "/api/v1/foreign/user/gallery"),
        ("www.loyalfans.com", "/api/v2/audios-store"),
        ("www.loyalfans.com", "/api/v1/chat-room/block-list"),
        ("www.loyalfans.com", "/api/v2/social/photos"),
        ("www.loyalfans.com", "/api/v2/social/videos"),
        ("www.loyalfans.com", "/api/v1/scheduled-posts"),
        ("www.loyalfans.com", "/api/v2/videos-store"),
        ("www.loyalfans.com", "/api/v2/private-notes/get"),
    }),
    profile_reads=("/api/v2/social/photos", "/api/v2/social/videos"),
    strict=True,
    thread_pages=("/messages/w", "/messages/m/w"),
    thread_read="/api/v1/messages/with",
    chat_lists=("app-messages-notifications",),
    inbox_list="app-inbox",
    dark_key="colorScheme",
)

SITES = {s.key: s for s in (FANSLY, FANVUE, MYM, PRIVACY, LOYALFANS)}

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
