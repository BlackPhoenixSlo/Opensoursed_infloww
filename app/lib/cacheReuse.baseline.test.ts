import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryObserver, dehydrate, hydrate, type QueryClient } from "@tanstack/react-query";

import { createAppQueryClient } from "@/components/providers";
import { PERSIST_MAX_CHAT_ROWS, snapshotOptions } from "@/lib/persistPolicy";
import type { OFChatItem } from "@/lib/relay";

type Paint = "cache" | "network";

const IDLE_MS = 16 * 60_000;
const chatsKey = ["chats", "all", "a1", null, null, null, 25];

const FAMILIES: Array<[string, readonly unknown[], { inSession: Paint; reload: Paint }]> = [
  ["chats", chatsKey, { inSession: "cache", reload: "cache" }],
  ["messages", ["messages", "a1", 7], { inSession: "cache", reload: "network" }],
  ["accounts", ["accounts", "u1"], { inSession: "cache", reload: "cache" }],
  ["of-user", ["of-user", "a1", 7], { inSession: "network", reload: "network" }],
];

async function openThenLeave(qc: QueryClient, queryKey: readonly unknown[], data: unknown): Promise<void> {
  const obs = new QueryObserver(qc, { queryKey, queryFn: () => data });
  const off = obs.subscribe(() => {});
  await vi.advanceTimersByTimeAsync(0);
  off();
}

const paint = (qc: QueryClient, queryKey: readonly unknown[]): Paint =>
  qc.getQueryData(queryKey) === undefined ? "network" : "cache";

function reload(qc: QueryClient): QueryClient {
  const snap = JSON.parse(JSON.stringify(dehydrate(qc, snapshotOptions((q) => q.state.dataUpdatedAt))));
  qc.clear();
  const next = createAppQueryClient();
  hydrate(next, snap);
  return next;
}

const row = (i: number): OFChatItem => ({
  id: i,
  withUser: { id: i, name: `Fan ${i}`, username: `fan${i}`, avatar: `https://cdn.example/a/${i}.jpg` },
  lastMessage: { id: 1000 + i, text: `hey there ${i}`, createdAt: "2026-12-17T10:00:00Z", mediaCount: 0, isFree: true, price: 0, fromUser: { id: i } },
  hasUnread: i % 3 === 0,
  unreadMessagesCount: i % 3,
}) as unknown as OFChatItem;

describe("cache reuse: open A, idle 16 min on B, reopen A", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date("2026-12-17T10:00:00Z")); });
  afterEach(() => { vi.useRealTimers(); });

  it.each(FAMILIES)("%s in-session reopen", async (_f, key, want) => {
    const qc = createAppQueryClient();
    await openThenLeave(qc, key, { v: 1 });
    vi.advanceTimersByTime(IDLE_MS);
    expect(paint(qc, key)).toBe(want.inSession);
    qc.clear();
  });

  it.each(FAMILIES)("%s reload then reopen", async (_f, key, want) => {
    const qc = createAppQueryClient();
    await openThenLeave(qc, key, key[0] === "chats" ? { pages: [{ rows: [row(1)] }], pageParams: [null] } : { v: 1 });
    vi.advanceTimersByTime(IDLE_MS);
    const next = reload(qc);
    expect(paint(next, key)).toBe(want.reload);
    next.clear();
  });

  it("snapshot bytes for a 25-row chats list", async () => {
    const qc = createAppQueryClient();
    qc.setQueryData(chatsKey, { pages: [{ rows: Array.from({ length: PERSIST_MAX_CHAT_ROWS }, (_, i) => row(i + 1)) }], pageParams: [null] });
    const snap = dehydrate(qc, snapshotOptions((q) => q.state.dataUpdatedAt));
    const bytes = JSON.stringify({ timestamp: Date.now(), buster: "v3.6", clientState: snap }).length;
    expect(bytes).toBeLessThan(10_000);
    qc.clear();
  });
});
