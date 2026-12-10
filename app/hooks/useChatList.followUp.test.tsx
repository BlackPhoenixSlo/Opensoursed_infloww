import { type InfiniteData, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { StampedPage } from "@/lib/chatsCache";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { askCells, forgetCellMap, loadCellMap, onFollowUp, useDownCells } from "@/lib/cellMap";
import { relay, RelayError } from "@/lib/relay";
import { followUpCellPage, spliceCellHeads, useChatList } from "./useChatList";

const accounts = [{ id: "10", platform: "onlyfans" as const }];
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ data: { accounts } }),
  usePlatformAccounts: () => accounts,
}));
vi.mock("@/lib/relay", async (original) => ({
  ...(await original<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn() },
  relayFocus: () => null,
}));

const map = {
  actor: "test", grant_gen: 1, placement_gen: 1, cells: ["a"],
  accounts: [{ account_id: "10", platform: "onlyfans", cell: "a" }],
};
const get = vi.mocked(relay.get);
let meta: HTMLMetaElement;

const warnings = ({ grey, loading }: ReturnType<typeof useChatList>) => [[...grey], [...loading]];

beforeEach(() => {
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
});

afterEach(() => {
  cleanup();
  accounts.splice(1);
  forgetCellMap();
  meta.remove();
  resetCellFlagForTests();
  vi.useRealTimers();
  get.mockReset();
});

it.each(["fresh", "omitted", "realtime", "duplicate"] as const)("repairs a held tail (%s)", async (scenario) => {
  const omit = scenario === "omitted";
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const cursors: string[] = [];
  let fresh = false;
  let omitted = false;
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return map as never;
    if (!path.startsWith("/admin/screens/inbox")) return {} as never;
    const cursor = new URLSearchParams(path.split("?")[1]).get("cursor")!;
    cursors.push(cursor);
    const head = cursor === "0";
    if (!head && fresh && scenario === "realtime") {
      const key = client.getQueryCache().findAll({ queryKey: ["chats", "all"] }).find((q) => q.state.data)!.queryKey;
      client.setQueryData<InfiniteData<StampedPage>>(key, (data) => ({
        ...data!, pages: data!.pages.map((page, i) => i === 1 ? {
          ...page, rows: page.rows.map((row) => ({ ...row, unreadMessagesCount: 2 })),
        } : page),
      }));
    }
    if (!head && omitted) return { answers: [] } as never;
    const row = {
      withUser: { id: head ? 101 : fresh ? 103 : 102 },
      lastMessage: { createdAt: head ? "2026-11-26T11:00:00Z" : "2026-11-26T09:00:00Z" },
    };
    const list = !head && !fresh && scenario === "duplicate"
      ? [row, { ...row, withUser: { id: 101 } }]
      : [row];
    return { answers: [{
      accountId: "10", read: "chats", refreshing: !head && !fresh,
      body: { list, hasMore: head },
    }] } as never;
  });
  const { result } = renderHook(() => useChatList(), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  await waitFor(() => expect(result.current.hasMore).toBe(true));
  await act(async () => { await result.current.loadMore("auto"); });
  await waitFor(() => expect(result.current.pages).toHaveLength(2));
  expect(result.current.data.map((row) => row.withUser.id)).toEqual([101, 102]);
  expect(result.current.data[0].lastMessage?.createdAt).toBe("2026-11-26T11:00:00Z");
  expect(result.current.pages![1].find((row) => row.withUser.id === 101)?.lastMessage?.createdAt)
    .toBe(scenario === "duplicate" ? "2026-11-26T11:00:00Z" : undefined);
  expect(result.current.hasMore).toBe(true);
  expect(warnings(result.current)).toEqual([[], ["10"]]);

  if (omit) {
    omitted = true;
    await act(async () => { await followUpCellPage(client, { kind: "chatter" }, new Set(["10"]), 25); });
    expect(result.current.data.map((row) => row.withUser.id)).toEqual([101, 102]);
    expect(warnings(result.current)).toEqual([["10"], []]);
    omitted = false;
  }

  fresh = true;
  await act(async () => { await followUpCellPage(client, { kind: "chatter" }, new Set(["10"]), 25); });
  await waitFor(() => expect(result.current.data.map((row) => row.withUser.id)).toEqual([101, 103]));
  expect(result.current.hasMore).toBe(false);
  expect(warnings(result.current)).toEqual([[], []]);
  expect(cursors).toEqual(omit ? ["0", "25", "25", "25"] : ["0", "25", "25"]);
  client.clear();
});

it("backs off even when a follow-up listener has no active inbox to repair", async () => {
  vi.useFakeTimers();
  get.mockResolvedValue(map);
  const listener = vi.fn(async () => {});
  const off = onFollowUp(listener);
  try {
    await askCells(await loadCellMap(), ["10"], undefined, async () => ({ value: null, partial: ["10"], retryable: ["10"] }));
    await vi.advanceTimersByTimeAsync(3_000);
    expect(listener).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(7_000);
    expect(listener).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(listener).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(listener).toHaveBeenCalledTimes(3);
  } finally {
    off();
  }
});

it("resumes the follow-up budget after an ask is aborted while late", async () => {
  vi.useFakeTimers();
  get.mockResolvedValue(map);
  const placement = await loadCellMap();
  const controller = new AbortController();
  const listener = vi.fn(async () => {});
  const off = onFollowUp(listener);
  try {
    await askCells(placement, ["10"], undefined, async () => ({ value: null, partial: ["10"], retryable: ["10"] }));
    const late = askCells(placement, ["10"], controller.signal, async ({ signal }) => {
      await new Promise<void>((_, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      });
      return { value: null, partial: [] };
    }, { greyAfterMs: 1_000 });
    await vi.advanceTimersByTimeAsync(1_000);
    await expect(late).resolves.toEqual([]);
    controller.abort();
    await vi.advanceTimersByTimeAsync(6_999);
    expect(listener).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(listener).toHaveBeenCalledOnce();
  } finally {
    off();
  }
});

it.each([false, true])("repairs a held head without replacing cached rows (same fan: %s)", async (sameFan) => {
  accounts.push({ id: "20", platform: "onlyfans" });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const cursors: string[] = [];
  let fresh = true;
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return {
      ...map, accounts: [...map.accounts, { account_id: "20", platform: "onlyfans", cell: "a" }],
    } as never;
    if (!path.startsWith("/admin/screens/inbox")) return {} as never;
    const qs = new URLSearchParams(path.split("?")[1]);
    const cursor = qs.get("cursor")!;
    cursors.push(cursor);
    return { answers: qs.get("accounts")!.split(",").map((id) => ({
      accountId: id, read: "chats", refreshing: !fresh,
      body: { list: [{
        withUser: { id: Number(id) + Number(cursor) + (!fresh && !sameFan ? 100 : 0) },
        lastMessage: { createdAt: fresh ? "2026-11-26T11:00:00Z" : "2026-11-26T09:00:00Z" },
      }], hasMore: true },
    })) } as never;
  });
  const { result } = renderHook(() => useChatList(), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  await waitFor(() => expect(result.current.data).toHaveLength(2));
  const ids = new Set(["10"]);
  fresh = false;
  await act(async () => { await spliceCellHeads(client, { kind: "chatter" }, ids, new Set(["10", "20"])); });
  expect(warnings(result.current)).toEqual([[], ["10"]]);
  const cached = client.getQueryCache().findAll({ queryKey: ["chats", "all"] })
    .find((q) => q.state.data)?.state.data as InfiniteData<StampedPage>;
  expect(cached.pages[0].rows.map((row) => row.withUser.id)).toEqual([10, 20]);
  expect(cached.pages[0].rows[0].lastMessage?.createdAt).toBe("2026-11-26T11:00:00Z");
  fresh = true;
  await act(async () => { await followUpCellPage(client, { kind: "chatter" }, ids, 0); });
  expect(cursors).toEqual(["0", "0", "0"]);
  expect(result.current.data.map((row) => row.withUser.id)).toEqual([10, 20]);
  expect(warnings(result.current)).toEqual([[], []]);
  client.clear();
});

it("keeps the held All page loading after a successful Unread request", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let fresh = false;
  get.mockImplementation(async (path) => {
    if (path === "/auth/cells") return map as never;
    const body = { list: [{ withUser: { id: 101 } }], hasMore: false };
    if (path.includes("/admin/screens/inbox")) return {
      answers: [{ accountId: "10", read: "chats", refreshing: !fresh, body }],
    } as never;
    return body as never;
  });
  const { result, rerender } = renderHook(({ unread }) => useChatList({ filter: unread ? "unread" : null }), {
    initialProps: { unread: false },
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  await waitFor(() => expect(warnings(result.current)).toEqual([[], ["10"]]));
  rerender({ unread: true });
  await waitFor(() => expect(result.current.fetchedLive).toBe(true));
  expect(get.mock.calls.some(([path]) => path.includes("filter=unread"))).toBe(true);
  expect(warnings(result.current)).toEqual([[], []]);
  rerender({ unread: false });
  expect(warnings(result.current)).toEqual([[], ["10"]]);
  fresh = true;
  await act(async () => { await followUpCellPage(client, { kind: "chatter" }, new Set(["10"]), 0); });
  expect(warnings(result.current)).toEqual([[], []]);
  client.clear();
});

it.each([
  ["slow", "recovered"],
  ["slow", "timeout"],
  ["slow", "merge skipped"],
  ["deadline", "merge skipped"],
  ["deadline", "refused"],
] as const)("retries a %s tail on reconnect (%s)", async (initial, scenario) => {
  accounts.push({ id: "20", platform: "onlyfans" });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tailReads = vi.fn();
  const bundleTailReads = vi.fn();
  let resume!: () => void;
  const paused = new Promise<void>((resolve) => { resume = resolve; });
  get.mockImplementation(async (path, _, signal) => {
    if (path === "/auth/cells") return {
      ...map, cells: ["a", "b"], accounts: [...map.accounts, { account_id: "20", platform: "onlyfans", cell: "b" }],
    } as never;
    const qs = new URLSearchParams(path.split("?")[1]);
    if (path.startsWith("/admin/screens/inbox")) {
      if (qs.get("cursor") !== "0") {
        if (qs.get("accounts") === "10") {
          bundleTailReads(qs.get("cursor"));
          if (initial === "slow") throw new DOMException("Slow tail", "TimeoutError");
          return { answers: [{
            accountId: "10", read: "chats", status: 504, detail: { upstream_status: "bundle_deadline" },
          }] } as never;
        }
        return { answers: [{ accountId: "20", read: "chats", body: { list: [], hasMore: false } }] } as never;
      }
      return { answers: qs.get("accounts")!.split(",").map((id) => ({
        accountId: id, read: "chats", body: { list: [{ withUser: { id: Number(id) } }], hasMore: true },
      })) } as never;
    }
    if (!path.startsWith("/api/of/v2/chats?")) return {} as never;
    tailReads(qs.get("offset"));
    if (scenario === "refused") throw new RelayError(429, null);
    if (scenario === "timeout") {
      await new Promise<void>((resolve) => signal!.addEventListener("abort", () => resolve(), { once: true }));
      signal!.throwIfAborted();
    }
    if (scenario === "merge skipped") await paused;
    return { list: [{ withUser: { id: 35 } }], hasMore: false } as never;
  });
  const { result } = renderHook(() => ({ inbox: useChatList(), down: useDownCells() }), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
  await waitFor(() => expect(result.current.inbox.hasMore).toBe(true));
  if (initial === "deadline") vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  await act(async () => { await result.current.inbox.loadMore("auto"); });
  if (initial === "deadline") {
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(result.current.inbox.pages).toHaveLength(2);
  } else {
    await waitFor(() => expect(result.current.inbox.pages).toHaveLength(2));
  }
  const pending = initial === "deadline" ? [[], ["10"]] : [["10"], []];
  expect(warnings(result.current.inbox)).toEqual(pending);
  const off = initial === "deadline"
    ? onFollowUp((ids, offset, query) => followUpCellPage(client, { kind: "chatter" }, ids, offset, query))
    : () => {};
  try {
    await act(async () => {
      const retry = spliceCellHeads(client, { kind: "chatter" }, new Set(["10"]), new Set(["10", "20"]));
      if (scenario === "merge skipped") {
        if (initial === "deadline") await vi.advanceTimersByTimeAsync(1);
        else await waitFor(() => expect(tailReads).toHaveBeenCalled());
        expect(tailReads).toHaveBeenCalled();
        const query = client.getQueryCache().findAll({ queryKey: ["chats", "all"] }).find((q) => q.getObserversCount())!;
        client.setQueryData<InfiniteData<StampedPage>>(query.queryKey, (data) => ({
          ...data!, pages: data!.pages.map((page, i) => i === 1 ? { ...page, askedSeq: (page.askedSeq ?? 0) + 1, scanned: (page.scanned ?? 0) + 1 } : page),
        }));
        resume();
      }
      await retry;
    });
    if (initial === "deadline") await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(tailReads.mock.calls).toEqual([["25"]]);
    const checkRows = () => expect(result.current.inbox.data.map((row) => row.withUser.id))
      .toEqual(scenario === "recovered" ? [10, 20, 35] : [10, 20]);
    if (initial === "deadline") checkRows();
    else await waitFor(checkRows);
    expect(warnings(result.current.inbox)).toEqual(scenario === "recovered" ? [[], []] : pending);
    if (initial === "deadline") {
      await act(async () => { await vi.advanceTimersByTimeAsync(7_001); });
      expect(warnings(result.current.inbox)).toEqual([[], ["10"]]);
      await act(async () => { await vi.advanceTimersByTimeAsync(20_001); });
      expect(warnings(result.current.inbox)).toEqual([["10"], []]);
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      expect(bundleTailReads.mock.calls).toEqual([["25"], ["25"], ["25"]]);
    }
    const readAlone = initial === "slow" && scenario !== "timeout";
    expect(result.current.down.map((cell) => cell.cell)).toEqual(scenario === "timeout" || readAlone ? ["a"] : []);
    if (readAlone) {
      vi.stubGlobal("fetch", vi.fn(async () => Response.json({ cell: "a", ready: true })));
      await waitFor(() => expect(result.current.down).toEqual([]), { timeout: 4_000 });
    }
  } finally {
    off();
    vi.unstubAllGlobals();
  }
  client.clear();
}, 10_000);
