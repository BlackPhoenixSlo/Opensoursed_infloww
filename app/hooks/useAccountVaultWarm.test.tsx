import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";

const { relayGet, perfLog, role } = vi.hoisted(() => ({ relayGet: vi.fn(), perfLog: vi.fn(), role: { chatterOnly: false } }));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: relayGet, post: vi.fn() },
}));
vi.mock("@/lib/session", async (orig) => ({
  ...(await orig<typeof import("@/lib/session")>()),
  isChatterOnly: () => role.chatterOnly,
}));
vi.mock("@/lib/perfLog", async (orig) => ({
  ...(await orig<typeof import("@/lib/perfLog")>()),
  perfLog,
  perfDelivered: (...a: unknown[]) => perfLog(...a),
  perfError: (...a: unknown[]) => perfLog(...a),
}));

import { fetchSort, initialFilters } from "@/components/chat/vaultPickerFilters";
import { prefetchAccountVault } from "@/hooks/accountVaultPrefetch";
import { useAccountVaultWarm } from "@/hooks/useAccountVaultWarm";
import { mirrorItemsQuery } from "@/hooks/useVaultCache";
import { useVaultMedia, vaultMediaQuery } from "@/hooks/useVaultMedia";
import { makeTestQueryClient } from "@/test-utils";

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) =>
  <QueryClientProvider client={client}>{children}</QueryClientProvider>;

const { type, listId, sort, query } = initialFilters;
const pickerLiveKey = (accountId: string) =>
  vaultMediaQuery({ accountId, type, listId, sort: fetchSort(sort), query }).queryKey;
const pickerMirrorKey = (accountId: string) =>
  mirrorItemsQuery({ accountId, type, query, sort: fetchSort(sort), ofFolderId: listId }).queryKey;

let summary: { count: number; complete: boolean } = { count: 0, complete: false };
let restricted = false;
let liveHasMore = false;
function serve(path: string) {
  if (path.startsWith("/api/of/v2/vault/lists")) return Promise.resolve({ list: [], hasMore: false });
  if (path.startsWith("/admin/vault-ai/cache/summary")) return Promise.resolve(summary);
  if (path.startsWith("/chatter/me/folder-access")) return Promise.resolve({ restricted, folders: [] });
  if (path.startsWith("/api/of/v2/vault/media")) return Promise.resolve({ list: [{ id: 1, _thumb: "/t/1" }], hasMore: liveHasMore });
  if (path.startsWith("/admin/vault-ai/items")) return Promise.resolve({ list: [{ id: 2 }], hasMore: false, source: "mirror" });
  return Promise.resolve({});
}
const paths = () => relayGet.mock.calls.map(([p]) => p as string);
const mediaReads = () => paths().filter((p) =>
  p.startsWith("/api/of/v2/vault/media") || p.startsWith("/admin/vault-ai/items"));

beforeEach(() => {
  client = makeTestQueryClient();
  client.setDefaultOptions({
    ...client.getDefaultOptions(),
    queries: { ...client.getDefaultOptions().queries, gcTime: Infinity },
  });
  summary = { count: 0, complete: false };
  restricted = false;
  liveHasMore = false;
  relayGet.mockReset();
  relayGet.mockImplementation(serve);
  perfLog.mockReset();
  role.chatterOnly = false;
});
afterEach(() => { cleanup(); });

describe.each([
  { role: "owner", chatterOnly: false },
  { role: "chatter", chatterOnly: true },
])("prefetchAccountVault as $role", ({ chatterOnly }) => {
  it("warms the live key the picker reads when the mirror is incomplete", async () => {
    await prefetchAccountVault(client, "a", { chatterOnly });
    expect(client.getQueryData(pickerLiveKey("a"))).toBeDefined();
    expect(client.getQueryData(["vault-media", "a", "all", null])).toBeUndefined();
    expect(paths()).toContain("/admin/vault-ai/cache/summary?account_id=a");
    const ofReads = relayGet.mock.calls.filter(([p]) => (p as string).startsWith("/api/of/v2/vault/media"));
    for (const [, ctx] of ofReads) expect(ctx).toMatchObject({ accountId: "a", priority: "background" });
  });

  it("warms the mirror key the picker reads when the mirror is complete", async () => {
    summary = { count: 5, complete: true };
    await prefetchAccountVault(client, "a", { chatterOnly });
    expect(client.getQueryData(pickerMirrorKey("a"))).toBeDefined();
    expect(paths().filter((p) => p.startsWith("/api/of/v2/vault/media"))).toEqual([]);
  });

  it.each([false, true])("tags every relay read background (complete mirror: %s)", async (complete) => {
    summary = { count: 5, complete };
    await prefetchAccountVault(client, "a", { chatterOnly });
    expect(relayGet).toHaveBeenCalled();
    for (const [p, ctx] of relayGet.mock.calls) expect([p, ctx?.priority]).toEqual([p, "background"]);
  });

  it("emits no vault.media perf events", async () => {
    await prefetchAccountVault(client, "a", { chatterOnly });
    expect(perfLog.mock.calls.filter((c) => c.includes("vault.media"))).toEqual([]);
  });
});

describe("prefetchAccountVault for a restricted chatter", () => {
  it("reads no vault media, live or mirror", async () => {
    restricted = true;
    summary = { count: 5, complete: true };
    expect(await prefetchAccountVault(client, "a", { chatterOnly: true })).toEqual({ list: [], fetched: false });
    expect(mediaReads()).toEqual([]);
  });
});

describe("picker after a warm", () => {
  const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

  it("does not page a warmed live grid while the live listing is disabled", async () => {
    liveHasMore = true;
    await prefetchAccountVault(client, "a", { chatterOnly: false });
    relayGet.mockClear();
    renderHook(() => useVaultMedia({ accountId: "a", type, listId, sort: fetchSort(sort), query, enabled: false }), { wrapper });
    await flush();
    expect(paths()).toEqual([]);
  });

  it("re-reads at user priority when the picker opens during a background warm of its key", async () => {
    let release: () => void = () => {};
    relayGet.mockImplementation((p: string, ctx?: { priority?: string }, signal?: AbortSignal) =>
      p.startsWith("/api/of/v2/vault/media") && ctx?.priority === "background"
        ? new Promise((res, rej) => {
          release = () => res({ list: [], hasMore: false });
          signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError")));
        })
        : serve(p));
    void prefetchAccountVault(client, "a", { chatterOnly: false });
    await flush();
    const { result } = renderHook(
      () => useVaultMedia({ accountId: "a", type, listId, sort: fetchSort(sort), query }), { wrapper });
    await flush();
    await flush();
    release();
    await flush();
    const media = relayGet.mock.calls.filter(([p]) => (p as string).startsWith("/api/of/v2/vault/media"));
    expect(media.map(([, ctx]) => ctx?.priority)).toEqual(["background", undefined]);
    expect(perfLog.mock.calls.some((c) => c.includes("vault.media") && c.includes("requested"))).toBe(true);
    expect(result.current.items.map((m) => m.id)).toEqual([1]);
  });
});

describe("useAccountVaultWarm", () => {
  const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

  it.each([
    { after: 0, reads: 1 },
    { after: 5 * 60_000 - 1, reads: 1 },
    { after: 5 * 60_000, reads: 2 },
  ])("a re-warm $after ms after a success makes $reads summary read(s)", async ({ after, reads }) => {
    vi.useFakeTimers({ now: 0, toFake: ["Date"] });
    try {
      const { result } = renderHook(() => useAccountVaultWarm(), { wrapper });
      act(() => { result.current("a"); });
      await flush();
      vi.setSystemTime(after);
      client.removeQueries({ queryKey: ["vault-cache-summary", "a"] });
      act(() => { result.current("a"); });
      await flush();
      expect(paths().filter((p) => p.startsWith("/admin/vault-ai/cache/summary"))).toHaveLength(reads);
    } finally { vi.useRealTimers(); }
  });

  it.each([
    { later: false, reads: 0 },
    { later: true, reads: 1 },
  ])("a warm before chatter context loads, re-warmed as chatter $later, reads folder access $reads time(s)", async ({ later, reads }) => {
    const { result, rerender } = renderHook(() => useAccountVaultWarm(), { wrapper });
    act(() => { result.current("a"); });
    await flush();
    role.chatterOnly = later;
    rerender();
    act(() => { result.current("a"); });
    await flush();
    expect(paths().filter((p) => p.startsWith("/chatter/me/folder-access"))).toHaveLength(reads);
  });

  it("returns a warm that dedupes repeated hovers", async () => {
    const { result } = renderHook(() => useAccountVaultWarm(), { wrapper });
    act(() => { result.current("a"); result.current("a"); });
    await flush();
    act(() => { result.current("a"); });
    await flush();
    expect(mediaReads()).toHaveLength(1);
  });

  it("warms again after the vault cache is dropped", async () => {
    const { result } = renderHook(() => useAccountVaultWarm(), { wrapper });
    act(() => { result.current("a"); });
    await flush();
    client.removeQueries({ queryKey: ["vault-media", "a"] });
    act(() => { result.current("a"); });
    await flush();
    expect(mediaReads()).toHaveLength(2);
  });

  it("warms the mirror once it completes after a live warm", async () => {
    vi.useFakeTimers({ now: 0, toFake: ["Date"] });
    try {
      const { result } = renderHook(() => useAccountVaultWarm(), { wrapper });
      act(() => { result.current("a"); });
      await flush();
      summary = { count: 5, complete: true };
      client.removeQueries({ queryKey: ["vault-cache-summary", "a"] });
      vi.setSystemTime(5 * 60_000);
      act(() => { result.current("a"); });
      await flush();
      expect(client.getQueryData(pickerMirrorKey("a"))).toBeDefined();
    } finally { vi.useRealTimers(); }
  });

  it("retries a failed warm only after the backoff", async () => {
    vi.useFakeTimers({ now: 0, toFake: ["Date"] });
    try {
      relayGet.mockImplementation((p: string) => (p.startsWith("/api/of/v2/vault/media")
        ? Promise.reject(new Error("OF down")) : serve(p)));
      const { result } = renderHook(() => useAccountVaultWarm(), { wrapper });
      act(() => { result.current("a"); });
      await flush();
      act(() => { result.current("a"); });
      await flush();
      expect(mediaReads()).toHaveLength(1);
      vi.setSystemTime(60_000);
      act(() => { result.current("a"); });
      await flush();
      expect(mediaReads()).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });

  it("preloads tiles only on a thumbs warm that fetched", async () => {
    const made: string[] = [];
    vi.stubGlobal("Image", class { set src(v: string) { made.push(v); } });
    try {
      const { result } = renderHook(() => useAccountVaultWarm(), { wrapper });
      act(() => { result.current("a"); });
      await flush();
      expect(made).toEqual([]);
      act(() => { result.current("a", { thumbs: true }); });
      await flush();
      expect(made).toEqual([]);
      act(() => { result.current("b", { thumbs: true }); });
      await flush();
      expect(made).toEqual(["/t/1"]);
    } finally { vi.unstubAllGlobals(); }
  });
});
