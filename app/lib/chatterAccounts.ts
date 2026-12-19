import { replaceEqualDeep } from "@tanstack/react-query";
import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import { CHATTER_ACCOUNTS_PATH } from "@/lib/bootPaths";
import type { SeedRow } from "@/lib/creatorFreshness";
import { cellMode } from "@/lib/cellFlag";
import { currentCellMap, eachCellSettled, loadCellMap, noteCellLive } from "@/lib/cellMap";
import { dropInline, takeInline } from "@/lib/inlineBoot";
import { relay, RelayError } from "@/lib/relay";

const FALLBACK_TIMEOUT_MS = 5_000;

type ChatterAccountsQueryContext = {
  client?: {
    getQueryState: (k: readonly unknown[]) => { isInvalidated?: boolean } | undefined;
    getQueryData?: (k: readonly unknown[]) => ChatterFlatAccountDTO[] | undefined;
  };
  signal?: AbortSignal;
};

type SettledCell =
  | { cell: string; ok: true; value: ChatterFlatAccountDTO[] }
  | { cell: string; ok: false; error: unknown; late?: boolean };

function combineSignals(a?: AbortSignal, b?: AbortSignal): AbortSignal | undefined {
  if (!a) return b;
  if (!b) return a;
  return typeof AbortSignal.any === "function" ? AbortSignal.any([a, b]) : b;
}

const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

export function mergeChatterAccounts(
  parts: readonly SettledCell[],
  placedByCell: ReadonlyMap<string, ReadonlySet<string>>,
  platformById: ReadonlyMap<string, string>,
  prior?: readonly ChatterFlatAccountDTO[],
  controlFallback?: readonly ChatterFlatAccountDTO[],
): ChatterFlatAccountDTO[] {
  const seen = new Map<string, ChatterFlatAccountDTO>();
  const failedIds = new Set<string>();
  for (const part of parts) {
    const allowed = placedByCell.get(part.cell);
    if (part.ok) {
      for (const row of part.value) {
        if (allowed?.has(row.account_id) && !seen.has(row.account_id)) {
          if (row.cell_stale || row.role_unknown) {
            const { cell_stale: _drop, role_unknown: _dropRole, ...clean } = row;
            seen.set(row.account_id, clean);
          } else {
            seen.set(row.account_id, row);
          }
        }
      }
    } else if (allowed) {
      for (const id of allowed) failedIds.add(id);
    }
  }
  const priorById = new Map((prior ?? []).map((row) => [row.account_id, row]));
  const controlById = new Map((controlFallback ?? []).map((row) => [row.account_id, row]));
  for (const id of failedIds) {
    if (seen.has(id)) continue;
    const cached = priorById.get(id);
    if (cached) {
      seen.set(id, { ...cached, cell_stale: true });
      continue;
    }
    const ctl = controlById.get(id);
    if (ctl) {
      const platform = platformById.get(id);
      seen.set(id, { ...ctl, ...(platform ? { platform } : {}), freshness: undefined, cell_stale: true, role_unknown: true });
    }
  }
  return [...seen.values()].sort((a, b) =>
    cmp(a.owner_username.toLowerCase(), b.owner_username.toLowerCase())
    || cmp((a.nickname || a.account_id).toLowerCase(), (b.nickname || b.account_id).toLowerCase()));
}

async function fetchControl(ctx?: ChatterAccountsQueryContext, timeoutMs?: number): Promise<ChatterFlatAccountDTO[]> {
  const isInvalidated = () => ctx?.client?.getQueryState(chatterAccountsQuery.queryKey)?.isInvalidated === true;
  if (isInvalidated()) dropInline(CHATTER_ACCOUNTS_PATH);
  const inline = isInvalidated() ? null : takeInline(CHATTER_ACCOUNTS_PATH);
  const fromInline = inline ? await inline : null;
  const timeout = timeoutMs !== undefined && typeof AbortSignal.timeout === "function"
    ? AbortSignal.timeout(timeoutMs) : undefined;
  const signal = combineSignals(ctx?.signal, timeout);
  const r = (isInvalidated() ? null : fromInline) ?? (await fetch(CHATTER_ACCOUNTS_PATH, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    ...(signal ? { signal } : {}),
  }));
  // Throw, not []: a failed read is no answer, and the cache keeps the last list (useAccessChangeNotices diffs refetches).
  if (!r.ok) {
    if (r.status === 401 || r.status === 403) throw new RelayError(r.status, `/chatter/me/accounts ${r.status}`);
    throw new Error(`/chatter/me/accounts ${r.status}`);
  }
  return (await r.json()) as ChatterFlatAccountDTO[];
}

export type ChatterAccountsResult = ChatterFlatAccountDTO[] & { partial?: boolean };

function tagActor(rows: ChatterFlatAccountDTO[], actor: string, partial = false): ChatterAccountsResult {
  const tagged: ChatterAccountsResult = rows.map((row) => ({ ...row, cell_actor: actor }));
  if (partial) Object.defineProperty(tagged, "partial", { value: true, enumerable: false });
  return tagged;
}

function hasMissingFailed(
  rows: readonly ChatterFlatAccountDTO[],
  accounts: readonly { account_id: string; cell: string }[],
  failedCells: ReadonlySet<string>,
): boolean {
  const ids = new Set(rows.map((r) => r.account_id));
  return accounts.some((a) => failedCells.has(a.cell) && !ids.has(a.account_id));
}

function assertMapUnchanged(expected: { actor: string; grant_gen: number; placement_gen: number | null }): void {
  const latest = currentCellMap();
  if (latest && (latest.actor !== expected.actor
    || latest.grant_gen !== expected.grant_gen
    || latest.placement_gen !== expected.placement_gen)) {
    throw new Error("Cell map changed during read");
  }
}

function shareChatterAccounts(prev: unknown, next: unknown): unknown {
  const prevPartial = !!(prev as ChatterAccountsResult | undefined)?.partial;
  const nextPartial = !!(next as ChatterAccountsResult | undefined)?.partial;
  const shared = replaceEqualDeep(prev, next);
  if (shared === prev && prevPartial === nextPartial) return prev;
  if (Array.isArray(shared)) {
    const out: ChatterAccountsResult = shared === prev ? [...shared] : shared;
    if (nextPartial) Object.defineProperty(out, "partial", { value: true, enumerable: false });
    return out;
  }
  return shared;
}

export const chatterAccountsQuery = {
  queryKey: ["chatter", "self", "accounts"] as const,
  structuralSharing: shareChatterAccounts,
  queryFn: async (ctx?: ChatterAccountsQueryContext): Promise<ChatterAccountsResult> => {
    if (!cellMode()) return fetchControl(ctx);
    const initialMap = await loadCellMap();
    if (!initialMap.accounts.length) return [];

    const results = await eachCellSettled(
      (cell, cellSignal) => relay.get<ChatterFlatAccountDTO[]>(
        CHATTER_ACCOUNTS_PATH, { cellId: cell }, combineSignals(ctx?.signal, cellSignal),
      ),
      { exclude: true },
    );
    ctx?.signal?.throwIfAborted();
    const failed = results.filter((r) => !r.ok);
    const authError = failed.find((r) => r.error instanceof RelayError && (r.error.status === 401 || r.error.status === 403));
    if (authError) throw authError.error;
    for (const f of failed) {
      if (f.late) noteCellLive(f.cell, false);
    }

    const activeMap = currentCellMap() ?? initialMap;
    const placedByCell = new Map<string, Set<string>>();
    const platformById = new Map<string, string>();
    const placedIds = new Set<string>();
    for (const a of activeMap.accounts) {
      let ids = placedByCell.get(a.cell);
      if (!ids) placedByCell.set(a.cell, (ids = new Set()));
      ids.add(a.account_id);
      placedIds.add(a.account_id);
      platformById.set(a.account_id, a.platform);
    }

    if (!failed.length) return tagActor(mergeChatterAccounts(results, placedByCell, platformById), activeMap.actor);

    const rawPrior = ctx?.client?.getQueryData?.(chatterAccountsQuery.queryKey);
    const sameActor = rawPrior !== undefined
      && rawPrior.every((row) => row.cell_actor === undefined || row.cell_actor === activeMap.actor);
    const hasRevoked = sameActor && rawPrior.some((row) => !placedIds.has(row.account_id));
    const validPrior = sameActor ? rawPrior.filter((row) => placedIds.has(row.account_id)) : undefined;

    const failedCells = new Set(failed.map((f) => f.cell));
    const finalize = (merged: ChatterFlatAccountDTO[]) =>
      tagActor(merged, activeMap.actor, hasMissingFailed(merged, activeMap.accounts, failedCells));

    if (failed.length === results.length) {
      if (validPrior !== undefined && !hasRevoked) throw failed[0].error;
      if (validPrior !== undefined) {
        const missing = [...placedIds].some((id) => !validPrior.some((r) => r.account_id === id));
        let controlFallback: ChatterFlatAccountDTO[] | undefined;
        if (missing) {
          try {
            controlFallback = await fetchControl(ctx, FALLBACK_TIMEOUT_MS);
          } catch (err) {
            if (ctx?.signal?.aborted) throw err;
            if (err instanceof RelayError && (err.status === 401 || err.status === 403)) throw err;
          }
          assertMapUnchanged(activeMap);
        }
        return finalize(mergeChatterAccounts(results, placedByCell, platformById, validPrior, controlFallback));
      }
      const controlFallback = await fetchControl(ctx, FALLBACK_TIMEOUT_MS);
      assertMapUnchanged(activeMap);
      return finalize(mergeChatterAccounts(results, placedByCell, platformById, undefined, controlFallback));
    }

    const missingIds = activeMap.accounts.filter((a) => failedCells.has(a.cell)).map((a) => a.account_id);
    const priorIds = new Set((validPrior ?? []).map((row) => row.account_id));
    if (missingIds.every((id) => priorIds.has(id))) {
      return finalize(mergeChatterAccounts(results, placedByCell, platformById, validPrior));
    }
    let controlFallback: ChatterFlatAccountDTO[] | undefined;
    try {
      controlFallback = await fetchControl(ctx, FALLBACK_TIMEOUT_MS);
    } catch (err) {
      if (ctx?.signal?.aborted) throw err;
      if (err instanceof RelayError && (err.status === 401 || err.status === 403)) throw err;
    }
    assertMapUnchanged(activeMap);
    return finalize(mergeChatterAccounts(results, placedByCell, platformById, validPrior, controlFallback));
  },
};

export function chatterSeedRows(rows: readonly ChatterFlatAccountDTO[]): SeedRow[] {
  return rows.filter((r) => r.role !== "watcher" && !r.cell_stale)
    .map((r) => ({ id: r.account_id, freshness: r.freshness }));
}
