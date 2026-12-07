import { describe, expect, it } from "vitest";

import { IDLE, scrubFraction, scrubReducer, type ScrubAction, type ScrubState } from "./tileScrub";

const state = (over: Partial<ScrubState> = {}): ScrubState => ({ ...IDLE, ...over });

describe("scrubReducer", () => {
  it.each<[string, ScrubState, ScrubAction, ScrubState]>([
    ["meta sets duration", state(), { type: "meta", duration: 12 }, state({ duration: 12 })],
    ["NaN duration reads 0", state(), { type: "meta", duration: NaN }, state()],
    ["frame marks first frame", state(), { type: "frame" }, state({ frame: true })],
    ["seek clamps to duration", state({ duration: 10 }), { type: "seek", at: 14 }, state({ duration: 10, at: 10 })],
    ["seek clamps below 0", state({ duration: 10 }), { type: "seek", at: -2 }, state({ duration: 10, at: 0 })],
  ])("%s", (_n, s, a, want) => {
    expect(scrubReducer(s, a)).toEqual(want);
  });
});

describe("scrubFraction", () => {
  it.each([
    [50, 0, 100, 0.5],
    [-20, 0, 100, 0],
    [180, 0, 100, 1],
    [130, 100, 60, 0.5],
    [10, 0, 0, 0],
  ])("x=%d left=%d width=%d → %d", (x, left, width, want) => {
    expect(scrubFraction(x, left, width)).toBe(want);
  });
});
