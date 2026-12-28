import type { AccountMeta } from "@/lib/relay";

export const CAPABILITIES = [
  "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
  "scheduled_mass", "mass_history", "discount", "native_templates", "filter_tips", "filter_priority", "filter_folders", "rich_text",
  "notifications_read", "subscriber_chart", "fan_activity", "native_welcome", "locked_text", "tagged_users",
  "like_message", "delete_chat", "gif_search", "follow", "ready_made_mass", "posts", "stories",
  "online_subscribers", "notifications", "mark_read", "fan_profile", "send", "accept_consent", "renewal_state",
  "reply_to_message_id", "media_files",
] as const;
export type Capability = (typeof CAPABILITIES)[number];

export type LoginMethod = "browser" | "extension" | "consent";

export type LifecycleKind = "expiry_message" | "expired_message" | "resubscribe_message" | "birthday_message";
export type LifecycleTrigger = LifecycleKind | "purchase_followup";
export type NativeTrigger = LifecycleTrigger | "send_welcome";

export const PLATFORMS = [
  { key: "onlyfans", label: "OnlyFans", shortLabel: "OF",
    copiesBotNickname: true, unsendWithinDay: true, reportsNativeChatFlags: true, creatorIdIsUuid: false,
    nicknameMax: undefined, managerPath: null, lacks: [], unproven: [],
    combined: true, relink: "browserbase", loginDefault: "browser", extensionFormId: "extension-login-form", sessionPrompt: "none", bindsProxy: true,
    loginId: { label: "email", type: "email" },
    sendReadsChat: false, spendFromLedger: false, aliasFanIds: false, profileHost: null, nativeTriggers: [],
    logo: [
      { d: "M8 4c-4.416 0-8 3.584-8 8s3.584 8 8 8 8-3.584 8-8-3.584-8-8-8zm0 10.4A2.397 2.397 0 015.6 12c0-1.328 1.072-2.4 2.4-2.4 1.328 0 2.4 1.072 2.4 2.4 0 1.328-1.072 2.4-2.4 2.4z", fill: "#00AEEF" },
      { d: "M16.992 10c2.033.585 4.432 0 4.432 0-.696 3.04-2.904 4.944-6.088 5.176A7.983 7.983 0 018 20l2.4-7.628C12.867 4.532 14.132 4 19.983 4H24c-.672 2.96-2.988 5.221-7.008 6z", fill: "#008CCF" },
    ] },
  { key: "fansly", label: "Fansly", shortLabel: "Fansly",
    copiesBotNickname: false, unsendWithinDay: false, reportsNativeChatFlags: false, creatorIdIsUuid: false,
    nicknameMax: undefined, managerPath: null, lacks: [
    "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
    "scheduled_mass", "discount", "native_templates", "filter_tips", "filter_priority", "filter_folders", "rich_text", "notifications_read",
    "subscriber_chart", "fan_activity", "native_welcome", "locked_text", "tagged_users", "delete_chat", "stories",
    "online_subscribers", "accept_consent", "renewal_state",
  ],
    unproven: ["block", "chat_media", "mass_message", "scheduled_mass", "notifications_read", "fan_activity"],
    combined: true, relink: "fansly", loginDefault: "extension", extensionFormId: "fansly-session-form", sessionPrompt: "Please login Fansly",
    bindsProxy: false, sendReadsChat: false, spendFromLedger: false, aliasFanIds: false, profileHost: "fansly.com", nativeTriggers: [],
    loginId: { label: "username or email", type: "text" },
    logo: [
      { d: "M5.787 2c-1.388.06-2.798.506-3.84 1.468C.744 4.537.176 6.158 0 7.733v.501a5.644 5.644 0 001.571 3.619c2.81 2.896 5.647 5.762 8.483 8.63.533.532 1.026 1.124 1.677 1.517h.484c.717-.251 1.158-.918 1.698-1.415 2.087-2.164 4.266-4.238 6.303-6.45l-6.113-6.234c.69-.703 1.372-1.414 2.074-2.103.57-.574 1.366-.906 2.173-.839 1.64.022 2.998 1.727 2.697 3.364-.177 1.422-1.494 2.195-2.317 3.219l2.066 2c.688-.574 1.332-1.279 1.917-1.96 1.634-1.956 1.716-5.031.223-7.093-.978-1.448-2.631-2.347-4.342-2.489h-.848c-1.266.145-2.514.633-3.456 1.521-2.835 2.809-5.609 5.68-8.446 8.486-.658-.658-1.31-1.32-1.965-1.981-.693-.701-1.061-1.74-.858-2.727.278-1.465 1.763-2.566 3.225-2.32 1.41.153 2.166 1.527 3.182 2.353L11.47 5.36C10.2 3.713 8.486 2.123 6.318 2h-.531zm6.272 9.21c1.38.015 2.705 1.127 2.848 2.556.274 1.774-1.391 3.52-3.15 3.277-1.715-.062-2.968-1.97-2.54-3.617.248-1.086 1.168-1.966 2.25-2.152.196-.045.394-.066.592-.064zm-.031 1.02c-.492 0-.963.199-1.31.552a1.899 1.899 0 00-.543 1.332c0 .5.195.978.542 1.332.348.353.82.551 1.31.551.493 0 .964-.198 1.312-.551a1.899 1.899 0 00.361-2.144.783.783 0 01-.757.087.79.79 0 01-.428-.435.815.815 0 01-.06-.308.814.814 0 01.08-.344 1.827 1.827 0 00-.507-.072z", fill: "#2699F7" },
    ] },
  { key: "fanvue", label: "Fanvue", shortLabel: "Fanvue",
    copiesBotNickname: false, unsendWithinDay: false, reportsNativeChatFlags: false, creatorIdIsUuid: true,
    nicknameMax: 30, managerPath: "/fanvue-manager", lacks: [
    "pin_message", "restrict", "block", "chat_search", "vault_remove", "mass_message", "scheduled_mass",
    "mass_history", "discount", "native_templates", "filter_tips", "filter_priority", "rich_text",
    "notifications_read", "native_welcome", "locked_text", "tagged_users", "like_message", "delete_chat", "gif_search",
    "follow", "ready_made_mass", "posts", "stories", "online_subscribers", "fan_profile", "accept_consent", "renewal_state",
    "reply_to_message_id",
  ],
    unproven: ["block", "vault_remove", "mass_message", "mass_history", "discount", "native_templates",
      "ready_made_mass", "posts", "stories", "fan_profile"],
    combined: true, relink: "fanvue", loginDefault: "consent", extensionFormId: "", sessionPrompt: "none", bindsProxy: false,
    sendReadsChat: true, spendFromLedger: true, aliasFanIds: true, profileHost: "fanvue.com",
    nativeTriggers: ["send_welcome", "expiry_message", "resubscribe_message", "purchase_followup"],
    logo: [
      { d: "M6 2h12a4 4 0 014 4v12a4 4 0 01-4 4H6a4 4 0 01-4-4V6a4 4 0 014-4z", fill: "#6CE57A" },
      { d: "M7 17.5c1.6-5 4.6-8.3 10-9.5-2.4 1.4-3.9 2.9-4.7 4.5H16c-1.5 1.1-3.4 1.7-5.4 1.8L9.2 17.5z", fill: "#fff" },
    ] },
  { key: "privacy", label: "privacy.com.br", shortLabel: "privacy.com.br",
    copiesBotNickname: false, unsendWithinDay: false, reportsNativeChatFlags: false, creatorIdIsUuid: false,
    nicknameMax: undefined, managerPath: null, lacks: [
    "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
    "scheduled_mass", "mass_history", "discount", "native_templates", "filter_tips", "filter_priority", "filter_folders",
    "rich_text", "notifications_read", "subscriber_chart", "fan_activity", "native_welcome", "locked_text",
    "tagged_users", "like_message", "delete_chat", "gif_search", "follow", "ready_made_mass", "posts", "stories",
    "online_subscribers", "notifications", "mark_read", "fan_profile", "accept_consent", "renewal_state",
    "reply_to_message_id", "media_files",
  ],
    unproven: [
      "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
      "scheduled_mass", "mass_history", "discount", "native_templates", "notifications_read", "subscriber_chart",
      "fan_activity", "native_welcome", "like_message", "delete_chat", "gif_search", "ready_made_mass", "posts", "stories",
      "notifications", "mark_read", "fan_profile",
    ],
    combined: false, relink: "privacy", loginDefault: "extension", extensionFormId: "privacy-session-form",
    sessionPrompt: "Please login privacy.com.br", bindsProxy: false,
    sendReadsChat: false, spendFromLedger: false, aliasFanIds: false, profileHost: "privacy.com.br", nativeTriggers: [], priceCurrency: null,
    loginId: { label: "email or CPF", type: "text" },
    logo: [
      { d: "M12 2a10 10 0 110 20 10 10 0 010-20z", fill: "#F2683C" },
      { d: "M9 7h4a3.5 3.5 0 010 7h-2v3H9V7zm2 2v3h2a1.5 1.5 0 000-3h-2z", fill: "#FFFFFF" },
    ] },
  { key: "loyalfans", label: "LoyalFans", shortLabel: "LoyalFans",
    copiesBotNickname: false, unsendWithinDay: false, reportsNativeChatFlags: false, creatorIdIsUuid: false,
    nicknameMax: undefined, managerPath: null, lacks: [
    "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
    "scheduled_mass", "mass_history", "discount", "native_templates", "filter_tips", "filter_priority", "filter_folders",
    "rich_text", "notifications_read", "subscriber_chart", "fan_activity", "native_welcome", "locked_text",
    "tagged_users", "like_message", "delete_chat", "gif_search", "follow", "ready_made_mass", "posts", "stories",
    "online_subscribers", "notifications", "mark_read", "accept_consent", "renewal_state",
    "reply_to_message_id", "media_files",
  ],
    unproven: [
      "pin_message", "mark_unread", "restrict", "block", "chat_search", "chat_media", "vault_remove", "mass_message",
      "scheduled_mass", "mass_history", "discount", "native_templates", "notifications_read", "subscriber_chart",
      "fan_activity", "native_welcome", "like_message", "delete_chat", "gif_search", "follow", "ready_made_mass",
      "posts", "stories", "notifications", "mark_read",
    ],
    combined: false, relink: "loyalfans", loginDefault: "browser", extensionFormId: "", sessionPrompt: "none", bindsProxy: false,
    sendReadsChat: false, spendFromLedger: false, aliasFanIds: true, profileHost: "loyalfans.com", nativeTriggers: [],
    loginId: { label: "username or email", type: "text" },
    logo: [
      { d: "M12 21C5 15.5 2 12.3 2 8.4 2 5.4 4.3 3 7.2 3 9.2 3 11 4 12 5.7 13 4 14.8 3 16.8 3 19.7 3 22 5.4 22 8.4 22 12.3 19 15.5 12 21z", fill: "#E5264B" },
      { d: "M9.5 7.5h2v6H15v2H9.5z", fill: "#FFFFFF" },
    ] },
] as const satisfies readonly {
  key: string; label: string; shortLabel: string; lacks: readonly Capability[]; unproven: readonly Capability[]; combined: boolean;
  relink: string; loginDefault: LoginMethod; extensionFormId: string; sessionPrompt: string; bindsProxy: boolean;
  sendReadsChat: boolean; spendFromLedger: boolean; aliasFanIds: boolean; nativeTriggers: readonly NativeTrigger[];
  copiesBotNickname: boolean; unsendWithinDay: boolean; reportsNativeChatFlags: boolean; creatorIdIsUuid: boolean;
  nicknameMax: number | undefined; managerPath: string | null; priceCurrency?: null;
  loginId?: { label: string; type: "email" | "text" };
  profileHost: string | null; logo: readonly { d: string; fill: string }[];
}[];

export type PlatformRow = (typeof PLATFORMS)[number];
export type Platform = PlatformRow["key"];

export const UNKNOWN_PLATFORM = "unknown";
export type AccountPlatform = Platform | typeof UNKNOWN_PLATFORM;

export const PLATFORM_NAME = {
  ...Object.fromEntries(PLATFORMS.map((p) => [p.key, p.label])),
  [UNKNOWN_PLATFORM]: "Unknown platform",
} as Record<AccountPlatform, string>;


export const PLATFORM_KEY = "chatterly:platform";
export const DEFAULT_PLATFORM: Platform = "onlyfans";

export const isPlatform = (raw: unknown): raw is Platform => PLATFORMS.some((p) => p.key === raw);

export const parsePlatform = (raw: string | null): Platform => (isPlatform(raw) ? raw : DEFAULT_PLATFORM);

export function accountPlatform(a: Pick<AccountMeta, "platform">): AccountPlatform {
  const key = typeof a.platform === "string" ? a.platform.trim().toLowerCase() : "";
  if (!key) return DEFAULT_PLATFORM;
  return isPlatform(key) ? key : UNKNOWN_PLATFORM;
}

const ROWS = new Map<AccountPlatform, PlatformRow>(PLATFORMS.map((p) => [p.key, p]));

export function platformRow(p: Platform): PlatformRow;
export function platformRow(p: AccountPlatform | null | undefined): PlatformRow | undefined;
export function platformRow(p: AccountPlatform | null | undefined): PlatformRow | undefined {
  return p == null ? undefined : ROWS.get(p);
}

export const creatorIdIsUuid = (a: Pick<AccountMeta, "platform"> | null | undefined): boolean =>
  !!a && !!platformRow(accountPlatform(a))?.creatorIdIsUuid;

export const profileUrl = (row: PlatformRow, username: string): string =>
  `https://${row.profileHost ?? "onlyfans.com"}/${encodeURIComponent(username)}`;

export const hasSession = (row: PlatformRow): boolean => row.sessionPrompt !== "none";

export function foreignCreator(
  accounts: readonly Pick<AccountMeta, "id" | "platform">[] | undefined,
  id: string | null,
  platform: Platform,
): boolean {
  return !!id && !!accounts?.some((a) => a.id === id && accountPlatform(a) !== platform);
}

export function accountCan(
  accounts: readonly Pick<AccountMeta, "id" | "platform" | "live_check">[], id: string, cap: Capability,
): boolean {
  const a = accounts.find((x) => x.id === id);
  return !!a && canAccount(a, cap);
}

export function can(platform: AccountPlatform | null, cap: Capability): boolean {
  const lacks: readonly Capability[] | undefined = platformRow(platform)?.lacks;
  return !!lacks && !lacks.includes(cap);
}

export const LIVE_CHECK_LIGHTS = {
  send_mass_message: ["mass_message"],
  schedule_mass_message: ["mass_message", "scheduled_mass"],
  cancel_scheduled_mass_message: [],
} as const satisfies Readonly<Record<string, readonly Capability[]>>;

export type LiveCheckMethod = keyof typeof LIVE_CHECK_LIGHTS;

export const METHOD_CAPABILITY = {
  send_mass_message: "mass_message",
  schedule_mass_message: "scheduled_mass",
  cancel_scheduled_mass_message: "scheduled_mass",
} as const satisfies Readonly<Record<LiveCheckMethod, Capability>>;

export function liveCheck(a: Pick<AccountMeta, "live_check">, method: LiveCheckMethod): boolean {
  return !!a.live_check?.includes(method);
}

export function canMethod(a: Pick<AccountMeta, "platform" | "live_check"> | null | undefined, method: LiveCheckMethod): boolean {
  return !!a && (can(accountPlatform(a), METHOD_CAPABILITY[method]) || liveCheck(a, method));
}

export function scopeCan(
  accounts: readonly Pick<AccountMeta, "platform" | "live_check">[],
  fallbackPlatforms: readonly AccountPlatform[],
  cap: Capability,
): boolean {
  return accounts.length > 0
    ? accounts.some((a) => canAccount(a, cap))
    : fallbackPlatforms.some((p) => can(p, cap));
}

export function canAccount(a: Pick<AccountMeta, "platform" | "live_check">, cap: Capability): boolean {
  return can(accountPlatform(a), cap)
    || Object.entries(LIVE_CHECK_LIGHTS).some(([method, caps]) => (caps as readonly Capability[]).includes(cap) && a.live_check?.includes(method));
}
