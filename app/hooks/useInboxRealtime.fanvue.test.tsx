import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

type Handler = (env: unknown) => void;
import { relay } from "@/lib/relay";
import { rosterCountsKey } from "@/hooks/useRosterCounts";
import { ANON_PRINCIPAL } from "@/lib/principalKey";
const handlers = new Map<string, Set<Handler>>();
vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: Handler) {
      let set = handlers.get(type);
      if (!set) { set = new Set(); handlers.set(type, set); }
      set.add(fn);
      return () => set!.delete(fn);
    },
  },
}));
const UUID = "0000000a-0000-4000-8000-000000000001";
const OTHER = "0000000a-0000-4000-8000-000000000002";
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: UUID, platform: "fanvue" }, { id: OTHER, platform: "onlyfans" }] }));

import { useInboxRealtime } from "@/hooks/useInboxRealtime";

const FAN = 100_000_000_000_001;
const keys = {
  chats: ["fanvue-manager", UUID, "chats", "pages", { limit: 20 }],
  thread: ["fanvue-manager", UUID, "messages", String(FAN), "pages"],
  otherThread: ["fanvue-manager", UUID, "messages", "100000000000002", "pages"],
  otherAccount: ["fanvue-manager", OTHER, "chats", "pages", { limit: 20 }],
};

afterEach(() => { cleanup(); handlers.clear(); vi.restoreAllMocks(); });

describe("useInboxRealtime scopes Fanvue Manager updates", () => {
  it.each([
    ["fan line", { chatUserId: FAN, fromUser: { id: FAN } }],
    ["Creator echo", { chatUserId: FAN, toUser: { id: FAN } }],
  ])("%s invalidates only the matching Fanvue caches", (_, msg) => {
    const client = new QueryClient();
    for (const k of Object.values(keys)) client.setQueryData(k, { pages: [], pageParams: [] });
    renderHook(() => useInboxRealtime(), {
      wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
    });
    act(() => handlers.get("api2_chat_message")?.forEach((h) => h({
      __account_id: UUID, api2_chat_message: { id: 1_773_230_400_000_500, text: "hi", ...msg },
    })));
    const stale = (k: readonly unknown[]) => client.getQueryState(k)?.isInvalidated;
    expect([stale(keys.chats), stale(keys.thread), stale(keys.otherThread), stale(keys.otherAccount)])
      .toEqual([true, true, false, false]);
  });
  it("refreshes only the acknowledged Fanvue creator once per batch", async () => {
    vi.useFakeTimers();
    try {
      const client = new QueryClient();
      const key = rosterCountsKey(ANON_PRINCIPAL);
      const before = { unread: 2, owe_reply: 1 };
      const after = { unread: 0, owe_reply: 1 };
      client.setQueryData(key, { value: { counts: { [UUID]: before, [OTHER]: before } }, missing: [] });
      const get = vi.spyOn(relay, "get").mockResolvedValue({ counts: { [UUID]: after } });
      renderHook(() => useInboxRealtime(), {
        wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
      });
      const ack = (id: string) => handlers.get("chat_read_changed")?.forEach((h) => h({
        __account_id: id, chat_read_changed: { fan_id: FAN, unread: 0 },
      }));
      await act(async () => { ack(OTHER); ack(UUID); ack(UUID); await vi.advanceTimersByTimeAsync(250); });
      expect(get.mock.calls).toEqual([[`/admin/accounts/roster-counts?bust=${UUID}`, { cellAccountId: UUID }]]);
      expect(client.getQueryData(key)).toMatchObject({ value: { counts: { [UUID]: after, [OTHER]: before } } });
    } finally {
      vi.useRealTimers();
    }
  });

  it("an acknowledgement during an in-flight bust queues a second bust whose answer wins", async () => {
    vi.useFakeTimers();
    try {
      const client = new QueryClient();
      const key = rosterCountsKey(ANON_PRINCIPAL);
      client.setQueryData(key, { value: { counts: { [UUID]: { unread: 2, owe_reply: 1 } } }, missing: [] });
      const answers: Array<(v: unknown) => void> = [];
      const get = vi.spyOn(relay, "get").mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }) as never);
      renderHook(() => useInboxRealtime(), {
        wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
      });
      const ack = () => handlers.get("chat_read_changed")?.forEach((h) => h({
        __account_id: UUID, chat_read_changed: { fan_id: FAN, unread: 0 },
      }));
      await act(async () => { ack(); await vi.advanceTimersByTimeAsync(250); });
      await act(async () => { ack(); await vi.advanceTimersByTimeAsync(250); });
      expect(get).toHaveBeenCalledTimes(1);
      await act(async () => { answers[0]({ counts: { [UUID]: { unread: 1, owe_reply: 1 } } }); await vi.advanceTimersByTimeAsync(0); });
      expect(get).toHaveBeenCalledTimes(2);
      await act(async () => { answers[1]({ counts: { [UUID]: { unread: 0, owe_reply: 1 } } }); await vi.advanceTimersByTimeAsync(0); });
      expect(client.getQueryData(key)).toMatchObject({ value: { counts: { [UUID]: { unread: 0, owe_reply: 1 } } } });
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    ["read flip", "chat_read_changed", { fan_id: FAN, unread: 0 }],
    ["deletion", "chat_message_deleted", { id: 1_773_230_400_000_501, fan_id: FAN }],
  ])("an off-route %s marks only that fan's cached Manager pages stale", (_, type, body) => {
    vi.spyOn(relay, "get").mockResolvedValue({ counts: {} });
    const client = new QueryClient();
    for (const k of Object.values(keys)) client.setQueryData(k, { pages: [], pageParams: [] });
    renderHook(() => useInboxRealtime(), {
      wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
    });
    act(() => handlers.get(type)?.forEach((h) => h({ __account_id: UUID, [type]: body })));
    const stale = (k: readonly unknown[]) => client.getQueryState(k)?.isInvalidated;
    expect([stale(keys.chats), stale(keys.thread), stale(keys.otherThread), stale(keys.otherAccount)])
      .toEqual([true, true, false, false]);
  });
});
