"use client";



import { useMemo, useState } from "react";

import { type Gran, LineChart, granAllowed, ChartAxes, ChartMessage, BlankChart, niceMax, plotFrame, useChartWidth } from "@/components/stats/chart";
import { ChartTooltip, useChartHover } from "@/components/stats/ChartTooltip";
import { EmptyState, IfSelect } from "@/components/ui/infloww";
import {
  type ChattingSeriesFigures, type ChattingSeriesResp, type ChattingStatsRow, useChattingSeries, useChattingStats,
} from "@/hooks/useStats";
import { fmtCents, fmtInt } from "@/lib/format";
import { cn } from "@/lib/utils";
import { InfoTip } from "@/components/ui/InfoTip";
import { OtherCurrencies } from "@/components/ui/OtherCurrencies";
import { PartialCells } from "@/components/ui/PartialCells";

const COLORS = ["#3467FF", "#2AD4AC", "#FFA15F", "#ac72d2"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const GRANS: { value: Gran; label: string }[] = [
  { value: "hour", label: "Shown by hour" }, { value: "day", label: "Shown by day" },
  { value: "week", label: "Shown by week" }, { value: "month", label: "Shown by month" },
];
const MESSAGE_LINES: { key: keyof ChattingSeriesFigures; name: string }[] = [
  { key: "direct_messages_sent", name: "Direct messages sent" },
  { key: "direct_ppvs_sent", name: "Direct PPVs sent" },
  { key: "ppvs_unlocked", name: "PPVs unlocked" },
  { key: "fans_chatted", name: "Fans chatted" },
];
const ZERO: ChattingSeriesFigures = {
  sales_cents: 0, direct_messages_sent: 0, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 0,
};

export function bucketLabel(start: string, bucket: Gran): string {
  const [y, m, d, h] = [start.slice(0, 4), Number(start.slice(5, 7)), Number(start.slice(8, 10)), Number(start.slice(11, 13))];
  if (bucket === "month") return `${MONTHS[m - 1]} ${y}`;
  const day = `${MONTHS[m - 1]} ${d}`;
  return bucket === "hour" ? `${day} ${h % 12 || 12} ${h < 12 ? "AM" : "PM"}` : day;
}

const name = (r: ChattingStatsRow) => r.display_name ?? `Employee #${r.employee_id}`;

function pointsOf(data: ChattingSeriesResp, id: number): ChattingSeriesFigures[] {
  return data.by_employee?.[String(id)] ?? (data.series ?? []).map(() => ZERO);
}

export function ShownBySelect({ days, value, onChange }: { days: number; value: Gran; onChange: (g: Gran) => void }) {
  return (
    <IfSelect<Gran> aria-label="Shown by" className="w-[140px]" value={value} onChange={onChange}
      options={GRANS.map((g) => ({ ...g, disabled: !granAllowed(g.value, days) }))} />
  );
}

export type ChartProps = {
  data: ChattingSeriesResp | null; error: boolean; bucket: Gran; rows: ChattingStatsRow[];
  rowsPending: boolean;
  failedCells?: string[];
  onRetry?: () => void;
};

export function useEmployeeCharts(from: string | null, to: string | null, bucket: Gran, chatterOnly = false): ChartProps {
  const stats = useChattingStats(from, to, chatterOnly);
  const rows = useMemo(() => stats.data?.employees ?? [], [stats.data]);
  const series = useChattingSeries(from, to, bucket, chatterOnly);
  const failedCells = useMemo(
    () => [...new Set([...(stats.data?.failedCells ?? []), ...(series.isPlaceholderData ? [] : series.data?.failedCells ?? [])])],
    [stats.data?.failedCells, series.isPlaceholderData, series.data?.failedCells],
  );
  const onRetry = () => {
    if (series.isError) void series.refetch();
    if (stats.isError) void stats.refetch();
  };
  return {
    // placeholder data is another window's bars: show Loading until the new range lands
    data: series.isPlaceholderData ? null : series.data ?? null, error: series.isError || stats.isError, bucket, rows,
    rowsPending: stats.isPending, failedCells, onRetry,
  };
}

const LOADING = "Loading…";
const COMPARE_H = 210;
const COMPARE_PLOT = (() => {
  const f = plotFrame(0, COMPARE_H);
  return { left: f.L, right: -f.R, top: f.T, bottom: COMPARE_H - f.B };
})();
const labelsOf = (data: ChattingSeriesResp | null, bucket: Gran) =>
  (data?.series ?? []).map((p) => bucketLabel(p.start, bucket));

function ChartsError({ onRetry }: { onRetry?: () => void }) {
  return <EmptyState kind="error" text="Failed to load" onRetry={onRetry} className="py-16" />;
}

export function EmployeeOverviewCharts({ data, error, bucket, rows, rowsPending, failedCells, onRetry }: ChartProps) {
  const [slots, setSlots] = useState<(number | null)[]>([null, null, null]);
  if (error) return <ChartsError onRetry={onRetry} />;
  const names = new Map(rows.map((r) => [r.employee_id, name(r)]));
  const labels = labelsOf(data, bucket);
  const compared = data && slots.flatMap((id, i) => (id == null ? [] : [{
    name: names.get(id) ?? `Employee #${id}`, color: COLORS[i], values: pointsOf(data, id).map((p) => p.sales_cents),
  }]));

  return (
    <>
      <PartialCells cells={failedCells} className="text-xs" />
      <Section title="Employee sales" tip="Sales of every employee, according to your sales settings">
        <EmployeeSalesBars labels={labels} values={data ? (data.series ?? []).map((p) => p.sales_cents) : null} />
        <OtherCurrencies subs={data?.subtotals} />
      </Section>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_240px]">
        <Section title="Employee comparison" tip="Compare sales and performance of up to three employees">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            {slots.map((id, i) => (
              <span key={i} className="flex items-center gap-2">
                {i > 0 && <span className="text-fg-dim">-</span>}
                <IfSelect<string> aria-label={`Employee ${i + 1}`} className="w-[140px]" placeholder="Select" searchable
                  value={id == null ? null : String(id)}
                  onChange={(v) => setSlots((s) => s.map((x, j) => (j === i ? (v ? Number(v) : null) : x)))}
                  options={[{ value: "", label: "None" }, ...rows.map((r) => ({
                    value: String(r.employee_id), label: name(r), text: name(r),
                    disabled: slots.some((x, j) => j !== i && x === r.employee_id),
                  }))]} />
              </span>
            ))}
          </div>
          <LineChart height={COMPARE_H} labels={labels} message={LOADING} valueFmt={fmtCents} lines={compared}
            empty={(
              <p style={COMPARE_PLOT}
                className="absolute flex items-center justify-center px-2 text-center text-sm text-fg-dim">
                <span className="bg-bg px-1">Select up to three employees to compare</span>
              </p>
            )} />
        </Section>
        <SalesRanking rows={rows} pending={rowsPending} />
      </div>
    </>
  );
}

function EmployeeSalesBars({ labels, values }: { labels: string[]; values: number[] | null }) {
  const [ref, width] = useChartWidth();
  const hover = useChartHover<number>();
  const height = 270;
  const frame = plotFrame(width, height);
  const max = niceMax(Math.max(400, ...(values ?? [])), 4);
  const slot = (frame.R - frame.L) / Math.max(1, labels.length);
  const barWidth = Math.min(60, slot * 0.67);
  const xAt = (i: number) => frame.L + slot * (i + 0.5);
  const active = hover.active !== null && values && hover.active < values.length ? hover.active : null;
  return <div ref={ref} className="relative" {...hover.containerProps}>
    <ChartMessage message={values ? "" : LOADING} />
    <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} className="block">
      {values ? <>
        <ChartAxes W={width} H={height} max={max} labels={labels} xAt={xAt} />
        {active !== null && (
          <rect
            data-testid="chart-guide"
            x={xAt(active) - slot / 2}
            y={frame.T}
            width={slot}
            height={frame.B - frame.T}
            fill="currentColor"
            opacity={0.06}
            pointerEvents="none"
          />
        )}
        {values.map((value, i) => {
          const h = Math.max(0, value / max * (frame.B - frame.T));
          return <g key={i}>
            <rect role="img" aria-label={`${labels[i]}: ${fmtCents(value)}`} data-testid="sales-bar"
              x={xAt(i) - barWidth / 2} y={frame.B - h} width={barWidth} height={h} fill="#2f55ff"
              opacity={active !== null && active !== i ? 0.55 : 1} className="transition-opacity" />
            <rect data-testid="chart-hover" x={xAt(i) - slot / 2} y={frame.T} width={Math.max(slot, 1)}
              height={frame.B - frame.T} fill="transparent" aria-label={`${labels[i]}: ${fmtCents(value)}`}
              className="outline-none" {...hover.bind(i)}>
              <title>{`${labels[i]}\nEmployee sales: ${fmtCents(value)}`}</title>
            </rect>
          </g>;
        })}
      </> : <BlankChart W={width} H={height} />}
    </svg>
    {active !== null && values && (
      <ChartTooltip
        x={xAt(active)}
        y={frame.B - Math.max(0, values[active] / max * (frame.B - frame.T))}
        width={width}
        height={height}
        tipHeight={64}
      >
        <div className="font-medium">{labels[active]}</div>
        <div>{`Employee sales: ${fmtCents(values[active])}`}</div>
      </ChartTooltip>
    )}
  </div>;
}

const axisCount = (n: number) => String(Math.round(n));

function RowsLoading({ className }: { className?: string }) {
  return <p role="status" aria-label="Loading employees" className={cn("text-sm text-fg-dim", className)}>{LOADING}</p>;
}

function SalesRanking({ rows, pending }: { rows: ChattingStatsRow[]; pending: boolean }) {
  const [desc, setDesc] = useState(true);
  const [more, setMore] = useState(false);
  const sorted = [...rows].sort((a, b) => (desc ? b.sales_cents - a.sales_cents : a.sales_cents - b.sales_cents));
  return (
    <section aria-label="Sales ranking">
      <header className="flex items-center justify-between mb-4">
        <h3 className="text-[16px] font-medium text-fg">Sales ranking</h3>
        <button type="button" className="text-xs text-fg-dim hover:text-fg" onClick={() => setDesc((d) => !d)}>
          {desc ? "Descending ↓" : "Ascending ↑"}
        </button>
      </header>
      {pending ? <RowsLoading /> : sorted.length === 0 ? <EmptyState size="sm" /> : (
        <ol className="space-y-2">
          {sorted.slice(0, more ? undefined : 10).map((r, i) => (
            <li key={r.employee_id} className="flex items-center gap-3 text-sm">
              <span className={cn("h-5 w-5 shrink-0 rounded-full text-[11px] flex items-center justify-center",
                i < 3 ? "bg-[#2AD4AC] text-white" : "bg-bg-elev-2 text-fg-dim")}>{i + 1}</span>
              <span className="flex-1 truncate text-fg">{name(r)}</span>
              <span className="tabular-nums text-accent">{fmtCents(r.sales_cents)}</span>
            </li>
          ))}
        </ol>
      )}
      {sorted.length > 10 && !more && (
        <button type="button" className="mt-2 text-xs text-accent hover:underline" onClick={() => setMore(true)}>MORE&gt;&gt;</button>
      )}
    </section>
  );
}

export function EmployeePerformance({ data, error, bucket, rows, rowsPending, failedCells, onRetry }: ChartProps) {
  const [picked, setPicked] = useState<number | null>(null);
  if (error) return <ChartsError onRetry={onRetry} />;
  if (rowsPending) return <RowsLoading className="py-16" />;
  const top = rows.reduce<ChattingStatsRow | null>((t, r) => (!t || r.sales_cents > t.sales_cents ? r : t), null);
  const id = picked != null && rows.some((r) => r.employee_id === picked) ? picked : top?.employee_id ?? null;
  if (id == null) {
    return (
      <>
        <PartialCells cells={failedCells} className="text-xs" />
        <EmptyState text="No chatting in this window." className="py-16" />
      </>
    );
  }
  const points = data ? pointsOf(data, id) : null;
  const labels = labelsOf(data, bucket);
  const current = rows.find((r) => r.employee_id === id);
  return (
    <>
      <PartialCells cells={failedCells} className="text-xs" />
      <div className="flex items-center justify-between gap-3">
        <span className="inline-flex h-8 items-center rounded-[4px] bg-accent px-4 text-[14px] text-white">
          {current ? name(current) : `Employee #${id}`}
        </span>
        <IfSelect<string> aria-label="Employee" className="w-[200px]" searchable value={String(id)}
          onChange={(v) => setPicked(Number(v))}
          options={rows.map((r) => ({ value: String(r.employee_id), label: name(r), text: name(r) }))} />
      </div>
      <Section title="Sales" tip="Sales generated by the employee, according to your sales settings">
        <LineChart labels={labels} message={LOADING} valueFmt={fmtCents}
          lines={points ? [{ name: "Employee sales", color: COLORS[0], values: points.map((p) => p.sales_cents) }] : null} />
      </Section>
      <Section title="Message statistics" tip="Does not include mass messages or automated messages">
        <LineChart labels={labels} message={LOADING} fmt={axisCount} valueFmt={fmtInt}
          lines={points ? MESSAGE_LINES.map((l, i) => ({ name: l.name, color: COLORS[i],
            values: points.map((p) => p[l.key]) })) : null} />
      </Section>
    </>
  );
}

function Section({ title, tip, children }: { title: string; tip: string; children: React.ReactNode }) {
  return (
    <section aria-label={title}>
      <h3 className="mb-3 flex items-center gap-2 text-[16px] font-medium text-nav-fg-active">
        {title}
        <InfoTip text={tip} className="text-fg-dim" />
      </h3>
      {children}
    </section>
  );
}
