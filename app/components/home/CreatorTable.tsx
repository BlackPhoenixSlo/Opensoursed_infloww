"use client";


import { useMemo, useRef, useState } from "react";

import { EmptyState } from "@/components/ui/infloww";
import type { PerModelRow } from "@/hooks/useStats";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { cn } from "@/lib/utils";

import { NotWired } from "./ReportsCharts";
import { UtcChip } from "./ReportsControls";
import { type ColCtx, type StatCol, type View, cellText, creatorName, readOf } from "./reportsMath";

const CREATOR_SORT = "__creator__";

export function CreatorTable({ creators, cols, ctx, view }: {
  creators: PerModelRow[]; cols: readonly StatCol[]; ctx: ColCtx; view: View;
}) {
  const cell = "px-[18px] h-12 whitespace-nowrap text-start";
  const line = { borderBottom: "1px solid var(--color-border)" };
  const headRef = useRef<HTMLDivElement | null>(null);
  const [sort, setSort] = useState<{ key: string; desc: boolean } | null>(null);
  const toggleSort = (key: string, defaultDesc: boolean) => {
    setSort((prev) => (prev?.key === key ? { key, desc: !prev.desc } : { key, desc: defaultDesc }));
  };
  const sortedCreators = useMemo(() => {
    if (!sort) return creators;
    const out = [...creators];
    if (sort.key === CREATOR_SORT) {
      out.sort((a, b) => {
        const cmp = creatorName(a).localeCompare(creatorName(b));
        return sort.desc ? -cmp : cmp;
      });
      return out;
    }
    const col = cols.find((c) => c.key === sort.key);
    if (!col) return creators;
    const read = readOf(col, ctx);
    if (read) {
      out.sort((a, b) => {
        const va = read(a, ctx);
        const vb = read(b, ctx);
        if (va == null && vb == null) return 0;
        if (va == null) return 1;
        if (vb == null) return -1;
        return sort.desc ? vb - va : va - vb;
      });
      return out;
    }
    if (col.text) {
      const text = col.text;
      out.sort((a, b) => {
        const cmp = text(a, ctx).localeCompare(text(b, ctx));
        return sort.desc ? -cmp : cmp;
      });
      return out;
    }
    return creators;
  }, [creators, cols, ctx, sort]);
  const tableStyle: React.CSSProperties = {
    color: "var(--color-fg)", width: "100%", tableLayout: "fixed",
    minWidth: `calc(var(--creator-col) + ${cols.reduce((a, c) => a + c.width, 0)}px)`,
  };
  const colgroup = (
    <colgroup>
      <col style={{ width: "var(--creator-col)" }} />
      {cols.map((c) => <col key={c.key} style={{ width: c.width }} />)}
    </colgroup>
  );
  const creatorActive = sort?.key === CREATOR_SORT;
  const onSortKey = (key: string, defaultDesc: boolean) => (e: React.KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggleSort(key, defaultDesc);
    }
  };
  return (
    <>
      <div role="table" aria-label="Creator statistics" className="rounded-xl [--creator-col:180px] max-sm:[--creator-col:120px]" style={{ background: "var(--color-bg-elev-1)" }}>
        <div
          ref={headRef}
          role="rowgroup"
          className="overflow-hidden rounded-t-xl z-[2]"
          style={{ position: "sticky", top: "var(--shell-top, 3.5rem)", background: "var(--color-bg-elev-1)" }}
        >
        <table role="presentation" className="text-sm leading-[1.1429] border-collapse" style={tableStyle}>
          {colgroup}
          <thead role="presentation">
            <tr role="row" style={line}>
              <th
                role="columnheader"
                scope="col"
                tabIndex={0}
                aria-sort={creatorActive ? (sort.desc ? "descending" : "ascending") : "none"}
                onClick={() => toggleSort(CREATOR_SORT, false)}
                onKeyDown={onSortKey(CREATOR_SORT, false)}
                className={cn(cell, "sticky left-0 z-[1] font-medium cursor-pointer select-none hover:opacity-80")}
                style={{ background: "var(--color-bg-elev-1)" }}
              >
                Creator
                {creatorActive && <span aria-hidden="true" className="ml-1">{sort.desc ? "↓" : "↑"}</span>}
              </th>
              {cols.map((c) => {
                const read = readOf(c, ctx);
                const sortable = Boolean(read || c.text);
                const wired = Boolean(c.v || c.text);
                const active = sort?.key === c.key;
                return (
                  <th
                    key={c.key}
                    role="columnheader"
                    scope="col"
                    tabIndex={sortable ? 0 : undefined}
                    aria-sort={sortable ? (active ? (sort.desc ? "descending" : "ascending") : "none") : undefined}
                    onClick={sortable ? () => toggleSort(c.key, Boolean(read)) : undefined}
                    onKeyDown={sortable ? onSortKey(c.key, Boolean(read)) : undefined}
                    title={c.extra ? EXTRA_LABEL : undefined}
                    className={cn(cell, "font-medium", sortable && "cursor-pointer select-none hover:opacity-80")}
                  >
                    {wired ? c.title : (
                      <button type="button" disabled title="not wired" className="font-medium cursor-not-allowed opacity-60">
                        {c.title}
                      </button>
                    )}
                    {active && <span aria-hidden="true" className="ml-1">{sort.desc ? "↓" : "↑"}</span>}
                    {c.utc && <UtcChip />}
                  </th>
                );
              })}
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
                      ? <NotWired label={`${creatorName(m)} ${c.title}`} />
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
