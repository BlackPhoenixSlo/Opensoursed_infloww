"use client";

import { useId } from "react";
import { GitMerge, Tag } from "lucide-react";

import { SectionTitle, StatCard } from "@/components/home/ReportsCharts";
import { CreatorFilter, FilterSelect, Switch, Unreachable, unreachableText, useMetaFilter, useReportTz } from "@/components/growth/LinksListFrame";
import { DASH, PARTIAL, TIPS, count, cvr, linkAverages, money } from "@/components/growth/linkMetrics";
import { CoverageNote, hasNetCols, useLinks, type TabProps } from "@/components/growth/TrackingLinksList";
import { summarizeTrackingFunnel } from "@/components/growth/trackingFunnel";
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

export const FUNNEL_PARTIAL_TITLE =
  "Partial: some links are missing spend or fan counts, counted fewer fans than subscribers, or ended before our earnings history starts";

export function Dashboard({ accountId, onAccountChange, net, onNet, showDeactivated, onShowDeactivated }: TabProps) {
  const { q, links: all, coverage, pending } = useLinks(accountId, net);
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const mf = useMetaFilter();
  const links = all.filter((l) => (!l.is_deleted || showDeactivated) && mf.keep(l));
  const { reportTz } = useReportTz();
  const ids = { perf: useId(), cost: useId(), funnel: useId() };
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
  const funnel = q.data && ofAvailable ? summarizeTrackingFunnel(links, pending) : null;

  const cards = (kpis: Kpi[], label: string) => (
    <ul aria-label={label} className="mt-4 flex flex-wrap gap-4">
      {kpis.map((k) => {
        const counting = pending > 0 && !!k.partial;
        const v = !totals ? null : counting ? `Counting… ${pending} ${pending === 1 ? "link" : "links"}` : k.value(totals, averages, cost);
        const partial = !!totals && !!k.partial?.(totals, averages);
        return (
          <StatCard key={k.title} label={k.title} tip={k.tip} value={v ?? DASH} variant="link-kpi"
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
        <section aria-labelledby={ids.funnel}>
          <SectionTitle
            id={ids.funnel}
            label="Profile funnel"
            tip={`${EXTRA_LABEL}: clicks to subscribers to fans who spent, over the same filtered links`}
          />
          <ol aria-label="Profile funnel steps" className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <li className="rounded-xl p-4 flex flex-col gap-2" style={{ background: "var(--color-bg-elev-1)", color: "var(--color-fg)" }}>
              <span className="text-base leading-5 font-medium text-fg-dim">Clicks</span>
              <span data-funnel-value="clicks" className="text-[32px] leading-9 font-medium tabular-nums truncate">
                {funnel ? count(funnel.clicks) : DASH}
              </span>
              <span className="text-xs text-fg-dim">100% of funnel</span>
            </li>
            <li className="rounded-xl p-4 flex flex-col gap-2" style={{ background: "var(--color-bg-elev-1)", color: "var(--color-fg)" }}>
              <span className="flex items-center justify-between gap-2 text-base leading-5 font-medium text-fg-dim">
                <span>Subscribers</span>
                <span data-funnel-rate="subscribers" className="text-xs font-normal tabular-nums text-fg-dim">
                  {funnel ? funnel.subCvr : DASH} of clicks
                </span>
              </span>
              <span data-funnel-value="subscribers" className="text-[32px] leading-9 font-medium tabular-nums truncate">
                {funnel ? count(funnel.subscribers) : DASH}
              </span>
              <span className="text-xs text-fg-dim">Clicks → Subscribers</span>
            </li>
            <li className="rounded-xl p-4 flex flex-col gap-2" style={{ background: "var(--color-bg-elev-1)", color: "var(--color-fg)" }}>
              <span className="flex items-center justify-between gap-2 text-base leading-5 font-medium text-fg-dim">
                <span>Fans who spent</span>
                <span
                  data-funnel-rate="spending"
                  title={funnel?.spendPartial ? FUNNEL_PARTIAL_TITLE : undefined}
                  className="text-xs font-normal tabular-nums text-fg-dim"
                >
                  {funnel && funnel.spendingCvr !== DASH
                    ? `${funnel.spendingCvr}${funnel.spendPartial ? PARTIAL : ""}`
                    : DASH} of counted fans
                </span>
              </span>
              <span
                data-funnel-value="spending"
                title={funnel?.spendPartial ? FUNNEL_PARTIAL_TITLE : undefined}
                className="text-[32px] leading-9 font-medium tabular-nums truncate"
              >
                {funnel && funnel.fansWhoSpent != null
                  ? `${count(funnel.fansWhoSpent)}${funnel.spendPartial ? PARTIAL : ""}`
                  : DASH}
              </span>
              <span className="text-xs text-fg-dim">Subscribers → Fans who spent</span>
            </li>
          </ol>
        </section>
      </div>
      <p className="mt-4 flex flex-wrap justify-end gap-x-4 text-sm text-fg-dim">
        <CoverageNote coverage={coverage} tz={reportTz} />
        <span>Last updated: {q.dataUpdatedAt > 0 ? readStamp(q.dataUpdatedAt, reportTz) : "—"}</span>
      </p>
    </div>
  );
}
