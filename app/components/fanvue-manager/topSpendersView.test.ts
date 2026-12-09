import { describe, expect, it } from "vitest";

import type { ListAction } from "./fanvueListView";
import { spendCols } from "./FanvueTopSpendersTable";
import { buildTopQuery, topInitial, topMore, topReducer, type TopView } from "./topSpendersView";

const START = topInitial("2026-11-30");
const run = (...as: ListAction<TopView>[]) => as.reduce(topReducer, START);
const NOV = { start: "2026-11-01", end: "2026-11-30" };
const FULL = { id: 1, subscribedOnData: { totalSumm: 9, subscribesSumm: 1, tipsSumm: 2, messagesSumm: 6 } };
const TOTAL_ONLY = { id: 2, subscribedOnData: { totalSumm: 9 } };

describe("top spenders query", () => {
  it.each<[string, ListAction<TopView>[], ReturnType<typeof buildTopQuery>]>([
    ["opens on total for the last 30 days", [], [{ by: "total", ...NOV, offset: 0 }]],
    ["sort sends by", [{ type: "setSort", sort: "tips" }], [{ by: "tips", ...NOV, offset: 0 }]],
    ["Load more reads from the rows already loaded", [topMore(10)], [0, 10].map((offset) => ({ by: "total", ...NOV, offset }))],
    ["a short relay page moves the next offset by its own size", [topMore(7), topMore(15)], [0, 7, 15].map((offset) => ({ by: "total", ...NOV, offset }))],
    ["a repeated or stale Load more adds nothing", [topMore(10), topMore(10), topMore(4)], [0, 10].map((offset) => ({ by: "total", ...NOV, offset }))],
    ["Load more with nothing loaded adds nothing", [topMore(0)], [{ by: "total", ...NOV, offset: 0 }]],
    ["a sort after Load more starts over", [topMore(10), { type: "setSort", sort: "messages" }], [{ by: "messages", ...NOV, offset: 0 }]],
    ["a period after Load more starts over", [topMore(10), topMore(20), { type: "setRange", range: { from: "2026-10-01", to: "2026-10-31" } }],
      [{ by: "total", start: "2026-10-01", end: "2026-10-31", offset: 0 }]],
    ["a cleared period reads all time", [{ type: "setRange", range: null }], [{ by: "total", offset: 0 }]],
    ["a half-picked period sends no read", [{ type: "setRange", range: { from: "2026-10-01", to: "" } }], null],
    ["a reversed period sends no read", [{ type: "setRange", range: { from: "2026-11-02", to: "2026-11-01" } }], null],
    ["a period over a year sends no read", [{ type: "setRange", range: { from: "2024-11-01", to: "2026-11-30" } }], null],
  ])("%s", (_name, actions, want) => {
    expect(buildTopQuery(run(...actions))).toEqual(want);
  });

  it("an action that changes nothing keeps the same state", () => {
    expect(run({ type: "setSort", sort: "total" })).toBe(START);
  });
});

describe("top spenders columns", () => {
  it.each([
    [true, "tips", ["totalSumm", "subscribesSumm", "tipsSumm", "messagesSumm"]],
    [false, "total", ["totalSumm"]],
    [false, "subscribes", ["totalSumm", "subscribesSumm"]],
    [false, "tips", ["totalSumm", "tipsSumm"]],
    [false, "messages", ["totalSumm", "messagesSumm"]],
  ] as const)("desktop %s, sort %s → %j", (desktop, sort, want) => {
    expect(spendCols(desktop, sort, [FULL])).toEqual(want);
  });

  it.each([
    ["rows with only a total keep only Total", [TOTAL_ONLY], ["totalSumm"]],
    ["one row filling a column keeps it", [TOTAL_ONLY, { ...TOTAL_ONLY, subscribedOnData: { totalSumm: 5, tipsSumm: 0 } }], ["totalSumm", "tipsSumm"]],
    ["no rows keep only Total", [], ["totalSumm"]],
  ] as const)("desktop: %s", (_name, users, want) => {
    expect(spendCols(true, "total", users)).toEqual(want);
  });
});
