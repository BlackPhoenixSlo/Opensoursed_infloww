import type { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { alertInScope, alertShows, fanInPickedSplit, gateWhy, isCardAlert, type AlertArrival, type AlertCtx } from "./moneyAlertGate";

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
    ["new sub, active Creator that is not the open one, fan in split", { aid: "b", money: false, newSubscriber: true, fanId: 1 }, true],
    ["new sub, open Creator, fan not displayed yet but in split", { aid: "a", money: false, newSubscriber: true, fanId: 1 }, true],
    ["new sub, fan outside the picked split", { aid: "b", money: false, newSubscriber: true, fanId: 2 }, false],
    ["new sub, fan the browser resolved", { aid: "b", money: false, newSubscriber: true, fanId: 2, resolvedHere: true }, true],
    ["new sub, Creator outside the model group", { aid: "off-group", money: false, newSubscriber: true, fanId: 1 }, false],
    ["new sub, Creator not active", { aid: "z", money: false, newSubscriber: true, fanId: 1 }, false],
    ["new sub, unknown fan, Creator outside the scope", { aid: "b", money: false, newSubscriber: true, fanId: null }, false],
    ["like/follow, active but outside the scope, fan displayed", { aid: "b", money: false, newSubscriber: false, fanId: 1 }, false],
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
    ["a", true, true], ["b", true, true], ["off-group", true, true], ["z", true, false],
    ["a", false, true], ["b", false, false],
  ] as const)("alertInScope(%s, card=%s) = %s", (aid, card, want) => {
    expect(alertInScope(ctx(), aid, card)).toBe(want);
  });

  it.each([
    [true, undefined, null, true], [true, false, 1, true],
    [false, true, 1, true], [false, true, null, false], [false, true, undefined, false],
    [false, false, 1, false], [false, undefined, 1, false],
  ] as const)("isCardAlert(money=%s, newSub=%s, fan=%s) = %s", (money, sub, fan, want) => {
    expect(isCardAlert(money, sub, fan)).toBe(want);
  });
});

describe("gateWhy", () => {
  it("out of scope → scope, in scope → inbox", () => {
    const c = ctx({ activeIds: new Set(["1"]), targets: ["1"], inGroup: () => false });
    expect(gateWhy(c, { aid: "2", money: true, fanId: 5 })).toBe("scope");
    expect(gateWhy(c, { aid: "1", money: true, fanId: 5 })).toBe("inbox");
  });
});

describe("fanInPickedSplit", () => {
  const qc = (cached: unknown, fetched: () => Promise<unknown>) =>
    ({ getQueryData: () => cached, fetchQuery: fetched }) as unknown as QueryClient;
  const unused = () => Promise.reject(new Error("unused"));
  const two = { account_id: "a", config: { group_count: 2, assignments: {} } };
  it.each([
    ["even fan, pick 1", 4, true],
    ["odd fan, pick 1", 5, false],
  ] as const)("cached config: %s → %s", (_n, fan, want) => {
    expect(fanInPickedSplit(qc(two, unused), { a: 1 }, "a", fan)).toBe(want);
  });
  it("no pick: shows without reading", () => {
    expect(fanInPickedSplit(qc(undefined, unused), {}, "a", 5)).toBe(true);
  });
  it("config read fails: fails open", async () => {
    await expect(fanInPickedSplit(qc(undefined, () => Promise.reject(new Error("502"))), { a: 1 }, "a", 5)).resolves.toBe(true);
  });
  it("config read succeeds: still splits", async () => {
    await expect(fanInPickedSplit(qc(undefined, () => Promise.resolve(two)), { a: 1 }, "a", 5)).resolves.toBe(false);
  });
});
