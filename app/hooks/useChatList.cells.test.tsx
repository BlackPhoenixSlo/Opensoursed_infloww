import { QueryClient, QueryClientProvider, dehydrate, hydrate } from "@tanstack/react-query";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { spliceCellHeads, useChatList } from "./useChatList";
import { askCells, forgetCellMap, loadCellMap, refreshCellMap, setStreamGrey, useInboxCellStatus, setCellQuietMsForTests } from "@/lib/cellMap";
import { useRecentChatsLocal } from "./useRecentChatsLocal";
import { RelayError, relay } from "@/lib/relay";
import { markUnknown, resetUnknownAccounts, seenNow, unknownIds } from "@/lib/unknownAccounts";
import { snapshotOptions } from "@/lib/persistPolicy";

beforeEach(() => setCellQuietMsForTests(0));

const accounts = [{ id: "10", platform: "onlyfans" }, { id: "20", platform: "onlyfans" }];
const scopeRef = vi.hoisted(() => ({ current: { kind: "all" } as { kind: "all" } | { kind: "model"; accountId: string } }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: scopeRef.current }) }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ data: { accounts } }),
  usePlatformAccounts: () => accounts,
}));
vi.mock("@/lib/relay", async (original) => ({
  ...(await original<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn() },
  relayFocus: () => null,
}));

let client: QueryClient;
let meta: HTMLMetaElement;
const get = vi.mocked(relay.get);
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
});
afterEach(() => {
  cleanup();
  client.clear();
  forgetCellMap();
  meta.remove();
  resetCellFlagForTests();
  get.mockReset();
  resetUnknownAccounts();
  setStreamGrey(new Set());
  scopeRef.current = { kind: "all" };
});

it("explicit paging uses the direct intent and retries a failed Creator's own offset", async () => {
  const calls: [string, string | null, string | undefined][] = [];
  let offline = true;
  get.mockImplementation(async (path, ctx) => {
    const qs = new URLSearchParams(path.split("?")[1]);
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    if (path.startsWith("/admin/screens/inbox")) {
      const ids = qs.get("accounts")!.split(",");
      if (ids.length === 1) calls.push([ids[0], qs.get("cursor"), ctx?.intent]);
      return { answers: ids.map((id) => ({ accountId: id, read: "chats", body: { list: [], hasMore: true } })) } as never;
    }
    if (path.startsWith("/api/of/v2/chats")) {
      calls.push([ctx?.accountId ?? "", qs.get("offset"), ctx?.intent]);
      if (ctx?.accountId === "20" && offline) throw new Error("offline");
      return { list: [], hasMore: true } as never;
    }
    throw new Error(path);
  });
  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  offline = false;
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  expect(calls).toEqual([
    ["10", "25", "explicit"], ["20", "25", "explicit"], ["10", "50", "explicit"], ["20", "25", "explicit"],
  ]);

  offline = true;
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  offline = false;
  calls.length = 0;
  await act(async () => { await spliceCellHeads(client, { kind: "chatter" }, new Set(["20"]), new Set(["10", "20"])); });
  expect(calls).toEqual([["20", "0", undefined], ["20", "50", "explicit"]]);
});

it("refreshes every named Creator head and retries the missing tail on All-inbox resync", async () => {
  let offline = true;
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    const qs = new URLSearchParams(path.split("?")[1]);
    const body = { list: [], hasMore: true };
    if (path.startsWith("/admin/screens/inbox")) return {
      answers: qs.get("accounts")!.split(",").map((id) => ({ accountId: id, read: "chats", body })),
    } as never;
    if (offline && ctx?.accountId === "20" && qs.get("offset") === "25") throw new Error("offline");
    return body as never;
  });
  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  await act(async () => { await hook.result.current.loadMore("loadmore"); });

  offline = false;
  get.mockClear();
  const named = new Set(["10", "20"]);
  await act(async () => { await spliceCellHeads(client, { kind: "chatter" }, named, named); });
  const requests = get.mock.calls.map(([path, ctx]) => {
    const qs = new URLSearchParams(path.split("?")[1]);
    return [qs.get("accounts") ?? ctx?.accountId, Number(qs.get("cursor") ?? qs.get("offset"))];
  });
  expect(requests).toContainEqual(["20", 25]);
  expect(requests).toContainEqual(["10,20", 0]);
});

it("propagates a paging 429 to React Query", async () => {
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a", "b"],
      accounts: accounts.map(({ id, platform }, i) => ({ account_id: id, platform, cell: i ? "b" : "a" })),
    } as never;
    if (path.startsWith("/admin/screens/inbox")) return {
      answers: [{ accountId: ctx?.cellId === "a" ? "10" : "20", read: "chats", body: { list: [], hasMore: true } }],
    } as never;
    throw new RelayError(429, null);
  });
  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  expect(client.getQueryCache().findAll({ queryKey: ["chats"] }).map((q) => q.state.error))
    .toContainEqual(expect.objectContaining({ status: 429 }));
});

it("rebuilds offsets from the preceding refetched page after a partial answer", async () => {
  const asked: [string, number][] = [];
  let refetch = false;
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    const qs = new URLSearchParams(path.split("?")[1]);
    const bundled = path.startsWith("/admin/screens/inbox");
    const offset = Number(qs.get(bundled ? "cursor" : "offset"));
    const ids = bundled ? qs.get("accounts")!.split(",") : [ctx!.accountId!];
    if (refetch) asked.push(...ids.map((id): [string, number] => [id, offset]));
    const body = { list: [], hasMore: true };
    if (bundled) return {
      partial: refetch && offset === 25 ? ["20"] : [],
      answers: ids.filter((id) => !(refetch && id === "20" && offset === 25))
        .map((id) => ({ accountId: id, read: "chats", body })),
    } as never;
    return body as never;
  });
  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  refetch = true;
  await act(async () => { await hook.result.current.refresh(); });
  expect(asked).toEqual([["10", 0], ["20", 0], ["10", 25], ["20", 25], ["10", 50], ["20", 25]]);
});

it("paints healthy cold seed rows and clears their fallback warning after inbox recovery", async () => {
  vi.useFakeTimers();
  try {
    const row = { __accountId: "10", withUser: { id: 11 } };
    get.mockImplementation(async (path, ctx, signal) => {
      if (path === "/auth/cells") return {
        actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a", "b"],
        accounts: accounts.map(({ id, platform }, i) => ({ account_id: id, platform, cell: i ? "b" : "a" })),
      } as never;
      if (ctx?.cellId === "a") return { list: [row] } as never;
      return new Promise<never>((_, reject) => signal?.addEventListener("abort", () => reject(signal.reason)));
    });
    const hook = renderHook(() => {
      const { grey, loading } = useInboxCellStatus(undefined);
      return { seed: useRecentChatsLocal(), grey, loading };
    },
      { wrapper });
    for (let i = 0; i < 4; i++) await act(() => vi.advanceTimersByTimeAsync(0));
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(hook.result.current.seed.rows).toEqual([row]);
    expect([[...hook.result.current.grey], [...hook.result.current.loading]]).toEqual([[], ["20"]]);
    await act(() => vi.advanceTimersByTimeAsync(2_500));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect([[...hook.result.current.grey], [...hook.result.current.loading]]).toEqual([["20"], []]);
    await act(async () => {
      await askCells(await loadCellMap(), ["20"], undefined, async () => ({ value: null, partial: [] }));
    });
    expect([...hook.result.current.grey]).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
}, 8_000);

const cellsMap = {
  actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
  accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
};
const bundleAsks = () => get.mock.calls.filter(([path]) => path.startsWith("/admin/screens/inbox"))
  .map(([path]) => new URLSearchParams(path.split("?")[1]).get("accounts"));

it.each([
  ["unknown to the Relay", true, { read: "chats", status: 404, detail: { error: "unknown_account", message: "Unknown account_id '20'" } }],
  ["unsupported by the bundle", false, { read: "*", status: 404, detail: "Bundle does not include this Creator" }],
])("All Models cell bundle: a Creator %s is left out of the next bundle", async (_name, unknown, rejection) => {
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return cellsMap as never;
    if (path.startsWith("/admin/screens/inbox")) return {
      answers: new URLSearchParams(path.split("?")[1]).get("accounts")!.split(",").map((id) => id === "20"
        ? { accountId: id, ...rejection }
        : { accountId: id, read: "chats", body: { list: [], hasMore: false } }),
    } as never;
    if (ctx?.accountId === "20") return { list: [], hasMore: false } as never;
    throw new Error(path);
  });
  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.isFetching).toBe(false));
  expect(unknownIds().has("20")).toBe(unknown);
  expect(get.mock.calls.filter(([, ctx]) => ctx?.accountId === "20")).toHaveLength(unknown ? 0 : 1);
  await act(async () => { await client.refetchQueries({ queryKey: ["chats"] }); });
  expect(bundleAsks()).toEqual(["10,20", "10"]);
  await waitFor(() => expect(hook.result.current.hasMore).toBe(false));
  expect(get.mock.calls.filter(([, ctx]) => ctx?.accountId === "20")).toHaveLength(unknown ? 0 : 2);
  if (!unknown) {
    await act(async () => {
      resetUnknownAccounts();
      await client.refetchQueries({ queryKey: ["chats"] });
    });
    expect(bundleAsks()).toEqual(["10,20", "10", "10,20"]);
  }
});

it("All-inbox resync leaves a marked Creator out of the head read and the tail repair", async () => {
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return cellsMap as never;
    const qs = new URLSearchParams(path.split("?")[1]);
    const body = { list: [], hasMore: true };
    if (path.startsWith("/admin/screens/inbox")) return {
      answers: qs.get("accounts")!.split(",").map((id) => ({ accountId: id, read: "chats", body })),
    } as never;
    if (ctx?.accountId === "20" && qs.get("offset") === "25") throw new Error("offline");
    return body as never;
  });
  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  await act(async () => { await hook.result.current.loadMore("loadmore"); });
  markUnknown("20", seenNow());
  get.mockClear();
  const named = new Set(["10", "20"]);
  await act(async () => { await spliceCellHeads(client, { kind: "chatter" }, named, named); });
  const asked = get.mock.calls.map(([path, ctx]) => new URLSearchParams(path.split("?")[1]).get("accounts") ?? ctx?.accountId);
  expect(asked.some((ids) => ids?.split(",").includes("20"))).toBe(false);
});

it("keeps bundle rows when a direct Creator read outlasts the cell deadline", async () => {
  vi.useFakeTimers();
  try {
    get.mockImplementation(async (path) => {
      if (path === "/auth/cells") return cellsMap as never;
      if (path.startsWith("/admin/screens/inbox")) return {
        answers: [
          { accountId: "10", read: "chats", body: { list: [{ withUser: { id: 11 } }], hasMore: false } },
          { accountId: "20", read: "*", status: 404, detail: "Not on this screen" },
        ],
      } as never;
      if (path.startsWith("/api/of/v2/chats")) return new Promise<never>(() => {});
      if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
      throw new Error(path);
    });
    const hook = renderHook(() => useChatList(), { wrapper });
    for (let i = 0; i < 4; i++) await act(() => vi.advanceTimersByTimeAsync(0));
    await act(() => vi.advanceTimersByTimeAsync(4_000));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect([[...hook.result.current.grey], [...hook.result.current.loading]]).toEqual([[], ["20"]]);
    expect(client.getQueryCache().findAll({ queryKey: ["chats"] }).map((q) => q.state.data))
      .toContainEqual(expect.objectContaining({
        pages: [expect.objectContaining({
          rows: [expect.objectContaining({ __accountId: "10" })],
          missing: ["20"],
        })],
      }));
  } finally {
    vi.useRealTimers();
  }
}, 6_000);

it("one Creator's view never greys on other Creators' trouble", async () => {
  scopeRef.current = { kind: "model", accountId: "10" };
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return cellsMap as never;
    if (path.startsWith("/admin/screens/inbox")) return {
      answers: [{ accountId: "10", read: "chats", body: { list: [{ withUser: { id: 11 } }], hasMore: false } }],
    } as never;
    if (path.startsWith("/api/of/v2/chats")) return { list: [{ withUser: { id: 11 } }], hasMore: false } as never;
    if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
    throw new Error(path);
  });
  const hook = renderHook(() => ({ list: useChatList(), all: useInboxCellStatus(undefined).grey }), { wrapper });
  await waitFor(() => expect(hook.result.current.list.data.length).toBe(1));
  act(() => setStreamGrey(new Set(["20", "30"])));
  expect([...hook.result.current.all].sort()).toEqual(["20", "30"]);
  expect([...hook.result.current.list.grey]).toEqual([]);
  act(() => setStreamGrey(new Set(["10", "30"])));
  expect([...hook.result.current.list.grey]).toEqual([]);
  expect([...hook.result.current.all]).toEqual(["30"]);
});

it("a single Creator view with nothing to read never shows other Creators' waits", async () => {
  scopeRef.current = { kind: "model", accountId: "10" };
  markUnknown("10", seenNow());
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return cellsMap as never;
    throw new Error(path);
  });
  const hook = renderHook(() => ({ list: useChatList(), all: useInboxCellStatus(undefined).grey }), { wrapper });
  await waitFor(() => expect(hook.result.current.list.readFrom).toEqual([]));
  act(() => setStreamGrey(new Set(["20", "30"])));
  expect([...hook.result.current.all].sort()).toEqual(["20", "30"]);
  expect([...hook.result.current.list.grey]).toEqual([]);
  expect([...hook.result.current.list.loading]).toEqual([]);
});

it.each<[string, { kind: "all" } | { kind: "model"; accountId: string }]>([
  ["All Models", { kind: "all" }],
  ["single Creator", { kind: "model", accountId: "10" }],
])("%s: keeps cached rows visible while refetching after a placement_gen change", async (_label, scope) => {
  scopeRef.current = scope;
  let currentMap = {
    actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["a"],
    accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
  };
  let holdSecond: (() => void) | null = null;
  let reads = 0;
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return currentMap as never;
    reads += 1;
    const bodyFor = (id: string, fan: number) => ({ list: [{ withUser: { id: fan, name: `Fan ${fan}` } }], hasMore: false });
    if (reads > 1) {
      await new Promise<void>((resolve) => { holdSecond = resolve; });
    }
    if (path.startsWith("/admin/screens/inbox")) {
      const ids = new URLSearchParams(path.split("?")[1]).get("accounts")!.split(",");
      return {
        answers: ids.map((id) => ({ accountId: id, read: "chats", body: bodyFor(id, reads > 1 ? Number(id) + 100 : Number(id)) })),
      } as never;
    }
    if (path.startsWith("/api/of/v2/chats")) {
      const id = ctx?.accountId ?? "10";
      return bodyFor(id, reads > 1 ? Number(id) + 100 : Number(id)) as never;
    }
    if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
    throw new Error(path);
  });

  const hook = renderHook(() => useChatList(), { wrapper });
  const initialCount = scope.kind === "all" ? 2 : 1;
  await waitFor(() => expect(hook.result.current.data).toHaveLength(initialCount));
  const beforeIds = hook.result.current.data.map((r) => r.withUser.id);

  currentMap = { ...currentMap, placement_gen: 2 };
  await act(async () => { await refreshCellMap(true); });
  await waitFor(() => expect(holdSecond).not.toBeNull());

  expect(hook.result.current.isPlaceholderData).toBe(true);
  expect(hook.result.current.isLoading).toBe(false);
  expect(hook.result.current.data.map((r) => r.withUser.id)).toEqual(beforeIds);

  await act(async () => { holdSecond!(); });
  await waitFor(() => expect(hook.result.current.isPlaceholderData).toBe(false));
  expect(hook.result.current.data.map((r) => r.withUser.id)).toEqual(beforeIds.map((n) => Number(n) + 100));
});

it("grant_gen bump keeps still-placed Creators while immediately dropping revoked ones, and never keeps across actors", async () => {
  let currentMap = {
    actor: "chatter:c1", grant_gen: 1, placement_gen: 1, cells: ["a"],
    accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
  };
  let release: (() => void) | null = null;
  let hold = false;
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return currentMap as never;
    if (hold) await new Promise<void>((r) => { release = r; });
    if (path.startsWith("/admin/screens/inbox")) {
      const ids = new URLSearchParams(path.split("?")[1]).get("accounts")!.split(",");
      return {
        answers: ids.map((id) => ({ accountId: id, read: "chats", body: { list: [{ withUser: { id: Number(id) } }], hasMore: false } })),
      } as never;
    }
    if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
    throw new Error(path);
  });

  const hook = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(hook.result.current.data.map((r) => r.__accountId).sort()).toEqual(["10", "20"]));

  hold = true;
  currentMap = { ...currentMap, grant_gen: 2, accounts: [{ account_id: "10", platform: "onlyfans", cell: "a" }] };
  await act(async () => { await refreshCellMap(true); });
  await waitFor(() => expect(release).not.toBeNull());
  expect(hook.result.current.data.map((r) => r.__accountId)).toEqual(["10"]);
  await act(async () => { release!(); release = null; });
  await waitFor(() => expect(hook.result.current.isPlaceholderData).toBe(false));

  currentMap = { ...currentMap, actor: "chatter:c2", grant_gen: 3 };
  await act(async () => { await refreshCellMap(true); });
  await waitFor(() => expect(release).not.toBeNull());
  expect(hook.result.current.data).toEqual([]);
  await act(async () => { release!(); });
});

it("truncated restored page 0 is not reused as cachedRows when a Cell answers refreshing:true", async () => {
  const baseMs = Date.parse("2026-08-25T12:00:00Z");
  const rowsFor = (aid: string) => Array.from({ length: 25 }, (_, i) => ({
    withUser: { id: Number(aid) * 100 + i + 1 },
    lastMessage: { id: i + 1, text: `m${i}`, createdAt: new Date(baseMs - (i * 2 + (aid === "10" ? 0 : 1)) * 60_000).toISOString() },
  }));
  let refreshing = false;
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    if (path.startsWith("/admin/screens/inbox")) {
      const ids = new URLSearchParams(path.split("?")[1]).get("accounts")!.split(",");
      return {
        answers: ids.map((id) => ({
          accountId: id, read: "chats", refreshing,
          body: { list: rowsFor(id), hasMore: true },
        })),
      } as never;
    }
    if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
    throw new Error(path);
  });

  const before = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(before.result.current.data).toHaveLength(50));
  const snap = JSON.parse(JSON.stringify(dehydrate(client, snapshotOptions(() => Date.now()))));
  before.unmount();

  client.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  hydrate(client, snap);
  refreshing = true;

  const after = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(after.result.current.data).toHaveLength(50));
  expect(after.result.current.hasMore).toBe(true);
});

it("Cell mode: one Creator failing after reload clears truncated so loadMore pages the healthy Creator", async () => {
  const baseMs = Date.parse("2026-08-25T12:00:00Z");
  const rowsFor = (aid: string, offset: number) => Array.from({ length: 25 }, (_, i) => ({
    withUser: { id: Number(aid) * 1000 + offset + i + 1 },
    lastMessage: { id: offset + i + 1, text: `m${offset + i}`, createdAt: new Date(baseMs - ((offset + i) * 2 + (aid === "10" ? 0 : 1)) * 60_000).toISOString() },
  }));
  let fail20 = false;
  const seenOffsets: number[] = [];
  get.mockImplementation(async (path, ctx) => {
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    if (path.startsWith("/admin/screens/inbox")) {
      const sp = new URLSearchParams(path.split("?")[1]);
      const ids = sp.get("accounts")!.split(",");
      const cursor = Number(sp.get("cursor") ?? 0);
      if (fail20) seenOffsets.push(cursor);
      return {
        answers: ids.map((id) => fail20 && id === "20"
          ? { accountId: id, read: "chats", status: 503, detail: "upstream 503" }
          : { accountId: id, read: "chats", body: { list: rowsFor(id, cursor), hasMore: cursor < 50 } }),
      } as never;
    }
    if (path.startsWith("/api/of/v2/chats")) {
      const sp = new URLSearchParams(path.split("?")[1]);
      const offset = Number(sp.get("offset") ?? 0);
      const id = ctx?.accountId ?? "";
      if (fail20) seenOffsets.push(offset);
      if (fail20 && id === "20") throw new RelayError(503, {});
      return { list: rowsFor(id, offset), hasMore: offset < 50 } as never;
    }
    if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
    throw new Error(path);
  });

  const before = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(before.result.current.data).toHaveLength(50));
  const snap = JSON.parse(JSON.stringify(dehydrate(client, snapshotOptions(() => Date.now()))));
  before.unmount();

  client.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  hydrate(client, snap);
  fail20 = true;

  const after = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(after.result.current.grey.has("20")).toBe(true));
  await waitFor(() => expect(after.result.current.isFetching).toBe(false));
  seenOffsets.length = 0;

  await act(async () => { await after.result.current.loadMore("scroll"); });
  await waitFor(() => expect(after.result.current.isFetching).toBe(false));
  expect(seenOffsets).toEqual([25, 0]);

  seenOffsets.length = 0;
  await act(async () => { await after.result.current.loadMore("scroll"); });
  await waitFor(() => expect(after.result.current.isFetching).toBe(false));
  expect(seenOffsets).toEqual([50, 0]);
  expect(after.result.current.data.filter((r) => r.__accountId === "10")).toHaveLength(75);
});

it("Cell mode: every Creator failing after reload holds automatic reads; an explicit one re-reads page 0", async () => {
  const baseMs = Date.parse("2026-08-25T12:00:00Z");
  const rowsFor = (aid: string) => Array.from({ length: 25 }, (_, i) => ({
    withUser: { id: Number(aid) * 1000 + i + 1 },
    lastMessage: { id: i + 1, text: `m${i}`, createdAt: new Date(baseMs - (i * 2 + (aid === "10" ? 0 : 1)) * 60_000).toISOString() },
  }));
  let down = false;
  const reads: number[] = [];
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return {
      actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
      accounts: accounts.map(({ id, platform }) => ({ account_id: id, platform, cell: "a" })),
    } as never;
    const sp = new URLSearchParams(path.split("?")[1]);
    if (path.startsWith("/admin/screens/inbox")) {
      reads.push(Number(sp.get("cursor") ?? 0));
      return {
        answers: sp.get("accounts")!.split(",").map((id) => down
          ? { accountId: id, read: "chats", status: 503, detail: "upstream 503" }
          : { accountId: id, read: "chats", body: { list: rowsFor(id), hasMore: true } }),
      } as never;
    }
    if (path.startsWith("/admin/fans/") || path.startsWith("/api/of/v2/users/list")) return {} as never;
    throw new Error(path);
  });

  const before = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(before.result.current.data).toHaveLength(50));
  const snap = JSON.parse(JSON.stringify(dehydrate(client, snapshotOptions(() => Date.now()))));
  before.unmount();
  client.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  hydrate(client, snap);
  down = true;

  const after = renderHook(() => useChatList(), { wrapper });
  await waitFor(() => expect(after.result.current.grey.size).toBe(2));
  await waitFor(() => expect(after.result.current.isFetching).toBe(false));
  expect(after.result.current.autoReadBlocked).toBe(true);
  expect(after.result.current.hasMore).toBe(true);
  reads.length = 0;
  await act(async () => { await after.result.current.loadMore("fill"); });
  expect(reads).toEqual([]);

  await act(async () => { await after.result.current.loadMore("loadmore"); });
  await waitFor(() => expect(after.result.current.isFetching).toBe(false));
  expect(reads).toEqual([0]);
});
