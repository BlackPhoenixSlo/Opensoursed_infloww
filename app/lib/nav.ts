import {
  AlarmClockCheck,
  AtSign,
  Bot,
  CalendarClock,
  ChartColumn,
  Database,
  Download,
  FileCheck,
  PenLine,
  Heart,
  HeartHandshake,
  History,
  Images,
  Info,
  KeyRound,
  Leaf,
  MessageCircle,
  MessagesSquare,
  RectangleEllipsis,
  ScrollText,
  ServerCog,
  ShieldCheck,
  User,
  Users,
  type LucideIcon,
} from "lucide-react";
import {
  BarChart10Line,
  EmployeeLine,
  Grid01Line,
  HelpCircleLine,
  LineChartUp04Line,
  MessagesProLine,
  OnlyfansLine,
  Settings04Line,
  SwitchHorizontal01Line,
  UserSquareLine,
} from "@/components/shell/inflowwIcons";
import { MANAGER_PLATFORMS, type ManagerPlatform } from "@/lib/featureFlags";
import { fanvueControl, greyOf, type ControlId, type ControlStatus } from "@/lib/fanvueControls";
import { loyalfansMenu } from "@/lib/loyalfans-mirror-nav";
import { DEFAULT_PLATFORM, PLATFORMS, platformRow, type Platform } from "@/lib/platformTable";
import { isLoyalfansPath } from "@/lib/popoutRoute";
import {
  AUTOMATION_PAGES,
  BUILT_PAGES_DATA,
  CHATTER_OPT_IN_PAGES,
  COMMON_NAV_DATA,
  FANSLY_PAGES,
  FANVUE_PAGES,
  FULL_AI_LINKS,
  MANAGER_NAV_DATA,
  ONLYFANS_NAV_DATA,
  PERMISSION_PAGES,
  PRIVACY_PAGES,
  SETTINGS_TABS_DATA,
  SIDEBAR_FOOTER_DATA,
  deniedPage,
  isDivider,
  isGroup,
  isPermissionPage,
  sessionGrantedPages,
  visibleLinks,
  visibleSidebar,
  type NavDivider,
  type NavFilter,
  type NavGroupData,
  type ManagerNavData,
  type NavLinkData,
  type NavNodeData,
} from "@/lib/navData";

export {
  AUTOMATION_PAGES,
  CHATTER_OPT_IN_PAGES,
  FANSLY_PAGES,
  FANVUE_PAGES,
  FULL_AI_LINKS,
  PERMISSION_PAGES,
  PRIVACY_PAGES,
  deniedPage,
  isDivider,
  isGroup,
  isPermissionPage,
  sessionGrantedPages,
  visibleLinks,
  visibleSidebar,
  type NavDivider,
  type NavFilter,
};

export {
  fanDeepLinkHref, hasCreatorColumn, isFanvuePath, isLoyalfansPath, isPopoutRoute, onPopoutClick, openPopout,
  POPOUT_FEATURES, POPOUT_WINDOW, rendersAlone,
} from "@/lib/popoutRoute";

export interface NavLink extends NavLinkData {
  icon?: LucideIcon;
}

export interface NavGroup extends NavGroupData<NavLink> {
  icon: LucideIcon;
}

export type NavNode = NavLink | NavGroup | NavDivider;

const LINK_ICONS: Partial<Record<string, LucideIcon>> = {
  "/": Grid01Line,
  "/messages-pro": MessagesProLine,
  "/growth/vault-pro": Images,
  "/settings": Settings04Line,
  "/help-center": HelpCircleLine,
  "/settings/account": User,
  "/settings/preferences": Heart,
  "/settings/security-org": ShieldCheck,
  "/settings/security-personal": RectangleEllipsis,
  "/settings/billing": Database,
  "/settings/roles": Users,
  "/settings/sales": ChartColumn,
  "/settings/time-tracking": AlarmClockCheck,
  "/settings/messaging": MessageCircle,
  "/settings/cotag": AtSign,
  "/settings/consent": FileCheck,
  "/settings/ofm-writes": PenLine,
  "/settings/ai-keys": KeyRound,
  "/settings/audit": History,
  "/settings/backup": Download,
  "/settings/about": Info,
  "/settings/system": ServerCog,
};

const BUILT_ICONS: Partial<Record<string, LucideIcon>> = {
  "/growth/scripts": ScrollText,
  "/messages-pro": MessagesSquare,
  "/growth/vault-pro": Images,
};

const GROUP_ICONS: Partial<Record<string, LucideIcon>> = {
  "OF Manager": OnlyfansLine,
  Analytics: BarChart10Line,
  Growth: LineChartUp04Line,
  "Share for Share": SwitchHorizontal01Line,
  "My Automations": CalendarClock,
  "My AI Chatter": Bot,
  Creators: UserSquareLine,
  Employees: EmployeeLine,
};

function withIcons(nodes: NavNodeData[]): NavNode[] {
  return nodes.map((n): NavNode => {
    if (isDivider(n)) return n;
    if (isGroup(n)) return { ...n, icon: GROUP_ICONS[n.label] ?? CalendarClock };
    const icon = LINK_ICONS[n.href];
    return icon ? { ...n, icon } : { ...n };
  });
}

const FULL_AI_GROUP: NavGroup = { label: "My Automations", icon: CalendarClock, chatterOptIn: true, children: FULL_AI_LINKS };

export const ONLYFANS_NAV: NavNode[] = withIcons(ONLYFANS_NAV_DATA);

const COMMON_NAV: NavNode[] = withIcons(COMMON_NAV_DATA);

const BUILT_PAGES: NavNode[] = BUILT_PAGES_DATA.map((l) => ({ ...l, icon: BUILT_ICONS[l.href] }));

export function withControls(links: NavLink[], resolve: (id: ControlId) => ControlStatus = fanvueControl): NavLink[] {
  return links.flatMap((l) => {
    if (!l.control) return [l];
    const st = resolve(l.control);
    if (st.status === "hidden") return [];
    const greyed = greyOf(st);
    return [greyed ? { ...l, greyed } : l];
  });
}

const MANAGER_ICON: Record<ManagerPlatform, LucideIcon> = { fansly: Heart, fanvue: Leaf, loyalfans: HeartHandshake, privacy: ShieldCheck };

const MANAGER_LINKS: Partial<Record<ManagerPlatform, NavLinkData[]>> = { loyalfans: loyalfansMenu() };

const managerGroup = (p: ManagerPlatform): NavGroup => {
  const { group, links }: ManagerNavData = MANAGER_NAV_DATA[p];
  return { label: group, icon: MANAGER_ICON[p], children: withControls(MANAGER_LINKS[p] ?? links) };
};

export const MANAGER_GROUP = Object.fromEntries(MANAGER_PLATFORMS.map((p) => [p, managerGroup(p)])) as Record<ManagerPlatform, NavGroup>;

const managerNav = (p: ManagerPlatform): NavNode[] => {
  const { fullAi, builtPages }: ManagerNavData = MANAGER_NAV_DATA[p];
  const built = BUILT_PAGES.filter((n) => !builtPages || ("href" in n && builtPages.includes(n.href)));
  return [MANAGER_GROUP[p], ...built, ...(fullAi ? [FULL_AI_GROUP] : [])];
};

export const PLATFORM_NAV = Object.fromEntries(
  PLATFORMS.map((p) => [p.key, p.key === DEFAULT_PLATFORM ? ONLYFANS_NAV : managerNav(p.key as ManagerPlatform)])) as Record<Platform, NavNode[]>;

export const FANSLY_NAV = PLATFORM_NAV.fansly;
export const FANVUE_NAV = PLATFORM_NAV.fanvue;
export const LOYALFANS_NAV = PLATFORM_NAV.loyalfans;
export const PRIVACY_NAV = PLATFORM_NAV.privacy;

export const SIDEBAR: NavNode[] = [...ONLYFANS_NAV, { divider: true }, ...COMMON_NAV];

const navHrefs = (nodes: NavNode[]): string[] =>
  nodes.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children.map((c) => c.href) : [n.href]));

const under = (pathname: string, href: string) =>
  href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);

export function sidebarFor(platform: Platform, pathname = ""): NavNode[] {
  const owner = PLATFORMS.find((p) => p.managerPath && under(pathname, p.managerPath))?.key ?? platform;
  return owner === DEFAULT_PLATFORM ? SIDEBAR : [...PLATFORM_NAV[owner], { divider: true }, ...COMMON_NAV];
}

export function isPlatformPage(platform: Platform, pathname: string): boolean {
  if (isLoyalfansPath(pathname)) return PLATFORM_NAV[platform] === LOYALFANS_NAV;
  return navHrefs(PLATFORM_NAV[platform]).some((h) => under(pathname, h));
}

export function platformOfPath(pathname: string): Platform | null {
  const owners = (Object.keys(PLATFORM_NAV) as Platform[]).filter((p) => isPlatformPage(p, pathname));
  return owners.length === 1 ? owners[0] : null;
}

export function firstPage(platform: Platform): string {
  const { managerPath } = platformRow(platform);
  if (managerPath) return `${managerPath}/home`;
  const links = sidebarFor(platform).flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n]));
  return (links.find((l) => !l.popout && !l.flag) ?? links[0]).href;
}

export const SIDEBAR_FOOTER: NavLink[] = SIDEBAR_FOOTER_DATA.map((l) => ({ ...l, icon: LINK_ICONS[l.href] }));

export const SETTINGS_TABS: NavLink[] = SETTINGS_TABS_DATA.map((l) => ({ ...l, icon: LINK_ICONS[l.href] }));

export function sidebarHref(pathname: string, grantedPages: Set<string> | null = null): string {
  for (const n of SIDEBAR) {
    for (const l of isDivider(n) ? [] : isGroup(n) ? n.children : [n]) {
      if (!l.tabOf || (grantedPages && !grantedPages.has(l.tabOf))) continue;
      if (pathname === l.href || pathname.startsWith(`${l.href}/`)) return l.tabOf;
    }
  }
  return pathname;
}

export function drawnSidebar(nodes: NavNode[], f: NavFilter): NavNode[] {
  const shown = nodes.flatMap((n): NavNode[] =>
    isDivider(n) ? [n] : isGroup(n) ? [{ ...n, children: n.children.filter((c) => !c.hidden) }] : n.hidden ? [] : [n]);
  return visibleSidebar(shown, f);
}

export function allNavLinks(): NavLink[] {
  const links: NavLink[] = [];
  const seen = new Set<string>();
  for (const n of [...SIDEBAR, ...PLATFORMS.flatMap((p) => PLATFORM_NAV[p.key])]) {
    for (const l of isDivider(n) ? [] : isGroup(n) ? n.children : [n]) {
      if (seen.has(l.href)) continue;
      seen.add(l.href);
      links.push(l);
    }
  }
  return [...links, ...SIDEBAR_FOOTER, ...SETTINGS_TABS];
}

export function findNavLink(href: string): NavLink | undefined {
  return allNavLinks().find((l) => l.href === href);
}
