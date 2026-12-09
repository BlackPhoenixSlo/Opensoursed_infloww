import { withCreator } from "@/lib/creatorHref";
import { FANVUE_CONTROLS, fanvueControl, type ControlId, type InScopeRoute } from "@/lib/fanvueControls";
import { FANVUE_NAV, isGroup, visibleLinks, type NavFilter } from "@/lib/nav";
import type { AccountsResp } from "@/lib/ownerAccounts";
import type { AccountMeta } from "@/lib/relayTypes";

export const FANVUE_BASE = "/fanvue-manager";

export type PageKind = "tracer" | "read" | "hub" | "greyed" | "alias" | "hidden";
export type Family =
  | "home" | "profile" | "content" | "chat" | "lists" | "insights" | "notifications" | "growth" | "my-ai" | "other" | "fan"
  | "agency" | "settings" | "ours";
export type InventoryKey = InScopeRoute | "/automations";

type Spec = { family: Family; kind: PageKind; at?: string; title?: string; aliasOf?: InventoryKey; hub?: InventoryKey };

export type InventoryRow = {
  pattern: InventoryKey;
  family: Family;
  kind: PageKind;
  title: string;
  reason?: string;
  aliasOf?: InventoryKey;
  hub?: InventoryKey;
  at?: string;
};

const tracer = (family: Family, more: Partial<Spec> = {}): Spec => ({ family, kind: "tracer", ...more });
const read = (family: Family, hub?: InventoryKey): Spec => ({ family, kind: "read", ...(hub ? { hub } : {}) });
const hub = (family: Family, parent?: InventoryKey): Spec => ({ family, kind: "hub", ...(parent ? { hub: parent } : {}) });
const greyed = (family: Family, parent?: InventoryKey): Spec => ({ family, kind: "greyed", ...(parent ? { hub: parent } : {}) });
const alias = (family: Family, aliasOf: InventoryKey, parent?: InventoryKey): Spec =>
  ({ family, kind: "alias", aliasOf, ...(parent ? { hub: parent } : {}) });
const hidden = (family: Family): Spec => ({ family, kind: "hidden" });

const PROFILE_HUB = "/myprofile/edit";
const SETTINGS = "/settings";
const S_NOTIFY = "/settings/notifications";
const S_PRIVACY = "/settings/privacy-and-safety";
const S_CREATOR = "/settings/creator";
const S_PAYOUTS = "/settings/payouts";

const myAi = alias("my-ai", "/my-ai");

const SPECS = {
  "/home": tracer("home"),
  "/feed": hidden("fan"),
  "/{username}": { ...read("profile"), at: "/profile" },
  "/myprofile/edit": hub("profile"),
  "/myprofile/edit/profile-info": { ...read("profile", PROFILE_HUB) },
  "/myprofile/edit/social-media": greyed("profile", PROFILE_HUB),
  "/myprofile/edit/intro-video": greyed("profile", PROFILE_HUB),
  "/myprofile/edit/gender": greyed("profile", PROFILE_HUB),
  "/myprofile/creator-onboarding": hidden("profile"),
  "/create": greyed("content"),
  "/create/story": greyed("content"),
  "/post/{postUuid}": greyed("content"),
  "/post/{postUuid}/edit": greyed("content"),
  "/post/{postUuid}/tips": greyed("content"),
  "/story/{storyUuid}": greyed("content"),
  "/vault": tracer("content"),
  "/queue": { ...read("content") },
  "/queue/{isoDay}": { ...read("content") },
  "/drops": greyed("content"),
  "/drops/new": greyed("content"),
  "/drops/contents": greyed("content"),
  "/media-links": greyed("content"),
  "/media/{mediaUuid}/collaborators": greyed("content"),
  "/messages": tracer("chat"),
  "/messages?chat={chatUuid}": tracer("chat"),
  "/messages/new": greyed("chat"),
  "/mass-messages": { ...read("chat") },
  "/settings/creator/automated-messages": greyed("chat", S_CREATOR),
  "/settings/creator/automated-messages/{automatedMessage}": greyed("chat", S_CREATOR),
  "/lists": { ...read("lists") },
  "/lists/{smartList}": { ...read("lists") },
  "/lists/custom/{uuid}": { ...read("lists") },
  "/lists/smart/{uuid}": greyed("lists"),
  "/lists/smart/new": greyed("lists"),
  "/lists/smart/new/preview": greyed("lists"),
  "/following": hidden("fan"),
  "/subscriptions": hidden("fan"),
  "/insights": tracer("insights"),
  "/insights?tab=aiChatbot": tracer("insights"),
  "/insights/top-spenders": { ...read("insights") },
  "/insights/ai-chatbot-fans": greyed("insights"),
  "/account-health": greyed("insights"),
  "/notifications/{type}": { ...read("notifications") },
  "/tracking-links": { ...read("growth", S_CREATOR) },
  "/growth/links": greyed("growth"),
  "/growth/campaigns": greyed("growth"),
  "/growth/campaigns/{id}": greyed("growth"),
  "/promotions": greyed("growth"),
  "/creator-promotions": greyed("growth"),
  "/checkout/links": greyed("growth"),
  "/checkout/links/new": greyed("growth"),
  "/affiliate-links": greyed("growth"),
  "/affiliate-links/browse": greyed("growth"),
  "/agency-tracking": hidden("agency"),
  "/agency-tracking/links": hidden("agency"),
  "/agency-tracking/events": hidden("agency"),
  "/my-ai": greyed("my-ai"),
  "/my-ai/personality": myAi,
  "/my-ai/chat": myAi,
  "/my-ai/call": myAi,
  "/my-ai/voice": myAi,
  "/my-ai/voice/design": myAi,
  "/my-ai/voice/clone": myAi,
  "/my-ai/chat/manage-fans": myAi,
  "/my-ai/chat/upsell-content": myAi,
  "/my-ai/chat/bundles": myAi,
  "/my-ai/chat/reply-delay": myAi,
  "/my-ai/chat/active-hours": myAi,
  "/my-ai/chat/follow-ups": myAi,
  "/my-ai/chat/extra-instructions": myAi,
  "/my-ai/chat/sell-exclusions": myAi,
  "/my-ai/chat/writing-style": myAi,
  "/my-ai/scripts": myAi,
  "/apps": hidden("other"),
  "/apps/installed": hidden("other"),
  "/apps/{appUuid}": hidden("other"),
  "/connect-manager": greyed("other", SETTINGS),
  "/fanvue-rewards": greyed("other"),
  "/fanvue-rewards/how-it-works": hidden("other"),
  "/wallet": hidden("fan"),
  "/dev": hidden("other"),
  "/settings": hub("settings"),
  "/settings/account": tracer("settings", { hub: SETTINGS }),
  "/settings/account/info": { ...read("settings", SETTINGS) },
  "/settings/account/change-my-password": greyed("settings", SETTINGS),
  "/settings/account/delete-my-account": greyed("settings", SETTINGS),
  "/settings/account/enable-two-factor-authentication": greyed("settings", SETTINGS),
  "/settings/account/linked-accounts": greyed("settings", SETTINGS),
  "/settings/account/third-party-apps": greyed("settings", SETTINGS),
  "/settings/notifications": hub("settings", SETTINGS),
  "/settings/notifications/email": greyed("settings", S_NOTIFY),
  "/settings/notifications/email-preferences": greyed("settings", S_NOTIFY),
  "/settings/notifications/marketing": greyed("settings", S_NOTIFY),
  "/settings/notifications/push": greyed("settings", S_NOTIFY),
  "/settings/notifications/site": greyed("settings", S_NOTIFY),
  "/settings/privacy-and-safety": hub("settings", SETTINGS),
  "/settings/privacy-and-safety/block-by-country": greyed("settings", S_PRIVACY),
  "/settings/privacy-and-safety/blocked-users": greyed("settings", S_PRIVACY),
  "/settings/privacy-and-safety/cookies": hidden("settings"),
  "/settings/creator": hub("settings", SETTINGS),
  "/settings/creator/creator-profile": greyed("settings", S_CREATOR),
  "/settings/creator/subscription-and-promotions": greyed("settings", S_CREATOR),
  "/settings/creator/experience-actions": greyed("settings", S_CREATOR),
  "/settings/creator/comment-controls": greyed("settings", S_CREATOR),
  "/settings/creator/tracking-links": alias("settings", "/tracking-links"),
  "/settings/payments": hidden("fan"),
  "/settings/payments/history": hidden("fan"),
  "/settings/payments/subscriptions": hidden("fan"),
  "/settings/payments/wallet": hidden("fan"),
  "/settings/payouts": hub("settings", SETTINGS),
  "/settings/payouts/earnings-and-payouts": { ...read("settings", S_PAYOUTS) },
  "/settings/payouts/earnings-and-payouts/list": { ...read("settings", S_PAYOUTS) },
  "/settings/payouts/history": greyed("settings", S_PAYOUTS),
  "/settings/payouts/methods": greyed("settings", S_PAYOUTS),
  "/settings/payouts/reports": greyed("settings", S_PAYOUTS),
  "/settings/payouts/request": greyed("settings", S_PAYOUTS),
  "/settings/payouts/security": greyed("settings", S_PAYOUTS),
  "/settings/payouts/vat": greyed("settings", S_PAYOUTS),
  "/settings/refer-a-friend": greyed("settings", SETTINGS),
  "/settings/connect-management": alias("other", "/connect-manager"),
  "/settings/manager": hidden("agency"),
  "/settings/manager/roles/new": hidden("agency"),
  "/settings/manager/roles/{roleUuid}": hidden("agency"),
  "/settings/dashboard": hidden("agency"),
  "/settings/leaderboard": hidden("agency"),
  "/settings/language": hidden("settings"),
  "/settings/help-and-support": hidden("settings"),
  "/automations": tracer("ours"),
} as const satisfies Record<InventoryKey, Spec>;

const LABELS = new Map<string, string>(FANVUE_CONTROLS.map((r) => [r.id, r.label]));
const navId = (pattern: InventoryKey): ControlId => `nav#${pattern}`;

function rowOf(pattern: InventoryKey, spec: Spec): InventoryRow {
  const st = fanvueControl(navId(pattern));
  const reason = spec.kind === "greyed" ? navId(pattern) : spec.kind === "hidden" && st.status === "hidden" ? st.reason : undefined;
  return { pattern, ...spec, title: spec.title ?? LABELS.get(navId(pattern)) ?? pattern, ...(reason ? { reason } : {}) };
}

export const INVENTORY: readonly InventoryRow[] = (Object.entries(SPECS) as [InventoryKey, Spec][]).map(([p, s]) => rowOf(p, s));

const BY_PATTERN = new Map<string, InventoryRow>(INVENTORY.map((r) => [r.pattern, r]));

export const inventoryRow = (pattern: string): InventoryRow | null => BY_PATTERN.get(pattern) ?? null;

export const NOTIFICATION_TYPES = [
  "all", "comments", "follows", "likes", "purchases", "subscriptions", "tips", "polls", "promotions", "account-health", "payouts",
  "at-risk",
] as const;
export type NotificationType = (typeof NOTIFICATION_TYPES)[number];
export const isNotificationType = (v: string): v is NotificationType => (NOTIFICATION_TYPES as readonly string[]).includes(v);

const PROTO = new Set(["__proto__", "constructor", "prototype"]);
const ID = /^[\w-]+$/;

export function isoDay(v: string): boolean {
  const m = /^([1-9]\d{3})-(\d{2})-(\d{2})$/.exec(v);
  if (!m) return false;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return d.getUTCFullYear() === +m[1] && d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3];
}

const PARAM_OK: Record<string, (v: string) => boolean> = {
  isoDay,
  type: isNotificationType,
};

type Compiled = { row: InventoryRow; segs: string[]; query: [string, string] | null; literals: number };

const COMPILED: readonly Compiled[] = INVENTORY.map((row) => {
  const [path, q] = (row.at ?? row.pattern).split("?");
  const segs = path.split("/").slice(1);
  const query = q ? (q.split("=") as [string, string]) : null;
  return { row, segs, query, literals: segs.filter((s) => !s.startsWith("{")).length };
});

const paramOf = (seg: string) => (seg.startsWith("{") && seg.endsWith("}") ? seg.slice(1, -1) : null);

function matchSeg(want: string, got: string, params: Record<string, string>): boolean {
  const name = paramOf(want);
  if (name === null) return want === got;
  if (!(PARAM_OK[name] ?? ((v: string) => ID.test(v)))(got)) return false;
  params[name] = got;
  return true;
}

export type Lookup = { row: InventoryRow; params: Record<string, string> };

export function fanvueLookup(section: string, path: readonly string[], query: Readonly<Record<string, string>> = {}): Lookup | null {
  const got = [section, ...path];
  if (!section || got.some((s) => !s || PROTO.has(s))) return null;
  let best: (Lookup & { score: number }) | null = null;
  for (const c of COMPILED) {
    if (c.segs.length !== got.length) continue;
    const params: Record<string, string> = Object.create(null);
    if (!c.segs.every((s, i) => matchSeg(s, got[i], params))) continue;
    if (c.query) {
      const v = Object.hasOwn(query, c.query[0]) ? query[c.query[0]] : undefined;
      if (v === undefined || !matchSeg(c.query[1], v, params)) continue;
    }
    const score = c.literals * 2 + (c.query ? 1 : 0);
    if (!best || score > best.score) best = { row: c.row, params: { ...params }, score };
  }
  return best && { row: best.row, params: best.params };
}

export const pathOf = (row: InventoryRow): string => `${FANVUE_BASE}${row.at ?? row.pattern}`;

export const rendersPage = (row: Pick<InventoryRow, "kind">): boolean =>
  row.kind === "tracer" || row.kind === "hub" || row.kind === "greyed" || row.kind === "read";

export function landsOn(pattern: string): InventoryRow | null {
  const row = inventoryRow(pattern);
  const end = row?.kind === "alias" && row.aliasOf ? inventoryRow(row.aliasOf) : row;
  return end && rendersPage(end) ? end : null;
}

export const hubChildren = (hubPattern: string): InventoryRow[] =>
  INVENTORY.filter((r) => r.hub === hubPattern && r.kind !== "hidden" && (r.kind === "greyed" || !r.pattern.includes("{")));

export type ManagerRoute =
  | { kind: "page"; key: InventoryKey; title: string; page: PageKind }
  | { kind: "redirect"; to: string };

export function fanvueRouteOf(section: string, path: readonly string[], creator: string | null): ManagerRoute | null {
  const hit = fanvueLookup(section, path);
  if (!hit) return null;
  const { row } = hit;
  if (row.kind === "alias") {
    const to = row.aliasOf ? inventoryRow(row.aliasOf) : null;
    return to ? { kind: "redirect", to: withCreator(pathOf(to), creator) } : null;
  }
  return rendersPage(row) ? { kind: "page", key: row.pattern, title: row.title, page: row.kind } : null;
}

const NAV_LINKS = FANVUE_NAV.flatMap((n) => (isGroup(n) ? n.children : []));

export function firstFanvuePage(f: NavFilter): string | null {
  return visibleLinks(NAV_LINKS, f).find((l) => !l.greyed)?.href ?? null;
}

export const isFanvueAccount = (a: Pick<AccountMeta, "platform">): boolean =>
  (a.platform ?? "").trim().toLowerCase() === "fanvue";

export function fanvueRosterSettled(r: AccountsResp | undefined): boolean {
  const stale = new Set(r?.staleAccounts);
  return !!r && !r.accounts.some((a) => isFanvueAccount(a) && (a.rosterPending || stale.has(a.id)));
}
