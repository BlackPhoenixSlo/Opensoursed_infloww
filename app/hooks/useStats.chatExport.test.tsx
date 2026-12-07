import { act, cleanup, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { CHAT_PULL_POLL_MS, useChatExport } from "@/hooks/useStats";
import { relay } from "@/lib/relay";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("stops polling stale running rows when retries are exhausted", async () => {
  vi.useFakeTimers();
  const get = vi.spyOn(relay, "get").mockResolvedValueOnce({ rows: [{ pull: "running" }] })
    .mockRejectedValue(new Error("offline"));
  const client = new QueryClient({ defaultOptions: { queries: { retry: 2, retryDelay: 100 } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );

  renderHook(() => useChatExport("creator", 0, 1000, 0), { wrapper });
  await act(() => vi.advanceTimersByTimeAsync(CHAT_PULL_POLL_MS + 300));
  expect(get).toHaveBeenCalledTimes(4);
  expect(client.getQueryState(["stats", "chat-export", "creator", 0, 1000, 0, 50])?.status).toBe("error");

  await act(() => vi.advanceTimersByTimeAsync(2 * CHAT_PULL_POLL_MS));
  expect(get).toHaveBeenCalledTimes(4);
  expect(get.mock.calls[0][2]).toBeInstanceOf(AbortSignal);
});
