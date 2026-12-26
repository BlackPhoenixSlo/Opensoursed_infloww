import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

import { FANVUE_CONTROLS, fanvueControl, type ControlId } from "@/lib/fanvueControls";
import { FANVUE_NAV, findNavLink, isGroup, PERMISSION_PAGES } from "@/lib/nav";
import {
  INVENTORY, NOTIFICATION_TYPES, fanvueLookup, fanvueRouteOf, firstFanvuePage, hubChildren, inventoryRow, isFanvueAccount,
  type PageKind,
} from "./fanvueManagerRoute";
import { withFlags } from "@/test-support/flags";

const doc = readFileSync(join(__dirname, "../../docs/fanvue-mirror-routes.md"), "utf8");
const DOC_ROUTES = [...new Set([...doc.split("## Creator routes")[1].split("\n## ")[0].matchAll(/^\| `([^`]+)` \|/gm)].map((m) => m[1]))];
const status = (pattern: string) => fanvueControl(`nav#${pattern}` as ControlId);

const SAMPLES: Record<string, readonly string[]> = {
  "{username}": ["profile"],
  "{isoDay}": ["2024-02-29", "2099-12-31"],
  "{type}": NOTIFICATION_TYPES,
  "{chatUuid}": ["chat-1"],
};

function samples(pattern: string): { section: string; path: string[]; query: Record<string, string> }[] {
  const at = inventoryRow(pattern)?.at ?? pattern;
  const [path, q] = at.split("?");
  let urls = [path];
  for (const seg of path.match(/\{[^}]+\}/g) ?? []) urls = urls.flatMap((u) => (SAMPLES[seg] ?? ["x-1"]).map((v) => u.replace(seg, v)));
  const query: Record<string, string> = q ? Object.fromEntries([q.replace(/\{[^}]+\}/, (s) => SAMPLES[s]?.[0] ?? "x-1").split("=")]) : {};
  return urls.map((u) => {
    const [section, ...rest] = u.slice(1).split("/");
    return { section, path: rest, query };
  });
}

const split = (url: string): [string, string[]] => {
  const [section, ...path] = url.split("/").slice(2);
  return [section, path];
};

describe("route inventory", () => {
  it("covers every doc route plus our own pages, and nothing else", () => {
    expect(DOC_ROUTES.length).toBe(127);
    expect(new Set(INVENTORY.filter((r) => r.family !== "ours").map((r) => r.pattern))).toEqual(new Set(DOC_ROUTES));
    expect(INVENTORY.filter((r) => r.family === "ours").map((r) => r.pattern)).toEqual(["/automations"]);
  });

  it("pins the per-kind counts (F1 reconciliation)", () => {
    const by = (k: PageKind) => INVENTORY.filter((r) => r.family !== "ours" && r.kind === k).length;
    expect({ tracer: by("tracer"), read: by("read"), hub: by("hub"), greyed: by("greyed"), alias: by("alias"), hidden: by("hidden") })
      .toEqual({ tracer: 7, read: 14, hub: 6, greyed: 57, alias: 18, hidden: 25 });
    const greyed = INVENTORY.filter((r) => r.kind === "greyed").map((r) => status(r.pattern));
    expect({
      lacks: greyed.filter((s) => s.status === "greyed" && s.kind === "lacks").length,
      notWired: greyed.filter((s) => s.status === "greyed" && s.kind === "not_wired").length,
    }).toEqual({ lacks: 38, notWired: 19 });
  });

  it.each(DOC_ROUTES)("%s resolves to its own row", (pattern) => {
    for (const { section, path, query } of samples(pattern)) {
      expect(fanvueLookup(section, path, query)?.row.pattern, `${section}/${path.join("/")}`).toBe(pattern);
    }
  });

  it("alias targets are real, non-alias rows", () => {
    for (const r of INVENTORY.filter((x) => x.kind === "alias")) {
      expect(r.aliasOf, r.pattern).toBeDefined();
      expect(inventoryRow(r.aliasOf!)?.kind, r.pattern).not.toMatch(/alias|hidden/);
    }
    expect(INVENTORY.filter((r) => r.aliasOf && r.kind !== "alias")).toEqual([]);
  });

  it("hidden rows carry the hide reason; greyed rows name their greyed nav# row", () => {
    for (const r of INVENTORY.filter((x) => x.kind === "hidden")) expect(r.reason, r.pattern).toMatch(/\w/);
    for (const r of INVENTORY.filter((x) => x.kind === "greyed")) {
      expect(r.reason).toBe(`nav#${r.pattern}`);
      const st = status(r.pattern);
      expect(st.status === "greyed" && st.reason, r.pattern).toMatch(/\w/);
    }
  });

  it("kinds agree with nav# statuses", () => {
    for (const r of INVENTORY) {
      const st = status(r.pattern).status;
      if (r.kind === "hidden") expect(st, r.pattern).toBe("hidden");
      else expect(st, r.pattern).not.toBe("hidden");
      if (r.kind === "greyed") expect(st, r.pattern).toBe("greyed");
      if ((r.kind === "read" || r.kind === "hub" || r.kind === "tracer") && !r.pattern.includes("?")) expect(st, r.pattern).toBe("wired");
    }
  });

  it("the double-send and My AI risks are named in the greyed reasons", () => {
    for (const p of ["/settings/creator/automated-messages", "/settings/creator/automated-messages/{automatedMessage}"]) {
      expect(status(p)).toMatchObject({ status: "greyed", why: expect.stringMatching(/may send alongside our welcome automation/) });
    }
    for (const r of INVENTORY.filter((x) => x.family === "my-ai")) {
      expect(status(r.pattern), r.pattern).toMatchObject({ status: "greyed", kind: "lacks", why: expect.stringMatching(/may still reply to fans alongside our AI/) });
    }
  });

  it("hub children exist, none hidden, and every non-root hub points to a hub", () => {
    const hubs = INVENTORY.filter((r) => r.kind === "hub");
    expect(hubs.map((h) => h.pattern).sort()).toEqual([
      "/myprofile/edit", "/settings", "/settings/creator", "/settings/notifications", "/settings/payouts", "/settings/privacy-and-safety",
    ]);
    for (const h of hubs) expect(hubChildren(h.pattern).length, h.pattern).toBeGreaterThan(0);
    for (const r of INVENTORY.filter((x) => x.hub)) {
      expect(inventoryRow(r.hub!)?.kind, r.pattern).toBe("hub");
      expect(r.kind, r.pattern).not.toBe("hidden");
    }
  });

  it("nav points only at read, hub or greyed rows", () => {
    const links = FANVUE_NAV.flatMap((n) => (isGroup(n) ? n.children : []));
    for (const l of links) {
      const row = fanvueLookup(...split(l.href))?.row;
      expect(row?.kind, l.href).toMatch(/^(tracer|read|hub|greyed)$/);
      expect(!!l.greyed, l.href).toBe(row?.kind === "greyed");
    }
    expect(links.map((l) => l.href)).toContain("/fanvue-manager/create");
  });

  it("titles default to the control row label", () => {
    const labels = new Map(FANVUE_CONTROLS.map((r) => [r.id, r.label]));
    for (const r of INVENTORY) expect(r.title, r.pattern).toBe(labels.get(`nav#${r.pattern}`));
  });

  it.each<[string, string, string[], Record<string, string>?]>([
    ["a bad day", "queue", ["2025-02-30"]],
    ["a malformed day", "queue", ["2025-2-3"]],
    ["an unknown notification type", "notifications", ["nope"]],
    ["a prototype key", "__proto__", []],
    ["a prototype key in a param", "post", ["__proto__"]],
    ["constructor", "constructor", []],
    ["prototype", "lists", ["prototype"]],
    ["an empty segment", "settings", [""]],
    ["/signin", "signin", []],
    ["/discover", "discover", []],
    ["/checkout/x", "checkout", ["x"]],
    ["/payment-success", "payment-success", []],
    ["an encoded slash", "home%2Fx", []],
  ])("%s gives null", (_, section, path, query) => {
    expect(fanvueLookup(section, path, query)).toBeNull();
    expect(fanvueRouteOf(section, path, null)).toBeNull();
  });

  it("a query view only matches with its query; otherwise the path row", () => {
    expect(fanvueLookup("insights", [], { tab: "aiChatbot" })?.row.pattern).toBe("/insights?tab=aiChatbot");
    expect(fanvueLookup("insights", [], { tab: "other" })?.row.pattern).toBe("/insights");
    expect(fanvueLookup("messages", [], { chat: "c-1" })).toMatchObject({ row: { pattern: "/messages?chat={chatUuid}" }, params: { chatUuid: "c-1" } });
    expect(fanvueLookup("lists", ["smart", "new"])?.row.pattern).toBe("/lists/smart/new");
    expect(fanvueLookup("lists", ["smart", "u-1"])?.row.pattern).toBe("/lists/smart/{uuid}");
  });
});

describe("fanvueRouteOf", () => {
  it("home is the Home tracer page", () => {
    expect(fanvueRouteOf("home", [], null)).toEqual({ kind: "page", key: "/home", title: "Home", page: "tracer" });
  });

  it("/settings is the Settings hub, not a redirect", () => {
    expect(fanvueRouteOf("settings", [], "fv-b")).toEqual({ kind: "page", key: "/settings", title: "Settings", page: "hub" });
  });

  const ALIASES: Record<string, string> = {
    ...Object.fromEntries(DOC_ROUTES.filter((p) => p.startsWith("/my-ai/")).map((p) => [p, "/my-ai"])),
    "/settings/connect-management": "/connect-manager",
    "/settings/creator/tracking-links": "/tracking-links",
  };

  it("every documented alias redirects to its pinned target, keeping the creator", () => {
    expect(Object.keys(ALIASES).filter((p) => p.startsWith("/my-ai/"))).toHaveLength(16);
    expect(new Set(INVENTORY.filter((r) => r.kind === "alias").map((r) => r.pattern))).toEqual(new Set(Object.keys(ALIASES)));
    for (const [from, to] of Object.entries(ALIASES)) {
      const [section, path] = split(`/fanvue-manager${from}`);
      expect(fanvueRouteOf(section, path, "fv-b"), from).toEqual({ kind: "redirect", to: `/fanvue-manager${to}?creator=fv-b` });
      expect(fanvueRouteOf(section, path, null), from).toEqual({ kind: "redirect", to: `/fanvue-manager${to}` });
    }
  });

  it.each(DOC_ROUTES.filter((p) => !p.includes("?")))("%s: every concrete sample gets its kind's outcome", (pattern) => {
    const row = inventoryRow(pattern)!;
    for (const { section, path } of samples(pattern)) {
      const got = fanvueRouteOf(section, path, "c");
      const where = `${pattern} via /${section}/${path.join("/")}`;
      switch (row.kind) {
        case "hidden":
          expect(got, where).toBeNull();
          break;
        case "read":
          expect(got, where).toEqual({ kind: "page", key: pattern, title: row.title, page: "read" });
          break;
        case "alias":
          expect(got, where).toEqual({ kind: "redirect", to: `/fanvue-manager${ALIASES[pattern]}?creator=c` });
          break;
        default:
          expect(got, where).toEqual({ kind: "page", key: pattern, title: row.title, page: row.kind });
      }
    }
  });

  it("every Fanvue nav href resolves to a page", () => {
    const hrefs = FANVUE_NAV.flatMap((n) => (isGroup(n) ? n.children.map((c) => c.href) : []));
    for (const h of hrefs) expect(fanvueRouteOf(...split(h), null)?.kind, h).toBe("page");
  });

  it("every nav entry carries a Permission page alias, or gates on its links", () => {
    for (const l of FANVUE_NAV.flatMap((n) => (isGroup(n) ? n.children : []))) {
      if (!l.permission) expect(findNavLink(l.href)?.anyOf?.length, l.href).toBeGreaterThan(0);
      else expect(PERMISSION_PAGES.has(l.permission), `${l.href} → ${l.permission}`).toBe(true);
    }
  });
});

describe("isFanvueAccount", () => {
  it.each([
    ["fanvue", true],
    [" Fanvue ", true],
    ["FANVUE", true],
    ["onlyfans", false],
    ["fansly", false],
    [null, false],
    [undefined, false],
  ])("%s → %s", (platform, want) => {
    expect(isFanvueAccount({ platform })).toBe(want);
  });
});

describe("firstFanvuePage", () => {
  const on = withFlags({ fansly_manager: true, fanvue_manager: true });

  it.each<[string, Parameters<typeof firstFanvuePage>[0], string | null]>([
    ["an owner with the flag on", { chatterOnly: false, grantedPages: null, flags: on }, "/fanvue-manager/home"],
    ["a role granting OnlyFans Home", { chatterOnly: true, grantedPages: new Set(["/of-manager/home"]), flags: on }, "/fanvue-manager/home"],
    ["a role granting only New post, which is greyed", { chatterOnly: true, grantedPages: new Set(["/of-manager/new-post"]), flags: on }, null],
    ["a role granting no counterpart", { chatterOnly: true, grantedPages: new Set(["/messages-pro"]), flags: on }, null],
    ["the flag off", { chatterOnly: false, grantedPages: null, flags: { ...on, fanvue_manager: false } }, null],
    ["no flags", { chatterOnly: false, grantedPages: null }, null],
  ])("%s → %s", (_, f, want) => {
    expect(firstFanvuePage(f)).toBe(want);
  });
});
