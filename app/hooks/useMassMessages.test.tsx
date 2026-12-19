import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import type { ReactNode } from "react";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
type Handler = (env: Record<string, unknown>) => void;
const handlers = new Map<string, Set<Handler>>();
vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: Handler) {
      if (!handlers.has(type)) handlers.set(type, new Set());
      handlers.get(type)!.add(fn);
      return () => handlers.get(type)?.delete(fn);
    },
    onStreamState(fn: StreamFn) {
      streamListeners.add(fn);
      return () => streamListeners.delete(fn);
    },
  },
}));
type StreamFn = (c: { connected: boolean; accounts: readonly string[] | null }) => void;
const streamListeners = new Set<StreamFn>();
const fire = (type: string, env: Record<string, unknown>) =>
  act(() => handlers.get(type)?.forEach((fn) => fn(env)));

import { useMassMessages, useMassQueueProgress, type MassQueueSending } from "@/hooks/useMassMessages";
import { resetMassQueueStoreForTest } from "@/hooks/massQueueStore";
import { relay } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;

afterEach(() => {
  cleanup();
  resetMassQueueStoreForTest();
  relayGet.mockReset();
  relayPost.mockReset();
});

function render(initial: string[]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) =>
    <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(({ ids }: { ids: string[] }) => useMassMessages(ids), {
    wrapper,
    initialProps: { ids: initial },
  });
}

function itemsFor(path: string) {
  const acct = new URLSearchParams(path.split("?")[1]).get("account_id");
  if (acct === "acct-1") return { items: [{ id: 11, date: "2026-10-01T10:00:00Z", text: "older" }] };
  if (acct === "acct-2") return { items: [{ id: 22, date: "2026-10-02T10:00:00Z", text: "newer" }] };
  return { items: [] };
}

describe("useMassMessages", () => {
  it("fills the rows once the per-Creator queries resolve after the Creators list loads", async () => {
    relayGet.mockImplementation(async (path: string) => itemsFor(path));
    const { result, rerender } = render([]);
    expect(result.current.rows).toEqual([]);

    rerender({ ids: ["acct-1", "acct-2"] });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    await waitFor(() => expect(result.current.rows.map((r) => r.id)).toEqual([22, 11]));
    expect(result.current.rows.map((r) => r.__accountId)).toEqual(["acct-2", "acct-1"]);
  });

  it("keeps the same rows reference across re-renders when no query's data changed", async () => {
    relayGet.mockImplementation(async (path: string) => itemsFor(path));
    const { result, rerender } = render(["acct-1"]);
    await waitFor(() => expect(result.current.rows).toHaveLength(1));
    const first = result.current.rows;
    rerender({ ids: ["acct-1"] });
    expect(result.current.rows).toBe(first);
  });
});

describe("useMassQueueProgress", () => {
  const wrap = () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Wrapper = ({ children }: { children: ReactNode }) =>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    return Wrapper;
  };
  const idsOf = (list: MassQueueSending[]) => list.map((q) => [q.queueId, q.accountId, q.total, q.done]);

  it("tracks a listed Creator's queue with its count, and its finish marks it done and refreshes that Creator", async () => {
    relayPost.mockResolvedValue({ account_id: "acct-1", days_back: 30, items: [], written: 1 });
    const { result } = renderHook(() => useMassQueueProgress(["acct-1"], { daysBack: 30 }), { wrapper: wrap() });

    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 7, total: -1, pending: 23 } });
    expect(idsOf(result.current.sending)).toEqual([[7, "acct-1", null, false]]);
    const startedAt = result.current.sending[0].startedAt;
    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 7, total: 23, pending: 5 } });
    expect(idsOf(result.current.sending)).toEqual([[7, "acct-1", 23, false]]);
    expect(result.current.sending[0].startedAt).toBe(startedAt);
    fire("chat_queue_update", { __account_id: "acct-9", chat_queue_update: { id: 8, total: 3, pending: 1 } });
    expect(result.current.sending).toHaveLength(1);

    fire("chat_queue_finish", { __account_id: "acct-1", chat_queue_finish: { id: 7, total: 23, pending: 0 } });
    expect(idsOf(result.current.sending)).toEqual([[7, "acct-1", 23, true]]);
    expect(result.current.sending[0].doneAt).toEqual(expect.any(Number));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/mass-messages/refresh?account_id=acct-1&days_back=30&limit=100", undefined));
    act(() => result.current.dispatch({ type: "dismissed", queueId: 7 }));
    expect(result.current.sending).toEqual([]);

    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 9, total: 4, pending: 4 } });
    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 9, isCanceled: true } });
    expect(result.current.sending).toEqual([]);
    expect(relayPost).toHaveBeenCalledTimes(1);

    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 10 } });
    fire("resync", {});
    expect(result.current.sending).toEqual([]);
    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 11 } });
    act(() => streamListeners.forEach((fn) => fn({ connected: false, accounts: null })));
    expect(idsOf(result.current.sending)).toEqual([[11, "acct-1", null, false]]);
  });

  it("a compose seed lists the queue before any frame; the first frame keeps one entry and its start", () => {
    const { result } = renderHook(() => useMassQueueProgress(["acct-1"]), { wrapper: wrap() });
    fire("mass_queue_seed", { __account_id: "acct-9", mass_queue_seed: { id: 6 } });
    fire("mass_queue_seed", { __account_id: "acct-1", mass_queue_seed: { id: "7" } });
    expect(result.current.sending).toEqual([]);
    fire("mass_queue_seed", { __account_id: "acct-1", mass_queue_seed: { id: 7 } });
    expect(idsOf(result.current.sending)).toEqual([[7, "acct-1", null, false]]);
    const startedAt = result.current.sending[0].startedAt;
    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 7, total: -1, pending: 9 } });
    expect(idsOf(result.current.sending)).toEqual([[7, "acct-1", null, false]]);
    expect(result.current.sending[0].startedAt).toBe(startedAt);
  });

  it("without the refresh option a finish does not refresh the Creator", async () => {
    const { result } = renderHook(() => useMassQueueProgress(["acct-1"]), { wrapper: wrap() });
    fire("chat_queue_update", { __account_id: "acct-1", chat_queue_update: { id: 7, total: 2 } });
    fire("chat_queue_finish", { __account_id: "acct-1", chat_queue_finish: { id: 7, total: 2 } });
    expect(idsOf(result.current.sending)).toEqual([[7, "acct-1", 2, true]]);
    await Promise.resolve();
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("a Cell's resync clears only its Creators' queues; stream reopen keeps them sticky", () => {
    const { result } = renderHook(() => useMassQueueProgress(["a1", "b1"]), { wrapper: wrap() });
    const both = () => {
      fire("chat_queue_update", { __account_id: "a1", chat_queue_update: { id: 1 } });
      fire("chat_queue_update", { __account_id: "b1", chat_queue_update: { id: 2 } });
    };
    both();
    fire("resync", { accounts: ["b1"], cell: "s02", data_gen: 3 });
    expect(idsOf(result.current.sending)).toEqual([[1, "a1", null, false]]);
    both();
    act(() => streamListeners.forEach((fn) => fn({ connected: false, accounts: ["a1"] })));
    expect(idsOf(result.current.sending)).toEqual([[1, "a1", null, false], [2, "b1", null, false]]);
    act(() => streamListeners.forEach((fn) => fn({ connected: true, accounts: ["b1"] })));
    expect(idsOf(result.current.sending)).toEqual([[1, "a1", null, false], [2, "b1", null, false]]);
  });

  it("a canceled finish frame drops the queue instead of marking it sent", () => {
    const { result } = renderHook(() => useMassQueueProgress(["a1"]), { wrapper: wrap() });
    fire("chat_queue_update", { __account_id: "a1", chat_queue_update: { id: 7, total: 2 } });
    fire("chat_queue_finish", { __account_id: "a1", chat_queue_finish: { id: 7, total: 2, isCanceled: true } });
    expect(result.current.sending).toEqual([]);
  });

  it("tabbing between Creators keeps queues sticky and shows queues that hit before tabbing to a model", () => {
    const { result, rerender, unmount } = renderHook(({ ids }: { ids: string[] }) => useMassQueueProgress(ids), {
      wrapper: wrap(), initialProps: { ids: ["a1"] },
    });
    fire("chat_queue_update", { __account_id: "a1", chat_queue_update: { id: 1, total: 3 } });
    fire("chat_queue_update", { __account_id: "b1", chat_queue_update: { id: 2, total: 4 } });
    expect(idsOf(result.current.sending)).toEqual([[1, "a1", 3, false]]);

    rerender({ ids: ["b1"] });
    expect(idsOf(result.current.sending)).toEqual([[2, "b1", 4, false]]);

    rerender({ ids: ["a1", "b1"] });
    expect(idsOf(result.current.sending)).toEqual([[1, "a1", 3, false], [2, "b1", 4, false]]);

    unmount();
    const again = renderHook(() => useMassQueueProgress(["a1", "b1"]), { wrapper: wrap() });
    expect(idsOf(again.result.current.sending)).toEqual([[1, "a1", 3, false], [2, "b1", 4, false]]);
  });
});
