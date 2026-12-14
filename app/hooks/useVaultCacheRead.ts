"use client";

import {
  infiniteQueryOptions, useInfiniteQuery, useQuery, useQueryClient, type InfiniteData, type QueryClient,
} from "@tanstack/react-query";

import { vaultListsKey, vaultMediaKey } from "@/hooks/useVaultMedia";
import { type FanId } from "@/lib/fanId";
import { relay, type RelayContext, type VaultMedia, type VaultMediaAi, type VaultMediaResp } from "@/lib/relay";
import { readWithRid, type RidSink } from "@/lib/sendPerf";
import { invalidateVaultQueries } from "@/lib/vaultInvalidation";
import { withinMs } from "@/lib/withinMs";
import { asBackground, useYieldOnOpen } from "@/lib/yieldOnOpen";

const PAGE = 40;
const NO_TAGS: readonly string[] = [];

export interface OfFolderMirror {
  id: FanId;
  name: string;
  type: string;
  photosCount: number;
  videosCount: number;
  gifsCount: number;
  audiosCount: number;
  hasMedia: boolean;
  mediaCount: number;
  builtin: boolean;
}

export function ofFoldersMirrorKey(accountId: string | null) {
  return ["vault-of-folders-mirror", accountId] as const;
}

export function useOfFoldersMirror(accountId: string | null, enabled = true, aiMedia = false) {
  return useQuery<{ list: OfFolderMirror[] }>({
    queryKey: aiMedia ? [...ofFoldersMirrorKey(accountId), "ai"] : ofFoldersMirrorKey(accountId),
    enabled: enabled && !!accountId,
    queryFn: () =>
      relay.get(`/admin/vault-ai/of-folders?account_id=${encodeURIComponent(accountId!)}${aiMedia ? "&ai_media=1" : ""}`),
    staleTime: 60_000,
  });
}

export async function searchOf(
  accountId: string,
  query: string,
  signal?: AbortSignal,
): Promise<{ ids: number[]; count: number; source: string }> {
  return relay.post(`/admin/vault-ai/search-of`, { account_id: accountId, query }, { accountId }, signal);
}

export const OF_SEARCH_MS = 60_000;

export interface OfSearch {
  searching: boolean;
  failed: boolean;
  retry: () => void;
}

export const OF_SEARCH_MIN_CHARS = 3;

export function ofSearchEnabled(accountId: string | null, query: string, enabled: boolean): boolean {
  return enabled && !!accountId && query.trim().length >= OF_SEARCH_MIN_CHARS;
}

export function useOfSearch(accountId: string | null, query: string, enabled: boolean): OfSearch {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["vault-search-of", accountId, query] as const,
    queryFn: async ({ signal }) => {
      const until = Date.now() + OF_SEARCH_MS;
      const r = await withinMs(OF_SEARCH_MS, signal, (sig) => searchOf(accountId as string, query, sig));
      await withinMs(Math.max(0, until - Date.now()), signal,
        () => qc.invalidateQueries({ queryKey: mirrorItemsKey(accountId) })).catch(() => {});
      return r;
    },
    enabled: ofSearchEnabled(accountId, query, enabled),
    staleTime: (query) => (query.state.data?.source === "of_partial" ? 0 : 10 * 60 * 1000),
    gcTime: 10 * 60 * 1000,
    retry: false,
    refetchOnWindowFocus: false,
  });
  return { searching: q.isFetching, failed: q.isError && !q.isFetching, retry: () => { void q.refetch(); } };
}

export interface VaultCacheSummary {
  account_id: string;
  count: number;
  running: boolean;
  // Missing => false: a partial mirror must not switch the picker to the DB path.
  complete?: boolean;
  last_run: { id: number; status: string; total_seen: number | null; finished_at: string | null } | null;
}

export function cacheSummaryKey(accountId: string | null) {
  return ["vault-cache-summary", accountId] as const;
}

export function useVaultCacheSummary(accountId: string | null, onRead?: RidSink) {
  return useQuery<VaultCacheSummary>({
    queryKey: cacheSummaryKey(accountId),
    enabled: !!accountId,
    queryFn: () => {
      const path = `/admin/vault-ai/cache/summary?account_id=${encodeURIComponent(accountId!)}`;
      const ctx: RelayContext = { rid: undefined };
      return readWithRid(onRead, ctx, () => relay.get<VaultCacheSummary>(path, ctx));
    },
    // eslint-disable-next-line local/no-fixed-polling -- stops when the job ends
    refetchInterval: (q) => (q.state.data?.running ? 1500 : false),
    staleTime: 10_000,
  });
}

export interface MirrorItemsOpts {
  accountId: string | null;
  type?: string;
  query?: string;
  sort?: "newest" | "oldest";
  internalFolderId?: number | null;
  ofFolderId?: FanId | null;
  tags?: readonly string[];
  aiMedia?: boolean;
  enabled?: boolean;
  onRead?: RidSink;
}

export interface MirrorResp {
  list: VaultMedia[];
  hasMore: boolean;
  source: string;
}

export function mirrorItemsKey(accountId: string | null) {
  return ["vault-mirror-items", accountId] as const;
}

export function applyVaultItemEdit(qc: QueryClient, accountId: string, id: number, fields: VaultMediaAi) {
  for (const queryKey of [mirrorItemsKey(accountId), vaultMediaKey(accountId)]) {
    qc.setQueriesData<InfiniteData<VaultMediaResp>>({ queryKey }, (data) => {
      if (!data?.pages?.some((page) => page.list?.some((m) => m.id === id))) return data;
      return { ...data, pages: data.pages.map((page) => ({
        ...page, list: page.list.map((m) => m.id === id ? { ...m, _ai: { ...m._ai, ...fields } } : m),
      })) };
    });
  }
  void qc.invalidateQueries({ queryKey: mirrorItemsKey(accountId) });
  void qc.invalidateQueries({ queryKey: [...ofFoldersMirrorKey(accountId), "ai"] });
}

/** The one key, pager and fetcher for a mirror listing view: useMirrorItems'
 *  and a background Vault warm both take them from here. */
export function mirrorItemsQuery(
  opts: Omit<MirrorItemsOpts, "enabled">,
  { priority }: { priority?: "background" } = {},
) {
  const {
    accountId, type = "all", query = "", sort = "newest",
    internalFolderId = null, ofFolderId = null, tags = NO_TAGS, aiMedia = false,
  } = opts;
  const q = query.trim();
  const queryKey = [...mirrorItemsKey(accountId), type, sort, q, internalFolderId, ofFolderId, tags.join("\n"),
    ...(aiMedia ? ["ai"] : [])];
  return infiniteQueryOptions({
    queryKey,
    initialPageParam: 0,
    getNextPageParam: (last: MirrorResp, all: MirrorResp[]) => (last.hasMore ? all.length * PAGE : undefined),
    queryFn: async ({ pageParam, signal }) => {
      const p = new URLSearchParams();
      p.set("account_id", accountId!);
      p.set("type", type);
      p.set("sort", sort);
      p.set("limit", String(PAGE));
      p.set("offset", String(pageParam ?? 0));
      if (q) p.set("query", q);
      if (internalFolderId != null) p.set("internal_folder_id", String(internalFolderId));
      if (ofFolderId != null) p.set("of_folder_id", String(ofFolderId));
      for (const t of tags) p.append("tags", t);
      if (aiMedia) p.set("ai_media", "1");
      const ctx: RelayContext = { priority, rid: undefined };
      const get = () => relay.get<MirrorResp>(`/admin/vault-ai/items?${p.toString()}`, ctx, signal);
      if (priority === "background") return asBackground(queryKey, get);
      return readWithRid(opts.onRead, ctx, get);
    },
    staleTime: 30_000,
  });
}

export function useMirrorItems(opts: MirrorItemsOpts) {
  const { accountId, enabled = true } = opts;
  const qc = useQueryClient();
  const options = mirrorItemsQuery(opts);
  const queryEnabled = enabled && !!accountId;
  const inf = useInfiniteQuery({
    ...options,
    enabled: queryEnabled,
  });
  useYieldOnOpen(qc, options.queryKey, queryEnabled, inf.refetch);
  const items: VaultMedia[] = (inf.data?.pages ?? []).flatMap((p) => p.list ?? []);
  return {
    items,
    hasMore: !!inf.hasNextPage,
    isLoading: inf.isLoading,
    isFetching: inf.isFetching,
    isFetchingNextPage: inf.isFetchingNextPage,
    error: inf.error,
    loadMore: () => {
      // Not isFetching: a background refetch of page 1 also flips it and would swallow the scroll trigger.
      if (inf.hasNextPage && !inf.isFetchingNextPage) inf.fetchNextPage();
    },
    refetch: () => inf.refetch(),
  };
}

// Prefix keys from the hooks' factories: an invalidation of ["vault"] looks like it covers ["vault-media", ...] and matches nothing.
export function vaultGridKeys(accountId: string | null): readonly (readonly unknown[])[] {
  return [
    vaultMediaKey(accountId),
    vaultListsKey(accountId),
    mirrorItemsKey(accountId),
    cacheSummaryKey(accountId),
    ofFoldersMirrorKey(accountId),
  ];
}

export function invalidateVaultGrid(qc: QueryClient, accountId: string | null): Promise<void> {
  const refetched = vaultGridKeys(accountId).map((queryKey) => invalidateVaultQueries(qc, { queryKey }));
  return Promise.all(refetched).then(() => undefined);
}
