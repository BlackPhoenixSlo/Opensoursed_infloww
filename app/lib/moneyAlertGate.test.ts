import { describe, expect, it } from "vitest";

import { alertInScope, alertShows, type AlertArrival, type AlertCtx } from "./moneyAlertGate";

const ctx = (over: Partial<AlertCtx> = {}): AlertCtx => ({
  activeIds: new Set(["a", "b", "off-group"]),
  targets: ["a"],
  inGroup: (aid) => aid !== "off-group",
  displayed: (_aid, fanId) => fanId === 1,
  inSplit: (_aid, fanId, resolvedHere) => fanId === 1 || resolvedHere,
  ...over,
});

describe("alertShows: one gate for every alert lane", () => {
  const rows: [string, AlertArrival, boolean][] = [
    ["money, top-bar Creator outside the scope, fan in split", { aid: "b", money: true, fanId: 1 }, true],
    ["money, fan outside the picked split", { aid: "b", money: true, fanId: 2 }, false],
    ["money, fan the browser resolved", { aid: "b", money: true, fanId: 2, resolvedHere: true }, true],
    ["money, Creator not active", { aid: "z", money: true, fanId: 1 }, false],
    ["money, Creator outside the model group", { aid: "off-group", money: true, fanId: 1 }, false],
    ["money, unknown fan, Creator in scope, displayed", { aid: "a", money: true, fanId: null }, false],
    ["money, unknown fan, Creator outside the scope", { aid: "b", money: true, fanId: null }, false],
    ["money, unknown fan from a push is still held to scope + inbox", { aid: "b", money: true, fanId: undefined, anyFan: true }, false],
    ["non-money, in scope, fan displayed", { aid: "a", money: false, fanId: 1 }, true],
    ["non-money, in scope, fan not displayed", { aid: "a", money: false, fanId: 2 }, false],
    ["non-money, active but outside the scope", { aid: "b", money: false, fanId: 1 }, false],
    ["non-money, unknown fan", { aid: "a", money: false, fanId: null }, false],
    ["non-money push, unknown fan", { aid: "a", money: false, fanId: undefined, anyFan: true }, true],
    ["non-money push, known fan not displayed", { aid: "a", money: false, fanId: 2, anyFan: true }, false],
  ];
  it.each(rows)("%s", (_n, a, want) => {
    expect(alertShows(ctx(), a)).toBe(want);
  });

  it("money, unknown fan in scope: shows when the displayed inbox takes it", () => {
    expect(alertShows(ctx({ displayed: () => true }), { aid: "a", money: true, fanId: null })).toBe(true);
  });

  it("a pending split read is passed through", async () => {
    const v = alertShows(ctx({ inSplit: () => Promise.resolve(true) }), { aid: "b", money: true, fanId: 5 });
    expect(v).toBeInstanceOf(Promise);
    await expect(v).resolves.toBe(true);
  });

  it.each([
    ["a", true, true], ["b", true, true], ["z", true, false],
    ["a", false, true], ["b", false, false],
  ] as const)("alertInScope(%s, money=%s) = %s", (aid, money, want) => {
    expect(alertInScope(ctx(), aid, money)).toBe(want);
  });
});
