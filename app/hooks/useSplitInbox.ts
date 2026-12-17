"use client";


import { useCallback, useMemo } from "react";
import { useMutation, useQueries, useQuery, useQueryClient, type QueryClient, type UseQueryResult } from "@tanstack/react-query";

import { cellMode } from "@/lib/cellFlag";
import { cellScopeToken, firstPageFlight, loadCellMap } from "@/lib/cellMap";
import { mergeSplitConfigs, relayErrorKey, writeByCell, type FailedCell } from "@/lib/cellWrites";
import { relay, RelayError } from "@/lib/relay";
import {
  BUNDLE_JOIN_WAIT_MS, bundleSplitInbox, readSplitInbox, splitInboxKey, splitInboxQueryOptions, type SplitInboxConfig, type SplitInboxEdits, type SplitInboxResponse,
  type SplitRead,
} from "@/lib/splitInbox";

export type SplitReadState = SplitRead & { fetching: boolean; failed: boolean };

export class SplitInboxWriteError extends Error {
  constructor(
    readonly failed: FailedCell[],
    readonly saved: string[],
    readonly defaultOutcome: "not_requested" | "not_attempted" | { error: unknown },
  ) {
    super(!failed.length ? "Could not save default settings."
      : saved.length ? "Some Creator settings could not be saved." : "Could not save Creator settings.");
  }
}

export function isSplitInboxStaleGroup(error: unknown): boolean {
  if (error instanceof SplitInboxWriteError) {
    return error.failed.some(({ error }) => relayErrorKey(error) === "split_inbox_stale_group");
  }
  return error instanceof RelayError && error.status === 409;
}

function readOf(r: UseQueryResult<SplitInboxResponse>): SplitReadState {
  const myGroup = r.data?.my_group ?? null;
  const state = { myGroup, fetching: r.isFetching, failed: r.isError };
  const config = r.data?.config;
  if (config) return { status: "success", config, ...state };
  return { status: r.isError ? "error" : "pending", ...state };
}

function configOfSplit(data: SplitInboxResponse | undefined): SplitInboxConfig | null {
  const config = data?.config;
  return config && typeof config.group_count === "number" ? config : null;
}

export function useSplitInboxConfig(accountId: string | null, enabled = true): SplitInboxConfig | null {
  const q = useQuery({
    ...splitInboxQueryOptions(accountId),
    enabled: enabled && accountId !== null,
  });
  return configOfSplit(q.data);
}

export function useCachedSplitInboxConfig(accountId: string | null): SplitInboxConfig | null {
  const q = useQuery({
    ...splitInboxQueryOptions(accountId),
    enabled: false,
  });
  return configOfSplit(q.data);
}

export function useSplitInboxConfigs(
  accountIds: readonly string[], { enabled = true }: { enabled?: boolean } = {},
): ReadonlyMap<string, SplitInboxConfig> {
  const idsKey = useMemo(() => [...new Set(accountIds)].sort().join("\0"), [accountIds]);
  const ids = useMemo(() => (idsKey ? idsKey.split("\0") : []), [idsKey]);
  const queries = useMemo(
    () => ids.map((id) => (enabled ? splitInboxQueryOptions(id) : { ...splitInboxQueryOptions(id), enabled: false })),
    [ids, enabled],
  );
  const combine = useCallback(
    (results: UseQueryResult<SplitInboxResponse>[]): ReadonlyMap<string, SplitInboxConfig> => {
      const m = new Map<string, SplitInboxConfig>();
      results.forEach((r, i) => {
        const cfg = configOfSplit(r.data);
        if (cfg) m.set(ids[i], cfg);
      });
      return m;
    },
    [ids],
  );
  return useQueries({ queries, combine });
}

type Saved = { configs: Record<string, SplitInboxConfig> };

async function saveAcrossCells(edits: SplitInboxEdits): Promise<Saved> {
  const m = await loadCellMap();
  const results = await writeByCell(m, edits.account_ids, (cell, accountIds) => relay.patch<Saved>(
    "/admin/split-inbox", { ...edits, account_ids: accountIds, as_default: false }, { cellId: cell }));
  const failed = results.flatMap((r) => (r.ok ? [] : [r]));
  const configs = mergeSplitConfigs(results);
  const saved = Object.keys(configs);
  if (failed.length) throw new SplitInboxWriteError(failed, saved, edits.as_default ? "not_attempted" : "not_requested");
  if (edits.as_default) {
    try {
      await relay.put("/admin/split-inbox/default", { configs });
    } catch (error) {
      throw new SplitInboxWriteError([], saved, { error });
    }
  }
  return { configs };
}

async function joinInboxBundle(qc: QueryClient, accountId: string, signal: AbortSignal): Promise<SplitInboxResponse> {
  const cached = () => qc.getQueryData<SplitInboxResponse>(splitInboxKey(accountId));
  if (cached() === undefined) {
    const token = cellScopeToken();
    const flight = await firstPageFlight(accountId, BUNDLE_JOIN_WAIT_MS, signal);
    const joined = bundleSplitInbox(flight, accountId) ?? (token === null || cellScopeToken() === token ? cached() : undefined);
    if (joined) return joined;
  }
  signal.throwIfAborted();
  return readSplitInbox(accountId);
}

export function useSplitInboxes(accountIds: readonly string[], { refetchOnMount }: { refetchOnMount?: "always" } = {}) {
  const qc = useQueryClient();
  const combine = useCallback(
    (results: UseQueryResult<SplitInboxResponse>[]): ReadonlyMap<string, SplitReadState> =>
      new Map(results.map((r, i) => [accountIds[i], readOf(r)])),
    [accountIds],
  );
  const splits = useQueries({
    queries: accountIds.map((id) => ({
      ...splitInboxQueryOptions(id),
      ...(refetchOnMount && { refetchOnMount }),
      ...(cellMode() && { queryFn: ({ signal }: { signal: AbortSignal }) => joinInboxBundle(qc, id, signal) }),
    })),
    combine,
  });
  const save = useMutation<Saved, Error, SplitInboxEdits>({
    mutationFn: (edits) => (cellMode() ? saveAcrossCells(edits) : relay.patch("/admin/split-inbox", edits)),
    onSettled: (_d, _e, edits) =>
      Promise.all(edits.account_ids.map((id) => qc.invalidateQueries({ queryKey: splitInboxKey(id) }))),
  });
  return { splits, save };
}
