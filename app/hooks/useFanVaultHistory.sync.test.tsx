import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";

const { relayPost } = vi.hoisted(() => ({ relayPost: vi.fn() }));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: relayPost },
}));

import { FAN_HISTORY_SYNC_WAIT_MS, syncFanVaultHistory, useFanHistorySyncBlocking } from "./useFanVaultHistory";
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
