import { describe, expect, it } from "vitest";

import {
  arrivalTabs, BADGE_MAX, cachedCountSum, initBell, initialBellState, initialMarkAll, markAllControl, markAllReducer,
  markAllTargets, markAllStatus, notificationBellReducer, ofListOnScreen, type BellAction, type BellState, type MarkAllAction, type MarkAllState,
} from "./notificationBellReducer";

const run = (actions: BellAction[], from: BellState = initialBellState): BellState =>
  actions.reduce(notificationBellReducer, from);
const arrive = (n: number): BellAction[] => Array.from({ length: n }, () => ({ type: "arrived" }) as const);
const OPEN_TOPBAR: BellAction = { type: "open", agencyUnread: 0 };

describe("notificationBellReducer", () => {
  it.each<[string, BellAction[], number]>([
    ["arrivals while closed count", arrive(3), 3],
    ["opening the bell resets the badge", [...arrive(3), OPEN_TOPBAR], 0],
    ["arrivals while the OnlyFans list is open don't re-badge after close", [
      ...arrive(2), OPEN_TOPBAR, ...arrive(4), { type: "close" }], 0],
    ["arrivals after the close count again", [OPEN_TOPBAR, { type: "close" }, ...arrive(2)], 2],
    ["the cleared event zeroes it", [...arrive(5), { type: "cleared" }], 0],
    ["capped at BADGE_MAX", arrive(BADGE_MAX + 5), BADGE_MAX],
    ["arrivals while open on the Agency tab count", [
      { type: "open", agencyUnread: 2 }, ...arrive(1), { type: "close" }], 1],
    ["…until the OnlyFans tab is shown", [
      { type: "open", agencyUnread: 2 }, ...arrive(1), { type: "pane", pane: "of" }, { type: "close" }], 0],
    ["switching to Agency while closed doesn't clear", [...arrive(2), { type: "pane", pane: "agency" }], 2],
    ["arrivals while open on the Settings tab count", [
      OPEN_TOPBAR, { type: "pane", pane: "settings" }, ...arrive(2), { type: "close" }], 2],
    ["switching to OnlyFans while closed doesn't clear", [...arrive(2), { type: "pane", pane: "of" }], 2],
  ])("%s", (_n, actions, arrivals) => {
    expect(run(actions).arrivals).toBe(arrivals);
  });

  it.each<[string, BellAction[], number, "of" | "agency"]>([
    ["only agency has news → Agency", [], 2, "agency"],
    ["OnlyFans arrivals too → OnlyFans", arrive(1), 2, "of"],
    ["nothing new anywhere, or no Agency tab (0) → OnlyFans", [], 0, "of"],
  ])("open lands on — %s", (_n, before, agencyUnread, pane) => {
    const s = run([...before, { type: "open", agencyUnread }]);
    expect(s.open).toBe(true);
    expect(s.pane).toBe(pane);
  });

  it.each<[string, BellAction[], { open: boolean; pane: "of" | "agency"; arrivals: number }]>([
    ["openAgency from closed opens on Agency, arrivals kept", [...arrive(2), { type: "openAgency" }],
      { open: true, pane: "agency", arrivals: 2 }],
    ["openAgency on an open OnlyFans panel switches to Agency", [OPEN_TOPBAR, { type: "openAgency" }, ...arrive(1)],
      { open: true, pane: "agency", arrivals: 1 }],
    ["openAgency then close leaves the arrivals unseen", [...arrive(3), { type: "openAgency" }, { type: "close" }],
      { open: false, pane: "agency", arrivals: 3 }],
  ])("%s", (_n, actions, want) => {
    const s = run(actions);
    expect({ open: s.open, pane: s.pane, arrivals: s.arrivals }).toEqual(want);
  });

  it.each<[string, BellAction[], "none" | "due" | "sent"]>([
    ["closed: nothing due", [], "none"],
    ["open on OnlyFans: due", [OPEN_TOPBAR], "due"],
    ["sent once the bell sent it", [OPEN_TOPBAR, { type: "markReadSent" }], "sent"],
    ["a later tab switch back to OnlyFans in the same open: stays sent", [
      OPEN_TOPBAR, { type: "markReadSent" }, { type: "pane", pane: "settings" }, { type: "pane", pane: "of" }], "sent"],
    ["the next open: due again", [OPEN_TOPBAR, { type: "markReadSent" }, { type: "close" }, OPEN_TOPBAR], "due"],
    ["open on Agency: not until OnlyFans shows", [{ type: "open", agencyUnread: 2 }], "none"],
    ["…then OnlyFans shows: due", [{ type: "open", agencyUnread: 2 }, { type: "pane", pane: "of" }], "due"],
    ["openAgency from closed: none", [{ type: "openAgency" }], "none"],
    ["pane to OnlyFans while closed: none", [{ type: "pane", pane: "of" }], "none"],
    ["markReadSent with nothing due: no-op", [{ type: "markReadSent" }], "none"],
  ])("markRead — %s", (_n, actions, want) => {
    expect(run(actions).markRead).toBe(want);
  });

  it("openAgency on an open Agency panel is a no-op", () => {
    const opened = run([{ type: "open", agencyUnread: 2 }]);
    expect(notificationBellReducer(opened, { type: "openAgency" })).toBe(opened);
  });

  it("ofListOnScreen only while open on the OnlyFans tab", () => {
    expect(ofListOnScreen(initialBellState)).toBe(false);
    expect(ofListOnScreen(run([OPEN_TOPBAR]))).toBe(true);
    expect(ofListOnScreen(run([{ type: "open", agencyUnread: 3 }]))).toBe(false);
  });

  it("back to the OnlyFans tab while open (the Agency tab going away too) puts its list on screen: its arrivals are seen", () => {
    const s = run([{ type: "open", agencyUnread: 2 }, ...arrive(2), { type: "pane", pane: "of" }]);
    expect(ofListOnScreen(s)).toBe(true);
    expect(s.arrivals).toBe(0);
  });

  it.each<[string, BellAction[], boolean]>([
    ["the last row opened hit the cap", [OPEN_TOPBAR, { type: "tabsFull", full: true }], true],
    ["the next one did not", [OPEN_TOPBAR, { type: "tabsFull", full: true }, { type: "tabsFull", full: false }], false],
    ["closing keeps it", [OPEN_TOPBAR, { type: "tabsFull", full: true }, { type: "close" }], true],
    ["re-opening starts without it", [
      OPEN_TOPBAR, { type: "tabsFull", full: true }, { type: "close" }, OPEN_TOPBAR], false],
  ])("Fan tabs full note: %s", (_n, actions, want) => {
    expect(run(actions).tabsFull).toBe(want);
  });

  it("open while open and close while closed are no-ops", () => {
    const opened = run([OPEN_TOPBAR]);
    expect(notificationBellReducer(opened, OPEN_TOPBAR)).toBe(opened);
    expect(notificationBellReducer(initialBellState, { type: "close" })).toBe(initialBellState);
  });
});

describe("per-pill arrival counts (Messages Pro)", () => {
  const IDS = ["subscribed", "tip", "purchases", "all"];
  const PRO = initBell("subscribed", IDS);
  const tip: BellAction = { type: "arrived", tabs: arrivalTabs("tip", IDS) };
  const sub: BellAction = { type: "arrived", tabs: arrivalTabs("subscribed", IDS) };

  it.each<[string, string | null, string]>([
    ["a stored pill is kept", "tip", "tip"],
    ["one of the other filters falls back to the first pill", "commented", "subscribed"],
    ["nothing stored: the first pill", null, "subscribed"],
  ])("initBell — %s", (_n, stored, want) => {
    expect(initBell(stored, IDS).filter).toBe(want);
  });

  it.each<[string, string | null, string[]]>([
    ["a tip counts on Tips and OnlyFans", "tip", ["tip", "all"]],
    ["a message only on OnlyFans", "message", ["all"]],
    ["an unknown type only on OnlyFans", null, ["all"]],
  ])("arrivalTabs — %s", (_n, key, want) => {
    expect(arrivalTabs(key, IDS)).toEqual(want);
  });

  it.each<[string, BellAction[], Record<string, number>]>([
    ["closed: every pill it belongs to counts", [tip, tip, sub], { tip: 2, all: 3, subscribed: 1 }],
    ["open on Subscriptions: that pill stays clear", [OPEN_TOPBAR, tip, sub], { tip: 1, all: 2 }],
    ["opening clears the shown pill only", [tip, sub, OPEN_TOPBAR], { tip: 1, all: 2 }],
    ["picking a pill while open clears it", [OPEN_TOPBAR, tip, { type: "filter", id: "tip" }], { all: 1 }],
    ["picking a pill while closed keeps it", [tip, { type: "filter", id: "tip" }], { tip: 1, all: 1 }],
    ["on Settings the shown pill counts too", [OPEN_TOPBAR, { type: "pane", pane: "settings" }, sub], { subscribed: 1, all: 1 }],
    ["…and back on the list it clears", [
      OPEN_TOPBAR, { type: "pane", pane: "settings" }, sub, { type: "pane", pane: "of" }], { all: 1 }],
    ["capped at BADGE_MAX", Array.from({ length: BADGE_MAX + 3 }, () => tip), { tip: BADGE_MAX, all: BADGE_MAX }],
  ])("%s", (_n, actions, want) => {
    expect(run(actions, PRO).tabArrivals).toEqual(want);
  });

  it("an arrival only for the shown pill is a no-op; the bell badge still counts while closed", () => {
    const opened = run([OPEN_TOPBAR], PRO);
    const only: BellAction = { type: "arrived", tabs: ["subscribed"] };
    expect(notificationBellReducer(opened, only)).toBe(opened);
    expect(run([only, only], PRO).arrivals).toBe(2);
  });
});

describe("All Models counts", () => {
  const counts: Record<string, number> = { a: 3, b: 0, c: 4 };
  const countOf = (id: string) => counts[id];
  it.each<[string, string[], number, string[]]>([
    ["none", [], 0, []],
    ["known and unknown", ["a", "b", "c", "u"], 7, ["a", "c", "u"]],
    ["only zeros", ["b"], 0, []],
    ["only unknown", ["u", "v"], 0, ["u", "v"]],
  ])("%s", (_n, ids, sum, targets) => {
    expect(cachedCountSum(ids, countOf)).toBe(sum);
    expect(markAllTargets(ids, countOf, () => 2_000, 1_000)).toEqual(targets);
  });

  it.each<[string, number, number, string[]]>([
    ["a 0 read after the last arrival is skipped", 2_000, 1_000, ["a", "c"]],
    ["a 0 read before the last arrival is written (it may be stale)", 500, 1_000, ["a", "b", "c"]],
    ["a 0 read at the arrival's ms is written", 1_000, 1_000, ["a", "b", "c"]],
  ])("%s", (_n, readAt, since, targets) => {
    expect(markAllTargets(["a", "b", "c"], countOf, () => readAt, since)).toEqual(targets);
  });

  it.each<[number, number, string | null]>([
    [0, 3, null], [1, 3, "1 of 3 Creators failed"], [1, 1, "1 of 1 Creator failed"],
  ])("status: %i of %i failed → %s", (failed, of, want) => {
    expect(markAllStatus(failed, of)).toBe(want);
  });
});

describe("markAllReducer (W30-mu #32)", () => {
  it.each<[string, MarkAllAction[], MarkAllState]>([
    ["idle", [], { marking: false, status: null }],
    ["a run going", [{ type: "start" }], { marking: true, status: null }],
    ["every write went through", [{ type: "start" }, { type: "done", failed: 0, of: 3 }], { marking: false, status: null }],
    ["some failed", [{ type: "start" }, { type: "done", failed: 2, of: 3 }], { marking: false, status: "2 of 3 Creators failed" }],
    ["the next run clears the last outcome while it goes",
      [{ type: "start" }, { type: "done", failed: 1, of: 1 }, { type: "start" }], { marking: true, status: null }],
    ["the next run's outcome replaces it",
      [{ type: "start" }, { type: "done", failed: 1, of: 1 }, { type: "start" }, { type: "done", failed: 0, of: 1 }],
      { marking: false, status: null }],
  ])("%s", (_n, actions, want) => {
    expect(actions.reduce(markAllReducer, initialMarkAll)).toEqual(want);
  });
});

describe("notifications_read Capability", () => {
  const OF = { id: "of", platform: "onlyfans" };
  const FA = { id: "fa", platform: "fansly" };
  const FB = { id: "fb", platform: "fansly" };
  const LEGACY = { id: "legacy" };

  it.each<[string, string[], { ids: string[]; shown: boolean }]>([
    ["OnlyFans only: every id, shown", ["of", "legacy"], { ids: ["of", "legacy"], shown: true }],
    ["mixed: only the OnlyFans ids, shown", ["of", "fa", "legacy"], { ids: ["of", "legacy"], shown: true }],
    ["unresolved account: none, hidden", ["missing"], { ids: [], shown: false }],
    ["Fansly only: none, hidden", ["fa", "fb"], { ids: [], shown: false }],
    ["empty scope: none, shown (disabled as today)", [], { ids: [], shown: true }],
  ])("markAllControl: %s", (_n, liveIds, want) => {
    expect(markAllControl(liveIds, [OF, FA, FB, LEGACY])).toEqual(want);
  });
});
