import { describe, expect, it } from "vitest";
import { nextLevel } from "./useStripDensity";

describe("nextLevel", () => {
  it.each([
    [0, false, false, 0],
    [0, true, false, 1],
    [1, true, false, 2],
    [2, true, false, 2],
    [2, false, true, 0],
    [1, true, true, 0],
  ])("level %i overflowing %s reset %s → %i", (level, over, reset, want) => {
    expect(nextLevel(level, over, reset)).toBe(want);
  });
});
