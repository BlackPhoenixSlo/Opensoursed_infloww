import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";

import { useDeferredMount } from "./useDeferredMount";

describe("useDeferredMount", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("returns true synchronously when ms <= 0", () => {
    const { result } = renderHook(() => useDeferredMount(0));
    expect(result.current).toBe(true);
  });

  it("without a floor, readies as soon as the browser is idle", () => {
    const ric = vi.fn((cb: IdleRequestCallback, opts?: IdleRequestOptions) => {
      expect(opts?.timeout).toBe(1500);
      cb({ didTimeout: false, timeRemaining: () => 50 });
      return 1;
    });
    vi.stubGlobal("requestIdleCallback", ric);
    vi.stubGlobal("cancelIdleCallback", vi.fn());

    const { result } = renderHook(() => useDeferredMount(1500));
    expect(ric).toHaveBeenCalledTimes(1);
    expect(result.current).toBe(true);
  });

  it("with a floor, waits the full floor even when requestIdleCallback fires immediately", () => {
    const ric = vi.fn((cb: IdleRequestCallback) => {
      cb({ didTimeout: false, timeRemaining: () => 50 });
      return 1;
    });
    vi.stubGlobal("requestIdleCallback", ric);
    vi.stubGlobal("cancelIdleCallback", vi.fn());

    const { result } = renderHook(() => useDeferredMount(500, 1500));
    expect(result.current).toBe(false);
    expect(ric).not.toHaveBeenCalled();

    act(() => { vi.advanceTimersByTime(1499); });
    expect(result.current).toBe(false);
    expect(ric).not.toHaveBeenCalled();

    act(() => { vi.advanceTimersByTime(1); });
    expect(ric).toHaveBeenCalledTimes(1);
    expect(result.current).toBe(true);
  });
});
