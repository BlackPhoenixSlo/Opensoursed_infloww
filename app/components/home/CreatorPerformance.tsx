"use client";


import { ArrowDownLeft, ArrowUpRight, Upload } from "lucide-react";

import { ChargebacksChart, EarningsHeatmap } from "@/components/home/CreatorPerfCharts";
import { fmtDollars } from "@/components/stats/chart";
import { EmptyState } from "@/components/ui/infloww";
import { UncountedSales } from "@/components/ui/UncountedSales";
import { hasUncounted, nothingCounted } from "@/lib/uncounted";
import type { ReferralsGap } from "@/hooks/useReferrals";
import type { PerModelRow } from "@/hooks/useStats";
import { growthOf, isLoss } from "@/lib/format";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

import { REFERRALS_FAILED } from "./netMissingNote";
import { Donut, PerfTitle, Sparkline, TrendBars } from "./ReportsCharts";
import {
  type Bucket, type Chan, type ColCtx, type Point, type View, CHANNELS, NO_CREATORS, SUMMARY_TEXT, cellText, creatorName, dailyOf, fmtIn,
  shownCents, statCol,
} from "./reportsMath";

const TOTAL_EARNINGS_COL = statCol("totalEarnings");
const PERF_CHANNELS: readonly { key: Chan | "all"; label: string }[] = [
  { key: "all", label: "All" },
  { key: "subscriptions", label: "Subscriptions" },
  { key: "tips", label: "Tips" },
  { key: "posts", label: "Posts" },
  { key: "messages", label: "Messages" },
  { key: "referrals", label: "Referrals" },
];
const PERF_COLORS: Record<Chan | "chargebacks", string> = {
  subscriptions: "#3467ff", tips: "#2ad4ac", posts: "#ff6868", messages: "#ffa553", referrals: "#34c2ff", chargebacks: "#ff7c71",
};
const PERF_SPARK = { up: "#2ad4ac", down: "#ff7c71" } as const;
const PERF_TIPS = {
  earnings: "Sales growth and trends of all Creator earnings",
  breakdown: "A detailed view of Creator earnings broken down by channel",
  heatmap: "Heat intensity shows the number of PPVs bought per time slot, identifying top performing days and hours within a week",
  chargebacks: "Growth and trends of earnings refunded from the Creator",
} as const;

export default function CreatorPerformance({
  ids, perModel, hideZero, setHideZero, perfAll, perfList, picked, setPickedId, exportAllowed, exportPerf,
  exportDisabled = false,
  perfChan, setPerfChan, perfView, perfRetry, perfPoints, perfBuckets, perfPrior, perfDaily, perfHeat, perfChargebacks,
  perfChargebacksCents, perfRefsShown, perfRefsGap, cur, colCtx,
}: {
  ids: { perfEarnings: string; perfBreakdown: string; perfHeatmap: string; perfChargebacks: string };
  perModel: { isPending: boolean; isError: boolean };
  hideZero: boolean; setHideZero: (v: boolean) => void;
  perfAll: PerModelRow[]; perfList: PerModelRow[]; picked: PerModelRow | null; setPickedId: (id: string) => void;
  exportAllowed: boolean; exportPerf: () => void;
  exportDisabled?: boolean;
  perfChan: Chan | "all"; setPerfChan: (c: Chan | "all") => void;
  perfView: View; perfRetry: () => void;
  perfPoints: Point[]; perfBuckets: Record<Bucket, number>; perfPrior: Partial<Record<Bucket, number>> | null;
  perfDaily: ReturnType<typeof dailyOf>; perfHeat: { weekday: number; hour: number; value: number }[]; perfChargebacks: Point[];
  perfChargebacksCents: number;
  // No Referrals figure: its figures are "-", never $0.00.
  perfRefsShown: boolean; perfRefsGap: ReferralsGap;
  cur: string; colCtx: ColCtx;
}) {
  const fmtRev = fmtIn(cur);
  const perfReady = perfView === "ready";
  const uncounted = [picked?.uncounted];
  const pickedCents = picked ? shownCents(picked, colCtx.net) : 0;
  const none = nothingCounted(uncounted, pickedCents);
  const perfFailed = (minHeight: number) => (
    <div className="flex items-center justify-center" style={{ minHeight }}>
      <EmptyState kind="error" text="Request failed" onRetry={perfRetry} />
    </div>
  );
  const perfChanSum = CHANNELS.reduce((a, c) => a + perfBuckets[c.key], 0);
  const rows: { key: Chan | "chargebacks"; label: string; cents: number; chan: Chan | null; shown: boolean }[] = [
    ...CHANNELS.map((c) => ({ key: c.key, label: c.label, cents: perfBuckets[c.key], chan: c.key,
      shown: perfReady && !none && (c.key !== "referrals" || perfRefsShown) })),
    { key: "chargebacks", label: "Chargebacks", cents: perfChargebacksCents, chan: null, shown: perfReady },
  ];
  const refsChartHidden = perfChan === "referrals" && !perfRefsShown;
  const figureColor = (cents: number) => (perfReady && isLoss(cents) ? "var(--color-err)" : "var(--color-fg)");
  return (
    <div className="flex flex-col md:flex-row text-[13px]">
      <aside className="md:w-[240px] shrink-0 px-4 md:pr-0 pt-2 md:pt-6 pb-4 md:sticky md:top-[calc(var(--chrome-top,0px)+var(--report-toolbar-h,52px))] md:self-start md:max-h-[calc(100dvh-var(--chrome-top,0px)-var(--report-toolbar-h,52px)-16px)] md:overflow-y-auto">
        <div role="group" aria-label="Creator list tools" title={EXTRA_LABEL} className="flex flex-col items-start gap-2 mb-3">
          <label className="flex items-center gap-2 text-sm cursor-pointer" style={{ color: "var(--color-fg)" }}>
            <input
              type="checkbox"
              checked={hideZero}
              onChange={(e) => setHideZero(e.target.checked)}
              style={{ accentColor: "var(--color-accent)" }}
            />
            Hide $0 creators
          </label>
          {perfAll.length > perfList.length && (
            <span className="text-xs" style={{ color: "var(--color-fg-dim)" }}>
              {`${perfAll.length - perfList.length} zero-revenue creator${perfAll.length - perfList.length === 1 ? "" : "s"} hidden`}
            </span>
          )}
          {exportAllowed && <button
            type="button"
            onClick={exportPerf}
            disabled={perfList.length === 0 || exportDisabled}
            className="inline-flex items-center gap-1 p-1.5 rounded-md min-h-7 text-sm font-medium disabled:opacity-50"
            style={{ color: "var(--color-fg)", background: "var(--color-bg-elev-1)" }}
          >
            <Upload size={16} aria-hidden />
            Export CSV
          </button>}
        </div>
        <ul aria-label="Creators" className="flex flex-col gap-1">
          {perfList.length === 0 ? (
            <li title={EXTRA_LABEL} className="text-sm py-2" style={{ color: "var(--color-fg-dim)" }}>
              {perModel.isPending ? "Loading…" : perModel.isError ? "Creators unavailable"
                : perfAll.length === 0 ? NO_CREATORS
                : `No creator earned in this window. Untick “Hide $0 creators” to see all ${perfAll.length}.`}
            </li>
          ) : perfList.map((m) => {
            const on = m.account_id === picked?.account_id;
            return (
              <li key={m.account_id}>
                <button
                  type="button"
                  aria-pressed={on}
                  onClick={() => setPickedId(m.account_id)}
                  className="w-full text-left px-3 py-2 rounded-md text-sm truncate"
                  style={{
                    color: on ? "var(--color-fg)" : "var(--color-fg-dim)",
                    background: on ? "color-mix(in srgb, var(--color-fg) 5.5%, transparent)" : "transparent",
                  }}
                >
                  {creatorName(m)}
                </button>
              </li>
            );
          })}
        </ul>
      </aside>

      <div className="flex-1 min-w-0 px-4 md:px-6 md:pt-6">
        <section aria-labelledby={ids.perfEarnings} className="mb-8">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
            <PerfTitle id={ids.perfEarnings} label="Earnings" tip={PERF_TIPS.earnings} />
            <div role="group" aria-label="Earnings channel" className="flex flex-wrap items-center gap-y-1">
              {PERF_CHANNELS.map((c) => (
                <button
                  key={c.key}
                  type="button"
                  aria-pressed={perfChan === c.key}
                  onClick={() => setPerfChan(c.key)}
                  className="h-6 px-2 mr-[15px] last:mr-0 rounded-md text-xs disabled:opacity-50 disabled:cursor-not-allowed"
                  style={{
                    color: perfChan === c.key ? "#fff" : "var(--color-fg)",
                    background: perfChan === c.key ? "var(--color-accent)" : "var(--color-bg-elev-1)",
                  }}
                >
                  {c.label}
                </button>
              ))}
            </div>
          </div>
          {perfReady && picked && (
            <UncountedSales entries={uncounted} cents={pickedCents}>
              {hasUncounted(uncounted) && (
                <span className="text-lg font-bold">Total earnings {cellText(TOTAL_EARNINGS_COL, picked, colCtx)}</span>
              )}
            </UncountedSales>
          )}
          {perfView === "error" ? perfFailed(336) : (
            <TrendBars
              height={336}
              fmt={perfChan === "referrals" ? fmtDollars : fmtRev}
              perf
              points={perfReady && !refsChartHidden ? perfPoints : null}
              message={perfView === "loading" ? SUMMARY_TEXT.loading
                : !refsChartHidden ? "" : perfRefsGap === "all" ? REFERRALS_FAILED : SUMMARY_TEXT.loading}
            />
          )}
        </section>

        <section aria-labelledby={ids.perfBreakdown} className="mb-8">
          <div className="flex items-center justify-between mb-4">
            <PerfTitle id={ids.perfBreakdown} label="Earnings breakdown" tip={PERF_TIPS.breakdown} />
          </div>
          {perfView === "error" ? perfFailed(250) : (
            <div className="flex flex-col md:flex-row border rounded-lg" style={{ borderColor: "var(--color-border)" }}>
              <div className="flex-1 min-w-0 p-4">
                <Donut
                  perf
                  fmt={fmtRev}
                  slices={perfReady ? CHANNELS.map((c) => ({ color: PERF_COLORS[c.key], cents: perfBuckets[c.key], label: c.label })) : null}
                />
                <ul aria-label="Earnings breakdown legend" className="flex flex-wrap">
                  {rows.map((c) => (
                    <li key={c.key} className="w-1/3 mb-2 flex flex-col">
                      <span className="flex items-center text-xs font-semibold leading-4 tracking-[0.15px] mb-2" style={{ color: "var(--color-fg-dim)" }}>
                        <span className="w-[7px] h-[7px] rounded-full mr-1.5 shrink-0" style={{ background: PERF_COLORS[c.key] }} aria-hidden />
                        {c.label}
                      </span>
                      <span className="text-lg font-bold leading-[22px] px-2" style={{ color: figureColor(c.cents) }}>
                        {!c.shown ? "-" : c.key === "referrals" ? fmtDollars(c.cents) : fmtRev(c.cents)}
                      </span>
                      <span className="text-sm font-semibold leading-5 px-2" style={{ color: "var(--color-fg-dim)" }}>
                        {c.shown && c.chan
                          ? `${(perfChanSum > 0 ? (100 * c.cents) / perfChanSum : 0).toFixed(2)}%` : "-"}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
              <ul aria-label="Earnings growth" className="md:w-[314px] border-t md:border-t-0 md:border-l" style={{ borderColor: "var(--color-border)" }}>
                {rows.map((c) => {
                  const g = c.shown && c.chan ? growthOf(c.cents, perfPrior?.[c.chan]) : { text: "-", dir: null };
                  return (
                    <li
                      key={c.key}
                      className="h-[62px] flex items-center justify-between px-[15px] border-b last:border-b-0"
                      style={{ borderColor: "var(--color-border)" }}
                    >
                      <span className="flex flex-col min-w-0">
                        <span className="inline-flex items-center">
                          <span className="text-base font-semibold leading-5 mr-1 tabular-nums" style={{ color: figureColor(c.cents) }}>
                            {!c.shown ? "-" : c.key === "referrals" ? fmtDollars(c.cents) : fmtRev(c.cents)}
                          </span>
                          <span
                            className="inline-flex items-center text-xs font-bold leading-4"
                            style={{ color: g.dir === "up" ? "var(--color-ok)" : g.dir === "down" ? "var(--color-pink)" : "var(--color-fg)" }}
                          >
                            {g.dir && (g.dir === "up"
                              ? <ArrowUpRight size={12} className="mr-1" role="img" aria-label="rising" />
                              : <ArrowDownLeft size={12} className="mr-1" role="img" aria-label="falling" />)}
                            {g.text}
                          </span>
                        </span>
                        <span className="text-xs font-semibold leading-5 capitalize max-w-[150px] truncate" style={{ color: "var(--color-fg-dim)" }}>
                          {c.label}
                        </span>
                      </span>
                      {c.shown && c.chan && (
                        <Sparkline values={perfDaily.byChan(c.chan)} color={g.dir === "down" ? PERF_SPARK.down : PERF_SPARK.up} />
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </section>

        <section aria-labelledby={ids.perfHeatmap} className="mb-8">
          <div className="flex items-center justify-between mb-4">
            <PerfTitle id={ids.perfHeatmap} label="Earnings heatmap" tip={PERF_TIPS.heatmap} />
          </div>
          {perfView === "error" ? perfFailed(300) : (
            <EarningsHeatmap cells={perfReady ? perfHeat : null} message={perfView === "loading" ? SUMMARY_TEXT.loading : ""} fmt={fmtRev} />
          )}
        </section>

        <section aria-labelledby={ids.perfChargebacks} className="mb-8">
          <div className="flex items-center justify-between mb-4">
            <PerfTitle id={ids.perfChargebacks} label="Chargebacks" tip={PERF_TIPS.chargebacks} />
          </div>
          {perfView === "error" ? perfFailed(250) : (
            <ChargebacksChart
              points={perfReady ? perfChargebacks : null}
              fmt={fmtRev}
              message={perfView === "loading" ? SUMMARY_TEXT.loading : ""}
            />
          )}
        </section>
      </div>
    </div>
  );
}
