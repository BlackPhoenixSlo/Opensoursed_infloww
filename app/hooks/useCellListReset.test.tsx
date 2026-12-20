import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { keepPreviousData, QueryClient, QueryClientProvider, useInfiniteQuery } from "@tanstack/react-query";

import { useCellListReset } from "@/hooks/useCellListReset";

type Page = { rows: number[]; next: string | null; reset?: true };

afterEach(cleanup);

function setup(answer: (param: string | null) => Page | Promise<Page>, placeholder = false) {
  const asked: (string | null)[] = [];
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  const hook = renderHook(() => {
    const queryKey = ["list"];
    const q = useInfiniteQuery<Page>({
      queryKey,
      initialPageParam: null,
      getNextPageParam: (p) => p.next ?? undefined,
      queryFn: ({ pageParam }) => {
        asked.push(pageParam as string | null);
        return Promise.resolve(answer(pageParam as string | null));
      },
      ...(placeholder ? { placeholderData: keepPreviousData } : {}),
    });
    return { q, restart: useCellListReset(queryKey, q.data?.pages) };
  }, { wrapper });
  return { hook, asked, qc };
}

describe("useCellListReset", () => {
  it("a reset page restarts the list from page 1", async () => {
    let resets = 1;
    const { hook, asked } = setup((p) => (p === null ? { rows: [1], next: "c1" } : resets-- > 0 ? { rows: [], next: null, reset: true } : { rows: [2], next: null }));
    await waitFor(() => expect(hook.result.current.q.data?.pages).toHaveLength(1));
    await act(() => hook.result.current.q.fetchNextPage());
    await waitFor(() => expect(asked).toEqual([null, "c1", null]));
    await waitFor(() => expect(hook.result.current.q.data?.pages).toEqual([{ rows: [1], next: "c1" }]));
  });

  it("restart drops every page and reads from a clean cursor", async () => {
    const { hook, asked } = setup((p) => (p === null ? { rows: [1], next: "c1" } : { rows: [2], next: null }));
    await waitFor(() => expect(hook.result.current.q.data?.pages).toHaveLength(1));
    await act(() => hook.result.current.q.fetchNextPage());
    await waitFor(() => expect(hook.result.current.q.data?.pages).toHaveLength(2));
    act(() => hook.result.current.restart());
    await waitFor(() => expect(hook.result.current.q.data?.pages).toHaveLength(1));
    expect(asked).toEqual([null, "c1", null]);
  });

  it("with placeholder data a reset page resets once, not on every render", async () => {
    let release!: (p: Page) => void;
    let fresh = 0;
    const { hook, asked, qc } = setup((p) => {
      if (p !== null) return { rows: [], next: null, reset: true };
      return fresh++ === 0 ? { rows: [1], next: "c1" } : new Promise<Page>((ok) => { release = ok; });
    }, true);
    const resets = vi.spyOn(qc, "resetQueries");
    await waitFor(() => expect(hook.result.current.q.data?.pages).toHaveLength(1));
    await act(() => hook.result.current.q.fetchNextPage());
    await waitFor(() => expect(asked).toEqual([null, "c1", null]));
    for (let i = 0; i < 5; i++) hook.rerender();
    act(() => release({ rows: [1], next: null }));
    await waitFor(() => expect(hook.result.current.q.data?.pages).toEqual([{ rows: [1], next: null }]));
    for (let i = 0; i < 5; i++) hook.rerender();
    expect(resets).toHaveBeenCalledTimes(1);
    expect(asked).toEqual([null, "c1", null]);
  });
});
