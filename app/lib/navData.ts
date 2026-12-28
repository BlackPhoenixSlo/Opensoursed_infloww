import type { FeatureFlag, FeatureFlags } from "@/lib/appliedSettings";
import { BRAND_NAME } from "@/lib/brand";
import { NAV_LINK_SLOTS } from "@/lib/chatSlots";
import { MANAGER_PLATFORMS, managerFlag, type ManagerPlatform } from "@/lib/featureFlags";
import type { ControlId } from "@/lib/fanvueControls";

export interface NavLinkData {
  label: string;
  href: string;
  chatterHidden?: boolean;
  popout?: boolean;
  masterOnly?: boolean;
  flag?: FeatureFlag;
  flagIncludesPermission?: boolean;
  permission?: string;
  tabOf?: string;
  hidden?: boolean;
  notOptIn?: boolean;
  control?: ControlId;
  greyed?: { reason: string; text: string };
  anyOf?: readonly string[];
}

export interface NavGroupData<L extends NavLinkData = NavLinkData> {
  label: string;
  children: L[];
  chatterHidden?: boolean;
  chatterOptIn?: boolean;
}

export interface NavDivider {
  divider: true;
}

export type NavNodeData = NavLinkData | NavGroupData | NavDivider;

export interface NavFilter {
  chatterOnly: boolean;
  grantedPages: Set<string> | null;
  master?: boolean;
  flags?: FeatureFlags;
}

export const isGroup = <L extends NavLinkData, G extends NavGroupData<L>>(n: L | G | NavDivider): n is G => "children" in n;
export const isDivider = (n: NavLinkData | NavGroupData | NavDivider): n is NavDivider => "divider" in n;

export const FULL_AI_LINKS: NavLinkData[] = [
  { label: "Full AI Chat", href: "/full-ai-chatter", chatterHidden: true, notOptIn: true },
  { label: "AI rules", href: "/ai-rules", chatterHidden: true, notOptIn: true, tabOf: "/full-ai-chatter" },
];

export const FULL_AI_GROUP_DATA: NavGroupData = { label: "My Automations", chatterOptIn: true, children: FULL_AI_LINKS };

export function withSlotLinks<T extends NavNodeData>(nodes: T[]): T[] {
  return nodes.map((n) => {
    const adds = isGroup(n) ? NAV_LINK_SLOTS.filter((s) => s.group === n.label) : [];
    if (!isGroup(n) || !adds.length) return n;
    const links = (first: boolean) => adds.filter((s) => !!s.first === first).map((s) => s.link);
    return { ...n, children: [...links(true), ...n.children, ...links(false)] };
  });
}

export const ONLYFANS_NAV_DATA: NavNodeData[] = withSlotLinks<NavNodeData>([
  { label: "Dashboard", href: "/" },
  {
    label: "OF Manager",
    children: [
      { label: "Home", href: "/of-manager/home" },
      { label: "Go live", href: "/of-manager/streaming" },
      { label: "New post", href: "/of-manager/new-post" },
      { label: "Notifications", href: "/of-manager/notifications" },
      { label: "Messages Basic", href: "/of-manager/messages" },
      { label: "Vault", href: "/of-manager/vault" },
      { label: "Queue", href: "/of-manager/queue" },
      { label: "Collections", href: "/of-manager/collections" },
      { label: "Bookmarks", href: "/of-manager/collections/bookmarks/all" },
      { label: "Statements", href: "/of-manager/statements" },
      { label: "Statistics", href: "/of-manager/statistics" },
      { label: "Bank", href: "/of-manager/bank" },
      { label: "My profile", href: "/of-manager/profile" },
      { label: "Release forms", href: "/of-manager/release-forms" },
      { label: "OF settings", href: "/of-manager/settings" },
    ],
  },
  {
    label: "Analytics",
    children: [
      { label: "Creator reports", href: "/analytics/creator-reports" },
      { label: "Employee reports", href: "/analytics/employee-reports" },
      { label: "Fan reports", href: "/analytics/fan-reports" },
      { label: "Chat export", href: "/analytics/chat-export" },
      { label: "Message dashboard", href: "/analytics/message-dashboard" },
      { label: "Sales records", href: "/analytics/sales-records", tabOf: "/analytics/employee-reports" },
    ],
  },
  { label: "Messages Pro", href: "/messages-pro", popout: true },
  { label: "Vault Pro", href: "/growth/vault-pro", chatterHidden: true },
  {
    label: "Growth",
    children: [
      { label: "Smart Messages", href: "/growth/smart-messages" },
      { label: "Smart lists", href: "/growth/smart-lists", chatterHidden: true },
      { label: "Auto-follow", href: "/growth/auto-follow", chatterHidden: true },
      { label: "Scripts", href: "/growth/scripts" },
      { label: "Profile promotion", href: "/growth/profile-promotion", chatterHidden: true },
      { label: "Free trial links", href: "/growth/free-trial-links", chatterHidden: true },
      { label: "Tracking links", href: "/growth/tracking-links", chatterHidden: true },
      { label: "Redirect links", href: "/growth/redirect-links", chatterHidden: true, permission: "/growth/tracking-links" },
      { label: "Bio pages", href: "/growth/bio-pages", chatterHidden: true, permission: "/growth/tracking-links" },
      { label: "Sensitive words", href: "/growth/sensitive-words", chatterHidden: true },
    ],
  },
  {
    label: "Share for Share",
    children: [
      { label: "Discover creators", href: "/share-for-share/discover-creators", chatterHidden: true },
      { label: "Requests", href: "/share-for-share/requests", chatterHidden: true },
      { label: "S4S schedule", href: "/share-for-share/schedule", chatterHidden: true },
      { label: "S4S settings", href: "/share-for-share/settings", chatterHidden: true },
    ],
  },
  {
    label: "My Automations",
    chatterOptIn: true,
    children: [
      { label: "Auto Mass", href: "/growth/auto-mass" },
      { label: "Auto Post", href: "/growth/auto-post" },
      { label: "Auto Story", href: "/growth/auto-story" },
      { label: "Auto Funnel", href: "/growth/auto-funnel" },
      { label: "Gen-Info", href: "/growth/gen-info" },
      { label: "Welcome chat", href: "/growth/get-to-know-fans", notOptIn: true },
      ...FULL_AI_LINKS,
    ],
  },
  {
    label: "My AI Chatter",
    chatterOptIn: true,
    children: [
      { label: "Auto-reply", href: "/growth/auto-reply", hidden: true },
    ],
  },
]);

export const COMMON_NAV_DATA: NavNodeData[] = [
  {
    label: "Creators",
    children: [
      { label: "Manage creators", href: "/creators", chatterHidden: true },
      { label: "Custom proxy", href: "/creators/proxy", chatterHidden: true },
      { label: "Leak tracker", href: "/creators/leaks", flag: "leak_tracker", flagIncludesPermission: true },
    ],
  },
  {
    label: "Employees",
    chatterHidden: true,
    children: [
      { label: "Manage employees", href: "/employees" },
      { label: "Shift schedule", href: "/employees/shifts" },
    ],
  },
];

export const BUILT_PAGES_DATA: NavLinkData[] = [
  { label: "Scripts", href: "/growth/scripts" },
  { label: "Messages Pro", href: "/messages-pro", popout: true },
  { label: "Vault Pro", href: "/growth/vault-pro", chatterHidden: true },
];

export const FANSLY_PAGES = [
  { label: "Homepage", href: "/fansly-manager/home", of: "/of-manager/home" },
  { label: "Profile", href: "/fansly-manager/profile", of: "/of-manager/profile" },
  { label: "Subscriptions", href: "/fansly-manager/subscriptions", of: "/of-manager/collections" },
  { label: "Media Vault", href: "/fansly-manager/vault", of: "/of-manager/vault" },
  { label: "Scheduled Posts", href: "/fansly-manager/scheduled", of: "/of-manager/queue" },
  { label: "Lists", href: "/fansly-manager/lists", of: "/of-manager/collections" },
  { label: "Bookmarks", href: "/fansly-manager/bookmarks", of: "/of-manager/collections/bookmarks/all" },
  { label: "Messages", href: "/fansly-manager/messages", of: "/of-manager/messages" },
  { label: "Notifications", href: "/fansly-manager/notifications", of: "/of-manager/notifications" },
  { label: "Creator Dashboard", href: "/fansly-manager/creator", of: "/analytics/creator-reports" },
  { label: "Earning Statistics", href: "/fansly-manager/earning-statistics", of: "/analytics/creator-reports" },
  { label: "Profile Statistics", href: "/fansly-manager/statistics", of: "/of-manager/statistics" },
  { label: "Tracking Links", href: "/fansly-manager/tracking-links", of: "/of-manager/statistics" },
  { label: "Settings", href: "/fansly-manager/settings", of: "/of-manager/settings" },
] as const;

export const AUTOMATION_PAGES = [
  "/full-ai-chatter", "/growth/auto-mass", "/growth/auto-post", "/growth/auto-story", "/growth/auto-funnel", "/growth/gen-info",
] as const;

const FANVUE_BASE = "/fanvue-manager";

export const FANVUE_PAGES = [
  { label: "Fanvue messages", href: "/fanvue-manager/messages", of: "/of-manager/messages" },
  { label: "Fanvue vault", href: "/fanvue-manager/vault", of: "/of-manager/vault" },
  { label: "Fanvue lists", href: "/fanvue-manager/lists", of: "/of-manager/collections" },
  { label: "Fanvue insights", href: "/fanvue-manager/insights", of: "/of-manager/statistics" },
  { label: "Fanvue queue", href: "/fanvue-manager/queue", of: "/of-manager/queue" },
  { label: "Fanvue notifications", href: "/fanvue-manager/notifications", of: "/of-manager/notifications" },
  { label: "Fanvue tracking links", href: "/fanvue-manager/tracking-links", of: "/growth/tracking-links" },
] as const;

export const FANVUE_ENTRIES_DATA: NavLinkData[] = [
  { label: "Home", href: `${FANVUE_BASE}/home`, flag: "fanvue_manager", permission: "/of-manager/home", control: "nav#/home" },
  { label: "Profile", href: `${FANVUE_BASE}/profile`, flag: "fanvue_manager", permission: "/of-manager/profile", control: "nav#/{username}" },
  { label: "Create", href: `${FANVUE_BASE}/create`, flag: "fanvue_manager", permission: "/of-manager/new-post", control: "nav#/create" },
  { label: "Messages", href: `${FANVUE_BASE}/messages`, flag: "fanvue_manager", permission: "/fanvue-manager/messages", control: "nav#/messages" },
  { label: "Insights", href: `${FANVUE_BASE}/insights`, flag: "fanvue_manager", permission: "/fanvue-manager/insights", control: "nav#/insights" },
  { label: "Vault", href: `${FANVUE_BASE}/vault`, flag: "fanvue_manager", permission: "/fanvue-manager/vault", control: "nav#/vault" },
  { label: "Queue", href: `${FANVUE_BASE}/queue`, flag: "fanvue_manager", permission: "/fanvue-manager/queue", control: "nav#/queue" },
  { label: "Mass messages", href: `${FANVUE_BASE}/mass-messages`, flag: "fanvue_manager", permission: "/of-manager/messages", control: "nav#/mass-messages" },
  { label: "Lists", href: `${FANVUE_BASE}/lists`, flag: "fanvue_manager", permission: "/fanvue-manager/lists", control: "nav#/lists" },
  { label: "Notifications", href: `${FANVUE_BASE}/notifications/all`, flag: "fanvue_manager", permission: "/fanvue-manager/notifications", control: "nav#/notifications/{type}" },
  { label: "Tracking links", href: `${FANVUE_BASE}/tracking-links`, flag: "fanvue_manager", permission: "/fanvue-manager/tracking-links", control: "nav#/tracking-links" },
  { label: "Earnings", href: `${FANVUE_BASE}/settings/payouts/earnings-and-payouts`, flag: "fanvue_manager", permission: "/of-manager/statements", control: "nav#/settings/payouts/earnings-and-payouts" },
  { label: "Settings", href: `${FANVUE_BASE}/settings`, flag: "fanvue_manager", permission: "/of-manager/settings", control: "nav#/settings" },
  { label: "My AI", href: `${FANVUE_BASE}/my-ai`, flag: "fanvue_manager", permission: "/of-manager/messages", control: "nav#/my-ai" },
  { label: "My Automations", href: `${FANVUE_BASE}/automations`, flag: "fanvue_manager", anyOf: AUTOMATION_PAGES, control: "nav#/automations" },
];

export const PRIVACY_PAGES = [
  { label: "Homepage", href: "/privacy-manager/home", of: "/of-manager/home" },
  { label: "Profile", href: "/privacy-manager/profile", of: "/of-manager/profile" },
  { label: "Messages", href: "/privacy-manager/chat", of: "/of-manager/messages" },
  { label: "Statements", href: "/privacy-manager/myprivacy", of: "/of-manager/statements" },
  { label: "Bank", href: "/privacy-manager/banco", of: "/of-manager/bank" },
  { label: "Media Vault", href: "/privacy-manager/vault", of: "/of-manager/vault" },
  { label: "Collections", href: "/privacy-manager/colecoes", of: "/of-manager/collections" },
  { label: "Scheduled Posts", href: "/privacy-manager/agendado", of: "/of-manager/queue" },
  { label: "Notifications", href: "/privacy-manager/creator-hub", of: "/of-manager/notifications" },
  { label: "Followers", href: "/privacy-manager/follow", of: "/of-manager/collections" },
  { label: "Settings", href: "/privacy-manager/settings", of: "/of-manager/settings" },
] as const;

const LOYALFANS_ENTRIES: readonly (readonly [label: string, id: string, permission: string])[] = [
  ["Home", "home", "/of-manager/home"],
  ["Messages", "messages", "/of-manager/messages"],
  ["Media Cloud", "home/state-media-cloud", "/of-manager/vault"],
  ["Mass message statistics", "mass-message-statistics", "/of-manager/statistics"],
  ["Schedule", "schedule", "/of-manager/queue"],
  ["Fans", "fans", "/of-manager/collections"],
  ["Manage labels", "manage-labels", "/of-manager/profile"],
  ["Analytics", "analytics", "/of-manager/statistics"],
  ["Promotional campaigns", "subscription-discounts", "/growth/profile-promotion"],
  ["Video store", "store", "/of-manager/vault"],
  ["Image store", "image-store", "/of-manager/vault"],
  ["Audio store", "audio-store", "/of-manager/vault"],
  ["Referrals", "referrals", "/of-manager/statements"],
  ["Settings", "settings", "/of-manager/settings"],
  ["Earnings", "settings/earnings", "/of-manager/statements"],
];

export const LOYALFANS_MANAGER_LINKS: NavLinkData[] = LOYALFANS_ENTRIES.map(([label, id, permission]) => ({
  label, href: `/loyalfans-manager/${id}`, flag: "loyalfans_manager", permission,
  ...(permission === "/growth/profile-promotion" && { chatterHidden: true }),
}));

export interface ManagerNavData {
  group: string;
  tab: string;
  pages: readonly { label: string; href: string; of: string }[];
  links: NavLinkData[];
  fullAi?: boolean;
  builtPages?: readonly string[];
}

const pageLinks = (p: ManagerPlatform, pages: readonly { label: string; href: string }[]): NavLinkData[] =>
  pages.map(({ label, href }) => ({ label, href, flag: managerFlag(p) }));

export const MANAGER_NAV_DATA = {
  fansly: { group: "Fansly Manager", tab: "Fansly", pages: FANSLY_PAGES, links: pageLinks("fansly", FANSLY_PAGES), fullAi: true },
  fanvue: { group: "Fanvue Manager", tab: "Fanvue", pages: FANVUE_PAGES, links: FANVUE_ENTRIES_DATA },
  loyalfans: { group: "LoyalFans Manager", tab: "LoyalFans", pages: [], links: LOYALFANS_MANAGER_LINKS, builtPages: ["/messages-pro"] },
  privacy: { group: "Privacy Manager", tab: "Privacy", pages: PRIVACY_PAGES, links: pageLinks("privacy", PRIVACY_PAGES), fullAi: true },
} as const satisfies Record<ManagerPlatform, ManagerNavData>;

export const MANAGER_NAVS = MANAGER_PLATFORMS.map((p) => MANAGER_NAV_DATA[p]);

export const MANAGER_PAGES = MANAGER_NAVS.flatMap((m): ManagerNavData["pages"] => m.pages);

const LOYALFANS_UNLISTED: readonly (readonly [permission: string, ids: readonly string[]])[] = [
  ["/of-manager/home", ["hashtags", "media-feed", "creators", "top", "search", "tutorials"]],
  ["/of-manager/messages", ["home/state-mass-message"]],
  ["/of-manager/profile", ["profile", "photo-gallery", "public-profile", "post", "media-kit"]],
  ["/of-manager/queue", ["scheduled-posts"]],
  ["/of-manager/notifications", ["notifications"]],
  ["/of-manager/vault", ["video-store"]],
  ["/of-manager/streaming", ["broadcast", "live-recorded-videos"]],
  ["/of-manager/statements", ["payout", "analytics/referrals"]],
  ["/of-manager/bank", ["settings/earnings/payout-method", "settings/forms"]],
  ["/growth/tracking-links", ["tracking-links"]],
  ["/growth/profile-promotion", ["tube-marketing", "my-shout-outs"]],
];

export const SIDEBAR_DATA: NavNodeData[] = [...ONLYFANS_NAV_DATA, { divider: true }, ...COMMON_NAV_DATA];

export const SIDEBAR_FOOTER_DATA: NavLinkData[] = [
  { label: "Settings", href: "/settings" },
  { label: "Help center", href: "/help-center" },
];

export const SETTINGS_TABS_DATA: NavLinkData[] = [
  { label: "Your Account", href: "/settings/account", chatterHidden: true },
  { label: "Your Preferences", href: "/settings/preferences", chatterHidden: true },
  { label: "Security (organization)", href: "/settings/security-org", chatterHidden: true },
  { label: "Security (personal)", href: "/settings/security-personal" },
  { label: "Billing", href: "/settings/billing" },
  { label: "Role Settings", href: "/settings/roles", chatterHidden: true },
  { label: "Sales Settings", href: "/settings/sales", chatterHidden: true },
  { label: "Time tracking", href: "/settings/time-tracking", chatterHidden: true },
  { label: "Messaging settings", href: "/settings/messaging", chatterHidden: true },
  { label: "Co-creator tag", href: "/settings/cotag", chatterHidden: true },
  { label: "OnlyFans consent", href: "/settings/consent", chatterHidden: true },
  { label: "OF Manager writes", href: "/settings/ofm-writes", chatterHidden: true },
  { label: "AI keys", href: "/settings/ai-keys", chatterHidden: true },
  { label: "Audit log", href: "/settings/audit", chatterHidden: true },
  { label: "Backup", href: "/settings/backup", chatterHidden: true },
  { label: `About ${BRAND_NAME}`, href: "/settings/about" },
  { label: "System", href: "/settings/system", masterOnly: true },
];

const ALL_DATA_LINKS: NavLinkData[] = (() => {
  const nodes: NavNodeData[] = [
    ...SIDEBAR_DATA,
    ...MANAGER_NAVS.flatMap((m) => m.links),
    ...BUILT_PAGES_DATA,
    FULL_AI_GROUP_DATA,
  ];
  const links: NavLinkData[] = [];
  const seen = new Set<string>();
  for (const n of nodes) {
    for (const l of isDivider(n) ? [] : isGroup(n) ? n.children : [n]) {
      if (seen.has(l.href)) continue;
      seen.add(l.href);
      links.push(l);
    }
  }
  return [...links, ...SIDEBAR_FOOTER_DATA, ...SETTINGS_TABS_DATA];
})();

export function isPermissionPage(l: NavLinkData): boolean {
  return !l.permission;
}

export const PERMISSION_PAGES: ReadonlySet<string> = new Set([
  ...SIDEBAR_DATA.flatMap((n) =>
    isDivider(n) ? [] : (isGroup(n) ? n.children : [n]).filter(isPermissionPage).map((l) => l.href),
  ),
  ...MANAGER_PAGES.map((p) => p.href),
]);

const PERMISSION_OF: ReadonlyMap<string, string> = new Map([
  ...ALL_DATA_LINKS.flatMap((l) => (l.permission ? [[l.href, l.permission] as const] : [])),
  ["/privacy-manager/settings/refer", "/privacy-manager/myprivacy"],
  ...LOYALFANS_UNLISTED.flatMap(([permission, ids]) => ids.map((id) => [`/loyalfans-manager/${id}`, permission] as const)),
]);

const decodedPath = (pathname: string): string => {
  try {
    return decodeURIComponent(pathname);
  } catch {
    return pathname;
  }
};

const aliasCovers = (href: string, pathname: string): boolean =>
  pathname.startsWith(`${href}/`) || (href.includes("/state-") && pathname.startsWith(`${href}-`));

const FLAG_PAGES: ReadonlySet<string> = new Set(
  SIDEBAR_DATA.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n]))
    .flatMap((l) => (l.flagIncludesPermission ? [l.href] : [])),
);

export const CHATTER_OPT_IN_PAGES: ReadonlySet<string> = new Set(
  SIDEBAR_DATA.flatMap((n) => (isGroup(n) && n.chatterOptIn ? n.children.filter((c) => !c.notOptIn).map((c) => c.href) : [])),
);

export function sessionGrantedPages(
  chatterOnly: boolean,
  permissions: { pages?: string[] | null; opt_in?: string[] } | undefined,
): Set<string> | null {
  const pages = permissions?.pages;
  if (!chatterOnly) return pages ? new Set(pages) : null;
  const open = new Set(pages ?? PERMISSION_PAGES);
  for (const href of CHATTER_OPT_IN_PAGES) open.delete(href);
  for (const href of permissions?.opt_in ?? []) if (CHATTER_OPT_IN_PAGES.has(href)) open.add(href);
  return open;
}

function findDataLink(href: string): NavLinkData | undefined {
  return ALL_DATA_LINKS.find((l) => l.href === href);
}

export function findNavLabel(href: string): string | undefined {
  return findDataLink(href)?.label;
}

function keep(
  n: { chatterHidden?: boolean; masterOnly?: boolean; href?: string; flag?: FeatureFlag; permission?: string; tabOf?: string; anyOf?: readonly string[] },
  f: NavFilter,
): boolean {
  if (n.tabOf && (!f.grantedPages || f.grantedPages.has(n.tabOf))) return false;
  if (n.masterOnly && (!f.master || f.chatterOnly)) return false;
  if (n.flag && !f.flags?.[n.flag]) return false;
  if (n.anyOf && !n.anyOf.some((h) => { const l = findDataLink(h); return !!l && keep(l, f); })) return false;
  if (n.chatterHidden && f.chatterOnly) return false;
  if (f.chatterOnly && n.href && CHATTER_OPT_IN_PAGES.has(n.href) && !f.grantedPages?.has(n.href)) return false;
  if (n.href && FLAG_PAGES.has(n.href)) return true;
  const page = n.permission ?? n.href;
  if (f.grantedPages && page && PERMISSION_PAGES.has(page) && !f.grantedPages.has(page)) return false;
  return true;
}

export function deniedPage(rawPathname: string, grantedPages: Set<string> | null): string | null {
  if (!grantedPages) return null;
  const pathname = decodedPath(rawPathname);
  const alias = PERMISSION_OF.get(pathname)
    ?? [...PERMISSION_OF].filter(([href]) => aliasCovers(href, pathname)).sort(([a], [b]) => b.length - a.length)[0]?.[1];
  if (alias) return grantedPages.has(alias) ? null : alias;
  let page: string | null = null;
  for (const href of PERMISSION_PAGES) {
    const hit = href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
    if (hit && (!page || href.length > page.length)) page = href;
  }
  if (!page && pathname.startsWith("/privacy-manager/")) return "/privacy-manager";
  if (!page && pathname.startsWith("/loyalfans-manager/")) return "/loyalfans-manager";
  return page && !grantedPages.has(page) && !FLAG_PAGES.has(page) ? page : null;
}

export function visibleLinks<L extends NavLinkData>(links: L[], f: NavFilter): L[] {
  return links.filter((l) => keep(l, f));
}

export function visibleSidebar<N extends NavNodeData>(nodes: N[], f: NavFilter): N[] {
  const out: N[] = [];
  for (const n of nodes) {
    if (isDivider(n)) {
      out.push(n);
    } else if (isGroup(n)) {
      if (!keep(n, f)) continue;
      const children = visibleLinks(n.children, f);
      if (children.length > 0) out.push({ ...n, children } as N);
    } else if (keep(n, f)) {
      out.push(n);
    }
  }
  return out;
}
