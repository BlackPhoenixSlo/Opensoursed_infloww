import { describe, expect, it } from "vitest";

import type { OnlineRoster } from "@/hooks/useOnlineSubscribers";
import { onlineFansPanelStatus } from "./onlineFansPanelStatus";

type StatusInput = Pick<OnlineRoster, "roster" | "isError" | "isFetching">;
const loading: StatusInput = { roster: undefined, isError: false, isFetching: true };
const failed: StatusInput = { roster: undefined, isError: true, isFetching: false };
const empty: StatusInput = {
  roster: { ids: new Set<string>(), fans: [], hasMore: false, partial: false, refreshing: false, writtenAt: 0 },
  isError: false,
  isFetching: false,
};
const partial: StatusInput = {
  ...empty,
  roster: { ids: new Set(["1"]), fans: [{ id: "1" }], hasMore: false, partial: true, refreshing: true, writtenAt: 0 },
};

describe("onlineFansPanelStatus", () => {
  it.each([
    { name: "no supported Creator", rosters: [], message: "Online status unavailable", waiting: false },
    { name: "all failed", rosters: [failed], message: "Online status unavailable", waiting: false },
    { name: "mixed error", rosters: [failed, empty], message: "Online status unavailable", waiting: false },
    { name: "loading", rosters: [loading, empty], message: null, waiting: true },
    { name: "known empty", rosters: [empty], message: "No fans online now", waiting: false },
  ])("handles $name", ({ rosters, message, waiting }) => {
    expect(onlineFansPanelStatus(rosters, 0, 0)).toMatchObject({ message, loading: waiting });
  });

  it.each([
    { name: "no data", rosters: [], now: 0, next: null },
    { name: "minute boundary", rosters: [empty], now: 59_999, next: 60_000 },
    { name: "dot boundary", rosters: [empty, { ...empty, roster: { ...empty.roster!, writtenAt: 25_000 } }],
      now: 310_000, next: 325_000 },
    { name: "roster expiry", rosters: [empty], now: 1_199_999, next: 1_200_000 },
  ])("schedules $name", ({ rosters, now, next }) => {
    expect(onlineFansPanelStatus(rosters, 0, now).nextChangeAt).toBe(next);
  });

  it("counts partial rows and updates the age label as time passes", () => {
    expect(onlineFansPanelStatus([partial], 1, 900_000)).toMatchObject({
      countLabel: "1+", updated: "updated 15 min ago", fetching: true, loading: false, message: null,
    });
    expect(onlineFansPanelStatus([partial], 1, 960_000).updated).toBe("updated 16 min ago");
  });
});
