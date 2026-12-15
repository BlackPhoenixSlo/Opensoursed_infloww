import { describe, expect, it } from "vitest";

import { ppvChip, ppvLevel, type PpvLevel } from "./ppvLevel";

describe("ppvLevel", () => {
  it.each<[string, number, number, PpvLevel | null]>([
    ["no sends", 0, 0, null],
    ["4 sent, all bought", 4, 4, null],
    ["0/5: 0% under 20 sent", 5, 0, 1],
    ["0/19", 19, 0, 1],
    ["0/20 never buys", 20, 0, 0],
    ["0/82 never buys", 82, 0, 0],
    ["1/100", 100, 1, 1],
    ["4/99 just under 5%", 99, 4, 1],
    ["5% inclusive", 100, 5, 2],
    ["1/20 = 5%", 20, 1, 2],
    ["20% inclusive", 100, 20, 2],
    ["1/5 = 20%", 5, 1, 2],
    ["21%", 100, 21, 3],
    ["all bought", 10, 10, 3],
  ])("%s", (_, sent, bought, want) => {
    expect(ppvLevel(sent, bought)).toBe(want);
  });
});

describe("ppvChip", () => {
  it("has no chip under 5 sent", () => {
    expect(ppvChip({ sent: 4, bought: 0, highestCents: 1000, lowestCents: 500 }, "USD")).toBeNull();
  });

  it("reads bought/sent with %, highest and lowest in the tooltip", () => {
    expect(ppvChip({ sent: 82, bought: 0, highestCents: 2500, lowestCents: 999 }, "USD")).toEqual({
      level: 0,
      text: "0/82",
      title: "Never buys: bought 0 of 82 manual PPVs (0%) · highest $25 · lowest $9.99",
    });
    expect(ppvChip({ sent: 8, bought: 3, highestCents: 1500, lowestCents: 700 }, "EUR")?.title)
      .toBe("Often buys: bought 3 of 8 manual PPVs (38%) · highest €15.00 · lowest €7.00");
    expect(ppvChip({ sent: 8, bought: 1, highestCents: 1000, lowestCents: 1000 }, "USD")?.title)
      .toBe("Sometimes buys: bought 1 of 8 manual PPVs (13%) · highest $10 · lowest $10");
  });
});
