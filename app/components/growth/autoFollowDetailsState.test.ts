import { describe, expect, it } from "vitest";
import {
  INITIAL_DETAILS_STATE,
  autoFollowDetailsReducer,
  buildRecordQuery,
  type AutoFollowDetailsAction,
  type AutoFollowDetailsState,
} from "@/components/growth/autoFollowDetailsState";

const TODAY = "2026-10-18";

describe("autoFollowDetailsReducer", () => {
  const cases: Array<[string, AutoFollowDetailsState, AutoFollowDetailsAction, Partial<AutoFollowDetailsState>]> = [
    [
      "period Today sets from/to and resets page",
      { ...INITIAL_DETAILS_STATE, page: 3 },
      { type: "period", period: "today", today: TODAY },
      { period: "today", from: "2026-10-18", to: "2026-10-18", page: 1 },
    ],
    [
      "period Yesterday sets yesterday range",
      INITIAL_DETAILS_STATE,
      { type: "period", period: "yesterday", today: TODAY },
      { period: "yesterday", from: "2026-10-17", to: "2026-10-17", page: 1 },
    ],
    [
      "period 7d sets 7-day inclusive range",
      INITIAL_DETAILS_STATE,
      { type: "period", period: "7d", today: TODAY },
      { period: "7d", from: "2026-10-12", to: "2026-10-18", page: 1 },
    ],
    [
      "period 30d sets 30-day inclusive range",
      INITIAL_DETAILS_STATE,
      { type: "period", period: "30d", today: TODAY },
      { period: "30d", from: "2026-09-19", to: "2026-10-18", page: 1 },
    ],
    [
      "period Total clears date range",
      { ...INITIAL_DETAILS_STATE, period: "7d", from: "2026-10-12", to: "2026-10-18", page: 2 },
      { type: "period", period: "total", today: TODAY },
      { period: "total", from: "", to: "", page: 1 },
    ],
    [
      "custom range switches period to custom and resets page",
      { ...INITIAL_DETAILS_STATE, period: "today", from: "2026-10-18", to: "2026-10-18", page: 4 },
      { type: "range", from: "2026-10-01", to: "2026-10-10" },
      { period: "custom", from: "2026-10-01", to: "2026-10-10", page: 1 },
    ],
    [
      "clearing both range inputs returns period to total",
      { ...INITIAL_DETAILS_STATE, period: "custom", from: "2026-10-01", to: "2026-10-10" },
      { type: "range", from: "", to: "" },
      { period: "total", from: "", to: "", page: 1 },
    ],
    [
      "reset clears range and returns period to total while keeping sort",
      { period: "custom", from: "2026-10-01", to: "2026-10-10", sort: "spend", order: "asc", page: 3 },
      { type: "reset" },
      { period: "total", from: "", to: "", sort: "spend", order: "asc", page: 1 },
    ],
    [
      "sort on current key flips order and resets page",
      { ...INITIAL_DETAILS_STATE, sort: "followed_at", order: "desc", page: 2 },
      { type: "sort", key: "followed_at" },
      { sort: "followed_at", order: "asc", page: 1 },
    ],
    [
      "sort on new key defaults to desc and resets page",
      { ...INITIAL_DETAILS_STATE, sort: "followed_at", order: "asc", page: 2 },
      { type: "sort", key: "spend" },
      { sort: "spend", order: "desc", page: 1 },
    ],
    [
      "page updates page and clamps below 1",
      INITIAL_DETAILS_STATE,
      { type: "page", page: 0 },
      { page: 1 },
    ],
    [
      "page moves to requested page",
      INITIAL_DETAILS_STATE,
      { type: "page", page: 3 },
      { page: 3 },
    ],
  ];

  it.each(cases)("%s", (_label, initial, action, want) => {
    expect(autoFollowDetailsReducer(initial, action)).toMatchObject(want);
  });
});

describe("buildRecordQuery", () => {
  it.each<[string, string, string, string, string | null, string | null]>([
    ["no range", "", "", "UTC", null, null],
    ["UTC day", "2026-10-18", "2026-10-18", "UTC", "2026-10-18T00:00:00.000Z", "2026-10-19T00:00:00.000Z"],
    ["New York day", "2026-10-18", "2026-10-18", "America/New_York", "2026-10-18T04:00:00.000Z", "2026-10-19T04:00:00.000Z"],
    ["New York fall-back day (25 h)", "2026-11-01", "2026-11-01", "America/New_York", "2026-11-01T04:00:00.000Z", "2026-11-02T05:00:00.000Z"],
    ["New York spring-forward day (23 h)", "2026-03-08", "2026-03-08", "America/New_York", "2026-03-08T05:00:00.000Z", "2026-03-09T04:00:00.000Z"],
    ["open start", "", "2026-10-18", "UTC", null, "2026-10-19T00:00:00.000Z"],
  ])("%s: start inclusive, end = next local midnight (server filters < end)", (_l, from, to, tz, start, end) => {
    const q = buildRecordQuery({ ...INITIAL_DETAILS_STATE, from, to, page: 2 }, tz, 20);
    expect(q).toEqual({ sort: "followed_at", order: "desc", start, end, limit: 20, offset: 20 });
  });
});
