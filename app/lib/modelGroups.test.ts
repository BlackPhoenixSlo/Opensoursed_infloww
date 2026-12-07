import { describe, expect, it } from "vitest";

import {
  activeModelGroup, inModelGroup, isResolvedModelGroupKey, modelGroupStorageKey, parseModelGroups,
  withActiveModelGroup, withModelGroup, withoutModelGroup, type ModelGroups,
} from "./modelGroups";

const g1 = { id: "g1", name: "Day", accountIds: ["a", "b"] };
const g2 = { id: "g2", name: "Night", accountIds: ["c"] };
const store: ModelGroups = { groups: [g1, g2], active: "g1" };

describe("parseModelGroups", () => {
  it.each<[string | null, ModelGroups]>([
    [null, { groups: [], active: null }],
    ["not json", { groups: [], active: null }],
    ["[]", { groups: [], active: null }],
    ['{"groups":"x"}', { groups: [], active: null }],
    [JSON.stringify(store), store],
    [JSON.stringify({ groups: [g1, { id: 2, name: "bad", accountIds: [] }], active: "g1" }), { groups: [g1], active: "g1" }],
    [JSON.stringify({ groups: [g1], active: "gone" }), { groups: [g1], active: null }],
  ])("%s", (raw, want) => {
    expect(parseModelGroups(raw)).toEqual(want);
  });
});

describe("store edits", () => {
  it.each<[string, ModelGroups, ModelGroups]>([
    ["add", withModelGroup({ groups: [g1], active: null }, g2), { groups: [g1, g2], active: null }],
    ["replace in place", withModelGroup(store, { ...g1, name: "Early" }), { groups: [{ ...g1, name: "Early" }, g2], active: "g1" }],
    ["remove the active one clears active", withoutModelGroup(store, "g1"), { groups: [g2], active: null }],
    ["remove another keeps active", withoutModelGroup(store, "g2"), { groups: [g1], active: "g1" }],
    ["pick", withActiveModelGroup(store, "g2"), { ...store, active: "g2" }],
    ["pick none", withActiveModelGroup(store, null), { ...store, active: null }],
    ["pick unknown is ignored", withActiveModelGroup(store, "gone"), store],
  ])("%s", (_name, got, want) => {
    expect(got).toEqual(want);
  });

  it("an unchanged pick keeps the same object", () => {
    expect(withActiveModelGroup(store, "g1")).toBe(store);
    expect(activeModelGroup(store)).toBe(g1);
  });
});

describe("inModelGroup", () => {
  const rows = [{ id: "a" }, { id: "b" }, { id: "c" }];
  it.each<[string, string[] | null, string[]]>([
    ["no group", null, ["a", "b", "c"]],
    ["group", ["c", "a"], ["a", "c"]],
    ["empty intersection = no group", ["x"], ["a", "b", "c"]],
  ])("%s", (_name, ids, want) => {
    expect(inModelGroup(rows, ids && new Set(ids)).map((r) => r.id)).toEqual(want);
  });
});

it("keeps a resolved Employee's groups through sign-out, never the anonymous fallback's", () => {
  expect(modelGroupStorageKey("7")).toBe("chatterly:modelGroups:7");
  expect(isResolvedModelGroupKey(modelGroupStorageKey("7"))).toBe(true);
  expect(isResolvedModelGroupKey(modelGroupStorageKey("anon"))).toBe(false);
});
