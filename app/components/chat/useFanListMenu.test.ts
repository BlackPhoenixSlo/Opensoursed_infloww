import { describe, expect, it } from "vitest";

import { menuMaxHeight, menuPlacement } from "./useFanListMenu";

describe("menuMaxHeight", () => {
  it.each<[string, number, number, number | null]>([
    ["desktop window below Custom selector", 256, 774, 502],
    ["desktop window with search bar open", 296, 774, 462],
    ["iPhone SE viewport", 230, 667, 421],
    ["very short viewport stays inside clip boundary", 600, 650, 34],
    ["tighter than margin falls back to gap-only space", 640, 650, 6],
    ["zero space below returns 0", 650, 650, 0],
    ["unmeasured anchor returns null", 0, 774, null],
    ["unmeasured clip boundary returns null", 256, 0, null],
  ])("%s (%i, %i) -> %s", (_label, anchorBottom, clipBottom, expected) => {
    expect(menuMaxHeight(anchorBottom, clipBottom)).toBe(expected);
  });
});

describe("menuPlacement", () => {
  it.each<[string, number, number, number, number, { side: "down" | "up"; maxHeight: number } | null]>([
    ["normal room below opens downward", 220, 256, 0, 774, { side: "down", maxHeight: 502 }],
    ["trigger at bottom clip with room above opens upward", 614, 650, 0, 650, { side: "up", maxHeight: 598 }],
    ["short room below with more room above opens upward inside .h-chat", 564, 600, 44, 650, { side: "up", maxHeight: 504 }],
    ["short room below and less room above stays downward", 60, 96, 44, 150, { side: "down", maxHeight: 38 }],
    ["unmeasured anchor returns null", 0, 0, 0, 650, null],
  ])("%s", (_label, top, bottom, clipTop, clipBottom, want) => {
    expect(menuPlacement(top, bottom, clipTop, clipBottom)).toEqual(want);
  });
});
