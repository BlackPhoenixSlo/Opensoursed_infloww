import { afterEach, describe, expect, it, vi } from "vitest";

import { datePresets } from "@/components/home/reportsMath";
import {
  PRESET_DAYS, addDayStr, dateBounds, periodWindow, presetRange, priorRange, shiftYears, toLocalIso,
} from "@/lib/dateRange";

describe("the Dashboard's Last 30 days is Creator reports' Last 30 days (#13)", () => {
  afterEach(() => vi.useRealTimers());
  it.each([
    ["New York, across the November DST change", "2026-11-10T15:00:00Z", "America/New_York"],
    ["Ljubljana, across the March DST change", "2026-04-10T08:00:00Z", "Europe/Ljubljana"],
    ["Honolulu late evening (already tomorrow in UTC)", "2026-10-16T08:30:00Z", "Pacific/Honolulu"],
    ["UTC", "2026-10-16T12:00:00Z", "UTC"],
  ])("%s", (_name, now, tz) => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(now));
    const [from, to] = datePresets(tz).find((p) => p.key === "last30")!.days;
    const creatorReports = [toLocalIso(from, false, tz), toLocalIso(to, true, tz)];
    expect(periodWindow("last30Days", tz, "monday")).toEqual(creatorReports);
    expect(periodWindow("last30Days", tz, "sunday")).toEqual(creatorReports);
  });
});

describe("presetRange", () => {
  afterEach(() => vi.useRealTimers());

  it("covers exactly N calendar days, today included", () => {
    vi.useFakeTimers({ now: new Date("2026-10-20T12:00:00Z") });
    expect(presetRange("day", "UTC")).toEqual(["2026-10-20", "2026-10-20"]);
    expect(presetRange("7d", "UTC")).toEqual(["2026-10-14", "2026-10-20"]);
    expect(presetRange("30d", "UTC")).toEqual(["2026-09-21", "2026-10-20"]);
    expect(presetRange("90d", "UTC")).toEqual(["2026-07-23", "2026-10-20"]);
    expect(presetRange("365d", "UTC")).toEqual(["2025-10-21", "2026-10-20"]);
    for (const p of ["day", "7d", "30d", "90d", "365d"] as const) {
      const [from, to] = presetRange(p, "UTC");
      expect((Date.parse(to) - Date.parse(from)) / 86_400_000 + 1).toBe(PRESET_DAYS[p]);
    }
  });

  it.each([
    ["2026-12-05T12:00:00Z", "UTC", ["2026-12-01", "2026-12-05"], ["2026-11-01", "2026-11-30"]],
    ["2026-01-01T03:00:00Z", "UTC", ["2026-01-01", "2026-01-01"], ["2025-12-01", "2025-12-31"]],
    ["2026-03-01T03:00:00Z", "America/New_York", ["2026-02-01", "2026-02-28"], ["2026-01-01", "2026-01-31"]],
    ["2028-03-10T12:00:00Z", "UTC", ["2028-03-01", "2028-03-10"], ["2028-02-01", "2028-02-29"]],
  ])("this/last month at %s %s", (now, tz, thisMonth, lastMonth) => {
    vi.useFakeTimers({ now: new Date(now) });
    expect(presetRange("thisMonth", tz)).toEqual(thisMonth);
    expect(presetRange("lastMonth", tz)).toEqual(lastMonth);
  });
});

describe("dateBounds", () => {
  afterEach(() => vi.useRealTimers());

  it("runs a year back to two days ahead", () => {
    vi.useFakeTimers({ now: new Date("2026-10-20T12:00:00Z") });
    expect(dateBounds("UTC")).toEqual(["2025-10-20", "2026-10-22"]);
  });

  it("gives a real day on Feb 29", () => {
    vi.useFakeTimers({ now: new Date("2028-02-29T12:00:00Z") });
    expect(dateBounds("UTC")).toEqual(["2027-03-01", "2028-03-02"]);
    expect(shiftYears("2028-02-29", 1)).toBe("2029-03-01");
    expect(shiftYears("2027-03-01", 1)).toBe("2028-03-01");
  });
});

describe("toLocalIso at hour precision", () => {
  it("places the hour in a zone half an hour off UTC", () => {
    expect(toLocalIso("2026-10-01T15:00", false, "Asia/Kolkata")).toBe("2026-10-01T09:30:00.000Z");
    expect(toLocalIso("2026-10-01T09:00", true, "Asia/Kolkata")).toBe("2026-10-01T04:29:59.999Z");
  });

  it("starts the hour a daylight-saving end repeats at its first run and ends it after its second", () => {
    expect(toLocalIso("2026-11-01T01:00", false, "America/New_York")).toBe("2026-11-01T05:00:00.000Z");
    expect(toLocalIso("2026-11-01T01:00", true, "America/New_York")).toBe("2026-11-01T06:59:59.999Z");
    expect(toLocalIso("2026-11-01T02:00", false, "America/New_York")).toBe("2026-11-01T07:00:00.000Z");
  });

  it("still passes an instant through", () => {
    expect(toLocalIso("2026-10-01T09:30:00.000Z", false, "Asia/Kolkata")).toBe("2026-10-01T09:30:00.000Z");
  });
});

describe("priorRange", () => {
  it("compares month presets on calendar boundaries", () => {
    expect(priorRange("2026-11-01", "2026-11-30", "lastMonth")).toEqual(["2026-10-01", "2026-10-31"]);
    expect(priorRange("2026-03-01", "2026-03-31", "thisMonth")).toEqual(["2026-02-01", "2026-02-28"]);
    expect(priorRange("2026-01-01", "2026-01-05", "thisMonth")).toEqual(["2025-12-01", "2025-12-05"]);
  });

  it("gives whole days for whole days, placed per day across a daylight-saving end", () => {
    expect(priorRange("2026-10-08", "2026-10-14")).toEqual(["2026-10-01", "2026-10-07"]);
    const [f, t] = priorRange("2026-11-01", "2026-11-07")!;
    expect([f, t]).toEqual(["2026-10-25", "2026-10-31"]);
    expect([toLocalIso(f, false, "America/New_York"), toLocalIso(t, true, "America/New_York")])
      .toEqual(["2026-10-25T04:00:00.000Z", "2026-11-01T03:59:59.999Z"]);
  });

  it("keeps the wall-clock hours of an hour-precision range", () => {
    expect(priorRange("2026-10-13T15:00", "2026-10-14T09:00")).toEqual(["2026-10-12T20:00", "2026-10-13T14:00"]);
    expect(priorRange("2026-10-13T06:00", "2026-10-14")).toEqual(["2026-10-11T12:00", "2026-10-13T05:00"]);
  });

  it("has none without both ends or with the end first", () => {
    expect(priorRange(null, "2026-10-14")).toBeNull();
    expect(priorRange("2026-10-14", "2026-10-13")).toBeNull();
  });
});

describe("addDayStr (FanReportsCard's and frameDates' `addDays`, moved)", () => {
  function legacyFrameDates(day: string, n: number): string {
    const d = new Date(`${day}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }
  it.each([
    ["2026-01-31", 1, "2026-02-01"],
    ["2026-12-31", 1, "2027-01-01"],
    ["2028-02-28", 1, "2028-02-29"],
    ["2027-02-28", 1, "2027-03-01"],
    ["2026-03-08", 1, "2026-03-09"],
    ["2026-03-08", -1, "2026-03-07"],
    ["2026-11-01", 1, "2026-11-02"],
    ["2026-03-01", -1, "2026-02-28"],
    ["2026-01-01", -1, "2025-12-31"],
    ["2026-05-15", 0, "2026-05-15"],
    ["2026-03-15", -30, "2026-02-13"],
  ])("addDayStr(%s, %i) is %s", (day, n, want) => {
    expect(addDayStr(day, n)).toBe(want);
    expect(addDayStr(day, n)).toBe(legacyFrameDates(day, n));
  });
});
