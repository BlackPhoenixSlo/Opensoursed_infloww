import { describe, expect, it } from "vitest";

import {
  SHARE_PARTIAL_COUNT_HINT,
  SHARE_PARTIAL_EARNINGS_HINT,
  SHARE_PARTIAL_SPEND_HINT,
  summarizeShareReport,
  type ShareReportData,
} from "@/components/growth/shareReportMetrics";

type Input = Pick<ShareReportData, "kind" | "include_earnings" | "links">;

describe("summarizeShareReport", () => {
  it.each<[string, Input, Array<{ key: string; label: string; value: string; partial?: boolean; valueTitle?: string }>]>([
    [
      "trial with include_earnings=false omits all earnings and spend KPIs even if row fields exist",
      {
        kind: "trial",
        include_earnings: false,
        links: [
          { name: "A", created_at: null, claims: 10, clicks: 50, earnings_cents: 9900, fans_who_spent: 4, fans_counted: 10 },
          { name: "B", created_at: null, claims: 5, clicks: 25, earnings_cents: 1000, fans_who_spent: 1, fans_counted: 5 },
        ],
      },
      [
        { key: "claims", label: "Total claims", value: "15" },
        { key: "clicks", label: "Clicks", value: "75" },
      ],
    ],
    [
      "campaign with include_earnings=false shows clicks and subscribers only",
      {
        kind: "campaign",
        include_earnings: false,
        links: [
          { name: "A", created_at: null, clicks: 1200, subscribers: 80, earnings_cents: 5000, fans_who_spent: 9, fans_counted: 80 },
        ],
      },
      [
        { key: "clicks", label: "Total clicks", value: "1,200" },
        { key: "subscribers", label: "Total subscribers", value: "80" },
      ],
    ],
    [
      "trial with include_earnings=true sums net earnings and pooled Spend/Claim",
      {
        kind: "trial",
        include_earnings: true,
        links: [
          { name: "A", created_at: null, claims: 2, clicks: 40, earnings_cents: 800, fans_who_spent: 1, fans_counted: 2 },
          { name: "B", created_at: null, claims: 6, clicks: 60, earnings_cents: 1200, fans_who_spent: 3, fans_counted: 6 },
        ],
      },
      [
        { key: "claims", label: "Total claims", value: "8" },
        { key: "clicks", label: "Clicks", value: "100" },
        { key: "earnings", label: "Total earnings", value: "$20", partial: false, valueTitle: undefined },
        { key: "fans_who_spent", label: "Fans who spent", value: "4", partial: false, valueTitle: undefined },
        { key: "spend_rate", label: "Spend/Claim", value: "50.00%", partial: false, valueTitle: undefined },
      ],
    ],
    [
      "campaign with pre_ledger and incomplete coverage marks earnings and spend KPIs partial",
      {
        kind: "campaign",
        include_earnings: true,
        links: [
          {
            name: "Old", created_at: null, clicks: 5, subscribers: 2,
            earnings_cents: null, fans_who_spent: null, fans_counted: 2,
            pre_ledger: true, coverage: { since: "2026-09-10T00:00:00Z", incomplete: true },
          },
          {
            name: "New", created_at: null, clicks: 9, subscribers: 3,
            earnings_cents: 700, fans_who_spent: 1, fans_counted: 3,
            pre_ledger: false, coverage: { since: "2026-09-10T00:00:00Z", incomplete: true },
          },
        ],
      },
      [
        { key: "clicks", label: "Total clicks", value: "14" },
        { key: "subscribers", label: "Total subscribers", value: "5" },
        { key: "earnings", label: "Total earnings", value: "$7 *", partial: true, valueTitle: SHARE_PARTIAL_EARNINGS_HINT },
        { key: "fans_who_spent", label: "Fans who spent", value: "1 *", partial: true, valueTitle: SHARE_PARTIAL_SPEND_HINT },
        { key: "spend_rate", label: "Spending CVR", value: "33.33% *", partial: true, valueTitle: SHARE_PARTIAL_SPEND_HINT },
      ],
    ],
    [
      "empty links list returns dashes",
      { kind: "trial", include_earnings: true, links: [] },
      [
        { key: "claims", label: "Total claims", value: "—" },
        { key: "clicks", label: "Clicks", value: "—" },
        { key: "earnings", label: "Total earnings", value: "—", partial: false, valueTitle: undefined },
        { key: "fans_who_spent", label: "Fans who spent", value: "—", partial: false, valueTitle: undefined },
        { key: "spend_rate", label: "Spend/Claim", value: "—", partial: false, valueTitle: undefined },
      ],
    ],
    [
      "all pre_ledger rows return dashes without partial suffix",
      {
        kind: "campaign",
        include_earnings: true,
        links: [
          { name: "Old", created_at: null, clicks: 10, subscribers: 4, earnings_cents: 999, fans_who_spent: 2, fans_counted: 4, pre_ledger: true },
        ],
      },
      [
        { key: "clicks", label: "Total clicks", value: "10" },
        { key: "subscribers", label: "Total subscribers", value: "4" },
        { key: "earnings", label: "Total earnings", value: "—", partial: false, valueTitle: undefined },
        { key: "fans_who_spent", label: "Fans who spent", value: "—", partial: false, valueTitle: undefined },
        { key: "spend_rate", label: "Spending CVR", value: "—", partial: false, valueTitle: undefined },
      ],
    ],
    [
      "counted fans short of claims marks spend partial; null clicks mark Clicks partial",
      {
        kind: "trial",
        include_earnings: true,
        links: [
          { name: "A", created_at: null, claims: 100, clicks: null, earnings_cents: 400, fans_who_spent: 1, fans_counted: 1 },
          { name: "B", created_at: null, claims: 0, clicks: 0, earnings_cents: 0, fans_who_spent: 0, fans_counted: 0 },
        ],
      },
      [
        { key: "claims", label: "Total claims", value: "100" },
        { key: "clicks", label: "Clicks", value: "0 *", partial: true, valueTitle: SHARE_PARTIAL_COUNT_HINT },
        { key: "earnings", label: "Total earnings", value: "$4 *", partial: true, valueTitle: SHARE_PARTIAL_EARNINGS_HINT },
        { key: "fans_who_spent", label: "Fans who spent", value: "1 *", partial: true, valueTitle: SHARE_PARTIAL_SPEND_HINT },
        { key: "spend_rate", label: "Spend/Claim", value: "100.00% *", partial: true, valueTitle: SHARE_PARTIAL_SPEND_HINT },
      ],
    ],
  ])("%s", (_label, input, want) => {
    expect(summarizeShareReport(input)).toEqual(want);
  });
});
