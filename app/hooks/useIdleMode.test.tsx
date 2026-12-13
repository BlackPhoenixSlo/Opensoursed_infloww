import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { focusManager, QueryClientProvider, useQuery } from "@tanstack/react-query";

const bus = vi.hoisted(() => ({ idle: vi.fn() }));
vi.mock("@/lib/events", () => ({ eventBus: bus }));

import { makeTestQueryClient } from "@/test-utils";
import { IDLE_AFTER_MS, useIdleMode } from "./useIdleMode";

const IDLE_CHECK_MS = 15_000;

function mount(poll = false) {
  const qc = makeTestQueryClient();
  const refetch = vi.spyOn(qc, "refetchQueries").mockResolvedValue();
  const fetchLog: number[] = [];
  const view = renderHook(() => {
    useQuery({ queryKey: ["polled"], queryFn: () => { fetchLog.push(Date.now()); return fetchLog.length; },
      // eslint-disable-next-line local/no-fixed-polling -- the poll this test proves idle mode stops
      refetchInterval: 5_000, staleTime: 0, enabled: poll });
    return useIdleMode();
  }, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    ),
  });
  return { ...view, refetch, fetchLog };
}

describe("useIdleMode", () => {
  beforeEach(() => { vi.useFakeTimers(); bus.idle.mockClear(); });
  afterEach(() => { focusManager.setFocused(undefined); vi.useRealTimers(); });

  it("goes idle after IDLE_AFTER_MS with no input: stream to money only, polls paused", () => {
    const { result } = mount();
    act(() => { vi.advanceTimersByTime(IDLE_AFTER_MS - IDLE_CHECK_MS); });
    expect(result.current).toBe(false);
    act(() => { vi.advanceTimersByTime(IDLE_CHECK_MS); });
    expect(result.current).toBe(true);
    expect(bus.idle.mock.calls).toEqual([[true]]);
    expect(focusManager.isFocused()).toBe(false);
  });

  it("input keeps it awake", () => {
    const { result } = mount();
    act(() => { vi.advanceTimersByTime(IDLE_AFTER_MS - IDLE_CHECK_MS); });
    fireEvent.keyDown(window);
    act(() => { vi.advanceTimersByTime(IDLE_AFTER_MS - IDLE_CHECK_MS); });
    expect(result.current).toBe(false);
    expect(bus.idle).not.toHaveBeenCalled();
  });

  it("the next input resumes: whole stream back, polls back, stale queries refetched", () => {
    const { result, refetch } = mount();
    act(() => { vi.advanceTimersByTime(IDLE_AFTER_MS); });
    expect(result.current).toBe(true);
    act(() => { fireEvent.pointerDown(window); });
    expect(result.current).toBe(false);
    expect(bus.idle.mock.calls).toEqual([[true], [false]]);
    expect(focusManager.isFocused()).toBe(true);
    expect(refetch).toHaveBeenCalledWith({ type: "active", stale: true });
  });

  it("unmounting while idle resumes", () => {
    const { unmount } = mount();
    act(() => { vi.advanceTimersByTime(IDLE_AFTER_MS); });
    unmount();
    expect(bus.idle.mock.calls).toEqual([[true], [false]]);
  });

  it("an idle window does no polling and no query refetch for as long as it stays idle", async () => {
    const { result, refetch, fetchLog } = mount(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(IDLE_AFTER_MS); });
    expect(result.current).toBe(true);
    const before = fetchLog.length;
    expect(before).toBeGreaterThan(100);
    await act(async () => { await vi.advanceTimersByTimeAsync(30 * 60_000); });
    expect(fetchLog.length).toBe(before);
    expect(refetch).not.toHaveBeenCalled();
  });

  it("NIZ count guard: uses deadline setTimeout instead of 15 s polling setInterval", () => {
    const intervalSpy = vi.spyOn(globalThis, "setInterval");
    const { unmount } = mount();
    act(() => { vi.advanceTimersByTime(60_000); });
    expect(intervalSpy).not.toHaveBeenCalled();
    unmount();
  });
});
