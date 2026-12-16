import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";

const get = vi.fn(async (_path: string, _opts?: unknown): Promise<unknown> => ({ all: 4 }));
const post = vi.fn(async (..._a: unknown[]): Promise<unknown> => ({ counters: { all: 0 } }));
vi.mock("@/lib/relay", () => ({
  relay: { get: (path: string, opts?: unknown) => get(path, opts), post: (...a: unknown[]) => post(...a) },
}));

const owner = vi.hoisted(() => ({ value: null as null | { user: { user_id: string } } }));
vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => owner.value,
}));

import { makeTestQueryClient } from "@/test-utils";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { armRead, resetReadGate } from "@/lib/ofReadGate";
import { holdLease } from "@/lib/viewLease";
import { dispatchNotifArrived } from "@/lib/notifSettings";
import { useMarkAllOfNotifsRead, useMarkNotifsReadOnce, useMarkOfNotifsRead, useOfNotifCount } from "./useOfNotifCount";

function rosterClient(platform: string | null = "onlyfans") {
  const qc = makeTestQueryClient();
  if (platform) qc.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "7", platform }]);
  return qc;
}

function mount(accountId: string | null, qc = rosterClient()) {
  return renderHook(() => useOfNotifCount(accountId), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
  });
}

const turn = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

describe("useOfNotifCount lease gate", () => {
  beforeEach(() => { resetReadGate(); get.mockClear(); });
  afterEach(() => { resetReadGate(); });

  it("an unleased Creator reads nothing until armed (its creator_warmed), then reads", async () => {
    const { result } = mount("7");
    await turn();
    expect(get).not.toHaveBeenCalled();
    await act(async () => { armRead("7"); });
    await waitFor(() => expect(result.current.count).toBe(4));
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("a leased Creator reads at once", async () => {
    const off = holdLease("strip", ["7"]);
    const { result } = mount("7");
    await waitFor(() => expect(result.current.count).toBe(4));
    off();
  });

  it("null (a Dead-session Creator) reads nothing, even past the fallback", async () => {
    resetReadGate(0);
    mount(null);
    await turn();
    await turn();
    expect(get).not.toHaveBeenCalled();
  });

  it("a privacy.com.br Creator never reads a count: the shim has none", async () => {
    const off = holdLease("strip", ["7"]);
    mount("7", rosterClient("privacy"));
    await turn();
    await turn();
    expect(get).not.toHaveBeenCalled();
    off();
  });

  it("reads nothing while the roster loads, then reads once it lands with an OnlyFans row", async () => {
    const off = holdLease("strip", ["7"]);
    const qc = rosterClient(null);
    const { result } = mount("7", qc);
    await turn();
    expect(get).not.toHaveBeenCalled();
    act(() => { qc.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: "7", platform: "onlyfans" }]); });
    await waitFor(() => expect(result.current.count).toBe(4));
    expect(get).toHaveBeenCalledTimes(1);
    off();
  });

  it("an owner reads the count once its own roster lands with an OnlyFans row, not off a chatter or stale anon roster", async () => {
    owner.value = { user: { user_id: "u1" } };
    const off = holdLease("strip", ["7"]);
    const qc = rosterClient("onlyfans");
    qc.setQueryData(["accounts", "anon"], { accounts: [{ id: "7", platform: "onlyfans" }], watchers: [] });
    try {
      const { result } = mount("7", qc);
      await turn();
      expect(get).not.toHaveBeenCalled();
      act(() => { qc.setQueryData(["accounts", "u1"], { accounts: [{ id: "7", platform: "onlyfans" }], watchers: [] }); });
      await waitFor(() => expect(result.current.count).toBe(4));
      expect(get).toHaveBeenCalledTimes(1);
    } finally {
      off();
      owner.value = null;
    }
  });
});

describe("useMarkAllOfNotifsRead: a cached 0 by its ask time (W30-mu #49)", () => {
  beforeEach(() => { resetReadGate(); get.mockClear(); post.mockClear(); });
  afterEach(() => { resetReadGate(); });
  const sleep = (ms: number) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });

  it("skips unsupported and unknown Creators in the single, once and batch mark-read hooks", async () => {
    const qc = rosterClient();
    qc.setQueryData(chatterAccountsQuery.queryKey, [
      { account_id: "7", platform: "onlyfans" },
      { account_id: "p", platform: "privacy" },
      { account_id: "f", platform: "fansly" },
    ]);
    const { result } = renderHook(() => {
      useMarkNotifsReadOnce("p", true, ["notif-list", "p"]);
      return { mark: useMarkOfNotifsRead(), batch: useMarkAllOfNotifsRead() };
    }, {
      wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
    });
    await act(async () => {
      expect(await result.current.mark("f")).toBe(false);
      expect(await result.current.batch.markAll(["p", "f", "missing"])).toBe(false);
      expect(await result.current.batch.markAll(["p", "7", "f", "missing"])).toBe(true);
    });
    expect(post).toHaveBeenCalledExactlyOnceWith("/api/of/v2/users/notifications/read", undefined, { accountId: "7" });
    expect(result.current.batch.status).toBeNull();
  });

  it("a 0 asked before an arrival and answered after it is written too: it may predate the arrival", async () => {
    const off = holdLease("strip", ["7"]);
    let answer!: (v: unknown) => void;
    get.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    const qc = rosterClient();
    const { result } = renderHook(() => ({ count: useOfNotifCount("7"), mark: useMarkAllOfNotifsRead() }), {
      wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
    });
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    await sleep(5);
    act(() => dispatchNotifArrived(null, "7"));
    await sleep(5);
    await act(async () => { answer({ all: 0 }); });
    await waitFor(() => expect(qc.getQueryData(["of-notif-count", "7"])).toEqual({ all: 0 }));
    await act(async () => { await result.current.mark.markAll(["7"]); });
    expect(post).toHaveBeenCalledTimes(1);
    off();
  });
});
