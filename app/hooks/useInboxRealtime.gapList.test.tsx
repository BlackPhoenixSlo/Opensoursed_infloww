import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, type InfiniteData } from "@tanstack/react-query";

type Handler = (env: unknown) => void;
const handlers = new Map<string, Set<Handler>>();
vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: Handler) {
      if (!handlers.has(type)) handlers.set(type, new Set());
      handlers.get(type)!.add(fn);
      return () => handlers.get(type)!.delete(fn);
    },
    isConnected: () => true, isPaused: () => false, onStateChange: () => () => {},
  },
}));
const accounts = [{ id: "10", platform: "onlyfans" }, { id: "20", platform: "onlyfans" }];
const scopeRef = vi.hoisted(() => ({ current: { kind: "all" } as { kind: "all" } | { kind: "model"; accountId: string } }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: scopeRef.current }) }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ data: { accounts } }), usePlatformAccounts: () => accounts, useActiveAccounts: () => accounts,
}));
vi.mock("@/lib/relay", async (original) => ({
  ...(await original<typeof import("@/lib/relay")>()), relay: { get: vi.fn() }, relayFocus: () => null,
}));

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { relay } from "@/lib/relay";
import type { StampedPage } from "@/lib/chatsCache";
import { rosterKey } from "@/hooks/useAccountRow";
import { useChatList } from "@/hooks/useChatList";
import { RELIST_MS, useInboxRealtime } from "@/hooks/useInboxRealtime";

let client: QueryClient;
let asked: string[];
let last: number;
let heads20: object[] | null;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  asked = [];
  last = 1;
  heads20 = null;
  const chats = (id: string, offset: number) => {
    asked.push(`${id}@${offset}`);
    if (heads20 && id === "20" && offset === 0) return { list: heads20, hasMore: true };
    const createdAt = new Date(Date.now() - 1e6 - offset * 1e3).toISOString();
    return { list: [{ withUser: { id: Number(id) * 1000 + offset }, unreadMessagesCount: 0,
      lastMessage: { id: offset ? 1 : last, text: "x", createdAt, fromUser: { id: 1 } } }], hasMore: true };
  };
  vi.mocked(relay.get).mockImplementation(async (path, ctx) => {
    const qs = new URLSearchParams(path.split("?")[1]);
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    if (path.startsWith("/admin/screens/inbox")) return {
      answers: qs.get("accounts")!.split(",").map((id) => ({ accountId: id, read: "chats", body: chats(id, Number(qs.get("cursor"))) })),
    } as never;
    if (path.startsWith("/api/of/v2/chats?")) return chats(ctx!.accountId!, Number(qs.get("offset"))) as never;
    return {} as never;
  });
});
afterEach(() => {
  vi.useRealTimers();
  cleanup();
  client.clear();
  handlers.clear();
  forgetCellMap();
  document.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  scopeRef.current = { kind: "all" };
  accounts[1].platform = "onlyfans";
});

const loaded = () => (client.getQueryCache().findAll({ queryKey: ["chats"] })
  .find((q) => q.state.data)!.state.data as InfiniteData<StampedPage>).pages;
const heads = () => Object.fromEntries(loaded()[0].rows.map((r) => [r.__accountId, r.lastMessage?.id]));
const gap = (id: string) => handlers.get("chat_gap_filled")!.forEach((h) =>
  h({ __account_id: id, chat_gap_filled: { fan_id: Number(id) * 1000 } }));
const wait = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

async function openList(pages: number, params?: Parameters<typeof useChatList>[0]) {
  const { unmount } = renderHook(() => useInboxRealtime(), { wrapper });
  const hook = renderHook(() => useChatList(params), { wrapper });
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  for (let i = 1; i < pages; i++) await act(async () => { await hook.result.current.loadMore("loadmore"); });
  expect(loaded()).toHaveLength(pages);
  const tail = loaded().slice(1);
  asked.length = 0;
  vi.mocked(relay.get).mockClear();
  last = 99;
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  return { tail, unmount };
}

async function shows(want: Record<string, number>) {
  vi.useRealTimers();
  await waitFor(() => expect(heads()).toEqual(want));
}

it("one Creator's gap reads only that Creator's first page; the deeper pages stay", async () => {
  const { tail } = await openList(4);
  gap("20");
  gap("20");
  await wait(RELIST_MS);
  await shows({ 10: 1, 20: 99 });
  expect(asked).toEqual(["20@0"]);
  expect(loaded().slice(1)).toEqual(tail);
});

it("two Creators' gaps within the wait are one round", async () => {
  const { tail } = await openList(2);
  gap("20");
  await wait(RELIST_MS / 2);
  gap("10");
  await wait(RELIST_MS - 1);
  expect(asked).toEqual([]);
  await wait(1);
  await shows({ 10: 99, 20: 99 });
  expect(asked.sort()).toEqual(["10@0", "20@0"]);
  expect(loaded().slice(1)).toEqual(tail);
});

it("a single-Creator list gets its first page too", async () => {
  scopeRef.current = { kind: "model", accountId: "20" };
  const { tail } = await openList(3);
  gap("10");
  gap("20");
  await wait(RELIST_MS);
  await shows({ 20: 99 });
  expect(asked).toEqual(["20@0"]);
  expect(loaded().slice(1)).toEqual(tail);
});

it("with Cells a gap on every Creator still reads first pages only", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const { tail } = await openList(3);
  gap("10");
  gap("20");
  await wait(RELIST_MS);
  await shows({ 10: 99, 20: 99 });
  expect(asked.sort()).toEqual(["10@0", "20@0"]);
  expect(loaded().slice(1)).toEqual(tail);
});

it("a gap still waiting when the listener unmounts reads nothing", async () => {
  const { unmount } = await openList(2);
  gap("20");
  unmount();
  await wait(RELIST_MS);
  vi.useRealTimers();
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
  expect(asked).toEqual([]);
});

const unreadRow = (fan: number, id: number, count: number, createdAt: string) => ({
  withUser: { id: fan }, unreadMessagesCount: count, lastMessage: { id, text: "x", createdAt, fromUser: { id: fan } },
});

it("an Unread list on screen gets that Creator's first Unread page only; an older chat answered in the gap leaves it", async () => {
  const old = new Date(Date.now() - 30 * 60_000).toISOString();
  heads20 = [unreadRow(20001, 5, 1, old), unreadRow(20002, 6, 1, old)];
  const { tail } = await openList(4, { filter: "unread" });
  const fans = () => loaded()[0].rows.map((r) => r.withUser?.id).sort();
  expect(fans()).toEqual([10000, 20001, 20002]);
  heads20 = [unreadRow(20002, 6, 1, old)];
  gap("20");
  await wait(RELIST_MS);
  vi.useRealTimers();
  await waitFor(() => expect(fans()).toEqual([10000, 20002]));
  expect(asked).toEqual(["20@0"]);
  expect(vi.mocked(relay.get).mock.calls.map(([path]) => path).filter((path) => path.startsWith("/api/of/v2/chats?")))
    .toEqual([expect.stringContaining("filter=unread")]);
  expect(loaded().slice(1)).toEqual(tail);
});

it("a filtered list leaves out a gapped Creator whose platform has no such filter", async () => {
  accounts[1].platform = "privacy";
  client.setQueryData(rosterKey({ kind: "chatter" }), accounts.map(({ id, platform }) => ({ account_id: id, platform })));
  await openList(2, { filter: "priority" });
  gap("10");
  gap("20");
  await wait(RELIST_MS);
  await shows({ 10: 99 });
  expect(asked).toEqual(["10@0"]);
});

it("two messages in one second that the re-read page already holds are not counted again", async () => {
  await openList(1);
  const createdAt = new Date(Math.floor(Date.now() / 1000) * 1000).toISOString();
  const ids = ["900719925474099301", "900719925474099302"];
  for (const id of ids) act(() => handlers.get("api2_chat_message")!.forEach((h) => h({
    __account_id: "20", api2_chat_message: { id, text: "x", createdAt, fromUser: { id: 20000 } },
  })));
  const row = () => loaded()[0].rows.find((r) => r.__accountId === "20")!;
  expect(row()).toMatchObject({ unreadMessagesCount: 2, lastMessage: { id: ids[1] } });
  heads20 = [unreadRow(20000, ids[1] as never, 2, createdAt)];
  gap("20");
  await wait(RELIST_MS);
  vi.useRealTimers();
  await waitFor(() => expect(asked).toEqual(["20@0"]));
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
  expect(row()).toMatchObject({ unreadMessagesCount: 2, lastMessage: { id: ids[1] } });
});
