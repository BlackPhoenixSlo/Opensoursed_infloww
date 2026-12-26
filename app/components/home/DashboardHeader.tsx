"use client";


import { createContext, useCallback, useContext, useDeferredValue, useMemo, useState, type ReactNode } from "react";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";

import {
  dayIn, referralsAsRevenue, referralsGap, referralsRefreshing, referralsTotal, useReferrals, type ReferralsQuery,
} from "@/hooks/useReferrals";
import type { EmployeeSalesResp } from "@/hooks/useStats";
import { useAppliedSettings } from "@/lib/appliedSettings";
import { usePrincipalId } from "@/hooks/useEmployeeKey";
import { periodWindow, todayISO, type Period } from "@/lib/dateRange";
import { fmtCents, isLoss, money } from "@/lib/format";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { EmployeeSalesChart } from "./EmployeeSalesChart";
import { PartialMark } from "./PartialMark";
import { oneCurrency, type OneCurrency } from "./oneCurrency";
import { type Channel, TILE_ICON } from "./tileIcons";
import { PartialCells, retryFailed } from "@/components/ui/PartialCells";
import { acrossCellsPartial, type CellPartial, mergePerEmployee } from "@/lib/cellStats";
import { mergeReportRevenue, type ReportRevResp, type ReportRevRow } from "@/lib/cellReads";
import { utcOffsetLabel } from "@/lib/utcOffset";
import { cn } from "@/lib/utils";
import { useTabParam } from "@/hooks/useTabParam";
import { OnlyfansLine } from "@/components/shell/inflowwIcons";
import { EmptyState, IfCard, IfSegmented, IfSelect } from "@/components/ui/infloww";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  control, DEFAULT_BASIS, DEFAULT_PERIOD, isPeriod, PERIOD_TABS, type Basis, type DashboardControlKey,
} from "@/components/home/dashboardControls";
import {
  CHARGEBACKS_UNAVAILABLE, netMissingNote, REFERRALS_FAILED, REFERRALS_UNAVAILABLE, TOTAL_PARTIAL,
} from "@/components/home/netMissingNote";
import { InfoTip } from "@/components/ui/InfoTip";
import { OtherCurrencies } from "@/components/ui/OtherCurrencies";
import { UncountedSales } from "@/components/ui/UncountedSales";
import { uncountedIn } from "@/lib/uncounted";


export const WHITE = "text-white [html[data-theme=light]_&]:text-fg";

const TILE_TIP: Record<Channel | "total", string> = {
  total: "Everything your managed Creators earned in this period: all sales plus referrals, gross or net as picked on "
    + "the right. Counts sales OnlyFans hasn't cleared yet; charged-back sales are left out.",
  subscriptions: "New subscriptions and renewals in this period.",
  tips: "Tips fans sent in chat and on posts in this period.",
  posts: "Paid post unlocks in this period.",
  referrals: "Earnings from creator referrals in this period.",
  messages: "Paid message unlocks and paid customs sold in chat in this period.",
  chargebacks: "Sales in this period that fans later charged back or refunded, shown below zero. Already left out of Total earnings.",
};
const BASIS_TIP = "Gross: what fans paid. Net: what the Creators keep after OnlyFans' fee.";

// Keep in sync with service/stats_employees.py SERIES_MESSAGE_KINDS / SERIES_TIP_KINDS (messages, tips).
const CHANNEL_KINDS: Partial<Record<Channel, readonly string[]>> = {
  subscriptions: ["subscription", "rebill"],
  messages: ["ppv_message", "custom"],
  posts: ["ppv_post"],
  tips: ["tip", "tip_post"],
};

const rowsOf = (d: ReportRevResp | undefined): ReportRevRow[] => (Array.isArray(d?.rows) ? d.rows : []);

const cents = (r: ReportRevRow, basis: Basis) => (basis === "Net" ? r.net_cents ?? 0 : r.total_cents);

const label = (key: DashboardControlKey) => control(key).labels[0];

function Info({ k }: { k: DashboardControlKey }) {
  return (
    <InfoTip data-control={k} text={label(k)} className="text-fg-dim" />
  );
}

function Shimmer({ what, className }: { what: string; className: string }) {
  return (
    <span role="status" aria-label={`Loading ${what}`} data-loading className="flex items-center">
      <Skeleton className={className} />
    </span>
  );
}

function TileIcon({ k }: { k: Channel }) {
  const { Icon, rgb } = TILE_ICON[k];
  return (
    <span
      aria-hidden
      data-icon={k}
      className="w-[45px] h-[45px] rounded-full shrink-0 flex items-center justify-center"
      style={{ background: `rgba(${rgb}, 0.1)` }}
    >
      <Icon size={22} strokeWidth={1.75} style={{ color: `rgb(${rgb})` }} />
    </span>
  );
}

function Figure({ text, refreshing = false, partial }: { text: string; refreshing?: boolean; partial?: string }) {
  const sign = text.startsWith("$") ? "$" : "";
  return (
    <span className="flex items-start gap-1">
      <span data-figure aria-busy={refreshing || undefined} title={refreshing ? "Refreshing…" : partial}
        className={cn("font-bold text-accent tabular-nums transition-opacity", refreshing && "opacity-60")}>
        <span className="text-[25px] leading-[15px]">{sign}</span>
        <span className="text-[34px] leading-[45px]">{text.slice(sign.length)}</span>
      </span>
      {partial && <PartialMark reason={partial} className="text-[20px] leading-[28px] font-bold" />}
    </span>
  );
}

interface Tiles {
  revenue: UseQueryResult<ReportRevResp>; referrals: ReferralsQuery; reversed: UseQueryResult<ReportRevResp>;
  ready: boolean; basis: Basis; one: OneCurrency;
}

// Whole-dollar figures are the house choice, deliberately unlike the bundle's two decimals.
function ChannelTile({ k, tiles }: { k: Channel; tiles: Tiles }) {
  const kinds = CHANNEL_KINDS[k];
  const { revenue, referrals, reversed, ready, basis, one } = tiles;
  const chargebacks = k === "chargebacks";
  const [earned, back] = one.reads([{ data: revenue.data }, { data: reversed.data }]);
  // Chargebacks: reversals below zero; Total already leaves them out.
  const sum = chargebacks ? -rowsOf(back.data).reduce((s, r) => s + cents(r, basis), 0)
    : kinds ? rowsOf(earned.data)
      .filter((r) => r.kind !== null && kinds.includes(r.kind))
      .reduce((s, r) => s + cents(r, basis), 0) : referralsTotal(referrals.data);
  const gap = k === "referrals" ? referralsGap(referrals) : "none";
  const read = chargebacks ? reversed : kinds ? revenue : referrals;
  const cur = kinds || chargebacks ? one.cur : "USD";
  const dash = (chargebacks && reversed.isError) || gap === "all";
  const busy = read.isFetching || (k === "referrals" && referralsRefreshing(referrals.data));
  return (
    <div
      data-control={k}
      title={gap === "all" ? REFERRALS_FAILED : gap === "some" ? REFERRALS_UNAVAILABLE
        : chargebacks && reversed.isError ? CHARGEBACKS_UNAVAILABLE : undefined}
      className="flex items-center justify-between gap-2 ml-[35.5px] mr-[38.5px]"
    >
      <div className="flex flex-col shrink-0">
        {!ready || read.isPending ? (
          <span className="h-[28px] flex items-center"><Shimmer what={label(k)} className="h-[21px] w-16" /></span>
        ) : dash ? (
          <span data-figure className={cn("text-[21px] leading-[28px] font-bold", WHITE)}>-</span>
        ) : (
          <span
            data-figure
            aria-busy={busy || undefined}
            className={cn("text-[21px] leading-[28px] font-bold tabular-nums transition-opacity", isLoss(sum) ? "text-err" : WHITE, busy && "opacity-60")}
          >
            {money(sum, cur, fmtCents)}
          </span>
        )}
        {chargebacks && ready && !reversed.isPending && !dash
          && <OtherCurrencies subs={one.others([{ data: reversed.data }], basis === "Net", -1)} own={null} />}
        <span className="flex items-center gap-1 text-[12px] leading-[17px] text-[#808080]">
          {label(k)}<InfoTip text={TILE_TIP[k]} iconClassName="h-3 w-3" />
        </span>
      </div>
      <TileIcon k={k} />
    </div>
  );
}

function ChannelColumn({ top, bottom, tiles, first = false }: {
  top: Channel; bottom: Channel; tiles: Tiles; first?: boolean;
}) {
  return (
    <div
      className={cn(
        "flex-1 min-w-0 md:h-[177px] flex flex-col justify-center gap-4 md:gap-[56px] py-4 md:py-0",
        "border-t xl:border-t-0 md:border-l border-border",
        first && "md:border-l-0 xl:border-l",
      )}
    >
      <ChannelTile k={top} tiles={tiles} />
      <ChannelTile k={bottom} tiles={tiles} />
    </div>
  );
}

function EmptyAxes() {
  const ticks = [1, 0.8, 0.6, 0.4, 0.2, 0];
  return (
    <svg data-empty-axes role="img" aria-label="No employee sales in this period" className="block h-[350px] w-full">
      {ticks.map((t, i) => {
        const y = `${4 + (i * 92) / (ticks.length - 1)}%`;
        return (
          <g key={t}>
            <text x="0" y={y} dy="4" className="fill-muted text-[12px]">{String(t)}</text>
            <line x1="32" x2="100%" y1={y} y2={y} className="stroke-border" strokeDasharray="4 4" />
          </g>
        );
      })}
    </svg>
  );
}

function EmployeeSales({ sales, ready, tz }: { sales: UseQueryResult<EmployeeSalesResp>; ready: boolean; tz: string }) {
  if (!ready || sales.isPending) {
    return (
      <div role="status" aria-label={`Loading ${label("employeeSales")}`} className="h-[350px] flex items-center justify-center">
        <Loader2 size={20} className="animate-spin text-accent" aria-hidden />
      </div>
    );
  }
  if (sales.isError) {
    return (
      <div data-retry className="min-h-[300px] flex items-center justify-center">
        <EmptyState
          kind="error"
          text={`Couldn't load ${label("employeeSales")}: ${sales.error.message}`}
          onRetry={() => void sales.refetch()}
        />
      </div>
    );
  }
  const points = sales.data.series;
  if (points.length === 0) return <EmptyAxes />;
  return (
    <div aria-busy={sales.isFetching || undefined} className={cn("transition-opacity", sales.isFetching && "opacity-60")}>
      <EmployeeSalesChart points={points} today={todayISO(tz)} />
    </div>
  );
}

interface DashboardPeriod {
  from: string; to: string; ready: boolean; reportTz: string | null;
}

interface DashboardPeriodSelect {
  period: Period; pick: (p: Period) => void;
}

const PeriodContext = createContext<DashboardPeriod | null>(null);
const PeriodSelectContext = createContext<DashboardPeriodSelect | null>(null);

export function useDashboardPeriod(): DashboardPeriod {
  const value = useContext(PeriodContext);
  if (!value) throw new Error("DashboardHeader and EmployeeSalesCard need a DashboardPeriodProvider");
  return value;
}

export function DashboardPeriodProvider({ children }: { children: ReactNode }) {
  const [period, setPeriod] = useState<Period>(DEFAULT_PERIOD);
  useTabParam("window", isPeriod, setPeriod);
  const dataPeriod = useDeferredValue(period);
  const applied = useAppliedSettings();
  const reportTz = applied.data?.preferences?.report_tz ?? null;
  const weekStart = applied.data?.preferences?.week_start ?? "monday";
  const ready = !applied.isPending;
  const [from, to] = useMemo(() => periodWindow(dataPeriod, reportTz, weekStart), [dataPeriod, reportTz, weekStart]);
  const pick = useCallback((p: Period) => {
    setPeriod(p);
    const url = new URL(window.location.href);
    url.searchParams.set("window", p);
    window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
  }, []);
  const selectValue = useMemo(() => ({ period, pick }), [period, pick]);
  const windowValue = useMemo(() => ({ from, to, ready, reportTz }), [from, to, ready, reportTz]);
  return (
    <PeriodSelectContext.Provider value={selectValue}>
      <PeriodContext.Provider value={windowValue}>{children}</PeriodContext.Provider>
    </PeriodSelectContext.Provider>
  );
}

const PERIOD_OPTIONS = PERIOD_TABS.map((t) => ({ value: t.period, label: <span data-track="dash-period" data-control={t.key}>{t.labels[0]}</span> }));

export function DashboardPeriodTabs() {
  const value = useContext(PeriodSelectContext);
  if (!value) throw new Error("DashboardPeriodTabs needs a DashboardPeriodProvider");
  const { period, pick } = value;
  return (
    <IfSegmented
      aria-label="Period"
      value={period}
      onChange={pick}
      options={PERIOD_OPTIONS}
      className={cn(
        "w-full md:w-auto max-md:*:flex-1 max-md:*:px-1 md:*:mr-[5px] md:*:last:mr-0",
        "max-md:*:h-auto max-md:*:min-h-6 max-md:*:whitespace-normal max-md:*:leading-tight max-md:*:py-0.5",
        "[&>button:hover]:text-accent [&>button[aria-checked=false]:hover]:bg-bg-elev-2/60",
      )}
    />
  );
}

export function EmployeeSalesCard() {
  const { from, to, ready, reportTz } = useDashboardPeriod();
  const principalId = usePrincipalId();
  const tz = reportTz ?? Intl.DateTimeFormat().resolvedOptions().timeZone;
  const sales = useQuery<EmployeeSalesResp>({
    queryKey: ["dashboard", "per-employee", "daily", principalId, from, to, tz],
    queryFn: async () => {
      const qs = new URLSearchParams({ from, to, include_series: "true", tz });
      const res = await acrossCellsPartial<EmployeeSalesResp>(`/admin/stats/per-employee?${qs.toString()}`, mergePerEmployee);
      if (!Array.isArray(res?.series)) throw new Error("the answer has no daily series");
      return res;
    },
    enabled: ready,
    staleTime: 30_000,
  });
  const retrySales = () => void sales.refetch();
  return (
    <IfCard data-control="employeeSales" aria-labelledby="dash-employee-sales-title" className="min-w-0 md:h-[426px]">
      <div className="flex items-center mb-4">
        <h2 id="dash-employee-sales-title" className={cn("text-[16px] font-medium mr-[9px]", WHITE)}>
          {label("employeeSales")}
        </h2>
        <Info k="employeeSalesTip" />
      </div>
      <PartialCells cells={sales.data?.failedCells} className="mb-2 text-xs" onRetry={retrySales} />
      <EmployeeSales sales={sales} ready={ready} tz={tz} />
    </IfCard>
  );
}

const BASIS_OPTIONS = control("basis").labels.map((l) => ({ value: l.split(" ")[0] as Basis, label: l }));

export default function DashboardHeader() {
  const { from, to, ready, reportTz } = useDashboardPeriod();
  const [basis, setBasis] = useState<Basis>(DEFAULT_BASIS);
  const principalId = usePrincipalId();

  // principalId keeps one login's saved figure from another's; include_net only adds keys (total_cents is Gross), so the basis is not in the key.
  const byKind = (reversedOnly: boolean) => ({
    queryKey: ["dashboard", reversedOnly ? "revenue-reversed-by-kind" : "revenue-by-kind", principalId, from, to],
    queryFn: () => {
      const qs = new URLSearchParams({ from, to, group_by: "kind", include_net: "true" });
      if (reversedOnly) qs.set("status", "reversed");
      return acrossCellsPartial<ReportRevResp>(`/admin/stats/revenue?${qs.toString()}`, mergeReportRevenue);
    },
    enabled: ready,
    staleTime: 30_000,
  });
  const revenue = useQuery<ReportRevResp & CellPartial>(byKind(false));
  const reversed = useQuery<ReportRevResp & CellPartial>(byKind(true));

  const referrals = useReferrals(dayIn(from, reportTz), dayIn(to, reportTz), null, ready);
  // Total shows without waiting on referrals (an OF read per Creator) and takes them in when they land.
  const refRead: { data?: ReportRevResp } = { data: referrals.data && referralsAsRevenue(referrals.data).kind };
  const one = oneCurrency([{ data: revenue.data }, { data: reversed.data }, refRead], [], revenue.data?.currency ?? "USD");
  const cur = one.cur;
  const totalCents = one.reads([{ data: revenue.data }, refRead]).flatMap((q) => rowsOf(q.data))
    .reduce((sum, r) => sum + cents(r, basis), 0);
  const netMissing = basis === "Net" && revenue.isSuccess
    ? [...rowsOf(revenue.data), ...(reversed.isSuccess ? rowsOf(reversed.data) : [])]
      .reduce((n, r) => n + (r.net_missing_count ?? 0), 0)
    : 0;
  const tiles: Tiles = { revenue, referrals, reversed, ready, basis, one };
  const retryTotals = retryFailed(revenue, reversed, referrals);
  const others = one.others([{ data: revenue.data }, refRead], basis === "Net");
  const uncounted = Object.values(revenue.data?.uncounted ?? {}).map((e) => uncountedIn(e, to));

  return (
    <IfCard aria-labelledby="dash-earnings-title">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center min-w-0">
          <h2 id="dash-earnings-title" data-control="title" className={cn("text-[16px] font-medium mr-[9px]", WHITE)}>
            {label("title")}
          </h2>
          <Info k="titleTip" />
          <span className="ml-2 inline-flex items-center whitespace-nowrap">
            <span
              data-control="timeZone"
              className="text-[14px] p-[5px] rounded-[5px] translate-y-px text-fg-dim tabular-nums"
            >
              {ready ? utcOffsetLabel(reportTz) : label("timeZone")}
            </span>
            <span className="ml-1"><Info k="timeZoneTip" /></span>
          </span>
        </div>
        <div data-testid="dashboard-filters" className="flex flex-wrap items-center gap-3 max-md:w-full">
          <span data-control="basis" className="flex items-center gap-2">
            <IfSelect size="lg" aria-label="Earnings" value={basis} options={BASIS_OPTIONS} onChange={setBasis}
              className="w-[160px]" />
            <InfoTip text={BASIS_TIP} className="text-fg-dim" />
          </span>
          <DashboardPeriodTabs />
        </div>
      </div>

      {revenue.isError ? (
        <div data-control="total" className="mt-4 md:min-h-[177px] flex items-center justify-center">
          <EmptyState
            kind="error"
            text={`Couldn't load ${label("total")}: ${revenue.error.message}`}
            onRetry={() => void revenue.refetch()}
          />
        </div>
      ) : (
        <div className="mt-4 flex flex-col xl:flex-row">
          <div data-control="total" className="xl:flex-1 min-w-0 md:h-[177px] flex flex-col justify-center pl-6 py-4 md:py-0">
            <span aria-hidden data-icon="total" className="w-[45px] h-[45px] rounded-full bg-accent flex items-center justify-center">
              <OnlyfansLine size={26} className="text-white" />
            </span>
            <span className="flex items-center gap-1 text-[12px] leading-[15px] font-medium mt-[18px] mb-3 text-[#1890ff]">
              {label("total")}<InfoTip text={TILE_TIP.total} iconClassName="h-3 w-3" />
            </span>
            {!ready || revenue.isPending ? (
              <span className="h-[45px] flex items-center"><Shimmer what={label("total")} className="h-[34px] w-32" /></span>
            ) : (
              <UncountedSales entries={uncounted} cents={totalCents}>
                <Figure text={money(totalCents, cur, fmtCents)} refreshing={revenue.isFetching || referrals.isFetching || referralsRefreshing(referrals.data)}
                  partial={referralsGap(referrals) === "none" ? undefined : TOTAL_PARTIAL} />
              </UncountedSales>
            )}
            <OtherCurrencies subs={others} own={null} className="mt-1" />
          </div>
          <div className="flex flex-col md:flex-row xl:flex-[3] min-w-0">
            <ChannelColumn top="subscriptions" bottom="tips" tiles={tiles} first />
            <ChannelColumn top="posts" bottom="referrals" tiles={tiles} />
            <ChannelColumn top="messages" bottom="chargebacks" tiles={tiles} />
          </div>
        </div>
      )}
      {netMissing > 0 && (
        <p data-net-missing title={EXTRA_LABEL} className="mt-3 pl-6 text-[12px] leading-[17px] text-muted">
          {netMissingNote(netMissing, "Net")}
        </p>
      )}
      <PartialCells
        cells={[...new Set([...(revenue.data?.failedCells ?? []), ...(reversed.data?.failedCells ?? []), ...(referrals.data?.failedCells ?? [])])]}
        className="mt-2 pl-6 text-xs" onRetry={retryTotals}
      />
    </IfCard>
  );
}
