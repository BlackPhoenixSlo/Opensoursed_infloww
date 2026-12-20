import { DASH, PARTIAL, count, money, share } from "@/components/growth/linkMetrics";

export interface ShareReportRow {
  name: string;
  created_at: string | null;
  claims?: number | null;
  clicks?: number | null;
  subscribers?: number | null;
  earnings_cents?: number | null;
  fans_who_spent?: number | null;
  fans_counted?: number | null;
  pre_ledger?: boolean;
  coverage?: { since: string | null; incomplete: boolean };
}

export interface ShareReportData {
  name: string;
  kind: "trial" | "campaign";
  include_earnings: boolean;
  updated_at: string | null;
  expires_at: string;
  ready: boolean;
  links: ShareReportRow[];
}

export interface ShareOverviewKpi {
  key: string;
  label: string;
  value: string;
  partial?: boolean;
  valueTitle?: string;
}

export const SHARE_PARTIAL_EARNINGS_HINT = "Partial: some links are missing earnings or predate our earnings history";
export const SHARE_PARTIAL_SPEND_HINT = "Partial: some links are missing spend counts or predate our earnings history";

export const SHARE_PARTIAL_COUNT_HINT = "Partial: some links have no figure here";

function countKpi(key: string, label: string, values: Array<number | null | undefined>): ShareOverviewKpi {
  let total: number | null = null;
  let missing = false;
  for (const v of values) {
    if (v == null) missing = true;
    else total = (total ?? 0) + v;
  }
  const partial = total != null && missing;
  const value = total == null ? DASH : count(total);
  return partial ? { key, label, value: value + PARTIAL, partial, valueTitle: SHARE_PARTIAL_COUNT_HINT } : { key, label, value };
}

export function summarizeShareReport(
  report: Pick<ShareReportData, "kind" | "include_earnings" | "links">,
): ShareOverviewKpi[] {
  const { kind, include_earnings, links } = report;
  const trial = kind === "trial";

  const base: ShareOverviewKpi[] = trial
    ? [
      countKpi("claims", "Total claims", links.map((l) => l.claims)),
      countKpi("clicks", "Clicks", links.map((l) => l.clicks)),
    ]
    : [
      countKpi("clicks", "Total clicks", links.map((l) => l.clicks)),
      countKpi("subscribers", "Total subscribers", links.map((l) => l.subscribers)),
    ];

  if (!include_earnings) return base;

  let earningsCents: number | null = null;
  let earningsMissing = false;
  let fansSpent: number | null = null;
  let spentMissing = false;
  let ratioSpent = 0;
  let ratioCounted = 0;
  let ratioMissing = false;

  for (const l of links) {
    const pre = !!l.pre_ledger;
    const joined = trial ? l.claims : l.subscribers;
    const incomplete = !!l.coverage?.incomplete || (joined != null && joined > 0 && (l.fans_counted == null || l.fans_counted < joined));

    if (pre || l.earnings_cents == null) {
      earningsMissing = true;
    } else {
      earningsCents = (earningsCents ?? 0) + l.earnings_cents;
      if (incomplete) earningsMissing = true;
    }

    if (pre || l.fans_who_spent == null) {
      spentMissing = true;
    } else {
      fansSpent = (fansSpent ?? 0) + l.fans_who_spent;
      if (incomplete) spentMissing = true;
    }

    if (pre || l.fans_who_spent == null || l.fans_counted == null) {
      ratioMissing = true;
    } else {
      ratioSpent += l.fans_who_spent;
      ratioCounted += l.fans_counted;
      if (incomplete) ratioMissing = true;
    }
  }

  const earningsPartial = earningsCents != null && earningsMissing;
  const spentPartial = fansSpent != null && spentMissing;
  const ratioRaw = ratioCounted > 0 ? share(ratioSpent, ratioCounted) : DASH;
  const ratioPartial = ratioRaw !== DASH && ratioMissing;

  return [
    ...base,
    {
      key: "earnings",
      label: "Total earnings",
      value: earningsCents == null ? DASH : money(earningsCents) + (earningsPartial ? PARTIAL : ""),
      partial: earningsPartial,
      valueTitle: earningsPartial ? SHARE_PARTIAL_EARNINGS_HINT : undefined,
    },
    {
      key: "fans_who_spent",
      label: "Fans who spent",
      value: fansSpent == null ? DASH : count(fansSpent) + (spentPartial ? PARTIAL : ""),
      partial: spentPartial,
      valueTitle: spentPartial ? SHARE_PARTIAL_SPEND_HINT : undefined,
    },
    {
      key: "spend_rate",
      label: trial ? "Spend/Claim" : "Spending CVR",
      value: ratioRaw === DASH ? DASH : ratioRaw + (ratioPartial ? PARTIAL : ""),
      partial: ratioPartial,
      valueTitle: ratioPartial ? SHARE_PARTIAL_SPEND_HINT : undefined,
    },
  ];
}
