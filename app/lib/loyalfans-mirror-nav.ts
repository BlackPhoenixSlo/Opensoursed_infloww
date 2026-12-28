import { LOYALFANS_MIRROR_PAGES } from "@/lib/loyalfans-mirror-pages";
import { LOYALFANS_MANAGER_LINKS, visibleLinks, type NavFilter, type NavLinkData } from "@/lib/navData";

export type MirrorTable = Record<string, string>;

export const LOYALFANS_MANAGER = "/loyalfans-manager";

export const LOYALFANS_REDIRECTS: Readonly<Record<string, string>> = { settings: "settings/profile" };

export function loyalfansMenu(table: MirrorTable = LOYALFANS_MIRROR_PAGES): NavLinkData[] {
  return LOYALFANS_MANAGER_LINKS.filter(({ href }) => {
    const id = href.slice(LOYALFANS_MANAGER.length + 1);
    return Object.hasOwn(table, LOYALFANS_REDIRECTS[id] ?? id);
  });
}

export function firstLoyalfansPage(f: NavFilter, table?: MirrorTable): string | null {
  return visibleLinks(loyalfansMenu(table), f)[0]?.href ?? null;
}
