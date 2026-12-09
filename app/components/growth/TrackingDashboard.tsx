"use client";

import { useId } from "react";
import { GitMerge, Tag } from "lucide-react";

import { SectionTitle, StatCard } from "@/components/home/ReportsCharts";
import { CreatorFilter, FilterSelect, Switch, Unreachable, unreachableText, useMetaFilter, useReportTz } from "@/components/growth/LinksListFrame";
import { DASH, PARTIAL, TIPS, count, cvr, linkAverages, money } from "@/components/growth/linkMetrics";
import { CoverageNote, hasNetCols, useLinks, type TabProps } from "@/components/growth/TrackingLinksList";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { useAccountPlatform } from "@/hooks/useCan";
import { copyPlatformName } from "@/lib/platform";

function readStamp(at: number, tz: string | null): string {
  return new Date(at).toLocaleString(undefined, {
    timeZone: tz ?? undefined, year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

type Totals = { clicks: number; subscribers: number; earnings: number | null; partial: boolean } | null;

type Averages = ReturnType<typeof linkAverages>;
const orNull = (v: string): string | null => (v === DASH ? null : v);

type Kpi = {
  title: string;
  tip?: string;
  value: (t: NonNullable<Totals>, a: Averages, cost: number) => string | null;
  partial?: (t: NonNullable<Totals>, a: Averages) => boolean;
};

const PERFORMANCE: Kpi[] = [
  { title: "Total clicks", value: (t) => count(t.clicks) },
  { title: "Total subs", value: (t) => count(t.subscribers) },
  { title: "Subscription CVR", tip: TIPS.cvr, value: cvr },
  { title: "Total earnings", value: (t) => (t.earnings == null ? null : money(t.earnings) + (t.partial ? PARTIAL : "")), partial: (t) => t.partial },
];
const COST: Kpi[] = [
  { title: "Total promo cost", tip: `${EXTRA_LABEL}: the Promo cost set on the links, added up`, value: (_t, _a, c) => (c ? money(c) : null) },
  { title: "Avg CPC", tip: TIPS.cpc, value: (_t, a) => orNull(a.cpc) },
  { title: "Avg CPS", tip: TIPS.cps, value: (_t, a) => orNull(a.cps) },
  { title: "Avg ROI", tip: TIPS.roi, value: (_t, a) => (a.roi === DASH ? null : a.roi + (a.roiPartial ? PARTIAL : "")), partial: (_t, a) => a.roiPartial },
];

export const partialTitle = (platform: string): Record<string, string> => ({
  "Total earnings": `Partial: some links have no earnings figure, or net leaves out transactions ${platform} has no net for yet`,
  "Avg ROI": `Partial: some links with a Promo cost have no earnings figure, or net leaves out transactions ${platform} has no net for yet`,
});

export function Dashboard({ accountId, onAccountChange, net, onNet, showDeactivated, onShowDeactivated }: TabProps) {
  const { q, links: all, coverage, pending } = useLinks(accountId, net);
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const mf = useMetaFilter();
  const links = all.filter((l) => (!l.is_deleted || showDeactivated) && mf.keep(l));
  const { reportTz } = useReportTz();
  const ids = { perf: useId(), cost: useId() };
  const ofAvailable = q.data?.of_available ?? false;
  // No read or OF unreachable: "—", never a zero that reads as a real total.
  const totals: Totals = q.data && ofAvailable
    ? links.reduce<NonNullable<Totals>>(
      (t, l) => ({
        clicks: t.clicks + l.clicks,
        subscribers: t.subscribers + l.subscribers,
        earnings: l.earnings_cents == null ? t.earnings : (t.earnings ?? 0) + l.earnings_cents,
        partial: t.partial || l.earnings_cents == null || !!l.pre_ledger || !!l.earnings_partial,
      }),
      { clicks: 0, subscribers: 0, earnings: null, partial: false },
    )
    : null;
  const averages = linkAverages(links);
  const cost = links.reduce((c, l) => c + (l.promo_cost_cents && l.promo_cost_cents > 0 ? l.promo_cost_cents : 0), 0);

  const cards = (kpis: Kpi[], label: string) => (
    <ul aria-label={label} className="flex flex-col md:flex-row gap-4 md:gap-0">
      {kpis.map((k) => {
        const counting = pending > 0 && !!k.partial;
        const v = !totals ? null : counting ? `Counting… ${pending} ${pending === 1 ? "link" : "links"}` : k.value(totals, averages, cost);
        const partial = !!totals && !!k.partial?.(totals, averages);
        return (
          <StatCard key={k.title} label={k.title} tip={k.tip} value={v ?? DASH}
            valueTitle={v != null && !counting && partial ? partialTitle(platform)[k.title] : undefined} />
        );
      })}
    </ul>
  );

  return (
    <div className="px-4 pt-4 mb-4">
      <div className="flex flex-wrap items-center gap-x-4">
        <CreatorFilter accountId={accountId} onAccountChange={onAccountChange} />
        <FilterSelect label="Source" icon={GitMerge} options={q.data?.sources ?? []} value={mf.source} onChange={mf.setSource} />
        <FilterSelect label="Tag" icon={Tag} options={q.data?.tags ?? []} value={mf.tag} onChange={mf.setTag} />
        <Switch label="Show deactivated links" on={showDeactivated} onChange={onShowDeactivated} />
        {hasNetCols(all, reportTz) && <Switch label="Show net earnings" on={net} onChange={onNet} />}
      </div>
      {!q.isLoading && !ofAvailable && <Unreachable className="mb-4" text={unreachableText(platform)} />}
      <div className="flex flex-col gap-8">
        <section aria-labelledby={ids.perf}>
          <SectionTitle id={ids.perf} label="Performance"
            tip="Clicks, subscribers and earnings of the same links: active ones, plus deactivated with Show deactivated links on, after the Source and Tag filters" />
          {cards(PERFORMANCE, "Performance cards")}
        </section>
        <section aria-labelledby={ids.cost}>
          <SectionTitle id={ids.cost} label="Promo cost"
            tip="What the links cost and returned, over the links with a Promo cost (set it with Edit on Links list)" />
          {cards(COST, "Promo cost cards")}
          {!cost && totals && (
            <p className="mt-3 text-sm text-fg-dim">Add a promo cost to links (Edit on Links list) to see these.</p>
          )}
        </section>
      </div>
      <p className="mt-4 flex flex-wrap justify-end gap-x-4 text-sm text-fg-dim">
        <CoverageNote coverage={coverage} tz={reportTz} />
        <span>Last updated: {q.dataUpdatedAt > 0 ? readStamp(q.dataUpdatedAt, reportTz) : "—"}</span>
      </p>
    </div>
  );
}
