import { describe, expect, it } from "vitest";
import { act, renderHook } from "@testing-library/react";

import { pagedReducer, usePagedFilters, usePagedRows, type Paged } from "./pagedFilters";

type F = { q: string };
const S = (page: number): Paged<F> => ({ q: "", page });

describe("pagedFilters page bounds invariant", () => {
  it("clamps non-positive, fractional, and non-finite page actions to >= 1", () => {
    for (const bad of [0, -1, -100, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      const next = pagedReducer(S(2), { type: "page", page: bad });
      expect(next.page).toBe(1);
    }
    expect(pagedReducer(S(1), { type: "page", page: 2.9 }).page).toBe(2);
    expect(pagedReducer(S(-1), { type: "clamp", pages: 5 }).page).toBe(1);
    expect(pagedReducer(S(Number.NaN), { type: "clamp", pages: 5 }).page).toBe(1);
  });

  it("never slices from the end of rows when page is non-positive", () => {
    const rows = [10, 20, 30, 40, 50];
    const { result } = renderHook(() => {
      const f = usePagedFilters<{ pageSize: number }>({ pageSize: 2 });
      return { f, ...usePagedRows(rows, f.pageSize, f) };
    });
    act(() => result.current.f.setPage(-1));
    expect(result.current.current).toBe(1);
    expect(result.current.shown).toEqual([10, 20]);
  });
});
