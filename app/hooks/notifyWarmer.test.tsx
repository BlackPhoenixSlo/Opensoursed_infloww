import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { OFChatItem } from "@/lib/relay";

const A = "1000001";
const B = "1000002";
const FOREIGN = "3000003";
const AT = "2026-12-10T10:00:00.000Z";

type Handler = (env: unknown) => void;
const handlers = new Map<string, Set<Handler>>();
vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: Handler) {
      let set = handlers.get(type);
      if (!set) { set = new Set(); handlers.set(type, set); }
      set.add(fn);
      return () => set!.delete(fn);
    },
    isConnected: () => true,
    onStateChange: () => () => {},
  },
}));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: A }, { id: B }] }));
vi.mock("@/hooks/useServerScheduledSends", () => ({
  scheduledSendsKey: (a: string, f: number) => ["scheduled-sends", a, f],
}));
vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn() } }));
vi.mock("@/lib/perfLog", () => ({
  perfOpId: () => "op", perfLog: () => {}, perfDelivered: () => {}, perfError: () => {},
  perfPaintPending: () => {}, perfPaintOnce: () => {},
}));

import { relay } from "@/lib/relay";
import { useChatMessages } from "@/hooks/useChatMessages";
import { notifyWarmer } from "@/hooks/notifyWarmer";
import { useInboxRealtime } from "@/hooks/useInboxRealtime";
import { useUnreadMessagesPrefetch } from "@/hooks/useUnreadMessagesPrefetch";

const relayGet = relay.get as unknown as Mock;
const isSeed = (path: unknown) => String(path).startsWith("/admin/messages/");
const ofCalls = () => relayGet.mock.calls.filter(([path]) => !isSeed(path));
const reads = () => ofCalls().map(([path, ctx]) => ({
  aid: (ctx as { accountId: string }).accountId,
  fan: Number(String(path).split("/")[5]),
  priority: (ctx as { priority?: string }).priority,
  peek: String(path).endsWith("&peek=1"),
}));
const thumb = (name: string) => ({ type: "photo", files: { thumb: { url: `https://cdn.test/${name}.jpg` } } });
let preloaded: string[] = [];
const preloadedNames = () => preloaded.map((u) => new URLSearchParams(u.split("?")[1]).get("u")?.match(/test\/(.+)\.jpg/)?.[1]);

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) =>
  <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const fire = (env: unknown) => act(() => { handlers.get("api2_chat_message")?.forEach((h) => h(env)); });
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });

let nextId = 7000;
function inbound(fan: number, { aid = A, media = [] as unknown[], at = AT } = {}) {
  return {
    __account_id: aid,
    api2_chat_message: { id: ++nextId, text: "hey", fromUser: { id: fan, name: "f" }, createdAt: at, media, mediaCount: media.length },
  };
}
const outbound = (fan: number) => ({
  __account_id: A,
  api2_chat_message: { id: ++nextId, text: "yo", fromUser: { id: Number(A) }, toUser: { id: fan }, createdAt: AT },
});

beforeEach(() => {
  handlers.clear();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(Date.parse(AT));
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  relayGet.mockReset();
  relayGet.mockImplementation(async (path: string) => (isSeed(path)
    ? { messages: [], limit: 30, next_before_id: null }
    : { list: [{ id: 1, text: "old", fromUser: { id: 1 }, createdAt: "2026-12-10T09:00:00.000Z", media: [thumb(`head-${path.split("/")[5]}`)] }], hasMore: false }));
  preloaded = [];
  vi.stubGlobal("Image", class { set src(u: string) { preloaded.push(u); } });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("notifyWarmer via useInboxRealtime", () => {
  it("inbound for an uncached chat: one peek background read of its head page, then its newest thumbs", async () => {
    renderHook(() => useInboxRealtime(), { wrapper });
    fire(inbound(11, { media: [thumb("evt")] }));
    await waitFor(() => expect(preloadedNames()).toEqual(["evt", "head-11"]));
    expect(reads()).toEqual([{ aid: A, fan: 11, priority: "background", peek: true }]);
  });

  it("OF's head page lags the event: the warmed cache still holds the event message", async () => {
    renderHook(() => useInboxRealtime(), { wrapper });
    const evt = inbound(13);
    fire(evt);
    await waitFor(() => expect(client.getQueryState(["messages", A, 13])?.fetchStatus).toBe("idle"));
    expect(client.getQueryData<{ id: number }[]>(["messages", A, 13])?.map((m) => m.id).sort())
      .toEqual([1, evt.api2_chat_message.id]);
    expect(reads()).toEqual([{ aid: A, fan: 13, priority: "background", peek: true }]);
  });

  it("a hidden tab warms nothing", async () => {
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    client.setQueryData(["messages", A, 15], [{ id: 1, text: "old", fromUser: { id: 15 }, createdAt: "2026-12-10T09:00:00.000Z" }]);
    renderHook(() => useInboxRealtime(), { wrapper });
    fire(inbound(14, { media: [thumb("evt")] }));
    fire(inbound(15, { media: [thumb("evt")] }));
    await flush();
    hidden.mockRestore();
    expect(reads()).toEqual([]);
    expect(preloaded).toEqual([]);
  });

  it("inbound for a cached chat: the event's thumbs only, no read", async () => {
    client.setQueryData(["messages", A, 12], [{ id: 1, text: "old", fromUser: { id: 12 }, createdAt: "2026-12-10T09:00:00.000Z" }]);
    renderHook(() => useInboxRealtime(), { wrapper });
    fire(inbound(12, { media: [thumb("evt")] }));
    await flush();
    expect(preloadedNames()).toEqual(["evt"]);
    expect(reads()).toEqual([]);
  });

  it("4th chat of one Creator inside 10 s is not read; after 10 s it is; another Creator is unaffected", async () => {
    renderHook(() => useInboxRealtime(), { wrapper });
    for (const fan of [21, 22, 23, 24]) fire(inbound(fan));
    fire(inbound(31, { aid: B }));
    await flush();
    expect(reads().map((r) => `${r.aid}:${r.fan}`)).toEqual([`${A}:21`, `${A}:22`, `${A}:23`, `${B}:31`]);

    vi.setSystemTime(Date.parse(AT) + 9_999);
    fire(inbound(24, { at: "2026-12-10T10:00:09.000Z" }));
    await flush();
    expect(reads()).toHaveLength(4);

    vi.setSystemTime(Date.parse(AT) + 10_000);
    fire(inbound(24, { at: "2026-12-10T10:00:10.000Z" }));
    await flush();
    expect(reads().map((r) => r.fan)).toEqual([21, 22, 23, 31, 24]);
  });

  it("thumbs-only events of cached chats take no cap slot: 3 uncached chats are still read", async () => {
    for (const fan of [81, 82, 83, 84]) {
      client.setQueryData(["messages", A, fan], [{ id: 1, text: "old", fromUser: { id: fan }, createdAt: "2026-12-10T09:00:00.000Z" }]);
    }
    renderHook(() => useInboxRealtime(), { wrapper });
    for (const fan of [81, 82, 83, 84]) fire(inbound(fan, { media: [thumb(`evt-${fan}`)] }));
    for (const fan of [85, 86, 87]) fire(inbound(fan));
    await flush();
    expect(preloadedNames().slice(0, 4)).toEqual(["evt-81", "evt-82", "evt-83", "evt-84"]);
    expect(reads().map((r) => r.fan)).toEqual([85, 86, 87]);
  });

  it("an SSE replay of a warmed message after its thread was GC'd reads nothing", async () => {
    renderHook(() => useInboxRealtime(), { wrapper });
    const evt = inbound(91);
    fire(evt);
    await waitFor(() => expect(client.getQueryState(["messages", A, 91])?.fetchStatus).toBe("idle"));
    client.removeQueries({ queryKey: ["messages", A, 91], exact: true });
    vi.setSystemTime(Date.parse(AT) + 60_000);
    fire(evt);
    await flush();
    expect(reads()).toEqual([{ aid: A, fan: 91, priority: "background", peek: true }]);
  });

  it("outbound, stale replay, other principal's Creator, fresh cache without media: nothing", async () => {
    const row = {
      withUser: { id: 42 }, __accountId: A, hasUnread: false, unreadMessagesCount: 0,
      lastMessage: { id: 1, text: "newer", createdAt: "2026-12-10T11:00:00.000Z", fromUser: { id: 42 } },
    } as OFChatItem;
    client.setQueryData(["chats", "all", `${A},${B}`, null, null, null, 30], { pages: [{ rows: [row], hasMore: false, askedAt: 1 }], pageParams: [0] });
    client.setQueryData(["messages", A, 43], [{ id: 1, text: "old", fromUser: { id: 43 }, createdAt: "2026-12-10T09:00:00.000Z" }]);
    renderHook(() => useInboxRealtime(), { wrapper });

    fire(outbound(41));
    fire(inbound(42, { media: [thumb("stale")] }));
    fire(inbound(44, { aid: FOREIGN, media: [thumb("foreign")] }));
    fire(inbound(43));
    await flush();
    expect(reads()).toEqual([]);
    expect(preloaded).toEqual([]);
  });

  it("an open chat: no warm read while its own read is in flight, no thumbs once it shows", async () => {
    let land!: (v: unknown) => void;
    relayGet.mockImplementationOnce(() => new Promise((r) => { land = r; }));
    renderHook(() => useInboxRealtime(), { wrapper });
    renderHook(() => useChatMessages({ accountId: A, fanId: 51 }), { wrapper });
    await flush();
    fire(inbound(51));
    await flush();
    expect(reads()).toEqual([{ aid: A, fan: 51, priority: undefined, peek: false }]);

    await act(async () => { land({ list: [], hasMore: false }); });
    fire(inbound(51, { media: [thumb("evt")] }));
    await flush();
    expect(reads()).toHaveLength(1);
    expect(preloaded).toEqual([]);
  });

  it("opening the chat mid-warm moves its read to the user lane as a plain head read; the event message survives the cancel while OF's head lags", async () => {
    const signals: (AbortSignal | undefined)[] = [];
    relayGet.mockImplementation(((path: string, ctx?: { priority?: string }, signal?: AbortSignal) => {
      signals.push(signal);
      if (ctx?.priority === "background") {
        return new Promise((_r, reject) => signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
      }
      return Promise.resolve({ list: [], hasMore: false, path });
    }) as never);
    renderHook(() => useInboxRealtime(), { wrapper });
    const evt = inbound(61);
    fire(evt);
    await flush();
    renderHook(() => useChatMessages({ accountId: A, fanId: 61 }), { wrapper });
    await waitFor(() => expect(ofCalls()).toHaveLength(2));
    expect(reads()).toEqual([
      { aid: A, fan: 61, priority: "background", peek: true },
      { aid: A, fan: 61, priority: undefined, peek: false },
    ]);
    expect(signals[0]?.aborted).toBe(true);
    await waitFor(() => expect(client.getQueryState(["messages", A, 61])?.dataUpdatedAt).toBeGreaterThan(0));
    expect(client.getQueryData<{ id: number }[]>(["messages", A, 61])?.map((m) => m.id)).toEqual([evt.api2_chat_message.id]);
  });

  it("the unread warm reads no chat the notify warm is reading or has read", async () => {
    let land!: (v: unknown) => void;
    relayGet.mockImplementation(async (path: string) => (isSeed(path)
      ? { messages: [], limit: 30, next_before_id: null }
      : new Promise((r) => { land = r; })));
    renderHook(() => useInboxRealtime(), { wrapper });
    const evt = inbound(71);
    fire(evt);
    await flush();
    const row = {
      withUser: { id: 71 }, __accountId: A, hasUnread: true, unreadMessagesCount: 1,
      lastMessage: { id: evt.api2_chat_message.id, createdAt: AT },
    } as OFChatItem;
    const unread = renderHook((p: { rows: OFChatItem[] }) => useUnreadMessagesPrefetch(p.rows, true, [1]), {
      wrapper, initialProps: { rows: [row] },
    });
    await flush();
    await act(async () => { land({ list: [{ id: evt.api2_chat_message.id, text: "hey", fromUser: { id: 71 }, createdAt: AT }], hasMore: false }); });
    unread.rerender({ rows: [{ ...row }] });
    await flush();
    expect(reads().map((r) => r.fan)).toEqual([71]);
  });
});

describe("notifyWarmer after a send (the next unread row's lastMessage)", () => {
  const next = (fan: number, id: number) => ({ accountId: A, fanId: fan, msg: { id } });

  it("uncached: one peek background read; the same row again reads nothing", async () => {
    const warm = notifyWarmer(client);
    warm(next(61, 900));
    await waitFor(() => expect(client.getQueryState(["messages", A, 61])?.fetchStatus).toBe("idle"));
    warm(next(61, 900));
    await flush();
    expect(reads()).toEqual([{ aid: A, fan: 61, priority: "background", peek: true }]);
  });

  it("shares one burst budget per QueryClient with the realtime warmer", async () => {
    renderHook(() => useInboxRealtime(), { wrapper });
    for (const fan of [63, 64, 65]) fire(inbound(fan));
    notifyWarmer(client)(next(66, 902));
    await flush();
    expect(notifyWarmer(client)).toBe(notifyWarmer(client));
    expect(reads().map((r) => r.fan)).toEqual([63, 64, 65]);
  });

  it("already warm (the unread prefetch's first tier cached it): no read", async () => {
    client.setQueryData(["messages", A, 62], [{ id: 901, text: "hey", fromUser: { id: 62 }, createdAt: AT }],
      { updatedAt: Date.parse(AT) - 60_000 });
    notifyWarmer(client)(next(62, 901));
    await flush();
    expect(reads()).toEqual([]);
  });

  it("cached but stale (lacks the row's lastMessage): one peek read", async () => {
    client.setQueryData(["messages", A, 67], [{ id: 1, text: "old", fromUser: { id: 67 }, createdAt: "2026-12-10T09:00:00.000Z" }],
      { updatedAt: Date.parse(AT) - 60_000 });
    notifyWarmer(client)(next(67, 903));
    await waitFor(() => expect(client.getQueryState(["messages", A, 67])?.fetchStatus).toBe("idle"));
    expect(reads()).toEqual([{ aid: A, fan: 67, priority: "background", peek: true }]);
  });

  it("fresh cache lacking the row's lastMessage: still one peek read", async () => {
    client.setQueryData(["messages", A, 68], [{ id: 1, text: "old", fromUser: { id: 68 }, createdAt: "2026-12-10T09:00:00.000Z" }]);
    notifyWarmer(client)(next(68, 904));
    await waitFor(() => expect(reads()).toEqual([{ aid: A, fan: 68, priority: "background", peek: true }]));
  });
});
