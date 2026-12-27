import { describe, expect, it } from "vitest";

import { ONE_ROW_MIN_PX, REJOIN_MARGIN_PX, SHORT_NAME_MIN_PX, TAB_MAX_PX, stripLayout } from "./stripLayout";

describe("stripLayout", () => {
  it.each([
    ["unmeasured strip: names, one row", 0, 12, "two", "full", 1, 12],
    ["names fit in one row: one row even with two rows on", 1600, 12, "two", "full", 1, 12],
    ["names do not fit: two rows, each tab twice as wide", 1000, 12, "two", "full", 2, 6],
    ["odd count: the first row holds the extra tab", 1000, 13, "two", "full", 2, 7],
    ["two rows off: short names", 1152, 12, "one", "short", 1, 12],
    ["two rows off, narrow: short names stay", 700, 12, "one", "short", 1, 12],
    ["two rows, just under the auto split: short names stay", 950, 20, "two", "short", 2, 10],
    ["two rows narrow: short names stay", 600, 12, "two", "short", 2, 6],
    ["twenty Creators in a laptop strip: short names in two rows", 970, 20, "two", "short", 2, 10],
    ["no room at all: short names, the strip scrolls", 300, 12, "two", "short", 2, 6],
    ["one Creator never takes two rows", 100, 1, "two", "short", 1, 1],
    ["auto, few Creators: short names stay in one row", 300, 3, "auto", "short", 1, 3],
    ["auto, too many for letters: two rows", 700, 12, "auto", "short", 2, 6],
    ["auto, names fit: one row", 1600, 12, "auto", "full", 1, 12],
  ] as const)("%s", (_, width, count, pref, density, rows, columns) => {
    expect(stripLayout(width, count, pref)).toEqual({ density, rows, columns });
  });

  it.each([
    ["auto, just past the split: stays two rows", 1200, 12, "auto", 2],
    ["auto, past the margin: back to one row", 1600, 12, "auto", 1],
    ["two, just past the split: stays two rows", 1700, 12, "two", 2],
    ["two, past the margin: back to one row", 2100, 12, "two", 1],
    ["one never splits", 100, 12, "one", 1],
  ] as const)("already two rows, %s", (_, width, count, pref, rows) => {
    expect(stripLayout(width, count, pref, true).rows).toBe(rows);
  });

  it("fixed control-width delta never flaps for small or large tab counts and 2 tabs can still rejoin", () => {
    const DELTA = 110;
    for (const count of [2, 3, 4, 6, 12]) {
      for (const pref of ["auto", "two"] as const) {
        const base = pref === "two" ? ONE_ROW_MIN_PX : SHORT_NAME_MIN_PX;
        const w1 = count * base - 4;
        expect(stripLayout(w1, count, pref, false).rows).toBe(2);
        expect(stripLayout(w1 + DELTA, count, pref, true).rows).toBe(2);
      }
    }
    expect(stripLayout(2 * TAB_MAX_PX, 2, "two", true).rows).toBe(1);
    expect(stripLayout(1450, 12, "auto", true).rows).toBe(1);
    expect(REJOIN_MARGIN_PX).toBeGreaterThanOrEqual(DELTA);
  });
});
