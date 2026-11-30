import json, multiprocessing as mp, os, re, subprocess, sys, time
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
from mocks import BASE, BUILT, Relay, href_of, is_state, mirror_frame, mirror_pages, new_context, sign_in
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))
OUT=os.path.join(REPO,".scratch/fansly-mirror-check/clickall")
VIEWPORTS={"desktop":{"viewport":{"width":1440,"height":900}},"phone":{"viewport":{"width":390,"height":844},"is_mobile":True,"has_touch":True}}
WIRE = Path(REPO, "scripts/fansly-mirror/wire.mjs")

@cache
def modal_selector():
    return json.loads(subprocess.check_output([
        "node", "--input-type=module", "--eval",
        "const { MODAL } = await import(process.argv[1]); console.log(JSON.stringify(MODAL));",
        WIRE.as_uri(),
    ], text=True))

RISKY=re.compile(r"\b(?:delete|remove|cancel subscription|unsend|send|post|publish|pay|withdraw|log ?out|sign ?out)\b", re.I)
SETTLE_MS=600
NAV_WAIT_S=15
BOTH=("desktop","phone")
DESK=("desktop",)
THREAD=("messages/thread", "messages/thread/state-menu", "messages/thread/state-reaction-picker")
PROFILE=("profile/index", "profile/followers", "profile/following", "profile/media", "profile/media/pictures")
STATS=("statistics/audience", "statistics/content", "statistics/overview", "statistics/streams")
TOPBAR=("bookmarks/*", "creator/chat", "creator/coperformers*", "creator/index", "creator/management", "creator/payout/*", "creator/plans", "creator/streaming", "creator/subscribers", "creator/topsupporters", "creator/uploads", "creator/wallet/*", "home/*", "lists/*", *THREAD, "messages/index", *PROFILE, "settings/*", *STATS, "subscriptions/*", "tracking-links/index", "vault/index")
TOPBAR_PHONE=tuple(g for g in TOPBAR if not g.startswith("messages/"))
HOME=("home/index", "home/state-avatar-menu", "home/state-balance-menu", "home/state-post-create")
SIG_MARKS = [
    ("div.pointer", ".fa-filter-list", "filter-list"),
    (".create-story > app-account-avatar", None, "create-story"),
    (".story > app-account-avatar", None, "story"),
    ("div.bubble", ".fa-arrows-rotate", "arrows-rotate"),
    ("div.bubble", ".fa-pencil", "pencil"),
    *(("div.nav-bar-item", f".nav-bar-icon > .fa-{icon}", icon) for icon in ("magnifying-glass", "square-plus")),
]
MIRROR=tuple(f"{s}/*" for s in ("bookmarks", "creator", "home", "lists", "messages", "notifications", "profile", "scheduled", "settings", "statistics", "subscriptions", "tracking-links", "vault"))
def segments(pages, labels, reason):
    return [
        {"pages":pages, "sig":"button.segment [page]", "label":label, "viewports":BOTH, "kind":"not-mirrored", "reason":reason}
        for label in labels
    ]

STAT_SEGMENT = "statistics range/metric segment; that view never captured"
INERT=[
    {"pages":"home/*", "sig":"a [page]", "label":"Lorem ipsum", "viewports":BOTH, "kind":"not-mirrored", "reason":"link inside a feed post's text, href #; post pages not held"},
    {"pages":"settings/account", "sig":"div.blue-1-hover-only.flex-0.margin-right-2.pointer [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"settings back chevron; destination never captured"},
    {"pages":"settings/privacy", "sig":"a [page]", "label":"here", "viewports":BOTH, "kind":"external", "reason":"'Learn more about permissions' help-article link"},
    {"pages":"home/*", "sig":"a.available.live-mode-1.online-indicator.status-mode-1 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"another account's avatar link in the feed, href #; fan profiles not held"},
    {"pages":("home/index", "home/state-avatar-menu", "home/state-post-create"), "sig":"a.available.live-mode-1.online-indicator.status-mode-4 [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"another account's avatar link in the feed, href #; fan profiles not held"},
    {"pages":"home/*", "sig":"a.away.live-mode-1.online-indicator.status-mode-1 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"another account's avatar link in the feed, href #; fan profiles not held"},
    {"pages":("home/index", "home/state-avatar-menu", "home/state-post-create"), "sig":"a.away.live-mode-1.online-indicator.status-mode-4 [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"another account's avatar link in the feed, href #; fan profiles not held"},
    *({"pages":pages, "sig":"a.col-name.username-wrapper [page]", "label":f"Fan {n}@fan{n} Fan 2 Fan 3 Fan 4", "viewports":vps, "kind":"not-mirrored", "reason":"another account's name link in feed or follow list, href #; fan profiles not held"}
      for pages, vps, ns in ((("home/*", "profile/following"), BOTH, (8, 9, 10, 11)), ("profile/followers", BOTH, (5,)), ("profile/following", BOTH, (7, 42, 44, 46, 50)),
                             (("home/index", "home/state-post-create"), DESK, (13, 15, 16, 18, 20, 21, 22, 24))) for n in ns),
    {"pages":"settings/privacy", "sig":"a.cookie-policy-link [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"cookie-policy link, href #; policy page not in the plan"},
    {"pages":"creator/coperformers", "sig":"a.cv-learn-more [page]", "label":"Learn how to verify and feature others o", "viewports":BOTH, "kind":"external", "reason":"'Learn how to verify' help-article link"},
    {"pages":("home/index", "home/state-avatar-menu", "home/state-post-create"), "sig":"a.live-mode-1.offline.status-mode-4 [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"another account's avatar link in the feed, href #; fan profiles not held"},
    {"pages":"home/state-avatar-menu", "sig":"a.nav-dropdown-item [page]", "label":"Creator Hub (Fansly Guide)", "viewports":DESK, "kind":"external", "reason":"avatar-menu creator-hub item, Fansly's guide site"},
    {"pages":"home/state-avatar-menu", "sig":"a.nav-dropdown-item [page]", "label":"Help Center", "viewports":DESK, "kind":"external", "reason":"avatar-menu help-center item, Fansly's help site"},
    {"pages":"home/state-avatar-menu", "sig":"a.nav-dropdown-item [page]", "label":"Merch Store", "viewports":DESK, "kind":"external", "reason":"avatar-menu merch-store item, separate shop site"},
    {"pages":"home/*", "sig":"a.only-username.username-wrapper [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"another account's username link in the feed, href #; fan profiles not held"},
    {"pages":"messages/thread/state-notes-edit", "sig":"a.username-wrapper [div.modal-header]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"fan's name link in the notes popup header, href #; fan profiles not held"},
    {"pages":STATS, "sig":"a.stats-notice-link [page]", "label":"View the legacy For You charts", "viewports":BOTH, "kind":"not-mirrored", "reason":"'View the legacy charts' link, href #; legacy stats pages not in the plan"},
    {"pages":("profile/followers", "profile/following"), "sig":"app-account-avatar [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"follower/following row avatar link, href #; fan profiles not held"},
    {"pages":THREAD, "sig":"app-account-avatar.avatar.flex-0 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"fan's avatar in the chat header, href #; fan profiles not held"},
    {"pages":PROFILE, "sig":"app-account-banner.profile-banner-image [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"profile banner opens the media viewer, never captured"},
    {"pages":THREAD, "sig":"app-group-message-attachment.attachment.auto-size [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"message attachment opens the media viewer, never captured"},
    {"pages":"creator/plans/state-tier-create", "sig":"app-icon.benefit-remove.pointer [div.modal-body]", "label":None, "viewports":BOTH, "kind":"write", "reason":"removes a tier benefit sent with Create"},
    {"pages":("home/index", "home/state-post-create"), "sig":"app-suggested-account.border-color.feed-suggestion [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"suggested-account card, href #; fan profiles not held"},
    {"pages":"creator/coperformers/new/manual", "sig":"app-xd-checkbox [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"form checkbox sent with the form's submit"},
    {"pages":("creator/plans/state-gift-code-create", "creator/plans/state-promotion-edit"), "sig":"app-xd-checkbox [div.modal-body]", "label":None, "viewports":BOTH, "kind":"write", "reason":"form checkbox sent with the form's submit"},
    {"pages":"home/state-balance-menu", "sig":"button.btn.shop-chip.solid-grey.v2 [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"balance top-up amount chip, starts a payment"},
    {"pages":THREAD, "sig":"button.flex-align-self-center.icon-stack.input-addon.margin-right-3 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"composer price (fa-dollar-sign) panel, never captured"},
    {"pages":THREAD, "sig":"button.input-addon.margin-right-3 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"composer text-style / voice panel, never captured"},
    {"pages":"statistics/overview/state-custom-range", "sig":"button.other.xdp-day [div.modal-body]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"date-picker day; a picked range never captured"},
    {"pages":"statistics/overview/state-custom-range", "sig":"button.selected.xdp-day [div.modal-body]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"date-picker day; a picked range never captured"},
    {"pages":"statistics/overview/state-custom-range", "sig":"button.xdp-day [div.modal-body]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"date-picker day; a picked range never captured"},
    {"pages":"statistics/overview/state-custom-range", "sig":"button.xdp-title [div.modal-body]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"date-picker month title; month/year view never captured"},
    {"pages":"statistics/overview/state-custom-range", "sig":"button.xdp-today [div.modal-body]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"date-picker Today; a picked range never captured"},
    *segments(("statistics/audience", "statistics/content", "statistics/streams"), ("7 days", "90 days"), STAT_SEGMENT),
    *segments(("statistics/audience", "statistics/content"), ("Timeline", "Other"), STAT_SEGMENT),
    *segments("statistics/audience", ("Watched", "Profile visits"), STAT_SEGMENT),
    *segments("statistics/content", ("Unique viewers", "Watch time", "Completed", "Watched %", "vs viewers"), STAT_SEGMENT),
    *segments("statistics/overview", ("7 days", "90 days", "Timeline", "Other"), "overview range/chart segment; that view never captured"),
    {"pages":THREAD, "sig":"button.send-button [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"chat composer send button, sends a message"},
    {"pages":"settings/connections", "sig":"div.Twitch.btn.flex-row.login-provider [page]", "label":None, "viewports":BOTH, "kind":"external", "reason":"CONNECT Twitch, OAuth on twitch.tv"},
    {"pages":"settings/connections", "sig":"div.Twitter.btn.flex-row.login-provider [page]", "label":None, "viewports":BOTH, "kind":"external", "reason":"CONNECT X, OAuth on x.com"},
    {"pages":"profile/state-edit", "sig":"div.banner-container [div.modal-content]", "label":None, "viewports":DESK, "kind":"write", "reason":"banner upload, input type=file"},
    {"pages":"home/*", "sig":"div.blue-1-hover-only.dark-blue-1.emojis.footer-secondary-mic [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"post composer voice recorder, never captured"},
    {"pages":THREAD, "sig":"div.blue-1-hover-only.dark-blue-1.font-size-xs.gallery-hot-icon [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"chat header shared-media gallery (fa-images), never captured"},
    {"pages":"creator/topsupporters", "sig":"div.blue-1-hover-only.dark-blue-1.from.pointer [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"From date picker, never captured"},
    {"pages":"creator/topsupporters", "sig":"div.blue-1-hover-only.dark-blue-1.pointer.till [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"To date picker, never captured"},
    {"pages":"messages/thread/state-reaction-picker", "sig":"div.blue-1-hover-only.hover-visible.margin-right-1.pointer [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"message reply (fa-reply); reply-to composer never captured"},
    {"pages":("home/index", "home/state-post-create"), "sig":"div.bold.btn.fllow-button.font-size-xs [page]", "label":"Follow", "viewports":DESK, "kind":"write", "reason":"Follow on a suggested account"},
    {"pages":("home/index", "home/state-post-create"), "sig":"div.bold.btn.font-size-xs.margin-top-1 [page]", "label":"Watch", "viewports":DESK, "kind":"not-mirrored", "reason":"Watch on a live suggestion; live stream page not held"},
    {"pages":"home/*", "sig":"div.border-color.feed-item-content [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"feed post card opens the post page, never captured"},
    {"pages":"home/*", "sig":"div.border-color.feed-item-content.is-quote [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"quoted post card opens the post page, never captured"},
    {"pages":("home/index", "home/state-balance-menu", "home/state-post-create"), "sig":"div.border-color.feed-suggestion [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"live-now suggestion card; live stream page not held"},
    {"pages":"home/*", "sig":"div.btn.disabled.new-post-btn.solid-blue [page]", "label":"Post", "viewports":DESK, "kind":"write", "reason":"composer Post, publishes a post"},
    {"pages":"creator/streaming", "sig":"div.btn.flex-align-self-start.margin-top-2.solid-blue [page]", "label":"Generate Stream Key", "viewports":DESK, "kind":"write", "reason":"Generate Stream Key creates a new key"},
    {"pages":"messages/index", "sig":"div.btn.margin-right-1.mark-read-btn.outline-dark-blue [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"Mark as read marks chats read"},
    {"pages":"settings/display", "sig":"div.btn.outline-blue [page]", "label":"Dark ModeLight Mode", "viewports":BOTH, "kind":"write", "reason":"theme toggle saves the display setting"},
    {"pages":"profile/followers", "sig":"div.btn.outline-blue [page]", "label":"Follow", "viewports":BOTH, "kind":"write", "reason":"Follow back on a follower row"},
    {"pages":"creator/management", "sig":"div.btn.solid-blue.v2 [page]", "label":"Add Moderator", "viewports":DESK, "kind":"not-mirrored", "reason":"Add Moderator flow; no management State captured"},
    {"pages":"creator/coperformers/new/manual", "sig":"div.btn.solid-blue.v2 [page]", "label":"Continue", "viewports":DESK, "kind":"write", "reason":"submits the co-performer details form"},
    {"pages":"creator/coperformers/new/sign", "sig":"div.btn.solid-blue.v2 [page]", "label":"Get a signing link", "viewports":DESK, "kind":"write", "reason":"creates a co-performer signing link"},
    {"pages":"creator/coperformers/new/request", "sig":"div.btn.solid-blue.v2 [page]", "label":"Send request", "viewports":DESK, "kind":"write", "reason":"sends a co-performer request"},
    {"pages":"settings/account", "sig":"div.btn.solid-blue.v2 [page]", "label":"Setup 1 Factor Authentication", "viewports":DESK, "kind":"write", "reason":"two-factor setup changes account security"},
    {"pages":"creator/plans/state-promotion-edit", "sig":"div.btn.solid-grey.v2 [div.modal-body]", "label":"Available From Thursday, Nov 26, 2026 at", "viewports":DESK, "kind":"not-mirrored", "reason":"promotion start date picker, never captured"},
    {"pages":"creator/plans/state-promotion-edit", "sig":"div.btn.solid-grey.v2 [div.modal-body]", "label":"Available Until Thursday, Dec 3, 2026 at", "viewports":DESK, "kind":"not-mirrored", "reason":"promotion end date picker, never captured"},
    {"pages":"settings/account", "sig":"div.btn.solid-grey.v2 [page]", "label":"Change Email", "viewports":DESK, "kind":"write", "reason":"Change Email changes the account email"},
    {"pages":"settings/account", "sig":"div.btn.solid-grey.v2 [page]", "label":"Change Password", "viewports":DESK, "kind":"write", "reason":"Change Password changes the account password"},
    {"pages":"creator/plans", "sig":"div.btn.solid-grey.v2 [page]", "label":"Disable", "viewports":DESK, "kind":"write", "reason":"Disable turns a plan or promotion off"},
    {"pages":"creator/plans/state-promotion-edit", "sig":"div.btn.solid-grey.v2 [div.modal-body]", "label":"Disable", "viewports":DESK, "kind":"write", "reason":"Disable turns a plan or promotion off"},
    {"pages":"creator/plans/state-gift-code-create", "sig":"div.btn.solid-grey.v2 [div.modal-body]", "label":"Pick End Date", "viewports":DESK, "kind":"not-mirrored", "reason":"gift-code end date picker, never captured"},
    {"pages":"creator/plans/state-gift-code-create", "sig":"div.btn.solid-grey.v2 [div.modal-body]", "label":"Pick Start Date", "viewports":DESK, "kind":"not-mirrored", "reason":"gift-code start date picker, never captured"},
    {"pages":"settings/privacy", "sig":"div.btn.solid-grey.v2 [page]", "label":"Verify", "viewports":DESK, "kind":"not-mirrored", "reason":"KYC re-verification flow, never captured"},
    {"pages":"settings/account", "sig":"div.btn.solid-red.v2 [page]", "label":"Delete Account", "viewports":DESK, "kind":"write", "reason":"Delete Account (data-menu-item delete-account)"},
    {"pages":"messages/index", "sig":"div.bubble [page]", "label":"Lorem ipsum", "viewports":BOTH, "kind":"not-mirrored", "reason":"chat-list filter bubble; filtered chat list never captured"},
    {"pages":"home/*", "sig":"div.bubble [page]", "label":"For You", "viewports":BOTH, "kind":"not-mirrored", "reason":"feed For You filter; that feed never captured"},
    {"pages":"home/*", "sig":"div.bubble [page]", "label":"Subscribed", "viewports":BOTH, "kind":"not-mirrored", "reason":"feed Subscribed filter; that feed never captured"},
    {"pages":PROFILE, "sig":"div.collection-item [page]", "label":"New Album", "viewports":BOTH, "kind":"not-mirrored", "reason":"existing album card; album pages never captured"},
    {"pages":"home/state-avatar-menu", "sig":"div.danger.dropdown-item.nav-dropdown-item.red-1-hover-only [page]", "label":"Logout", "viewports":DESK, "kind":"write", "reason":"Logout ends the session"},
    {"pages":"messages/thread/state-reaction-picker", "sig":"div.delete-my-message.hover-visible.pointer.red-1-hover-only [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"deletes own message (fa-trash-can)"},
    {"pages":"home/state-post-create", "sig":"div.dropdown-item [page]", "label":"From Vault", "viewports":DESK, "kind":"not-mirrored", "reason":"composer vault picker, never captured"},
    {"pages":"messages/thread/state-menu", "sig":"div.dropdown-item [page]", "label":"Lorem ipsumFan 5 Fan 2 Fan 3 Fan 4", "viewports":BOTH, "kind":"write", "reason":"chat menu Block item (data-menu-item block, fa-ban)"},
    {"pages":"vault/index", "sig":"div.fansly-album-card.vault-album [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"vault album card; album pages never captured"},
    {"pages":("settings/notifications", "settings/privacy", "creator/plans"), "sig":"div.fansly-settings-row.toggle-row [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"settings toggle row saves the setting"},
    {"pages":"messages/thread/state-list-select", "sig":"div.flex-align-center.flex-row.list [div.modal-body]", "label":None, "viewports":BOTH, "kind":"write", "reason":"list row checkbox adds the fan to a list"},
    {"pages":"home/*", "sig":"div.flex-row.fyp-gallery.margin-top-2 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"suggested media gallery opens the media viewer, never captured"},
    {"pages":PROFILE, "sig":"div.fllow-button.new-style [page]", "label":"Tags", "viewports":BOTH, "kind":"not-mirrored", "reason":"profile Tags panel, never captured"},
    {"pages":"messages/thread/state-notes-edit", "sig":"div.icon-right.pointer [div.modal-content]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"notes field clear icon: no saved note to delete (no has-notes on this fan's notes-icon), clears only a typed draft"},
    {"pages":TOPBAR, "sig":"div.leaderboard-item.margin-left-1.nav-bar-item [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"top-bar leaderboard (fa-ranking-star); leaderboard not in the plan"},
    {"pages":TOPBAR_PHONE, "sig":"div.leaderboard-item.margin-left-1.nav-bar-item [page]", "label":None, "viewports":("phone",), "kind":"not-mirrored", "reason":"top-bar leaderboard (fa-ranking-star); leaderboard not in the plan"},
    {"pages":("messages/thread", "messages/thread/state-reaction-picker"), "sig":"div.liked.liked-type [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"own reaction chip, click removes it (unlike-icon)"},
    {"pages":TOPBAR, "sig":"div.margin-left-1.nav-bar-item.support-item [page]", "label":None, "viewports":DESK, "kind":"external", "reason":"top-bar support button, Intercom chat"},
    {"pages":TOPBAR_PHONE, "sig":"div.margin-left-1.nav-bar-item.support-item [page]", "label":None, "viewports":("phone",), "kind":"external", "reason":"top-bar support button, Intercom chat"},
    {"pages":("creator/plans/state-tier-create", "creator/plans/state-promotion-edit"), "sig":"div.modal-check.pointer [div.modal-body]", "label":None, "viewports":BOTH, "kind":"write", "reason":"modal checkbox sent with the form's submit"},
    {"pages":TOPBAR, "sig":"div.nav-bar-item.sm-mobile-hidden [page]", "label":"", "viewports":DESK, "kind":"not-mirrored", "reason":"top-bar search (fa-magnifying-glass); search not in the plan"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item [page]", "label":"Leaderboard", "viewports":DESK, "kind":"not-mirrored", "reason":"avatar-menu Leaderboard; page not in the plan"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item [page]", "label":"Media Collection", "viewports":DESK, "kind":"not-mirrored", "reason":"avatar-menu Media Collection; page not in the plan"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item [page]", "label":"Privacy Policy", "viewports":DESK, "kind":"not-mirrored", "reason":"avatar-menu Privacy Policy; page not in the plan"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item [page]", "label":"Referrals", "viewports":DESK, "kind":"not-mirrored", "reason":"avatar-menu Referrals; page not in the plan"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item [page]", "label":"Terms", "viewports":DESK, "kind":"not-mirrored", "reason":"avatar-menu Terms; page not in the plan"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item.zendesk-item [page]", "label":None, "viewports":DESK, "kind":"external", "reason":"avatar-menu Contact Support, Intercom chat"},
    {"pages":"messages/index", "sig":"div.new-message-btn.stacked-icons [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"new-message composer (fa-circle-plus), never captured"},
    {"pages":"home/*", "sig":"div.new-story-badge-wrapper.pointer [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"new story (fa-plus) uploads a story"},
    {"pages":("profile/index", "profile/media", "profile/media/pictures"), "sig":"div.noselect.subscription-plan.three-month [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"subscription plan card starts a subscribe"},
    {"pages":"settings/privacy", "sig":"div.option [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"multi-toggle option saves the setting"},
    {"pages":HOME, "sig":"div.pointer{filter-list} [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"suggested media filter (fa-filter-list), never captured"},
    {"pages":"creator/plans/state-tier-create", "sig":"div.pointer.selected-color [div.modal-body]", "label":None, "viewports":BOTH, "kind":"write", "reason":"tier colour picker sent with Create"},
    {"pages":"settings/notifications", "sig":"div.selected.switch.v2 [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"settings switch saves the setting"},
    {"pages":"settings/notifications", "sig":"div.switch.v2 [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"settings switch saves the setting"},
    {"pages":"creator/index", "sig":"div.settings-item [page]", "label":"Creator Hub(Fansly Guide)", "viewports":BOTH, "kind":"external", "reason":"creator-hub item, Fansly's guide site"},
    {"pages":"creator/index", "sig":"div.settings-item [page]", "label":"Earning StatisticsLegacy", "viewports":BOTH, "kind":"not-mirrored", "reason":"legacy earning stats; page not in the plan"},
    {"pages":"creator/index", "sig":"div.settings-item [page]", "label":"Followers", "viewports":BOTH, "kind":"not-mirrored", "reason":"creator/followers redirects to /creator (not-captured.mjs)"},
    {"pages":"creator/index", "sig":"div.settings-item [page]", "label":"Profile StatisticsLegacy", "viewports":BOTH, "kind":"not-mirrored", "reason":"legacy profile stats; page not in the plan"},
    {"pages":"subscriptions/index", "sig":"div.tab-nav-item [page]", "label":"All (0)", "viewports":BOTH, "kind":"not-mirrored", "reason":"All tab; that list never captured"},
    {"pages":"subscriptions/index", "sig":"div.tab-nav-item [page]", "label":"Expired (0)", "viewports":BOTH, "kind":"not-mirrored", "reason":"Expired tab; that list never captured"},
    {"pages":"creator/subscribers", "sig":"div.tab-nav-item [page]", "label":"All (1)", "viewports":BOTH, "kind":"not-mirrored", "reason":"All tab; that list never captured"},
    {"pages":"creator/subscribers", "sig":"div.tab-nav-item [page]", "label":"Expired (1)", "viewports":BOTH, "kind":"not-mirrored", "reason":"Expired tab; that list never captured"},
    {"pages":"creator/chat", "sig":"div.tab-nav-item [page]", "label":"Automated Messages", "viewports":BOTH, "kind":"not-mirrored", "reason":"Automated Messages tab, never captured"},
    {"pages":"creator/chat", "sig":"div.tab-nav-item [page]", "label":"Broadcast Message Stats", "viewports":BOTH, "kind":"not-mirrored", "reason":"Broadcast Message Stats tab, never captured"},
    {"pages":"creator/plans", "sig":"div.tab-nav-item [page]", "label":"Inactive", "viewports":BOTH, "kind":"not-mirrored", "reason":"Inactive plans tab, never captured"},
    {"pages":"creator/plans/state-tier-create", "sig":"div.tab-nav-item [div.modal-body]", "label":"Pricing", "viewports":BOTH, "kind":"not-mirrored", "reason":"tier Pricing tab, never captured"},
    {"pages":"settings/payments", "sig":"div.tab-nav-item [page]", "label":"Wallet activity", "viewports":BOTH, "kind":"not-mirrored", "reason":"Wallet activity tab, never captured"},
    {"pages":("home/index", "home/state-post-create"), "sig":"i.blue-1-hover-only.dark-blue-1.fa-arrows-rotate.fal [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"suggestions refresh; another suggestion set never captured"},
    {"pages":"home/*", "sig":"i.blue-1.fa-bullseye.fa-fw.fal [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"post composer targeting panel, never captured"},
    {"pages":"home/*", "sig":"i.blue-1.fa-calendar.fa-fw.fal [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"post composer schedule panel, never captured"},
    {"pages":"home/*", "sig":"i.blue-1.fa-square-poll-vertical.fal.hover-effect [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"post composer poll panel, never captured"},
    {"pages":"profile/index", "sig":"i.blue-1.fa-light.fa-magnifying-glass.pointer [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"profile post search; results never captured"},
    {"pages":"settings/connections", "sig":"span.connected-remove [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"Remove unlinks a connected account"},
    {"pages":"creator/coperformers/new/manual", "sig":"span.cp-no-expiry-label.pointer [page]", "label":None, "viewports":BOTH, "kind":"write", "reason":"ID-no-expiry checkbox sent with Continue"},
    {"pages":"messages/index", "sig":"a.available.live-mode-1.online-indicator.status-mode-1 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"fan's avatar link in the chat list, href #; fan profiles not held"},
    {"pages":"messages/index", "sig":"a.live-mode-1.offline.status-mode-1 [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"fan's avatar link in the chat list, href #; fan profiles not held"},
    {"pages":THREAD, "sig":"a.username-wrapper [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"fan's name link in the chat header, href #; fan profiles not held"},
    {"pages":"creator/wallet/history", "sig":"a.username-wrapper [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"fan's name link on a wallet history row, href #; fan profiles not held"},
    {"pages":HOME, "sig":"app-account-avatar{create-story} [page]", "label":"", "viewports":BOTH, "kind":"write", "reason":"create-story avatar uploads a story (its profile link has pointer-events none)"},
    {"pages":HOME, "sig":"app-account-avatar{story} [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"another account's story avatar, href #; story viewer never captured"},
    {"pages":THREAD, "sig":"app-account-avatar.avatar [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"message-list avatar link, href #; fan profiles not held"},
    {"pages":"profile/index", "sig":"app-account-avatar.avatar [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"own avatar on the own profile, links to this page; avatar viewer never captured"},
    {"pages":"creator/subscribers", "sig":"button.btn.subscription-filter.text.v2 [page]", "label":"Filter by subscription tier", "viewports":DESK, "kind":"not-mirrored", "reason":"subscriber tier filter; filtered list never captured"},
    {"pages":"home/*", "sig":"button.tf-btn [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"post composer text-format button; formatted draft never captured"},
    {"pages":"home/*", "sig":"div.active.post-option-chip [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"post composer option chip, toggles a setting sent with Post"},
    {"pages":"home/*", "sig":"div.post-option-chip [page]", "label":None, "viewports":DESK, "kind":"write", "reason":"post composer option chip, toggles a setting sent with Post"},
    {"pages":"creator/plans/state-tier-create", "sig":"div.benefit-add.btn.solid-grey.v2 [div.modal-body]", "label":"Add Benefit", "viewports":DESK, "kind":"write", "reason":"adds a tier benefit sent with Create"},
    {"pages":"profile/state-edit", "sig":"div.blue-1-hover-only.icon-wrapper [div.modal-content]", "label":None, "viewports":DESK, "kind":"write", "reason":"avatar upload (camera), input type=file"},
    {"pages":"settings/sessions", "sig":"div.btn.solid-grey.v2 [page]", "label":"", "viewports":DESK, "kind":"not-mirrored", "reason":"sessions refresh (fa-arrows-rotate); another session list never captured"},
    {"pages":"settings/sessions", "sig":"div.btn.solid-red.v2 [page]", "label":"", "viewports":DESK, "kind":"write", "reason":"ends all other sessions"},
    {"pages":"creator/plans", "sig":"div.btn.solid-grey.v2 [page]", "label":"Copy Link", "viewports":DESK, "kind":"not-mirrored", "reason":"copies the plan link to the clipboard; no view change"},
    {"pages":"settings/account", "sig":"div.btn.solid-grey.v2 [page]", "label":"Copy link", "viewports":DESK, "kind":"not-mirrored", "reason":"copies the profile link to the clipboard; no view change"},
    {"pages":"creator/plans", "sig":"div.btn.solid-grey.v2 [page]", "label":"Edit", "viewports":DESK, "kind":"not-mirrored", "reason":"plan edit popup, never captured"},
    {"pages":"settings/about", "sig":"div.btn.solid-grey.v2 [page]", "label":"Lorem ipsum", "viewports":DESK, "kind":"not-mirrored", "reason":"about-page reload button reloads the app; no view captured"},
    {"pages":"settings/about", "sig":"div.btn.solid-grey.v2 [page]", "label":"Lorem ipsum dolor sit amet.", "viewports":DESK, "kind":"not-mirrored", "reason":"check for updates; update result never captured"},
    *({"pages":(*HOME, "messages/index"), "sig":f"div.bubble{{{mark}}} [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"feed or chat-list refresh/edit bubble; its result never captured"}
      for mark in ("arrows-rotate", "pencil")),
    {"pages":"profile/followers", "sig":"div.bubble{arrows-rotate} [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"follower list refresh; another list never captured"},
    {"pages":"bookmarks/*", "sig":"div.bubble [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"album back arrow (fa-arrow-left) returns to the bookmarks Overview, never captured; /bookmarks shows the same Purchases album"},
    {"pages":PROFILE, "sig":"a.col-name.no-interaction.username-wrapper [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"Fansly's own name, class no-interaction, no href: Fansly's click does nothing"},
    {"pages":"bookmarks/*", "sig":"div.bubble [page]", "label":"Overview", "viewports":BOTH, "kind":"not-mirrored", "reason":"bookmarks Overview view, never captured"},
    {"pages":"bookmarks/*", "sig":"div.bubble.size-limited [page]", "label":"New Album", "viewports":BOTH, "kind":"not-mirrored", "reason":"bookmarks new-album popup, never captured"},
    {"pages":("profile/index", "profile/media", "profile/media/pictures"), "sig":"div.bubble.xd-drag-ignore [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"profile tab reorder bubble (fa-arrows-up-down-left-right); reorder mode never captured"},
    {"pages":("profile/index", "profile/media", "profile/media/pictures"), "sig":"div.bubble.xd-drag-ignore{pencil} [page]", "label":"", "viewports":BOTH, "kind":"not-mirrored", "reason":"profile tab edit bubble; tab editor never captured"},
    {"pages":PROFILE, "sig":"div.collection-item [page]", "label":"New", "viewports":BOTH, "kind":"not-mirrored", "reason":"new album card; album popup never captured"},
    {"pages":"home/state-post-create", "sig":"div.dropdown-item [page]", "label":"Upload New", "viewports":DESK, "kind":"write", "reason":"composer file upload, input type=file"},
    {"pages":"home/state-avatar-menu", "sig":"div.nav-dropdown-item [page]", "label":"Creator", "viewports":DESK, "kind":"not-mirrored", "reason":"avatar-menu Creator section expander; expanded menu never captured"},
    {"pages":"settings/payments", "sig":"div.nav-item [page]", "label":"0", "viewports":BOTH, "kind":"not-mirrored", "reason":"payment history pager; other pages never captured"},
    {"pages":"settings/payments", "sig":"div.nav-item [page]", "label":"1", "viewports":BOTH, "kind":"not-mirrored", "reason":"payment history pager; other pages never captured"},
    {"pages":"messages/index", "sig":"div.new-message-btn [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"chat-list pop-out (fa-up-right-from-square), separate window never captured"},
    {"pages":('home/index', 'home/state-balance-menu', 'home/state-post-create'), "sig":"i.blue-1-hover-only.fa-chevron-right.fa-fw.fal [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"suggestions pager; next set never captured"},
    {"pages":('home/index', 'home/state-post-create'), "sig":"i.blue-1-hover-only.fa-circle.fa-fw.fal [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"suggestions pager dot; other set never captured"},
    {"pages":('home/index', 'home/state-post-create'), "sig":"i.blue-1.fa-circle.fa-fw.fas [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"suggestions pager dot; other set never captured"},
    {"pages":"home/*", "sig":"i.blue-1.fa-align-justify.fa-fw.fal [page]", "label":None, "viewports":DESK, "kind":"not-mirrored", "reason":"post composer footer panel (fa-align-justify), never captured"},
    {"pages":"profile/index", "sig":"i.blue-1.fa-arrows-rotate.fa-fw.fal [page]", "label":None, "viewports":BOTH, "kind":"not-mirrored", "reason":"profile refresh; another post set never captured"},
    {"pages":TOPBAR_PHONE, "sig":"button.balance-dropdown.balance-trigger.sm-mobile-visible [page]", "label":"Balance and add funds", "viewports":("phone",), "kind":"not-mirrored", "reason":"phone balance sheet, never captured (balance State is the desktop dropdown)"},
    *({"pages":"messages/thread/state-reaction-picker", "sig":f"div.{c} [page]", "label":"", "viewports":DESK, "kind":"write", "reason":"message reaction emoji, sends a reaction"}
      for c in ("cry-laugh.emoji", "emoji.fire", "emoji.heart", "emoji.sad", "emoji.surprised", "emoji.thumbs-down", "emoji.thumbs-up")),
    {"pages":MIRROR, "sig":"div.nav-bar-item{magnifying-glass} [page]", "label":"", "viewports":("phone",), "kind":"not-mirrored", "reason":"phone bottom-bar search; search not in the plan"},
    {"pages":MIRROR, "sig":"div.nav-bar-item{square-plus} [page]", "label":"", "viewports":("phone",), "kind":"not-mirrored", "reason":"phone bottom-bar new post; the phone composer never captured"},
    {"pages":"messages/index", "sig":"div.avatar-container.noselect.pointer [page]", "label":None, "viewports":("phone",), "kind":"not-mirrored", "reason":"phone chat-list header account menu, never captured"},
    {"pages":"profile/state-edit", "sig":"a [div.xdModal]", "label":"backdrop", "viewports":("phone",), "kind":"covered", "covered_by":"frame app-profile-edit-modal.active-modal [app-profile-edit-modal.active-modal]", "reason":"phone edit-profile modal fills the viewport over its backdrop (covered_by app-profile-edit-modal.active-modal); the modal X closes it"},
]

SHARED="""const chrome = "header, nav, footer, aside, [data-oi-nav]";
  const landOf = (e, modal) => { const l = e.closest(modal + ", " + chrome); return l ? l.localName + (l.classList[0] ? "." + l.classList[0] : "") : "page"; };"""

COLLECT="""([modal, scope, sigMarks]) => {
  const root = (scope && document.querySelector(scope)) || document.body;
  const cur = (e) => e && e.nodeType === 1 ? getComputedStyle(e).cursor : "";
  const set = new Set();
  for (const e of root.querySelectorAll("a, button, [role=button], .btn, input[type=checkbox], input[type=radio], select, [tabindex]:not([tabindex='-1'])"))
    set.add(e.matches("a.oi-state-link") && e.parentElement !== root ? e.parentElement : e);
  for (const e of root.querySelectorAll("*")) if (cur(e) === "pointer" && cur(e.parentElement) !== "pointer") set.add(e.matches("a.oi-state-link") ? e.parentElement : e);
  const same = (a, b) => { const r = a.getBoundingClientRect(), s = b.getBoundingClientRect(); return Math.abs(r.x - s.x) < 3 && Math.abs(r.y - s.y) < 3 && Math.abs(r.width - s.width) < 3 && Math.abs(r.height - s.height) < 3; };
  const els = [...set].filter((e) => {
    for (let p = e.parentElement; p; p = p.parentElement) if (set.has(p) && (p.matches("a[href], button") || same(p, e))) return false;
    const r = e.getBoundingClientRect();
    return e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && r.width >= 1 && r.height >= 1;
  });
  window.__oiCA = els;
  SHARED
  const current = ".tab-nav-item.selected, .tab-nav-item2.selected, .nav-bar-item.selected, [aria-current=page], [aria-selected=true]";
  const shown = new URL(parent.location.href);
  const samePage = (e) => {
    const a = e.closest("a[href]") || e.querySelector(":scope > a.oi-state-link[href]"), h = a?.getAttribute("href");
    if (h && !h.startsWith("#")) {
      const u = new URL(a.href);
      return u.origin === shown.origin && u.pathname === shown.pathname && [...u.searchParams].every(([k, v]) => shown.searchParams.get(k) === v);
    }
    const t = e.closest(current);
    if (!t) return false;
    for (let p = e; p !== t; p = p.parentElement) if (p.matches("a[href], button, [role=button], .btn, [tabindex]")) return false;
    return true;
  };
  return els.map((e) => {
    const own = e.matches("a.oi-state-backdrop") ? "backdrop" : (e.getAttribute("aria-label") || e.textContent || e.getAttribute("title") || "").replace(/\\s+/g, " ").trim().slice(0, 40);
    const marks = sigMarks.filter(([self, child]) => e.matches(self) && (!child || e.querySelector(":scope > " + child))).map(([, , mark]) => mark);
    return { tag: e.localName, classes: [...e.classList], marks, landmark: landOf(e, modal),
      label: own, modal: !!e.closest(modal), chrome: !!e.closest(chrome), select: e.localName === "select" && !e.disabled, same: samePage(e) };
  });
}""".replace("SHARED", SHARED)

PROBE="""([i, modal]) => {
  const e = window.__oiCA?.[i];
  if (!e || !e.isConnected) return { stale: true };
  if (!e.checkVisibility()) return { why: "hidden" };
  e.scrollIntoView({ block: "center", inline: "center" });
  const r = e.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return { why: "zero-size" };
  const fe = frameElement, box = fe?.getBoundingClientRect();
  const fs = e.matches("a.oi-state-backdrop") ? [.995, .005, .5, .25, .75] : [.5, .2, .8];
  const clip = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  const misses = [];
  for (const fy of fs) for (const fx of fs) {
    const x = clip(r.left + r.width * fx, Math.max(r.left, 1), Math.min(r.right, innerWidth) - 1), y = clip(r.top + r.height * fy, Math.max(r.top, 1), Math.min(r.bottom, innerHeight) - 1);
    const hit = document.elementFromPoint(x, y);
    if (!hit || !(hit === e || e.contains(hit))) { misses.push({ where: "frame", hit }); continue; }
    if (!fe) return { x, y };
    const tx = box.left + fe.clientLeft + x, ty = box.top + fe.clientTop + y, top = parent.document.elementFromPoint(tx, ty);
    if (top === fe) return { x: tx, y: ty };
    misses.push({ where: "top", hit: top });
  }
  SHARED
  const layer = "a.oi-state-backdrop, .back-drop, .cdk-overlay-backdrop, .active-modal, " + modal;
  const mid = document.elementFromPoint(innerWidth / 2, innerHeight / 2)?.closest(layer);
  const m0 = misses.find((m) => m.hit) || misses[0], h = m0.hit;
  return { why: "covered", where: m0.where, by: h ? { tag: h.localName, classes: [...h.classList], landmark: landOf(h, modal) } : null,
    behind: !e.closest(layer) && misses.every((m) => m.where === "frame" && (m.hit ? !!m.hit.closest(layer) : !!mid)) };
}""".replace("SHARED", SHARED)

SNAP="""() => { let n = 0, h = 0;
  for (const e of document.body.querySelectorAll("*")) {
    if (!e.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    const r = e.getBoundingClientRect(); n++;
    const k = `${Math.round(r.x + scrollX)},${Math.round(r.y + scrollY)},${Math.round(r.width)},${Math.round(r.height)},${e.getAttribute("class")},${e.getAttribute("aria-selected")},${e.getAttribute("aria-expanded")};`;
    for (let i = 0; i < k.length; i++) h = (h * 31 + k.charCodeAt(i)) % 1000000007;
  }
  return n + ":" + h + ":" + [...document.querySelectorAll("input[type=checkbox], input[type=radio]")].map((i) => +i.checked).join("") + ":" + location.href.split("#")[0];
}"""

def class_sig(tag, classes, marks=()):
    keep=sorted(c for c in classes if not c.startswith("oi-") and not re.search(r"[:\[\]/{}]", c))[:4]
    return f"{tag}{''.join('.'+c for c in keep)}{''.join('{'+m+'}' for m in sorted(marks))}"

def signature(tag, classes, landmark, marks=()):
    return f"{class_sig(tag, classes, marks)} [{landmark}]"

QUIET_MS=800
FRAME_ERR=re.compile(r"detached|context was destroyed|Cannot find context|of null")
class NoFrame(Exception): pass
class Retry(Exception): pass
def frame_err(e): return isinstance(e, Retry) or bool(FRAME_ERR.search(str(e)))
def reason(e): return (str(e).splitlines() or [type(e).__name__])[0][:120]

def settled(pg, key, timeout=20):
    last=None; since=time.time(); end=since+timeout
    while time.time()<end:
        fr=mirror_frame(pg, key, 1000)
        if fr is None or fr is not last or fr.is_detached(): last=fr; since=time.time()
        elif time.time()-since>=QUIET_MS/1000: return fr
        pg.wait_for_timeout(100)
    return None

class Attempt(NamedTuple):
    out: str
    nav: bool = False
    detail: dict | str | None = None


def worker(jobs, results, claims, lock):
    failures=[]
    def fail(where, msg): failures.append(f"{where}: {msg}")
    relay=Relay(fail); hits={"n":0}; ctxs={}; navigations={}
    def page_for(vp):
        if vp not in ctxs:
            ctx=new_context(b, relay, **VIEWPORTS[vp]); pg=ctx.new_page()
            ctx.on("page", lambda np: np is not pg and (hits.__setitem__("n", hits["n"]+1), np.close()))
            def started(request):
                if request.is_navigation_request():
                    navigations[request.frame] = (request, None)
                    if request.frame == pg.main_frame:
                        hits["n"] += 1

            def finished(request):
                response = request.response() if request.is_navigation_request() else None
                if response and navigations.get(request.frame, (None,))[0] == request:
                    navigations[request.frame] = (request, response)

            pg.on("request", started)
            pg.on("requestfinished", finished)
            pg.on("filechooser", lambda fc: hits.__setitem__("n", hits["n"]+1))
            pg.on("dialog", lambda d: (hits.__setitem__("n", hits["n"]+1), d.dismiss()))
            sign_in(pg, f"{href_of('home/index')}?creator=fa1"); ctxs[vp]=pg
        return ctxs[vp]
    def run(job):
        vp, key, built=job; relay.current=f"{vp} {key}"
        pg=page_for(vp); rows=[]; here={"fr":None,"cur":[],"stale":False,"retries":0}
        path=BUILT[key][0] if built else href_of(key)
        def load():
            pg.goto(f"{BASE}{path}?creator=fa1", wait_until="load", timeout=90000)
            if built:
                try: pg.get_by_role("heading", name=BUILT[key][1], exact=True).first.wait_for(timeout=15000)
                except Exception: pass
                pg.wait_for_timeout(500); return pg.main_frame
            if not mirror_frame(pg, key): pg.goto(f"{BASE}{path}?creator=fa1", wait_until="load", timeout=90000)
            return settled(pg, key)
        def find():
            if built:
                pg.wait_for_load_state("load"); return pg.main_frame
            return settled(pg, key, 10)
        def collect(fr):
            seen={}; out=[]
            for c in fr.evaluate(COLLECT, [modal_selector(), "main" if built else None, SIG_MARKS]):
                sig=signature(c["tag"], c["classes"], c["landmark"], c["marks"]); k=(sig, c["label"]); seen[k]=seen.get(k,0)+1
                out.append({"sig":sig,"label":c["label"],"ord":seen[k],"modal":c["modal"],"chrome":c["chrome"],"select":c["select"],"same":c["same"]})
            return out
        def fresh(reload):
            fr=(None if reload else find()) or load()
            if not fr: raise NoFrame()
            here.update(fr=fr, cur=collect(fr), stale=False)
        def probe(fr, idx):
            at=fr.evaluate(PROBE, [idx, modal_selector()])
            if at.get("stale"): raise Retry()
            return at
        def prep(fr, idx):
            at=probe(fr, idx)
            if vp=="desktop" and "x" in at:
                for _ in range(3):
                    pg.mouse.move(at["x"], at["y"]); pg.wait_for_timeout(120)
                    again=probe(fr, idx)
                    if "x" not in again or (again["x"], again["y"])==(at["x"], at["y"]): at=again; break
                    at=again
                else: raise RuntimeError("target moves under the pointer")
            return at, fr.evaluate(SNAP) if "x" in at else None
        def moved(top, n0): return hits["n"]!=n0 or pg.url.split("#")[0]!=top
        def reacted(fr, before, top, n0, furl):
            if moved(top, n0): return True
            try:
                ok=fr.evaluate("() => !!window.__oiCA")
                snap=fr.evaluate(SNAP) if ok else None
            except Exception as e:
                if not frame_err(e): raise
                if not fr.is_detached() and fr.url.split("#")[0]!=furl: return True
                again=find()
                if moved(top, n0): return True
                if not again: raise NoFrame()
                raise Retry()
            if not ok:
                if fr.url.split("#")[0]!=furl: return True
                raise Retry()
            return snap!=before
        def settle(before, top, n0, furl, modal):
            fr=here["fr"]; end=time.time()+SETTLE_MS/1000; changed=False
            navigation=lambda: (navigations.get(pg.main_frame) or navigations.get(fr)) if modal else None
            while time.time()<end and (modal or not changed):
                pg.wait_for_timeout(100)
                if not changed and not navigation(): changed=reacted(fr, before, top, n0, furl)
            landed=lambda req, res: (res is not None and res.status<400 and req.redirected_to is None
                                     and req.frame.url.split("#")[0]==res.url)
            nav=navigation(); end=time.time()+NAV_WAIT_S
            while nav and not landed(*nav) and (nav[1] is None or nav[1].status<400) and time.time()<end:
                pg.wait_for_timeout(100); nav=navigation()
            if not nav: return changed, False
            return landed(*nav), True
        def attempt(ident, claim, modal):
            mine=False
            def give_up(out, at):
                if mine:
                    with lock: claims.pop(claim, None)
                return Attempt(out, detail=at)
            for tries in (0, 1):
                try:
                    if tries: here["retries"]+=1; fresh(False)
                    elif here["stale"]: fresh(True)
                    idx=next((j for j,d in enumerate(here["cur"]) if (d["sig"],d["label"],d["ord"])==ident), None)
                    if idx is None: return give_up("gone", None)
                    try:
                        at, before=prep(here["fr"], idx)
                        if "x" not in at: return give_up("unreachable", at)
                        if not mine:
                            with lock:
                                if claim in claims: return Attempt("claimed")
                                claims[claim]=mine=1
                        top=pg.url.split("#")[0]; n0=hits["n"]; furl=here["fr"].url.split("#")[0]
                        navigations.clear()
                        if vp=="phone": pg.touchscreen.tap(at["x"], at["y"])
                        else: pg.mouse.click(at["x"], at["y"])
                        alive, nav=settle(before, top, n0, furl, modal)
                        return Attempt("alive" if alive else "dead", nav=nav)
                    finally:
                        if vp=="desktop":
                            try: pg.mouse.move(0, 0)
                            except Exception: pass
                except Exception as e:
                    if tries or not frame_err(e): raise
        try:
            try: fresh(True)
            except Exception as e:
                if not frame_err(e): raise
                here["retries"]+=1; fresh(True)
        except NoFrame: return {"rows":[{"viewport":vp,"page":key,"signature":"-","label":"-","result":"no-frame"}],"retries":here["retries"]}
        cands=here["cur"]; seen=set(); dupes={}; shared=False
        for c in cands: dupes[(c["sig"],c["label"])]=dupes.get((c["sig"],c["label"]),0)+1
        for c in cands:
            ident=(c["sig"], c["label"], c["ord"]); modal=c["modal"] and is_state(key)
            claim=(vp, "" if c["chrome"] and not modal else key, c["sig"], c["label"])
            if claim in seen: continue
            with lock:
                if claim in claims: shared=True; continue
            row={"viewport":vp,"page":key,"signature":c["sig"],"label":c["label"],"chrome":c["chrome"],"modal":modal,"dupes":dupes[(c["sig"],c["label"])]}
            if built and RISKY.search(c["label"]):
                with lock: claims[claim]=1
                rows.append({**row,"result":"skipped-risky"}); continue
            r0=here["retries"]
            try: result=attempt(ident, claim, modal)
            except NoFrame: result=Attempt("no-frame")
            except Exception as e: result=Attempt("error", detail=reason(e))
            out, detail=result.out, result.detail
            if here["retries"]>r0: row["retried"]=here["retries"]-r0
            if out=="no-frame": rows.append({**row,"result":"no-frame"}); break
            if out=="error": rows.append({**row,"result":"error","why":detail}); here["stale"]=True; continue
            if out=="claimed": shared=True; continue
            if out=="unreachable":
                why="behind" if detail.get("behind") and is_state(key) else detail["why"]
                if why!="behind": seen.add(claim)
                extra={"covered_by":f"{detail['where']} {signature(**detail['by'])}" if detail.get("by") else f"{detail['where']} offscreen"} if detail["why"]=="covered" else {}
                rows.append({**row,"result":"unreachable","why":why,**extra}); continue
            if out=="gone": rows.append({**row,"result":"gone"}); continue
            if out=="alive" or result.nav: here["stale"]=True
            if c["same"]: row["same_page"]=True
            rows.append({**row,"result":"alive" if out=="alive" or (not result.nav and (c["select"] or c["same"])) else "dead"})
        return {"rows":rows,"retries":here["retries"],"shared":shared}
    with sync_playwright() as p:
        b=p.chromium.launch()
        while (job:=jobs.get()) is not None:
            t0=time.time()
            try: out=run(job)
            except Exception as e:
                out={"rows":[{"viewport":job[0],"page":job[1],"signature":"-","label":"-","result":"error","why":reason(e)}],"retries":0}
                pg=ctxs.pop(job[0], None)
                if pg: pg.context.close()
            results.put({**out,"failures":failures[:],"done":f"{job[0]} {job[1]}","secs":round(time.time()-t0,1)}); failures.clear()
        relay.current="teardown"
        for pg in ctxs.values(): pg.context.close()
        b.close()
    results.put({"exit":True,"failures":failures})

def globs(e): return (e["pages"],) if isinstance(e["pages"], str) else tuple(e["pages"])

def matches(e, r):
    return (r["viewport"] in e["viewports"] and r["signature"]==e["sig"] and e["label"] in (None, r["label"])
            and any(fnmatchcase(r["page"], g) for g in globs(e)))

def classify(rows, inert, swept):
    used=set()
    for r in rows:
        if "chrome" not in r: continue
        hit=[(i,e) for i,e in enumerate(inert) if matches(e, r)]
        for _,e in hit:
            if "*" in globs(e) and not r["chrome"]:
                raise ValueError(f"inert entry {e['sig']!r} has pages '*' but matched page content on {r['page']}")
            if "*" not in globs(e) and r["chrome"]:
                raise ValueError(f"inert entry {e['sig']!r} matched shared chrome on {r['page']}; chrome is claimed once per viewport, so list it with pages '*'")
        if r["result"]=="unreachable":
            for i,e in hit:
                if e["kind"]=="covered" and r.get("covered_by")==e["covered_by"]: used.add(i); r.update({"kind":e["kind"],"reason":e["reason"]}); break
            continue
        hit=[(i,e) for i,e in hit if e["kind"]!="covered"]
        if r["result"]!="dead": continue
        if not hit: r["result"]="dead-broken"; continue
        i,e=hit[0]
        used.add(i); r.update({"result":"inert-by-design","kind":e["kind"],"reason":e["reason"]})
    def looked(e): return any(vp in e["viewports"] and any(fnmatchcase(pg, g) for g in globs(e)) for vp,pg in swept)
    return [e for i,e in enumerate(inert) if i not in used and looked(e)]

def exit_code(summary, failures, strict, strict_states):
    total=lambda k: sum(v[k] for v in summary["viewports"].values())
    if failures: return 1
    if strict and (any(total(k) for k in ("dead-broken","error","no-frame","gone")) or summary["unused_inert"] or summary["empty_pages"]): return 1
    if strict_states and summary["dead_broken_in_state_modals"]: return 1
    return 0

def scrub(rows, failures, inert, capture, plan):
    texts=[{"where":f"row {i} {k}","text":r[k]} for i,r in enumerate(rows) for k in ("label","signature","covered_by","why") if r.get(k)]
    texts+=[{"where":f"failure {i}","text":m} for i,m in enumerate(failures)]
    texts+=[{"where":f"inert {i} {k}","text":e[k]} for i,e in enumerate(inert) for k in ("sig","label","reason","covered_by") if e.get(k)]
    hits=json.loads(subprocess.run(["node",os.path.join(HERE,"kinds.mjs"),"--capture",capture,"--plan",plan],input=json.dumps(texts),capture_output=True,text=True,check=True).stdout)
    masked=0
    for h in hits:
        what, i, *k=h["where"].split(" ")
        if what=="row": rows[int(i)][k[0]]="[redacted]"; masked+=1
        elif what=="failure": failures[int(i)]="[redacted]"; masked+=1
        else:
            inert[int(i)][k[0]]="[redacted]"
            failures.append(f"inert entry {i} {k[0]} holds an identity value ({', '.join(h['kinds'])})")
    return masked

RESULTS=("alive","dead-broken","inert-by-design","skipped-risky","unreachable","gone","error","no-frame")
EXERCISED=("alive","dead-broken","inert-by-design","skipped-risky")

def empty_pages(rows, swept, shared=()):
    hit={(r["viewport"], r["page"]) for r in rows if r["result"] in EXERCISED}|{w for w in shared if w[1] in BUILT}
    return sorted(w for w in swept if w not in hit)

def groups(rows, result, extra=()):
    g={}
    for r in rows:
        if r["result"]==result: g.setdefault((r["viewport"], r["signature"], r["label"])+tuple(r[k] for k in extra), []).append(r["page"])
    return sorted(g.items())

def strict_state_failures(rows, viewports):
    failures = []
    clicked = set()
    for row in rows:
        if not is_state(row["page"]):
            continue
        result = row["result"]
        if row.get("modal") and result in ("alive", "dead-broken", "inert-by-design"):
            clicked.add(row["viewport"])
        if result in ("error", "no-frame") or (row.get("modal") and result in ("dead-broken", "gone", "unreachable") and row.get("kind")!="covered"):
            failures.append(f'{row["viewport"]} {row["page"]} {row["signature"]} {row["label"]}: {result}')
    failures.extend(f"{vp}: no State modal controls clicked" for vp in viewports if vp not in clicked)
    return failures


def main():
    args=sys.argv[1:]
    def opt(name, default=None):
        if name in args and args.index(name)+1 < len(args): return args[args.index(name)+1]
        if default is None: sys.exit("usage: clickall.py --capture <capture dir> [--plan <mirror_plan.json>] [--jobs 4] [--viewports desktop,phone] [--pages <glob>] [--strict] [--strict-states]")
        return default
    capture=opt("--capture"); plan=opt("--plan", os.path.join(REPO,"fansly/capture/mirror_plan.json"))
    n=int(opt("--jobs","4")); vps=opt("--viewports","desktop,phone").split(","); only=opt("--pages","*")
    strict="--strict" in args; strict_states="--strict-states" in args
    os.makedirs(OUT, exist_ok=True)
    pages=mirror_pages()
    if not pages: sys.exit("FAIL: the pages table lists no routable Fansly mirror page")
    work=[(vp,k,False) for vp in vps for k in pages if fnmatchcase(k, only)]+[(vp,k,True) for vp in vps for k in BUILT if fnmatchcase(k, only)]
    if not work: sys.exit(f"FAIL: --pages {only} matches no page")
    sp=mp.get_context("spawn"); man=sp.Manager(); claims=man.dict(); lock=man.Lock(); jobs=sp.Queue(); results=sp.Queue()
    for w in work: jobs.put(w)
    for _ in range(n): jobs.put(None)
    procs=[sp.Process(target=worker, args=(jobs, results, claims, lock)) for _ in range(n)]
    for pr in procs: pr.start()
    rows=[]; failures=[]; done=0; exited=0; retries=0; shared=set(); t0=time.time()
    while exited<n:
        try: r=results.get(timeout=10)
        except Exception:
            if not any(pr.is_alive() for pr in procs): failures.append("every worker exited without finishing"); break
            continue
        failures+=r["failures"]
        if r.get("exit"): exited+=1; continue
        rows+=r["rows"]; retries+=r["retries"]; done+=1
        if r.get("shared"): shared.add(tuple(r["done"].split(" ", 1)))
        print(f"[{done}/{len(work)} {round(time.time()-t0)}s] {r['done']}: {sum(x['result']=='alive' for x in r['rows'])} alive, {sum(x['result']=='dead' for x in r['rows'])} no reaction, {r['retries']} retries ({r['secs']}s)", flush=True)
    for pr in procs: pr.join()
    masked=scrub(rows, failures, INERT, capture, plan)
    swept={(vp,k) for vp,k,_ in work}
    unused=classify(rows, INERT, swept)
    empty=empty_pages(rows, swept, shared)
    modal=[r for r in rows if r["result"]=="dead-broken" and r.get("modal")]
    if strict_states: failures.extend(strict_state_failures(rows, vps))
    summary={"viewports":{vp:{k:sum(r["result"]==k and r["viewport"]==vp for r in rows) for k in RESULTS} for vp in vps},
             "empty_pages":empty,
             "unused_inert":[{"pages":e["pages"],"sig":e["sig"],"label":e["label"],"kind":e["kind"]} for e in unused],
             "dead_broken_in_state_modals":len(modal)}
    with open(os.path.join(OUT,"report.json"),"w") as f: json.dump({"rows":rows,"failures":failures,"summary":summary}, f, indent=1)
    cell=lambda t: str(t).replace("|","/")
    with open(os.path.join(OUT,"report.md"),"w") as f:
        f.write("## Dead-broken\n\n| viewport | signature | label | pages | count |\n|---|---|---|---|---|\n")
        for (vp, sig, label), pgs in groups(rows, "dead-broken"):
            f.write(f"| {vp} | `{sig}` | {cell(label)} | {', '.join(sorted(set(pgs)))} | {len(pgs)} |\n")
        f.write("\n## Inert by design\n\n| viewport | signature | label | kind | reason | pages | count |\n|---|---|---|---|---|---|---|\n")
        for (vp, sig, label, kind, reason), pgs in groups(rows, "inert-by-design", ("kind","reason")):
            f.write(f"| {vp} | `{sig}` | {cell(label)} | {kind} | {cell(reason)} | {', '.join(sorted(set(pgs)))} | {len(pgs)} |\n")
        f.write("\n## All rows\n\n| viewport | page | signature | label | result |\n|---|---|---|---|---|\n")
        for r in sorted(rows, key=lambda r: (r["viewport"], r["page"], r["result"])):
            f.write(f"| {r['viewport']} | {r['page']} | `{r['signature']}` | {cell(r['label'])} | {r['result']}{' (behind)' if r.get('why')=='behind' else ''}{' (modal)' if r.get('modal') else ''} |\n")
    print(f"masked: {masked}; report {os.path.relpath(OUT, REPO)}/report.md")
    line=lambda v: f"clickables: {sum(v[k] for k in ('alive','dead-broken','inert-by-design','skipped-risky'))}, alive: {v['alive']}, dead-broken: {v['dead-broken']}, inert-by-design: {v['inert-by-design']}, skipped: {v['skipped-risky']}"
    total={k:sum(v[k] for v in summary["viewports"].values()) for k in RESULTS}
    for vp in vps: print(f"  {vp}: {line(summary['viewports'][vp])}")
    print(line(total))
    print(f"not counted: unreachable {total['unreachable']}, gone {total['gone']}, error {total['error']}, no-frame {total['no-frame']}")
    print(f"retries: {retries}; behind a State's overlay: {sum(r.get('why')=='behind' for r in rows)}")
    print(f"unused inert entries: {len(unused)}")
    for e in summary["unused_inert"]: print(f"unused inert entry: {e['pages']} {e['sig']} {e['label']} {e['kind']}")
    print(f"dead-broken in State modals: {len(modal)}")
    for r in modal: print(f"dead-broken in a State's modal: {r['viewport']} {r['page']} {r['signature']} {r['label']}")
    if strict:
        for vp, key in empty: print(f"FAIL: {vp} {key}: no controls collected")
    for m in failures: print("FAIL:", m)
    sys.exit(exit_code(summary, failures, strict, strict_states))

if __name__=="__main__": main()
