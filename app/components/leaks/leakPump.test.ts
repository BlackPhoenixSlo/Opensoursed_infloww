import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PUMP_MS, uniqueBy, usePump } from "./leakPump";

describe("leakPump", () => {
  it("uniqueBy keeps first of each key in order", () => {
    expect(uniqueBy(["a1", "b1", "a2", "c1", "b2"], (s) => s[0])).toEqual(["a1", "b1", "c1"]);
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
