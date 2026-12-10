import { describe, expect, it } from "vitest";

import { addClaim, admitBurst, notifyWarmAction, warmClaimKey, type BurstLog, type NotifyWarmInput } from "@/lib/notifyWarm";

const base: NotifyWarmInput = {
  hidden: false, open: false, busy: false, cached: false, failed: false, thumbs: false, claimed: false,
};

describe("notifyWarmAction", () => {
  it.each<[string, Partial<NotifyWarmInput>, ReturnType<typeof notifyWarmAction>]>([
    ["uncached inbound → read", {}, "read"],
    ["uncached with media → read (thumbs follow the read)", { thumbs: true }, "read"],
    ["cached with media → thumbs only", { cached: true, thumbs: true }, "thumbs"],
    ["cached, no media → nothing", { cached: true }, "none"],
    ["hidden tab → nothing", { hidden: true, thumbs: true }, "none"],
    ["open chat → nothing", { open: true, thumbs: true }, "none"],
    ["read in flight → nothing", { busy: true }, "none"],
    ["first read failed, nothing cached → nothing (no retry after a 429)", { failed: true }, "none"],
    ["later read failed over a cached thread, media → thumbs", { failed: true, cached: true, thumbs: true }, "thumbs"],
    ["already claimed → nothing", { claimed: true }, "none"],
  ])("%s", (_name, over, want) => {
    expect(notifyWarmAction({ ...base, ...over })).toBe(want);
  });
});

describe("admitBurst", () => {
  const run = (steps: [string, string, number][]) => {
    let log: BurstLog = new Map();
    return steps.map(([aid, fid, at]) => {
      const r = admitBurst(log, aid, fid, at);
      log = r.log;
      return r.admitted;
    });
  };

  it.each<[string, [string, string, number][], boolean[]]>([
    ["3 chats of one Creator in 10 s pass, the 4th is dropped",
      [["a", "1", 0], ["a", "2", 1], ["a", "3", 2], ["a", "4", 3]], [true, true, true, false]],
    ["a slot frees 10 s after its chat",
      [["a", "1", 0], ["a", "2", 1], ["a", "3", 2], ["a", "4", 9_999], ["a", "4", 10_000]], [true, true, true, false, true]],
    ["another Creator is unaffected",
      [["a", "1", 0], ["a", "2", 0], ["a", "3", 0], ["b", "1", 0], ["a", "4", 0]], [true, true, true, true, false]],
    ["the same chat again takes no new slot",
      [["a", "1", 0], ["a", "1", 1], ["a", "2", 2], ["a", "3", 3], ["a", "1", 4]], [true, true, true, true, true]],
  ])("%s", (_name, steps, want) => {
    expect(run(steps)).toEqual(want);
  });
});

describe("addClaim", () => {
  it("keeps at most cap claims, forgetting the oldest", () => {
    const claims = new Set<string>();
    for (const k of ["a", "b", "c"]) addClaim(claims, k, 2);
    expect([...claims]).toEqual(["b", "c"]);
  });

  it("claim keys match the unread warm's format", () => {
    expect(warmClaimKey("1", 2, 3)).toBe("1:2:3");
    expect(warmClaimKey("1", 2)).toBe("1:2:");
  });
});
