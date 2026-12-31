"use client";

import { useEffect, useMemo, useState } from "react";
import { useQueries } from "@tanstack/react-query";
import { cellMode } from "@/lib/cellFlag";
import { useCellMap } from "@/lib/cellMap";
import { cellToken, groupByCell } from "@/lib/cellInbox";
import { chatRowKey } from "@/lib/chatsCache";
import type { FanId } from "@/lib/fanId";
import { fanName, fanSources } from "@/lib/fanName";
import { relay, type OFChatItem } from "@/lib/relay";
import { cn } from "@/lib/utils";
import type { FanListSelection } from "./FanList";

const PAGE_SIZE = 100;
type Page = { list: OFChatItem[]; hasMore?: boolean };
const nameOf = (row: OFChatItem) => fanName(fanSources(row.withUser, undefined), row.withUser.id);

export function AiRepliesList({ accountIds, names, selected, onSelect, narrow, search, sortedRowsRef, inboxGroupOf }: {
  accountIds: readonly string[];
  names: ReadonlyMap<string, string>;
  selected: FanListSelection | null;
  onSelect: (sel: FanListSelection) => void;
  narrow: (rows: OFChatItem[]) => OFChatItem[];
  search: string;
  sortedRowsRef?: { current: readonly OFChatItem[] };
  inboxGroupOf?: (accountId: string, fanId: FanId) => number | null;
}) {
  const cells = cellMode();
  const map = useCellMap();
  const ids = useMemo(() => [...new Set(accountIds)].sort(), [accountIds]);
  const token = map ? cellToken(map) : "";
  const scopeKey = `${ids.join(",")}|${token}`;
  const [pagesState, setPagesState] = useState<{ scopeKey: string; counts: Record<string, number> }>({
    scopeKey, counts: {},
  });
  const pageCounts = pagesState.scopeKey === scopeKey ? pagesState.counts : {};

  const { groups, unplaced } = useMemo(() => {
    if (ids.length === 0) return { groups: [] as [string, string[]][], unplaced: [] as string[] };
    if (!cells) return { groups: [["", ids]] as [string, string[]][], unplaced: [] as string[] };
    if (!map) return { groups: [] as [string, string[]][], unplaced: [] as string[] };
    const grouped = groupByCell(ids, map);
    const placed = new Set(grouped.flatMap(([, accts]) => accts));
    return { groups: grouped, unplaced: ids.filter((id) => !placed.has(id)) };
  }, [cells, ids, map]);

  const entries = useMemo(() => groups.flatMap(([cell, accounts]) =>
    Array.from({ length: pageCounts[cell] ?? 1 }, (_, idx) => ({ cell, accounts, offset: idx * PAGE_SIZE })),
  ), [groups, pageCounts]);

  const results = useQueries({
    queries: entries.map(({ cell, accounts, offset }) => ({
      queryKey: ["ai-replies-inbox", cell, accounts, token, offset],
      enabled: ids.length > 0 && (!cells || !!map),
      staleTime: 0,
      refetchOnWindowFocus: true,
      refetchOnMount: "always" as const,
      queryFn: ({ signal }: { signal: AbortSignal }): Promise<Page> => {
        const qs = new URLSearchParams({
          ai_replies: "true", account_ids: accounts.join(","), limit: String(PAGE_SIZE), offset: String(offset),
        });
        return relay.get<Page>(`/admin/chats/recent?${qs}`, cell ? { cellId: cell } : undefined, signal);
      },
    })),
  });

  const allowed = new Set(ids);
  const since = Date.now() - 86_400_000;
  const unique = new Map<string, OFChatItem>();
  const failedIds = new Set<string>(unplaced);
  const loadingIds = new Set<string>();
  const moreCells: string[] = [];
  const lastByCell = new Map<string, { accounts: string[]; result: (typeof results)[number] }>();
  let anyData = false;

  entries.forEach((entry, i) => {
    const res = results[i];
    lastByCell.set(entry.cell, { accounts: entry.accounts, result: res });
    if (!res.data) return;
    anyData = true;
    for (const row of res.data.list) {
      const time = Date.parse(row.__lastAiReplyAt ?? "");
      if (!allowed.has(row.__accountId ?? "") || !Number.isFinite(time) || time < since) continue;
      const k = chatRowKey(row);
      const existing = unique.get(k);
      if (!existing || time > Date.parse(existing.__lastAiReplyAt ?? "")) unique.set(k, row);
    }
  });

  for (const [cell, { accounts, result }] of lastByCell) {
    if (result.isError) accounts.forEach((id) => failedIds.add(id));
    else if (result.isPending && anyData) accounts.forEach((id) => loadingIds.add(id));
    if (result.data?.hasMore) moreCells.push(cell);
  }

  const waitingForMap = cells && !map && ids.length > 0;
  const isPendingAll = waitingForMap || (!anyData && results.some((r) => r.isPending));
  const allError = !isPendingAll && !anyData && results.length > 0 && results.every((r) => r.isError);
  const allFetching = results.length > 0 && results.every((r) => r.isFetching);
  const partialNames = [...new Set([...failedIds, ...loadingIds])].map((id) => names.get(id) ?? id);

  const query = search.trim().toLowerCase();
  const rows = narrow([...unique.values()]).filter((row) =>
    !query || [nameOf(row), row.withUser.username, String(row.withUser.id)]
      .some((value) => value?.toLowerCase().includes(query)),
  ).sort((a, b) => Date.parse(b.__lastAiReplyAt!) - Date.parse(a.__lastAiReplyAt!));
  useEffect(() => { if (sortedRowsRef) sortedRowsRef.current = rows; });

  const refetchAll = () => {
    for (const res of results) void res.refetch();
  };
  const loadMore = () => {
    setPagesState((prev) => {
      const base = prev.scopeKey === scopeKey ? prev.counts : {};
      const next = { ...base };
      for (const cell of moreCells) next[cell] = (next[cell] ?? 1) + 1;
      return { scopeKey, counts: next };
    });
  };

  return (
    <div className="flex-1 min-h-0 overflow-y-auto pb-(--rail-h)" aria-label="AI replies inbox">
      <div className="flex items-center justify-between gap-2 px-4 py-2 text-xs text-fg-dim">
        <span>Last 24 hours · Latest AI reply first</span>
        <button type="button" disabled={!ids.length || allFetching} onClick={refetchAll} className="text-accent disabled:opacity-50">Refresh</button>
      </div>
      {allError && <p role="alert" className="px-4 py-2 text-xs text-err">Could not load all AI replies. Refresh to try again.</p>}
      {!allError && partialNames.length > 0 && (
        <p role="status" data-cells-partial className="px-4 py-2 text-xs text-warn">
          Not loaded right now: {partialNames.join(", ")}. Refresh to try again.
        </p>
      )}
      {isPendingAll && ids.length > 0 && <p role="status" className="px-4 py-2 text-xs text-fg-dim">Loading AI replies…</p>}
      {ids.length === 0 && <p className="px-4 py-2 text-xs text-fg-dim">No models selected.</p>}
      {!isPendingAll && !allError && <p role="status" className="px-4 py-2 text-xs text-fg-dim">{rows.length} {rows.length === 1 ? "thread" : "threads"} loaded{moreCells.length > 0 ? " · More available" : ""}</p>}
      {rows.map((row) => {
        const accountId = row.__accountId!;
        const active = selected?.accountId === accountId && String(selected.fanId) === String(row.withUser.id);
        const replied = new Date(row.__lastAiReplyAt!);
        const creator = names.get(accountId) ?? accountId;
        const time = replied.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
        const inboxGroup = inboxGroupOf?.(accountId, row.withUser.id) ?? null;
        return (
          <button key={chatRowKey(row)} type="button" aria-pressed={active}
            aria-label={`${nameOf(row)} ${creator} AI replied ${time}`}
            className={cn("block w-full px-4 py-3 text-left border-b border-border hover:bg-bg-elev-1", active && "bg-bg-elev-1")}
            onClick={() => onSelect({ accountId, fanId: row.withUser.id, chat: row })}>
            <span className="block truncate text-sm font-medium">{nameOf(row)}</span>
            <span className="flex items-center gap-1.5 text-xs text-fg-dim">
              <span className="truncate">{creator}</span>
              {inboxGroup != null && (
                <span
                  data-inbox-group={inboxGroup}
                  title={`Split Inbox: Inbox ${inboxGroup}`}
                  className="shrink-0 rounded bg-bg-elev-2 px-1 text-fg-dim tabular-nums"
                >
                  Inbox {inboxGroup}
                </span>
              )}
            </span>
            <span className="block text-xs text-accent">AI replied {time}</span>
          </button>
        );
      })}
      {!isPendingAll && !allError && rows.length === 0 && <p className="px-4 py-3 text-xs text-fg-dim">No recorded AI replies in the loaded threads.</p>}
      {moreCells.length > 0 && <button type="button" disabled={allFetching} onClick={loadMore} className="w-full px-4 py-3 text-xs text-accent disabled:opacity-50">Load more AI replies</button>}
    </div>
  );
}
