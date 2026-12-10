import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { useHeldFor } from "./useHeldFor";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("turns true only after active holds for ms, resets when active drops", () => {
  const { result, rerender } = renderHook(({ a }) => useHeldFor(a, 2000), { initialProps: { a: true } });
  expect(result.current).toBe(false);
  act(() => vi.advanceTimersByTime(1999));
  expect(result.current).toBe(false);
  act(() => vi.advanceTimersByTime(1));
  expect(result.current).toBe(true);
  rerender({ a: false });
  expect(result.current).toBe(false);
  rerender({ a: true });
  act(() => vi.advanceTimersByTime(1000));
  expect(result.current).toBe(false);
});

it("a blip shorter than ms never shows", () => {
  const { result, rerender } = renderHook(({ a }) => useHeldFor(a, 2000), { initialProps: { a: false } });
  rerender({ a: true });
  act(() => vi.advanceTimersByTime(200));
  rerender({ a: false });
  act(() => vi.advanceTimersByTime(5000));
  expect(result.current).toBe(false);
});
