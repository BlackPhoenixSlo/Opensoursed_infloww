import { describe, expect, it } from "vitest";

import { FANVUE_PAGES } from "@/lib/nav";
import { withBuiltIns } from "@/lib/roles";

describe("built-in roles", () => {
  it.each(withBuiltIns([]).filter((r) => r.id !== "owner" && r.id !== "admin").map((r) => [r.id, r] as const))(
    "%s holds the read-only Fanvue page of each OnlyFans page it holds, and no other",
    (_, role) => {
      for (const p of FANVUE_PAGES) expect(role.permissions[p.href], p.href).toBe(role.permissions[p.of] === true);
    },
  );

  it("Owner and Admin hold every Fanvue page; Chatter holds Fanvue messages and notifications only", () => {
    const [owner, admin, , chatter] = withBuiltIns([]);
    for (const p of FANVUE_PAGES) expect([owner.permissions[p.href], admin.permissions[p.href]]).toEqual([true, true]);
    expect(FANVUE_PAGES.filter((p) => chatter.permissions[p.href]).map((p) => p.href)).toEqual([
      "/fanvue-manager/messages", "/fanvue-manager/notifications",
    ]);
  });
});
