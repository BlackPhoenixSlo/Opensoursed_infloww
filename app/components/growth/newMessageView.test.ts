import { describe, expect, it } from "vitest";

import {
  AUTOMATED_MESSAGE_TYPES, initView, isAutomatedType, newMessageView, viewTypes,
  type NewMessageView, type ViewAction,
} from "@/components/growth/newMessageView";

const V = (over: Partial<NewMessageView> = {}): NewMessageView => ({ ...initView, ...over });
const OPEN = V({ type: "standard", accountId: "a1" });

describe("newMessageView", () => {
  const cases: Array<[string, NewMessageView, ViewAction, NewMessageView]> = [
    ["next opens the picked type for the Creator", V(),
      { type: "next", mode: "priority", accountId: "a1" }, V({ type: "priority", accountId: "a1" })],
    ["next carries the quick entry's preset", V(), { type: "next", mode: "standard", accountId: null, preset: { onlineOnly: true } },
      V({ type: "standard", preset: { onlineOnly: true } })],
    ["switch swaps the type and keeps the picked Creator", OPEN,
      { type: "switch", to: "priority", accountId: "a2" }, V({ type: "priority", accountId: "a2" })],
    ["switch to an automated smart message keeps the Creator and drops preset",
      V({ type: "standard", accountId: "a1", preset: { onlineOnly: true } }),
      { type: "switch", to: "Nudge", accountId: "a2" }, V({ type: "Nudge", accountId: "a2" })],
    ["switch to the shown type is a no-op", OPEN, { type: "switch", to: "standard", accountId: "a2" }, OPEN],
    ["switch to OF mass from an Online fans entry keeps its preset", V({ type: "standard", preset: { onlineOnly: true } }),
      { type: "switch", to: "standard", accountId: "a2" }, V({ type: "standard", preset: { onlineOnly: true } })],
    ["switch to priority drops the preset", V({ type: "standard", accountId: "a1", preset: { allModels: true } }),
      { type: "switch", to: "priority", accountId: "a1" }, V({ type: "priority", accountId: "a1" })],
    ["switch with no view open is a no-op", V(), { type: "switch", to: "priority", accountId: "a2" }, V()],
    ["account updates accountId while preserving type and preset",
      V({ type: "standard", accountId: "a1", preset: { onlineOnly: true } }),
      { type: "account", accountId: "a2" },
      V({ type: "standard", accountId: "a2", preset: { onlineOnly: true } })],
    ["account clears accountId to null when All models turns on", OPEN,
      { type: "account", accountId: null }, V({ type: "standard", accountId: null })],
    ["account with no view open is a no-op", V(), { type: "account", accountId: "a2" }, V()],
    ["close clears the view", OPEN, { type: "close" }, V()],
  ];
  it.each(cases)("%s", (_label, state, action, want) => {
    expect(newMessageView(state, action)).toEqual(want);
  });

  it("account with the same accountId returns the same state reference", () => {
    expect(newMessageView(OPEN, { type: "account", accountId: "a1" })).toBe(OPEN);
  });

  it("a switch after a close opens nothing", () => {
    let s = newMessageView(OPEN, { type: "close" });
    s = newMessageView(s, { type: "switch", to: "priority", accountId: "a1" });
    expect(s).toEqual(V());
  });
});

describe("viewTypes", () => {
  it.each([
    [true, ["priority", "standard", ...AUTOMATED_MESSAGE_TYPES]],
    [false, ["standard"]],
  ] as const)(
    "priority allowed %s offers %j", (allowed, want) => expect(viewTypes(allowed)).toEqual(want),
  );

  it("identifies automated smart message types", () => {
    expect(isAutomatedType("priority")).toBe(false);
    expect(isAutomatedType("standard")).toBe(false);
    for (const t of AUTOMATED_MESSAGE_TYPES) expect(isAutomatedType(t)).toBe(true);
  });
});
