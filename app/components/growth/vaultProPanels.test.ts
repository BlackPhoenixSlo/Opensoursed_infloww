import { describe, expect, it } from "vitest";

import { addMediaShown, initialPanels, panelsReducer } from "@/components/growth/vaultProPanels";

describe("panelsReducer", () => {
  it.each([
    ["addMedia", { addMedia: true, tools: false }],
    ["tools", { addMedia: false, tools: true }],
  ] as const)("toggle %s opens only that panel", (panel, want) => {
    expect(panelsReducer(initialPanels, { type: "toggle", panel })).toEqual(want);
  });

  it("toggling twice closes again", () => {
    const once = panelsReducer(initialPanels, { type: "toggle", panel: "tools" });
    expect(panelsReducer(once, { type: "toggle", panel: "tools" })).toEqual(initialPanels);
  });
});

describe("addMediaShown", () => {
  it.each([
    [false, false, false, false],
    [true, false, false, true],
    [false, true, false, true],
    [false, false, true, true],
  ])("open=%s tour=%s busy=%s → %s", (open, tour, uploadBusy, want) => {
    expect(addMediaShown({ addMedia: open, tools: false }, { tour, uploadBusy })).toBe(want);
  });
});
