import { SCRIPT_SUGGEST_IN_BUILD, type AiRouteKey } from "@/lib/fanvueAiRoutes";
import type { LacksCode, ReadFailure, ReadName } from "@/lib/fanvueReads";
import { capabilityPresentation, capHold, type CapKind } from "@/lib/capabilityPresentation";
import { CAPABILITIES, type Capability } from "@/lib/platformTable";

export const AREA_LACKS = [
  "drops", "my_ai", "rewards", "affiliate", "pixel_tracking", "account_security", "notification_settings",
  "privacy_settings", "comment_controls", "payout_settings", "agency_connect", "profile_settings", "growth_campaigns",
] as const;
export const FEATURE_LACKS = ["message_react", "payout_history"] as const;
export const CAPTURE_LACKS = [
  "dynamic_lists", "chat_row_price", "send_eligibility", "message_price", "verified_badge", "profile_location",
  "profile_website", "online_visibility", "tips_toggle", "can_earn", "notifications_payout", "chat_filter",
  "hide_vault_media",
] as const;
export type FanvueCap =
  | Capability | (typeof AREA_LACKS)[number] | (typeof FEATURE_LACKS)[number] | (typeof CAPTURE_LACKS)[number];

export type Presentation = { mode: "show" } | { mode: "grey" | "hide"; reason: string; kind?: CapKind };

const SHARED: readonly string[] = CAPABILITIES;
const isShared = (cap: FanvueCap): cap is Capability => SHARED.includes(cap);

export function fanvuePresentation(cap: FanvueCap): Presentation {
  return isShared(cap) ? capabilityPresentation("fanvue", cap) : { mode: "grey", reason: `platform_lacks:${cap}` };
}

type Backs =
  | readonly ReadName[] | "none" | "write" | { unrouted: string; why?: string } | { ai: readonly AiRouteKey[] } | { relay: readonly string[] };
export type ControlPlugin = "scripts";
type RowSpec = { label: string; backs: Backs; cap?: FanvueCap; hide?: string; why?: string; plugin?: ControlPlugin };

const PLUGIN_IN_BUILD: Record<ControlPlugin, boolean> = { scripts: SCRIPT_SUGGEST_IN_BUILD };

const read = (label: string, ...backs: ReadName[]): RowSpec => ({ label, backs });
const hub = (label: string): RowSpec => ({ label, backs: "none" });
const write = (label: string): RowSpec => ({ label, backs: "write" });
const unrouted = (label: string, route: string, why?: string): RowSpec => ({ label, backs: { unrouted: route, why } });
const ai = (label: string, ...routes: AiRouteKey[]): RowSpec => ({ label, backs: { ai: routes } });
const live = (label: string, ...routes: string[]): RowSpec => ({ label, backs: { relay: routes } });
const lacks = (label: string, cap: FanvueCap, why?: string): RowSpec => ({ label, cap, backs: "none", ...(why ? { why } : {}) });
const hidden = (label: string, why: string): RowSpec => ({ label, backs: "none", hide: why });

const FAN_SIDE = "fan-side page; the Manager is creator-only";
const AGENCY = "agency-admin page; the Manager is scoped to one creator";
const DOUBLE_SEND = "Fanvue's own automated messages may send alongside our welcome automation";
const SITE = "a preference of the platform's own website, not of the creator account";
const MY_AI = "Fanvue's own My AI chatbot has no API and may still reply to fans alongside our AI";

const MESSAGES = ["chats", "messages", "chatMedia"] as const satisfies readonly ReadName[];
const QUEUE = ["schedules", "massMessages"] as const satisfies readonly ReadName[];
const EARNINGS = ["revenue", "payoutStats"] as const satisfies readonly ReadName[];

const ROUTES = {
  "/home": read("Home", "me", "payoutStats", "notifications", "notificationCount"),
  "/feed": hidden("Feed", FAN_SIDE),
  "/{username}": read("Profile", "me"),
  "/myprofile/edit": hub("Edit profile"),
  "/myprofile/edit/profile-info": read("Profile info", "me"),
  "/myprofile/edit/social-media": lacks("Social links", "profile_settings"),
  "/myprofile/edit/intro-video": lacks("Intro video", "profile_settings"),
  "/myprofile/edit/gender": lacks("Gender", "profile_settings"),
  "/myprofile/creator-onboarding": hidden("Onboarding", "one-time onboarding wizard with no disabled state"),
  "/create": write("New post"),
  "/create/story": write("New story"),
  "/post/{postUuid}": unrouted("Post", "posts"),
  "/post/{postUuid}/edit": write("Edit post"),
  "/post/{postUuid}/tips": unrouted("Post tips", "post tips"),
  "/story/{storyUuid}": unrouted("Story", "stories"),
  "/vault": read("Vault", "vaultLists", "vaultMedia"),
  "/queue": read("Queue", ...QUEUE),
  "/queue/{isoDay}": read("Queue day", ...QUEUE),
  "/drops": lacks("Drops", "drops"),
  "/drops/new": lacks("New drop", "drops"),
  "/drops/contents": lacks("Drop contents", "drops"),
  "/media-links": unrouted("Media links", "media links"),
  "/media/{mediaUuid}/collaborators": lacks("Media collaborators", "tagged_users"),
  "/messages": read("Messages", ...MESSAGES),
  "/messages?chat={chatUuid}": read("Chat", ...MESSAGES),
  "/messages/new": write("New mass message"),
  "/mass-messages": read("Mass messages", "massMessages"),
  "/settings/creator/automated-messages": unrouted("Automated messages", "automated messages", DOUBLE_SEND),
  "/settings/creator/automated-messages/{automatedMessage}": unrouted("Automated message", "automated messages", DOUBLE_SEND),
  "/lists": read("Lists", "lists"),
  "/lists/{smartList}": read("Smart list", "lists", "listUsers"),
  "/lists/custom/{uuid}": read("Custom list", "lists", "listUsers"),
  "/lists/smart/{uuid}": lacks("Dynamic list", "dynamic_lists"),
  "/lists/smart/new": { ...write("New dynamic list"), cap: "dynamic_lists" },
  "/lists/smart/new/preview": { ...write("Dynamic list preview"), cap: "dynamic_lists" },
  "/following": hidden("Following", FAN_SIDE),
  "/subscriptions": hidden("Subscriptions", FAN_SIDE),
  "/insights": read("Insights", "revenue", "earningsChart", "subscribersChart", "fanRetention", "spending"),
  "/insights?tab=aiChatbot": lacks("AI chatbot insights", "my_ai"),
  "/insights/top-spenders": read("Top spenders", "topSpenders"),
  "/insights/ai-chatbot-fans": lacks("AI chatbot fans", "my_ai"),
  "/account-health": unrouted("Account health", "account health"),
  "/notifications/{type}": read("Notifications", "notifications", "notificationCount"),
  "/tracking-links": read("Tracking links", "trackingLinks"),
  "/growth/links": lacks("Growth links", "growth_campaigns"),
  "/growth/campaigns": lacks("Campaigns", "growth_campaigns"),
  "/growth/campaigns/{id}": lacks("Campaign", "growth_campaigns"),
  "/promotions": unrouted("Promotions", "promotions"),
  "/creator-promotions": unrouted("Price and promotions", "promotions"),
  "/checkout/links": unrouted("Checkout links", "checkout links"),
  "/checkout/links/new": write("New checkout link"),
  "/affiliate-links": lacks("Affiliate links", "affiliate"),
  "/affiliate-links/browse": lacks("Affiliate offers", "affiliate"),
  "/agency-tracking": hidden("Pixel tracking", AGENCY),
  "/agency-tracking/links": hidden("Pixel links", AGENCY),
  "/agency-tracking/events": hidden("Pixel events", AGENCY),
  "/my-ai": lacks("My AI", "my_ai", MY_AI),
  "/my-ai/personality": lacks("My AI personality", "my_ai", MY_AI),
  "/my-ai/chat": lacks("My AI chat", "my_ai", MY_AI),
  "/my-ai/call": lacks("My AI call", "my_ai", MY_AI),
  "/my-ai/voice": lacks("My AI voice", "my_ai", MY_AI),
  "/my-ai/voice/design": lacks("My AI voice design", "my_ai", MY_AI),
  "/my-ai/voice/clone": lacks("My AI voice clone", "my_ai", MY_AI),
  "/my-ai/chat/manage-fans": lacks("My AI fans", "my_ai", MY_AI),
  "/my-ai/chat/upsell-content": lacks("My AI upsells", "my_ai", MY_AI),
  "/my-ai/chat/bundles": lacks("My AI bundles", "my_ai", MY_AI),
  "/my-ai/chat/reply-delay": lacks("My AI reply delay", "my_ai", MY_AI),
  "/my-ai/chat/active-hours": lacks("My AI hours", "my_ai", MY_AI),
  "/my-ai/chat/follow-ups": lacks("My AI follow-ups", "my_ai", MY_AI),
  "/my-ai/chat/extra-instructions": lacks("My AI instructions", "my_ai", MY_AI),
  "/my-ai/chat/sell-exclusions": lacks("My AI exclusions", "my_ai", MY_AI),
  "/my-ai/chat/writing-style": lacks("My AI style", "my_ai", MY_AI),
  "/my-ai/scripts": lacks("My AI scripts", "my_ai", MY_AI),
  "/apps": hidden("Apps", "app store; consents happen on the platform"),
  "/apps/installed": hidden("Installed apps", "app store; consents happen on the platform"),
  "/apps/{appUuid}": hidden("App", "app store; consents happen on the platform"),
  "/connect-manager": lacks("Agency connections", "agency_connect"),
  "/fanvue-rewards": lacks("Rewards", "rewards"),
  "/fanvue-rewards/how-it-works": hidden("Rewards explainer", "explainer whose content would be the platform's own copy"),
  "/wallet": hidden("Wallet", FAN_SIDE),
  "/dev": hidden("Developer portal", "developer portal, not a creator page"),
  "/settings": hub("Settings"),
  "/settings/account": read("Account", "me"),
  "/settings/account/info": read("Account info", "me"),
  "/settings/account/change-my-password": lacks("Password", "account_security"),
  "/settings/account/delete-my-account": lacks("Delete account", "account_security"),
  "/settings/account/enable-two-factor-authentication": lacks("Two-factor", "account_security"),
  "/settings/account/linked-accounts": lacks("Linked accounts", "account_security"),
  "/settings/account/third-party-apps": lacks("App consents", "account_security"),
  "/settings/notifications": hub("Notification settings"),
  "/settings/notifications/email": lacks("Email notifications", "notification_settings"),
  "/settings/notifications/email-preferences": lacks("Email preferences", "notification_settings"),
  "/settings/notifications/marketing": lacks("Marketing notifications", "notification_settings"),
  "/settings/notifications/push": lacks("Push notifications", "notification_settings"),
  "/settings/notifications/site": lacks("On-site notifications", "notification_settings"),
  "/settings/privacy-and-safety": hub("Privacy"),
  "/settings/privacy-and-safety/block-by-country": lacks("Country blocking", "privacy_settings"),
  "/settings/privacy-and-safety/blocked-users": unrouted("Blocked fans", "blocks"),
  "/settings/privacy-and-safety/cookies": hidden("Cookies", SITE),
  "/settings/creator": hub("Creator settings"),
  "/settings/creator/creator-profile": lacks("Creator profile", "profile_settings"),
  "/settings/creator/subscription-and-promotions": unrouted("Subscription price", "subscription price"),
  "/settings/creator/experience-actions": unrouted("Experience pricing", "experiences"),
  "/settings/creator/comment-controls": lacks("Comment controls", "comment_controls"),
  "/settings/creator/tracking-links": read("Tracking links setting", "trackingLinks"),
  "/settings/payments": hidden("Payments", FAN_SIDE),
  "/settings/payments/history": hidden("Payment history", FAN_SIDE),
  "/settings/payments/subscriptions": hidden("Subscription billing", FAN_SIDE),
  "/settings/payments/wallet": hidden("Payment wallet", FAN_SIDE),
  "/settings/payouts": hub("Payouts"),
  "/settings/payouts/earnings-and-payouts": read("Earnings and payouts", ...EARNINGS, "earningsChart"),
  "/settings/payouts/earnings-and-payouts/list": read("Earnings list", "revenue"),
  "/settings/payouts/history": lacks("Payout history", "payout_history"),
  "/settings/payouts/methods": lacks("Payout methods", "payout_settings"),
  "/settings/payouts/reports": lacks("Payout reports", "payout_settings"),
  "/settings/payouts/request": lacks("Request payout", "payout_settings"),
  "/settings/payouts/security": lacks("Payout security", "payout_settings"),
  "/settings/payouts/vat": lacks("Tax", "payout_settings"),
  "/settings/refer-a-friend": unrouted("Referrals", "referral earnings"),
  "/settings/connect-management": lacks("Agency connections", "agency_connect"),
  "/settings/manager": hidden("Agency team", AGENCY),
  "/settings/manager/roles/new": hidden("New role", AGENCY),
  "/settings/manager/roles/{roleUuid}": hidden("Role", AGENCY),
  "/settings/dashboard": hidden("Agency dashboard", AGENCY),
  "/settings/leaderboard": hidden("Chatter leaderboard", AGENCY),
  "/settings/language": hidden("Language", SITE),
  "/settings/help-and-support": hidden("Help links", SITE),
} as const satisfies Record<string, RowSpec>;

export type InScopeRoute = keyof typeof ROUTES;

export type ControlRow = RowSpec & { id: string; page: InScopeRoute | "nav" | "shell" };

const feature = <P extends InScopeRoute, C extends string>(page: P, control: C, spec: RowSpec) =>
  ({ id: `${page}#${control}` as const, page, ...spec });
const shell = <C extends string>(control: C, label: string) =>
  ({ id: `shell#${control}` as const, page: "shell" as const, ...hub(label) });
const ours = <R extends string>(route: R, label: string) =>
  ({ id: `nav#${route}` as const, page: "nav" as const, ours: true as const, ...hub(label) });

const FEATURES = [
  shell("creator", "Creator picker"),
  shell("retry", "Retry"),
  shell("manage-creators", "Manage creators"),
  feature("/home", "period", read("Earnings period", "payoutStats")),
  feature("/home", "unread", read("Unread notifications count", "notificationCount")),
  feature("/{username}", "verified", lacks("Verified badge", "verified_badge")),
  feature("/{username}", "posts", unrouted("Posts tab", "posts")),
  feature("/{username}", "media", unrouted("Media tab", "posts")),
  feature("/{username}", "drops", lacks("Drops card", "drops")),
  feature("/myprofile/edit/profile-info", "location", lacks("Location", "profile_location")),
  feature("/myprofile/edit/profile-info", "website", lacks("Website", "profile_website")),
  feature("/myprofile/edit/profile-info", "save", write("Save profile info")),
  feature("/settings/account/info", "online-status", lacks("Online status visibility", "online_visibility")),
  feature("/settings/account/info", "tips", lacks("Tips on or off", "tips_toggle")),
  feature("/settings/account/info", "earning", lacks("Earning enabled", "can_earn")),
  feature("/settings/account/info", "save", write("Save account info")),
  feature("/messages", "inbox", read("Inbox list", "chats")),
  feature("/messages", "filter-unread", read("Unread filter", "chats")),
  feature("/messages", "filter-list", read("List filter", "chats", "folders")),
  feature("/messages", "filter-online", lacks("Online filter", "chat_filter")),
  feature("/messages", "search", read("Fan search", "chats")),
  feature("/messages", "filter-tips", { ...read("Tips filter", "chats"), cap: "filter_tips" }),
  feature("/messages", "filter-priority", lacks("Priority filter", "filter_priority")),
  feature("/messages", "mark-all-read", live("Mark all read", "POST /chats/mark-as-read")),
  feature("/messages", "row-price", lacks("Last message price and tip mark", "chat_row_price")),
  feature("/messages", "cannot-send", lacks("Can't-message notice", "send_eligibility")),
  feature("/messages?chat={chatUuid}", "thread", read("Thread", "messages", "chatMedia")),
  feature("/messages?chat={chatUuid}", "mark-read", live("Mark read", "POST /chats/{fanId}/mark-as-read")),
  feature("/messages?chat={chatUuid}", "mark-unread", live("Mark unread", "DELETE /chats/{fanId}/mark-as-read")),
  feature("/messages?chat={chatUuid}", "send", live("Send", "POST /chats/{fanId}/messages")),
  feature("/messages?chat={chatUuid}", "composer", live("Message box", "POST /chats/{fanId}/messages")),
  feature("/messages?chat={chatUuid}", "ppv-price", write("PPV price")),
  feature("/messages?chat={chatUuid}", "message-price", lacks("Message price and tip mark", "message_price")),
  feature("/messages?chat={chatUuid}", "locked-text", { ...write("Locked text"), cap: "locked_text" }),
  feature("/messages?chat={chatUuid}", "tag-users", { ...write("Tag creators"), cap: "tagged_users" }),
  feature("/messages?chat={chatUuid}", "gif-search", { ...write("GIF search"), cap: "gif_search" }),
  feature("/messages?chat={chatUuid}", "react", { ...write("React"), cap: "message_react" }),
  feature("/messages?chat={chatUuid}", "like", { ...write("Like"), cap: "message_react" }),
  feature("/messages?chat={chatUuid}", "pin", { ...write("Pin message"), cap: "pin_message" }),
  feature("/messages?chat={chatUuid}", "block", { ...write("Block"), cap: "block" }),
  feature("/messages?chat={chatUuid}", "restrict", { ...write("Restrict"), cap: "restrict" }),
  feature("/messages?chat={chatUuid}", "notes", write("Fan notes")),
  feature("/messages?chat={chatUuid}", "nickname", write("Nickname")),
  feature("/messages?chat={chatUuid}", "follow", { ...write("Follow"), cap: "follow" }),
  feature("/messages?chat={chatUuid}", "unfollow", { ...write("Unfollow"), cap: "follow" }),
  feature("/messages?chat={chatUuid}", "translate", read("Translate message", "messages")),
  feature("/messages?chat={chatUuid}", "copilot", ai("AI Copilot", "copilot")),
  feature("/messages?chat={chatUuid}", "script-suggest", {
    ...ai("Script step suggestion", "scriptSuggest"), plugin: "scripts",
  }),
  feature("/messages?chat={chatUuid}", "ai-profile", ai("Fan AI profile", "fanRecord")),
  feature("/messages?chat={chatUuid}", "fan-insights", ai("Fan insights", "fanInsights")),
  feature("/messages?chat={chatUuid}", "fan-ai-toggle", ai("Fan AI panel toggle (phone)", "fanRecord", "fanInsights")),
  feature("/mass-messages", "send", write("Mass send")),
  feature("/mass-messages", "history", read("Mass history", "massMessages")),
  feature("/mass-messages", "filter", read("Sent or scheduled filter", "massMessages")),
  feature("/mass-messages", "range", read("Mass messages date range", "massMessages")),
  feature("/mass-messages", "sort", read("Mass messages sort", "massMessages")),
  feature("/mass-messages", "unsend", live("Unsend mass message", "DELETE /messages/queue/{id}")),
  feature("/queue", "month", read("Previous and next month", ...QUEUE)),
  feature("/queue", "filter", read("Posts or messages filter", ...QUEUE)),
  feature("/queue", "calendar", read("Queue calendar days", ...QUEUE)),
  feature("/queue/{isoDay}", "edit", write("Edit scheduled item")),
  feature("/queue/{isoDay}", "delete", write("Delete scheduled item")),
  feature("/lists", "list", read("Lists list", "lists")),
  feature("/lists", "open", read("Open list", "lists")),
  feature("/lists", "filter", read("List type filter", "lists")),
  feature("/lists", "search", read("List name search", "lists")),
  feature("/lists", "sort", read("Lists sort", "lists")),
  feature("/lists", "create", live("Create list", "POST /lists")),
  feature("/lists", "new-smart", { ...write("New smart list"), cap: "dynamic_lists" }),
  feature("/lists", "rename", live("Rename list", "PATCH /lists/{id}")),
  feature("/lists", "delete", live("Delete list", "DELETE /lists/{id}")),
  feature("/lists/{smartList}", "members", read("Smart list members", "lists", "listUsers")),
  feature("/lists/custom/{uuid}", "members", read("Custom list members", "lists", "listUsers")),
  feature("/lists/custom/{uuid}", "members-add", live("Add members", "POST /lists/users")),
  feature("/lists/custom/{uuid}", "remove", live("Remove from list", "DELETE /lists/{id}/users/{fanId}")),
  feature("/notifications/{type}", "list", read("Notification feed", "notifications")),
  feature("/notifications/{type}", "mark-read", { ...write("Mark notifications read"), cap: "notifications_read" }),
  feature("/notifications/{type}", "tabs", read("Notification type tabs", "notifications")),
  feature("/notifications/{type}", "payouts", lacks("Payout notifications", "notifications_payout")),
  feature("/notifications/{type}", "unread", read("Unread notification counts", "notificationCount")),
  feature("/vault", "grid", read("Vault grid", "vaultMedia")),
  feature("/vault", "folders", read("Vault folders", "vaultLists")),
  feature("/vault", "upload", live("Upload", "POST /upload")),
  feature("/vault", "delete", write("Delete media")),
  feature("/vault", "folder-create", live("New folder", "POST /admin/vault-ai/of-folders")),
  feature("/vault", "folder-rename", live("Rename folder", "POST /admin/vault-ai/of-folders/{id}/rename")),
  feature("/vault", "folder-delete", live("Delete folder", "DELETE /admin/vault-ai/of-folders/{id}")),
  feature("/vault", "select", read("Select media", "vaultMedia")),
  feature("/vault", "media-add", live("Add to folder", "POST /admin/vault-ai/of-folders/{id}/add")),
  feature("/vault", "media-remove", live("Remove from folder", "POST /admin/vault-ai/of-folders/{id}/remove")),
  feature("/vault", "ai-reading", ai("AI reading on tiles", "vaultItems")),
  feature("/vault", "ai-details", ai("AI details and tag edit", "vaultItems", "vaultItemEdit")),
  feature("/vault", "hide", lacks("Remove from vault", "hide_vault_media")),
  feature("/vault", "ai-folders", ai("AI folders", "vaultFolderPlan")),
  feature("/vault", "ai-folders-apply", write("Create AI folders as Platform folders")),
  feature("/settings/account", "name", write("Edit display name")),
  feature("/settings/account", "handle", write("Edit handle")),
  feature("/settings/account", "avatar", write("Change avatar")),
  feature("/insights", "tiles", read("Earnings tiles", "revenue")),
  feature("/insights", "charts", read("Charts", "earningsChart", "subscribersChart")),
  feature("/insights", "tabs", read("Insights tabs", "revenue", "earningsChart", "subscribersChart", "topSpenders", "fanRetention", "spending")),
  feature("/insights", "range", read("Insights date range", "revenue", "earningsChart", "subscribersChart", "topSpenders", "spending")),
  feature("/insights", "top-spenders", read("Top spenders tab table", "topSpenders")),
  feature("/insights", "retention", read("Fan retention", "fanRetention")),
  feature("/insights", "refunds", read("Refunds and chargebacks", "spending")),
  feature("/insights/top-spenders", "table", read("Top spenders table", "topSpenders")),
  feature("/insights/top-spenders", "period", read("Top spenders period", "topSpenders")),
  feature("/insights/top-spenders", "sort", read("Top spenders sort", "topSpenders")),
  feature("/tracking-links", "list", read("Tracking links list", "trackingLinks")),
  feature("/tracking-links", "sort", read("Tracking links sort", "trackingLinks")),
  feature("/tracking-links", "range", read("Tracking links date range", "trackingLinks")),
  feature("/tracking-links", "details", read("Tracking link details", "trackingLinks")),
  feature("/tracking-links", "create", write("Create tracking link")),
  feature("/tracking-links", "edit", write("Edit tracking link")),
  feature("/settings/payouts/earnings-and-payouts", "payout-history", lacks("Payout history", "payout_history")),
  feature("/settings/payouts/earnings-and-payouts", "payout-drawer", lacks("Payout details", "payout_history")),
  feature("/settings/payouts/earnings-and-payouts", "source", read("Earnings source filter", "earningsChart", "payoutStats")),
  feature("/settings/payouts/earnings-and-payouts", "range", read("Earnings date range", ...EARNINGS, "earningsChart")),
  feature("/settings/payouts/earnings-and-payouts", "tiles", read("Earnings by kind", "revenue")),
  feature("/settings/payouts/earnings-and-payouts", "chart", read("Earnings chart", "earningsChart")),
  feature("/settings/payouts/earnings-and-payouts", "statement", read("Earnings totals by month", "payoutStats")),
  feature("/settings/payouts/earnings-and-payouts/list", "timeframe", read("Earnings timeframe", "revenue")),
  feature("/settings/payouts/earnings-and-payouts/list", "type", read("Earnings type", "revenue")),
  feature("/settings/payouts/earnings-and-payouts/list", "rows", read("Earnings rows", "revenue")),
  feature("/home", "full-ai-mode", ai("Full AI mode", "fullAiMode")),
  ours("/automations", "My Automations"),
  ours("/full-ai-chatter", "Full AI Chat"),
  ours("/growth/auto-mass", "Auto Mass"),
  ours("/growth/auto-post", "Auto Post"),
  ours("/growth/auto-story", "Auto Story"),
  ours("/growth/auto-funnel", "Auto Funnel"),
  ours("/growth/gen-info", "Gen-Info"),
] as const satisfies readonly ControlRow[];

export type ControlId = `nav#${InScopeRoute}` | (typeof FEATURES)[number]["id"];

const NAV_ROWS = (Object.keys(ROUTES) as InScopeRoute[]).map((route) =>
  ({ id: `nav#${route}` as const, page: "nav" as const, ...ROUTES[route] }));

export const FANVUE_CONTROLS: readonly (ControlRow & { id: ControlId })[] = [...NAV_ROWS, ...FEATURES];

export type ControlStatus =
  | { status: "wired" }
  | { status: "greyed"; kind: "lacks"; reason: string; text?: string; why?: string }
  | { status: "greyed"; kind: "not_wired"; reason: string; park: "writes" | "relay"; why?: string }
  | { status: "hidden"; reason: string };

export function controlStatus(
  row: ControlRow,
  present: (cap: FanvueCap) => Presentation = fanvuePresentation,
  inBuild: (p: ControlPlugin) => boolean = (p) => PLUGIN_IN_BUILD[p],
): ControlStatus {
  if (row.hide !== undefined) return { status: "hidden", reason: row.hide };
  if (row.plugin && !inBuild(row.plugin)) return { status: "hidden", reason: "not in this build" };
  if (row.cap) {
    const p = present(row.cap);
    if (p.mode === "hide") return { status: "hidden", reason: p.reason };
    if (p.mode === "grey") {
      const shared = isShared(row.cap) && p.kind
        ? { reason: capHold({ mode: p.mode, kind: p.kind, reason: p.reason }, row.cap)!.code, text: p.reason }
        : { reason: p.reason };
      return { status: "greyed", kind: "lacks", ...shared, ...(row.why ? { why: row.why } : {}) };
    }
  }
  if (row.backs === "write") return { status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" };
  if (typeof row.backs === "object" && "unrouted" in row.backs) {
    const { unrouted, why } = row.backs;
    return { status: "greyed", kind: "not_wired", reason: `no Relay route yet: ${unrouted}`, park: "relay", ...(why ? { why } : {}) };
  }
  return { status: "wired" };
}

const BY_ID = new Map<string, ControlRow>(FANVUE_CONTROLS.map((r) => [r.id, r]));

export const statusReason = (st: Exclude<ControlStatus, { status: "wired" }>): string =>
  st.status === "greyed" && st.why ? `${st.reason}; ${st.why}` : st.reason;

export const controlReason = (st: ControlStatus): string | null =>
  st.status !== "greyed" ? null : st.kind === "not_wired" ? `not wired: ${statusReason(st)}` : statusReason(st);

const LACKS_LABEL = "Fanvue's official API doesn't offer this";
const PARK_LABEL = { writes: "Read-only for now", relay: "Not built yet" } as const;
export const refusalText = (_code: LacksCode): string => LACKS_LABEL;

export function refusalGrey(f: ReadFailure | undefined): { reason: string; text: string } | null {
  if (f?.kind === "lacks") return { reason: f.reason, text: LACKS_LABEL };
  if (f?.kind === "not_wired") return { reason: `not wired: ${f.reason}`, text: PARK_LABEL.relay };
  return null;
}

export function controlText(st: ControlStatus): string | null {
  if (st.status !== "greyed") return null;
  const label = st.kind === "not_wired" ? PARK_LABEL[st.park] : st.text ?? (st.reason.startsWith("platform_lacks:") ? LACKS_LABEL : st.reason);
  return st.why ? `${label} · ${st.why}` : label;
}

export function greyOf(st: ControlStatus): { reason: string; text: string } | null {
  const reason = controlReason(st);
  const text = controlText(st);
  return reason === null || text === null ? null : { reason, text };
}

export function fanvueControl(id: ControlId): ControlStatus {
  const row = BY_ID.get(id);
  if (!row) throw new Error(`no Fanvue Manager control row: ${id}`);
  return controlStatus(row);
}
