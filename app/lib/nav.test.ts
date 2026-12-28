import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Users } from "lucide-react";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));
const plan = vi.hoisted(() => ({ rows: [] as { id: string; via?: string }[] }));
vi.mock("@/lib/loyalfans-mirror-pages", async () => {
  const fs = await import("node:fs");
  plan.rows = JSON.parse(fs.readFileSync(`${__dirname}/../../fansly/capture/mirror_plan.loyalfans.json`, "utf8"));
  return { LOYALFANS_MIRROR_PAGES: Object.fromEntries(plan.rows.map((r) => [r.id, r.id])) };
});

import {
  AUTOMATION_PAGES,
  CHATTER_OPT_IN_PAGES,
  FANSLY_NAV,
  FANVUE_NAV,
  LOYALFANS_NAV,
  PERMISSION_PAGES,
  MANAGER_GROUP,
  PLATFORM_NAV,
  PRIVACY_NAV,
  SETTINGS_TABS,
  SIDEBAR,
  SIDEBAR_FOOTER,
  allNavLinks,
  deniedPage,
  drawnSidebar,
  findNavLink,
  firstPage,
  hasCreatorColumn,
  isDivider,
  isFanvuePath,
  withControls,
  isGroup,
  isPlatformPage,
  onPopoutClick,
  openPopout,
  platformOfPath,
  rendersAlone,
  sessionGrantedPages,
  sidebarFor,
  sidebarHref,
  visibleLinks,
  visibleSidebar,
  type NavLink,
  type NavNode,
} from "@/lib/nav";
import { controlReason, controlText, fanvueControl, type ControlId } from "@/lib/fanvueControls";
import { fanvueLookup } from "@/lib/fanvueManagerRoute";
import { NO_FLAGS } from "@/lib/featureFlags";
import { mirrorPageOfHref } from "@/lib/of-mirror-route";
import { PRIVACY_MIRROR_SECTIONS } from "@/lib/privacy-mirror-pages";
import { withFlags } from "@/test-support/flags";

const OWNER = { chatterOnly: false, grantedPages: null };

function outline(nodes: NavNode[]): string[] {
  return nodes.map((n) =>
    isDivider(n) ? "—" : isGroup(n) ? `${n.label}: ${n.children.map((c) => c.label).join(" / ")}` : n.label,
  );
}

describe("sidebar (docs/infloww-screens.md §1.1)", () => {
  it("has Infloww's items and sub-items verbatim, plus Vault Pro, My Automations and Full AI Chat", () => {
    expect(outline(drawnSidebar(SIDEBAR, OWNER))).toEqual([
      "Dashboard",
      "OF Manager: Home / Go live / New post / Notifications / Messages Basic / Vault / Queue / Collections / Bookmarks / Statements / Statistics / Bank / My profile / Release forms / OF settings",
      "Analytics: Creator reports / Employee reports / Fan reports / Chat export / Message dashboard",
      "Messages Pro",
      "Vault Pro",
      "Growth: Smart Messages / Smart lists / Auto-follow / Scripts / Profile promotion / Free trial links / Tracking links / Redirect links / Bio pages / Sensitive words",
      "Share for Share: Discover creators / Requests / S4S schedule / S4S settings",
      "My Automations: Auto Mass / Auto Post / Auto Story / Auto Funnel / Gen-Info / Welcome chat / Full AI Chat",
      "—",
      "Creators: Manage creators / Custom proxy",
      "Employees: Manage employees / Shift schedule",
    ]);
    expect(visibleLinks(SIDEBAR_FOOTER, OWNER).map((l) => l.label)).toEqual(["Settings", "Help center"]);
  });

  it("draws neither the My AI Chatter group nor Auto-reply or AI rules, yet keeps their gates (owner 11-15)", () => {
    const labels = (f: Parameters<typeof drawnSidebar>[1]) =>
      drawnSidebar(SIDEBAR, f).flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? [n.label, ...n.children.map((c) => c.label)] : [n.label]));
    const everything = { chatterOnly: true, grantedPages: new Set(PERMISSION_PAGES) };
    for (const f of [OWNER, everything]) {
      for (const gone of ["My AI Chatter", "Auto-reply", "AI rules"]) expect(labels(f)).not.toContain(gone);
      expect(labels(f)).toContain("Welcome chat");
    }
    for (const href of ["/growth/auto-reply", "/growth/get-to-know-fans", "/full-ai-chatter", "/ai-rules"]) {
      expect(PERMISSION_PAGES.has(href)).toBe(true);
      expect(findNavLink(href)).toBeDefined();
      expect(deniedPage(href, new Set(["/"]))).toBe(href);
      expect(deniedPage(href, new Set([href]))).toBeNull();
    }
    expect(CHATTER_OPT_IN_PAGES.has("/growth/auto-reply")).toBe(true);
    for (const href of ["/growth/get-to-know-fans", "/full-ai-chatter", "/ai-rules"]) expect(CHATTER_OPT_IN_PAGES.has(href)).toBe(false);
    expect(sidebarHref("/ai-rules")).toBe("/full-ai-chatter");
    expect(outline(drawnSidebar(SIDEBAR, { chatterOnly: false, grantedPages: new Set(["/ai-rules"]) }))).toEqual(["My Automations: AI rules", "—"]);
  });

  it("My Automations has the automation pages in the requested order; the hidden My AI Chatter group Auto-reply", () => {
    const group = (label: string) => {
      const g = visibleSidebar(SIDEBAR, OWNER).find((n) => isGroup(n) && n.label === label);
      return g && isGroup(g) && { optIn: g.chatterOptIn, children: g.children.map((c) => [c.label, c.href]) };
    };
    expect(group("My Automations")).toEqual({ optIn: true, children: [
      ["Auto Mass", "/growth/auto-mass"],
      ["Auto Post", "/growth/auto-post"],
      ["Auto Story", "/growth/auto-story"],
      ["Auto Funnel", "/growth/auto-funnel"],
      ["Gen-Info", "/growth/gen-info"],
      ["Welcome chat", "/growth/get-to-know-fans"],
      ["Full AI Chat", "/full-ai-chatter"],
    ] });
    expect(group("My AI Chatter")).toEqual({ optIn: true, children: [
      ["Auto-reply", "/growth/auto-reply"],
    ] });
  });

  it("Full AI Chat is an owner-only Permission page under My Automations, not opt-in", () => {
    expect(findNavLink("/full-ai-chatter")).toMatchObject({ label: "Full AI Chat", chatterHidden: true });
    expect(PERMISSION_PAGES.has("/full-ai-chatter")).toBe(true);
    expect(CHATTER_OPT_IN_PAGES.has("/full-ai-chatter")).toBe(false);
    expect(outline(visibleSidebar(SIDEBAR, { chatterOnly: true, grantedPages: null }))).not.toContain("Full AI Chat");
  });

  it("AI rules is an owner-only Permission page, Full AI Chat's tab, not opt-in", () => {
    expect(findNavLink("/ai-rules")).toMatchObject({ label: "AI rules", chatterHidden: true, tabOf: "/full-ai-chatter" });
    expect(PERMISSION_PAGES.has("/ai-rules")).toBe(true);
    expect(CHATTER_OPT_IN_PAGES.has("/ai-rules")).toBe(false);
  });

  it("shows an owner every Settings tab but the master's System tab", () => {
    expect(visibleLinks(SETTINGS_TABS, OWNER)).toHaveLength(16);
  });

  it("hides owner-only sections from a chatter-only session", () => {
    const labels = outline(visibleSidebar(SIDEBAR, { chatterOnly: true, grantedPages: null }));
    expect(labels).not.toContain("Creators: Manage creators / Custom proxy");
    expect(labels).toContain("My Automations: Welcome chat");
    expect(labels).toContain("Growth: Smart Messages / Scripts");
  });

  it("My Automations and My AI Chatter are opt-in for a chatter: only the pages an enforcing role grants", () => {
    expect([...CHATTER_OPT_IN_PAGES]).toEqual([
      "/growth/auto-mass", "/growth/auto-post", "/growth/auto-story",
      "/growth/auto-funnel", "/growth/gen-info", "/growth/auto-reply",
    ]);
    const automations = (chatterOnly: boolean, permissions?: { pages: string[] | null; opt_in?: string[] }) => {
      const lines = outline(visibleSidebar(SIDEBAR, {
        chatterOnly, grantedPages: sessionGrantedPages(chatterOnly, permissions),
      }));
      return ["My Automations", "My AI Chatter"].map((g) => lines.find((l) => l.startsWith(`${g}:`)) ?? "");
    };
    const onlyGtkf = ["My Automations: Welcome chat", ""];
    expect(automations(true, { pages: null, opt_in: [] })).toEqual(onlyGtkf);
    expect(automations(true, undefined)).toEqual(onlyGtkf);
    expect(automations(true, { pages: ["/growth/get-to-know-fans"], opt_in: [] })).toEqual(onlyGtkf);
    expect(automations(true, { pages: ["/messages-pro"], opt_in: [] })).toEqual(["", ""]);
    const ticked = ["/growth/auto-mass", "/growth/auto-reply"];
    expect(automations(true, { pages: ["/messages-pro", ...ticked], opt_in: ticked }))
      .toEqual(["My Automations: Auto Mass", "My AI Chatter: Auto-reply"]);
    expect(automations(true, { pages: ticked })).toEqual(["", ""]);
    expect(automations(true, { pages: ["/messages-pro"], opt_in: ["/growth/auto-mass"] }))
      .toEqual(["My Automations: Auto Mass", ""]);
    expect(automations(false, { pages: null })).toEqual([
      "My Automations: Auto Mass / Auto Post / Auto Story / Auto Funnel / Gen-Info / Welcome chat / Full AI Chat",
      "My AI Chatter: Auto-reply",
    ]);
    const off = sessionGrantedPages(true, { pages: null, opt_in: [] });
    expect(deniedPage("/growth/auto-mass", off)).toBe("/growth/auto-mass");
    expect(deniedPage("/growth/smart-messages", off)).toBeNull();
    expect(deniedPage("/growth/auto-mass", sessionGrantedPages(true, { pages: null, opt_in: ["/growth/auto-mass"] })))
      .toBeNull();
  });

  it("builds every Share for Share page, all four hidden from a chatter", () => {
    const g = SIDEBAR.find((n) => isGroup(n) && n.label === "Share for Share");
    const items = g && isGroup(g) ? g.children : [];
    expect(items.map((c) => c.href)).toEqual([
      "/share-for-share/discover-creators",
      "/share-for-share/requests",
      "/share-for-share/schedule",
      "/share-for-share/settings",
    ]);
    expect(items.filter((c) => !c.chatterHidden)).toEqual([]);
    const labels = outline(visibleSidebar(SIDEBAR, { chatterOnly: true, grantedPages: null }));
    expect(labels.some((l) => l.startsWith("Share for Share"))).toBe(false);
  });

  it("builds every OF Manager page (the OF mirror)", () => {
    const g = SIDEBAR.find((n) => isGroup(n) && n.label === "OF Manager");
    const items = g && isGroup(g) ? g.children : [];
    expect(items.map((c) => c.href).filter((h) => !mirrorPageOfHref(h))).toEqual([]);
  });

  it("builds every Settings tab, the six Blob tabs, Security (organization), Co-creator tag, OnlyFans consent, OF Manager writes, AI keys and the Audit log hidden from a Chatter", () => {
    expect(SETTINGS_TABS.filter((t) => t.chatterHidden).map((t) => t.href)).toEqual([
      "/settings/account",
      "/settings/preferences",
      "/settings/security-org",
      "/settings/roles",
      "/settings/sales",
      "/settings/time-tracking",
      "/settings/messaging",
      "/settings/cotag",
      "/settings/consent",
      "/settings/ofm-writes",
      "/settings/ai-keys",
      "/settings/audit",
      "/settings/backup",
    ]);
  });

  it("keeps Sales records last under Analytics as Employee reports' tab: a Permission page, never a sidebar entry", () => {
    const analytics = SIDEBAR.find((n) => isGroup(n) && n.label === "Analytics");
    const sales = analytics && isGroup(analytics) ? analytics.children.at(-1) : undefined;
    expect(sales).toEqual({
      label: "Sales records",
      href: "/analytics/sales-records",
      tabOf: "/analytics/employee-reports",
    });
    expect(PERMISSION_PAGES.has("/analytics/sales-records")).toBe(true);
    expect(visibleLinks([sales!], OWNER)).toEqual([]);
    expect(deniedPage("/analytics/sales-records", new Set(["/analytics/employee-reports"])))
      .toBe("/analytics/sales-records");
    expect(sidebarHref("/analytics/sales-records")).toBe("/analytics/employee-reports");
    expect(sidebarHref("/analytics/fan-reports")).toBe("/analytics/fan-reports");
  });

  it("shows Sales records as its own Analytics entry to a role granting it without Employee reports", () => {
    const grantedPages = new Set(["/analytics/sales-records"]);
    const f = { chatterOnly: false, grantedPages };
    const analytics = visibleSidebar(SIDEBAR, f).find((n) => isGroup(n) && n.label === "Analytics");
    expect(analytics && isGroup(analytics) ? analytics.children.map((c) => c.href) : []).toEqual([
      "/analytics/sales-records",
    ]);
    expect(deniedPage("/analytics/sales-records", grantedPages)).toBeNull();
    expect(sidebarHref("/analytics/sales-records", grantedPages)).toBe("/analytics/sales-records");
    const both = new Set([...grantedPages, "/analytics/employee-reports"]);
    expect(visibleLinks(SIDEBAR.flatMap((n) => (isGroup(n) ? n.children : [])), { ...f, grantedPages: both })
      .some((l) => l.href === "/analytics/sales-records")).toBe(false);
  });

  it("draws the master-only System tab for the master alone, never for a chatter", () => {
    const system = (f: Parameters<typeof visibleLinks>[1]) =>
      visibleLinks(SETTINGS_TABS, f).some((t) => t.href === "/settings/system");
    expect(SETTINGS_TABS.filter((t) => t.masterOnly).map((t) => t.href)).toEqual(["/settings/system"]);
    expect(system(OWNER)).toBe(false);
    expect(system({ ...OWNER, master: false })).toBe(false);
    expect(system({ ...OWNER, master: true })).toBe(true);
    expect(system({ ...OWNER, master: true, chatterOnly: true })).toBe(false);
  });

  it("gives every link its own route", () => {
    const hrefs = allNavLinks().map((l) => l.href);
    expect(new Set(hrefs).size).toBe(hrefs.length);
  });
});

describe("session sidebars (Owner, Team Leader, Chatter)", () => {
  const CHATTING = [
    "/messages-pro", "/of-manager/messages", "/of-manager/notifications", "/growth/scripts", "/growth/get-to-know-fans",
  ];
  const TEAM_LEADER = [
    "/", ...CHATTING, "/growth/smart-messages", "/of-manager/home", "/of-manager/vault", "/creators",
    "/creators/proxy", "/creators/leaks", "/employees", "/employees/shifts", "/analytics/creator-reports",
    "/analytics/employee-reports", "/analytics/message-dashboard", "/analytics/sales-records",
  ];
  const employee = (pages: string[]) => ({ chatterOnly: true, grantedPages: sessionGrantedPages(true, { pages }) });
  const drawn = (platform: "onlyfans" | "fansly", f: Parameters<typeof drawnSidebar>[1]) =>
    outline(drawnSidebar(sidebarFor(platform), f));

  it("an Owner sees every group, Creators and Employees included", () => {
    expect(drawn("onlyfans", OWNER).slice(-3)).toEqual([
      "—",
      "Creators: Manage creators / Custom proxy",
      "Employees: Manage employees / Shift schedule",
    ]);
    expect(drawn("fansly", OWNER)).toEqual([
      "Scripts",
      "Messages Pro",
      "Vault Pro",
      "My Automations: Full AI Chat",
      "—",
      "Creators: Manage creators / Custom proxy",
      "Employees: Manage employees / Shift schedule",
    ]);
  });

  it("a Team Leader sees neither Creators nor Employees, though its role grants their pages", () => {
    expect(drawn("onlyfans", employee(TEAM_LEADER))).toEqual([
      "Dashboard",
      "OF Manager: Home / Notifications / Messages Basic / Vault",
      "Analytics: Creator reports / Employee reports / Message dashboard",
      "Messages Pro",
      "Growth: Smart Messages / Scripts",
      "My Automations: Welcome chat",
      "—",
    ]);
    expect(drawn("fansly", employee(TEAM_LEADER))).toEqual(["Scripts", "Messages Pro", "—"]);
  });

  it("a Chatter sees its chatting pages only", () => {
    expect(drawn("onlyfans", employee(["/", ...CHATTING]))).toEqual([
      "Dashboard",
      "OF Manager: Notifications / Messages Basic",
      "Messages Pro",
      "Growth: Scripts",
      "My Automations: Welcome chat",
      "—",
    ]);
    expect(drawn("fansly", employee(["/", ...CHATTING]))).toEqual(["Scripts", "Messages Pro", "—"]);
  });

  it("does not draw a group whose children are all hidden", () => {
    const nodes: NavNode[] = [
      { label: "Kept", href: "/kept" },
      { label: "Group", icon: Users, children: [{ label: "A", href: "/a", chatterHidden: true }, { label: "B", href: "/b", chatterHidden: true }] },
    ];
    expect(outline(drawnSidebar(nodes, { chatterOnly: true, grantedPages: null }))).toEqual(["Kept"]);
    expect(outline(drawnSidebar(nodes, OWNER))).toEqual(["Kept", "Group: A / B"]);
  });
});

describe("Leak tracker item (leak-tracker phase-01, story 8)", () => {
  const LEAKS = { ...NO_FLAGS, leak_tracker: true, fanvue_manager: true };
  const employee = (pages: string[] | null, flags = LEAKS) =>
    ({ chatterOnly: true, grantedPages: sessionGrantedPages(true, { pages }), flags });
  const creators = (f: Parameters<typeof drawnSidebar>[1]) =>
    outline(drawnSidebar(sidebarFor("onlyfans"), f)).filter((l) => l.startsWith("Creators"));

  it("sits under Creators after Custom proxy and shows only on the applied flag", () => {
    expect(findNavLink("/creators/leaks")).toMatchObject({ label: "Leak tracker", flag: "leak_tracker" });
    expect(findNavLink("/creators/leaks")?.chatterHidden).toBeUndefined();
    expect(PERMISSION_PAGES.has("/creators/leaks")).toBe(true);
    expect(creators({ ...OWNER, flags: LEAKS })).toEqual(["Creators: Manage creators / Custom proxy / Leak tracker"]);
    expect(creators(OWNER)).toEqual(["Creators: Manage creators / Custom proxy"]);
    expect(creators({ ...OWNER, flags: { ...LEAKS, leak_tracker: false } })).toEqual(["Creators: Manage creators / Custom proxy"]);
  });

  it("an employee session sees only the Leak tracker under Creators, whatever its pages say", () => {
    expect(creators(employee(["/", "/creators/leaks"]))).toEqual(["Creators: Leak tracker"]);
    expect(creators(employee(["/"]))).toEqual(["Creators: Leak tracker"]);
    expect(creators(employee(null))).toEqual(["Creators: Leak tracker"]);
    expect(creators(employee(["/", "/creators/leaks"], { ...LEAKS, leak_tracker: false }))).toEqual([]);
    expect(creators(employee(null, { ...LEAKS, leak_tracker: false }))).toEqual([]);
  });

  it("never denies its page on pages; the page checks the flag itself", () => {
    expect(deniedPage("/creators/leaks", new Set(["/"]))).toBeNull();
    expect(deniedPage("/creators/proxy", new Set(["/"]))).toBe("/creators/proxy");
  });
});

describe("granted pages (spec phase-04, stories 33-34)", () => {
  const sidebarHrefs = (granted: Set<string> | null) =>
    visibleSidebar(SIDEBAR, { chatterOnly: false, grantedPages: granted }).flatMap((n) =>
      isDivider(n) ? [] : isGroup(n) ? n.children.map((c) => c.href) : [n.href],
    );

  it("hides every Permission-editor page the role does not grant, and drops emptied groups", () => {
    const granted = new Set(["/", "/messages-pro", "/analytics/employee-reports"]);
    const nodes = visibleSidebar(SIDEBAR, { chatterOnly: false, grantedPages: granted });
    expect(outline(nodes)).toEqual(["Dashboard", "Analytics: Employee reports", "Messages Pro", "—"]);
  });

  it("leaves the footer and the Settings tabs alone: neither is a Permission-editor page", () => {
    expect(sidebarHrefs(new Set())).toEqual([]);
    const none = { chatterOnly: false, grantedPages: new Set<string>() };
    expect(visibleLinks(SIDEBAR_FOOTER, none)).toEqual(visibleLinks(SIDEBAR_FOOTER, OWNER));
    expect(visibleLinks(SETTINGS_TABS, none)).toEqual(visibleLinks(SETTINGS_TABS, OWNER));
  });

  it("pages: null shows the same sidebar as every Permission-editor page granted", () => {
    const all = { ...OWNER, grantedPages: new Set(PERMISSION_PAGES) };
    expect(visibleSidebar(SIDEBAR, all)).toEqual(visibleSidebar(SIDEBAR, OWNER));
  });

  it("names the denied page a path sits under, or null", () => {
    const granted = new Set(["/", "/employees/shifts"]);
    expect(deniedPage("/messages-pro/acc-1/42", granted)).toBe("/messages-pro");
    expect(deniedPage("/employees", granted)).toBe("/employees");
    expect(deniedPage("/employees/org-chart", granted)).toBe("/employees");
    expect(deniedPage("/employees/shifts", granted)).toBeNull();
    expect(deniedPage("/", granted)).toBeNull();
    expect(deniedPage("/settings/about", granted)).toBeNull();
    expect(deniedPage("/notifications", granted)).toBeNull();
    expect(deniedPage("/messages-pro", null)).toBeNull();
  });
});

describe("platform nav map (Infloww's fanslyMenu, index.9f50f370.js @10699639)", () => {
  it("OnlyFans mode is the sidebar as it was", () => {
    expect(sidebarFor("onlyfans")).toBe(SIDEBAR);
  });

  it("Fansly mode with fansly_manager off: no Fansly Manager group; Scripts, Messages Pro, Vault Pro, Full AI, the divider, Creators and Employees", () => {
    expect(outline(visibleSidebar(sidebarFor("fansly"), OWNER))).toEqual([
      "Scripts",
      "Messages Pro",
      "Vault Pro",
      "My Automations: Full AI Chat",
      "—",
      "Creators: Manage creators / Custom proxy",
      "Employees: Manage employees / Shift schedule",
    ]);
  });

  const FANSLY_MANAGER: [string, string, string][] = [
    ["Homepage", "/fansly-manager/home", "/of-manager/home"],
    ["Profile", "/fansly-manager/profile", "/of-manager/profile"],
    ["Subscriptions", "/fansly-manager/subscriptions", "/of-manager/collections"],
    ["Media Vault", "/fansly-manager/vault", "/of-manager/vault"],
    ["Scheduled Posts", "/fansly-manager/scheduled", "/of-manager/queue"],
    ["Lists", "/fansly-manager/lists", "/of-manager/collections"],
    ["Bookmarks", "/fansly-manager/bookmarks", "/of-manager/collections/bookmarks/all"],
    ["Messages", "/fansly-manager/messages", "/of-manager/messages"],
    ["Notifications", "/fansly-manager/notifications", "/of-manager/notifications"],
    ["Creator Dashboard", "/fansly-manager/creator", "/of-manager/statistics"],
    ["Earning Statistics", "/fansly-manager/earning-statistics", "/analytics/creator-reports"],
    ["Profile Statistics", "/fansly-manager/statistics", "/of-manager/statistics"],
    ["Tracking Links", "/fansly-manager/tracking-links", "/of-manager/statistics"],
    ["Settings", "/fansly-manager/settings", "/of-manager/settings"],
  ];
  const on = { ...NO_FLAGS, fansly_manager: true, fanvue_manager: true };
  const managerLabels = (f: Parameters<typeof visibleSidebar>[1]) => {
    const group = visibleSidebar(sidebarFor("fansly"), f).find((n) => isGroup(n) && n.label === "Fansly Manager");
    return group && isGroup(group) ? group.children.map((c) => c.label) : [];
  };

  it("with fansly_manager on, the Fansly Manager group is Infloww's 14 entries, in its order", () => {
    expect(outline(visibleSidebar(sidebarFor("fansly"), { ...OWNER, flags: on }))[0]).toBe(
      "Fansly Manager: Homepage / Profile / Subscriptions / Media Vault / Scheduled Posts / Lists / Bookmarks / Messages / Notifications / Creator Dashboard / Earning Statistics / Profile Statistics / Tracking Links / Settings",
    );
  });

  it("with Role enforcement off, an Owner or the Master, all 14 Fansly Manager entries show with the flag on", () => {
    expect(managerLabels({ chatterOnly: false, grantedPages: null, flags: on })).toEqual(FANSLY_MANAGER.map(([label]) => label));
    expect(managerLabels({ chatterOnly: false, grantedPages: null, master: true, flags: on })).toHaveLength(14);
  });

  it("each Fansly Manager entry has its own Permission page key, in the rail and by URL, on its route and below it", () => {
    for (const [label, href] of FANSLY_MANAGER) {
      expect(findNavLink(href)).toMatchObject({ label, flag: "fansly_manager" });
      expect(findNavLink(href)?.permission).toBeUndefined();
      expect(PERMISSION_PAGES.has(href)).toBe(true);
      const granted = new Set([...PERMISSION_PAGES].filter((p) => p !== href));
      expect(managerLabels({ chatterOnly: true, grantedPages: granted, flags: on })).not.toContain(label);
      for (const path of [href, `${href}/x`]) {
        expect(deniedPage(path, granted)).toBe(href);
        expect(deniedPage(path, new Set([href]))).toBeNull();
        expect(deniedPage(path, null)).toBeNull();
      }
    }
    const noLists = new Set([...PERMISSION_PAGES].filter((p) => p !== "/fansly-manager/lists"));
    expect(deniedPage("/fansly-manager/lists/list", noLists)).toBe("/fansly-manager/lists");
    const noTracking = new Set([...PERMISSION_PAGES].filter((p) => p !== "/growth/tracking-links"));
    for (const href of ["/growth/redirect-links", "/growth/bio-pages", "/growth/bio-pages/p00000000000001"]) {
      expect(deniedPage(href, noTracking)).toBe("/growth/tracking-links");
      expect(deniedPage(href, new Set(["/growth/tracking-links"]))).toBeNull();
    }
    expect(deniedPage("/growth/bio-pagesx", noTracking)).toBeNull();
    expect(managerLabels({ chatterOnly: true, grantedPages: new Set(["/messages-pro", "/of-manager/home"]), flags: on })).toEqual([]);
  });

  it("Fansly Earning Statistics and Profile Statistics are independent keys; OnlyFans grants open neither", () => {
    const stats = new Set(["/fansly-manager/statistics", "/fansly-manager/creator", "/fansly-manager/tracking-links"]);
    expect(managerLabels({ chatterOnly: true, grantedPages: stats, flags: on })).toEqual(["Creator Dashboard", "Profile Statistics", "Tracking Links"]);
    expect(deniedPage("/fansly-manager/earning-statistics", stats)).toBe("/fansly-manager/earning-statistics");
    for (const path of ["/fansly-manager/creator", "/fansly-manager/statistics", "/fansly-manager/statistics/x", "/fansly-manager/tracking-links"])
      expect(deniedPage(path, stats)).toBeNull();
    const reports = new Set(["/fansly-manager/earning-statistics"]);
    expect(managerLabels({ chatterOnly: true, grantedPages: reports, flags: on })).toEqual(["Earning Statistics"]);
    expect(deniedPage("/fansly-manager/earning-statistics", reports)).toBeNull();
    expect(deniedPage("/fansly-manager/statistics", reports)).toBe("/fansly-manager/statistics");
    expect(deniedPage("/fansly-manager/statistics/x", reports)).toBe("/fansly-manager/statistics");
  });

  it("Fansly Bookmarks has its own grant, separate from Lists and OnlyFans Bookmarks", () => {
    const lists = new Set(["/fansly-manager/lists", "/fansly-manager/subscriptions", "/of-manager/collections/bookmarks/all"]);
    expect(managerLabels({ chatterOnly: true, grantedPages: lists, flags: on })).toEqual(["Subscriptions", "Lists"]);
    expect(deniedPage("/fansly-manager/bookmarks", lists)).toBe("/fansly-manager/bookmarks");
    expect(deniedPage("/fansly-manager/bookmarks", new Set(["/fansly-manager/bookmarks"]))).toBeNull();
  });

  it("Fansly's links are the 14 flagged Fansly Manager entries plus OnlyFans' Scripts, Messages Pro, Vault Pro and Full AI pages", () => {
    const links = FANSLY_NAV.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n]));
    expect(links.map((l) => [l.href, l.flag])).toEqual([
      ...FANSLY_MANAGER.map(([, href]) => [href, "fansly_manager"]),
      ["/growth/scripts", undefined],
      ["/messages-pro", undefined],
      ["/growth/vault-pro", undefined],
      ["/full-ai-chatter", undefined],
      ["/ai-rules", undefined],
    ]);
    const onlyfans = new Set(SIDEBAR.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n])).map((l) => l.href));
    for (const l of links.filter((x) => !x.flag)) expect(onlyfans.has(l.href)).toBe(true);
  });

  it("a chatter's Fansly rail hides Vault Pro, as its OnlyFans one does", () => {
    const chatter = { chatterOnly: true, grantedPages: null };
    expect(outline(visibleSidebar(sidebarFor("fansly"), chatter))).not.toContain("Vault Pro");
  });

  it("platformOfPath: a page only one platform shows, else null", () => {
    expect(platformOfPath("/")).toBe("onlyfans");
    expect(platformOfPath("/analytics/fan-reports")).toBe("onlyfans");
    expect(platformOfPath("/of-manager/home")).toBe("onlyfans");
    expect(platformOfPath("/fansly-manager/lists")).toBe("fansly");
    expect(platformOfPath("/fansly-manager/home")).toBe("fansly");
    // Shared by both platforms, or common.
    expect(platformOfPath("/growth/scripts")).toBeNull();
    expect(platformOfPath("/growth/vault-pro")).toBeNull();
    expect(platformOfPath("/messages-pro")).toBeNull();
    expect(platformOfPath("/messages-pro/acc1/123")).toBeNull();
    expect(platformOfPath("/creators")).toBeNull();
    expect(platformOfPath("/settings/general")).toBeNull();
  });

  it("every platform's sidebar page keeps that platform: the switch, the sidebar and the page agree", () => {
    for (const p of Object.keys(PLATFORM_NAV) as (keyof typeof PLATFORM_NAV)[]) {
      const hrefs = sidebarFor(p).flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n])).map((l) => l.href);
      for (const href of hrefs) expect([p, null], `${p} ${href}`).toContain(platformOfPath(href));
    }
    for (const href of ["/full-ai-chatter", "/ai-rules"]) {
      for (const p of Object.keys(PLATFORM_NAV) as (keyof typeof PLATFORM_NAV)[]) {
        expect(isPlatformPage(p, href), `${p} ${href}`).toBe(p !== "fanvue" && p !== "loyalfans");
      }
    }
  });

  it("isPlatformPage: Fansly's own and shared pages, not the common ones", () => {
    expect(isPlatformPage("fansly", "/fansly-manager/lists")).toBe(true);
    expect(isPlatformPage("fansly", "/growth/scripts")).toBe(true);
    expect(isPlatformPage("fansly", "/creators")).toBe(false);
    expect(isPlatformPage("fansly", "/analytics/fan-reports")).toBe(false);
  });

  it("a `flag` link shows only while its flag is on; an absent flags map is every flag off", () => {
    const nodes: NavNode[] = [
      { label: "Dark", href: "/dark", flag: "fansly_manager" },
      { label: "Group", icon: Users, children: [{ label: "Dark child", href: "/dark/child", flag: "fansly_manager" }] },
      { label: "Lit", href: "/lit" },
    ];
    expect(outline(visibleSidebar(nodes, OWNER))).toEqual(["Lit"]);
    expect(outline(visibleSidebar(nodes, { ...OWNER, flags: { ...NO_FLAGS, fanvue_manager: true } }))).toEqual(["Lit"]);
    expect(outline(visibleSidebar(nodes, { ...OWNER, flags: { ...NO_FLAGS, fansly_manager: true, fanvue_manager: true } }))).toEqual([
      "Dark", "Group: Dark child", "Lit",
    ]);
  });

  it("firstPage: the first built page that is not a window", () => {
    expect(firstPage("onlyfans")).toBe("/");
    expect(firstPage("fansly")).toBe("/growth/scripts");
    expect(firstPage("loyalfans")).toBe("/creators");
  });

  it("privacy.com.br draws its Manager group, Fansly's built pages and Full AI Chat over the common nav; a switch lands on the first unflagged page", () => {
    expect(outline(sidebarFor("privacy")).slice(1)).toEqual([
      "Scripts", "Messages Pro", "Vault Pro", "My Automations: Full AI Chat / AI rules",
      "—", "Creators: Manage creators / Custom proxy / Leak tracker", "Employees: Manage employees / Shift schedule",
    ]);
    expect(sidebarFor("privacy")[0]).toBe(PRIVACY_NAV[0]);
    expect(firstPage("privacy")).toBe("/growth/scripts");
  });

  it("LoyalFans draws its Manager group and Messages Pro over the common nav: scripts, vault and Full AI Chat are not built for it", () => {
    expect(sidebarFor("loyalfans")[0]).toBe(LOYALFANS_NAV[0]);
    expect(outline(sidebarFor("loyalfans")).slice(1)).toEqual([
      "Messages Pro", "—", "Creators: Manage creators / Custom proxy / Leak tracker", "Employees: Manage employees / Shift schedule",
    ]);
  });

  it("a built page privacy.com.br shares with another Platform belongs to neither, so opening it keeps privacy.com.br", () => {
    for (const href of ["/growth/scripts", "/messages-pro", "/growth/vault-pro", "/full-ai-chatter", "/ai-rules"]) {
      expect(isPlatformPage("privacy", href)).toBe(true);
      expect(platformOfPath(href)).toBeNull();
    }
    expect(platformOfPath("/growth/auto-mass")).toBe("onlyfans");
  });
});

describe("Privacy Manager nav (PRIVACY_NAV)", () => {
  const PRIVACY_MANAGER: [string, string, string][] = [
    ["Homepage", "/privacy-manager/home", "/of-manager/home"],
    ["Profile", "/privacy-manager/profile", "/of-manager/profile"],
    ["Messages", "/privacy-manager/chat", "/of-manager/messages"],
    ["Statements", "/privacy-manager/myprivacy", "/of-manager/statements"],
    ["Bank", "/privacy-manager/banco", "/of-manager/bank"],
    ["Media Vault", "/privacy-manager/vault", "/of-manager/vault"],
    ["Collections", "/privacy-manager/colecoes", "/of-manager/collections"],
    ["Scheduled Posts", "/privacy-manager/agendado", "/of-manager/queue"],
    ["Notifications", "/privacy-manager/creator-hub", "/of-manager/notifications"],
    ["Followers", "/privacy-manager/follow", "/of-manager/collections"],
    ["Settings", "/privacy-manager/settings", "/of-manager/settings"],
  ];
  const on = { ...NO_FLAGS, privacy_manager: true };
  const entries = (f: Parameters<typeof visibleSidebar>[1]) => {
    const group = visibleSidebar(PRIVACY_NAV, f).find((n) => isGroup(n) && n.label === MANAGER_GROUP.privacy.label);
    return group && isGroup(group) ? group.children.map((c) => c.label) : [];
  };

  it("is one Privacy Manager group whose entries are the section table's sections, one each", () => {
    expect(PRIVACY_NAV.filter((n) => isGroup(n) && n.label === MANAGER_GROUP.privacy.label)).toHaveLength(1);
    expect(outline(PRIVACY_NAV)[0]).toBe(`Privacy Manager: ${PRIVACY_MANAGER.map(([label]) => label).join(" / ")}`);
    const sections = PRIVACY_MANAGER.map(([, href]) => href.slice("/privacy-manager/".length));
    expect([...sections].sort()).toEqual(Object.keys(PRIVACY_MIRROR_SECTIONS).sort());
  });

  it("each entry is flagged privacy_manager and has its own Permission page key, on its route and below it", () => {
    for (const [label, href] of PRIVACY_MANAGER) {
      expect(findNavLink(href)).toMatchObject({ label, flag: "privacy_manager" });
      expect(findNavLink(href)?.permission).toBeUndefined();
      expect(PERMISSION_PAGES.has(href)).toBe(true);
      const granted = new Set([...PERMISSION_PAGES].filter((p) => p !== href));
      expect(entries({ chatterOnly: true, grantedPages: granted, flags: on })).not.toContain(label);
      for (const path of [href, `${href}/x`]) {
        expect(deniedPage(path, granted)).toBe(href);
        expect(deniedPage(path, new Set([href]))).toBeNull();
        expect(deniedPage(path, null)).toBeNull();
      }
    }
    expect(entries({ chatterOnly: true, grantedPages: new Set(["/of-manager/home"]), flags: on })).toEqual([]);
  });

  it("flag off hides every entry; flag on with Role enforcement off shows all 11", () => {
    expect(entries(OWNER)).toEqual([]);
    expect(entries({ ...OWNER, flags: NO_FLAGS })).toEqual([]);
    expect(entries({ ...OWNER, flags: on })).toEqual(PRIVACY_MANAGER.map(([label]) => label));
  });

  it("Collections and Followers have separate grants, independent of OnlyFans Collections", () => {
    expect(entries({ chatterOnly: true, grantedPages: new Set(["/privacy-manager/colecoes"]), flags: on })).toEqual(["Collections"]);
    expect(entries({ chatterOnly: true, grantedPages: new Set(["/privacy-manager/colecoes", "/privacy-manager/follow"]), flags: on })).toEqual(["Collections", "Followers"]);
  });

  it("Settings > Refer answers to Privacy Statements (referral earnings), not Settings, and is no nav entry", () => {
    const settingsOnly = new Set(["/privacy-manager/settings"]);
    expect(deniedPage("/privacy-manager/settings/refer", settingsOnly)).toBe("/privacy-manager/myprivacy");
    expect(deniedPage("/privacy-manager/settings/refer/", settingsOnly)).toBe("/privacy-manager/myprivacy");
    expect(deniedPage("/privacy-manager/settings/refer", new Set(["/privacy-manager/myprivacy"]))).toBeNull();
    expect(deniedPage("/privacy-manager/settings/language", settingsOnly)).toBeNull();
    expect(findNavLink("/privacy-manager/settings/refer")).toBeUndefined();
  });

  it("an encoded path is decoded before the grant lookup; a section with no entry is denied to an enforced role", () => {
    const noBank = new Set([...PERMISSION_PAGES].filter((p) => p !== "/privacy-manager/banco"));
    for (const path of ["/privacy-manager/%62anco", "/privacy-manager/banco%2Fmywallet", "/privacy-manager/%62anco/mywallet"])
      expect(deniedPage(path, noBank)).toBe("/privacy-manager/banco");
    expect(deniedPage("/privacy-manager/settings%2Frefer", new Set(["/privacy-manager/settings"]))).toBe("/privacy-manager/myprivacy");
    for (const path of ["/privacy-manager/nope", "/privacy-manager/%2562anco", "/privacy-manager/%E0%A4%A", "/privacy-manager/__proto__"])
      expect(deniedPage(path, new Set(PERMISSION_PAGES))).not.toBeNull();
    expect(deniedPage("/privacy-manager/nope", null)).toBeNull();
    expect(deniedPage("/privacy-manager", new Set())).toBeNull();
    expect(deniedPage("/privacy-manager/banco", new Set(["/privacy-manager/banco"]))).toBeNull();
  });

  it("is privacy.com.br's PLATFORM_NAV, so that Platform owns its pages and draws the group", () => {
    const hrefs = new Set(allNavLinks().map((l) => l.href));
    for (const [, href] of PRIVACY_MANAGER) expect(hrefs.has(href)).toBe(true);
    expect(PLATFORM_NAV.privacy).toBe(PRIVACY_NAV);
    expect(PLATFORM_NAV.fansly).toBe(FANSLY_NAV);
    for (const [, href] of PRIVACY_MANAGER) expect(platformOfPath(`${href}/x`)).toBe("privacy");
    expect(isPlatformPage("privacy", "/creators")).toBe(false);
    expect(entries({ ...OWNER, flags: on })).toEqual(PRIVACY_MANAGER.map(([label]) => label));
    expect(outline(visibleSidebar(sidebarFor("privacy"), { ...OWNER, flags: on }))[0]).toBe(
      `Privacy Manager: ${PRIVACY_MANAGER.map(([label]) => label).join(" / ")}`,
    );
  });
});

describe("LoyalFans Manager nav (LOYALFANS_NAV)", () => {
  const LOYALFANS_MANAGER: [string, string, string][] = [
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
  const LABELS = LOYALFANS_MANAGER.map(([label]) => label);
  const PLAN = plan.rows;
  const on = { ...NO_FLAGS, loyalfans_manager: true };
  const entries = (f: Parameters<typeof visibleSidebar>[1]) =>
    visibleSidebar(LOYALFANS_NAV, f).flatMap((n) => (isGroup(n) ? n.children.map((c) => c.label) : []));

  it("is one group in LoyalFans' menu order, every entry a page of the Mirror plan, then Messages Pro", () => {
    expect(outline(LOYALFANS_NAV)).toEqual([`LoyalFans Manager: ${LABELS.join(" / ")}`, "Messages Pro"]);
    const ids = new Set(PLAN.map((r) => r.id));
    expect(LOYALFANS_MANAGER.map(([, id]) => id).filter((id) => !ids.has(id))).toEqual(["settings"]);
  });

  it("each entry is flagged loyalfans_manager and answers to its OnlyFans counterpart's Permission page, on its route and below it", () => {
    for (const [label, id, permission] of LOYALFANS_MANAGER) {
      const href = `/loyalfans-manager/${id}`;
      expect(findNavLink(href)).toMatchObject({ label, flag: "loyalfans_manager", permission });
      expect(PERMISSION_PAGES.has(permission)).toBe(true);
      const others = new Set([...PERMISSION_PAGES].filter((p) => p !== permission));
      expect(entries({ chatterOnly: true, grantedPages: others, flags: on })).not.toContain(label);
      for (const path of [href, `${href}/state-x`]) {
        expect(deniedPage(path, others)).toBe(permission);
        expect(deniedPage(path, new Set([permission]))).toBeNull();
        expect(deniedPage(path, null)).toBeNull();
      }
    }
  });

  it("flag off hides every entry; flag on with Role enforcement off shows them all", () => {
    expect(entries({ ...OWNER, flags: NO_FLAGS })).toEqual([]);
    expect(entries({ ...OWNER, flags: on })).toEqual(LABELS);
  });

  it("Promotional campaigns is hidden from a Chatter, granted or not, like OnlyFans' Profile promotion", () => {
    const labels = LABELS.filter((l) => l !== "Promotional campaigns");
    expect(entries({ chatterOnly: true, grantedPages: null, flags: on })).toEqual(labels);
    expect(entries({ chatterOnly: true, grantedPages: new Set(PERMISSION_PAGES), flags: on })).toEqual(labels);
  });

  it("a state reached through another plan row answers to that row's Permission page", () => {
    const ids = new Set(PLAN.map((r) => r.id));
    const answers = (id: string) => deniedPage(`/loyalfans-manager/${id}`, new Set());
    const rows = PLAN.flatMap((r) => (r.via && ids.has(r.via) ? [[r.id, r.via] as const] : []));
    expect(rows.length).toBeGreaterThan(15);
    expect(rows.filter(([id, via]) => answers(id) !== answers(via))).toEqual([]);
    expect(answers("home/state-media-cloud-folder")).toBe("/of-manager/vault");
    expect(answers("home/state-mass-message-price")).toBe("/of-manager/messages");
    expect(answers("home/state-mass-message")).toBe("/of-manager/messages");
    expect(answers("home/state-story-viewer")).toBe("/of-manager/home");
  });

  it("every page of the Mirror plan answers to a real Permission page, so a link inside the frame opens for a role that has it", () => {
    const denied = PLAN.map((r) => deniedPage(`/loyalfans-manager/${r.id}`, new Set()));
    expect(denied.filter((p) => !p || !PERMISSION_PAGES.has(p))).toEqual([]);
  });

  it.each([
    ["notifications", "/of-manager/notifications"],
    ["settings/earnings/payout-method", "/of-manager/bank"],
    ["settings/earnings/statements", "/of-manager/statements"],
    ["settings/forms/w8ben", "/of-manager/bank"],
    ["analytics/referrals", "/of-manager/statements"],
    ["%70ayout", "/of-manager/statements"],
  ])("%s, outside the menu, answers to %s", (id, permission) => {
    expect(deniedPage(`/loyalfans-manager/${id}`, new Set(["/of-manager/home", "/of-manager/settings", "/of-manager/statistics"]))).toBe(permission);
  });

  it("an unknown page is denied to an enforced role; the bare address is not", () => {
    for (const id of ["nope", "__proto__", "%E0%A4%A"]) expect(deniedPage(`/loyalfans-manager/${id}`, new Set(PERMISSION_PAGES))).toBe("/loyalfans-manager");
    expect(deniedPage("/loyalfans-manager", new Set())).toBeNull();
  });

  it("flag off leaves Messages Pro alone; no other Platform's menu holds a LoyalFans entry", () => {
    expect(outline(visibleSidebar(LOYALFANS_NAV, { ...OWNER, flags: NO_FLAGS }))).toEqual(["Messages Pro"]);
    for (const [p, nodes] of Object.entries(PLATFORM_NAV)) {
      expect(outline(nodes).join().includes("LoyalFans"), p).toBe(p === "loyalfans");
    }
  });

  it("every Mirror page belongs to LoyalFans alone, in the menu or not", () => {
    for (const path of ["/loyalfans-manager", ...PLAN.map((r) => `/loyalfans-manager/${r.id}`)]) {
      expect(platformOfPath(path), path).toBe("loyalfans");
      expect(isPlatformPage("onlyfans", path), path).toBe(false);
    }
    expect(platformOfPath("/loyalfans-manager-x")).toBeNull();
  });
});

describe("openPopout", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
    vi.restoreAllMocks();
    delete window.fasttShell;
  });

  function popoutOn(path: string, raised = true) {
    const [pathname, search = ""] = path.split("?");
    const win = {
      location: { pathname, search: search && `?${search}`, href: path },
      focus: vi.fn(),
      closed: false,
      close() { this.closed = true; },
      document: { hasFocus: () => raised },
    };
    const open = vi.spyOn(window, "open").mockReturnValue(win as unknown as Window);
    return { win, open };
  }

  it.each([true, false])("keeps one named browser window when focused=%s", (raised) => {
    const { win: original, open } = popoutOn("/messages-pro", raised);
    const windows = [{ name: "messages-pro", win: original }];
    open.mockImplementation((href, name) => {
      const existing = windows.find((entry) => entry.name === name && !entry.win.closed);
      if (existing) return existing.win as unknown as Window;
      const win = { ...original, closed: false, location: { ...original.location, href: String(href ?? "") } };
      windows.push({ name: name ?? "", win });
      return win as unknown as Window;
    });

    openPopout("/messages-pro/acc1/123");
    vi.advanceTimersByTime(100);
    openPopout("/messages-pro/acc1/456");
    vi.runAllTimers();

    const live = windows.filter(({ win }) => !win.closed);
    expect(live.map(({ name, win }) => [name, win.location.href])).toEqual([
      ["messages-pro", "/messages-pro/acc1/456"],
    ]);
    expect(original.closed).toBe(!raised);
    expect(windows.slice(1).map(({ win }) => win.location.href)).toEqual(
      raised ? [] : ["/messages-pro/acc1/456"],
    );
  });

  it("leaves an unfocused browser window alone when it already shows the link, so its draft survives", () => {
    const { win, open } = popoutOn("/messages-pro/acc1/123", false);
    openPopout("/messages-pro/acc1/123");
    vi.runAllTimers();
    expect(win.closed).toBe(false);
    expect(open).toHaveBeenCalledTimes(1);
  });

  it.each([true, false])("raises only the latest deep link when the window stays open=%s", (staysOpen) => {
    window.fasttShell = { isDesktop: true } as typeof window.fasttShell;
    const { open, win } = popoutOn("/messages-pro", false);
    openPopout("/messages-pro/acc1/123");
    vi.advanceTimersByTime(100);
    openPopout("/messages-pro/acc1/456");
    win.closed = !staysOpen;
    vi.runAllTimers();
    expect(open.mock.calls.slice(2)).toEqual([
      staysOpen
        ? ["/messages-pro/acc1/456", "_blank"]
        : ["/messages-pro/acc1/456", "messages-pro", "popup,width=1470,height=915"],
    ]);
  });

  it("the desktop app hands a buried Messages Pro window its own page as a tab, so the app raises it", () => {
    window.fasttShell = { isDesktop: true } as typeof window.fasttShell;
    const { open } = popoutOn("/messages-pro/acc1/123?x=1", false);
    openPopout("/messages-pro");
    vi.runAllTimers();
    expect(open.mock.calls.at(-1)).toEqual(["/messages-pro/acc1/123?x=1", "_blank"]);
  });

  it("a window whose page it may not read is sent to the link", () => {
    const win = { get location(): never { throw new Error("cross-origin"); }, focus: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(win as unknown as Window);
    openPopout("/messages-pro");
    expect(open.mock.calls[1]).toEqual(["/messages-pro", "messages-pro", "popup,width=1470,height=915"]);
    open.mockRestore();
  });

  it("Messages Pro leaves a window on the inbox or a Deep link where it is, and focuses it", () => {
    for (const path of ["/messages-pro", "/messages-pro/acc1/123"]) {
      const { win } = popoutOn(path);
      openPopout("/messages-pro");
      expect(win.location.href).toBe(path);
      expect(win.focus).toHaveBeenCalled();
    }
  });

  it("a Deep link moves the window when it shows another place, and not when it shows that one", () => {
    for (const [path, href, to] of [
      ["/messages-pro", "/messages-pro/acc1/123", "/messages-pro/acc1/123"],
      ["/", "/messages-pro", "/messages-pro"],
    ]) {
      const { win } = popoutOn(path);
      openPopout(href);
      expect(win.location.href).toBe(to);
    }
  });

  it("opens the Messages Pro window on the link itself when a blank window is refused (the desktop app's open handler)", () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    openPopout("/messages-pro/acc1/123");
    expect(open.mock.calls).toEqual([
      ["", "messages-pro", "popup,width=1470,height=915"],
      ["/messages-pro/acc1/123", "messages-pro", "popup,width=1470,height=915"],
    ]);
    open.mockRestore();
  });
});

describe("Messages Pro in the phone apps: a page in the app, never a window", () => {
  it.each([
    ["/messages-pro", false, true],
    ["/messages-pro/acc1/123", false, true],
    ["/messages-pro", true, false],
    ["/messages-pro/acc1/123", true, false],
    ["/notifications", false, false],
    ["/notifications", true, false],
  ])("rendersAlone(%s, native=%s) = %s", (path, native, want) => {
    expect(rendersAlone(path, native)).toBe(want);
  });

  it.each([
    [false, true, 1],
    [true, false, 0],
  ])("onPopoutClick with native=%s: default prevented %s, windows opened %s", (native, prevented, opens) => {
    if (native) window.Capacitor = { isNativePlatform: () => true, getPlatform: () => "ios", Plugins: {} };
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const e = { defaultPrevented: false, button: 0, preventDefault: vi.fn() } as unknown as Parameters<typeof onPopoutClick>[0];
    onPopoutClick(e, "/messages-pro");
    expect((e.preventDefault as ReturnType<typeof vi.fn>).mock.calls.length > 0).toBe(prevented);
    expect(open.mock.calls.filter(([url]) => url === "/messages-pro")).toHaveLength(opens);
    open.mockRestore();
    delete window.Capacitor;
  });
});

describe("hasCreatorColumn", () => {
  it("is OF Manager only", () => {
    expect(hasCreatorColumn("/of-manager/home")).toBe(true);
    expect(hasCreatorColumn("/messages-pro")).toBe(false);
    expect(hasCreatorColumn("/of-managerx")).toBe(false);
  });
});

describe("Fanvue Manager nav (fanvue-manager-ui phase-02)", () => {
  it.each([
    [{ status: "wired" } as const, { greyed: undefined }],
    [{ status: "greyed", kind: "lacks", reason: "platform_lacks:x" } as const, { greyed: { reason: "platform_lacks:x", text: "Fanvue's official API doesn't offer this" } }],
    [{ status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" } as const, { greyed: { reason: "not wired: read-only for now", text: "Read-only for now" } }],
    [{ status: "hidden", reason: "fan side" } as const, null],
  ])("an entry whose nav# row is %o renders %o", (st, want) => {
    const [out] = withControls([{ label: "X", href: "/fanvue-manager/x", control: "nav#/home" }], () => st);
    if (want === null) expect(out).toBeUndefined();
    else expect(out?.greyed).toEqual(want.greyed);
  });

  const FANVUE_MANAGER: [string, string, string][] = [
    ["Home", "/fanvue-manager/home", "/of-manager/home"],
    ["Profile", "/fanvue-manager/profile", "/of-manager/profile"],
    ["Create", "/fanvue-manager/create", "/of-manager/new-post"],
    ["Messages", "/fanvue-manager/messages", "/fanvue-manager/messages"],
    ["Insights", "/fanvue-manager/insights", "/fanvue-manager/insights"],
    ["Vault", "/fanvue-manager/vault", "/fanvue-manager/vault"],
    ["Queue", "/fanvue-manager/queue", "/fanvue-manager/queue"],
    ["Mass messages", "/fanvue-manager/mass-messages", "/of-manager/messages"],
    ["Lists", "/fanvue-manager/lists", "/fanvue-manager/lists"],
    ["Notifications", "/fanvue-manager/notifications/all", "/fanvue-manager/notifications"],
    ["Tracking links", "/fanvue-manager/tracking-links", "/fanvue-manager/tracking-links"],
    ["Earnings", "/fanvue-manager/settings/payouts/earnings-and-payouts", "/of-manager/statements"],
    ["Settings", "/fanvue-manager/settings", "/of-manager/settings"],
    ["My AI", "/fanvue-manager/my-ai", "/of-manager/messages"],
  ];
  const navRow = (href: string) => {
    const [section, ...path] = href.slice("/fanvue-manager/".length).split("/");
    return `nav#${fanvueLookup(section, path)!.row.pattern}`;
  };
  const on = withFlags({ fansly_manager: true, fanvue_manager: true });
  const off = { ...on, fanvue_manager: false };
  const entries = (f: Parameters<typeof visibleSidebar>[1], pathname = "/fanvue-manager/home") => {
    const group = visibleSidebar(sidebarFor("onlyfans", pathname), f).find((n) => isGroup(n) && n.label === "Fanvue Manager");
    return group && isGroup(group) ? group.children.map((c) => c.label) : [];
  };

  it.each([
    ["/fanvue-manager", true],
    ["/fanvue-manager/home", true],
    ["/fanvue-manager/messages/x", true],
    ["/fanvue-managerx", false],
    ["/fansly-manager/home", false],
    ["/", false],
  ])("isFanvuePath(%s) → %s", (path, want) => {
    expect(isFanvuePath(path)).toBe(want);
  });

  it.each(["onlyfans", "fansly"] as const)("on a Fanvue path in %s mode: the Fanvue Manager group, the divider, Creators and Employees", (platform) => {
    expect(outline(visibleSidebar(sidebarFor(platform, "/fanvue-manager/home"), { ...OWNER, flags: on }))).toEqual([
      "Fanvue Manager: Home / Profile / Create / Messages / Insights / Vault / Queue / Mass messages / Lists / Notifications / Tracking links / Earnings / Settings / My AI / My Automations",
      "Scripts",
      "Messages Pro",
      "Vault Pro",
      "—",
      "Creators: Manage creators / Custom proxy",
      "Employees: Manage employees / Shift schedule",
    ]);
    expect(sidebarFor(platform, "/fanvue-manager")).toEqual(sidebarFor(platform, "/fanvue-manager/home"));
  });

  it("off a Fanvue path the sidebar is the stored Platform's, with no Fanvue entry", () => {
    expect(sidebarFor("onlyfans", "/of-manager/home")).toBe(SIDEBAR);
    expect(outline(visibleSidebar(sidebarFor("fansly", "/growth/scripts"), { ...OWNER, flags: on }))[0]).toMatch(/^Fansly Manager:/);
    expect(outline(SIDEBAR).join()).not.toMatch(/Fanvue/);
  });

  it("with fanvue_manager off, pending or absent, every Fanvue entry is hidden", () => {
    expect(entries({ ...OWNER, flags: off })).toEqual([]);
    expect(entries(OWNER)).toEqual([]);
    expect(entries({ ...OWNER, flags: on })).toEqual(["Home", "Profile", "Create", "Messages", "Insights", "Vault", "Queue", "Mass messages", "Lists", "Notifications", "Tracking links", "Earnings", "Settings", "My AI", "My Automations"]);
  });

  it("each entry has the Contracts href and label, the fanvue_manager flag, its read-only Fanvue page or OnlyFans counterpart's Permission page and its nav# row", () => {
    const links = FANVUE_NAV.flatMap((n) => (isGroup(n) ? n.children : [])).filter((l) => !l.anyOf);
    expect(links.map((l) => [l.label, l.href, l.permission])).toEqual(FANVUE_MANAGER);
    for (const [label, href, permission] of FANVUE_MANAGER) {
      const link = findNavLink(href);
      expect(link).toMatchObject({ label, flag: "fanvue_manager", permission, control: navRow(href) });
      expect(PERMISSION_PAGES.has(permission)).toBe(true);
      expect(PERMISSION_PAGES.has(href)).toBe(href === permission);
      expect(fanvueControl(link!.control!).status).not.toBe("hidden");
    }
  });

  it("Create and My AI are greyed with their nav# row reasons; My AI's warns its chatbot may reply alongside ours", () => {
    const links = FANVUE_NAV.flatMap((n) => (isDivider(n) ? [] : isGroup(n) ? n.children : [n]));
    for (const href of ["/fanvue-manager/create", "/fanvue-manager/my-ai"]) {
      const l = links.find((x) => x.href === href);
      const st = fanvueControl(`nav#${href.slice("/fanvue-manager".length)}` as ControlId);
      expect(l?.greyed, href).toEqual({ reason: controlReason(st), text: controlText(st) });
    }
    expect(links.find((x) => x.href === "/fanvue-manager/my-ai")?.greyed?.reason).toMatch(/^platform_lacks:my_ai; .*may still reply to fans alongside our AI/);
  });

  it.each<[string, Set<string> | null, boolean, boolean]>([
    ["an owner", null, false, true],
    ["a chatter opted in to Auto Mass", new Set(["/growth/auto-mass"]), true, true],
    ["a chatter granted only Full AI Chat, which hides from chatters", new Set(["/full-ai-chatter"]), true, false],
    ["a chatter with none of the six pages", new Set(["/of-manager/home"]), true, false],
    ["an owner role granting none of the six pages", new Set(["/of-manager/home"]), false, false],
  ])("My Automations shows only while one of its links does: %s", (_, grantedPages, chatterOnly, shown) => {
    const link = findNavLink("/fanvue-manager/automations")!;
    expect(link).toMatchObject({ label: "My Automations", control: "nav#/automations", anyOf: AUTOMATION_PAGES });
    expect(link.permission).toBeUndefined();
    const f = { chatterOnly, grantedPages, flags: on };
    expect(entries(f).includes("My Automations")).toBe(shown);
    const children = visibleLinks(AUTOMATION_PAGES.map((h) => findNavLink(h)!), f);
    expect(children.length > 0).toBe(shown);
    expect(deniedPage("/fanvue-manager/automations", grantedPages)).toBeNull();
  });

  it("a role denying an entry's Permission page hides it and denies its URL and every URL under it", () => {
    for (const [label, href, permission] of FANVUE_MANAGER) {
      const granted = new Set([...PERMISSION_PAGES].filter((p) => p !== permission));
      expect(entries({ chatterOnly: true, grantedPages: granted, flags: on })).not.toContain(label);
      expect(entries({ chatterOnly: true, grantedPages: new Set([permission]), flags: on })).toContain(label);
      for (const path of [href, `${href}/x`, `${href}/x/y`]) {
        expect(deniedPage(path, granted)).toBe(permission);
        expect(deniedPage(path, new Set([permission]))).toBeNull();
        expect(deniedPage(path, null)).toBeNull();
      }
    }
    expect(deniedPage("/fanvue-manager/homex", new Set(["/messages-pro"]))).toBeNull();
  });

  it("a role holding only Fanvue messages sees Fanvue Messages, not the OnlyFans pages or the other Fanvue pages", () => {
    const f = { chatterOnly: true, grantedPages: new Set(["/fanvue-manager/messages"]), flags: on };
    expect(entries(f)).toEqual(["Messages"]);
    expect(deniedPage("/fanvue-manager/insights", f.grantedPages)).toBe("/fanvue-manager/insights");
    expect(deniedPage("/fanvue-manager/notifications/tips", f.grantedPages)).toBe("/fanvue-manager/notifications");
    expect(deniedPage("/of-manager/messages", f.grantedPages)).toBe("/of-manager/messages");
    expect(deniedPage("/fanvue-manager/messages/123", f.grantedPages)).toBeNull();
  });

  it("Fanvue's rail ends with OnlyFans' Scripts, Messages Pro and Vault Pro, unflagged, as Fansly's does", () => {
    const tail = (nodes: NavNode[]) => nodes.filter((n): n is NavLink => !isDivider(n) && !isGroup(n));
    expect(tail(FANVUE_NAV)).toEqual(tail(FANSLY_NAV));
    expect(tail(FANVUE_NAV).map((l) => [l.label, l.href, l.flag])).toEqual([
      ["Scripts", "/growth/scripts", undefined],
      ["Messages Pro", "/messages-pro", undefined],
      ["Vault Pro", "/growth/vault-pro", undefined],
    ]);
    expect(outline(visibleSidebar(sidebarFor("fanvue", "/messages-pro"), { ...OWNER, flags: off }))).toEqual([
      "Scripts", "Messages Pro", "Vault Pro", "—",
      "Creators: Manage creators / Custom proxy",
      "Employees: Manage employees / Shift schedule",
    ]);
    expect(outline(visibleSidebar(sidebarFor("fanvue", "/growth/vault-pro"), { chatterOnly: true, grantedPages: null, flags: on }))).not.toContain("Vault Pro");
    for (const p of ["/growth/scripts", "/messages-pro", "/growth/vault-pro"]) {
      expect(isPlatformPage("fanvue", p)).toBe(true);
      expect(platformOfPath(p)).toBeNull();
    }
  });

  it("platformOfPath gives a Fanvue Manager page to Fanvue; firstPage(fanvue) is its Home", () => {
    expect(platformOfPath("/fanvue-manager/home")).toBe("fanvue");
    expect(platformOfPath("/fanvue-manager/messages")).toBe("fanvue");
    expect(platformOfPath("/growth/auto-mass")).toBe("onlyfans");
    expect(firstPage("fanvue")).toBe("/fanvue-manager/home");
    expect(firstPage("onlyfans")).toBe("/");
    expect(firstPage("fansly")).toBe("/growth/scripts");
  });
});
