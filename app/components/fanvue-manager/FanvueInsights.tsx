"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo } from "react";

import { StatCard } from "@/components/home/ReportsCharts";
import { LineChart } from "@/components/stats/chart";
import { IF_TABLE, IfButton, IfCard, IfRangePicker, IfTabs } from "@/components/ui/infloww";
import type { IfOption } from "@/components/ui/ifSelect";
import { Skeleton, TableSkeleton } from "@/components/ui/Skeleton";
import { fanvueQuery, refusalOf, toCents, useFanvueReads } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useManagerControl } from "@/lib/useManagerControl";

import { useFanvueCreator } from "./fanvueCreator";
import { localDay } from "./fanvueDays";
import { InventoryLink } from "./FanvueGenericPages";
import { TopSpendersTable } from "./FanvueTopSpendersTable";
import {
  ARGS, fromSearch, GROSS_NOTE, insightsView, kindTiles, nextCursor, refundKind, retentionTiles, toSearch, usesRange,
  type Action, type InsightsState, type InsightsTab,
} from "./insightsView";
import { ReadFrame } from "./ReadFrame";

const TABS: IfOption<InsightsTab>[] = [
  { value: "earnings", label: "Earnings" },
  { value: "subscribers", label: "Subscribers" },
  { value: "top", label: "Top spenders" },
  { value: "retention", label: "Fan retention" },
  { value: "refunds", label: "Refunds & chargebacks" },
];

const dayLabel = (iso: string) => new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

function useInsightsView(): [InsightsState, (a: Action) => void] {
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const search = useSearchParams()?.toString() ?? "";
  const today = localDay();
  const view = useMemo(() => fromSearch(search, today), [search, today]);
  const dispatch = (a: Action) => {
    const next = insightsView(view, a);
    if (next !== view) router.replace(`${pathname}?${toSearch(next, search)}`, { scroll: false });
  };
  return [view, dispatch];
}

export function FanvueInsights() {
  const [view, dispatch] = useInsightsView();
  const tabs = useManagerControl("/insights#tabs");
  const range = useManagerControl("/insights#range");
  const ai = useManagerControl("nav#/insights?tab=aiChatbot");
  return (
    <div className="flex flex-col">
      {tabs && (
        <div className="relative" {...tabs.props}>
          <IfTabs aria-label="Insights views" tabs={TABS} value={view.tab} className="max-lg:px-4"
            onChange={(tab) => !tabs.greyed && dispatch({ type: "tab", tab })}
            extra={ai && (
              <span className="relative inline-flex">
                <button type="button" className="text-[14px] text-fg-dim opacity-60" {...ai.props}>AI chatbot</button>
                {ai.note}
              </span>
            )} />
          {tabs.note}
        </div>
      )}
      {range && usesRange(view.tab) && (
        <div className="px-4 pt-4 lg:px-6">
          <span className="relative inline-flex max-lg:w-full" {...range.props}>
            <IfRangePicker from={view.from} to={view.to} className="max-lg:w-full" control="/insights#range"
              onChange={(r) => !range.greyed && dispatch({ type: "range", ...r })} />
            {range.note}
          </span>
        </div>
      )}
      <div className="grid grid-cols-1 gap-4 p-4 lg:p-6">
        {view.tab === "earnings" ? <EarningsPanel view={view} />
          : view.tab === "subscribers" ? <SubscribersPanel view={view} />
            : view.tab === "top" ? <TopSpendersPanel view={view} />
              : view.tab === "retention" ? <RetentionPanel />
                : <RefundsPanel view={view} />}
      </div>
    </div>
  );
}

export const chartSkeleton = <Skeleton className="mt-4 h-[250px] w-full" />;

function EarningsPanel({ view }: { view: InsightsState }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const byKind = useQuery(fanvueQuery(reads, accountId, "revenue", ARGS.revenue(view)));
  const chart = useQuery(fanvueQuery(reads, accountId, "earningsChart", ARGS.earningsChart(view)));
  const tiles = useManagerControl("/insights#tiles", { refusal: refusalOf(byKind.error) });
  const charts = useManagerControl("/insights#charts", { refusal: refusalOf(chart.error) });
  const points = chart.data?.total?.chartAmount ?? [];
  return (
    <>
      {tiles && (
        <section aria-label="Revenue by kind" className="relative" {...tiles.props}>
          <ReadFrame query={byKind} isEmpty={(d) => d.rows.length === 0} empty="No sales in this range." failed="Couldn't load revenue.">
            {(d) => (
              <>
                <ul className="flex flex-col gap-3 lg:flex-row lg:gap-0">
                  {kindTiles(d.rows).map((t) => (
                    <StatCard key={t.label} label={t.label} value={fmtPrice(t.gross)} valueTitle={t.net === null ? undefined : `Net ${fmtPrice(t.net)}`} />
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
        <div className="relative" {...charts.props}>
          <IfCard title="Net earnings">
            <ReadFrame query={chart} isEmpty={() => points.length === 0} skeleton={chartSkeleton}
              empty="No earnings in this range." failed="Couldn't load the earnings chart.">
              {() => <PointsChart name="Earnings" labels={points.map((p) => p.date)} values={points.map((p) => toCents(p.count))} cents />}
            </ReadFrame>
          </IfCard>
          {charts.note}
        </div>
      )}
    </>
  );
}

function SubscribersPanel({ view }: { view: InsightsState }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery(fanvueQuery(reads, accountId, "subscribersChart", ARGS.subscribersChart(view)));
  const charts = useManagerControl("/insights#charts", { refusal: refusalOf(q.error) });
  if (!charts) return null;
  const points = q.data?.subscribes ?? [];
  const added = points.reduce((s, p) => s + p.count, 0);
  return (
    <div className="relative" {...charts.props}>
      <IfCard title="Subscribers">
        <ReadFrame query={q} isEmpty={() => points.length === 0} skeleton={chartSkeleton}
          empty="No new subscribers in this range." failed="Couldn't load the subscribers chart.">
          {() => (
            <>
              <p className="mt-2 text-[12px] text-fg-dim">{added} new in this range</p>
              <PointsChart name="New subscribers" labels={points.map((p) => p.date)} values={points.map((p) => p.count)} />
            </>
          )}
        </ReadFrame>
      </IfCard>
      {charts.note}
    </div>
  );
}

export function PointsChart({ name, labels, values, cents }: { name: string; labels: string[]; values: number[]; cents?: boolean }) {
  const plain = (v: number) => String(Math.round(v));
  const axis = (v: number) => (Number.isInteger(v) ? String(v) : "");
  return (
    <div className="mt-4">
      <LineChart labels={labels.map(dayLabel)} message="" legend={false}
        lines={[{ name, color: "var(--color-accent)", values }]}
        fmt={cents ? undefined : axis} valueFmt={cents ? fmtPrice : plain} />
    </div>
  );
}

function TopSpendersPanel({ view }: { view: InsightsState }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery(fanvueQuery(reads, accountId, "topSpenders", ARGS.topSpenders(view)));
  const table = useManagerControl("/insights#top-spenders", { refusal: refusalOf(q.error) });
  if (!table) return null;
  return (
    <>
      <div className="relative" {...table.props}>
        <IfCard title="Top spenders" className="max-lg:px-4">
          <ReadFrame query={q} isEmpty={(d) => d.users.length === 0} skeleton={<TableSkeleton rows={5} className="mt-4" />}
            empty="No spenders in this range." failed="Couldn't load top spenders.">
            {(d) => <TopSpendersTable users={d.users} />}
          </ReadFrame>
        </IfCard>
        {table.note}
      </div>
      <InventoryLink pattern="/insights/top-spenders" className="justify-self-start text-[13px] text-accent hover:text-accent-hover">
        All top spenders →
      </InventoryLink>
    </>
  );
}

function RetentionPanel() {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const q = useQuery(fanvueQuery(reads, accountId, "fanRetention"));
  const card = useManagerControl("/insights#retention", { refusal: refusalOf(q.error) });
  if (!card) return null;
  return (
    <div className="relative" {...card.props}>
      <IfCard title="Fan retention">
        <ReadFrame query={q} isEmpty={(d) => d.snapshots.length === 0} empty="No retention data yet."
          failed="Couldn't load fan retention.">
          {(d) => (
            <>
              <p className="mt-2 text-[12px] text-fg-dim">Week of {dayLabel(d.snapshots[0].periodStart)}</p>
              <ul className="mt-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
                {retentionTiles(d.snapshots[0]).map((t) => <StatCard key={t.label} label={t.label} value={t.value} />)}
              </ul>
            </>
          )}
        </ReadFrame>
      </IfCard>
      {card.note}
    </div>
  );
}

function RefundsPanel({ view }: { view: InsightsState }) {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  const args = ARGS.spending(view);
  const q = useInfiniteQuery({
    queryKey: ["fanvue-manager", accountId, "spending", args] as const,
    queryFn: ({ pageParam }) => reads.spending(pageParam ? { ...args, cursor: pageParam } : args),
    initialPageParam: null as string | null,
    getNextPageParam: nextCursor,
    enabled: !!accountId,
    staleTime: 60_000,
    retry: false,
  });
  const table = useManagerControl("/insights#refunds", { refusal: refusalOf(q.error) });
  if (!table) return null;
  return (
    <div className="relative flex flex-col gap-3" {...table.props}>
      <IfCard title="Refunds & chargebacks" className="max-lg:px-4">
        <ReadFrame query={q} isEmpty={(d) => d.pages.every((p) => p.list.length === 0)} skeleton={<TableSkeleton rows={5} className="mt-4" />}
          empty="No refunds or chargebacks in this range." failed="Couldn't load refunds and chargebacks.">
          {(d) => (
            <div className="mt-4 overflow-x-auto">
              <table className={IF_TABLE.table}>
                <thead>
                  <tr>
                    {["Date", "Fan", "Type"].map((h) => <th key={h} className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>{h}</th>)}
                    <th className={cn(IF_TABLE.th, IF_TABLE.thDivider, "text-right")}>Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {d.pages.flatMap((p) => p.list).map((r, i) => (
                    <tr key={`${r.date}-${r.user?.id ?? "none"}-${i}`} className={IF_TABLE.row}>
                      <td className={IF_TABLE.td}>{dayLabel(r.date)}</td>
                      <td className={IF_TABLE.td}>
                        <p className="truncate">{r.user?.name ?? r.user?.username ?? "—"}</p>
                        {r.user?.username && <p className="truncate text-[12px] text-fg-dim">@{r.user.username}</p>}
                      </td>
                      <td className={IF_TABLE.td}>{refundKind(r)}</td>
                      <td className={cn(IF_TABLE.td, "text-right tabular-nums")}>{fmtPrice(toCents(r.gross))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </ReadFrame>
      </IfCard>
      {q.hasNextPage && !q.isFetchingNextPage && !q.isError && (
        <IfButton className="self-center" onClick={() => void q.fetchNextPage()} {...table.props}>Load more</IfButton>
      )}
      {table.note}
    </div>
  );
}
