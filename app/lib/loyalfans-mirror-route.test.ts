import { existsSync, readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

import { NO_FLAGS } from "@/lib/featureFlags";
import { NOT_CAPTURED } from "@/lib/loyalfans-mirror-not-captured";
import { LOYALFANS_MIRROR_PAGES } from "@/lib/loyalfans-mirror-pages";
import { LOYALFANS_MANAGER_LINKS } from "@/lib/navData";
import { firstLoyalfansPage, loyalfansMenu } from "./loyalfans-mirror-nav";
import { loyalfansRouteOf } from "./loyalfans-mirror-route";

const TABLE: Record<string, string> = {
  home: "Home",
  "home/state-media-cloud": "Media Cloud",
  messages: "Messages",
  "messages/thread": "Thread",
  "messages/thread/state-options": "Options",
  "settings/profile": "Profile settings",
  "settings/account/security/2fa": "Two-factor",
  "fans/state-orphan": "Orphan state",
};

const route = (id: string, creator: string | null = null) => loyalfansRouteOf(id.split("/"), creator, TABLE);

describe("the page a /loyalfans-manager URL shows", () => {
  it.each([
    ["home", "Home", "Home"],
    ["messages/thread", "Thread", "Thread"],
    ["settings/account/security/2fa", "Two-factor", "Two-factor"],
    ["home/state-media-cloud", "Home", "Home: Media Cloud"],
    ["messages/thread/state-options", "Thread", "Thread: Options"],
    ["fans/state-orphan", "Orphan state", "Orphan state"],
  ])("plan id %s is its page; a state takes its parent's label", (id, label, title) => {
    expect(route(id)).toEqual({ kind: "mirror", key: id, label, title, src: `/loyalfans-mirror/pages/${id}.html` });
  });

  it.each(["nope", "home/nope", "home/state-nope", "messages/thread/x", "fans", "__proto__", "constructor", "home/constructor", ""])(
    "%j is a 404", (id) => { expect(route(id)).toBeNull(); },
  );

  it("the bare settings page redirects to Profile settings as on LoyalFans, keeping the picked creator", () => {
    expect(route("settings")).toEqual({ kind: "redirect", to: "/loyalfans-manager/settings/profile" });
    expect(route("settings", "B")).toEqual({ kind: "redirect", to: "/loyalfans-manager/settings/profile?creator=B" });
  });

  it("the committed table lists exactly the page files on disk", () => {
    const dir = resolve(__dirname, "../public/loyalfans-mirror/pages");
    const files = existsSync(dir) ? readdirSync(dir, { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith(".html")) : [];
    expect(Object.keys(LOYALFANS_MIRROR_PAGES).sort()).toEqual(files.map((f) => f.slice(0, -".html".length)).sort());
  });
});

describe("a plan row that was not captured", () => {
  it.each([
    ["notifications", "Notifications", "Notifications"],
    ["messages/state-search", "Messages", "Messages: Search"],
    ["fans/state-discount", "Discount", "Discount"],
  ])("%s is a not-yet page, never a file, and its reason stays out of the route", (id, label, title) => {
    expect(route(id)).toEqual({ kind: "notYet", label, title });
  });

  it("gives way to the real page once the table has it", () => {
    expect(loyalfansRouteOf(["notifications"], null, { notifications: "Notifications" })).toMatchObject({ kind: "mirror", key: "notifications" });
  });

  it.runIf(Object.keys(LOYALFANS_MIRROR_PAGES).length)("every plan row is either a mirrored page or has a reason, never both", () => {
    const plan: { id: string }[] = JSON.parse(readFileSync(resolve(__dirname, "../../fansly/capture/mirror_plan.loyalfans.json"), "utf8"));
    const answered = [...Object.keys(LOYALFANS_MIRROR_PAGES), ...NOT_CAPTURED.keys()];
    expect(answered.sort()).toEqual(plan.map((r) => r.id).sort());
  });
});

const OPTIONAL = ["store", "image-store", "audio-store", "referrals"];
const FULL: Record<string, string> = Object.fromEntries(
  ["settings/profile", ...LOYALFANS_MANAGER_LINKS.map((l) => l.href.slice("/loyalfans-manager/".length)).filter((id) => id !== "settings")].map((id) => [id, id]),
);
const without = (...ids: string[]) => Object.fromEntries(Object.entries(FULL).filter(([id]) => !ids.includes(id)));
const labels = (table: Record<string, string>) => loyalfansMenu(table).map((l) => l.label);

describe("the menu against the generated table", () => {
  it("every page built: every entry; none built: no entry", () => {
    expect(loyalfansMenu(FULL)).toEqual(LOYALFANS_MANAGER_LINKS);
    expect(loyalfansMenu({})).toEqual([]);
  });

  it("an optional page the capture did not reach is left out", () => {
    expect(labels(without(...OPTIONAL))).toEqual(labels(FULL).filter((l) => !["Video store", "Image store", "Audio store", "Referrals"].includes(l)));
  });

  it("Settings goes with the page it redirects to", () => {
    expect(labels(without("settings/profile"))).toEqual(labels(FULL).filter((l) => l !== "Settings"));
  });
});

describe("firstLoyalfansPage", () => {
  const on = { ...NO_FLAGS, loyalfans_manager: true };

  it("flag off: none", () => {
    expect(firstLoyalfansPage({ chatterOnly: false, grantedPages: null, flags: NO_FLAGS }, FULL)).toBeNull();
  });

  it.each([
    ["an Owner", false, null, FULL, "/loyalfans-manager/home"],
    ["a role with OnlyFans Messages", true, ["/of-manager/messages"], FULL, "/loyalfans-manager/messages"],
    ["a role with OnlyFans Vault", true, ["/of-manager/vault"], FULL, "/loyalfans-manager/home/state-media-cloud"],
    ["a role with OnlyFans Statements", true, ["/of-manager/statements"], FULL, "/loyalfans-manager/referrals"],
    ["a role with OnlyFans Statements, Referrals not built", true, ["/of-manager/statements"], without("referrals"), "/loyalfans-manager/settings/earnings"],
    ["a role with none of them", true, ["/messages-pro"], FULL, null],
  ])("%s: the first built entry it may see", (_, chatterOnly, pages, table, to) => {
    expect(firstLoyalfansPage({ chatterOnly, grantedPages: pages && new Set(pages), flags: on }, table)).toBe(to);
  });
});
