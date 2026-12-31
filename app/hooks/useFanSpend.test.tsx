import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, renderHook, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { OFChatItem } from "@/lib/relay";

vi.mock("@/lib/relay", async (orig) => ({ ...(await orig<typeof import("@/lib/relay")>()), relay: { get: vi.fn() } }));

import { cachedSpendBatch, LOOSE_BATCHES_MAX, PACK_FANS, useFanSpend, useFanSpendBatch } from "@/hooks/useFanSpend";
import { attachRqBounds } from "@/lib/rqBounds";
import { runIdentityResets } from "@/lib/identityReset";
import { relay } from "@/lib/relay";

const get = relay.get as Mock;

const row = (aid: string, id: number) => ({ __accountId: aid, withUser: { id } }) as unknown as OFChatItem;
const fans = (aid: string, from: number, n: number) => Array.from({ length: n }, (_, i) => row(aid, from + i));

function idsFetched(): string[][] {
  return get.mock.calls.map(([p]) => new URL(String(p), "http://x").searchParams.get("ids")!.split(","));
}

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={client}>{children}</QueryClientProvider>
);
const spendQueries = () => client.getQueryCache().findAll({ queryKey: ["fan-spend"] });

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  get.mockReset();
  get.mockImplementation((p: string) => {
    const ids = new URL(p, "http://x").searchParams.get("ids")!.split(",");
    return Promise.resolve({ spend: Object.fromEntries(ids.map((id) => [id, { spend_cents: Number(id) }])) });
  });
});
afterEach(() => cleanup());

describe("useFanSpend", () => {
  it("a newcomer fetches only its own id; earlier batches keep their entry and data", async () => {
    const base = fans("a", 1, 50);
    const { result, rerender } = renderHook(({ rows }) => useFanSpend(rows), { wrapper, initialProps: { rows: base } });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(idsFetched().map((c) => c.length)).toEqual([50]);

    rerender({ rows: [...base, row("a", 51)] });
    await waitFor(() => expect(result.current.spend.size).toBe(51));
    expect(idsFetched().map((c) => c.length)).toEqual([50, 1]);
    expect(idsFetched()[1]).toEqual(["51"]);
    expect(spendQueries()).toHaveLength(2);

    rerender({ rows: base });
    rerender({ rows: [row("a", 51), ...base] });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(get).toHaveBeenCalledTimes(2);
    expect(spendQueries()).toHaveLength(2);
    expect(result.current.spend.get("a:51")?.spend_cents).toBe(51);
    expect(result.current.spend.size).toBe(51);
  });

  it("maps the manual-PPV counts per fan; none sent is no stats", async () => {
    get.mockImplementation(() => Promise.resolve({ spend: {
      1: { spend_cents: 0, ppv_sent: 82, ppv_bought: 0, ppv_highest_cents: 2500, ppv_lowest_cents: 999 },
      2: { spend_cents: 0, ppv_sent: 0, ppv_bought: 0, ppv_highest_cents: null, ppv_lowest_cents: null },
    } }));
    const { result } = renderHook(() => useFanSpend(fans("a", 1, 2)), { wrapper });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(result.current.spend.get("a:1")?.ppv).toEqual({ sent: 82, bought: 0, highestCents: 2500, lowestCents: 999 });
    expect(result.current.spend.get("a:2")?.ppv).toBeNull();
  });

  it("is never persisted", async () => {
    const { result } = renderHook(() => useFanSpend(fans("a", 1, 3)), { wrapper });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(spendQueries().every((q) => q.meta?.persist !== true)).toBe(true);
    const { shouldPersistKey } = await import("@/lib/persistPolicy");
    expect(shouldPersistKey(["fan-spend", "a", "1,2,3"])).toBe(false);
  });

  it("splits a big first sight into 200-id chunks", async () => {
    const { result } = renderHook(() => useFanSpend(fans("a", 1, 450)), { wrapper });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(idsFetched().map((c) => c.length)).toEqual([200, 200, 50]);
  });

  it("a newcomer re-reads only batches past their stale time", async () => {
    const base = [...fans("a", 1, 3), ...fans("b", 1, 2)];
    const { result, rerender } = renderHook(({ rows }) => useFanSpendBatch(rows, { staleTime: 60_000 }), {
      wrapper, initialProps: { rows: base },
    });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    client.getQueryCache().find({ queryKey: ["fan-spend", "b", "1,2"], exact: true })!.setState({ dataUpdatedAt: Date.now() - 61_000 });
    get.mockClear();
    rerender({ rows: [...base, row("a", 4)] });
    await waitFor(() => expect(result.current.spend.size).toBe(6));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    expect(get.mock.calls.map(([p]) => String(p)).sort()).toEqual([
      "/admin/fans/a/spend-batch?ids=4",
      "/admin/fans/b/spend-batch?ids=1%2C2",
    ]);
  });

  it("refetch(accountIds) re-reads only those accounts", async () => {
    const rows = [...fans("a", 1, 3), ...fans("b", 1, 2)];
    const { result } = renderHook(() => useFanSpendBatch(rows, { staleTime: 60_000 }), { wrapper });
    await waitFor(() => expect(result.current.loaded).toBe(true));
    get.mockClear();
    await act(async () => { await result.current.refetch(new Set(["b"])); });
    expect(get.mock.calls.map(([p]) => String(p))).toEqual(["/admin/fans/b/spend-batch?ids=1%2C2"]);
  });

  it("an identity reset forgets the batches", async () => {
    const base = fans("a", 1, 5);
    const first = renderHook(({ rows }) => useFanSpend(rows), { wrapper, initialProps: { rows: base } });
    await waitFor(() => expect(first.result.current.loaded).toBe(true));
    first.rerender({ rows: [...base, row("a", 6)] });
    await waitFor(() => expect(first.result.current.spend.size).toBe(6));
    first.unmount();
    runIdentityResets();
    client.clear();
    get.mockClear();
    const again = renderHook(() => useFanSpend([...base, row("a", 6)]), { wrapper });
    await waitFor(() => expect(again.result.current.spend.size).toBe(6));
    expect(idsFetched()).toEqual([["1", "2", "3", "4", "5", "6"]]);
  });

  it("past the cap, never evicts a batch another hook still observes", async () => {
    const a = renderHook(({ rows }) => useFanSpend(rows), { wrapper, initialProps: { rows: fans("a", 2, 1500) } });
    await waitFor(() => expect(a.result.current.loaded).toBe(true));
    const b = renderHook(() => useFanSpend(fans("a", 1502, 1100)), { wrapper });
    await waitFor(() => expect(b.result.current.loaded).toBe(true));
    get.mockClear();
    a.rerender({ rows: [row("a", 1), ...fans("a", 2, 1500)] });
    await waitFor(() => expect(a.result.current.spend.size).toBe(1501));
    expect(idsFetched()).toEqual([["1"]]);
  });

  it("cachedSpendBatch reads the freshest batch holding the fan", () => {
    client.setQueryData(["fan-spend", "a", "5"], { spend: { 5: { spend_cents: 100 } } }, { updatedAt: 1000 });
    client.setQueryData(["fan-spend", "a", "1,5"], { spend: { 5: { spend_cents: 200 } } }, { updatedAt: 2000 });
    expect(cachedSpendBatch(client, "a", "5")?.spend["5"].spend_cents).toBe(200);
  });

  describe("a shift of newcomers, one a minute", () => {
    const shift = async (n: number, staleTime: number) => {
      vi.useFakeTimers();
      const { result, rerender } = renderHook(({ rows }) => useFanSpendBatch(rows, { staleTime }), {
        wrapper, initialProps: { rows: fans("a", 1, 40) },
      });
      await act(async () => { await vi.advanceTimersByTimeAsync(61_000); });
      const perArrival: number[] = [];
      for (let k = 1; k <= n; k++) {
        get.mockClear();
        rerender({ rows: fans("a", 1, 40 + k) });
        await act(async () => { await vi.advanceTimersByTimeAsync(61_000); });
        perArrival.push(get.mock.calls.length);
        expect(result.current.spend.size).toBe(40 + k);
        expect(result.current.loaded).toBe(true);
      }
      return { result, perArrival, active: spendQueries().filter((q) => q.getObserversCount() > 0).length };
    };
    const bound = (n: number) => LOOSE_BATCHES_MAX + Math.ceil((40 + n) / PACK_FANS) + 1;
    afterEach(() => { vi.useRealTimers(); });

    it("Focus: the 120th newcomer re-reads a few packs, not one batch per fan", async () => {
      const { result, perArrival, active } = await shift(120, 60_000);
      expect(Math.max(...perArrival)).toBeLessThanOrEqual(bound(120));
      expect(active).toBeLessThanOrEqual(bound(120));
      get.mockClear();
      await act(async () => { await result.current.refetch(new Set(["a"])); });
      expect(get.mock.calls.length).toBeLessThanOrEqual(bound(120));
      expect(new Set(idsFetched().flat()).size).toBe(160);
    });

    it("inbox: packing asks the relay for nothing", async () => {
      const { result, perArrival, active } = await shift(60, 24 * 3600_000);
      expect(perArrival.every((c) => c === 1)).toBe(true);
      expect(active).toBeLessThanOrEqual(bound(60));
      expect(result.current.spend.get("a:77")?.spend_cents).toBe(77);
    });

    it("two lists on one Creator pack together: one request per arrival, spend never blinks", async () => {
      vi.useFakeTimers();
      let blinks = 0;
      const { result, rerender } = renderHook(({ rows }) => {
        const list = useFanSpend(rows);
        const online = useFanSpend(rows);
        for (const s of [list, online]) if (s.spend.size > 0 && s.spend.size < rows.length - 1) blinks++;
        return { list, online };
      }, { wrapper, initialProps: { rows: fans("a", 1, 40) } });
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      const perArrival: number[] = [];
      for (let k = 1; k <= 60; k++) {
        get.mockClear();
        rerender({ rows: fans("a", 1, 40 + k) });
        await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
        perArrival.push(get.mock.calls.length);
        expect(result.current.list.loaded && result.current.online.loaded).toBe(true);
      }
      expect(perArrival.every((c) => c === 1)).toBe(true);
      expect(blinks).toBe(0);
      expect(result.current.online.spend.size).toBe(100);
      const active = spendQueries().filter((q) => q.getObserversCount() > 0);
      expect(active.length).toBeLessThanOrEqual(bound(60));
      expect(active.every((q) => q.getObserversCount() === 2)).toBe(true);
    });

    describe("a fan of an earlier search", () => {
      const inbox = (extra = 0) => fans("a", 1000, 100 + extra);
      const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
      const sale = (id: number, cents: number) => {
        get.mockImplementation((p: string) => {
          const ids = new URL(p, "http://x").searchParams.get("ids")!.split(",");
          return Promise.resolve({ spend: Object.fromEntries(ids.map((i) => [i, { spend_cents: i === String(id) ? cents : Number(i) }])) });
        });
        act(() => { void client.invalidateQueries({
          queryKey: ["fan-spend", "a"], predicate: (q) => String(q.queryKey[2]).split(",").includes(String(id)), refetchType: "active",
        }); });
      };
      const searchThenPack = async () => {
        vi.useFakeTimers();
        client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 15 * 60_000 } } });
        const hook = renderHook(({ rows }) => useFanSpend(rows), { wrapper, initialProps: { rows: inbox() } });
        await tick(5_000);
        for (let s = 0; s < 5; s++) {
          hook.rerender({ rows: fans("a", 1 + s * 10, 10) });
          await tick(5_000);
          hook.rerender({ rows: inbox() });
          await tick(5_000);
        }
        for (let k = 1; k <= 5; k++) {
          hook.rerender({ rows: inbox(k) });
          await tick(5_000);
        }
        return hook;
      };

      it("shows a sale made since when that search is opened again", async () => {
        const { result, rerender } = await searchThenPack();
        sale(1, 99_900);
        await tick(5_000);
        rerender({ rows: fans("a", 1, 10) });
        await tick(5_000);
        expect(result.current.spend.get("a:1")?.spend_cents).toBe(99_900);
      });

      it("is read again hours later, once its numbers left the cache", async () => {
        const { rerender } = await searchThenPack();
        await tick(3 * 3600_000);
        get.mockClear();
        rerender({ rows: fans("a", 1, 10) });
        await tick(5_000);
        expect(get.mock.calls.length).toBeGreaterThan(0);
      });

      it.each([["at once", 0], ["after the cache dropped the pack", 3 * 3600_000]])("a pack whose list closed still learns of a sale, %s", async (_label, wait) => {
        vi.useFakeTimers();
        client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 15 * 60_000 } } });
        const first = renderHook(({ rows }) => useFanSpend(rows), { wrapper, initialProps: { rows: fans("a", 1, 10) } });
        await tick(5_000);
        for (let k = 1; k <= LOOSE_BATCHES_MAX; k++) {
          first.rerender({ rows: fans("a", 1, 10 + k) });
          if (k < LOOSE_BATCHES_MAX) await tick(5_000);
        }
        const off = client.getQueryCache().subscribe((e) => {
          if (e.type === "added" && String(e.query.queryKey[2]).split(",").length > 10) first.unmount();
        });
        await tick(5_000);
        off();
        first.unmount();
        await tick(wait);
        sale(1, 99_900);
        const again = renderHook(() => useFanSpend(fans("a", 1, 10 + LOOSE_BATCHES_MAX)), { wrapper });
        await tick(5_000);
        expect(again.result.current.spend.get("a:1")?.spend_cents).toBe(99_900);
      });
    });

    it("a full cache never evicts a pack before the list reads it", async () => {
      const off = attachRqBounds(client);
      for (let i = 0; i < 40; i++) client.setQueryData(["fan-spend", "z", String(i)], { spend: {} });
      const { perArrival } = await shift(30, 24 * 3600_000);
      expect(perArrival.every((c) => c === 1)).toBe(true);
      off();
    });

    it("a batch being re-read after a sale is not packed with its old numbers", async () => {
      vi.useFakeTimers();
      const { result, rerender } = renderHook(({ rows }) => useFanSpendBatch(rows, { staleTime: 24 * 3600_000 }), {
        wrapper, initialProps: { rows: fans("a", 1, 40) },
      });
      const arrive = async (n: number) => {
        rerender({ rows: fans("a", 1, 40 + n) });
        await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      };
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      for (let k = 1; k < LOOSE_BATCHES_MAX; k++) await arrive(k);
      let sold = (_: unknown) => {};
      get.mockImplementationOnce(() => new Promise((r) => { sold = r; }));
      act(() => { void client.invalidateQueries({ queryKey: ["fan-spend", "a", "41"], exact: true }); });
      await arrive(LOOSE_BATCHES_MAX);
      expect(spendQueries().filter((q) => q.getObserversCount() > 0).map((q) => String(q.queryKey[2]).split(",").length).sort()).toEqual([1, 1, 46]);
      await act(async () => { sold({ spend: { 41: { spend_cents: 999 } } }); await vi.advanceTimersByTimeAsync(10); });
      expect(result.current.spend.get("a:41")?.spend_cents).toBe(999);
      expect(result.current.spend.size).toBe(40 + LOOSE_BATCHES_MAX);
    });
  });
});
