import { act, cleanup, render, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { createElement, Profiler, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: "100" }, { id: "200" }] }));
vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})) } }));

import { useInboxRealtime } from "@/hooks/useInboxRealtime";
import { mergeOFUserName, ofUserNameKey } from "@/hooks/useOFUser";
import { applyTypingEvent, subscribeFanTyping, TYPING_MS } from "@/lib/fanTyping";
import type { OFChatItem, OFMessage } from "@/lib/relay";

class FakeES {
  static all: FakeES[] = [];
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  private ls = new Map<string, Set<(e: MessageEvent) => void>>();
  constructor(public url: string) {
    FakeES.all.push(this);
  }
  addEventListener(t: string, fn: (e: MessageEvent) => void) {
    let s = this.ls.get(t);
    if (!s) this.ls.set(t, (s = new Set()));
    s.add(fn);
  }
  emit(t: string, lastEventId: string, data: string) {
    const ev = { data, lastEventId } as MessageEvent;
    this.ls.get(t)?.forEach((fn) => fn(ev));
  }
  close() { this.readyState = 2; }
}

describe("NRT burst coalescing & phantom write guard", () => {
  const AID = "100";
  const OPEN_FAN = 5001;
  const CHATS_KEY = ["chats", "model", AID, null, null, null, 25] as const;
  const SEED_KEY = ["chats-local-seed", 25, AID] as const;
  const MSG_KEY = ["messages", AID, OPEN_FAN] as const;

  let qc: QueryClient;
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client: qc }, children);

  beforeEach(() => {
    vi.useFakeTimers();
    FakeES.all = [];
    vi.stubGlobal("EventSource", FakeES);
    qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("coalesces a 30-DM burst batch into 1 chats write, 1 seed write, and 1 thread write in order", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime: useLive } = await import("@/hooks/useInboxRealtime");
    const baseRow = (id: number): OFChatItem => ({
      __accountId: AID,
      withUser: { id, name: `Fan ${id}` },
      hasUnread: false,
      unreadMessagesCount: 0,
      lastMessage: { id: 1, text: "seed", createdAt: "2026-12-01T00:00:00.000Z", fromUser: { id } },
    }) as unknown as OFChatItem;

    qc.setQueryData(CHATS_KEY, { pages: [{ rows: [baseRow(OPEN_FAN), baseRow(5002)], hasMore: false }], pageParams: [0] });
    qc.setQueryData(SEED_KEY, { list: [baseRow(OPEN_FAN), baseRow(5002)] });
    qc.setQueryData(MSG_KEY, [{ id: 1, text: "seed", createdAt: "2026-12-01T00:00:00.000Z", fromUser: { id: OPEN_FAN } }] as OFMessage[]);

    renderHook(() => useLive(), { wrapper });
    eventBus.setScope("all");
    vi.advanceTimersByTime(60);
    const es = FakeES.all[FakeES.all.length - 1];
    es.onopen?.();

    const updates = { chats: 0, seed: 0, openMessages: 0 };
    const unsub = qc.getQueryCache().subscribe((e) => {
      if (e.type !== "updated") return;
      const head = e.query.queryKey[0];
      if (head === "chats") updates.chats += 1;
      else if (head === "chats-local-seed") updates.seed += 1;
      else if (head === "messages" && e.query.queryKey[2] === OPEN_FAN) updates.openMessages += 1;
    });

    const members = Array.from({ length: 30 }, (_, i) => ({
      id: `e1.${i + 1}`,
      type: "api2_chat_message",
      data: {
        __account_id: AID,
        api2_chat_message: {
          id: 1000 + i,
          text: `burst ${i}`,
          createdAt: new Date(Date.UTC(2026, 11, 10, 12, 0, i)).toISOString(),
          fromUser: { id: i % 2 === 0 ? OPEN_FAN : 5002, name: i % 2 === 0 ? `Fan ${OPEN_FAN}` : "Fan 5002" },
        },
      },
    }));

    act(() => {
      es.emit("batch", "e1.30", JSON.stringify(members));
      vi.advanceTimersByTime(300);
    });
    unsub();

    expect(updates.chats).toBe(1);
    expect(updates.seed).toBe(1);
    expect(updates.openMessages).toBe(1);

    const thread = qc.getQueryData<OFMessage[]>(MSG_KEY) ?? [];
    const expectedOpen = Array.from({ length: 15 }, (_, k) => 1000 + k * 2);
    expect(thread.map((m) => m.id)).toEqual([1, ...expectedOpen]);
    const rows = (qc.getQueryData(CHATS_KEY) as { pages: { rows: OFChatItem[] }[] }).pages[0].rows;
    const offRow = rows.find((r) => r.withUser.id === 5002);
    expect(offRow?.unreadMessagesCount).toBe(15);
    expect(offRow?.lastMessage?.id).toBe(1029);
  });

  it("coalesces shared last-purchases and fan-spend invalidations across a 10-sale burst", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime: useLive } = await import("@/hooks/useInboxRealtime");

    const lastPurchKey = ["last-purchases", AID] as const;
    const spendChunkA = ["fan-spend", AID, "1,2,3,4,5"] as const;
    const spendChunkB = ["fan-spend", AID, "6,7,8,9,10"] as const;
    qc.setQueryData(lastPurchKey, {});
    qc.setQueryData(spendChunkA, { spend: {} });
    qc.setQueryData(spendChunkB, { spend: {} });

    const invSpy = vi.spyOn(qc, "invalidateQueries");
    renderHook(() => useLive(), { wrapper });
    eventBus.setScope("all");
    vi.advanceTimersByTime(60);
    const es = FakeES.all[FakeES.all.length - 1];
    es.onopen?.();

    act(() => {
      for (let i = 1; i <= 10; i++) {
        es.emit("transaction_recorded", `e2.${i}`, JSON.stringify({
          __account_id: AID,
          transaction_recorded: { fan_id: i },
        }));
      }
      vi.advanceTimersByTime(600);
    });

    const lastPurchCalls = invSpy.mock.calls.filter(([f]) => Array.isArray(f?.queryKey) && f.queryKey[0] === "last-purchases");
    expect(lastPurchCalls.length).toBeLessThanOrEqual(2);
    expect(qc.getQueryState(spendChunkA)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(spendChunkB)?.isInvalidated).toBe(true);
  });

  it("skips phantom of-user cache writes when mergeOFUserName receives unchanged fields", () => {
    const key = ofUserNameKey(AID, OPEN_FAN);
    mergeOFUserName(qc, AID, OPEN_FAN, { name: "Alice", username: "alice", avatar: "https://a" });

    let writes = 0;
    const unsub = qc.getQueryCache().subscribe((e) => {
      if (e.type === "updated" && e.query.queryKey[0] === "of-user") writes += 1;
    });

    for (let i = 0; i < 20; i++) {
      mergeOFUserName(qc, AID, OPEN_FAN, (prev) => ({
        id: OPEN_FAN,
        name: "Alice",
        username: "alice",
        avatar: prev?.avatar ?? "https://a",
      }));
    }
    unsub();

    expect(writes).toBe(0);
    expect(qc.getQueryData(key)).toMatchObject({ id: OPEN_FAN, name: "Alice", username: "alice" });
  });

  it("allocates 0 timers for unsubscribed off-screen typing bursts while keeping late-open accuracy", () => {
    for (let i = 0; i < 40; i++) {
      applyTypingEvent({ __account_id: AID, chat_typing: { fan_id: 9000 + i } }, "chat_typing");
    }
    expect(vi.getTimerCount()).toBe(0);

    const onChange = vi.fn();
    const off = subscribeFanTyping(AID, 9005, onChange);
    expect(vi.getTimerCount()).toBe(1);
    vi.advanceTimersByTime(TYPING_MS + 10);
    expect(onChange).toHaveBeenCalledTimes(1);
    off();
  });

  it("commits useQuery and toastStore together in 1 React commit per SSE burst without setTimeout split", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { pushToast, useToastStack } = await import("@/components/toastStore");

    qc.setQueryData(MSG_KEY, [{ id: 1, text: "seed", createdAt: "2026-12-01T00:00:00.000Z", fromUser: { id: OPEN_FAN } }] as OFMessage[]);

    function CombinedView() {
      const q = useQuery<OFMessage[]>({ queryKey: MSG_KEY, queryFn: async () => [], enabled: false });
      const toasts = useToastStack();
      return createElement("div", null, `${q.data?.length ?? 0}:${toasts.length}`);
    }

    let commits = 0;
    render(
      createElement(
        QueryClientProvider,
        { client: qc },
        createElement(Profiler, { id: "nrt", onRender: () => { commits += 1; } }, createElement(CombinedView)),
      ),
    );
    commits = 0;

    eventBus.on("api2_chat_message", (env) => {
      const m = env.api2_chat_message as OFMessage;
      qc.setQueryData<OFMessage[]>(MSG_KEY, (prev = []) => [...prev, m]);
      pushToast({
        id: String(m.id),
        accountId: AID,
        typeKey: "message",
        rawType: "message",
        user: null,
        text: m.text ?? "",
        createdAt: Date.now(),
        bubble: false,
        href: null,
        expiresAt: Date.now() + 8_000,
      });
    });

    eventBus.setScope("all");
    vi.advanceTimersByTime(60);
    const es = FakeES.all[FakeES.all.length - 1];
    es.onopen?.();

    const members = Array.from({ length: 10 }, (_, i) => ({
      id: `e3.${i + 1}`,
      type: "api2_chat_message",
      data: {
        __account_id: AID,
        api2_chat_message: { id: 2000 + i, text: `m${i}`, createdAt: "2026-12-01T00:01:00.000Z", fromUser: { id: OPEN_FAN } },
      },
    }));

    act(() => {
      es.emit("batch", "e3.10", JSON.stringify(members));
      vi.advanceTimersToNextTimer();
    });
    act(() => {
      vi.advanceTimersByTime(300);
    });

    expect(commits).toBe(1);
    expect(qc.getQueryData<OFMessage[]>(MSG_KEY)).toHaveLength(11);
  });

  it("reads staged pendingChatPages when flipCachedReadState marks a fan unread in the same SSE batch", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { patchChatCaches } = await import("@/lib/chatsCache");
    const { flipCachedReadState } = await import("@/hooks/useAccountStateEvents");

    const allKey = ["chats", "model", AID, null, null, null, 25] as const;
    const unreadKey = ["chats", "model", AID, "unread", null, null, 25] as const;
    const oldRow = {
      __accountId: AID,
      withUser: { id: 777, name: "Fan 777" },
      hasUnread: false,
      unreadMessagesCount: 0,
      lastMessage: { id: 10, text: "old preview", createdAt: "2026-12-01T00:00:00.000Z", fromUser: { id: 777 } },
    } as unknown as OFChatItem;
    const stagedRow = {
      ...oldRow,
      lastMessage: { id: 20, text: "fresh staged preview", createdAt: "2026-12-01T00:05:00.000Z", fromUser: { id: AID } },
    } as unknown as OFChatItem;

    qc.setQueryData(allKey, { pages: [{ rows: [oldRow], hasMore: false }], pageParams: [0] });
    qc.setQueryData(unreadKey, { pages: [{ rows: [], hasMore: false }], pageParams: [0] });

    eventBus.runBatch(() => {
      patchChatCaches(qc, AID, (data, { key }) =>
        key[3] === "unread" ? data : { ...data, pages: [{ ...data.pages[0], rows: [stagedRow] }] },
      );
      flipCachedReadState(qc, AID, { fanId: 777, unread: true, at: Date.now() });
    });

    const unreadRows = (qc.getQueryData(unreadKey) as { pages: { rows: OFChatItem[] }[] }).pages[0].rows;
    expect(unreadRows).toHaveLength(1);
    expect(unreadRows[0].lastMessage?.text).toBe("fresh staged preview");
  });

  it.each([
    ["the fan's own batch starts again and lands on the new amount", ["fan-spend", AID, "1,2"], 1, 2, 500],
    ["another fan's batch is left alone", ["fan-spend", AID, "1,2"], 9, 1, 100],
    ["the Creator's purchase feed starts again and holds the sale", ["last-purchases", AID], 9, 2, 500],
    ["another Creator's purchase feed is left alone", ["last-purchases", "200"], 1, 1, 100],
  ])("a sale during a first read: %s", async (_name, queryKey, sold, reads, amount) => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime: useLive } = await import("@/hooks/useInboxRealtime");
    let cents = 100;
    const read = vi.fn(() => {
      const asked = cents;
      return new Promise<number>((r) => { setTimeout(() => r(asked), 1_000); });
    });
    const { result } = renderHook(() => {
      useLive();
      return useQuery({ queryKey, queryFn: read, staleTime: Infinity }).data;
    }, { wrapper });
    eventBus.setScope("all");
    await act(async () => { await vi.advanceTimersByTimeAsync(60); });
    const es = FakeES.all[FakeES.all.length - 1];
    es.onopen?.();
    cents = 500;
    act(() => { es.emit("transaction_recorded", "tx.1", JSON.stringify({ __account_id: AID, transaction_recorded: { fan_id: sold } })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    expect(read).toHaveBeenCalledTimes(reads);
    expect(result.current).toBe(amount);
  });

  it("marks queued trailing spend invalidations stale on unmount", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime: useLive } = await import("@/hooks/useInboxRealtime");

    const spendA = ["fan-spend", AID, "1"] as const;
    const spendB = ["fan-spend", AID, "2"] as const;
    qc.setQueryData(spendA, { spend: {} });
    qc.setQueryData(spendB, { spend: {} });

    const { unmount } = renderHook(() => useLive(), { wrapper });
    eventBus.setScope("all");
    vi.advanceTimersByTime(60);
    const es = FakeES.all[FakeES.all.length - 1];
    es.onopen?.();

    act(() => {
      es.emit("transaction_recorded", "tx.1", JSON.stringify({ __account_id: AID, transaction_recorded: { fan_id: 1 } }));
      es.emit("transaction_recorded", "tx.2", JSON.stringify({ __account_id: AID, transaction_recorded: { fan_id: 2 } }));
    });
    expect(qc.getQueryState(spendA)?.isInvalidated).toBe(true);
    expect(qc.getQueryState(spendB)?.isInvalidated).toBe(false);

    unmount();
    expect(qc.getQueryState(spendB)?.isInvalidated).toBe(true);
  });

  it("keeps subscribed open-chat typing entries when off-screen typing exceeds MAX_UNTIL_ENTRIES", () => {
    const onChange = vi.fn();
    applyTypingEvent({ __account_id: AID, chat_typing: { fan_id: 1 } }, "chat_typing");
    const off = subscribeFanTyping(AID, 1, onChange);

    for (let i = 0; i < 140; i++) {
      applyTypingEvent({ __account_id: AID, chat_typing: { fan_id: 10_000 + i } }, "chat_typing");
    }
    applyTypingEvent({ __account_id: AID, api2_chat_message: { fromUser: { id: 1 } } }, "api2_chat_message");
    expect(onChange).toHaveBeenCalledTimes(1);
    off();
  });

  it("unregisters nameMapStore batch flusher when last subscriber unmounts", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { useOFUserNameMap } = await import("@/hooks/useOFUser");
    const onBatchEndSpy = vi.spyOn(eventBus, "onBatchEnd");
    const cleanupSpies: ReturnType<typeof vi.fn>[] = [];
    onBatchEndSpy.mockImplementation((fn) => {
      const origOff = Object.getPrototypeOf(eventBus).onBatchEnd.call(eventBus, fn);
      const off = vi.fn(() => { origOff(); });
      cleanupSpies.push(off);
      return off;
    });

    const { unmount } = renderHook(() => useOFUserNameMap(), { wrapper });
    expect(cleanupSpies.length).toBeGreaterThanOrEqual(1);
    unmount();
    expect(cleanupSpies.every((fn) => fn.mock.calls.length === 1)).toBe(true);
  });

  it("flushes staggered multi-creator sale timers per account without firing another creator early", async () => {
    vi.resetModules();
    const { eventBus } = await import("@/lib/events");
    const { useInboxRealtime: useLive } = await import("@/hooks/useInboxRealtime");

    qc.setQueryData(["last-purchases", "100"], {});
    qc.setQueryData(["last-purchases", "200"], {});
    const invSpy = vi.spyOn(qc, "invalidateQueries");
    renderHook(() => useLive(), { wrapper });
    eventBus.setScope("all");
    vi.advanceTimersByTime(60);
    const es = FakeES.all[FakeES.all.length - 1];
    es.onopen?.();
    invSpy.mockClear();

    act(() => {
      es.emit("transaction_recorded", "m1", JSON.stringify({ __account_id: "100", transaction_recorded: { fan_id: 1 } }));
      es.emit("transaction_recorded", "m2", JSON.stringify({ __account_id: "100", transaction_recorded: { fan_id: 2 } }));
      vi.advanceTimersByTime(60);
      vi.advanceTimersByTime(390);
      es.emit("transaction_recorded", "m3", JSON.stringify({ __account_id: "200", transaction_recorded: { fan_id: 3 } }));
      vi.advanceTimersByTime(40);
      es.emit("transaction_recorded", "m4", JSON.stringify({ __account_id: "200", transaction_recorded: { fan_id: 4 } }));
      vi.advanceTimersByTime(100);
    });

    const bCallsAt510 = invSpy.mock.calls.filter(([f]) => Array.isArray(f?.queryKey) && f.queryKey[0] === "last-purchases" && f.queryKey[1] === "200");
    expect(bCallsAt510).toHaveLength(1);

    act(() => { vi.advanceTimersByTime(500); });
    const bCallsAfter = invSpy.mock.calls.filter(([f]) => Array.isArray(f?.queryKey) && f.queryKey[0] === "last-purchases" && f.queryKey[1] === "200");
    expect(bCallsAfter).toHaveLength(2);
  });
});
