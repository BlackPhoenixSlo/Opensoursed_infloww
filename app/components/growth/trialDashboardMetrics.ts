import type { TrialLink } from "@/hooks/useGrowth";
import { DASH, linkAverages, metaKeep, share } from "@/components/growth/linkMetrics";

export interface TrialFilterOptions {
  showDeactivated: boolean;
  source?: string;
  tag?: string;
}

export function filterTrialLinks(links: TrialLink[], opts: TrialFilterOptions): TrialLink[] {
  return links.filter((l) =>
    (opts.showDeactivated || l.status !== "finished")
    && metaKeep(l, opts.source ?? "", opts.tag ?? ""),
  );
}

export interface TrialDashboardSummary {
  claims: number;
  spendClaim: string;
  earningsCents: number | null;
  earningsPartial: boolean;
  promoCostCents: number;
  avgRoi: string;
  roiPartial: boolean;
  spendPartial: boolean;
}

export function summarizeTrialLinks(links: TrialLink[], net: boolean): TrialDashboardSummary {
  let claims = 0;
  let spent = 0;
  let counted = 0;
  let spendPartial = false;
  let earningsCents: number | null = null;
  let earningsPartial = false;
  let promoCostCents = 0;

  const costed = links.map((l) => {
    claims += l.claim_counts;
    const m = l.metrics;
    if (m?.fans_who_spent != null && m?.fans_counted != null) {
      spent += m.fans_who_spent;
      counted += m.fans_counted;
    }
    const uncached = m?.claimers != null && m.claimers < l.claim_counts;
    if (l.claim_counts > 0 && (!m || m.fans_counted == null || m.spend_unknown > 0 || uncached)) spendPartial = true;
    const earn = m ? (net ? m.earnings_net_cents : m.earnings_cents) : null;
    const partial = !!m && ((net && m.net_missing_count > 0) || m.spend_unknown > 0 || (m.claimers != null && m.claimers < l.claim_counts));
    if (earn == null) {
      earningsPartial = true;
    } else {
      earningsCents = (earningsCents ?? 0) + earn;
      if (partial) earningsPartial = true;
    }
    if (l.promo_cost_cents && l.promo_cost_cents > 0) {
      promoCostCents += l.promo_cost_cents;
    }
    return {
      promo_cost_cents: l.promo_cost_cents,
      clicks: l.clicks_count ?? 0,
      subscribers: l.claim_counts,
      earnings_cents: earn,
      earnings_partial: partial,
    };
  });

  const avg = linkAverages(costed);
  return {
    claims,
    spendClaim: counted > 0 ? share(spent, counted) : DASH,
    earningsCents,
    earningsPartial: earningsCents != null && earningsPartial,
    promoCostCents,
    avgRoi: avg.roi,
    roiPartial: avg.roiPartial,
    spendPartial: counted > 0 && spendPartial,
  };
}
