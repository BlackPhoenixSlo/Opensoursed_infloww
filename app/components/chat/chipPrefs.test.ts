import { describe, expect, it } from "vitest";

import { arrangeChips, decodeChipPrefs, defaultChipIds, moveChip, withHidden, withOrder } from "./chipPrefs";

const chips = { priority: true, who_tipped: true, pinned: true, unread_tips: false };

describe("chipPrefs", () => {
  it("default order is the row's old order", () => {
    expect(defaultChipIds(chips, [7, 8], true)).toEqual(
      ["owe-reply", "priority", "unread", "who_tipped", "pinned", "list:7", "list:8", "ai"]);
  });

  it.each<[string, string[], string[], string[]]>([
    ["no saved order", ["a", "b", "c"], [], ["a", "b", "c"]],
    ["saved order wins", ["a", "b", "c"], ["c", "a", "b"], ["c", "a", "b"]],
    ["a saved chip that is gone is skipped", ["a", "b"], ["x", "b", "a"], ["b", "a"]],
    ["a new chip lands after its default neighbour", ["a", "b", "c"], ["c", "a"], ["c", "a", "b"]],
    ["a new first chip lands first", ["n", "a", "b"], ["b", "a"], ["n", "b", "a"]],
  ])("arrange: %s", (_n, ids, order, want) => expect(arrangeChips(ids, order)).toEqual(want));

  it("moves both ways", () => {
    expect(moveChip(["a", "b", "c"], 0, 2)).toEqual(["b", "c", "a"]);
    expect(moveChip(["a", "b", "c"], 2, 0)).toEqual(["c", "a", "b"]);
  });

  it("saving one model's order keeps another model's lists in place", () => {
    expect(withOrder({ order: ["a", "list:other", "b"], hidden: ["b"] }, ["b", "a", "list:new"]))
      .toEqual({ order: ["b", "list:other", "a", "list:new"], hidden: ["b"] });
  });

  it("hide and show round-trip", () => {
    const off = withHidden({ order: [], hidden: [] }, "pinned", true);
    expect(off.hidden).toEqual(["pinned"]);
    expect(withHidden(off, "pinned", false).hidden).toEqual([]);
  });

  it.each([[null], ["{"], ["null"], ['{"order":3}']])("bad storage %s reads as default", (raw) => {
    expect(decodeChipPrefs(raw)).toEqual({ order: [], hidden: [] });
  });

  it("All can never be hidden", () => {
    expect(decodeChipPrefs('{"hidden":["all","unread","unread",4]}').hidden).toEqual(["unread"]);
  });
});
