import { afterAll, beforeAll, describe, expect, it } from "vitest";

import {
  canSubmit, customDateReducer, dateTabLabel, initCustomDate, timeTabLabel, toSchedule,
  type Action, type CustomDate,
} from "./customDate";
import { monthLabel } from "@/components/ui/IfCalendar";

const NOW = new Date(2026, 11, 17, 2, 47);
const run = (actions: Action[], from: CustomDate = initCustomDate("", NOW)) => actions.reduce(customDateReducer, from);

describe("initCustomDate", () => {
  it("empty value starts on today at the current time, date tab", () => {
    const s = initCustomDate("", NOW);
    expect(s).toMatchObject({ tab: "date", month: "2026-12", day: "2026-12-17", hour: 2, minute: 47, pm: false, min: "2026-12-17" });
    expect([dateTabLabel(s), timeTabLabel(s), monthLabel(s.month)]).toEqual(["December 17", "2:47 AM", "Dec 2026"]);
  });

  it.each<[string, Partial<CustomDate>]>([
    ["2027-03-05T15:05", { month: "2027-03", day: "2027-03-05", hour: 3, minute: 5, pm: true }],
    ["2027-03-05T00:30", { day: "2027-03-05", hour: 12, minute: 30, pm: false }],
    ["2027-03-05T12:00", { day: "2027-03-05", hour: 12, minute: 0, pm: true }],
  ])("a set value %s reopens on it", (value, want) => {
    const s = initCustomDate(value, NOW);
    expect(s).toMatchObject(want);
    expect(toSchedule(s)).toBe(value);
  });
});

describe("customDateReducer", () => {
  it.each<[string, Action[], string]>([
    ["pick a day keeps the time", [{ type: "day", day: "2026-12-18" }], "2026-12-18T02:47"],
    ["past day refused", [{ type: "day", day: "2026-12-16" }], "2026-12-17T02:47"],
    ["switch tab, set time", [{ type: "day", day: "2026-12-20" }, { type: "tab", tab: "time" }, { type: "hour", hour: 3 },
      { type: "minute", minute: 5 }, { type: "meridiem", pm: true }], "2026-12-20T15:05"],
    ["12 AM is midnight", [{ type: "day", day: "2026-12-20" }, { type: "hour", hour: 12 }, { type: "minute", minute: 0 }], "2026-12-20T00:00"],
    ["12 PM is noon", [{ type: "day", day: "2026-12-20" }, { type: "hour", hour: 12 }, { type: "meridiem", pm: true }], "2026-12-20T12:47"],
    ["a day in another month moves the month", [{ type: "day", day: "2027-01-02" }], "2027-01-02T02:47"],
  ])("%s", (_n, actions, want) => {
    expect(toSchedule(run(actions))).toBe(want);
  });

  it.each<[Action[], string]>([
    [[{ type: "month", by: 1 }], "2027-01"],
    [[{ type: "month", by: -1 }], "2026-11"],
    [[{ type: "month", by: 12 }], "2027-12"],
    [[{ type: "day", day: "2027-01-02" }], "2027-01"],
  ])("month after %j is %s", (actions, want) => {
    expect(run(actions).month).toBe(want);
  });

  it("tab switch only moves the tab", () => {
    const s = run([{ type: "tab", tab: "time" }]);
    expect(s.tab).toBe("time");
    expect(toSchedule(s)).toBe("2026-12-17T02:47");
  });

  it("a refused day keeps the same state object", () => {
    const s = initCustomDate("", NOW);
    expect(customDateReducer(s, { type: "day", day: "2026-12-01" })).toBe(s);
  });
});

describe("canSubmit", () => {
  it.each<[string, Action[], boolean]>([
    ["now is not in the future", [], false],
    ["a minute later", [{ type: "minute", minute: 48 }], true],
    ["earlier today", [{ type: "hour", hour: 1 }], false],
    ["tomorrow", [{ type: "day", day: "2026-12-18" }], true],
  ])("%s", (_n, actions, want) => {
    expect(canSubmit(run(actions), NOW)).toBe(want);
  });
});

describe("canSubmit across Ljubljana DST", () => {
  const tz = process.env.TZ;
  beforeAll(() => { process.env.TZ = "Europe/Ljubljana"; });
  afterAll(() => { if (tz === undefined) delete process.env.TZ; else process.env.TZ = tz; });
  const at = (value: string) => initCustomDate(value, new Date(2027, 0, 1));

  it("a spring-forward gap time does not exist, so it is refused", () => {
    expect(canSubmit(at("2027-03-28T02:30"), new Date(2027, 2, 27, 12))).toBe(false);
    expect(canSubmit(at("2027-03-28T03:30"), new Date(2027, 2, 27, 12))).toBe(true);
  });

  it("a fall-back repeated time already passed is refused although its string is later", () => {
    const secondTwoFifteen = new Date(Date.UTC(2027, 9, 31, 1, 15));
    expect(canSubmit(at("2027-10-31T02:30"), secondTwoFifteen)).toBe(false);
  });
});
