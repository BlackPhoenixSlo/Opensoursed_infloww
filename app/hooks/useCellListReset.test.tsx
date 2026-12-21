import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { keepPreviousData, QueryClient, QueryClientProvider, useInfiniteQuery } from "@tanstack/react-query";

import { useCellListReset } from "@/hooks/useCellListReset";
import { usePaidMessages } from "@/hooks/usePaidMessages";
import { useTipsList } from "@/hooks/useTipsList";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { pagedAcrossCells } from "@/lib/cellReads";

vi.mock("@/lib/cellReads", async (original) => ({
  ...(await original<typeof import("@/lib/cellReads")>()),
  pagedAcrossCells: vi.fn(),
}));

type Page = { rows: number[]; next: string | null; reset?: true };

afterEach(() => {
  cleanup();
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  vi.mocked(pagedAcrossCells).mockReset();
});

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

  it("restart while a later page is loading: the late page answering first never lands", async () => {
    let late!: (p: Page) => void;
    let fresh!: (p: Page) => void;
    let first = 0;
    const { hook, asked } = setup((p) => {
      if (p !== null) return new Promise<Page>((ok) => { late = ok; });
      return first++ === 0 ? { rows: [1], next: "c1" } : new Promise<Page>((ok) => { fresh = ok; });
    }, true);
    await waitFor(() => expect(hook.result.current.q.data?.pages).toHaveLength(1));
    void hook.result.current.q.fetchNextPage();
    await waitFor(() => expect(asked).toEqual([null, "c1"]));
    act(() => hook.result.current.restart());
    await waitFor(() => expect(asked).toEqual([null, "c1", null]));
    await act(async () => late({ rows: [2], next: null }));
    await act(async () => fresh({ rows: [9], next: "c9" }));
    await waitFor(() => expect(hook.result.current.q.data?.pages).toEqual([{ rows: [9], next: "c9" }]));
    expect(hook.result.current.q.hasNextPage).toBe(true);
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

  it.each<[string, () => { data?: { pages: unknown[] }; fetchNextPage: () => Promise<unknown>; restart: () => void }]>([
    ["tips", () => useTipsList({ from: "2026-12-01", to: "2026-12-02" })],
    ["paid messages", () => usePaidMessages({ from: "2026-12-01", to: "2026-12-02" })],
  ])("Cell mode %s: restart aborts the page still loading", async (_n, use) => {
    document.head.append(Object.assign(document.createElement("meta"), { name: "oi-cells" }));
    resetCellFlagForTests();
    const signals: (AbortSignal | undefined)[] = [];
    vi.mocked(pagedAcrossCells).mockImplementation(async (_r, _s, _q, cursor, signal) => {
      signals.push(signal);
      return cursor ? new Promise(() => {}) : { rows: [], next: { token: "t", positions: {}, last: null, failed: [], held: {} } };
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const hook = renderHook(use, { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
    await waitFor(() => expect(hook.result.current.data?.pages).toHaveLength(1));
    void hook.result.current.fetchNextPage();
    await waitFor(() => expect(signals).toHaveLength(2));
    act(() => hook.result.current.restart());
    expect(signals[1]?.aborted).toBe(true);
  });
});
