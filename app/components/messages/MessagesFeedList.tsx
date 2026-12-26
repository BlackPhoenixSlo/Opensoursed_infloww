"use client";

import { useMemo, type ReactNode } from "react";

import InfiniteListFooter from "@/components/messages/InfiniteListFooter";
import { PartialCells } from "@/components/ui/PartialCells";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { failedCellsOfPages, type CellPartial } from "@/lib/cellStats";
import { cn } from "@/lib/utils";

export interface MessagesFeedQuery<T> {
  data?: { pages: ReadonlyArray<CellPartial & { rows: T[] }> };
  isError: boolean;
  error: unknown;
  isPending: boolean;
  isFetching: boolean;
  isPlaceholderData: boolean;
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => unknown;
  restart: () => void;
}

export default function MessagesFeedList<T>({
  query: q,
  emptyText,
  renderRow,
}: {
  query: MessagesFeedQuery<T>;
  emptyText: string;
  renderRow: (row: T) => ReactNode;
}) {
  const rows = useMemo(() => (q.data?.pages ?? []).flatMap((p) => p.rows), [q.data]);
  const failedCells = useMemo(() => failedCellsOfPages(q.data?.pages), [q.data]);

  return (
    <>
      <PartialCells cells={failedCells} className="text-xs" onRetry={q.restart} />
      {q.isError && (
        <div className="p-4 text-sm text-err border border-err/30 bg-err/10 rounded-xl">
          Failed to load: {(q.error as Error)?.message || "unknown error"}
        </div>
      )}
      {q.isPending ? (
        <TableSkeleton rows={6} className="m-4" />
      ) : rows.length === 0 ? (
        <div className="p-8 text-center text-sm text-fg-dim border border-border rounded-xl bg-panel">
          {emptyText}
        </div>
      ) : (
        <div className={cn("space-y-2 transition-opacity", q.isFetching && q.isPlaceholderData && "opacity-60")}>
          {rows.map(renderRow)}
          <InfiniteListFooter
            hasNextPage={q.hasNextPage}
            isFetchingNextPage={q.isFetchingNextPage}
            fetchNextPage={q.fetchNextPage}
            isError={q.isError}
            endLabel="end of results"
          />
        </div>
      )}
    </>
  );
}
