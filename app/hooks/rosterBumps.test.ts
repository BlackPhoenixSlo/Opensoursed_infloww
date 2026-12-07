import { describe, expect, it } from "vitest";

import {
  EMPTY_BUMPS, SEEN_MAX, parseBump, pendingCount, rosterBumpsReducer, type Action, type RosterBumps,
} from "./rosterBumps";

const bump = (aid: string, fan: string, mid: string, at: number, wasUnread: boolean | null = null): Action =>
  ({ type: "bumped", accountId: aid, fanId: fan, messageId: `${aid}:${mid}`, wasUnread, at });

const run = (actions: Action[], from: RosterBumps = EMPTY_BUMPS) => actions.reduce(rosterBumpsReducer, from);
const counts = (s: RosterBumps) => ({ a: pendingCount(s, "a"), b: pendingCount(s, "b") });

describe("rosterBumps: +1 per fan per Creator until something newer covers it", () => {
  it.each<[string, Action[], { a: number; b: number }]>([
    ["a DM from a read chat adds one", [bump("a", "1", "m1", 10)], { a: 1, b: 0 }],
    ["unknown prior state still adds one", [bump("a", "1", "m1", 10, null)], { a: 1, b: 0 }],
    ["a chat already unread adds nothing", [bump("a", "1", "m1", 10, true)], { a: 0, b: 0 }],
    ["the same fan's 2nd DM adds nothing", [bump("a", "1", "m1", 10), bump("a", "1", "m2", 11)], { a: 1, b: 0 }],
    ["two fans add two", [bump("a", "1", "m1", 10), bump("a", "2", "m2", 11)], { a: 2, b: 0 }],
    ["the same fan id on two Creators counts on each",
      [bump("a", "1", "m1", 10), bump("b", "1", "m9", 11)], { a: 1, b: 1 }],
    ["a re-sent message id adds nothing after a clear",
      [bump("a", "1", "m1", 10), { type: "fanCleared", accountId: "a", fanId: "1" }, bump("a", "1", "m1", 12)],
      { a: 0, b: 0 }],
    ["opening / reading the chat clears that fan only",
      [bump("a", "1", "m1", 10), bump("a", "2", "m2", 11), { type: "fanCleared", accountId: "a", fanId: "1" }],
      { a: 1, b: 0 }],
    ["mark-all-read clears the Creator",
      [bump("a", "1", "m1", 10), bump("a", "2", "m2", 11), bump("b", "3", "m3", 12),
        { type: "fanCleared", accountId: "a", fanId: null }], { a: 0, b: 1 }],
    ["a count received after the bump settles it",
      [bump("a", "1", "m1", 10), { type: "settled", accountIds: ["a"], since: 10 }], { a: 0, b: 0 }],
    ["a count read before the bump leaves it",
      [bump("a", "1", "m1", 10), { type: "settled", accountIds: ["a"], since: 9 }], { a: 1, b: 0 }],
    ["a settle names its Creators only",
      [bump("a", "1", "m1", 10), bump("b", "2", "m2", 10), { type: "settled", accountIds: ["b"], since: 20 }],
      { a: 1, b: 0 }],
    ["a full roster read started after both settles all",
      [bump("a", "1", "m1", 10), bump("b", "2", "m2", 11), { type: "settled", accountIds: null, since: 11 }],
      { a: 0, b: 0 }],
    ["a bump after the settle counts again",
      [bump("a", "1", "m1", 10), { type: "settled", accountIds: null, since: 10 }, bump("a", "1", "m2", 11)],
      { a: 1, b: 0 }],
    ["reconnect resets every Creator",
      [bump("a", "1", "m1", 10), bump("b", "2", "m2", 11), { type: "reset" }], { a: 0, b: 0 }],
  ])("%s", (_why, actions, want) => {
    expect(counts(run(actions))).toEqual(want);
  });

  it("no-op actions return the same state", () => {
    const s = run([bump("a", "1", "m1", 10)]);
    for (const a of [
      bump("a", "1", "m1", 11),
      { type: "fanCleared", accountId: "a", fanId: "9" },
      { type: "fanCleared", accountId: "b", fanId: null },
      { type: "settled", accountIds: ["a"], since: 5 },
    ] as Action[]) expect(rosterBumpsReducer(s, a)).toBe(s);
    expect(rosterBumpsReducer(EMPTY_BUMPS, { type: "reset" })).toBe(EMPTY_BUMPS);
  });

  it("keeps a bounded seen list", () => {
    const s = run(Array.from({ length: SEEN_MAX + 5 }, (_, i) => bump("a", String(i), `m${i}`, i)));
    expect(s.seen).toHaveLength(SEEN_MAX);
    expect(s.seen[0]).toBe("a:m5");
  });

  it.each<[string, unknown, string | undefined, Action | null]>([
    ["a full frame", { fan_id: "7", message_id: "41", was_unread: false }, "a", bump("a", "7", "41", 5, false)],
    ["was_unread absent = unknown", { fan_id: "7", message_id: "41" }, "a", bump("a", "7", "41", 5, null)],
    ["no account", { fan_id: "7", message_id: "41" }, undefined, null],
    ["numeric fan id is not this frame", { fan_id: 7, message_id: "41" }, "a", null],
    ["no message id", { fan_id: "7" }, "a", null],
    ["garbage", null, "a", null],
  ])("parseBump: %s", (_why, body, aid, want) => {
    expect(parseBump(body, aid, 5)).toEqual(want);
  });
});
