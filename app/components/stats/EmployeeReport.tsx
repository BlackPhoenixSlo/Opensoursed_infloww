"use client";


import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useRef, useState } from "react";

import styles from "./EmployeeReport.module.css";
import SalesRecords from "@/components/analytics/SalesRecords";
import { useActionAllowed, useGrantedPages } from "@/components/shell/useGrantedPages";
import ChattingStatsTable, { ChatterOnlyCheckbox } from "@/components/stats/ChattingStatsTable";
import ClockedHoursCard from "@/components/stats/ClockedHoursCard";
import CoverageHeader from "@/components/stats/CoverageHeader";
import DateRangePicker from "@/components/stats/DateRangePicker";
import {
  EmployeeOverviewCharts, EmployeePerformance, ShownBySelect, useEmployeeCharts,
} from "@/components/stats/EmployeeReportCharts";
import IngestHealthBanner from "@/components/stats/IngestHealthBanner";
import PerEmployeeTable from "@/components/stats/PerEmployeeTable";
import SalesNeedingAttributionCard from "@/components/stats/SalesNeedingAttributionCard";
import StatsRefreshButton from "@/components/stats/StatsRefreshButton";
import UnattributedDrawer from "@/components/stats/UnattributedDrawer";
import { type Gran, granShown, rangeDays } from "@/components/stats/chart";
import { IfBody, IfTabs, InflowwPageHeader } from "@/components/ui/infloww";
import { ExtraTag } from "@/components/ui/primitives";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { useHeightVar } from "@/hooks/useHeightVar";
import { useReportRange } from "@/hooks/useReportRange";
import { useChattingStats, useIngestHealth } from "@/hooks/useStats";
import { fmtTimeOnly } from "@/lib/format";
import { deniedPage } from "@/lib/navData";
import { cn } from "@/lib/utils";
import { BRAND_NAME } from "@/lib/brand";
import { InfoTip } from "@/components/ui/InfoTip";

export type EmployeeTab = "overview" | "sales" | "performance";

const PAGE = "/analytics/employee-reports";
const SALES = "/analytics/sales-records";
const HREF: Record<EmployeeTab, string> = { overview: PAGE, sales: SALES, performance: `${PAGE}?tab=performance` };
const GRAN_TIP = "The granularities offered depend on the length of the selected time frame";
const BRIGHT_BAR = cn(
  "[&_[role=tab][aria-selected=false]:not(:disabled)]:text-nav-fg-active",
  "[&_[role=tab][aria-selected=false]:not(:disabled):hover]:text-accent",
  "[&_[aria-haspopup=dialog]]:text-nav-fg-active",
);

export default function EmployeeReport({ tab }: {
  tab?: EmployeeTab;
}) {
  // useSearchParams suspends during prerender; the boundary keeps that to this report.
  return <Suspense fallback={null}><EmployeeReportBody routeTab={tab ?? "overview"} /></Suspense>;
}

function EmployeeReportBody({ routeTab }: { routeTab: EmployeeTab }) {
  const router = useRouter();
  const search = useSearchParams();
  const granted = useGrantedPages();
  const { preset, from, to, fromIso, toIso, priorFromIso, priorToIso, reportTz, ready, handleRange } = useReportRange();
  const tab: EmployeeTab = routeTab !== "overview" ? routeTab : search?.get("tab") === "performance" ? "performance" : "overview";
  const [chatterOnly, setChatterOnly] = useState(false);
  const days = fromIso && toIso ? rangeDays(fromIso, toIso) : 30;
  const [picked, setPicked] = useState<Gran>("day");
  const bucket = granShown(picked, days);
  const employeePage = deniedPage(PAGE, granted) == null;
  const stats = useChattingStats(fromIso, toIso, chatterOnly, ready && employeePage && tab !== "sales");

  const tabs = [
    ...(employeePage ? [{ value: "overview" as const, label: "Overview" }] : []),
    ...(deniedPage(SALES, granted) == null ? [{ value: "sales" as const, label: "Sales records" }] : []),
    ...(employeePage ? [{ value: "performance" as const, label: "Employee performance" }] : []),
  ];
  const go = (t: EmployeeTab) => {
    if (t !== tab) router.push(HREF[t]);
  };

  const reportRef = useRef<HTMLDivElement>(null);
  const tabsRef = useRef<HTMLDivElement>(null);
  useHeightVar(tabsRef, "--employee-tabs-h", reportRef);

  return (
    <div ref={reportRef} className={styles.report}>
      <InflowwPageHeader title="Employee reports" utc={reportTz} />
      <IfBody className={styles.body}>
        <SalesSettingsNotice fallback={stats.data?.attribution_fallback ?? null} />
        <div ref={tabsRef} className="sticky top-[var(--chrome-top,0px)] z-20 bg-bg">
          <IfTabs<EmployeeTab> aria-label="Employee reports" className={cn(styles.toolbar, "px-0", BRIGHT_BAR)} value={tab}
            onChange={go} tabs={tabs}
            extra={tab === "sales" ? <StatsRefreshButton /> : (
              <>
                <DateRangePicker from={from} to={to} preset={preset} onChange={handleRange} timeZone={reportTz} hours />
                <span className="flex items-center gap-2">
                  <ShownBySelect days={days} value={bucket} onChange={setPicked} />
                  <InfoTip text={GRAN_TIP} className="text-fg-dim" />
                </span>
                <StatsRefreshButton />
              </>
            )} />
        </div>
        {tab === "sales" ? (
          <SalesRecords />
        ) : !ready ? (
          <TableSkeleton rows={6} className="mt-6" />
        ) : (
          <div className={styles.content}>
            {tab === "performance" ? (
              <>
                <ChatterOnlyCheckbox checked={chatterOnly} onChange={setChatterOnly} className="self-start" />
                <Charts tab="performance" from={fromIso} to={toIso} bucket={bucket} chatterOnly={chatterOnly} />
              </>
            ) : (
              <>
                <Charts tab="overview" from={fromIso} to={toIso} bucket={bucket} chatterOnly={chatterOnly} />
                <ChattingStatsTable from={fromIso} to={toIso} priorFrom={priorFromIso} priorTo={priorToIso}
                  chatterOnly={chatterOnly} onChatterOnly={setChatterOnly} />
                <ClockedHoursCard from={fromIso} to={toIso} />
                <Extras from={fromIso} to={toIso} chatterOnly={chatterOnly} />
              </>
            )}
          </div>
        )}
      </IfBody>
    </div>
  );
}

function Charts({ tab, from, to, bucket, chatterOnly }: {
  tab: "overview" | "performance"; from: string | null; to: string | null; bucket: Gran; chatterOnly: boolean;
}) {
  const charts = useEmployeeCharts(from, to, bucket, chatterOnly);
  return tab === "performance" ? <EmployeePerformance {...charts} /> : <EmployeeOverviewCharts {...charts} />;
}

function SalesSettingsNotice({ fallback }: { fallback: string | null }) {
  return (
    <div role="note" className={styles.notice} title={fallback ?? undefined}>
      The sales data is based on your organization&apos;s sales settings.{" "}
      <Link href="/settings/sales">View sales settings</Link>
      {fallback && <InfoTip text={fallback} iconClassName="h-3 w-3" />}
    </div>
  );
}

function Extras({ from, to, chatterOnly }: {
  from: string | null; to: string | null; chatterOnly: boolean;
}) {
  const canReassignSales = useActionAllowed("reassign-sales");
  const canManageReportData = useActionAllowed("manage-report-data");
  const health = useIngestHealth();
  const lastIngest = (health.data?.accounts ?? [])
    .map((a) => a.last_scan_at)
    .filter((s): s is string => !!s)
    .sort()
    .pop() ?? null;
  return (
    <section aria-label={`${BRAND_NAME} extras`} className="space-y-5">
      <header className="flex flex-wrap items-center gap-3 border-t border-border pt-6 text-[14px]">
        <h2 className="text-[16px] font-medium text-fg">{BRAND_NAME} extras</h2>
        <ExtraTag />
        <span className="flex items-center gap-3 md:ml-auto whitespace-nowrap">
          {lastIngest && <span className="text-fg-dim">Data through {fmtTimeOnly(lastIngest)}</span>}
          <Link
            href="/analytics/message-dashboard?tab=all"
            className="text-accent hover:underline"
            title="Drill into individual messages — filter by fan, direction, type. Export CSV."
          >
            All messages…
          </Link>
        </span>
      </header>
      <PerEmployeeTable from={from} to={to} chatterOnly={chatterOnly} />
      {canReassignSales && (
        <>
          <SalesNeedingAttributionCard from={from} to={to} />
          <UnattributedDrawer />
        </>
      )}
      {canManageReportData && (
        <>
          <CoverageHeader from={from} to={to} />
          <IngestHealthBanner />
        </>
      )}
    </section>
  );
}
