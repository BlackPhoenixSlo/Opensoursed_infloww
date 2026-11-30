import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { pumpDelay, PUMP_FAST_MS, PUMP_MS, shownLine, uniqueBy, usePump } from "./leakPump";

describe("leakPump", () => {
  it.each<[number, number]>([[1, PUMP_MS], [40, PUMP_MS], [41, PUMP_FAST_MS], [500, PUMP_FAST_MS]])("pumpDelay %i -> %i", (left, want) => {
    expect(pumpDelay(left)).toBe(want);
  });

  it("beat is at most half a second", () => {
    expect(PUMP_MS).toBeLessThanOrEqual(500);
  });

  it("uniqueBy keeps first of each key in order", () => {
    expect(uniqueBy(["a1", "b1", "a2", "c1", "b2"], (s) => s[0])).toEqual(["a1", "b1", "c1"]);
  });

  it("shownLine", () => {
    expect(shownLine(20)).toBe("20 shown");
  });
});

describe("usePump", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("lands one tile per beat, then stops at total", () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(({ n }) => usePump(n, false), { initialProps: { n: 3 } });
    expect(result.current).toBe(0);
    act(() => { vi.advanceTimersByTime(PUMP_MS); });
    expect(result.current).toBe(1);
    for (let i = 0; i < 5; i++) act(() => { vi.advanceTimersByTime(PUMP_MS); });
    expect(result.current).toBe(3);
    rerender({ n: 4 });
    act(() => { vi.advanceTimersByTime(PUMP_MS); });
    expect(result.current).toBe(4);
    rerender({ n: 2 });
    expect(result.current).toBe(2);
  });

  it("reduced motion shows all at once", () => {
    const { result } = renderHook(() => usePump(7, true));
    expect(result.current).toBe(7);
  });
});
