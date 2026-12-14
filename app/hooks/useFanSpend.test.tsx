import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, renderHook, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { OFChatItem } from "@/lib/relay";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));

import { cachedSpendBatch, useFanSpend, useFanSpendBatch } from "@/hooks/useFanSpend";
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
});
