import type { MouseEvent } from "react";

import type { FeatureFlag, FeatureFlags } from "@/lib/appliedSettings";
import { BRAND_NAME } from "@/lib/brand";
import { NAV_LINK_SLOTS, POPOUT_MODE_ROUTES } from "@/lib/chatSlots";
import type { FanId } from "@/lib/fanId";
import type { ControlId } from "@/lib/fanvueControls";
import { inNativeShell } from "@/lib/nativeShell";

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
  { label: "Message pro", href: "/messages-pro", popout: true },
  { label: "Vault pro", href: "/growth/vault-pro", chatterHidden: true },
];

export const FANSLY_MANAGER_LINKS: NavLinkData[] = [
  { label: "Homepage", href: "/fansly-manager/home", flag: "fansly_manager", permission: "/of-manager/home" },
  { label: "Profile", href: "/fansly-manager/profile", flag: "fansly_manager", permission: "/of-manager/profile" },
  { label: "Subscriptions", href: "/fansly-manager/subscriptions", flag: "fansly_manager", permission: "/of-manager/collections" },
  { label: "Media Vault", href: "/fansly-manager/vault", flag: "fansly_manager", permission: "/of-manager/vault" },
  { label: "Scheduled Posts", href: "/fansly-manager/scheduled", flag: "fansly_manager", permission: "/of-manager/queue" },
  { label: "Lists", href: "/fansly-manager/lists", flag: "fansly_manager", permission: "/of-manager/collections" },
  { label: "Bookmarks", href: "/fansly-manager/bookmarks", flag: "fansly_manager", permission: "/of-manager/collections/bookmarks/all" },
  { label: "Messages", href: "/fansly-manager/messages", flag: "fansly_manager", permission: "/of-manager/messages" },
  { label: "Notifications", href: "/fansly-manager/notifications", flag: "fansly_manager", permission: "/of-manager/notifications" },
  { label: "Creator Dashboard", href: "/fansly-manager/creator", flag: "fansly_manager", permission: "/of-manager/statistics" },
  { label: "Earning Statistics", href: "/fansly-manager/earning-statistics", flag: "fansly_manager", permission: "/analytics/creator-reports" },
  { label: "Profile Statistics", href: "/fansly-manager/statistics", flag: "fansly_manager", permission: "/of-manager/statistics" },
  { label: "Tracking Links", href: "/fansly-manager/tracking-links", flag: "fansly_manager", permission: "/of-manager/statistics" },
  { label: "Settings", href: "/fansly-manager/settings", flag: "fansly_manager", permission: "/of-manager/settings" },
];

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

export const isFanvuePath = (pathname: string): boolean =>
  pathname === FANVUE_BASE || pathname.startsWith(`${FANVUE_BASE}/`);

export const PRIVACY_MANAGER_LINKS: NavLinkData[] = [
  { label: "Homepage", href: "/privacy-manager/home", flag: "privacy_manager", permission: "/of-manager/home" },
  { label: "Profile", href: "/privacy-manager/profile", flag: "privacy_manager", permission: "/of-manager/profile" },
  { label: "Messages", href: "/privacy-manager/chat", flag: "privacy_manager", permission: "/of-manager/messages" },
  { label: "Statements", href: "/privacy-manager/myprivacy", flag: "privacy_manager", permission: "/of-manager/statements" },
  { label: "Bank", href: "/privacy-manager/banco", flag: "privacy_manager", permission: "/of-manager/bank" },
  { label: "Media Vault", href: "/privacy-manager/vault", flag: "privacy_manager", permission: "/of-manager/vault" },
  { label: "Collections", href: "/privacy-manager/colecoes", flag: "privacy_manager", permission: "/of-manager/collections" },
  { label: "Scheduled Posts", href: "/privacy-manager/agendado", flag: "privacy_manager", permission: "/of-manager/queue" },
  { label: "Notifications", href: "/privacy-manager/creator-hub", flag: "privacy_manager", permission: "/of-manager/notifications" },
  { label: "Followers", href: "/privacy-manager/follow", flag: "privacy_manager", permission: "/of-manager/collections" },
  { label: "Settings", href: "/privacy-manager/settings", flag: "privacy_manager", permission: "/of-manager/settings" },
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
  { label: `About ${BRAND_NAME}`, href: "/settings/about" },
  { label: "System", href: "/settings/system", masterOnly: true },
];

const ALL_DATA_LINKS: NavLinkData[] = (() => {
  const nodes: NavNodeData[] = [
    ...SIDEBAR_DATA,
    ...FANSLY_MANAGER_LINKS,
    ...FANVUE_ENTRIES_DATA,
    ...PRIVACY_MANAGER_LINKS,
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
  ...FANVUE_PAGES.map((p) => p.href),
]);

const PERMISSION_OF: ReadonlyMap<string, string> = new Map([
  ...ALL_DATA_LINKS.flatMap((l) => (l.permission ? [[l.href, l.permission] as const] : [])),
  ["/privacy-manager/settings/refer", "/of-manager/statements"],
]);

const decodedPath = (pathname: string): string => {
  try {
    return decodeURIComponent(pathname);
  } catch {
    return pathname;
  }
};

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
    ?? [...PERMISSION_OF].filter(([href]) => pathname.startsWith(`${href}/`)).sort(([a], [b]) => b.length - a.length)[0]?.[1];
  if (alias) return grantedPages.has(alias) ? null : alias;
  if (pathname.startsWith("/privacy-manager/")) return "/privacy-manager";
  let page: string | null = null;
  for (const href of PERMISSION_PAGES) {
    const hit = href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
    if (hit && (!page || href.length > page.length)) page = href;
  }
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

export function fanDeepLinkHref(accountId: string, fanId: FanId): string {
  return `/messages-pro/${encodeURIComponent(accountId)}/${fanId}`;
}

export function isPopoutRoute(pathname: string): boolean {
  return ALL_DATA_LINKS.some((l) => l.popout && (pathname === l.href || pathname.startsWith(`${l.href}/`)));
}

export function rendersAlone(pathname: string, native: boolean): boolean {
  return !native && isPopoutRoute(pathname);
}

export function hasCreatorColumn(pathname: string): boolean {
  return pathname === "/of-manager" || pathname.startsWith("/of-manager/");
}

export const POPOUT_WINDOW = "messages-pro";
export const POPOUT_FEATURES = "popup,width=1470,height=915";
const POPOUT_RAISE_MS = 300;
let popoutRaiseTimer: number | undefined;

export function openPopout(href: string): void {
  window.clearTimeout(popoutRaiseTimer);
  const w = window.open("", POPOUT_WINDOW, POPOUT_FEATURES);
  let showing: string | null = null;
  let query = "";
  try {
    if (w) {
      showing = w.location.pathname;
      query = w.location.search;
    }
  } catch {}
  if (!w || showing === null) {
    window.open(href, POPOUT_WINDOW, POPOUT_FEATURES);
    return;
  }
  const elsewhere = href === "/messages-pro" ? POPOUT_MODE_ROUTES.has(showing) : `${showing}${query}` !== href;
  const wasOpen = isPopoutRoute(showing);
  if (!wasOpen || elsewhere) w.location.href = href;
  w.focus();
  if (wasOpen) popoutRaiseTimer = window.setTimeout(() => {
    popoutRaiseTimer = undefined;
    if (w.closed) {
      window.open(href, POPOUT_WINDOW, POPOUT_FEATURES);
      return;
    }
    try {
      if (w.document.hasFocus()) return;
    } catch {}
    if (window.fasttShell?.isDesktop === true) window.open(elsewhere ? href : `${showing}${query}`, "_blank");
    else if (elsewhere) {
      w.close();
      window.open(href, POPOUT_WINDOW, POPOUT_FEATURES);
    }
  }, POPOUT_RAISE_MS);
}

export function onPopoutClick(e: MouseEvent, href: string): void {
  if (inNativeShell() || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  openPopout(href);
}
