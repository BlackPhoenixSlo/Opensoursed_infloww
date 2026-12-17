import { describe, expect, it } from "vitest";

import { extrasDraft } from "./SmartMessageFields";
import { scheduleSummary } from "./scheduleSummary";

const START = "2026-07-01T09:00:00.000Z";
const END = "2026-08-01T09:30:00.000Z";
const base = extrasDraft({});

describe("scheduleSummary", () => {
  it.each([
    ["every, immediate, never", { frequency: "every" as const }, true,
      ["Every time it's triggered", "Effective immediately, expires never"]],
    ["once, immediate, never", { frequency: "once" as const }, true,
      ["Once", "Effective immediately, expires never"]],
    ["no frequency support", { frequency: "every" as const }, false,
      ["Effective immediately, expires never"]],
    ["starts on a date", { startsOn: true, startsAt: START }, true,
      ["Once", "Effective 2026-07-01 11:00, expires never"]],
    ["ends on a date", { endsOn: true, endsAt: END }, true,
      ["Once", "Effective immediately, expires 2026-08-01 11:30"]],
    ["both dates", { frequency: "every" as const, startsOn: true, startsAt: START, endsOn: true, endsAt: END }, true,
      ["Every time it's triggered", "Effective 2026-07-01 11:00, expires 2026-08-01 11:30"]],
    ["date picked but switched off", { startsOn: false, startsAt: START, endsOn: false, endsAt: END }, true,
      ["Once", "Effective immediately, expires never"]],
    ["scheduled with no date yet", { startsOn: true, startsAt: null, endsOn: true, endsAt: null }, true,
      ["Once", "Effective on a date to pick, expires on a date to pick"]],
  ])("%s", (_, patch, frequency, want) => {
    expect(scheduleSummary({ ...base, ...patch }, "Europe/Berlin", { frequency })).toEqual(want);
  });

  it("reads dates in the given time zone", () => {
    expect(scheduleSummary({ ...base, startsOn: true, startsAt: START }, "America/New_York")[0])
      .toBe("Effective 2026-07-01 05:00, expires never");
  });
});
