import { describe, expect, it } from "vitest";
import { rowUiInit, rowUiReducer } from "./automatedTabState";

type R = { trigger: string };
const row: R = { trigger: "Delayed welcome" };

describe("rowUiReducer", () => {
  it("toggles expansion per trigger", () => {
    let s = rowUiReducer<R>(rowUiInit<R>("a1"), { type: "toggle", trigger: "x" });
    expect([...s.expanded]).toEqual(["x"]);
    s = rowUiReducer(s, { type: "toggle", trigger: "x" });
    expect(s.expanded.size).toBe(0);
  });
  it("a creator switch drops the pending cancel and expansions together", () => {
    let s = rowUiReducer<R>(rowUiInit<R>("a1"), { type: "askCancel", row });
    s = rowUiReducer(s, { type: "toggle", trigger: "x" });
    s = rowUiReducer(s, { type: "creator", accountId: "a2" });
    expect(s).toEqual({ accountId: "a2", cancelling: null, expanded: new Set() });
  });
  it("same creator keeps state", () => {
    const s = rowUiReducer<R>(rowUiInit<R>("a1"), { type: "askCancel", row });
    expect(rowUiReducer(s, { type: "creator", accountId: "a1" })).toBe(s);
  });
  it("closeCancel clears only the cancel target", () => {
    let s = rowUiReducer<R>(rowUiInit<R>("a1"), { type: "toggle", trigger: "x" });
    s = rowUiReducer(s, { type: "askCancel", row });
    s = rowUiReducer(s, { type: "closeCancel" });
    expect(s.cancelling).toBeNull();
    expect([...s.expanded]).toEqual(["x"]);
  });
});
