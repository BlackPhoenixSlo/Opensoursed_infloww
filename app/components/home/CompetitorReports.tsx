"use client";


import Link from "next/link";
import { useId, useMemo, useReducer, useRef, useState } from "react";
import { type UseQueryResult, keepPreviousData, useQueries, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";

import LeftCreators from "@/components/analytics/LeftCreators";
import { useActionAllowed } from "@/components/shell/useGrantedPages";
import { granShown } from "@/components/stats/chart";
import { type ExportChoice } from "@/components/stats/ExportMenu";
import { Skeleton, TableSkeleton } from "@/components/ui/Skeleton";
import { useHeightVar } from "@/hooks/useHeightVar";
import { referralsGap, referralsShown, useReferralRevenue } from "@/hooks/useReferrals";
import IngestHealthBanner from "@/components/stats/IngestHealthBanner";
import { DeferredModelGrid, preloadModelGrid } from "@/components/stats/DeferredModelGrid";
import { usePerModel, useStatsRefresh } from "@/hooks/useStats";
import { useTabParam } from "@/hooks/useTabParam";
import { useOptionalUser } from "@/contexts/UserContext";
import { useAppliedSettings, useLeftCreatorSalesEnabled } from "@/lib/appliedSettings";
import { cellMode } from "@/lib/cellFlag";
import { groupByCell } from "@/lib/cellInbox";
import { PartialCells } from "@/components/ui/PartialCells";
import { abortable, CELL_FANOUT_TIMEOUT_MS, cellPartialError, cellTimeoutSignal, loadCellMap, withCellRead } from "@/lib/cellMap";
import { mergeReportRevenue } from "@/lib/cellReads";
import { acrossCellsPartial, partialCellsLabel } from "@/lib/cellStats";
import { priorRange, toLocalIso } from "@/lib/dateRange";
import { EXTRA_LABEL, EXTRAS_OVERFLOW_LABEL } from "@/lib/openinflowwwwExtras";
import { relay, type RelayContext } from "@/lib/relay";
import { type Section, exportSections } from "@/lib/reportExport";
import { noticeOnFailure } from "@/lib/saveFile";
import { utcOffsetLabel } from "@/lib/utcOffset";
import { cn } from "@/lib/utils";

import styles from "./CreatorReports.module.css";

import CreatorOverview from "./CreatorOverview";
import CreatorPerformance from "./CreatorPerformance";
import { INITIAL_FILTERS, creatorReportsFiltersReducer } from "./creatorReportsFilters";
import { colsOf } from "./creatorCols";
import { netMissingNote } from "./netMissingNote";
import { useAeCols, useCreatorCols } from "./useCreatorCols";
import { DateRangePill, ReportFilters, ShownBySelect } from "./ReportsControls";
import {
  type Chan, type ColCtx, type Money, type RevResp, type Tab, CHANNELS,
  LEDGER_ROWS, STAT_COLS, TABS, agencyCentsOf, creatorDayRows, creatorName, creatorRows, dailyOf, datePresets, daysFrom, grossOf, hoursOf,
  chargebacksCents, forGrowth, isTab, oneCurrency, netOf, readOf, referralsUnavailableNote, revCurrency, rollUp, sumKinds, totalGrowthOf, totalOf,
  rangeEndsNow, viewOf, wholeHistory, withUncountedIn,
} from "./reportsMath";
import { InfoTip } from "@/components/ui/InfoTip";
import { nothingCounted } from "@/components/ui/UncountedSales";

export { bucketOf } from "./reportsMath";

const BG_CTX: RelayContext = { priority: "background" };
const EMPTY_MODELS: NonNullable<ReturnType<typeof usePerModel>["data"]>["per_model"] = [];
const EMPTY_POINTS: ReturnType<typeof rollUp> = [];
const EMPTY_CHAN_LINES: ((typeof CHANNELS)[number] & { points: ReturnType<typeof rollUp> })[] = [];

type RevRead = Pick<UseQueryResult<RevResp>, "data" | "isPending" | "isError" | "isSuccess" | "refetch">;
const revReads = (rs: UseQueryResult<RevResp>[]): RevRead[] =>
  rs.map(({ data, isPending, isError, isSuccess, refetch }) => ({ data, isPending, isError, isSuccess, refetch }));

const NET_SLOT = 5;
function revenueQuery(
  kind: "day" | "hour" | "kind" | "hour_of_week", id: string, f: string | null, t: string | null, n: boolean,
  reversed = false,
) {
  return {
    queryKey: ["competitor", `revenue-${kind}`, id, f, t, n, reversed] as const,
    queryFn: ({ signal }: { signal?: AbortSignal }) => {
      const qs = new URLSearchParams(kind === "day" || kind === "hour" ? { group_by: kind, by_kind: "true" } : { group_by: kind });
      if (n) qs.set("include_net", "true");
      if (reversed) qs.set("status", "reversed");
      if (f) qs.set("from", f);
      if (t) qs.set("to", t);
      if (cellMode() && id.includes(",")) {
        return withCellRead(async () => {
          const ids = id.split(",");
          const groups = groupByCell(ids, await loadCellMap());
          const tasks = groups.flatMap(([cellId, accounts]) => accounts.map((account) => ({ cellId, account })));
          const placed = new Set(tasks.map((task) => task.account));
          if (ids.some((a) => !placed.has(a))) throw new Error("Selected Creator missing from Cell map");
          const settled = await Promise.allSettled(tasks.map(async ({ cellId, account }) => {
            const params = new URLSearchParams(qs);
            params.set("account_id", account);
            const timer = cellTimeoutSignal(signal, CELL_FANOUT_TIMEOUT_MS);
            try {
              return await abortable(
                relay.get<RevResp>(`/admin/stats/revenue?${params}`, { ...BG_CTX, cellId }, timer.signal),
                timer.signal,
              );
            } finally {
              timer.clear();
            }
          }));
          if (signal?.aborted) throw signal.reason;
          const parts: RevResp[] = [];
          const failed = new Set<string>();
          let firstErr: unknown;
          for (const [i, s] of settled.entries()) {
            if (s.status === "fulfilled") parts.push(s.value);
            else {
              if (!cellPartialError(s.reason)) throw s.reason;
              failed.add(tasks[i].cellId);
              if (firstErr === undefined) firstErr = s.reason;
            }
          }
          if (!parts.length && failed.size) throw firstErr;
          const merged = mergeReportRevenue(parts);
          return failed.size ? { ...merged, failedCells: [...failed].sort((a, b) => a.localeCompare(b)) } : merged;
        });
      }
      if (id !== "__all__") qs.set("account_id", id);
      else if (cellMode()) return acrossCellsPartial<RevResp>(`/admin/stats/revenue?${qs.toString()}`, mergeReportRevenue, { ...BG_CTX, signal });
      return relay.get<RevResp>(`/admin/stats/revenue?${qs.toString()}`, BG_CTX, signal);
    },
    staleTime: 60_000,
    // Never across the net switch: a gross answer has no net_cents and would read as $0 net.
    placeholderData: (prev: RevResp | undefined, prevQuery?: { queryKey: readonly unknown[] }) =>
      prevQuery?.queryKey[NET_SLOT] === n ? keepPreviousData(prev) : undefined,
  };
}

// State arg is null (see stripSearchParam in MessagesPro.tsx): Next's patched replaceState then syncs its router.
function writeTabParam(tab: Tab) {
  const url = new URL(window.location.href);
  url.searchParams.set("tab", tab);
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
}


function useCreatorRange() {
  const [filters, dispatch] = useReducer(creatorReportsFiltersReducer, INITIAL_FILTERS);
  const { preset, custom } = filters;
  const applied = useAppliedSettings();
  const reportTz = applied.data?.preferences?.report_tz ?? null;
  const [from, to]: [string | null, string | null] =
    preset === "custom" ? [custom.from, custom.to]
    : datePresets(reportTz).find((p) => p.key === preset)?.days ?? [null, null];
  return {
    preset, from, to, selectedIds: filters.selectedIds, gran: filters.gran, dispatch,
    fromIso: toLocalIso(from, false, reportTz),
    toIso: toLocalIso(to, true, reportTz),
    reportTz,
    ready: !applied.isPending,
  };
}

type Frame = "card" | "page";

export default function CompetitorReports({ frame = "card" }: { frame?: Frame } = {}) {
  const range = useCreatorRange();
  if (!range.ready) {
    return (
      <div className={cn("p-4", frame === "card" && "rounded-md border")} aria-busy="true"
        style={frame === "card" ? { background: "var(--color-panel)", borderColor: "var(--color-border)" } : undefined}>
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Skeleton className="h-8 w-48" />
          <Skeleton className="ml-auto h-8 w-24" />
        </div>
        <TableSkeleton rows={6} />
      </div>
    );
  }
  return <CreatorReportsCard range={range} frame={frame} />;
}

type CreatorRange = ReturnType<typeof useCreatorRange>;

function CreatorReportsCard({ range, frame }: { range: CreatorRange; frame: Frame }) {
  const { preset, from, to, fromIso, toIso, reportTz, selectedIds, gran, dispatch } = range;
  const [chanPick, setChanPick] = useState<Set<Chan>>(() => new Set());
  const [tabParam, setTab] = useState<Tab>("overview");
  useTabParam("tab", isTab, setTab);
  const [extrasOpen, setExtrasOpen] = useState(false);
  const [colKeys, setColKeys, retryCols] = useCreatorCols();
  const aeCols = useAeCols();
  const [perfChan, setPerfChan] = useState<Chan | "all">("all");
  const [pickedId, setPickedId] = useState<string | null>(null);
  const [hideZero, setHideZero] = useState(true);
  const [net, setNet] = useState(true);
  const money = net ? netOf : grossOf;
  const sectionId = useId();
  const ids = useMemo(() => ({
    summary: `${sectionId}-summary`, trends: `${sectionId}-trends`, channel: `${sectionId}-channel`,
    breakdown: `${sectionId}-breakdown`, stats: `${sectionId}-stats`, ledger: `${sectionId}-ledger`,
    perfEarnings: `${sectionId}-perf-earnings`, perfBreakdown: `${sectionId}-perf-breakdown`,
    perfHeatmap: `${sectionId}-perf-heatmap`, perfChargebacks: `${sectionId}-perf-chargebacks`,
  }), [sectionId]);

  const isOwner = Boolean(useOptionalUser()?.user);
  const leftSalesOn = useLeftCreatorSalesEnabled();
  const leftTabShown = isOwner && leftSalesOn;
  const tab: Tab = tabParam === "left" && !leftTabShown ? "overview" : tabParam;
  const tabs = leftTabShown ? TABS : TABS.filter((t) => t.key !== "left");
  const pickTab = (t: Tab) => {
    setTab(t);
    writeTabParam(t);
  };
  const reset = () => dispatch({ type: "reset" });

  const qc = useQueryClient();
  const { refresh, busy: fetching } = useStatsRefresh("competitor");
  const zone = reportTz ?? Intl.DateTimeFormat().resolvedOptions().timeZone;

  const dayDates = useMemo(() => daysFrom(from, to), [from, to]);

  const perModel = usePerModel(fromIso, toIso, { engagement: true });
  const allModels = useMemo(() => withUncountedIn(perModel.data?.per_model ?? EMPTY_MODELS, fromIso, toIso), [perModel.data, fromIso, toIso]);
  const filterModels = useMemo(() => allModels.map((m) => ({ id: m.account_id, name: creatorName(m) })), [allModels]);

  const isAll = selectedIds === null;
  const effectiveIds: string[] = useMemo(() => {
    if (isAll) return ["__all__"];
    return selectedIds!.size ? [Array.from(selectedIds!).sort().join(",")] : [];
  }, [isAll, selectedIds]);

  const priorDays = priorRange(from, to);
  const priorFromIso = toLocalIso(priorDays?.[0] ?? null, false, reportTz);
  const priorToIso = toLocalIso(priorDays?.[1] ?? null, true, reportTz);

  const revByDayQueries = useQueries({ queries: effectiveIds.map((id) => revenueQuery("day", id, fromIso, toIso, net)), combine: revReads });
  const revByKindQueries = useQueries({ queries: effectiveIds.map((id) => revenueQuery("kind", id, fromIso, toIso, net)), combine: revReads });
  const revPriorQueries = useQueries({
    queries: effectiveIds.map((id) => revenueQuery("kind", id, priorFromIso, priorToIso, net)),
    combine: revReads,
  });
  const revReversedQueries = useQueries({
    queries: effectiveIds.map((id) => revenueQuery("kind", id, fromIso, toIso, net, true)),
    combine: revReads,
  });
  // Referrals come from OF's own read (no transaction carries them); the ledger's figures never wait on them.
  const { now: refs, before: refsPrior, rev: refRev, priorRev: refPriorRev } =
    useReferralRevenue([from, to], priorDays ?? [null, null], effectiveIds[0], effectiveIds.length > 0);
  const refGap = referralsGap(refs);
  const refsShown = referralsShown(refs);

  const period = granShown(gran, dayDates.length);
  const hourSlots = useMemo(() => hoursOf(dayDates), [dayDates]);
  const revByHourQueries = useQueries({
    queries: period === "hour"
      ? effectiveIds.map((id) => revenueQuery("hour", id, fromIso, toIso, net)) : [],
    combine: revReads,
  });
  const refRevKind = refRev.kind;
  const refRevDay = refRev.day;
  const refPriorRevKind = refPriorRev.kind;
  const one = useMemo(() => oneCurrency(
    [...revByDayQueries, ...revByKindQueries, ...revReversedQueries, ...revByHourQueries, { data: refRevKind }],
    [...revPriorQueries, { data: refPriorRevKind }], revCurrency(revByKindQueries),
  ), [revByDayQueries, revByKindQueries, revReversedQueries, revByHourQueries, refRevKind, revPriorQueries, refPriorRevKind]);
  const daily = useMemo(
    () => dailyOf(one.reads([...revByDayQueries, { data: refRevDay }]), dayDates, money),
    [one, revByDayQueries, refRevDay, dayDates, money],
  );
  const hourly = useMemo(() => dailyOf(one.reads(revByHourQueries), hourSlots, money), [one, revByHourQueries, hourSlots, money]);
  const trendSrc = useMemo(() => (period === "hour" ? { slots: hourSlots, d: hourly } : { slots: dayDates, d: daily }),
    [period, hourSlots, hourly, dayDates, daily]);

  const buckets = useMemo(
    () => sumKinds(one.reads([...revByKindQueries, { data: refRevKind }]), money),
    [one, revByKindQueries, refRevKind, money],
  );
  const cbCents = useMemo(() => chargebacksCents(one.reads(revReversedQueries), money), [one, revReversedQueries, money]);
  const others = useMemo(() => ({
    total: one.others([...revByKindQueries, { data: refRevKind }], net),
    chargebacks: one.others(revReversedQueries, net, -1),
  }), [one, revByKindQueries, refRevKind, revReversedQueries, net]);
  const totalCents = useMemo(() => totalOf(buckets), [buckets]);
  // The ledger's Gross earnings stays gross with net on: a net read still carries each row's total_cents.
  const grossCents = useMemo(
    () => totalOf(sumKinds(one.reads([...revByKindQueries, { data: refRevKind }]), grossOf)),
    [one, revByKindQueries, refRevKind],
  );
  const netLedger: Partial<Record<(typeof LEDGER_ROWS)[number], number>> = useMemo(() => {
    const sum = (money: Money) => totalOf(sumKinds(one.reads(revByKindQueries), money));
    return { "Platform fee": sum((r) => r.fee_cents ?? 0), "VAT collected": sum((r) => r.vat_cents ?? 0), "Net earnings": totalCents };
  }, [one, revByKindQueries, totalCents]);
  const totalGrowth = totalGrowthOf(refs, refsPrior);
  const growthNow = useMemo(() => forGrowth({ ...buckets, total: totalCents }, totalGrowth), [buckets, totalCents, totalGrowth]);
  const prior = useMemo(() => {
    if (!wholeHistory(revPriorQueries) || !one.growth) return null;
    const b = sumKinds(one.reads([...revPriorQueries, { data: refPriorRevKind }]), money);
    return forGrowth({ ...b, total: totalOf(b) }, totalGrowth);
  }, [one, revPriorQueries, refPriorRevKind, money, totalGrowth]);

  const visibleCreators = useMemo(() => {
    if (isAll) return allModels;
    return allModels.filter((m) => selectedIds!.has(m.account_id));
  }, [isAll, allModels, selectedIds]);

  const view = viewOf([perModel, ...revByDayQueries, ...revByKindQueries, ...revByHourQueries],
    visibleCreators.length > 0);
  const chargebacksView = viewOf(revReversedQueries, visibleCreators.length > 0);

  const overviewOn = tab === "overview";
  const trendPoints = useMemo(() => (overviewOn ? rollUp(trendSrc.slots, trendSrc.d.total, period) : EMPTY_POINTS),
    [overviewOn, trendSrc, period]);
  const channelLines = useMemo(
    () => (overviewOn ? CHANNELS
      .filter((c) => (chanPick.size === 0 || chanPick.has(c.key)) && (c.key !== "referrals" || refsShown))
      .map((c) => ({ ...c, points: rollUp(trendSrc.slots, trendSrc.d.byChan(c.key), period) })) : EMPTY_CHAN_LINES),
    [overviewOn, trendSrc, period, chanPick, refsShown],
  );

  const ctxFor = (n: boolean): ColCtx => ({
    hours: dayDates.length * 24,
    agencyCents: agencyCentsOf(allModels, n),
    net: n,
    endsNow: rangeEndsNow(toIso),
  });
  const colCtx = ctxFor(net);
  const netMissing = net && revByKindQueries.every((q) => q.isSuccess)
    ? [...revByKindQueries, ...revReversedQueries.filter((q) => q.isSuccess)]
      .reduce((n, q) => n + (q.data?.rows ?? []).reduce((a, r) => a + (r.net_missing_count ?? 0), 0), 0)
    : 0;
  const orderedCols = useMemo(() => colsOf(colKeys), [colKeys]);

  const perfAll = visibleCreators;
  const perfList = hideZero ? perfAll.filter((m) => m.total_revenue_cents > 0 || nothingCounted([m.uncounted], m.total_revenue_cents)) : perfAll;
  const picked = perfList.find((m) => m.account_id === pickedId) ?? perfList[0] ?? null;
  const perfOn = tab === "performance";
  const perfIds = perfOn && picked ? [picked.account_id] : [];
  const perfHour = period === "hour";
  const perfTimeQueries = useQueries({
    queries: perfIds.map((id) => revenueQuery(perfHour ? "hour" : "day", id, fromIso, toIso, net)),
    combine: revReads,
  });
  const perfKindQueries = useQueries({ queries: perfIds.map((id) => revenueQuery("kind", id, fromIso, toIso, net)), combine: revReads });
  const perfPriorQueries = useQueries({
    queries: perfIds.map((id) => revenueQuery("kind", id, priorFromIso, priorToIso, net)),
    combine: revReads,
  });
  const perfReversedQueries = useQueries({
    queries: perfIds.map((id) => revenueQuery(perfHour ? "hour" : "day", id, fromIso, toIso, net, true)),
    combine: revReads,
  });
  const perfHeatQueries = useQueries({ queries: perfIds.map((id) => revenueQuery("hour_of_week", id, fromIso, toIso, net)), combine: revReads });
  const { now: perfRefs, before: perfRefsPrior, rev: perfRefRev, priorRev: perfRefPriorRev } =
    useReferralRevenue([from, to], priorDays ?? [null, null], perfIds[0], perfIds.length > 0);
  const perfReads = [...perfTimeQueries, ...perfKindQueries, ...perfReversedQueries, ...perfHeatQueries];
  const perfView = viewOf([perModel, ...perfReads], !!picked);
  const perfRetry = () => {
    if (perModel.isError) perModel.refetch();
    for (const q of [...perfReads, ...perfPriorQueries, perfRefs, perfRefsPrior]) q.refetch();
  };
  const perfRefRevKind = perfRefRev.kind;
  const perfRefRevDay = perfRefRev.day;
  const perfRefPriorRevKind = perfRefPriorRev.kind;
  const perfOne = useMemo(() => oneCurrency(
    [...perfTimeQueries, ...perfKindQueries, ...perfReversedQueries, ...perfHeatQueries, { data: perfRefRevKind }],
    [...perfPriorQueries, { data: perfRefPriorRevKind }], revCurrency(perfKindQueries),
  ), [perfTimeQueries, perfKindQueries, perfReversedQueries, perfHeatQueries, perfRefRevKind, perfPriorQueries, perfRefPriorRevKind]);
  const perfSlots = perfHour ? hourSlots : dayDates;
  const perfDaily = useMemo(
    () => dailyOf(perfOne.reads([...perfTimeQueries, { data: perfRefRevDay }]), perfSlots, money),
    [perfOne, perfTimeQueries, perfRefRevDay, perfSlots, money],
  );
  const perfPoints = useMemo(
    () => (perfOn ? rollUp(perfSlots, perfChan === "all" ? perfDaily.total : perfDaily.byChan(perfChan), period) : EMPTY_POINTS),
    [perfOn, perfSlots, perfDaily, perfChan, period],
  );
  const perfHeat = useMemo(
    () => (perfOn ? perfOne.reads(perfHeatQueries).flatMap((q) => q.data?.rows ?? [])
      .map((r) => ({ weekday: r.weekday ?? 0, hour: r.hour ?? 0, value: money(r) })) : []),
    [perfOn, perfOne, perfHeatQueries, money],
  );
  const perfChargebacks = useMemo(
    () => (perfOn ? rollUp(perfSlots, dailyOf(perfOne.reads(perfReversedQueries), perfSlots, money).total, period) : EMPTY_POINTS),
    [perfOn, perfOne, perfReversedQueries, perfSlots, money, period],
  );
  const perfBuckets = useMemo(
    () => sumKinds(perfOne.reads([...perfKindQueries, { data: perfRefRevKind }]), money),
    [perfOne, perfKindQueries, perfRefRevKind, money],
  );
  const perfChargebacksCents = useMemo(
    () => chargebacksCents(perfOne.reads(perfReversedQueries), money), [perfOne, perfReversedQueries, money]);
  const perfGrowth = totalGrowthOf(perfRefs, perfRefsPrior);
  const perfPrior = useMemo(
    () => (perfOn && wholeHistory(perfPriorQueries) && perfOne.growth
      ? forGrowth(sumKinds(perfOne.reads([...perfPriorQueries, { data: perfRefPriorRevKind }]), money), perfGrowth) : null),
    [perfOn, perfOne, perfPriorQueries, perfRefPriorRevKind, money, perfGrowth],
  );
  const failedCells = useMemo(() => [...new Set([
    ...(perModel.data?.failedCells ?? []),
    ...[...revByDayQueries, ...revByKindQueries, ...revPriorQueries, ...revReversedQueries, ...revByHourQueries]
      .flatMap((q) => q.data?.failedCells ?? []),
    ...(refs.data?.failedCells ?? []),
    ...(refsPrior.data?.failedCells ?? []),
  ])], [
    perModel.data?.failedCells, revByDayQueries, revByKindQueries, revPriorQueries, revReversedQueries,
    revByHourQueries, refs.data?.failedCells, refsPrior.data?.failedCells,
  ]);
  const exportBlocked = failedCells.length > 0;
  const exportPerf = () => {
    if (exportBlocked) return;
    noticeOnFailure(exportSections(`creator-performance_${from ?? ""}_${to ?? ""}`, "Creator performance",
      [{ title: "Total", rows: creatorRows(orderedCols, perfList, colCtx) }], "csv"));
  };
  const exportAllowed = useActionAllowed("export");
  const canManageReportData = useActionAllowed("manage-report-data");
  const buildExport = async (c: ExportChoice): Promise<Section[]> => {
    if (exportBlocked) throw new Error(partialCellsLabel(failedCells));
    const ctx = ctxFor(c.net);
    const sections: Section[] = [];
    if (c.displays.includes("total")) {
      const cols = c.allFields ? STAT_COLS.filter((col) => (readOf(col, ctx) || col.text) && (aeCols || !col.aeOnly)) : orderedCols;
      sections.push({ title: "Total", rows: creatorRows(cols, visibleCreators, ctx) });
    }
    if (c.displays.includes("day")) {
      const read = async (id: string): Promise<{ earned: RevResp; reversed: RevResp }> => {
        const [earned, reversed] = await Promise.all([
          qc.fetchQuery(revenueQuery("day", id, fromIso, toIso, c.net)),
          qc.fetchQuery(revenueQuery("day", id, fromIso, toIso, c.net, true)),
        ]);
        const missing = [...new Set([...(earned.failedCells ?? []), ...(reversed.failedCells ?? [])])];
        if (missing.length) throw new Error(partialCellsLabel(missing));
        return { earned, reversed };
      };
      sections.push({ title: "By day", rows: await creatorDayRows(visibleCreators, dayDates, c.net, read) });
    }
    return sections;
  };

  const reportRef = useRef<HTMLDivElement>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);
  useHeightVar(toolbarRef, "--report-toolbar-h", reportRef);

  return (
    <div
      ref={reportRef}
      // overflow-clip, not overflow-hidden: hidden would trap the statistics header's sticky top.
      className={cn(styles.report, frame === "card" && "rounded-md overflow-clip border")}
      style={{
        ...(frame === "card" ? { background: "var(--color-panel)", borderColor: "var(--color-border)" } : {}),
        color: "var(--color-fg)",
      }}
    >
      <header className="flex flex-wrap items-center justify-between gap-2 p-4">
        <div className="flex flex-wrap items-center min-w-0">
          <h1 className="text-2xl font-medium leading-[1.1667]" style={{ color: "var(--color-fg)" }}>
            Creator reports
          </h1>
          <span className="mx-2 flex items-center text-sm" style={{ color: "var(--color-fg-dim)" }}>
            <span className="mr-2" title={zone} suppressHydrationWarning>{utcOffsetLabel(zone)}</span>
            <InfoTip text="Set by your organization" iconClassName="h-4 w-4" />
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            title={EXTRAS_OVERFLOW_LABEL}
            aria-expanded={extrasOpen}
            aria-controls="creator-reports-extras"
            onPointerEnter={preloadModelGrid}
            onFocus={preloadModelGrid}
            onClick={() => setExtrasOpen((v) => !v)}
            className="px-2 py-1.5 rounded-md min-h-7 text-sm"
            style={{ color: "var(--color-fg-dim)", background: "var(--color-bg-elev-1)" }}
          >
            {EXTRAS_OVERFLOW_LABEL}
          </button>
          <button
            type="button"
            aria-label="Refresh page"
            title="Refresh page"
            onClick={refresh}
            disabled={fetching}
            className="p-1.5 rounded-md min-h-7 disabled:opacity-60"
            style={{ color: "var(--color-fg)", background: "var(--color-bg-elev-1)" }}
          >
            <RefreshCw size={16} className={fetching ? "animate-spin" : undefined} aria-hidden />
          </button>
        </div>
      </header>

      {extrasOpen && (
        <section
          id="creator-reports-extras"
          aria-label={EXTRAS_OVERFLOW_LABEL}
          className="mx-4 mb-4 p-3 space-y-3 rounded-md border text-[13px]"
          style={{ borderColor: "var(--color-border)" }}
        >
          <div className="flex flex-wrap items-center gap-3">
            <span title={EXTRA_LABEL}>
              <Link
                href="/analytics/message-dashboard?tab=all"
                className="text-sm text-accent hover:underline whitespace-nowrap"
                title="Drill into individual messages — filter by fan, direction, type. Export CSV."
              >
                All messages…
              </Link>
            </span>
          </div>
          {canManageReportData && <div title={EXTRA_LABEL}><IngestHealthBanner /></div>}
          <div title={EXTRA_LABEL}><DeferredModelGrid from={fromIso} to={toIso} /></div>
        </section>
      )}

      <div ref={toolbarRef} className={cn(styles.toolbar, "sticky top-[var(--chrome-top,0px)] z-20 bg-bg")}>
      <div role="tablist" aria-label="Creator reports" className="flex px-4 mb-4">
        {tabs.map((t) => {
          const on = tab === t.key;
          return (
            <button
              key={t.key}
              type="button"
              role="tab"
              data-track="report-tab"
              aria-selected={on}
              onClick={() => pickTab(t.key)}
              className="px-3 py-2 rounded-lg min-h-9 text-base font-medium leading-5"
              style={{
                color: on ? "var(--color-fg)" : "var(--color-fg-dim)",
                background: on ? "color-mix(in srgb, var(--color-fg) 5.5%, transparent)" : "transparent",
              }}
            >
              {t.label}
            </button>
          );
        })}
      </div>

      {tab !== "left" && <div role="group" aria-label="Report controls" className={styles.toolbarControls}>
        <DateRangePill
          from={from}
          to={to}
          preset={preset}
          reportTz={reportTz}
          onChange={(f, t) => dispatch({ type: "custom", from: f, to: t })}
          onPreset={(key) => dispatch(key === "custom" ? { type: "custom", from, to } : { type: "preset", preset: key })}
        />
        <ShownBySelect
          value={period}
          days={dayDates.length}
          onPick={(g) => dispatch({ type: "gran", gran: g })}
        />
        <select aria-label="Earnings basis" value={net ? "net" : "gross"}
          onChange={(e) => setNet(e.target.value === "net")}>
          <option value="net">Net earnings</option>
          <option value="gross">Gross earnings</option>
        </select>
        <ReportFilters
          models={filterModels}
          selected={selectedIds} onChange={(ids) => dispatch({ type: "select", ids })} onReset={reset}
          lockedReason={perModel.data?.failedCells?.length ? partialCellsLabel(perModel.data.failedCells) : undefined}
        />
      </div>}
      </div>
      {netMissing > 0 && (
        <p title={EXTRA_LABEL} className="px-4 pb-2 text-[12px] leading-[17px]" style={{ color: "var(--color-fg-dim)" }}>
          {netMissingNote(netMissing, "net earnings")}
        </p>
      )}
      {refGap !== "none" && (
        <p title={EXTRA_LABEL} className="px-4 pb-2 text-[12px] leading-[17px]" style={{ color: "var(--color-fg-dim)" }}>
          {referralsUnavailableNote(refs.data?.unavailable?.length || null)}
        </p>
      )}
      <PartialCells cells={failedCells} className="px-4 pb-2 text-xs" />

      {tab === "performance" && (
        <CreatorPerformance
          ids={ids} perModel={perModel} hideZero={hideZero} setHideZero={setHideZero} perfAll={perfAll} perfList={perfList}
          picked={picked} setPickedId={setPickedId} exportAllowed={exportAllowed} exportPerf={exportPerf}
          exportDisabled={exportBlocked}
          perfChan={perfChan} setPerfChan={setPerfChan} perfView={perfView} perfRetry={perfRetry} perfPoints={perfPoints}
          perfBuckets={perfBuckets} perfPrior={perfPrior} perfDaily={perfDaily} perfHeat={perfHeat}
          perfChargebacks={perfChargebacks} perfChargebacksCents={perfChargebacksCents}
          perfRefsShown={referralsShown(perfRefs)} perfRefsGap={referralsGap(perfRefs)} cur={perfOne.cur} colCtx={colCtx}
        />
      )}

      {tab === "left" && <LeftCreators />}

      {tab === "overview" && (
        <CreatorOverview
          ids={ids} view={view} totalCents={totalCents} buckets={buckets} prior={prior} growthNow={growthNow}
          totalGrowth={totalGrowth}
          trendPoints={trendPoints} chanPick={chanPick} setChanPick={setChanPick} channelLines={channelLines}
          from={from} to={to} net={net} buildExport={buildExport} exportDisabled={exportBlocked} perModel={perModel} visibleCreators={visibleCreators}
          colKeys={colKeys} setColKeys={setColKeys} retryCols={retryCols} aeCols={aeCols} orderedCols={orderedCols} colCtx={colCtx}
          grossCents={grossCents} netLedger={netLedger} chargebacksCents={cbCents}
          chargebacksView={chargebacksView} referralsGap={refGap}
          referralsShown={refsShown} cur={one.cur} others={others}
          gran={period} days={dayDates.length} onGran={(g) => dispatch({ type: "gran", gran: g })}
        />
      )}
    </div>
  );
}
