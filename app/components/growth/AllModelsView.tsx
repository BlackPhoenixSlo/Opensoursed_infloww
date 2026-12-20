"use client";


import { PartialCells } from "@/components/ui/PartialCells";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Minus, Share2 } from "lucide-react";

import { copyOutcome } from "@/lib/cellWrites";
import { CopySummary } from "@/components/growth/ScriptsImportDialogs";
import { ShowMore, knownCreatorName } from "@/components/growth/ScriptsParts";
import { entryIds } from "@/components/growth/scriptsPageState";
import { EmptyState } from "@/components/ui/infloww";
import { useRenderCap } from "@/hooks/useRenderCap";
import {
  savedRepliesQuery, useCopySavedReplies, useScriptsOverview, type SavedReplyCopyResult, type ScriptsOverview,
} from "@/hooks/useSavedReplies";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";

type Kind = "sequences" | "tags";

interface Share {
  kind: Kind;
  name: string;
  src: string;
}

function sourceOf(row: { per_account: Record<string, number> }, accounts: ScriptsOverview["accounts"]): string | null {
  for (const a of accounts) if ((row.per_account[a.id] ?? 0) > 0) return a.id;
  return null;
}

export function AllModelsView({ accounts, sequencesOnly = false }: { accounts: AccountMeta[]; sequencesOnly?: boolean }) {
  const [kind, setKind] = useState<Kind>("sequences");
  const activeKind: Kind = sequencesOnly ? "sequences" : kind;
  const overview = useScriptsOverview();
  const copy = useCopySavedReplies();
  const qc = useQueryClient();
  const share = useMutation<SavedReplyCopyResult, Error, Share>({
    mutationFn: async ({ kind: k, name, src }) => {
      // Fresh, never the cache's up-to-5-min-old list: a stale one would share yesterday's ids.
      const list = await qc.fetchQuery({ ...savedRepliesQuery(src), staleTime: 0 });
      const ids = entryIds(k === "sequences" ? "sequence" : "tag", name, list);
      return copy.mutateAsync({ fromAccountIds: [src], toAccountIds: [], allCreators: true, ids });
    },
  });

  const shareOutcome = copyOutcome(share.data?.cells);
  const data = overview.data;
  const cols = data?.accounts ?? [];
  const nameOf = (id: string) => knownCreatorName(accounts.find((a) => a.id === id)) ||
    knownCreatorName(cols.find((c) => c.id === id));
  const rows = (activeKind === "sequences" ? data?.sequences : data?.tags) ?? [];
  const { cap, hasMore, more, sentinel } = useRenderCap(rows.length, `all-models|${activeKind}`);

  return (
    <div className="flex flex-1 flex-col min-h-0 min-w-0">
      <div className="min-h-14 px-3 sm:px-6 flex items-center gap-4 sm:gap-6 border-b border-border">
        {([["sequences", "Sequence"], ["tags", "Tag"]] as const)
          .filter(([key]) => !sequencesOnly || key === "sequences")
          .map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={activeKind === key}
            onClick={() => setKind(key)}
            className={cn("h-14 flex items-center text-sm font-bold border-b-2",
              activeKind === key ? "text-fg border-accent" : "text-fg-dim border-transparent")}
          >
            {label}
          </button>
        ))}
        <span className="ml-auto text-xs text-fg-dim">{cols.length} creators · {rows.length} {activeKind}</span>
      </div>

      {share.error && <div role="alert" className="px-4 py-2 text-sm text-err">{share.error.message || "Share failed"}</div>}
      {share.data && share.variables && (
        <div aria-label="Share result" className="px-4 py-3 border-b border-border">
          <p className="mb-1 text-center text-sm font-medium">
            {{ success: "Shared", partial: "Partially shared", failed: "Could not share" }[shareOutcome]} “{share.variables.name}”
            {shareOutcome === "success" && " to all creators"}
          </p>
          <CopySummary result={share.data} nameOf={nameOf} />
        </div>
      )}
      {overview.isLoading && <div className="px-4 py-2 text-sm text-fg-dim">Loading…</div>}
      <PartialCells cells={data?.failedCells} className="px-4 py-2 text-sm" />
      {overview.error && <div className="px-4 py-2 text-sm text-err">Failed to load: {overview.error.message || "unknown"}</div>}

      {!overview.isLoading && !overview.error && rows.length === 0 ? (
        <EmptyState size="sm" text="No data" />
      ) : (
        <div className="flex-1 overflow-auto">
          <table className="min-w-full text-sm border-separate border-spacing-0">
            <thead>
              <tr className="text-left text-xs text-fg-dim">
                <th className="sticky left-0 z-[1] bg-bg px-4 py-2">{activeKind === "sequences" ? "Sequence" : "Tag"}</th>
                {cols.map((c) => {
                  const name = nameOf(c.id) ?? c.id;
                  return <th key={c.id} className="px-3 py-2 whitespace-nowrap max-w-[140px] truncate" title={name}>{name}</th>;
                })}
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, cap).map((row) => {
                const src = sourceOf(row, cols);
                const busy = share.isPending && share.variables?.name === row.name;
                return (
                  <tr key={row.name} className="border-t border-border">
                    <td className="sticky left-0 z-[1] bg-bg px-4 py-2 font-medium max-w-[220px] truncate" title={row.name}>
                      {row.name}
                    </td>
                    {cols.map((c) => {
                      const n = row.per_account[c.id] ?? 0;
                      return (
                        <td key={c.id} className="px-3 py-2 text-center">
                          {n > 0 ? (
                            <span className="inline-flex items-center gap-1 text-ok">
                              <Check size={12} aria-hidden /> {n}
                            </span>
                          ) : (
                            <span aria-label="missing" className="text-fg-dim"><Minus size={12} aria-hidden /></span>
                          )}
                        </td>
                      );
                    })}
                    <td className="px-3 py-2 whitespace-nowrap">
                      <button
                        type="button"
                        disabled={!src || share.isPending}
                        title="Share to all creators"
                        onClick={() => src && share.mutate({ kind: activeKind, name: row.name, src })}
                        className="inline-flex items-center gap-1 text-accent hover:opacity-90 disabled:opacity-50"
                      >
                        <Share2 size={14} aria-hidden /> {busy ? "Sharing…" : "Share to all"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {hasMore && (
            <div ref={sentinel}>
              <ShowMore left={rows.length - cap} onClick={more} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
