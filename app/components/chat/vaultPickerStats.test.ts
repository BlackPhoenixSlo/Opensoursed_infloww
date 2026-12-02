import { describe, expect, it } from "vitest";

import type { VaultMediaStat } from "@/hooks/useVaultMediaStats";

import { attachable, hiddenBySeenFilter, seenFilterState, seenFilterSwitch, isStatsSort, seenByFan, sortByStats, statsLabel, usedOnAccount } from "./vaultPickerStats";

const st = (sent: number, unlocks: number, rate: number | null, last: string | null): VaultMediaStat =>
  ({ sent, priced: sent, unlocks, unlock_rate: rate, last_sent_at: last });

const items = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }];
const ids = (xs: Array<{ id: number }>) => xs.map((x) => x.id);
const byMedia = {
  "2": st(10, 1, 0.1, "2026-10-01T00:00:00"),
  "3": st(4, 3, 0.75, "2026-10-05T00:00:00"),
  "4": st(10, 2, 0.2, null),
};

describe("sortByStats", () => {
  it("ranks by the chosen stat, best first, never-sent media last in served order", () => {
    expect(ids(sortByStats(items, byMedia, "sent"))).toEqual([4, 2, 3, 1]);
    expect(ids(sortByStats(items, byMedia, "unlocks"))).toEqual([3, 4, 2, 1]);
    expect(ids(sortByStats(items, byMedia, "unlock_rate"))).toEqual([3, 4, 2, 1]);
    expect(ids(sortByStats(items, byMedia, "recent"))).toEqual([3, 2, 4, 1]);
  });

  it("keeps the served order when nothing has stats", () => {
    expect(ids(sortByStats(items, {}, "sent"))).toEqual([1, 2, 3, 4]);
  });
});

describe("statsLabel", () => {
  it("shows the rate only when the media was ever sent priced", () => {
    expect(statsLabel(st(12, 3, 0.25, null))).toBe("Sent 12 · Unlock 3 · 25%");
    expect(statsLabel(st(2, 0, null, null))).toBe("Sent 2 · Unlock 0");
  });
});

describe("seenByFan / isStatsSort", () => {
  it("hides unlocked, free and on-wall media; a locked PPV stays", () => {
    expect(["unlocked", "free", "on-wall"].every(seenByFan)).toBe(true);
    expect(seenByFan("locked")).toBe(false);
    expect(seenByFan(null)).toBe(false);
  });

  it("knows its own sorts, not OF's", () => {
    expect(isStatsSort("recent")).toBe(true);
    expect(isStatsSort("newest")).toBe(false);
  });
});

describe("usedOnAccount", () => {
  const used = { bought: new Set([1]), sentFree: new Set([2]) };
  it.each([
    [1, false, true], [2, false, true], [3, true, true], [3, false, false],
  ])("media %i onWall=%s → %s", (id, onWall, want) => {
    expect(usedOnAccount(id, used, onWall)).toBe(want);
  });
  it("keeps everything off the wall until the list loads", () => {
    expect(usedOnAccount(1, undefined, false)).toBe(false);
  });
});


describe("seen filter", () => {
  const used = { bought: new Set([1]), sentFree: new Set([2]) };
  it.each([
    [false, true, "unlocked", used, false, false],
    [true, true, "locked", used, false, false],
    [true, true, "on-wall", used, true, true],
    [true, true, "free", undefined, false, true],
    [true, false, null, undefined, true, false],
    [true, false, null, used, false, true],
  ] as const)("active %s, fan %s, status %s, usage %o, wall %s", (active, hasFan, status, usage, wall, want) => {
    expect(hiddenBySeenFilter(1, active, hasFan, status, usage, wall)).toBe(want);
  });

  it.each([
    [false, false, undefined], [false, true, "Hide seen"],
    [true, true, "Fresh only"], [true, false, "Fresh only"],
  ] as const)("flag %s, fan %s", (fresh, hasFan, label) => {
    expect(seenFilterSwitch(fresh, hasFan)?.label).toBe(label);
  });
});

describe("seen filter state", () => {
  it.each([
    [false, false, true, false, false, false, false, false, false, false],
    [false, true, true, true, false, false, false, false, false, true],
    [true, false, false, false, false, false, false, false, false, false],
    [true, false, true, false, false, true, true, false, true, false],
    [true, false, true, false, true, false, true, false, true, false],
    [true, false, true, true, false, false, true, true, false, false],
    [true, false, true, false, true, true, true, false, false, true],
  ])("fresh %s, fan %s, hide %s, usage failed %s, usage ready %s, wall ready %s",
    (fresh, hasFan, hideSeen, usageFailed, usageReady, wallReady, massFresh, filterUnavailable, filterPending, filterActive) => {
      expect(seenFilterState({ fresh, hasFan, hideSeen, usageFailed, usageReady, wallFailed: false, wallReady })).toMatchObject({
        massFresh, filterUnavailable, filterPending, filterActive,
      });
    });

  it("disables mass Fresh only when the wall lookup fails", () => {
    expect(seenFilterState({
      fresh: true, hasFan: false, hideSeen: true,
      usageFailed: false, usageReady: true, wallFailed: true, wallReady: true,
    })).toMatchObject({ massFresh: true, filterUnavailable: true, filterPending: false, filterActive: false });
  });

  it.each([
    [false, 1, true], [true, 1, false], [true, 2, true],
  ])("mass fresh %s, media %i is attachable %s", (massFresh, id, expected) => {
    expect(attachable(id, massFresh, (mediaId) => mediaId === 1)).toBe(expected);
  });
});
