import {
  accountPlatform, can, canAccount, platformRow, scopeCan, type AccountPlatform, type Capability,
} from "@/lib/platformTable";
import type { AccountMeta } from "@/lib/relay";

export type CapMode = "grey" | "hide";
export type CapKind = "lacks" | "unproven" | "unknown";
export type Presentation = { mode: "show" } | { mode: CapMode; kind: CapKind; reason: string };

export const CAP_MODE = {
  pin_message: "grey", restrict: "grey", block: "grey", chat_search: "grey", mass_message: "grey", scheduled_mass: "grey",
  discount: "grey", renewal_state: "grey",
  native_welcome: "grey", locked_text: "grey", tagged_users: "grey", like_message: "grey", delete_chat: "grey", gif_search: "grey",
  follow: "grey", ready_made_mass: "grey", posts: "grey", stories: "grey", media_files: "grey",
  mark_unread: "hide", chat_media: "hide", vault_remove: "hide", mass_history: "hide", native_templates: "hide",
  filter_tips: "hide", filter_priority: "hide", filter_folders: "hide", rich_text: "hide", notifications_read: "hide",
  subscriber_chart: "hide", fan_activity: "hide", online_subscribers: "hide", notifications: "hide", mark_read: "hide",
  fan_profile: "hide", send: "hide", accept_consent: "hide", reply_to_message_id: "hide",
} as const satisfies Readonly<Record<Capability, CapMode>>;

export const CAP_NOUN = {
  renewal_state: "renewal state",
  pin_message: "message pinning", mark_unread: "mark as unread", restrict: "restrict", block: "block",
  chat_search: "in-thread message search", chat_media: "chat media gallery", vault_remove: "vault media removal",
  mass_message: "mass messages", scheduled_mass: "scheduled mass messages", mass_history: "mass message history", discount: "per-fan subscription discount",
  native_templates: "saved message templates", filter_tips: "tips filter", filter_priority: "priority filter",
  filter_folders: "chat folders", rich_text: "rich text", notifications_read: "notification read marking",
  subscriber_chart: "subscriber chart", fan_activity: "fan purchase history", locked_text: "locked text",
  tagged_users: "tagged users", like_message: "message likes", delete_chat: "chat delete", gif_search: "GIF search",
  follow: "follow", ready_made_mass: "ready-made masses", posts: "wall posts", stories: "stories",
  online_subscribers: "online subscriber count", notifications: "notifications", mark_read: "read marking",
  fan_profile: "fan profiles", send: "message sending", accept_consent: "consent prompts",
  reply_to_message_id: "message replies", media_files: "photo, video or PPV messages",
} as const satisfies Readonly<Record<Exclude<Capability, "native_welcome">, string>>;

export const lacksCapReason = (label: string, cap: Capability) =>
  cap === "native_welcome" ? `This app can't read ${label}'s welcome settings` : `${label} has no ${CAP_NOUN[cap]}`;

export const UNKNOWN_PLATFORM_REASON = "This Creator's platform isn't recognised";

const UNPROVEN_REASON: Readonly<Record<string, string>> = {
  "fansly:block": "Fansly can block but not unblock from this app yet",
};

const LACKS_REASON: Readonly<Record<string, string>> = {
  "fanvue:scheduled_mass": "Fanvue picks a scheduled mass's recipients again at send time, after our audience check",
};

const SHOW: Presentation = { mode: "show" };

export const CAPABILITY_HIDDEN_UNRESOLVED: Presentation = { mode: "hide", kind: "unknown", reason: UNKNOWN_PLATFORM_REASON };

export const CAPS_PENDING_REASON = "Still checking this Creator's platform, try again in a moment";

export const capsPending = (p: Presentation) => p === CAPABILITY_HIDDEN_UNRESOLVED;

export const refusalOf = (p: Presentation): string | null =>
  p.mode === "show" ? null : capsPending(p) ? CAPS_PENDING_REASON : p.reason;

export type CapHold = { reason: string; code: string };

const HOLD_PREFIX: Readonly<Record<CapKind, string>> = { lacks: "platform_lacks", unproven: "not_built", unknown: "platform_unknown" };

export function capHold(p: Presentation, cap: Capability): CapHold | null {
  if (p.mode === "show") return null;
  return { reason: refusalOf(p)!, code: `${capsPending(p) ? "caps_pending" : HOLD_PREFIX[p.kind]}:${cap}` };
}

function gap(platform: AccountPlatform, cap: Capability): { kind: CapKind; reason: string } {
  const row = platformRow(platform);
  if (!row) return { kind: "unknown", reason: UNKNOWN_PLATFORM_REASON };
  const unproven: readonly Capability[] = row.unproven;
  return unproven.includes(cap)
    ? { kind: "unproven", reason: UNPROVEN_REASON[`${platform}:${cap}`] ?? `Not yet checked on ${row.label}` }
    : { kind: "lacks", reason: LACKS_REASON[`${platform}:${cap}`] ?? lacksCapReason(row.label, cap) };
}

export function capabilityPresentation(platform: AccountPlatform, cap: Capability): Presentation {
  return can(platform, cap) ? SHOW : { mode: CAP_MODE[cap], ...gap(platform, cap) };
}

export function accountPresentation(a: Pick<AccountMeta, "platform" | "live_check">, cap: Capability): Presentation {
  return canAccount(a, cap) ? SHOW : { mode: CAP_MODE[cap], ...gap(accountPlatform(a), cap) };
}

const KIND_RANK: readonly CapKind[] = ["unknown", "lacks", "unproven"];

export function scopePresentation(
  accounts: readonly Pick<AccountMeta, "platform" | "live_check">[],
  fallbackPlatforms: readonly [AccountPlatform, ...AccountPlatform[]],
  cap: Capability,
): Presentation {
  if (scopeCan(accounts, fallbackPlatforms, cap)) return SHOW;
  const platforms = accounts.length > 0 ? accounts.map(accountPlatform) : fallbackPlatforms;
  const gaps = [...new Set(platforms)].map((p) => gap(p, cap));
  const kind = gaps.reduce<CapKind>((k, g) => (KIND_RANK.indexOf(g.kind) > KIND_RANK.indexOf(k) ? g.kind : k), "unknown");
  return { mode: CAP_MODE[cap], kind, reason: [...new Set(gaps.map((g) => g.reason))].join("; ") };
}

export const CAP_RELAY_METHODS = {
  pin_message: ["pin_message", "unpin_message", "get_pinned_messages"],
  mark_unread: ["mark_chat_unread"],
  restrict: ["restrict_user", "unrestrict_user"],
  block: ["block_user", "unblock_user"],
  chat_search: ["search_chat"],
  chat_media: ["chat_media"],
  vault_remove: ["hide_vault_media"],
  mass_message: ["send_mass_message", "mass_message_history", "unsend_mass_message"],
  scheduled_mass: ["schedule_mass_message", "cancel_scheduled_mass_message"],
  mass_history: ["mass_message_history", "engagement_messages"],
  discount: ["set_subscription_discount"],
  native_templates: ["message_templates"],
  notifications_read: ["notifications_read"],
  subscriber_chart: ["subscribers_chart"],
  fan_activity: ["transactions"],
  native_welcome: ["my_settings"],
  locked_text: ["locked_text"],
  reply_to_message_id: ["reply_to_message_id"],
  tagged_users: ["tagged_users"],
  like_message: ["like_message"],
  delete_chat: ["delete_chat", "hide_chat"],
  gif_search: ["gif_search", "gif_trending"],
  follow: ["follow_user", "unfollow_user"],
  ready_made_mass: ["mass_premade"],
  posts: ["create_post"],
  stories: ["create_story", "post_story", "post_story_from_url"],
  notifications: ["notifications"],
  mark_read: ["mark_chat_read"],
  fan_profile: ["get_user"],
  send: ["send_message"],
  accept_consent: ["accept_consent"],
  media_files: ["media_files"],
} as const satisfies Partial<Readonly<Record<Capability, readonly string[]>>>;

const CAP_REQUIRED_METHODS: Partial<Readonly<Record<Capability, readonly string[]>>> = { mass_message: ["send_mass_message"] };

const MAPPED = Object.entries(CAP_RELAY_METHODS) as [Capability, readonly string[]][];

const REFUSAL_CAP = new Map(
  [...new Set(MAPPED.flatMap(([, names]) => names))].map((name) => {
    const required = MAPPED.filter(([cap, names]) => (CAP_REQUIRED_METHODS[cap] ?? names).includes(name));
    return [name, (required.length ? required : MAPPED.filter(([, names]) => names.includes(name)))[0][0]];
  }),
).set("price", "media_files").set("previews", "media_files");

const REFUSAL = /^(?:platform_lacks|not_built):([^:]+)/;

export function capForRefusal(code: string): Capability | null {
  const name = REFUSAL.exec(code)?.[1];
  return (name && REFUSAL_CAP.get(name)) || null;
}
