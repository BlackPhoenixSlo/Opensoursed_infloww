import type { OfTrackingLink } from "@/hooks/useGrowth";
import { DASH, cvr, share } from "@/components/growth/linkMetrics";

export interface TrackingFunnelSummary {
  clicks: number;
  subscribers: number;
  subCvr: string;
  fansWhoSpent: number | null;
  fansCounted: number;
  spendingCvr: string;
  spendPartial: boolean;
}

export function summarizeTrackingFunnel(links: OfTrackingLink[], pending = 0): TrackingFunnelSummary {
  let clicks = 0;
  let subscribers = 0;
  let fansWhoSpent: number | null = null;
  let fansCounted = 0;
  let spendPartial = pending > 0;

  for (const l of links) {
    clicks += l.clicks;
    subscribers += l.subscribers;
    const hasSpend = l.fans_who_spent != null;
    const hasCounted = l.fans_counted != null;
    if (hasSpend) {
      fansWhoSpent = (fansWhoSpent ?? 0) + l.fans_who_spent!;
      if (hasCounted) fansCounted += l.fans_counted!;
    }
    const countedShort = hasCounted && l.fans_counted! < l.subscribers;
    const missingCounts = !hasSpend || !hasCounted;
    if (l.subscribers > 0 && (missingCounts || countedShort || !!l.pre_ledger)) {
      spendPartial = true;
    } else if (hasSpend && (!hasCounted || !!l.pre_ledger)) {
      spendPartial = true;
    }
  }

  const spendingCvr = fansWhoSpent != null && fansCounted > 0 ? share(fansWhoSpent, fansCounted) : DASH;
  return {
    clicks,
    subscribers,
    subCvr: cvr({ subscribers, clicks }),
    fansWhoSpent,
    fansCounted,
    spendingCvr,
    spendPartial: (fansWhoSpent != null || spendingCvr !== DASH) && spendPartial,
  };
}
