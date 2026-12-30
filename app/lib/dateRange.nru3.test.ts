import { afterEach, describe, expect, it, vi } from "vitest";

import { periodWindow, presetRange, toLocalIso } from "@/lib/dateRange";

describe("dateRange Intl.DateTimeFormat caching (NRU3)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("constructs at most one Intl.DateTimeFormat per distinct timeZone across repeated range computations", () => {
    vi.useFakeTimers({ now: new Date("2026-11-10T15:00:00Z") });
    const ctor = vi.spyOn(Intl, "DateTimeFormat");
    const tz = "America/Chicago";

    for (let i = 0; i < 12; i++) {
      const [from, to] = presetRange("30d", tz);
      toLocalIso(from, false, tz);
      toLocalIso(to, true, tz);
      periodWindow("last30Days", tz, "monday");
    }

    expect(ctor.mock.calls.length).toBeLessThanOrEqual(1);
  });

  it("keeps exact DST-spanning results identical across cached timezones", () => {
    expect(toLocalIso("2026-11-01T01:00", false, "America/New_York")).toBe("2026-11-01T05:00:00.000Z");
    expect(toLocalIso("2026-11-01T01:00", true, "America/New_York")).toBe("2026-11-01T06:59:59.999Z");
    expect(toLocalIso("2026-10-01T15:00", false, "Asia/Kolkata")).toBe("2026-10-01T09:30:00.000Z");
    expect(toLocalIso("2026-10-01", false, "UTC")).toBe("2026-10-01T00:00:00.000Z");
  });

  it("follows system timezone changes when timeZone is null/undefined", () => {
    const prevTz = process.env.TZ;
    try {
      process.env.TZ = "America/New_York";
      expect(toLocalIso("2026-12-29", false, null)).toBe("2026-12-29T05:00:00.000Z");

      process.env.TZ = "Asia/Tokyo";
      expect(toLocalIso("2026-12-29", false, null)).toBe("2026-12-28T15:00:00.000Z");
      expect(toLocalIso("2026-12-29", false, undefined)).toBe("2026-12-28T15:00:00.000Z");
    } finally {
      if (prevTz === undefined) delete process.env.TZ;
      else process.env.TZ = prevTz;
    }
  });
});
