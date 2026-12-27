import { act, renderHook } from "@testing-library/react";
import { defaultScheduler, focusManager, notifyManager, QueryClientProvider, useQuery, type QueryClient } from "@tanstack/react-query";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";

import { chatDetailQuery } from "@/lib/chatDetailQuery";
import { relay, type OFChatItem, type OFMessage } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";
import {
  chatsKeyCoversAccount, chatsKeyCoversAnyAccount, findLiveChat, newestOutgoing, newestReadPointer, sameChatSurfaceRow, seenPollDelay,
  useSeenPointerPoll, type OutgoingRef,
} from "./chatSurfaceLive";

const row = (over: Partial<OFChatItem> = {}): OFChatItem => ({
  __accountId: "a1",
  withUser: { id: 42, name: "Fan", username: "fan42", displayName: null, notice: null },
  lastReadMessageId: 100,
  countPinnedMessages: 0,
  canSendMessage: true,
  canNotSendReason: null,
  lastMessage: { id: 101, text: "hi" },
  ...over,
} as unknown as OFChatItem);

describe("newestReadPointer", () => {
  it("returns the larger pointer, the one that is set, or null", () => {
    expect(newestReadPointer(40, 52)).toBe(52);
    expect(newestReadPointer(52, 40)).toBe(52);
    expect(newestReadPointer(null, 52)).toBe(52);
    expect(newestReadPointer(40, undefined)).toBe(40);
    expect(newestReadPointer(null, null)).toBeNull();
    expect(newestReadPointer(undefined, undefined)).toBeNull();
  });
});

describe("sameChatSurfaceRow", () => {
  it.each<[string, OFChatItem | null, OFChatItem | null, boolean, boolean]>([
    ["both null", null, null, false, true],
    ["null to row", null, row(), false, false],
    ["lastMessage bump ignored once thread has messages", row(), row({ lastMessage: { id: 102, text: "sent" } as OFChatItem["lastMessage"] }), false, true],
    ["lastMessage bump detected while loading preview", row(), row({ lastMessage: { id: 102, text: "sent" } as OFChatItem["lastMessage"] }), true, false],
    ["lastReadMessageId change detected", row(), row({ lastReadMessageId: 102 }), false, false],
    ["countPinnedMessages change detected", row(), row({ countPinnedMessages: 1 }), false, false],
    ["canSendMessage change detected", row(), row({ canSendMessage: false }), false, false],
    ["canNotSendReason change detected", row(), row({ canNotSendReason: "blocked" }), false, false],
    ["withUser displayName change detected", row(), row({ withUser: { ...row().withUser, displayName: "VIP" } }), false, false],
    ["withUser customNickname change detected", row(), row({ withUser: { ...row().withUser, customNickname: "Whale" } }), false, false],
    ["different fanId detected", row(), row({ withUser: { ...row().withUser, id: 99 } }), false, false],
    ["different accountId detected", row(), row({ __accountId: "a2" }), false, false],
    ["tempId settle detected while loading preview", row({ lastMessage: { id: 101, text: "hi", _tempId: -1 } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage price change detected while loading preview", row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", price: 10 } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage isTip change detected while loading preview", row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", isTip: true } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage mediaCount change detected while loading preview", row({ lastMessage: { id: 101, text: "hi", mediaCount: 0 } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", mediaCount: 1 } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage fromUser change detected while loading preview", row({ lastMessage: { id: 101, text: "hi" } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", fromUser: { id: 42 } } as OFChatItem["lastMessage"] }), true, false],
    ["lastMessage isFree change detected while loading preview", row({ lastMessage: { id: 101, text: "hi", isFree: true } as OFChatItem["lastMessage"] }), row({ lastMessage: { id: 101, text: "hi", isFree: false } as OFChatItem["lastMessage"] }), true, false],
    ["unreadMessagesCount change ignored by ChatSurface", row({ unreadMessagesCount: 0 }), row({ unreadMessagesCount: 3 }), false, true],
  ])("%s", (_name, a, b, needPreview, want) => {
    expect(sameChatSurfaceRow(a, b, needPreview)).toBe(want);
  });
});

describe("chatsKeyCoversAccount", () => {
  it.each<[string, readonly unknown[], string, boolean]>([
    ["matching model key", ["chats", "model", "a1", null], "a1", true],
    ["other model key", ["chats", "model", "a2", null], "a1", false],
    ["cell-mode model key matching", ["chats", "model", "a1,@u:1:2", null], "a1", true],
    ["cell-mode model key other account", ["chats", "model", "a2,@u:1:2", null], "a1", false],
    ["all key containing account", ["chats", "all", "a1,a2", null], "a1", true],
    ["all key excluding account", ["chats", "all", "a2,a3", null], "a1", false],
    ["cell-mode all key containing account", ["chats", "all", "a1,a2,@u:1:2", null], "a1", true],
    ["cell-mode all key excluding account", ["chats", "all", "a2,a3,@u:1:2", null], "a1", false],
    ["bare chats prefix", ["chats"], "a1", true],
    ["non-chats key", ["messages", "a1"], "a1", false],
  ])("%s", (_name, key, acct, want) => {
    expect(chatsKeyCoversAccount(key, acct)).toBe(want);
  });
});

describe("chatsKeyCoversAnyAccount", () => {
  it("matches Cell-mode model and all keys for any tracked account", () => {
    const accounts = new Set(["a1", "a3"]);
    expect(chatsKeyCoversAnyAccount(["chats", "model", "a1,@u:1:2", null], accounts)).toBe(true);
    expect(chatsKeyCoversAnyAccount(["chats", "model", "a2,@u:1:2", null], accounts)).toBe(false);
    expect(chatsKeyCoversAnyAccount(["chats", "all", "a2,a3,@u:1:2", null], accounts)).toBe(true);
    expect(chatsKeyCoversAnyAccount(["chats", "all", "a2,a4,@u:1:2", null], accounts)).toBe(false);
  });
});

describe("findLiveChat", () => {
  it("prefers the freshest cached chats query when copies disagree", () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(
      ["chats", "model", "a1", "unread", null, null, 20],
      { pages: [{ rows: [row({ canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false }], pageParams: [0] },
      { updatedAt: 1_000 },
    );
    qc.setQueryData(
      ["chats", "model", "a1", null, null, null, 20],
      { pages: [{ rows: [row({ canSendMessage: true, canNotSendReason: null })], hasMore: false }], pageParams: [0] },
      { updatedAt: 2_000 },
    );

    expect(findLiveChat(qc, "a1", 42)?.canSendMessage).toBe(true);
  });

  it("prefers a newer filtered page over a stale retained page two after head-page poll", () => {
    const qc = makeTestQueryClient();
    qc.setQueryData(
      ["chats", "model", "a1", null, null, null, 20],
      {
        pages: [
          { rows: [row({ withUser: { ...row().withUser, id: 99 } })], hasMore: true, askedSeq: 50, askedAt: 5_000 },
          { rows: [row({ canSendMessage: false, canNotSendReason: "blocked" })], hasMore: false, askedSeq: 10, askedAt: 1_000 },
        ],
        pageParams: [0, 20],
      },
      { updatedAt: 5_000 },
    );
    qc.setQueryData(
      ["chats", "model", "a1", "unread", null, null, 20],
      {
        pages: [
          { rows: [row({ canSendMessage: true, canNotSendReason: null })], hasMore: false, askedSeq: 30, askedAt: 3_000 },
        ],
        pageParams: [0],
      },
      { updatedAt: 3_000 },
    );

    expect(findLiveChat(qc, "a1", 42)?.canSendMessage).toBe(true);
  });
});

const MIN = 60_000;

describe("seenPollDelay (by age of our newest outgoing message)", () => {
  const base = { visible: true, outgoingId: 105 as number | null, readPointer: 100 as number | null, ageMs: 0 };
  it.each<[string, Partial<typeof base>, number | null]>([
    ["message just sent: 30 s", {}, 30_000],
    ["no read pointer yet: 30 s", { readPointer: null }, 30_000],
    ["message 5:59 old: still 30 s, one step past the 5-min promise so the 30 s cache clears", { ageMs: 6 * MIN - 1 }, 30_000],
    ["message 6 min old: backs off to 60 s", { ageMs: 6 * MIN }, 60_000],
    ["message 10 min old: 120 s", { ageMs: 10 * MIN }, 120_000],
    ["message 20 min old: 300 s", { ageMs: 20 * MIN }, 300_000],
    ["message 25 min old: 300 s, lands at 30 min", { ageMs: 25 * MIN }, 300_000],
    ["message 25 min + 1 ms old: stops, next check would pass 30 min", { ageMs: 25 * MIN + 1 }, null],
    ["message 30 min old: stops", { ageMs: 30 * MIN }, null],
    ["hidden tab: stops", { visible: false }, null],
    ["seen (pointer = outgoing): stops", { readPointer: 105 }, null],
    ["seen (pointer past outgoing): stops", { readPointer: 120 }, null],
    ["no outgoing: stops", { outgoingId: null }, null],
  ])("%s", (_name, over, want) => {
    expect(seenPollDelay({ ...base, ...over })).toBe(want);
  });
});

describe("newestOutgoing", () => {
  const AT = "2026-12-20T10:00:00+00:00";
  const m = (id: number | string, from: number, extra: Partial<OFMessage> = {}) =>
    ({ id, fromUser: { id: from }, createdAt: AT, ...extra } as unknown as OFMessage);
  const at = Date.parse(AT);
  it.each<[string, OFMessage[], OutgoingRef | null]>([
    ["empty thread", [], null],
    ["fan only", [m(1, 42)], null],
    ["newest ours", [m(1, 42), m(2, 7)], { id: 2, at }],
    ["ours then fan reply", [m(1, 7), m(2, 42)], { id: 1, at }],
    ["skips optimistic", [m(3, 7), m(-1, 7, { _tempId: -1 })], { id: 3, at }],
    ["skips a mass-send placeholder after the real send", [m(3, 7), m(5_000_000_000_000_001, 7)], { id: 3, at }],
    ["string id", [m("4000000000001", 7)], { id: 4000000000001, at }],
    ["zone-less relay stamp read as UTC", [m(4, 7, { createdAt: "2026-12-20 10:00:00" })], { id: 4, at }],
    ["no parseable time: no poll", [m(4, 7, { createdAt: "" })], null],
  ])("%s", (_name, msgs, want) => {
    expect(newestOutgoing(msgs, 7)).toEqual(want);
  });
});

describe("useSeenPointerPoll", () => {
  let get: MockInstance;
  let qc: QueryClient;
  const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
  const sent = (id: number, agoMs = 0): OutgoingRef => ({ id, at: Date.now() - agoMs });
  const pointer = (id: number) => Promise.resolve({ lastReadMessageId: id });
  const receipt = (outgoingId: number, p: number | null) => (p != null && outgoingId <= p ? "seen" : "delivered");
  const settle = () => act(async () => { await vi.advanceTimersByTimeAsync(0); });

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse("2026-12-20T10:00:00Z"));
    notifyManager.setScheduler((cb) => cb());
    focusManager.setFocused(true);
    qc = makeTestQueryClient();
    get = vi.spyOn(relay, "get");
  });
  afterEach(() => {
    get.mockRestore();
    qc.clear();
    focusManager.setFocused(undefined);
    notifyManager.setScheduler(defaultScheduler);
    vi.useRealTimers();
  });

  it("reads the shared chat-detail query on open, flips to Seen on a later poll, then stops", async () => {
    get.mockReturnValueOnce(pointer(100)).mockReturnValue(pointer(105));
    const out = sent(105);
    const { result } = renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(get).toHaveBeenCalledTimes(1);
    expect(get.mock.calls[0][0]).toBe("/api/of/v2/chats/42");
    expect(get.mock.calls[0][1]).toMatchObject({ accountId: "a1", priority: "background" });
    expect(get.mock.calls[0][2]).toBeInstanceOf(AbortSignal);
    expect(receipt(105, result.current)).toBe("delivered");
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    await settle();
    expect(get).toHaveBeenCalledTimes(2);
    expect(receipt(105, result.current)).toBe("seen");
    await act(async () => { await vi.advanceTimersByTimeAsync(30 * MIN); });
    expect(get).toHaveBeenCalledTimes(2);
    expect(qc.getQueryData(chatDetailQuery("a1", 42).queryKey)).toEqual({ lastReadMessageId: 105 });
  });

  it("never moves the pointer backwards", async () => {
    get.mockReturnValue(pointer(90));
    const out = sent(105);
    const { result } = renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
    await settle();
    expect(get).toHaveBeenCalledTimes(1);
    expect(qc.getQueryData(chatDetailQuery("a1", 42).queryKey)).toEqual({ lastReadMessageId: 90 });
    expect(result.current).toBe(100);
  });

  it.each([10_000, 2 * MIN, 4 * MIN + 40_000, 5 * MIN - 1])(
    "promise: fan reads %i ms after our send, Seen shows within 60 s through the 30 s server cache",
    async (readAfter) => {
      const t0 = Date.now();
      let cacheAt = -Infinity;
      let cached = 100;
      const ofPointer = () => (Date.now() - t0 >= readAfter ? 105 : 100);
      get.mockImplementation(() => {
        if (Date.now() - cacheAt >= 30_000) { cacheAt = Date.now(); cached = ofPointer(); }
        return pointer(cached);
      });
      setTimeout(() => { cacheAt = Date.now(); cached = 100; }, readAfter - 1);
      const out = sent(105);
      const { result } = renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
      await act(async () => { await vi.advanceTimersByTimeAsync(readAfter); });
      expect(result.current).toBe(100);
      let waited = 0;
      while (result.current !== 105 && waited < 2 * MIN) {
        await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
        waited += 1_000;
      }
      expect(result.current).toBe(105);
      expect(waited).toBeLessThanOrEqual(60_000);
    },
  );

  it("backs off by message age and sends nothing after 30 min", async () => {
    get.mockReturnValue(pointer(100));
    const out = sent(105);
    renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(6 * MIN); });
    expect(get).toHaveBeenCalledTimes(1 + 12);
    await act(async () => { await vi.advanceTimersByTimeAsync(4 * MIN); });
    expect(get).toHaveBeenCalledTimes(13 + 4);
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * MIN); });
    expect(get).toHaveBeenCalledTimes(17 + 5);
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * MIN); });
    expect(get).toHaveBeenCalledTimes(22 + 2);
    await act(async () => { await vi.advanceTimersByTimeAsync(60 * MIN); });
    expect(get).toHaveBeenCalledTimes(24);
  });

  it("opening a chat 20 min after the send polls on the age schedule, not from open", async () => {
    get.mockReturnValue(pointer(100));
    const out = sent(105, 20 * MIN);
    renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(60 * MIN); });
    expect(get).toHaveBeenCalledTimes(3);
  });

  it("hidden tab: aborts the queued request, no polls while hidden, rechecks age on return", async () => {
    let signal: AbortSignal | undefined;
    get.mockReturnValueOnce(pointer(100)).mockImplementationOnce((_p, _c, s?: AbortSignal) => {
      signal = s;
      return new Promise(() => {});
    }).mockReturnValue(pointer(100));
    const out = sent(105);
    renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(get).toHaveBeenCalledTimes(2);
    expect(signal?.aborted).toBe(false);
    act(() => { focusManager.setFocused(false); });
    expect(signal?.aborted).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(2 * MIN); });
    expect(get).toHaveBeenCalledTimes(2);
    act(() => { focusManager.setFocused(true); });
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(get).toHaveBeenCalledTimes(3);
    act(() => { focusManager.setFocused(false); });
    await act(async () => { await vi.advanceTimersByTimeAsync(27 * MIN); });
    act(() => { focusManager.setFocused(true); });
    await act(async () => { await vi.advanceTimersByTimeAsync(30 * MIN); });
    expect(get).toHaveBeenCalledTimes(3);
  });

  it("restarts on a new outgoing message after stopping", async () => {
    get.mockReturnValue(pointer(100));
    const { rerender } = renderHook(({ out }) => useSeenPointerPoll("a1", 42, out, 100), {
      wrapper, initialProps: { out: sent(105) },
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(120 * MIN); });
    const stopped = get.mock.calls.length;
    rerender({ out: sent(110) });
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(get).toHaveBeenCalledTimes(stopped + 1);
  });

  it("no outgoing, already seen, not OnlyFans, or a 2-day-old send: never fetches", async () => {
    get.mockReturnValue(pointer(200));
    renderHook(() => useSeenPointerPoll("a1", 42, null, 100), { wrapper });
    renderHook(() => useSeenPointerPoll("a1", 43, sent(100), 100), { wrapper });
    renderHook(() => useSeenPointerPoll("a1", 44, sent(105), 100, false), { wrapper });
    renderHook(() => useSeenPointerPoll("a1", 45, sent(105, 2 * 24 * 60 * MIN), 100), { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * MIN); });
    expect(get).not.toHaveBeenCalled();
  });

  it("uses the money rail's cached chat detail and adds no refetches to it when nothing is unseen", async () => {
    qc.setQueryData(chatDetailQuery("a1", 42).queryKey, { lastReadMessageId: 105 } as OFChatItem);
    const out = sent(105);
    const { result } = renderHook(() => useSeenPointerPoll("a1", 42, out, 100), { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * MIN); });
    expect(result.current).toBe(105);
    expect(get).not.toHaveBeenCalled();

    get.mockReturnValue(pointer(100));
    renderHook(() => {
      useQuery({ ...chatDetailQuery("a1", 77), enabled: true });
      return useSeenPointerPoll("a1", 77, null, 100);
    }, { wrapper });
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * MIN); });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("chat switch aborts the old chat's request and drops its pointer", async () => {
    const signals: AbortSignal[] = [];
    get.mockReturnValueOnce(pointer(105)).mockImplementation((_p, _c, s?: AbortSignal) => {
      if (s) signals.push(s);
      return new Promise(() => {});
    });
    const { result, rerender, unmount } = renderHook(
      ({ fan, out }) => useSeenPointerPoll("a1", fan, out, 100),
      { wrapper, initialProps: { fan: 42 as number, out: sent(105) } },
    );
    await settle();
    expect(result.current).toBe(105);
    rerender({ fan: 43, out: sent(106) });
    expect(result.current).toBe(100);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(signals).toHaveLength(1);
    rerender({ fan: 44, out: sent(107) });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(signals[0].aborted).toBe(true);
    unmount();
    expect(signals[1].aborted).toBe(true);
  });
});
