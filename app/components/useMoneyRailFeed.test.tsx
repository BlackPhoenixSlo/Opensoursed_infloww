import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";

const readMoneyList = vi.fn();
vi.mock("@/lib/moneyLists", () => ({ readMoneyList: (...a: unknown[]) => readMoneyList(...a) }));
vi.mock("@/hooks/useOfReadGate", () => ({ useOfReadGate: () => () => "on" }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
const relayGet = vi.hoisted(() => vi.fn(async (..._a: unknown[]) => ({})));
vi.mock("@/lib/relay", () => ({ relay: { get: relayGet } }));

import { wipeIdentityStorage } from "@/contexts/UserContext";
import { setRelayOffset } from "@/lib/ageClock";
import { eventBus } from "@/lib/events";
import { SEEN_KEY } from "@/lib/moneyRailStorage";
import { MONEY_ROWS_CAP } from "@/lib/notifText";
import { useMoneyRailFeed } from "./useMoneyRailFeed";

const SETTINGS = { smallRows: 1, bigRows: 6, accounts: null, surfaces: null };
const ACCOUNTS = Array.from({ length: 20 }, (_, i) => ({ id: `a${i}`, platform: "onlyfans" as const }));

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("useMoneyRailFeed storage", () => {
  it("keeps list results in memory: no money-rail snapshot reads or writes as 40 queries resolve one by one", async () => {
    let n = 0;
    readMoneyList.mockImplementation(async (aid: string, type: string) => {
      await new Promise((r) => setTimeout(r, n++ * 25));
      return [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date().toISOString(), user: { id: 1 } }];
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const sets = vi.spyOn(Storage.prototype, "setItem");
    const gets = vi.spyOn(Storage.prototype, "getItem");

    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS, open: false }),
      { wrapper },
    );
    await waitFor(() => expect(readMoneyList).toHaveBeenCalledTimes(40));
    await waitFor(() => expect(result.current.merged).toHaveLength(Math.min(40, MONEY_ROWS_CAP)), { timeout: 3_000 });

    const touched = [...sets.mock.calls, ...gets.mock.calls].map(([k]) => k).filter((k) => String(k).includes("snapshot"));
    expect(touched).toEqual([]);
    expect(qc.getQueryCache().findAll({ queryKey: ["notif-list"] }).every((q) => (q.options as { refetchOnWindowFocus?: unknown }).refetchOnWindowFocus === false)).toBe(true);
  });

  it("a crash loses no seen sale: each new top row is stored at once, a repeat read writes nothing, and a reload starts from it", async () => {
    vi.useFakeTimers();
    const base = Date.UTC(2026, 11, 13, 12, 0, 0);
    vi.setSystemTime(base);
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(base - 10_000));
    let step = 0;
    readMoneyList.mockImplementation(async (aid: string, type: string) => [
      { id: `${aid}-${type}-${step}`, type, text: "tipped $5", createdAt: new Date(base + step * 1_000).toISOString(), user: { id: 1 } },
    ]);
    const mount = (smallRows: number) => {
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
      const settings = { ...SETTINGS, smallRows };
      return { qc, ...renderHook(() => useMoneyRailFeed({ settings, activeAccounts: ACCOUNTS.slice(0, 1), open: false }), { wrapper }) };
    };
    const sets = vi.spyOn(Storage.prototype, "setItem");
    const seenWrites = () => sets.mock.calls.filter(([k]) => k === SEEN_KEY).length;
    const stored = () => JSON.parse(window.localStorage.getItem(SEEN_KEY)!);

    const { qc, unmount } = mount(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(seenWrites()).toBe(1);
    for (step = 1; step <= 5; step++) {
      vi.advanceTimersByTime(1_000);
      for (let read = 0; read < 2; read++) await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(stored()).toBe(base + step * 1_000);
    }
    expect(seenWrites()).toBe(6);
    step = 5;
    unmount();

    const reloaded = mount(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(reloaded.result.current.merged.length).toBeGreaterThan(0);
    expect(reloaded.result.current.unseen).toBe(0);
  });

  it("a sale seen in another window is seen here", async () => {
    const now = Date.now();
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(now - 10_000));
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date(now).toISOString(), user: { id: 1 } }]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const settings = { ...SETTINGS, smallRows: 0 };
    const { result } = renderHook(() => useMoneyRailFeed({ settings, activeAccounts: ACCOUNTS.slice(0, 1), open: false }), { wrapper });
    await waitFor(() => expect(result.current.unseen).toBeGreaterThan(0));
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(now));
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: SEEN_KEY, storageArea: window.localStorage })); });
    expect(result.current.unseen).toBe(0);
  });

  it.each(["identity wipe", "key removed by another tab"])("a mounted rail keeps loading after: %s", async (how) => {
    readMoneyList.mockReset();
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date().toISOString(), user: { id: 1 } }]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result, rerender } = renderHook(
      ({ activeAccounts }) => useMoneyRailFeed({ settings: SETTINGS, activeAccounts, open: false }),
      { wrapper, initialProps: { activeAccounts: ACCOUNTS.slice(0, 1) } },
    );
    await waitFor(() => expect(result.current.merged).toHaveLength(2));
    readMoneyList.mockClear();

    await act(async () => {
      if (how === "identity wipe") {
        await wipeIdentityStorage();
        qc.clear();
      } else {
        window.localStorage.removeItem(SEEN_KEY);
        window.dispatchEvent(new StorageEvent("storage", { key: SEEN_KEY, storageArea: window.localStorage }));
      }
    });
    rerender({ activeAccounts: ACCOUNTS.slice(1, 3) });
    await waitFor(() => expect(result.current.merged.map((m) => m.accountId).sort()).toEqual(["a1", "a1", "a2", "a2"]));
    expect(readMoneyList).toHaveBeenCalledTimes(4);
    expect(window.localStorage.getItem(SEEN_KEY)).not.toBeNull();
  });

  const railOver = (createdAt: number, smallRows: number) => {
    readMoneyList.mockReset();
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date(createdAt).toISOString(), user: { id: 1 } }]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const settings = { ...SETTINGS, smallRows };
    const counts: number[] = [];
    const hook = renderHook(() => {
      const feed = useMoneyRailFeed({ settings, activeAccounts: ACCOUNTS.slice(0, 2), open: false });
      counts.push(feed.unseen);
      return feed;
    }, { wrapper });
    return { qc, counts, ...hook };
  };
  const storedMark = () => JSON.parse(window.localStorage.getItem(SEEN_KEY)!);
  const removedElsewhere = () => window.dispatchEvent(new StorageEvent("storage", { key: SEEN_KEY, storageArea: window.localStorage }));

  it.each([[0, 0], [1, 0], [0, 60_000]])("old sales never flash as unseen when the mark is removed (%i rows shown, relay clock %i ms ahead)", async (smallRows, ahead) => {
    const now = Date.now();
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(now + ahead));
    const { result, counts } = railOver(now + ahead - 1_000, smallRows);
    await waitFor(() => expect(result.current.merged).toHaveLength(4));
    counts.length = 0;
    window.localStorage.removeItem(SEEN_KEY);
    act(() => { removedElsewhere(); });
    await waitFor(() => expect(storedMark()).toBeGreaterThanOrEqual(now + ahead - 1_000));
    expect(counts.length).toBeGreaterThan(0);
    expect(new Set(counts)).toEqual(new Set([0]));
  });

  it.each(["Infinity", "1e999", "-5", "junk"])("a stored %s is no mark: it is replaced, and a later sale still counts", async (raw) => {
    window.localStorage.setItem(SEEN_KEY, raw);
    const { result, qc } = railOver(Date.now() - 1_000, 0);
    await waitFor(() => expect(result.current.merged).toHaveLength(4));
    expect(Number.isFinite(storedMark())).toBe(true);
    const later = Date.now() + 5_000;
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}-later`, type, text: "tipped $5", createdAt: new Date(later).toISOString(), user: { id: 1 } }]);
    await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    await waitFor(() => expect(result.current.unseen).toBe(4));
  });

  it("a laptop clock 15 min fast: the first sale after the seed still counts", async () => {
    const relayAt = Date.now() - 15 * 60_000;
    setRelayOffset(15 * 60_000);
    try {
      const { result, qc } = railOver(relayAt - 1_000, 0);
      await waitFor(() => expect(result.current.merged).toHaveLength(4));
      expect(result.current.unseen).toBe(0);
      readMoneyList.mockImplementation(async (aid: string, type: string) =>
        [{ id: `${aid}-${type}-later`, type, text: "tipped $5", createdAt: new Date(relayAt + 60_000).toISOString(), user: { id: 1 } }]);
      await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
      await waitFor(() => expect(result.current.unseen).toBe(4));
    } finally {
      setRelayOffset(0);
    }
  });

  it("a reseed after an identity wipe keeps the mark another tab stored before its event arrived", async () => {
    const now = Date.now();
    const { result, rerender } = railOver(now - 1_000, 0);
    await waitFor(() => expect(result.current.merged).toHaveLength(4));
    for (const other of [now + 60_000, now - 60_000]) {
      await act(async () => { await wipeIdentityStorage(); });
      const get = Storage.prototype.getItem;
      let landed = false;
      const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, k: string) {
        const raw = get.call(this, k);
        if (k === SEEN_KEY && !landed) { landed = true; this.setItem(k, JSON.stringify(other)); }
        return raw;
      });
      rerender();
      await act(async () => {});
      spy.mockRestore();
      expect(landed).toBe(true);
      expect(storedMark()).toBe(other);
      await waitFor(() => expect(result.current.unseen).toBe(other < now ? 4 : 0));
    }
  });

  it("a burst that lands in one frame is one stored mark", async () => {
    const now = Date.now();
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(now));
    const { result, qc } = railOver(now - 1_000, 1);
    await waitFor(() => expect(result.current.merged).toHaveLength(4));
    const sets = vi.spyOn(Storage.prototype, "setItem");
    await act(async () => {
      for (let i = 1; i <= 6; i++) {
        qc.setQueryData<object[]>(["notif-list", "a0", "tip"], (rows) => [
          { id: `burst-${i}`, type: "tip", text: "tipped $5", createdAt: new Date(now + i * 1_000).toISOString(), user: { id: 1 } }, ...(rows ?? []),
        ]);
      }
    });
    await waitFor(() => expect(storedMark()).toBe(now + 6_000));
    expect(sets.mock.calls.filter(([k]) => k === SEEN_KEY)).toHaveLength(1);
  });

  it("never moves the mark back over a later one another tab stored before its event arrived", async () => {
    const base = Date.now();
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(base));
    let ts = base;
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}-${ts}`, type, text: "tipped $5", createdAt: new Date(ts).toISOString(), user: { id: 1 } }]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(() => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 1), open: false }), { wrapper });
    await waitFor(() => expect(result.current.merged).toHaveLength(2));
    const stored = () => JSON.parse(window.localStorage.getItem(SEEN_KEY)!);

    window.localStorage.setItem(SEEN_KEY, JSON.stringify(base + 50_000));
    ts = base + 20_000;
    await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    await waitFor(() => expect(result.current.merged[0].ts).toBe(ts));
    expect(stored()).toBe(base + 50_000);

    ts = base + 60_000;
    await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    await waitFor(() => expect(stored()).toBe(ts));
  });
});

describe("useMoneyRailFeed chat detail", () => {
  const row = { __accountId: "a0", withUser: { id: 1 }, lastMessage: { id: 9, text: "hi", createdAt: new Date().toISOString(), fromUser: { id: 1 } } };
  async function detailRead(rowAgeMs: number) {
    relayGet.mockClear();
    readMoneyList.mockImplementation(async (aid: string, type: string) =>
      [{ id: `${aid}-${type}`, type, text: "tipped $5", createdAt: new Date().toISOString(), user: { id: 1 } }]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["chats", "a0"], { pages: [{ rows: [row] }] }, { updatedAt: Date.now() - rowAgeMs });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 1), open: false }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.merged.length).toBeGreaterThan(0));
    await waitFor(() => expect(qc.getQueryCache().findAll({ queryKey: ["money-rail-attrib"] }).length).toBeGreaterThan(0));
    await new Promise((r) => setTimeout(r, 20));
    return relayGet.mock.calls.some(([p]) => p === "/api/of/v2/chats/1");
  }

  it("a fresh cached chat row stands in for the detail read", async () => {
    expect(await detailRead(0)).toBe(false);
  });

  it("a chat row restored from an old session still gets the live detail read", async () => {
    expect(await detailRead(3 * 60 * 60_000)).toBe(true);
  });

  it("with SSE connected, a visible rail still re-reads OF's feed after 10 minutes for rows SSE missed", async () => {
    vi.useFakeTimers();
    vi.spyOn(eventBus, "isConnected").mockReturnValue(true);
    readMoneyList.mockImplementation(async (aid: string, type: string) => [
      { id: `${aid}-${type}`, type, text: "tipped $5", createdAt: "2026-11-20T12:00:00Z", user: { id: 1 } },
    ]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result, unmount } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 1), open: false }),
      { wrapper },
    );
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(result.current.merged).toHaveLength(2);
    const reads = readMoneyList.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * 60_000); });
    expect(readMoneyList.mock.calls.length).toBeGreaterThan(reads);
    unmount();
  });

  it("unchanged refetches keep merged ref-stable", async () => {
    readMoneyList.mockImplementation(async (aid: string, type: string) => [
      { id: `${aid}-${type}`, type, text: "tipped $5", createdAt: "2026-11-20T12:00:00Z", user: { id: 1 } },
    ]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);

    const { result, unmount } = renderHook(
      () => useMoneyRailFeed({ settings: SETTINGS, activeAccounts: ACCOUNTS.slice(0, 4), open: false }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.merged).toHaveLength(8));

    const beforeMerged = result.current.merged;
    await act(async () => { await qc.refetchQueries({ queryKey: ["notif-list"] }); });
    expect(result.current.merged).toBe(beforeMerged);
    unmount();
  });
});
