"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { LoadError, Section, SettingsTable, TABLE_CELL, TABLE_ROW } from "@/components/settings/SettingsPanel";
import { BAD, BTN, DIM } from "@/components/settings/systemStyles";
import { MissingCells } from "@/components/ui/MissingCells";
import { perRelay } from "@/lib/cellMap";
import { relay } from "@/lib/relay";
import { partsOf } from "@/lib/relayParts";
import { cn } from "@/lib/utils";

export interface Throughput {
  enabled: boolean;
  hours: number;
  bucket_minutes: number;
  totals: {
    req_per_min: number; err5_per_min: number; err4: number; p50_ms: number | null; p95_ms: number | null;
    out_per_min: number; out_403: number; out_429: number; out_fail: number;
  };
  series: {
    at: string; minutes: number; req_per_min: number; err5_per_min: number; p95_ms: number | null;
    out_per_min: number; out_403: number; out_429: number; out_fail: number;
  }[];
  routes: { group: string; n: number; req_per_min: number; err4: number; err5: number; p50_ms: number | null; p95_ms: number | null }[];
  outbound: { group: string; n: number; per_min: number; n403: number; n429: number; fail: number }[];
}

export const THROUGHPUT_WINDOWS = [
  { hours: 1, label: "Last hour" },
  { hours: 24, label: "Last 24 h" },
] as const;

export const ms = (v: number | null) => (v === null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`);
export const rate = (v: number) => (v >= 10 ? String(Math.round(v)) : String(Number(v.toFixed(2))));
export const slotLabel = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function Tile({ label, value, bad }: { label: string; value: string; bad?: boolean }) {
  return (
    <div className="rounded-[var(--if-input-radius)] border border-[var(--if-line)] px-3 py-2">
      <div className={cn("text-[length:var(--if-fs-sm)]", DIM)}>{label}</div>
      <div className={cn("text-[length:var(--if-fs)]", bad ? BAD : "text-[var(--if-fg)]")}>{value}</div>
    </div>
  );
}

function Part({ t }: { t: Throughput }) {
  const top = Math.max(1, ...t.series.map((b) => b.req_per_min));
  return (
    <>
      {!t.enabled && <p role="status" className={cn("mb-3", DIM)}>Counting is off on this Relay (OI_THROUGHPUT_STATS).</p>}
      <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6" data-testid="throughput-totals">
        <Tile label="Requests / min" value={rate(t.totals.req_per_min)} />
        <Tile label="5xx / min" value={rate(t.totals.err5_per_min)} bad={t.totals.err5_per_min > 0} />
        <Tile label="p95" value={ms(t.totals.p95_ms)} />
        <Tile label="OF calls / min" value={rate(t.totals.out_per_min)} />
        <Tile label="OF 429s" value={String(t.totals.out_429)} bad={t.totals.out_429 > 0} />
        <Tile label="OF 403s" value={String(t.totals.out_403)} bad={t.totals.out_403 > 0} />
      </div>
      <SettingsTable
        small
        aria-label="Throughput over time"
        columns={["Time", "Req/min", "5xx/min", "p95", { label: "OF/min", className: "max-md:hidden" },
          { label: "429", className: "max-md:hidden" }, { label: "403", className: "max-md:hidden" },
          { label: "OF failed", className: "max-md:hidden" }]}
      >
        {[...t.series].reverse().map((b) => (
          <tr key={b.at} className={TABLE_ROW}>
            <td className={TABLE_CELL}>{slotLabel(b.at)}</td>
            <td className={TABLE_CELL}>
              <span className="inline-flex items-center gap-2">
                <span className="inline-block w-8 text-right">{rate(b.req_per_min)}</span>
                <span aria-hidden className="inline-block h-1.5 rounded bg-[var(--if-accent)]"
                      style={{ width: `${Math.round((b.req_per_min / top) * 48)}px` }} />
              </span>
            </td>
            <td className={cn(TABLE_CELL, b.err5_per_min > 0 && BAD)}>{rate(b.err5_per_min)}</td>
            <td className={TABLE_CELL}>{ms(b.p95_ms)}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden")}>{rate(b.out_per_min)}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden", b.out_429 > 0 && BAD)}>{b.out_429}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden", b.out_403 > 0 && BAD)}>{b.out_403}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden", b.out_fail > 0 && BAD)}>{b.out_fail}</td>
          </tr>
        ))}
      </SettingsTable>
      <h4 className="mt-6 mb-2 text-[length:var(--if-fs)] font-[var(--if-fw-title)] text-[var(--if-fg)]">By route group</h4>
      <SettingsTable small aria-label="Route groups"
                     columns={["Group", "Req/min", "5xx", { label: "p50", className: "max-md:hidden" }, "p95",
                       { label: "4xx", className: "max-md:hidden" }]}>
        {t.routes.map((r) => (
          <tr key={r.group} className={TABLE_ROW}>
            <td className={cn(TABLE_CELL, "font-mono whitespace-normal break-all")}>{r.group}</td>
            <td className={TABLE_CELL}>{rate(r.req_per_min)}</td>
            <td className={cn(TABLE_CELL, r.err5 > 0 && BAD)}>{r.err5}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden")}>{ms(r.p50_ms)}</td>
            <td className={TABLE_CELL}>{ms(r.p95_ms)}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden")}>{r.err4}</td>
          </tr>
        ))}
      </SettingsTable>
      {t.routes.length === 0 && <p className={cn("mt-2", DIM)}>No requests in this window.</p>}
      <h4 className="mt-6 mb-2 text-[length:var(--if-fs)] font-[var(--if-fw-title)] text-[var(--if-fg)]">OnlyFans calls</h4>
      <SettingsTable small aria-label="OnlyFans calls" columns={["Path", "Calls/min", "429", "403", { label: "Failed", className: "max-md:hidden" }]}>
        {t.outbound.map((o) => (
          <tr key={o.group} className={TABLE_ROW}>
            <td className={cn(TABLE_CELL, "font-mono whitespace-normal break-all")}>{o.group}</td>
            <td className={TABLE_CELL}>{rate(o.per_min)}</td>
            <td className={cn(TABLE_CELL, o.n429 > 0 && BAD)}>{o.n429}</td>
            <td className={cn(TABLE_CELL, o.n403 > 0 && BAD)}>{o.n403}</td>
            <td className={cn(TABLE_CELL, "max-md:hidden", o.fail > 0 && BAD)}>{o.fail}</td>
          </tr>
        ))}
      </SettingsTable>
      {t.outbound.length === 0 && <p className={cn("mt-2", DIM)}>No OnlyFans calls in this window.</p>}
    </>
  );
}

export function ThroughputRows({ parts }: { parts: ReadonlyArray<{ cell: string | null; value: Throughput }> }) {
  return parts.map((p) => (
    <div key={p.cell ?? ""} data-testid={p.cell ? `throughput-cell-${p.cell}` : "throughput"}>
      {p.cell && <h4 className={cn("mt-4 mb-2 text-[length:var(--if-fs)]", DIM)}>Cell {p.cell}</h4>}
      <Part t={p.value} />
    </div>
  ));
}

export default function ThroughputSection() {
  const [hours, setHours] = useState<number>(1);
  const q = useQuery({
    queryKey: ["system-throughput", hours],
    queryFn: async ({ signal }) => partsOf(await perRelay((cellId, s) => relay.get<Throughput>(`/admin/system/throughput?hours=${hours}`, { cellId }, s), { signal })),
    refetchInterval: 60_000,
    retry: false,
  });
  return (
    <Section title="Throughput">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        {THROUGHPUT_WINDOWS.map((w) => (
          <button key={w.hours} type="button" className={BTN} aria-pressed={hours === w.hours} onClick={() => setHours(w.hours)}>
            {w.label}
          </button>
        ))}
        <button type="button" className={cn(BTN, "ml-auto")} onClick={() => q.refetch()} disabled={q.isFetching}>
          Refresh
        </button>
      </div>
      <p className={cn("mb-3 text-[length:var(--if-fs-sm)]", DIM)}>
        Per Relay, counted in memory and saved once a minute (kept 7 days). The current minute shows once it ends.
      </p>
      <LoadError error={q.error} />
      <MissingCells cells={q.data?.missing ?? []} className="mb-3" />
      <ThroughputRows parts={q.data?.value ?? []} />
    </Section>
  );
}
