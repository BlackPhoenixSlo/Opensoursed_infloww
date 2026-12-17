import { afterEach, describe, expect, it, vi } from "vitest";

import { setRelayOffset } from "./ageClock";
import { ALERT_FRESH_MS, SALE_SOUND_FRESH_MS, alertFresh, saleSoundFresh } from "./alertFresh";

const NOW = Date.parse("2026-12-09T12:00:00.000Z");

describe("alertFresh", () => {
  it.each([
    ["missing", undefined, false],
    ["null", null, false],
    ["empty", "", false],
    ["blank", "  ", false],
    ["garbage", "not a date", false],
    ["NaN ms", NaN, false],
    ["object", {}, false],
    ["1 min old ISO", "2026-12-09T11:59:00.000Z", true],
    ["1 min old offset", "2026-12-09T12:59:00+01:00", true],
    ["zone-less UTC", "2026-12-09 11:58:00.123456", true],
    ["exactly 5 min", "2026-12-09T11:55:00.000Z", true],
    ["6 min old", "2026-12-09T11:54:00.000Z", false],
    ["6 min ahead", "2026-12-09T12:06:00.000Z", false],
    ["fresh ms", NOW - 1_000, true],
    ["stale ms", NOW - ALERT_FRESH_MS - 1, false],
  ])("%s", (_n, at, want) => {
    expect(alertFresh(at, NOW)).toBe(want);
  });
});

describe("saleSoundFresh", () => {
  it.each([
    ["1 min old", "2026-12-09T11:59:00.000Z", true],
    ["slow poll + minute cut (360 s)", "2026-12-09T11:54:00.000Z", true],
    ["9 min old", "2026-12-09T11:51:00.000Z", true],
    ["29 min old", "2026-12-09T11:31:00.000Z", true],
    ["31 min old", "2026-12-09T11:29:00.000Z", false],
    ["garbage", "not a date", false],
    ["exactly the window", NOW - SALE_SOUND_FRESH_MS, true],
    ["window + 1 ms", NOW - SALE_SOUND_FRESH_MS - 1, false],
  ])("%s", (_n, at, want) => {
    expect(saleSoundFresh(at, NOW)).toBe(want);
  });

  it("DM freshness stays at 5 min", () => {
    expect(alertFresh("2026-12-09T11:54:00.000Z", NOW)).toBe(false);
  });
});

describe("alertFresh on a skewed local clock", () => {
  const SKEW = 3 * 60 * 60_000;
  afterEach(() => {
    setRelayOffset(0);
    vi.useRealTimers();
  });

  it.each([
    ["PC clock 3 h ahead", SKEW],
    ["PC clock 3 h behind", -SKEW],
  ])("%s: a fresh DM still counts by the Relay clock", (_n, skew) => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW + skew);
    setRelayOffset(skew);
    expect(alertFresh("2026-12-09T11:59:00.000Z")).toBe(true);
    expect(alertFresh("2026-12-09T11:50:00.000Z")).toBe(false);
  });
});
