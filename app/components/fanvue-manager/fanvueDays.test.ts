import { describe, expect, it } from "vitest";

import { defaultRange, localDay } from "./fanvueDays";

describe("localDay", () => {
  it.each([
    [new Date(2026, 11, 1, 0, 5), "2026-12-01"],
    [new Date(2026, 10, 30, 23, 55), "2026-11-30"],
    [new Date(2024, 1, 29, 0, 0), "2024-02-29"],
  ])("%s is the user's own calendar day %s, not the UTC day", (now, day) => {
    expect(localDay(now)).toBe(day);
  });
});

describe("defaultRange", () => {
  it.each([
    ["2026-11-30", 30, "2026-11-01"],
    ["2026-03-01", 30, "2026-01-31"],
    ["2024-03-29", 30, "2024-02-29"],
    ["2026-12-01", 7, "2026-11-25"],
  ])("ending %s over %i days starts %s (inclusive)", (today, days, from) => {
    expect(defaultRange(today, days)).toEqual({ from, to: today });
  });
});
