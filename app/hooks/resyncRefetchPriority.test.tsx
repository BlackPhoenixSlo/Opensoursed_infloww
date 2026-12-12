import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { resyncInvalidate } from "@/lib/resyncMark";

const calls: Array<[string, boolean]> = [];
vi.mock("@/lib/relay", async (orig) => {
  const real = await orig<typeof import("@/lib/relay")>();
  return {
    ...real,
    relay: {
      ...real.relay,
      get: vi.fn(async (path: string, ctx?: Parameters<typeof real.relayPriority>[0]) => {
        calls.push([path.split("?")[0], real.relayPriority(ctx) === "background"]);
        return path.includes("/users/list") ? {} : { list: [], hasMore: false };
      }),
    },
  };
});
vi.mock("@/hooks/useCan", () => ({ useCan: () => true, useCanOrFallback: () => true }));
vi.mock("@/hooks/useAccountRow", async (orig) => ({ ...await orig<object>(), useAccountCan: () => true }));

import { useChatFolders } from "@/hooks/useChatFolders";
import { useChatMessages } from "@/hooks/useChatMessages";
import { useChatPinned } from "@/hooks/useChatPinned";
import { useOFUser } from "@/hooks/useOFUser";

afterEach(() => { cleanup(); calls.length = 0; });

describe("a resync's refetch of on-screen reads", () => {
  it("goes background for the open chat's messages, pinned, fan profile and folders; a refetch right after stays user", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    renderHook(() => {
      useChatMessages({ accountId: "a1", fanId: 5 });
      useChatPinned("a1", 5);
      useOFUser("a1", 5);
      useChatFolders("a1");
    }, { wrapper });
    await waitFor(() => expect(qc.isFetching()).toBe(0));
    const reads = new Set(calls.map(([p]) => p));
    expect(reads.size).toBeGreaterThanOrEqual(4);
    calls.length = 0;
    act(() => resyncInvalidate(qc));
    await waitFor(() => expect(qc.isFetching()).toBe(0));
    expect(new Set(calls.map(([p]) => p))).toEqual(reads);
    expect(calls.filter(([, bg]) => !bg)).toEqual([]);
    calls.length = 0;
    await act(async () => { await qc.invalidateQueries(); });
    expect(calls.length).toBeGreaterThanOrEqual(reads.size);
    expect(calls.filter(([, bg]) => bg)).toEqual([]);
  });

  it("keeps a chatter's refetch already in flight user", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    renderHook(() => { useChatPinned("a1", 5); useChatFolders("a1"); }, { wrapper });
    await waitFor(() => expect(qc.isFetching()).toBe(0));
    const reads = new Set(calls.map(([p]) => p));
    calls.length = 0;
    act(() => { void qc.invalidateQueries(); resyncInvalidate(qc); });
    await waitFor(() => expect(qc.isFetching()).toBe(0));
    expect(new Set(calls.map(([p]) => p))).toEqual(reads);
    expect(calls.filter(([, bg]) => bg)).toEqual([]);
  });
});
