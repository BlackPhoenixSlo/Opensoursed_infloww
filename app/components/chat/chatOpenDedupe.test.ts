import { describe, expect, it, vi } from "vitest";

import { QueryClient } from "@tanstack/react-query";
import { backfillMemo, chatKey, recordBackfilled } from "./chatOpenDedupe";
import { newBackfillKeys } from "./jumpAnchor";

const K = chatKey("acct", 42);

describe("backfillSeen", () => {
  it("a remount of the same chat posts zero new keys", () => {
    const store = new QueryClient();
    const first = backfillMemo(store, K).seen;
    const keys = newBackfillKeys(first, ["1:0", "2:0"]);
    for (const k of keys) first.add(k);
    expect(newBackfillKeys(backfillMemo(store, K).seen, ["1:0", "2:0"])).toEqual([]);
  });

  it("keeps an in-flight backfill after ten minutes", () => {
    vi.useFakeTimers();
    try {
      const client = new QueryClient();
      const memo = backfillMemo(client, K);
      memo.pending = new Promise(() => {});
      vi.advanceTimersByTime(11 * 60_000);
      expect(backfillMemo(client, K).pending).toBe(memo.pending);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a PPV unlocked later posts one key", () => {
    const store = new QueryClient();
    backfillMemo(store, K).seen.add("1:0").add("2:0");
    expect(newBackfillKeys(backfillMemo(store, K).seen, ["1:1", "2:0"])).toEqual(["1:1"]);
  });

  it("another fan starts empty", () => {
    const store = new QueryClient();
    backfillMemo(store, K).seen.add("1:0");
    expect(newBackfillKeys(backfillMemo(store, chatKey("acct", 43)).seen, ["1:0"])).toEqual(["1:0"]);
  });

  it("caps chats, least recently opened out", () => {
    const store = new QueryClient();
    backfillMemo(store, "a", 2).seen.add("1:0");
    backfillMemo(store, "b", 2).seen.add("2:0");
    backfillMemo(store, "a", 2);
    backfillMemo(store, "c", 2);
    expect(backfillMemo(store, "a", 2).seen).toEqual(new Set(["1:0"]));
    expect(backfillMemo(store, "b", 2).seen.size).toBe(0);
  });

  it("caps keys within each chat", () => {
    const seen = new Set(["1:0"]);
    recordBackfilled(seen, ["2:0", "3:0"], 2);
    expect([...seen]).toEqual(["2:0", "3:0"]);
  });
});
