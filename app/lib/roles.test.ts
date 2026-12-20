import { describe, expect, it } from "vitest";

import { FANSLY_PAGES, FANVUE_PAGES, PRIVACY_PAGES } from "@/lib/nav";
import { withBuiltIns } from "@/lib/roles";

const ALL_PLATFORM_PAGES = [...FANSLY_PAGES, ...FANVUE_PAGES, ...PRIVACY_PAGES];

describe("built-in roles", () => {
  it.each(withBuiltIns([]).filter((r) => r.id !== "owner" && r.id !== "admin").map((r) => [r.id, r] as const))(
    "%s holds the Fansly, Fanvue and Privacy pages of each OnlyFans page it holds, and no other",
    (_, role) => {
      for (const p of ALL_PLATFORM_PAGES) expect(role.permissions[p.href], p.href).toBe(role.permissions[p.of] === true);
    },
  );

  it("Owner and Admin hold every platform page; Chatter holds messages and notifications on each platform", () => {
    const [owner, admin, , chatter] = withBuiltIns([]);
    for (const p of ALL_PLATFORM_PAGES) expect([owner.permissions[p.href], admin.permissions[p.href]]).toEqual([true, true]);
    expect(FANVUE_PAGES.filter((p) => chatter.permissions[p.href]).map((p) => p.href)).toEqual([
      "/fanvue-manager/messages", "/fanvue-manager/notifications",
    ]);
    expect(FANSLY_PAGES.filter((p) => chatter.permissions[p.href]).map((p) => p.href)).toEqual([
      "/fansly-manager/messages", "/fansly-manager/notifications",
    ]);
    expect(PRIVACY_PAGES.filter((p) => chatter.permissions[p.href]).map((p) => p.href)).toEqual([
      "/privacy-manager/chat", "/privacy-manager/creator-hub",
    ]);
  });
});
