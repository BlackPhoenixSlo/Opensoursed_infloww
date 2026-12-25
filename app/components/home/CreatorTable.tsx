"use client";


import { type CSSProperties, type ReactNode, useMemo, useRef, useState } from "react";

import { EmptyState } from "@/components/ui/infloww";
import { UncountedSales } from "@/components/ui/UncountedSales";
import type { PerModelRow } from "@/hooks/useStats";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";

import { UtcChip } from "./ReportsControls";
import {
  type ColCtx, type CreatorSort, type StatCol, type View, CREATOR_SORT, cellText, creatorName, readOf, shownCents, sortCreators, sortKeyOf,
} from "./reportsMath";

function SortHeader({ sort, onSort, className, style, title, children }: {
  sort: "ascending" | "descending" | "none"; onSort?: () => void;
  className?: string; style?: CSSProperties; title?: string; children: ReactNode;
}) {
  return (
    <th
      role="columnheader"
      scope="col"
      tabIndex={onSort ? 0 : undefined}
      aria-sort={onSort ? sort : undefined}
      onClick={onSort}
      onKeyDown={onSort && ((e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSort();
        }
      })}
      title={title}
      className={cn(className, "font-medium", onSort && "cursor-pointer select-none hover:opacity-80")}
      style={style}
    >
      {children}
    </th>
  );
}

export function CreatorTable({ creators, cols, ctx, view }: {
  creators: PerModelRow[]; cols: readonly StatCol[]; ctx: ColCtx; view: View;
}) {
  const cell = "px-[18px] h-12 whitespace-nowrap text-start";
  const line = { borderBottom: "1px solid var(--color-border)" };
  const headRef = useRef<HTMLDivElement | null>(null);
  const [sort, setSort] = useState<CreatorSort | null>(null);
  const toggleSort = (key: string, defaultDesc: boolean) => () => {
    setSort((prev) => (prev?.key === key ? { key, desc: !prev.desc } : { key, desc: defaultDesc }));
  };
  const sortedCreators = useMemo(() => sortCreators(creators, cols, ctx, sort), [creators, cols, ctx, sort]);
  const ariaSort = (key: string) => (sort?.key === key ? (sort.desc ? "descending" : "ascending") : "none");
  const arrow = (key: string) => sort?.key === key && <span aria-hidden="true" className="ml-1">{sort.desc ? "↓" : "↑"}</span>;
  const tableStyle: CSSProperties = {
    color: "var(--color-fg)", width: "100%", tableLayout: "fixed",
    minWidth: `calc(var(--creator-col) + ${cols.reduce((a, c) => a + c.width, 0)}px)`,
  };
  const colgroup = (
    <colgroup>
      <col style={{ width: "var(--creator-col)" }} />
      {cols.map((c) => <col key={c.key} style={{ width: c.width }} />)}
    </colgroup>
  );
  return (
    <>
      <div role="table" aria-label="Creator statistics" className="rounded-xl [--creator-col:180px] max-sm:[--creator-col:120px]" style={{ background: "var(--color-bg-elev-1)" }}>
        <div
          ref={headRef}
          role="rowgroup"
          className="overflow-hidden rounded-t-xl z-[2]"
          style={{ position: "sticky", top: "calc(var(--shell-top, 3.5rem) + var(--report-toolbar-h, 0px))", background: "var(--color-bg-elev-1)" }}
        >
        <table role="presentation" className="text-sm leading-[1.1429] border-collapse" style={tableStyle}>
          {colgroup}
          <thead role="presentation">
            <tr role="row" style={line}>
              <SortHeader
                sort={ariaSort(CREATOR_SORT)}
                onSort={toggleSort(CREATOR_SORT, false)}
                className={cn(cell, "sticky left-0 z-[1]")}
                style={{ background: "var(--color-bg-elev-1)" }}
              >
                Creator
                {arrow(CREATOR_SORT)}
              </SortHeader>
              {cols.map((c) => (
                <SortHeader
                  key={c.key}
                  sort={ariaSort(c.key)}
                  onSort={sortKeyOf(c, ctx) ? toggleSort(c.key, true) : undefined}
                  title={c.extra ? EXTRA_LABEL : undefined}
                  className={cell}
                >
                  {c.title}
                  {arrow(c.key)}
                  {c.utc && <UtcChip />}
                </SortHeader>
              ))}
            </tr>
          </thead>
        </table>
        </div>
        <div
          role="rowgroup"
          className="overflow-x-auto"
          onScroll={(e) => { if (headRef.current) headRef.current.scrollLeft = e.currentTarget.scrollLeft; }}
        >
        <table role="presentation" className="text-sm leading-[1.1429] border-collapse" style={tableStyle}>
          {colgroup}
          <tbody role="presentation">
            {view !== "ready" ? (
              <tr role="row">
                <td role="cell" colSpan={cols.length + 1}>
                  {view === "empty" ? (
                    <EmptyState className="py-24" textClassName="text-base text-fg-dim" />
                  ) : (
                    <div
                      title={EXTRA_LABEL}
                      className="flex flex-col items-center justify-center py-24 text-base"
                      style={{ color: "var(--color-fg-dim)" }}
                    >
                      {view === "loading" ? "Loading…" : "Creator statistics unavailable"}
                    </div>
                  )}
                </td>
              </tr>
            ) : sortedCreators.map((m) => (
              <tr key={m.account_id} role="row" style={line}>
                <td role="cell" className={cn(cell, "sticky left-0 z-[1]")} style={{ background: "var(--color-bg-elev-1)" }}>
                  {creatorName(m)}
                </td>
                {cols.map((c) => (
                  <td key={c.key} role="cell" className={cell} title={c.tip?.(m, ctx) || undefined}>
                    {c.v && !readOf(c, ctx)
                      ? <span title="Gross earnings only" className="text-fg-dim">-</span>
                      : c.key === "totalEarnings"
                        ? <UncountedSales entries={[m.uncounted]} cents={shownCents(m, ctx.net)}>{cellText(c, m, ctx)}</UncountedSales>
                        : cellText(c, m, ctx)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </div>
      {view === "ready" && creators.length > 20 && (
        <p className="py-8 text-center text-base" style={{ color: "color-mix(in srgb, var(--color-fg) 38%, transparent)" }}>
          You have reached the end of the page
        </p>
      )}
    </>
  );
}
