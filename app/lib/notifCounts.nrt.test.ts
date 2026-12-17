import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it } from "vitest";

import { eventBus } from "@/lib/events";
import { applyCountEvent, countKey, markListRowsRead, writeCounts, type NotifCounts } from "@/lib/notifCounts";
import { creatorFreshnessKey, dispatchCreatorFreshness, readCreatorFreshness } from "@/hooks/useCreatorFreshness";
import type { Freshness } from "@/lib/creatorFreshness";

const snap = (id: string, seq: number, unread: number): Freshness => ({
  account_id: id,
  boot: 1,
  seq,
  now: 1_000 * seq,
  at: 1_000 * seq,
  cycle_s: 60,
  live: "up",
  live_since: 0,
  values: { unread_total: { n: unread, at: 1_000 * seq } },
});

describe("notifCounts & creatorFreshness burst coalescing (NRT)", () => {
  let qc: QueryClient;

  afterEach(() => {
    qc?.clear();
  });

  it("skips no-op notif-list writes and coalesces notif-count writes per SSE batch", () => {
    qc = new QueryClient();
    qc.setQueryData(countKey("acc-1"), { all: 5, tip: 2, purchases: 3 });
    qc.setQueryData(["notif-list", "acc-1", "tip"], [{ id: "1", type: "tip", isRead: true }]);
    qc.setQueryData(["notif-list", "acc-1", "purchases"], [{ id: "2", type: "purchases", isRead: true }]);

    let countUpdates = 0;
    let listUpdates = 0;
    const unsub = qc.getQueryCache().subscribe((ev) => {
      if (ev.type !== "updated") return;
      if (ev.query.queryKey[0] === "of-notif-count") countUpdates += 1;
      if (ev.query.queryKey[0] === "notif-list") listUpdates += 1;
    });

    eventBus.runBatch(() => {
      for (let i = 0; i < 30; i++) {
        writeCounts(qc, "acc-1", { all: 5 + i, tip: 2 + i, purchases: 3 });
        markListRowsRead(qc, "acc-1", { tab: "all" });
      }
    });
    expect(countUpdates).toBe(1);
    expect(listUpdates).toBe(0);
    expect(qc.getQueryData<NotifCounts>(countKey("acc-1"))).toEqual({ all: 34, tip: 31, purchases: 3 });

    writeCounts(qc, "acc-1", { all: 34, tip: 31, purchases: 3 });
    expect(countUpdates).toBe(1);

    eventBus.runBatch(() => {
      for (let i = 0; i < 10; i++) applyCountEvent(qc, "acc-1", { kind: "arrived", key: "tip" });
    });
    expect(countUpdates).toBe(2);
    expect(qc.getQueryData<NotifCounts>(countKey("acc-1"))).toEqual({ all: 44, tip: 41, purchases: 3 });

    qc.setQueryData(["notif-list", "acc-1", "tip"], [
      { id: "10", type: "tip", isRead: false },
      { id: "11", type: "tip", isRead: false },
    ]);
    listUpdates = 0;
    eventBus.runBatch(() => {
      markListRowsRead(qc, "acc-1", { id: "10" });
      markListRowsRead(qc, "acc-1", { id: "11" });
    });
    expect(listUpdates).toBe(1);
    expect(qc.getQueryData<Array<{ id: string; isRead: boolean }>>(["notif-list", "acc-1", "tip"])).toEqual([
      { id: "10", type: "tip", isRead: true },
      { id: "11", type: "tip", isRead: true },
    ]);
    unsub();
  });

  it("coalesces creator_refreshed writes per SSE batch while preserving synchronous unread_total reads", () => {
    qc = new QueryClient();
    let updates = 0;
    const unsub = qc.getQueryCache().subscribe((ev) => {
      if (ev.type === "updated" && ev.query.queryKey[0] === "creator-freshness") updates += 1;
    });

    let midBatchUnread: number | null | undefined;
    eventBus.runBatch(() => {
      for (let i = 1; i <= 20; i++) {
        dispatchCreatorFreshness(qc, "owner-A", { type: "refreshed", body: snap("acc-1", i, i), receivedAt: i * 10 });
        if (i === 10) midBatchUnread = readCreatorFreshness(qc, "owner-A")?.["acc-1"]?.values.unread_total?.n;
      }
    });

    expect(midBatchUnread).toBe(10);
    expect(updates).toBe(1);
    expect(qc.getQueryData<Record<string, Freshness>>(creatorFreshnessKey("owner-A"))?.["acc-1"]?.seq).toBe(20);
    unsub();
  });
});
