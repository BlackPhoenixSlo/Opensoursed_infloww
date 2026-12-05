import { describe, expect, it } from "vitest";

import { stripLayout } from "./stripLayout";

describe("stripLayout", () => {
  it.each([
    ["unmeasured strip: names, one row", 0, 12, true, "full", 1, 12],
    ["names fit in one row: one row even with two rows on", 1600, 12, true, "full", 1, 12],
    ["names do not fit: two rows, each tab twice as wide", 1000, 12, true, "full", 2, 6],
    ["odd count: the first row holds the extra tab", 1000, 13, true, "full", 2, 7],
    ["two rows off: short names", 1152, 12, false, "short", 1, 12],
    ["two rows off, no room for letters: pictures only", 700, 12, false, "tight", 1, 12],
    ["tracks too narrow for both pills", 950, 20, true, "tight", 2, 10],
    ["two rows narrow: short names stay", 600, 12, true, "short", 2, 6],
    ["twenty Creators in a laptop strip: short names in two rows", 970, 20, true, "short", 2, 10],
    ["no room for letters: pictures only", 300, 12, true, "tight", 2, 6],
    ["one Creator never takes two rows", 100, 1, true, "short", 1, 1],
  ] as const)("%s", (_, width, count, twoRows, density, rows, columns) => {
    expect(stripLayout(width, count, twoRows)).toEqual({ density, rows, columns });
  });
});
