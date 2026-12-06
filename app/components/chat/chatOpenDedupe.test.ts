import { describe, expect, it } from "vitest";

import { FAN_SYNC_TTL_MS, backfillSeen, chatKey, recordSync, shouldSync } from "./chatOpenDedupe";
import { newBackfillKeys } from "./jumpAnchor";

const K = chatKey("acct", 42);

describe("shouldSync", () => {
  it.each<[string, Array<[string, number]>, number, boolean]>([
    ["never synced", [], 1_000, true],
    ["synced just now", [[K, 1_000]], 1_000, false],
    ["synced 9 min ago", [[K, 1_000]], 1_000 + 9 * 60_000, false],
    ["synced exactly 10 min ago", [[K, 1_000]], 1_000 + FAN_SYNC_TTL_MS, true],
    ["synced 11 min ago", [[K, 1_000]], 1_000 + 11 * 60_000, true],
    ["another fan synced", [[chatKey("acct", 43), 1_000]], 1_000, true],
    ["same fan, another account", [[chatKey("acct2", 42), 1_000]], 1_000, true],
  ])("%s", (_, entries, now, want) => {
    expect(shouldSync(new Map(entries), K, now)).toBe(want);
  });

  it("a dropped key (failed sync) syncs again", () => {
    const m = new Map<string, number>();
    recordSync(m, K, 1_000);
    expect(shouldSync(m, K, 2_000)).toBe(false);
    m.delete(K);
    expect(shouldSync(m, K, 2_000)).toBe(true);
  });

  it("caps the memo, oldest out", () => {
    const m = new Map<string, number>();
    recordSync(m, "a", 1, 2);
    recordSync(m, "b", 2, 2);
    recordSync(m, "a", 3, 2);
    recordSync(m, "c", 4, 2);
    expect([...m.keys()]).toEqual(["a", "c"]);
  });
});

describe("backfillSeen", () => {
  it("a remount of the same chat posts zero new keys", () => {
    const store = new Map<string, Set<string>>();
    const first = backfillSeen(store, K);
    const keys = newBackfillKeys(first, ["1:0", "2:0"]);
    for (const k of keys) first.add(k);
    expect(newBackfillKeys(backfillSeen(store, K), ["1:0", "2:0"])).toEqual([]);
  });

  it("a PPV unlocked later posts one key", () => {
    const store = new Map<string, Set<string>>();
    backfillSeen(store, K).add("1:0").add("2:0");
    expect(newBackfillKeys(backfillSeen(store, K), ["1:1", "2:0"])).toEqual(["1:1"]);
  });

  it("another fan starts empty", () => {
    const store = new Map<string, Set<string>>();
    backfillSeen(store, K).add("1:0");
    expect(newBackfillKeys(backfillSeen(store, chatKey("acct", 43)), ["1:0"])).toEqual(["1:0"]);
  });

  it("caps chats, least recently opened out", () => {
    const store = new Map<string, Set<string>>();
    backfillSeen(store, "a", 2).add("1:0");
    backfillSeen(store, "b", 2);
    backfillSeen(store, "a", 2);
    backfillSeen(store, "c", 2);
    expect([...store.keys()]).toEqual(["a", "c"]);
    expect(store.get("a")).toEqual(new Set(["1:0"]));
  });
});
