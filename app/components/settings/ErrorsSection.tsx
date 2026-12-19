"use client";

import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";

import { LoadError, Section, SettingsTable, TABLE_CELL, TABLE_ROW } from "@/components/settings/SettingsPanel";
import { BTN, DIM } from "@/components/settings/systemStyles";
import { MissingCells } from "@/components/ui/MissingCells";
import { perRelay } from "@/lib/cellMap";
import { fmtAgo } from "@/lib/format";
import { relay } from "@/lib/relay";
import { partsOf } from "@/lib/relayParts";
import { cn } from "@/lib/utils";

export interface ErrorGroup {
  fingerprint: string;
  source: string;
  kind: string;
  frame: string | null;
  message: string;
  count: number;
  first_seen: string;
  last_seen: string;
  sample: string | null;
}

const DAY_MS = 24 * 60 * 60 * 1000;

export const byLastSeen = (list: readonly ErrorGroup[]) =>
  [...list].sort((a, b) => Date.parse(b.last_seen) - Date.parse(a.last_seen));
export const isNew = (g: ErrorGroup, now: number) => now - Date.parse(g.first_seen) < DAY_MS;
const stamp = (iso: string) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

function Part({ list, cell, open, toggle }: {
  list: readonly ErrorGroup[]; cell: string; open: string | null; toggle: (key: string) => void;
}) {
  const now = Date.now();
  if (list.length === 0) return <p className={DIM}>No errors recorded.</p>;
  return (
    <SettingsTable small aria-label="Errors"
                   columns={["Kind", "Message", "Count", "Last seen", { label: "First seen", className: "max-md:hidden" }]}>
      {byLastSeen(list).map((g) => {
        const key = `${cell}|${g.fingerprint}`;
        const shown = open === key;
        return (
          <Fragment key={g.fingerprint}>
            <tr className={cn(TABLE_ROW, "cursor-pointer align-top hover:bg-[var(--if-accent-bg)]")} onClick={() => toggle(key)}>
              <td className={cn(TABLE_CELL, "h-auto py-2")}>
                <div>{g.source}</div>
                <div className={cn("max-w-[8rem] truncate", DIM)}>{g.kind}</div>
              </td>
              <td className={cn(TABLE_CELL, "h-auto py-2 whitespace-normal break-words")}>
                <button type="button" aria-expanded={shown} className="text-left">
                  {isNew(g, now) && (
                    <span className="mr-1.5 rounded px-1.5 py-0.5 text-[length:var(--if-fs-sm)] bg-[var(--if-accent-bg)] text-[var(--if-accent)]">
                      new
                    </span>
                  )}
                  {g.message}
                </button>
              </td>
              <td className={cn(TABLE_CELL, "h-auto py-2")}>{g.count}</td>
              <td className={cn(TABLE_CELL, "h-auto py-2")} title={stamp(g.last_seen)}>{fmtAgo(g.last_seen, now)}</td>
              <td className={cn(TABLE_CELL, "h-auto py-2 max-md:hidden")} title={stamp(g.first_seen)}>
                {fmtAgo(g.first_seen, now)}
              </td>
            </tr>
            {shown && (
              <tr className={TABLE_ROW} data-testid="error-sample">
                <td colSpan={5} className="px-[var(--if-row-px)] py-2">
                  <p className={cn("mb-1 text-[length:var(--if-fs-sm)]", DIM)}>
                    {g.frame ? `${g.frame} · ` : ""}first seen {stamp(g.first_seen)}
                  </p>
                  {g.sample
                    ? <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-all font-mono text-[length:var(--if-fs-sm)]">{g.sample}</pre>
                    : <p className={DIM}>No sample kept.</p>}
                </td>
              </tr>
            )}
          </Fragment>
        );
      })}
    </SettingsTable>
  );
}

export function ErrorRows({ parts }: { parts: ReadonlyArray<{ cell: string | null; value: { list: ErrorGroup[] } }> }) {
  const [open, setOpen] = useState<string | null>(null);
  return parts.map((p) => (
    <div key={p.cell ?? ""} data-testid={p.cell ? `errors-cell-${p.cell}` : "errors"}>
      {p.cell && <h4 className={cn("mt-4 mb-2 text-[length:var(--if-fs)]", DIM)}>Cell {p.cell}</h4>}
      <Part list={p.value.list} cell={p.cell ?? ""} open={open}
            toggle={(key) => setOpen((cur) => (cur === key ? null : key))} />
    </div>
  ));
}

export default function ErrorsSection() {
  const q = useQuery({
    queryKey: ["system-error-groups"],
    queryFn: async ({ signal }) => partsOf(await perRelay((cellId, s) => relay.get<{ list: ErrorGroup[] }>("/admin/errors/groups", { cellId }, s), { signal })),
    refetchInterval: 60_000,
    retry: false,
  });
  return (
    <Section title="Errors">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <p className={cn("text-[length:var(--if-fs-sm)]", DIM)}>
          Grouped per Relay, newest first. Tap a row for its sample (text scrubbed).
        </p>
        <button type="button" className={cn(BTN, "ml-auto")} onClick={() => q.refetch()} disabled={q.isFetching}>
          Refresh
        </button>
      </div>
      <LoadError error={q.error} />
      <MissingCells cells={q.data?.missing ?? []} className="mb-3" />
      <ErrorRows parts={q.data?.value ?? []} />
    </Section>
  );
}
