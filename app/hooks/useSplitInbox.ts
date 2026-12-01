"use client";


import { useCallback } from "react";
import { useMutation, useQueries, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { cellMode } from "@/lib/cellFlag";
import { loadCellMap } from "@/lib/cellMap";
import { CellWriteError, mergeSplitConfigs, writeByCell } from "@/lib/cellWrites";
import { relay, RelayError } from "@/lib/relay";
import {
  splitInboxKey, splitInboxQueryOptions, type SplitInboxConfig, type SplitInboxEdits, type SplitInboxResponse,
  type SplitRead,
} from "@/lib/splitInbox";

export type SplitReadState = SplitRead & { fetching: boolean; failed: boolean };

function readOf(r: UseQueryResult<SplitInboxResponse>): SplitReadState {
  const myGroup = r.data?.my_group ?? null;
  const state = { myGroup, fetching: r.isFetching, failed: r.isError };
  const config = r.data?.config;
  if (config) return { status: "success", config, ...state };
  return { status: r.isError ? "error" : "pending", ...state };
}

type Saved = { configs: Record<string, SplitInboxConfig> };

async function saveAcrossCells(edits: SplitInboxEdits): Promise<Saved> {
  const m = await loadCellMap();
  const results = await writeByCell(m, edits.account_ids, (cell, accountIds) => relay.patch<Saved>(
    "/admin/split-inbox", { ...edits, account_ids: accountIds, as_default: false }, { cellId: cell }));
  const failed = results.flatMap((r) => (r.ok ? [] : [r]));
  const stale = failed.find((r) => r.error instanceof RelayError && r.error.status === 409);
  if (stale) throw stale.error;
  if (failed.length) throw new CellWriteError(failed, failed[0].error);
  const configs = mergeSplitConfigs(results);
  if (edits.as_default) await relay.put("/admin/split-inbox/default", { configs });
  return { configs };
}

export function useSplitInboxes(accountIds: readonly string[], { refetchOnMount }: { refetchOnMount?: "always" } = {}) {
  const qc = useQueryClient();
  const combine = useCallback(
    (results: UseQueryResult<SplitInboxResponse>[]): ReadonlyMap<string, SplitReadState> =>
      new Map(results.map((r, i) => [accountIds[i], readOf(r)])),
    [accountIds],
  );
  const splits = useQueries({
    queries: accountIds.map((id) => ({ ...splitInboxQueryOptions(id), ...(refetchOnMount && { refetchOnMount }) })),
    combine,
  });
  const save = useMutation<Saved, Error, SplitInboxEdits>({
    mutationFn: (edits) => (cellMode() ? saveAcrossCells(edits) : relay.patch("/admin/split-inbox", edits)),
    onSettled: (_d, _e, edits) =>
      Promise.all(edits.account_ids.map((id) => qc.invalidateQueries({ queryKey: splitInboxKey(id) }))),
  });
  return { splits, save };
}
