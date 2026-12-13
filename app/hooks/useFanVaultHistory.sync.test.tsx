import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import { onlineManager, QueryClientProvider, type QueryClient } from "@tanstack/react-query";

const { relayPost } = vi.hoisted(() => ({ relayPost: vi.fn() }));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: relayPost },
}));

import {
  FAN_HISTORY_SYNC_WAIT_MS,
  setVaultHistory,
  syncFanVaultHistory,
  useFanHistorySync,
  useFanHistorySyncBlocking,
  useFanVaultHistory,
  vaultHistoryKey,
} from "./useFanVaultHistory";
import { makeTestQueryClient } from "@/test-utils";

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) =>
  <QueryClientProvider client={client}>{children}</QueryClientProvider>;

beforeEach(() => {
  vi.useFakeTimers();
  client = makeTestQueryClient();
  relayPost.mockReset().mockImplementation(() => new Promise(() => {}));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("a hung purchase walk stops blocking a script send after the cap (history not loaded)", async () => {
  let settled: { ok: boolean } | undefined;
  void syncFanVaultHistory(client, "acct", 7).then((r) => { settled = r; });
  await vi.advanceTimersByTimeAsync(FAN_HISTORY_SYNC_WAIT_MS - 1);
  expect(settled).toBeUndefined();
  await vi.advanceTimersByTimeAsync(1);
  expect(settled?.ok).toBe(false);
});

it("a hung purchase walk keeps Attach disabled only until the cap", async () => {
  const { result } = renderHook(() => useFanHistorySyncBlocking("acct", 7, true), { wrapper });
  await act(async () => { await vi.advanceTimersByTimeAsync(10); });
  expect(result.current).toEqual({ blocking: true, checking: true });
  await act(async () => { await vi.advanceTimersByTimeAsync(FAN_HISTORY_SYNC_WAIT_MS); });
  expect(result.current).toEqual({ blocking: false, checking: true });
});

it("explicit syncFanVaultHistory and blocking vault sync use the user priority lane while passive sync stays background", async () => {
  relayPost.mockResolvedValue({ history: { by_media: {} } });
  const cancelSpy = vi.spyOn(client, "cancelQueries");
  await syncFanVaultHistory(client, "acct", 11);
  expect(relayPost).toHaveBeenLastCalledWith(
    "/admin/vault/fan-history/sync",
    { account_id: "acct", fan_id: 11 },
    { accountId: "acct", priority: "user" },
    expect.any(AbortSignal),
  );
  expect(cancelSpy).not.toHaveBeenCalled();

  relayPost.mockClear();
  renderHook(() => useFanHistorySyncBlocking("acct", 12, true), { wrapper });
  await act(async () => { await Promise.resolve(); });
  expect(relayPost).toHaveBeenLastCalledWith(
    "/admin/vault/fan-history/sync",
    { account_id: "acct", fan_id: 12 },
    { accountId: "acct", priority: "user" },
    expect.any(AbortSignal),
  );

  relayPost.mockClear();
  renderHook(() => useFanHistorySync("acct", 13, true), { wrapper });
  await act(async () => { await Promise.resolve(); });
  expect(relayPost).toHaveBeenLastCalledWith(
    "/admin/vault/fan-history/sync",
    { account_id: "acct", fan_id: 13 },
    { accountId: "acct", priority: "background" },
    expect.any(AbortSignal),
  );
});

it("setVaultHistory cancels a paused vault-history query so reconnect cannot overwrite authoritative history", async () => {
  onlineManager.setOnline(false);
  try {
    renderHook(() => useFanVaultHistory("acct", 14, true), { wrapper });
    await act(async () => { await Promise.resolve(); });
    expect(client.getQueryState(vaultHistoryKey("acct", 14))?.fetchStatus).toBe("paused");
    const cancelSpy = vi.spyOn(client, "cancelQueries");
    await setVaultHistory(client, "acct", 14, { by_media: { "m1": { send_count: 1, last_sent_at: null, last_price_cents: 500, was_purchased: true, last_purchase_at: null, total_paid_cents: 500 } } });
    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: vaultHistoryKey("acct", 14), exact: true });
    expect(client.getQueryState(vaultHistoryKey("acct", 14))?.fetchStatus).toBe("idle");
  } finally {
    onlineManager.setOnline(true);
  }
});
