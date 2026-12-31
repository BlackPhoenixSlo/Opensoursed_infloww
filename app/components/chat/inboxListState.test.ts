import { expect, it } from "vitest";

import { inboxListState, type InboxListInput, type InboxListState } from "./inboxListState";

const settledEmpty: InboxListInput = {
  rows: 0, readFailed: false, errorHeld: false, groupsFailHeld: false, unknownAccount: false, gated: false,
  fetched: true, fetching: false, fetchedLive: true, fromSeed: false,
  groupFilling: false, groupsFailed: 0, groupsPending: 0,
  waits: { grey: 0, loading: 0, cellDown: 0 },
};
const waits = (w: Partial<InboxListInput["waits"]>) => ({ waits: { ...settledEmpty.waits, ...w } });

it.each<[string, Partial<InboxListInput>, InboxListState]>([
  ["a real loaded empty list", {}, "empty"],
  ["rows on screen", { rows: 3 }, "rows"],
  ["rows on screen while refetching", { rows: 3, fetching: true }, "rows"],
  ["cold first fetch", { fetched: false, fetching: true, fetchedLive: false }, "skeleton"],
  ["cold first fetch whose seed rows are all outside the inbox group", { fetched: false, fetching: true, fetchedLive: false, fromSeed: true }, "wait"],
  ["zero-row restored page refetching", { fetching: true, fetchedLive: false }, "skeleton"],
  ["same-key background refetch of a fetched empty list", { fetching: true }, "empty"],
  ["gated (no Creators in scope)", { gated: true, fetched: false, fetchedLive: false }, "empty"],
  ["read failed under 2 s", { readFailed: true }, "skeleton"],
  ["read failed held", { readFailed: true, errorHeld: true }, "wait"],
  ["unknown Creator", { unknownAccount: true }, "wait"],
  ["unknown Creator before the first read lands", { unknownAccount: true, fetched: false, fetchedLive: false }, "skeleton"],
  ["inbox group filling", { groupFilling: true }, "wait"],
  ["inbox group read failed under 2 s", { groupsFailed: 1 }, "skeleton"],
  ["inbox group read failed held", { groupsFailed: 1, groupsFailHeld: true }, "wait"],
  ["unknown Creator with a failed read", { readFailed: true, unknownAccount: true }, "wait"],
  ["inbox group pending", { groupsPending: 1 }, "wait"],
  ["a grey Creator", waits({ grey: 1 }), "wait"],
  ["a still-loading Creator", waits({ loading: 1 }), "wait"],
  ["a Creator's Cell down", waits({ cellDown: 1 }), "wait"],
])("%s → %s", (_n, patch, want) => {
  expect(inboxListState({ ...settledEmpty, ...patch })).toBe(want);
});
