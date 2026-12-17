import { describe, expect, it } from "vitest";

import { onlineRostersLabel, type OnlineRoster } from "./useOnlineSubscribers";

const NOW = 1_000_000_000;
const roster = (n: number, more: Partial<{ hasMore: boolean; partial: boolean; writtenAt: number }> = {}): OnlineRoster => ({
  accountId: `a${n}`,
  roster: {
    ids: new Set(Array.from({ length: n }, (_, i) => String(i))), fans: [],
    hasMore: false, partial: false, refreshing: false, writtenAt: NOW, ...more,
  },
  isError: false, isFetching: false, refetch: () => {},
});
const pending: OnlineRoster = { accountId: "p", roster: undefined, isError: false, isFetching: true, refetch: () => {} };

describe("onlineRostersLabel", () => {
  it.each<[string, OnlineRoster[], string | null]>([
    ["no rosters", [], null],
    ["none loaded yet", [pending, pending], null],
    ["one loaded", [roster(3)], "3 online now"],
    ["sums every loaded Creator", [roster(3), roster(4)], "7 online now"],
    ["empty loaded roster", [roster(0)], "0 online now"],
    ["a Creator still loading adds +", [roster(3), pending], "3+ online now"],
    ["hasMore adds +", [roster(2), roster(1, { hasMore: true })], "3+ online now"],
    ["partial adds +", [roster(2, { partial: true })], "2+ online now"],
    ["a stale roster shows its age, oldest wins", [roster(2), roster(1, { writtenAt: NOW - 19 * 60_000 })], "3 online · updated 19 min ago"],
    ["under a minute reads as now", [roster(2, { writtenAt: NOW - 59_000 })], "2 online now"],
  ])("%s", (_n, rosters, want) => {
    expect(onlineRostersLabel(rosters, NOW)).toBe(want);
  });
});
