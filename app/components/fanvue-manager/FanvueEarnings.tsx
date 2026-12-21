"use client";

import { useQuery } from "@tanstack/react-query";
import { useReducer } from "react";

import { StatCard } from "@/components/home/ReportsCharts";
import { IfButton, IfCard, IfRangePicker, IfSegmented } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { Badge } from "@/components/ui/primitives";
import { fanvueQuery, refusalOf, toCents, useFanvueReads, type ReadFailure } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import {
  buildEarningsListQuery, buildEarningsQuery, chartPoints, EARN_SOURCES, EARNINGS_LIST_INITIAL, earningRows, earningsInitial,
  earningsListView, earningsMore, earningsView, kindLabel, selectEarnings, sourceOf, statementOf, syncPausedLine, TIMEFRAMES,
  type EarningRow, type EarnSource, type Timeframe,
} from "./earningsView";
import { useFanvueCreator } from "./fanvueCreator";
import { localDay } from "./fanvueDays";
import { rangeRefusal } from "./fanvueListView";
import { InventoryLink } from "./FanvueGenericPages";
import { chartSkeleton, PointsChart } from "./FanvueInsights";
import { GROSS_NOTE, kindTiles } from "./insightsView";
import { ReadFrame } from "./ReadFrame";

const SOURCES: IfOption<EarnSource>[] = EARN_SOURCES.map(({ value, label }) => ({ value, label }));
const TIMEFRAME_OPTIONS: IfOption<Timeframe>[] = TIMEFRAMES.map(({ value, label }) => ({ value, label }));
const NO_SALES = "No Fanvue sales in this range.";
const money = (cents: number | null) => (cents == null ? "—" : fmtPrice(cents));

const allLacks = (...errs: unknown[]): ReadFailure | undefined => {
  const fs = errs.map(refusalOf);
  return fs.every((f) => f?.kind === "lacks") ? fs[0] : undefined;
};

const monthLabel = (ym: string) => new Date(`${ym}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const dayLabel = (day: string | null) =>
  day ? new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }) : "No date";

const UNSENT = { revenue: { from: "", to: "" }, payoutStats: {}, earningsChart: {} };

export function SyncPaused({ className }: { className?: string }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const line = syncPausedLine(useQuery(fanvueQuery(reads, accountId, "ingestHealth")).data, accountId);
  return line ? <p className={cn("text-[13px] text-warn", className)}>{line}</p> : null;
}

export function FanvueEarnings() {
  const [view, dispatch] = useReducer(earningsView, localDay(), earningsInitial);
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const query = buildEarningsQuery(view);
  const args = query ?? UNSENT;
  const live = { enabled: !!accountId && query !== null };
  const byKind = useQuery({ ...fanvueQuery(reads, accountId, "revenue", args.revenue), ...live });
  const stats = useQuery({ ...fanvueQuery(reads, accountId, "payoutStats", args.payoutStats), ...live });
  const chart = useQuery({ ...fanvueQuery(reads, accountId, "earningsChart", args.earningsChart), ...live });
  const source = useManagerControl("/settings/payouts/earnings-and-payouts#source", { refusal: allLacks(chart.error, stats.error) });
  const rangeRefused = allLacks(byKind.error, stats.error, chart.error);
  const range = useManagerControl("/settings/payouts/earnings-and-payouts#range", { refusal: rangeRefused });
  const tiles = useManagerControl("/settings/payouts/earnings-and-payouts#tiles", { refusal: refusalOf(byKind.error) });
  const charts = useManagerControl("/settings/payouts/earnings-and-payouts#chart", { refusal: refusalOf(chart.error) });
  const statement = useManagerControl("/settings/payouts/earnings-and-payouts#statement", { refusal: refusalOf(stats.error) });
  const refused = rangeRefusal(view.range);
  const points = chartPoints(chart.data, view.filter);
  const label = sourceOf(view.filter).label;
  return (
    <div className="flex flex-col">
      <SyncPaused className="px-4 pt-4 lg:px-6" />
      <div className="flex flex-wrap items-center gap-3 px-4 pt-4 lg:px-6">
        {source && (
          <div className="relative max-w-full">
            <IfSegmented aria-label="Source" options={SOURCES} value={view.filter} optionProps={source.props} className="max-w-full flex-wrap [&>button]:max-sm:px-2.5"
              onChange={(f) => !source.greyed && dispatch({ type: "setFilter", filter: f })} />
            {source.note}
          </div>
        )}
        {range && (range.greyed ? (
          <ControlButton id="/settings/payouts/earnings-and-payouts#range" refusal={rangeRefused}>Date range</ControlButton>
        ) : (
          <span className="relative inline-flex max-lg:w-full">
            <IfRangePicker from={view.range?.from} to={view.range?.to} className="max-lg:w-full" control="/settings/payouts/earnings-and-payouts#range"
              onChange={(r) => dispatch({ type: "setRange", range: r })} />
          </span>
        ))}
        <div className="flex flex-wrap items-center gap-3 lg:ml-auto">
          <InventoryLink pattern="/settings/payouts/earnings-and-payouts/list" className="text-[14px] text-accent hover:text-accent-hover">
            All earnings
          </InventoryLink>
          <ControlButton id="/settings/payouts/earnings-and-payouts#payout-history">Payouts</ControlButton>
          <ControlButton id="/settings/payouts/earnings-and-payouts#payout-drawer">Payout details</ControlButton>
        </div>
      </div>
      {refused ? (
        <p role="alert" className="px-4 pt-4 text-[14px] text-fg-dim lg:px-6">{refused}</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 p-4 lg:p-6">
          {tiles && (
            <section aria-label="Earnings by kind" className="relative" {...tiles.props}>
              <ReadFrame query={byKind} isEmpty={(d) => d.rows.length === 0} empty={NO_SALES} failed="Couldn't load earnings.">
                {(d) => (
                  <>
                    <ul className="flex flex-col gap-3 lg:flex-row lg:gap-0">
                      {kindTiles(d.rows).map((t) => (
                        <StatCard key={t.label} label={t.label} value={fmtPrice(t.gross)} valueTitle={`Net ${money(t.net)}`} />
                      ))}
                    </ul>
                    <p className="mt-2 text-[12px] text-fg-dim">{GROSS_NOTE}</p>
                  </>
                )}
              </ReadFrame>
              {tiles.note}
            </section>
          )}
          {charts && (
            <section aria-label="Earnings chart" className="relative" {...charts.props}>
              <IfCard title={`Net earnings · ${label}`}>
                <ReadFrame query={chart} isEmpty={() => points.length === 0} skeleton={chartSkeleton}
                  empty="No earnings from this source in this range." failed="Couldn't load the earnings chart.">
                  {() => <PointsChart name={label} labels={points.map((p) => p.date)} values={points.map((p) => toCents(p.count))} cents />}
                </ReadFrame>
              </IfCard>
              {charts.note}
            </section>
          )}
          {statement && (
            <section aria-label="Totals by month" className="relative" {...statement.props}>
              <IfCard title="Totals">
                <ReadFrame query={stats} isEmpty={(d) => Object.keys(d.list.months ?? {}).length === 0 && Object.keys(d.list.total ?? {}).length === 0}
                  empty="No payout stats in this range." failed="Couldn't load payout stats.">
                  {(d) => <StatementBody s={statementOf(d, view.filter)} label={label} />}
                </ReadFrame>
              </IfCard>
              {statement.note}
            </section>
          )}
        </div>
      )}
    </div>
  );
}

function StatementBody({ s, label }: { s: ReturnType<typeof statementOf>; label: string }) {
  return (
    <div className="mt-3 flex flex-col gap-3 text-[14px]">
      <p className="text-fg">
        {label}: {money(s.gross)} gross · {money(s.net)} net
      </p>
      {s.months.length > 0 && (
        <ul aria-label="By month, all sources" className="flex flex-col divide-y divide-border">
          {s.months.map((m) => (
            <li key={m.month} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span className="text-fg">{monthLabel(m.month)}</span>
              <span className="tabular-nums text-fg-dim">{money(m.gross)} gross · {money(m.net)} net</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function FanvueEarningsList() {
  const [view, dispatch] = useReducer(earningsListView, EARNINGS_LIST_INITIAL);
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery(fanvueQuery(reads, accountId, "revenue", buildEarningsListQuery(view, localDay())));
  const refusal = refusalOf(q.error);
  const timeframe = useManagerControl("/settings/payouts/earnings-and-payouts/list#timeframe", { refusal });
  const type = useManagerControl("/settings/payouts/earnings-and-payouts/list#type", { refusal });
  const rows = useManagerControl("/settings/payouts/earnings-and-payouts/list#rows", { refusal });
  return (
    <div className="flex flex-col gap-4 p-4 lg:p-6">
      <div className="flex flex-wrap items-center gap-3">
        {timeframe && (
          <div className="relative max-w-full">
            <IfSegmented aria-label="Timeframe" options={TIMEFRAME_OPTIONS} value={view.tab} optionProps={timeframe.props} className="max-w-full flex-wrap [&>button]:max-sm:px-2.5"
              onChange={(t) => !timeframe.greyed && dispatch({ type: "setTab", tab: t })} />
            {timeframe.note}
          </div>
        )}
        {type && (
          <div className="relative max-w-full">
            <IfSegmented aria-label="Type" options={SOURCES} value={view.filter} optionProps={type.props} className="max-w-full flex-wrap [&>button]:max-sm:px-2.5"
              onChange={(f) => !type.greyed && dispatch({ type: "setFilter", filter: f })} />
            {type.note}
          </div>
        )}
      </div>
      {rows && (
        <section aria-label="Earnings" className="relative flex flex-col gap-3" {...rows.props}>
          <ReadFrame query={q} isEmpty={(d) => earningRows(d).length === 0} empty={NO_SALES} failed="Couldn't load earnings.">
            {(d) => {
              const { shown, total } = selectEarnings(earningRows(d), view);
              return (
                <>
                  <EarningsRows shown={shown} total={total} />
                  {shown.length < total && (
                    <IfButton className="self-center" onClick={() => dispatch(earningsMore(shown.length))} {...rows.props}>Load more</IfButton>
                  )}
                </>
              );
            }}
          </ReadFrame>
          {rows.note}
        </section>
      )}
    </div>
  );
}

function EarningsRows({ shown, total }: { shown: EarningRow[]; total: number }) {
  if (total === 0) return <p className="text-[14px] text-fg-dim">No earnings of this type in this timeframe.</p>;
  return (
    <>
      <p className="text-[14px] text-fg-dim">{shown.length} of {total} shown</p>
      <ul className="flex flex-col gap-3">
        {shown.map((r) => (
          <li key={`${r.day ?? ""}|${r.kind ?? ""}`} className="flex flex-col gap-1 rounded-[12px] bg-bg-elev-1 p-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-2 text-[14px]">
              <Badge>{kindLabel(r.kind)}</Badge>
              <span className="text-fg-dim">{dayLabel(r.day)}</span>
              <span className="text-fg-dim">· {r.count} {r.count === 1 ? "sale" : "sales"}</span>
            </div>
            <div className="flex items-baseline gap-2 tabular-nums">
              <span className="text-[14px] font-medium text-fg">{fmtPrice(r.total_cents)}</span>
              <span className="text-[12px] text-fg-dim">Net {money(r.net_cents)}</span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}
