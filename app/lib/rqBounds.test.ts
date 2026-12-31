import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { liveHeadFetched, prefetchChatMessages } from "@/hooks/useChatMessages";
import { relay } from "@/lib/relay";
import { clearSendStash, sendStash } from "@/lib/sendStash";
import {
  attachRqBounds,
  DEFAULT_INACTIVE_CAP,
  INACTIVE_FAMILY_CAPS,
  OPENED_SEEDS_CAP,
  trimInactiveQueries,
} from "./rqBounds";

afterEach(() => { clearSendStash(); });

describe("rqBounds", () => {
  it("evicts oldest inactive per-fan auxiliary queries while keeping active, uncapped persisted, last-good, and 100 messages", () => {
    const qc = new QueryClient();
    const used = new Map<string, number>();
    let t = 1_000;
    const seed = (key: readonly unknown[], value: unknown = { ok: true }) => {
      qc.setQueryData(key, value);
      const q = qc.getQueryCache().find({ queryKey: key, exact: true })!;
      used.set(q.queryHash, ++t);
      return q;
    };

    for (let i = 0; i < 120; i++) seed(["messages", "a1", i]);
    for (let i = 0; i < 260; i++) seed(["messages-local-seed", "a1", i]);
    for (let i = 0; i < 40; i++) seed(["msg-attribution", "fan", "a1", i, `t${i}`]);
    for (let i = 0; i < 65; i++) seed(["fan-chat-media", "a1", i]);
    for (let i = 0; i < 65; i++) seed(["fan-insights", "a1", i]);
    for (let i = 0; i < 40; i++) seed(["custom-unbounded", "a1", i]);
    seed(["chats", "model", "a1", null, null, null, 25]);
    seed(["accounts"]);
    seed(["of-mirror-data", "a1", "/r"]);
    seed(["shifts", "timesheet", "/s"]);

    const active = seed(["msg-attribution", "fan", "a1", "active", "now"]);
    used.set(active.queryHash, 1);
    const unsubObs = qc.getQueryCache().subscribe(() => {});
    const fakeObserver = { onQueryUpdate: () => {}, setResult: () => {}, options: {} } as never;
    active.addObserver(fakeObserver);

    trimInactiveQueries(qc, (q) => used.get(q.queryHash) ?? q.state.dataUpdatedAt);

    expect(qc.getQueryCache().findAll({ queryKey: ["messages"] })).toHaveLength(INACTIVE_FAMILY_CAPS.messages);
    expect(qc.getQueryCache().findAll({ queryKey: ["messages-local-seed"] })).toHaveLength(
      INACTIVE_FAMILY_CAPS["messages-local-seed"],
    );
    expect(qc.getQueryData(["messages", "a1", 0])).toBeUndefined();
    expect(qc.getQueryData(["messages", "a1", 119])).toEqual({ ok: true });

    expect(qc.getQueryCache().findAll({ queryKey: ["msg-attribution"] })).toHaveLength(INACTIVE_FAMILY_CAPS["msg-attribution"] + 1);
    expect(qc.getQueryData(["msg-attribution", "fan", "a1", "active", "now"])).toEqual({ ok: true });
    expect(qc.getQueryData(["msg-attribution", "fan", "a1", 0, "t0"])).toBeUndefined();
    expect(qc.getQueryData(["msg-attribution", "fan", "a1", 39, "t39"])).toEqual({ ok: true });

    expect(qc.getQueryCache().findAll({ queryKey: ["fan-chat-media"] })).toHaveLength(INACTIVE_FAMILY_CAPS["fan-chat-media"]);
    expect(qc.getQueryCache().findAll({ queryKey: ["fan-insights"] })).toHaveLength(INACTIVE_FAMILY_CAPS["fan-insights"]);
    expect(qc.getQueryCache().findAll({ queryKey: ["custom-unbounded"] })).toHaveLength(DEFAULT_INACTIVE_CAP);

    expect(qc.getQueryData(["chats", "model", "a1", null, null, null, 25])).toEqual({ ok: true });
    expect(qc.getQueryData(["accounts"])).toEqual({ ok: true });
    expect(qc.getQueryData(["of-mirror-data", "a1", "/r"])).toEqual({ ok: true });
    expect(qc.getQueryData(["shifts", "timesheet", "/s"])).toEqual({ ok: true });

    active.removeObserver(fakeObserver);
    unsubObs();
    qc.clear();
  });

  it("attachRqBounds trims excess inactive entries automatically on cache updates", async () => {
    const qc = new QueryClient();
    const stop = attachRqBounds(qc);
    try {
      for (let i = 0; i < 30; i++) qc.setQueryData(["msg-attribution", "a1", i], { i });
      await Promise.resolve();
      expect(qc.getQueryCache().findAll({ queryKey: ["msg-attribution"] })).toHaveLength(
        INACTIVE_FAMILY_CAPS["msg-attribution"],
      );
    } finally {
      stop();
      qc.clear();
    }
  });

  it("protects messages with pending/failed/stashed sends and paused fetches, and forgets thread head on removal", async () => {
    const getSpy = vi.spyOn(relay, "get").mockResolvedValue({ list: [{ id: 10, text: "hi" }], hasMore: false });
    const qc = new QueryClient();
    const stop = attachRqBounds(qc);
    try {
      await prefetchChatMessages(qc, "a1", 0, { yieldOnOpen: false });
      expect(liveHeadFetched("a1", 0)).toBe(true);
      qc.removeQueries({ queryKey: ["messages", "a1", 0], exact: true });
      expect(liveHeadFetched("a1", 0)).toBe(false);
    } finally {
      stop();
      getSpy.mockRestore();
      qc.clear();
    }

    const qc2 = new QueryClient();
    const used = new Map<string, number>();
    let t = 1_000;
    const seed = (key: readonly unknown[], value: unknown) => {
      qc2.setQueryData(key, value);
      const q = qc2.getQueryCache().find({ queryKey: key, exact: true })!;
      used.set(q.queryHash, ++t);
      return q;
    };

    seed(["messages", "a1", "failed-fan"], [{ id: -1, _tempId: -1, _failed: true, text: "retry me" }]);
    seed(["messages", "a1", "pending-fan"], [{ id: -2, _tempId: -2, _pending: true, text: "sending" }]);
    sendStash.set(-3, { input: { text: "stashed" }, opId: "op3", files: [] });
    seed(["messages", "a1", "stashed-fan"], [{ id: -3, _tempId: -3, text: "stashed" }]);
    for (let i = 0; i < 110; i++) seed(["messages", "a1", i], [{ id: i + 1, text: "ok" }]);

    const pausedQ = seed(["custom-paused", "a1", 0], { ok: true });
    pausedQ.setState({ fetchStatus: "paused" });
    for (let i = 1; i < 40; i++) seed(["custom-paused", "a1", i], { ok: true });

    trimInactiveQueries(qc2, (q) => used.get(q.queryHash) ?? q.state.dataUpdatedAt);

    expect(qc2.getQueryData(["messages", "a1", "failed-fan"])).toBeDefined();
    expect(qc2.getQueryData(["messages", "a1", "pending-fan"])).toBeDefined();
    expect(qc2.getQueryData(["messages", "a1", "stashed-fan"])).toBeDefined();
    expect(qc2.getQueryData(["messages", "a1", 0])).toBeUndefined();
    expect(qc2.getQueryData(["custom-paused", "a1", 0])).toEqual({ ok: true });
    qc2.clear();
  });

  it("keeps few saved copies of chats already opened with live history, and every copy a chat still needs", async () => {
    const getSpy = vi.spyOn(relay, "get").mockImplementation(async () => ({ list: [{ id: 10, text: "hi" }], hasMore: false }));
    const qc = new QueryClient();
    let now = 1_000;
    const used = new Map<string, number>();
    const stopUse = qc.getQueryCache().subscribe((e) => { used.set(e.query.queryHash, ++now); });
    const stop = attachRqBounds(qc, (q) => used.get(q.queryHash) ?? 0);
    const seedKey = (fan: number) => ["messages-local-seed", "a1", fan, 30];
    const warm = (fan: number) => qc.setQueryData(seedKey(fan), { messages: [{ message_id: fan }] });
    const openAndClose = (fan: number) => new QueryObserver(qc, { queryKey: seedKey(fan), staleTime: Infinity }).subscribe(() => {})();
    const kept = (from: number, n: number) => Array.from({ length: n }, (_, i) => from + i).filter((f) => qc.getQueryData(seedKey(f))).length;
    try {
      for (let f = 0; f < 60; f++) {
        await prefetchChatMessages(qc, "a1", f, { yieldOnOpen: false });
        warm(f);
        openAndClose(f);
      }
      for (let f = 100; f < 130; f++) {
        await prefetchChatMessages(qc, "a1", f, { yieldOnOpen: false });
        warm(f);
      }
      for (let f = 200; f < 230; f++) {
        warm(f);
        openAndClose(f);
      }
      await Promise.resolve();
      expect(kept(0, 60)).toBe(OPENED_SEEDS_CAP);
      expect(qc.getQueryData(seedKey(59))).toBeDefined();
      expect(kept(100, 30)).toBe(30);
      expect(kept(200, 30)).toBe(30);

      warm(59);
      for (let f = 300; f < 330; f++) {
        await prefetchChatMessages(qc, "a1", f, { yieldOnOpen: false });
        warm(f);
        openAndClose(f);
      }
      await Promise.resolve();
      expect(qc.getQueryData(seedKey(58))).toBeUndefined();
      expect(qc.getQueryData(seedKey(59))).toBeDefined();
    } finally {
      stop();
      stopUse();
      getSpy.mockRestore();
      qc.clear();
    }
  });
});
