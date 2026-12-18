import { describe, expect, it } from "vitest";

import { DEFAULT_KEYS, colsOf, hiddenCols, moveCol, shownKeys, toggleCol } from "./creatorCols";
import { STAT_COLS, statCol } from "./reportsMath";

const PUBLIC_DEFAULTS = DEFAULT_KEYS.filter((k) => !statCol(k).aeOnly);

describe("shownKeys", () => {
  it.each([
    [null, PUBLIC_DEFAULTS],
    [undefined, PUBLIC_DEFAULTS],
    [[], []],
    [["ppvsSent", "tips"], ["ppvsSent", "tips"]],
    [["gone", "tips", "tips"], ["tips"]],
    [["spendersPercent", "tips"], ["tips"]],
  ])("%j → %j", (stored, want) => expect(shownKeys(stored as string[] | null)).toEqual(want));

  it("AE host keeps Spenders %", () => {
    expect(shownKeys(null, true)).toEqual(DEFAULT_KEYS);
    expect(shownKeys(["spendersPercent"], true)).toEqual(["spendersPercent"]);
  });
});

describe("Spenders %", () => {
  const v = statCol("spendersPercent").v!;
  const ctx = { hours: 0, agencyCents: 0, net: false, endsNow: true };
  it.each([
    [25, 100, 25],
    [3, 0, null],
    [3, null, null],
    [3, undefined, null],
  ])("%d spenders / %j OF subscribers → %j", (spenders, of, want) =>
    expect(v({ spenders_count: spenders, of_active_fans: of, active_subs_count: 1 } as Parameters<typeof v>[0], ctx)).toBe(want));
});

describe("toggleCol", () => {
  it.each([
    [["tips", "message"], "tips", ["message"]],
    [["totalSubscriptionsEarnings", "message"], "tips", ["totalSubscriptionsEarnings", "tips", "message"]],
    [["tips"], "ppvsSent", ["tips", "ppvsSent"]],
    [["ppvsSent", "totalEarnings"], "tips", ["tips", "ppvsSent", "totalEarnings"]],
    [["tips"], "nope", ["tips"]],
  ])("%j toggle %s → %j", (keys, key, want) => expect(toggleCol(keys, key)).toEqual(want));
});

describe("moveCol", () => {
  it.each([
    [["a", "b", "c"], "b", -1, ["b", "a", "c"]],
    [["a", "b", "c"], "b", 1, ["a", "c", "b"]],
    [["a", "b", "c"], "a", -1, ["a", "b", "c"]],
    [["a", "b", "c"], "c", 1, ["a", "b", "c"]],
    [["a", "b"], "z", 1, ["a", "b"]],
  ] as const)("%j move %s by %d → %j", (keys, key, dir, want) => expect(moveCol(keys, key, dir)).toEqual(want));
});

it("colsOf keeps the given order; hiddenCols the capture's", () => {
  expect(colsOf(["ppvsSent", "tips"]).map((c) => c.key)).toEqual(["ppvsSent", "tips"]);
  const hidden = hiddenCols(DEFAULT_KEYS).map((c) => c.key);
  expect(hidden).toEqual(STAT_COLS.filter((c) => !c.show).map((c) => c.key));
  expect(hiddenCols([]).map((c) => c.key)).not.toContain("spendersPercent");
  expect(hiddenCols([], true).map((c) => c.key)).toContain("spendersPercent");
});
