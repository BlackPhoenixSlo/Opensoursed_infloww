"use client";

import { FileText, Folder, Images, Send, Video, type LucideIcon } from "lucide-react";
import { useEffect, useReducer, type HTMLAttributes, type ReactNode } from "react";
import type { InfiniteData, UseInfiniteQueryResult } from "@tanstack/react-query";

import { useMediaQuery } from "@/hooks/useMediaQuery";
import { IF_TABLE, IfButton, IfCard } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";

import {
  chips, filterCount, firstSeen, footer, foundCount, INITIAL_VIEW, LIMIT, lastChecked, leakKind, listView, matches, PHONE_LIMIT, siteParts,
  type LeakKind,
} from "./leakTable";
import { isNewToday, LEGEND, PILL_LABEL, viewerZone, type Leak, type LeakCounts, type LeakPage, type LeakPill } from "./leakView";

export const LEAK_KIND_ICON: Record<LeakKind, LucideIcon> = { "Image set": Images, Video, Folder, Channel: Send, Page: FileText };

const PILL_CLASS: Record<LeakPill, string> = {
  live: "border-err/30 bg-err/15 text-err",
  cached: "border-warn/30 bg-warn/15 text-warn",
  gone: "border-ok/30 bg-ok/15 text-ok",
  listed: "border-muted/30 bg-muted/15 text-muted",
  not_checked: "border-dashed border-border text-muted",
};

const PILL_TIP = Object.fromEntries(LEGEND) as Record<LeakPill, string>;

const NOT_REACHABLE_LEAKS = "The removal service is not reachable. Leaks show again once it answers.";
const STALE_COPY = "Showing the last good copy.";
const MORE_FAILED = "Couldn't load more Leaks.";

export function Pill({ pill }: { pill: LeakPill }) {
  return (
    <span data-pill={pill} title={PILL_TIP[pill]}
      className={cn("inline-flex h-[22px] items-center gap-1.5 whitespace-nowrap rounded-full border px-2 text-[12px] font-medium", PILL_CLASS[pill])}>
      <span aria-hidden="true" className={cn("h-1.5 w-1.5 rounded-full", pill === "not_checked" ? "border-[1.5px] border-muted" : "bg-current")} />
      {PILL_LABEL[pill]}
    </span>
  );
}

const BADGE = "inline-flex h-5 items-center whitespace-nowrap rounded-[5px] px-1.5 text-[11px] font-bold text-white";

type CreatorLink = { names: Record<string, string>; pick: (accountId: string) => void };

const TD = cn(IF_TABLE.td, "whitespace-nowrap py-3 first:pl-5 max-md:p-0 max-md:first:pl-0");

function LeakTable({ label, leaks, creator }: { label: string; leaks: Leak[]; creator?: CreatorLink }) {
  const now = new Date();
  const tz = viewerZone();
  const head = [...(creator ? ["Creator"] : []), "Status", "Site", "Kind", "First seen", "Last checked"];
  const pad = creator ? "px-2" : "px-3";
  return (
    <div className="-mx-6 md:overflow-x-auto max-md:-mx-4">
      <table aria-label={label} className={cn(IF_TABLE.table, "max-md:block")}>
        <thead className="max-md:hidden">
          <tr>{head.map((h) => <th key={h} className={cn(IF_TABLE.th, pad, "first:pl-5")}>{h}</th>)}</tr>
        </thead>
        <tbody className="max-md:block">
          {leaks.map((l) => {
            const aid = l.account_id;
            const kind = leakKind(l);
            const Icon = LEAK_KIND_ICON[kind];
            const { host, path } = siteParts(l.url, l.leak_site);
            const checked = lastChecked(l, now, tz);
            const fresh = !l.came_back && isNewToday(l, now, tz);
            return (
              <tr key={`${aid ?? ""}:${l.leak_id}`} data-leak={l.leak_id}
                className={cn(IF_TABLE.row, "last:border-b-0 max-md:flex max-md:flex-wrap max-md:items-center max-md:gap-x-1.5 max-md:gap-y-1.5 max-md:px-4 max-md:py-3 max-md:first:border-t max-md:first:border-border")}>
                {creator && (
                  <td className={cn(TD, pad, "max-md:min-w-0 max-md:flex-1")}>
                    {aid && (
                      <IfButton variant="link" className="h-auto min-w-0 max-w-full gap-1.5 text-fg hover:text-accent md:max-w-[88px]" onClick={() => creator.pick(aid)}>
                        <span aria-hidden="true" className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-accent/20 text-[11px] font-medium text-accent-fg">
                          {(creator.names[aid] ?? aid).charAt(0).toUpperCase()}
                        </span>
                        <span className="truncate">{creator.names[aid] ?? aid}</span>
                      </IfButton>
                    )}
                  </td>
                )}
                <td className={cn(TD, pad, !creator && "max-md:flex-1")}>
                  <span className="inline-flex items-center gap-1.5">
                    <Pill pill={l.pill} />
                    {l.came_back && <span data-badge="came_back" className={cn(BADGE, "bg-pink max-md:-order-1")} title="Was gone, found up again">Came back</span>}
                    {fresh && <span data-badge="new" className={cn(BADGE, "bg-info max-md:-order-1")}>New</span>}
                  </span>
                </td>
                <td className={cn(TD, pad, "max-md:min-w-0 max-md:basis-full")}>
                  <a href={l.url} target="_blank" rel="noreferrer noopener" title={l.title || l.url}
                    className={cn("flex min-w-0 flex-col leading-tight text-fg hover:text-accent max-md:max-w-full max-md:flex-row max-md:items-baseline max-md:gap-1.5",
                      creator ? "max-w-[124px]" : "max-w-[180px]")}>
                    <span className="truncate">{host}</span>
                    {path && <span className="truncate text-[12px] text-muted">{path}</span>}
                  </a>
                </td>
                <td className={cn(TD, pad, "max-md:text-[12px]")}>
                  <span data-leak-kind={l.kind} className="inline-flex items-center gap-1.5 text-fg-dim max-md:text-muted">
                    <Icon aria-hidden="true" className="h-4 w-4 max-md:h-3.5 max-md:w-3.5" />{kind}
                  </span>
                </td>
                <td className={cn(TD, pad, "max-md:text-[12px] max-md:text-muted")}>
                  <span className="md:hidden">· First seen </span>{firstSeen(l.first_seen_at, now, tz)}
                </td>
                <td className={cn(TD, pad, !checked.probed && "text-muted", "max-md:text-[12px] max-md:text-muted")}>
                  <span className="md:hidden">{checked.probed ? "· Checked " : "· "}</span>{checked.text}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

type LeakQuery = UseInfiniteQueryResult<InfiniteData<LeakPage>>;

export function LeakCard({ query, label, title = "Leaks", head, panel, counts, creator }: {
  query: LeakQuery; label: string; title?: string; head?: ReactNode; panel?: HTMLAttributes<HTMLDivElement>; counts: LeakCounts | null; creator?: CreatorLink;
}) {
  const [view, dispatch] = useReducer(listView, INITIAL_VIEW);
  const phone = useMediaQuery("(max-width: 767.98px)");
  const { fetchNextPage, isFetchingNextPage, isFetchNextPageError, hasNextPage } = query;
  const pages = query.data?.pages ?? [];
  const down = pages[0]?.leaks === null;
  const leaks = pages.flatMap((p) => p.leaks ?? []);
  const rows = leaks.filter((l) => matches(l, view.filter, new Date(), viewerZone()));
  const f = footer({ loaded: rows.length, total: counts ? filterCount(view.filter, counts) : null, all: view.all, hasNext: hasNextPage, limit: phone ? PHONE_LIMIT : LIMIT });
  const found = foundCount(counts, leaks.length, hasNextPage);
  const any = leaks.length > 0 || hasNextPage;

  useEffect(() => {
    if (f.autoLoad && !isFetchingNextPage && !isFetchNextPageError) void fetchNextPage();
  }, [f.autoLoad, isFetchingNextPage, isFetchNextPageError, fetchNextPage]);

  const extra = !head && !down && any ? <span className="text-[13px] tabular-nums text-muted">{found} found</span> : undefined;
  const body = down ? <p className="mt-3 text-[14px] text-muted">{NOT_REACHABLE_LEAKS}</p> : (
        <>
          {pages.some((p) => p.stale) && <p className="mt-2 text-[13px] text-muted">{STALE_COPY}</p>}
          {any ? (
            <>
              <div role="group" aria-label="Filter Leaks" className="flex flex-wrap gap-2.5 py-3.5">
                {chips(counts, view.filter).map((c) => (
                  <button key={c.filter} type="button" aria-pressed={view.filter === c.filter}
                    onClick={() => dispatch({ type: "filter", filter: c.filter })}
                    className={cn("inline-flex h-[26px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3 text-[14px] max-md:h-8",
                      view.filter === c.filter ? "bg-accent text-white" : "bg-bg-elev-2 text-fg hover:opacity-80")}>
                    {c.label}
                    {c.count !== null && <span className="text-[12px] tabular-nums opacity-70">{c.count}</span>}
                  </button>
                ))}
              </div>
              {rows.length ? <LeakTable label={label} leaks={rows.slice(0, f.shown)} creator={creator} />
                : <p className="py-6 text-[14px] text-muted">No Leaks in this filter.</p>}
            </>
          ) : <p className="mt-3 text-[14px] text-muted">No Leaks found yet.</p>}
          {isFetchNextPageError && <p role="alert" className="mt-3 text-[14px] text-err">{MORE_FAILED}</p>}
          {(f.more || isFetchNextPageError) && any && (
            <div className="-mx-6 mt-0 flex items-center justify-between gap-3 border-t border-border px-6 pt-3 text-[13px] text-muted max-md:-mx-4 max-md:px-4">
              <span className="tabular-nums">Showing {f.shown}{f.of !== null && ` of ${f.of}`}</span>
              {isFetchNextPageError ? (
                <IfButton variant="link" className="h-auto" disabled={isFetchingNextPage} onClick={() => void fetchNextPage()}>Load more</IfButton>
              ) : f.showAll && (
                <IfButton variant="link" className="h-auto" onClick={() => dispatch({ type: "showAll" })}>Show all</IfButton>
              )}
            </div>
          )}
        </>
      );
  return (
    <IfCard title={head ? undefined : title} extra={extra} className="max-md:px-4">
      {head}
      {panel ? <div {...panel}>{body}</div> : body}
    </IfCard>
  );
}

export function LeakPages({ query, render }: { query: LeakQuery; render: (leaks: Leak[], more: boolean) => ReactNode }) {
  const pages = query.data?.pages ?? [];
  if (pages[0]?.leaks === null) return <p className="text-[14px] text-muted">{NOT_REACHABLE_LEAKS}</p>;
  return (
    <>
      {pages.some((p) => p.stale) && <p className="mb-2 text-[13px] text-muted">{STALE_COPY}</p>}
      {render(pages.flatMap((p) => p.leaks ?? []), query.hasNextPage)}
      {query.isFetchNextPageError && <p role="alert" className="mt-3 text-[14px] text-err">{MORE_FAILED}</p>}
      {query.hasNextPage && (
        <IfButton className="mt-3" disabled={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>Load more</IfButton>
      )}
    </>
  );
}
