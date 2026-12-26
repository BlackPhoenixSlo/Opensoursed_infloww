import { readFileSync, writeFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

import { permissionTabs } from "@/components/settings/permissionEditorState";
import { MANAGER_PLATFORMS } from "@/lib/featureFlags";
import { MANAGER_NAV_DATA } from "@/lib/navData";
import { PLATFORMS } from "@/lib/platformTable";
import { DEFAULT_NOTIF_SETTINGS } from "@/lib/notifSettings";
import { allNavLinks, firstPage, isDivider, isGroup, PERMISSION_PAGES, PLATFORM_NAV, sidebarFor, type NavLink, type NavNode } from "@/lib/nav";
import { withBuiltIns } from "@/lib/roles";

const FIXTURE = new URL("./__fixtures__/nav-platforms.json", import.meta.url);

const iconName = (i: unknown) => (i as { displayName?: string } | undefined)?.displayName ?? (i ? "?" : undefined);
const link = ({ icon, ...l }: NavLink) => ({ ...l, icon: iconName(icon) });
const node = (n: NavNode) =>
  isDivider(n) ? n : isGroup(n) ? { ...n, icon: iconName(n.icon), children: n.children.map(link) } : link(n);

function pin() {
  return JSON.parse(JSON.stringify({
    platformNav: Object.fromEntries(Object.entries(PLATFORM_NAV).map(([k, v]) => [k, v.map(node)])),
    sidebarFor: Object.fromEntries(PLATFORMS.map((p) => [p.key, sidebarFor(p.key).map(node)])),
    firstPage: Object.fromEntries(PLATFORMS.map((p) => [p.key, firstPage(p.key)])),
    allNavLinks: allNavLinks().filter((l) => !l.href.startsWith("/settings/")).map(link),
    permissionPages: [...PERMISSION_PAGES],
    roles: withBuiltIns([]),
    permissionTabs: permissionTabs(),
    notifPlatforms: DEFAULT_NOTIF_SETTINGS.platforms,
  }));
}

describe("platform nav from the platform table", () => {
  it("draws one sidebar per PLATFORMS row; each manager group is its MANAGER_NAV_DATA entry", () => {
    expect(Object.keys(PLATFORM_NAV)).toEqual(PLATFORMS.map((p) => p.key));
    for (const p of MANAGER_PLATFORMS) {
      const [group] = PLATFORM_NAV[p];
      const m = MANAGER_NAV_DATA[p];
      expect(isGroup(group) && group.label, p).toBe(m.group);
      expect(isGroup(group) && group.children.every((c) => m.links.some((l) => l.href === c.href)), p).toBe(true);
    }
  });

  it("renders sidebars, links, role pages and permission tabs as pinned", () => {
    if (process.env.WRITE_PIN) writeFileSync(FIXTURE, JSON.stringify(pin(), null, 1));
    expect(pin()).toEqual(JSON.parse(readFileSync(FIXTURE, "utf8")));
  });
});
