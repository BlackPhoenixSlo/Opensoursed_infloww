import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { InfiniteQueryObserver, QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { OFChatItem, OFMessage } from "@/lib/relay";

const A = "1000001";
const FAN = 9001001;
const OTHER = 9001002;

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
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: A }] }));
vi.mock("@/lib/relay", async (original) => ({
  ...(await original<typeof import("@/lib/relay")>()), relay: { get: vi.fn(), post: vi.fn() }, relayFocus: () => null,
}));

import { relay } from "@/lib/relay";
import { MASS_PLACEHOLDER_MIN, mergeTopPage, prefetchChatMessages, useChatMessages } from "@/hooks/useChatMessages";
import "@/hooks/useChatList";
import { RELIST_MS, useInboxRealtime } from "@/hooks/useInboxRealtime";

const at = (id: number) => new Date(Date.now() - 60_000 + (id % 1000) * 1000).toISOString();
const msg = (id: number, from: number | string = FAN) =>
  ({ id, text: `m${id}`, createdAt: at(id), fromUser: { id: from }, media: [], mediaCount: 0, price: 0 }) as unknown as OFMessage;
const row = (fanId: number, last: number) => ({
  withUser: { id: fanId, name: `fan${fanId}` }, __accountId: A, hasUnread: false, unreadMessagesCount: 0,
  lastMessage: { id: last, text: `m${last}`, createdAt: at(last), fromUser: { id: A } },
}) as unknown as OFChatItem;
const LIST = ["chats", "all", A, null, null, null, 30] as const;
const listData = (rows: OFChatItem[]) => ({ pages: [{ rows, hasMore: false, moreAccounts: [], askedAt: 1 }], pageParams: [0] });
const page = (...newestFirst: OFMessage[]) => ({ list: newestFirst, hasMore: false });
const thread = (fanId = FAN) => ["messages", A, fanId] as const;

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const signal = (fanId = FAN, accountId = A) => act(async () => {
  handlers.get("chat_gap_filled")?.forEach((h) => h({ __account_id: accountId, chat_gap_filled: { fan_id: fanId } }));
});
const get = vi.mocked(relay.get);
const reads = () => get.mock.calls.map(([path]) => String(path));

async function openChat(held: OFMessage[]) {
  get.mockResolvedValue(page(...held.slice().reverse()));
  const hook = renderHook(() => { useInboxRealtime(); return useChatMessages({ accountId: A, fanId: FAN }); }, { wrapper });
  await waitFor(() => expect(client.getQueryData(thread())).toHaveLength(held.length));
  get.mockClear();
  return hook;
}

beforeEach(() => {
  handlers.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("useInboxRealtime — chat_gap_filled", () => {
  it("the open chat re-reads its head with a peek and shows the missed messages once, in order; no list row is made up", async () => {
    const list = listData([row(OTHER, 5), row(FAN, 12)]);
    client.setQueryData(LIST, list);
    await openChat([msg(10)]);
    get.mockResolvedValue(page(msg(12, A), msg(11), msg(10)));

    await signal();
    await waitFor(() => expect(client.getQueryData<OFMessage[]>(thread())?.map((m) => m.id)).toEqual([10, 11, 12]));
    await signal();

    expect(client.getQueryData<OFMessage[]>(thread())?.map((m) => m.id)).toEqual([10, 11, 12]);
    expect(reads()).toHaveLength(2);
    for (const path of reads()) expect(path).toMatch(new RegExp(`/chats/${FAN}/messages\\?.*peek=1`));
    expect(client.getQueryData(LIST)).toBe(list);
  });

  it("a chat nobody has open reads nothing now and re-reads when opened; no row appears for an unloaded fan", async () => {
    const list = listData([row(FAN, 10)]);
    client.setQueryData(LIST, list);
    client.setQueryData(thread(OTHER), [msg(3, OTHER)]);
    await openChat([msg(10)]);

    await signal(OTHER);
    await signal(7777777);
    await signal(FAN, "2000002");

    expect(reads()).toEqual([]);
    expect(client.getQueryState(thread(OTHER))?.isInvalidated).toBe(true);
    expect(client.getQueryState(thread(7777777))).toBeUndefined();
    expect(client.getQueryData(LIST)).toBe(list);
  });

  it("a whole gap re-reads that Creator's list once, so rows show OF's own last message and read state", async () => {
    client.setQueryData(LIST, listData([row(OTHER, 5), row(FAN, 10)]));
    const queryFn = vi.fn(async () => listData([]).pages[0]);
    const stop = new InfiniteQueryObserver(client, {
      queryKey: LIST, queryFn, initialPageParam: 0, getNextPageParam: () => undefined, staleTime: Infinity,
    }).subscribe(() => {});
    get.mockResolvedValue({ list: [row(FAN, 12), row(OTHER, 11)], hasMore: false });
    const listReads = () => reads().filter((path) => path.startsWith("/api/of/v2/chats?"));
    renderHook(() => useInboxRealtime(), { wrapper });
    vi.useFakeTimers();
    try {
      await signal(FAN, "2000002");
      await act(() => vi.advanceTimersByTimeAsync(RELIST_MS));
      expect(reads()).toEqual([]);

      await signal(FAN);
      await signal(OTHER);
      await act(() => vi.advanceTimersByTimeAsync(RELIST_MS - 1));
      await signal(FAN, "2000002");
      expect(listReads()).toEqual([]);
      await act(() => vi.advanceTimersByTimeAsync(1));
      vi.useRealTimers();
      await waitFor(() => expect(client.getQueryData<ReturnType<typeof listData>>(LIST)!.pages[0].rows
        .map((r) => [r.lastMessage?.id, r.hasUnread])).toEqual([[12, false], [11, false]]));
      expect(listReads()).toEqual(["/api/of/v2/chats?limit=30&offset=0&order=recent"]);
      expect(queryFn).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
      stop();
    }
  });

  it("a mass copy lands the way every head re-read lands it, never as an extra live bubble", async () => {
    const held = [msg(10), msg(MASS_PLACEHOLDER_MIN + 11, A)];
    await openChat([msg(10)]);
    act(() => { client.setQueryData(thread(), held); });
    const fresh = [msg(10), msg(11, A)];
    get.mockResolvedValue(page(...fresh.slice().reverse()));

    await signal();
    await waitFor(() => expect(reads()).toHaveLength(1));
    const shown = client.getQueryData<OFMessage[]>(thread())?.map((m) => m.id);
    expect(shown).toEqual(mergeTopPage(held, fresh).map((m) => m.id));
    await act(() => prefetchChatMessages(client, A, FAN, { staleTime: 0, yieldOnOpen: false }));
    expect(client.getQueryData<OFMessage[]>(thread())?.map((m) => m.id)).toEqual(shown);
  });
});
