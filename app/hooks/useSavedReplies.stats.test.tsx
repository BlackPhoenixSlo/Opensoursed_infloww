import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), delete: vi.fn(), post: vi.fn() } };
});

import { relay, type ScriptStatRow } from "@/lib/relay";
import { statsMap, useCopySavedReplies, useDeleteSavedReply, useScriptStats } from "@/hooks/useSavedReplies";

const get = relay.get as unknown as Mock;
const del = relay.delete as unknown as Mock;
const post = relay.post as unknown as Mock;
const STATS = "/admin/saved-replies/stats";
const statsCalls = () => get.mock.calls.filter(([u]) => String(u).startsWith(STATS));
const row = (buys: number): ScriptStatRow => ({ id: 5, sends: 2, paid_sends: 1, buys, revenue_cents: buys * 300 });

afterEach(() => {
  cleanup();
  get.mockReset();
  del.mockReset();
  post.mockReset();
});

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(
    () => ({ stats: useScriptStats("c1"), del: useDeleteSavedReply("c1"), copy: useCopySavedReplies() }), { wrapper });
}

function firstStatsHangs(): (v: unknown) => void {
  let first!: (v: unknown) => void;
  get.mockImplementation((url: string) => {
    if (!url.startsWith(STATS)) return Promise.resolve({ list: [] });
    return statsCalls().length === 1 ? new Promise((r) => { first = r; }) : Promise.resolve({ stats: [row(1)] });
  });
  return (v) => first(v);
}

describe("statsMap", () => {
  it("maps the wire row to camelCase by id", () => {
    expect(statsMap([row(1)]).get(5)).toEqual({ sends: 2, paidSends: 1, buys: 1, revenueCents: 300 });
  });
});

describe("useScriptStats after a Script mutation", () => {
  it("delete refetches even when the first read is still in flight", async () => {
    const first = firstStatsHangs();
    del.mockResolvedValue({});
    const { result } = setup();
    await waitFor(() => expect(statsCalls()).toHaveLength(1));
    await act(() => result.current.del.mutateAsync(9));
    first({ stats: [row(0)] });
    await waitFor(() => expect(result.current.stats?.get(5)?.buys).toBe(1));
    expect(statsCalls()).toHaveLength(2);
  });

  it("copy from another Creator refetches even when the first read is still in flight", async () => {
    const first = firstStatsHangs();
    post.mockResolvedValue({ copied: 1 });
    const { result } = setup();
    await waitFor(() => expect(statsCalls()).toHaveLength(1));
    await act(() => result.current.copy.mutateAsync({ fromAccountIds: ["c2"], toAccountIds: ["c1"], allCreators: false }));
    first({ stats: [row(0)] });
    await waitFor(() => expect(result.current.stats?.get(5)?.buys).toBe(1));
    expect(statsCalls()).toHaveLength(2);
  });

  it("a delete settles while /stats never answers", async () => {
    get.mockImplementation((url: string) =>
      url.startsWith(STATS) ? new Promise(() => {}) : Promise.resolve({ list: [] }));
    del.mockResolvedValue({});
    const { result } = setup();
    await waitFor(() => expect(statsCalls()).toHaveLength(1));
    await act(() => result.current.del.mutateAsync(9));
    await waitFor(() => expect(statsCalls()).toHaveLength(2));
    expect(result.current.del.isSuccess).toBe(true);
  });
});
