import { describe, expect, it } from "vitest";

import { band, timeLabel } from "./thread";

const NOW = new Date("2026-11-21T10:00:00");

describe("small helpers", () => {
  it.each([
    [timeLabel(new Date("2026-11-21T09:50:00").toISOString(), NOW).startsWith("Today "), true],
    [timeLabel(new Date("2026-11-20T09:00:00").toISOString(), NOW).startsWith("Yesterday "), true],
    [band(85), "good"],
    [band(60), "fair"],
    [band(12), "poor"],
  ])("%#", (got, want) => expect(got).toEqual(want));
});
