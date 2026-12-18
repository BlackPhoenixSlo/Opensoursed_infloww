import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { mirrorQuery } from "./ofMirrorData";
import { useRevalidate, VAULT_LISTS } from "./ofMirrorDataQueries";
import { relay } from "./relay";

const fixture = (name: string) => JSON.parse(readFileSync(resolve(__dirname, `__fixtures__/of/vault-${name}.json`), "utf8"));
const CACHED = fixture("lists");
const FRESH = { ...CACHED, sort: "name", list: CACHED.list.map((l: { name: string }, i: number) => (i === 0 ? { ...l, name: "Renamed" } : l)) };
const DIALOG = "/api/of/v2/vault/media?limit=24";
const MEDIA = fixture("media-all");

let client: QueryClient;
let get: MockInstance;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const useRead = (path: string | null) => {
  const r = useQuery(mirrorQuery("1", path, true));
  useRevalidate("1", path, r);
  return r;
};
const isRevalidate = (c: unknown[]) => typeof c[0] === "string" && c[0].includes("revalidate=1");
const refreshes = () => get.mock.calls.filter((c) => isRevalidate(c) || !!(c[3] as { refresh?: boolean } | undefined)?.refresh);

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  get = vi.spyOn(relay, "get").mockImplementation(async (path: string) =>
    path.startsWith(VAULT_LISTS) ? (path.includes("revalidate=1") ? FRESH : CACHED) : MEDIA,
  );
});
afterEach(() => {
  cleanup();
  get.mockRestore();
});

describe("useRevalidate", () => {
  it("the folder list: the cached answer first, then one revalidate=1 read (never refresh=1), whose answer replaces it", async () => {
    const { result, rerender } = renderHook(() => useRead(VAULT_LISTS), { wrapper });
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(get.mock.calls[0]).toEqual([VAULT_LISTS, { accountId: "1" }]);
    await waitFor(() => expect(result.current.data).toEqual(FRESH));
    expect(get.mock.calls[1]).toEqual([`${VAULT_LISTS}&revalidate=1`, { accountId: "1" }]);
    expect(get.mock.calls.some((c) => (c[3] as { refresh?: boolean } | undefined)?.refresh)).toBe(false);
    for (let i = 0; i < 5; i++) rerender();
    await new Promise((r) => setTimeout(r, 20));
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("each open rechecks once more; a failed recheck keeps the cached answer", async () => {
    const first = renderHook(() => useRead(VAULT_LISTS), { wrapper });
    await waitFor(() => expect(refreshes()).toHaveLength(1));
    first.unmount();
    get.mockImplementation(async (p: string) => {
      if (p.includes("revalidate=1")) throw new Error("OF is down");
      return CACHED;
    });
    client.setQueryData(mirrorQuery("1", VAULT_LISTS, true).queryKey, CACHED);
    const again = renderHook(() => useRead(VAULT_LISTS), { wrapper });
    await waitFor(() => expect(refreshes()).toHaveLength(2));
    await new Promise((r) => setTimeout(r, 20));
    expect(again.result.current.data).toEqual(CACHED);
  });

  it("a folder write's refetch landing while the recheck is out wins: the older recheck does not overwrite it", async () => {
    let answer!: (v: unknown) => void;
    get.mockImplementation((p: string) =>
      p.includes("revalidate=1") ? new Promise((r) => { answer = r; }) : Promise.resolve(CACHED));
    renderHook(() => useRead(VAULT_LISTS), { wrapper });
    await waitFor(() => expect(refreshes()).toHaveLength(1));
    const WRITTEN = { ...CACHED, list: [...CACHED.list, { id: 9, name: "New folder" }] };
    client.setQueryData(mirrorQuery("1", VAULT_LISTS, true).queryKey, WRITTEN);
    answer(FRESH);
    await new Promise((r) => setTimeout(r, 20));
    expect(client.getQueryData(mirrorQuery("1", VAULT_LISTS, true).queryKey)).toEqual(WRITTEN);
  });

  it("a vault dialog's first 24: cached, then one revalidate=1 recheck; none for no path or before the cached answer", async () => {
    const { result } = renderHook(() => useRead(DIALOG), { wrapper });
    await waitFor(() => expect(refreshes()).toEqual([[`${DIALOG}&revalidate=1`, { accountId: "1" }]]));
    expect(get.mock.calls[0]).toEqual([DIALOG, { accountId: "1" }]);
    expect(result.current.data).toEqual(MEDIA);
    renderHook(() => useRead(null), { wrapper });
    get.mockImplementation(() => new Promise(() => {}));
    renderHook(() => useRead(`${DIALOG}&type=video`), { wrapper });
    await new Promise((r) => setTimeout(r, 20));
    expect(refreshes()).toHaveLength(1);
  });
});
