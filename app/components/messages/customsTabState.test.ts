import { describe, expect, it } from "vitest";

import {
  buildClearPayload, canClear, customsTabReducer, INITIAL_CUSTOMS_TAB,
  type CustomRow, type CustomsTabAction, type CustomsTabState, type UntrackedRow,
} from "./customsTabState";

const row = (account_id: string, fan_id: number): CustomRow => ({
  account_id,
  account_name: `Acc ${account_id}`,
  fan_id,
  display_name: `Fan ${fan_id}`,
  of_username: `fan_${fan_id}`,
  tip_cents: 2500,
  tipped_at: "2026-10-01T00:00:00Z",
  marked: true,
  lifetime_spend_cents: 5000,
  chat_href: `/messages-pro/${account_id}/${fan_id}`,
});

const untracked: UntrackedRow = {
  account_id: "a1",
  account_name: "Acc a1",
  qualifying_tips: 2,
  biggest_cents: 5000,
};

describe("customsTabReducer", () => {
  const loaded: CustomsTabState = {
    rows: [row("a1", 10), row("a2", 20)],
    untracked: [untracked],
    failedCells: ["s03"],
    err: null,
    busy: null,
    staleThrough: 0,
  };

  it.each<[string, CustomsTabState, CustomsTabAction, Partial<CustomsTabState>]>([
    [
      "loadOk sets rows, untracked, failedCells and clears err",
      { ...INITIAL_CUSTOMS_TAB, err: "old" },
      { type: "loadOk", seq: 1, rows: [row("a1", 10)], untracked: [untracked], failedCells: ["s03"] },
      { rows: [row("a1", 10)], untracked: [untracked], failedCells: ["s03"], err: null },
    ],
    [
      "loadErr clears rows, untracked, and failedCells",
      loaded,
      { type: "loadErr", seq: 1, err: "503 unavailable" },
      { rows: [], untracked: [], failedCells: undefined, err: "503 unavailable" },
    ],
    [
      "loadErr issued before a clearOk is dropped",
      { ...loaded, rows: [row("a2", 20)], staleThrough: 3 },
      { type: "loadErr", seq: 3, err: "504 timeout" },
      { rows: [row("a2", 20)], untracked: [untracked], failedCells: ["s03"], err: null },
    ],
    [
      "loadErr issued after a clearOk lands",
      { ...loaded, rows: [row("a2", 20)], staleThrough: 3 },
      { type: "loadErr", seq: 4, err: "504 timeout" },
      { rows: [], untracked: [], err: "504 timeout" },
    ],
    [
      "clearStart sets busy and clears err",
      { ...loaded, err: "old" },
      { type: "clearStart", busy: { key: "a1:10", fan: "a1:10" } },
      { busy: { key: "a1:10", fan: "a1:10" }, err: null },
    ],
    [
      "clearOk removes the cleared fan and clears busy",
      { ...loaded, busy: { key: "a1:10", fan: "a1:10" } },
      { type: "clearOk", accountId: "a1", fanId: 10, loadSeq: 3 },
      { rows: [row("a2", 20)], busy: null, err: null, staleThrough: 3 },
    ],
    [
      "loadOk issued before a clearOk is dropped",
      { ...loaded, rows: [row("a2", 20)], staleThrough: 3 },
      { type: "loadOk", seq: 3, rows: [row("a1", 10), row("a2", 20)], untracked: [] },
      { rows: [row("a2", 20)], untracked: [untracked] },
    ],
    [
      "loadOk issued after a clearOk lands",
      { ...loaded, rows: [row("a2", 20)], staleThrough: 3 },
      { type: "loadOk", seq: 4, rows: [row("a2", 20), row("a3", 30)], untracked: [] },
      { rows: [row("a2", 20), row("a3", 30)], untracked: [] },
    ],
    [
      "an older clearOk never lowers the stale mark",
      { ...loaded, staleThrough: 5 },
      { type: "clearOk", accountId: "a1", fanId: 10, loadSeq: 2 },
      { staleThrough: 5 },
    ],
    [
      "clearErr clears busy and records err",
      { ...loaded, busy: { key: "a1:10", fan: "a1:10" } },
      { type: "clearErr", err: "clear failed" },
      { rows: loaded.rows, busy: null, err: "clear failed" },
    ],
  ])("%s", (_name, start, action, want) => {
    expect(customsTabReducer(start, action)).toMatchObject(want);
  });

  it("canClear and buildClearPayload", () => {
    expect(canClear(loaded)).toBe(true);
    expect(canClear({ ...loaded, busy: { key: "k", fan: "f" } })).toBe(false);
    expect(buildClearPayload(row("a1", 10))).toEqual({ account_id: "a1", fan_id: 10 });
  });
});
