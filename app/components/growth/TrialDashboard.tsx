"use client";

import { useId } from "react";
import { GitMerge, Tag } from "lucide-react";

import { SectionTitle, StatCard } from "@/components/home/ReportsCharts";
import { CreatorFilter, FilterSelect, Switch, Unreachable, unreachableText, useMetaFilter } from "@/components/growth/LinksListFrame";
import { DASH, PARTIAL, TRIAL_TIPS, count, money, updatedAgo } from "@/components/growth/linkMetrics";
import { partialTitle } from "@/components/growth/TrackingDashboard";
import { filterTrialLinks, summarizeTrialLinks, type TrialDashboardSummary } from "@/components/growth/trialDashboardMetrics";
import type { TrialLink } from "@/hooks/useGrowth";
import { useAccountPlatform } from "@/hooks/useCan";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { copyPlatformName } from "@/lib/platform";

export interface TrialDashboardProps {
  accountId: string | null;
  onAccountChange: (id: string) => void;
  links: TrialLink[];
  sources: string[];
  tags: string[];
  ofAvailable: boolean;
  loading: boolean;
  sessionGone: boolean;
  metricsUpdatedAt: string | null;
  metricsRefreshing: boolean;
  hasData: boolean;
  net: boolean;
  onNet: (on: boolean) => void;
  showDeactivated: boolean;
  onShowDeactivated: (on: boolean) => void;
}

type Kpi = {
  title: string;
  tip?: string;
  value: (s: TrialDashboardSummary) => string | null;
  partial?: (s: TrialDashboardSummary) => boolean;
};

const PERFORMANCE: Kpi[] = [
  { title: "Total claims", value: (s) => count(s.claims) },
  {
    title: "Spend/Claim",
    tip: TRIAL_TIPS.spendClaim,
    value: (s) => (s.spendClaim === DASH ? null : s.spendClaim + (s.spendPartial ? PARTIAL : "")),
    partial: (s) => s.spendPartial,
  },
  {
    title: "Total earnings",
    tip: TRIAL_TIPS.earnings,
    value: (s) => (s.earningsCents == null ? null : money(s.earningsCents) + (s.earningsPartial ? PARTIAL : "")),
    partial: (s) => s.earningsPartial,
  },
];

const COST: Kpi[] = [
  {
    title: "Total promo cost",
    tip: `${EXTRA_LABEL}: the Promo cost set on the links, added up`,
    value: (s) => (s.promoCostCents ? money(s.promoCostCents) : null),
  },
  {
    title: "Avg ROI",
    tip: TRIAL_TIPS.roi,
    value: (s) => (s.avgRoi === DASH ? null : s.avgRoi + (s.roiPartial ? PARTIAL : "")),
    partial: (s) => s.roiPartial,
  },
];

export function TrialDashboard({
  accountId, onAccountChange, links: all, sources, tags, ofAvailable, loading, sessionGone,
  metricsUpdatedAt, metricsRefreshing, hasData, net, onNet, showDeactivated, onShowDeactivated,
}: TrialDashboardProps) {
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const mf = useMetaFilter();
  const ids = { perf: useId(), cost: useId() };
  const filtered = filterTrialLinks(all, { showDeactivated, source: mf.source, tag: mf.tag });
  const summary = hasData && ofAvailable ? summarizeTrialLinks(filtered, net) : null;
  const titles: Record<string, string> = { ...partialTitle(platform), "Spend/Claim": "Partial: some claimers have no spend figure yet" };

  const cards = (kpis: Kpi[], label: string) => (
    <ul aria-label={label} className="mt-4 flex flex-wrap gap-4">
      {kpis.map((k) => {
        const v = summary ? k.value(summary) : null;
        const partial = !!summary && !!k.partial?.(summary);
        return (
          <StatCard
            key={k.title}
            label={k.title}
            tip={k.tip}
            value={v ?? DASH}
            variant="link-kpi"
            valueTitle={v != null && partial ? titles[k.title] : undefined}
          />
        );
      })}
    </ul>
  );

  return (
    <div className="px-4 pt-4 mb-4">
      <div className="flex flex-wrap items-center gap-x-4">
        <CreatorFilter accountId={accountId} onAccountChange={onAccountChange} />
        <FilterSelect label="Source" icon={GitMerge} options={sources} value={mf.source} onChange={mf.setSource} />
        <FilterSelect label="Tag" icon={Tag} options={tags} value={mf.tag} onChange={mf.setTag} />
        <Switch label="Show deactivated links" on={showDeactivated} onChange={onShowDeactivated} />
        <Switch label="Show net earnings" on={net} onChange={onNet} />
      </div>
      {hasData && !loading && !ofAvailable && !sessionGone && (
        <Unreachable className="mb-4" text={unreachableText(platform, "showing saved links only.")} />
      )}
      <div className="flex flex-col gap-8">
        <section aria-labelledby={ids.perf}>
          <SectionTitle
            id={ids.perf}
            label="Performance"
            tip="Claims, spend/claim and earnings of the same links: active ones, plus deactivated with Show deactivated links on, after the Source and Tag filters"
          />
          {cards(PERFORMANCE, "Performance cards")}
        </section>
        <section aria-labelledby={ids.cost}>
          <SectionTitle
            id={ids.cost}
            label="Promo cost"
            tip="What the links cost and returned, over the links with a Promo cost (set it with Edit on Links list)"
          />
          {cards(COST, "Promo cost cards")}
          {summary && !summary.promoCostCents && (
            <p className="mt-3 text-sm text-fg-dim">Add a promo cost to links (Edit on Links list) to see these.</p>
          )}
        </section>
      </div>
      <p className="mt-4 flex flex-wrap justify-end gap-x-4 text-sm text-fg-dim">
        <span data-metrics-updated>
          {updatedAgo(metricsUpdatedAt)}
          {metricsRefreshing && " · refreshing…"}
        </span>
      </p>
    </div>
  );
}
