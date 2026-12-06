import { describe, expect, it } from "vitest";

import { hoverAllowed, IDLE, scrubFraction, scrubReducer, type ScrubAction, type ScrubState } from "./tileScrub";

const live = (over: Partial<ScrubState> = {}): ScrubState => ({ ...IDLE, liveId: 1, ...over });

describe("scrubReducer", () => {
  it.each<[string, ScrubState, ScrubAction, ScrubState]>([
    ["open from idle", IDLE, { type: "open", id: 1 }, live()],
    ["open another tile replaces the live one", live({ duration: 9, at: 3, frame: true }), { type: "open", id: 2 }, { ...IDLE, liveId: 2 }],
    ["re-open same tile keeps its state", live({ at: 3 }), { type: "open", id: 1 }, live({ at: 3 })],
    ["close the live tile", live({ at: 3 }), { type: "close", id: 1 }, IDLE],
    ["stale close from another tile is ignored", live(), { type: "close", id: 2 }, live()],
    ["meta sets duration", live(), { type: "meta", id: 1, duration: 12 }, live({ duration: 12 })],
    ["NaN duration reads 0", live(), { type: "meta", id: 1, duration: NaN }, live()],
    ["frame marks first frame", live(), { type: "frame", id: 1 }, live({ frame: true })],
    ["seek clamps to duration", live({ duration: 10 }), { type: "seek", id: 1, at: 14 }, live({ duration: 10, at: 10 })],
    ["seek clamps below 0", live({ duration: 10 }), { type: "seek", id: 1, at: -2 }, live({ duration: 10, at: 0 })],
    ["stale seek ignored", live(), { type: "seek", id: 2, at: 4 }, live()],
  ])("%s", (_n, s, a, want) => {
    expect(scrubReducer(s, a)).toEqual(want);
  });

  it("hover storyboard is off only for the live tile", () => {
    expect(hoverAllowed(live(), 1)).toBe(false);
    expect(hoverAllowed(live(), 2)).toBe(true);
    expect(hoverAllowed(IDLE, 1)).toBe(true);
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
