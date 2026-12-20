import { describe, expect, it } from "vitest";

import { filterTrialLinks, summarizeTrialLinks } from "@/components/growth/trialDashboardMetrics";
import type { TrialLink } from "@/hooks/useGrowth";

const link = (over: Partial<TrialLink> = {}): TrialLink => ({
  id: 1,
  of_trial_id: 9001,
  name: "Trial",
  url: "https://of.test/t",
  subscribe_days: 7,
  subscribe_counts: 10,
  claim_counts: 4,
  clicks_count: 20,
  expired_at: null,
  status: "active",
  created_at: null,
  source: "onlyfans",
  metrics: {
    earnings_cents: null,
    earnings_net_cents: null,
    fans_who_spent: null,
    fans_counted: null,
    claimers: null,
    spend_unknown: 0,
    net_missing_count: 0,
  },
  promo_cost_cents: null,
  link_source: null,
  tags: [],
  ...over,
});

describe("filterTrialLinks", () => {
  const rows = [
    link({ of_trial_id: 1, name: "Active Reddit", status: "active", link_source: "Reddit", tags: ["spring"] }),
    link({ of_trial_id: 2, name: "Spent Reddit", status: "finished", link_source: "Reddit", tags: ["spring"] }),
    link({ of_trial_id: 3, name: "Unknown Twitter", status: "unknown", link_source: "Twitter", tags: ["fall"] }),
  ];

  it.each([
    ["deactivated off", { showDeactivated: false }, ["Active Reddit", "Unknown Twitter"]],
    ["deactivated on", { showDeactivated: true }, ["Active Reddit", "Spent Reddit", "Unknown Twitter"]],
    ["source filter", { showDeactivated: true, source: "Reddit" }, ["Active Reddit", "Spent Reddit"]],
    ["source filter + deactivated off", { showDeactivated: false, source: "Reddit" }, ["Active Reddit"]],
    ["tag filter", { showDeactivated: true, tag: "fall" }, ["Unknown Twitter"]],
    ["source + tag mismatch", { showDeactivated: true, source: "Reddit", tag: "fall" }, []],
    ["source + tag ignore case", { showDeactivated: true, source: "twitter", tag: "FALL" }, ["Unknown Twitter"]],
  ])("%s", (_label, opts, want) => {
    expect(filterTrialLinks(rows, opts).map((r) => r.name)).toEqual(want);
  });
});

describe("summarizeTrialLinks", () => {
  it.each([
    [
      "empty list",
      [],
      true,
      { claims: 0, spendClaim: "—", earningsCents: null, earningsPartial: false, promoCostCents: 0, avgRoi: "—", roiPartial: false, spendPartial: false },
    ],
    [
      "pooled net figures with promo cost",
      [
        link({
          claim_counts: 4,
          promo_cost_cents: 5000,
          metrics: { earnings_cents: 15000, earnings_net_cents: 12000, fans_who_spent: 2, fans_counted: 4, claimers: 4, spend_unknown: 0, net_missing_count: 0 },
        }),
        link({
          claim_counts: 6,
          promo_cost_cents: 5000,
          metrics: { earnings_cents: 25000, earnings_net_cents: 20000, fans_who_spent: 3, fans_counted: 6, claimers: 6, spend_unknown: 0, net_missing_count: 0 },
        }),
      ],
      true,
      { claims: 10, spendClaim: "50.00%", earningsCents: 32000, earningsPartial: false, promoCostCents: 10000, avgRoi: "220.00%", roiPartial: false, spendPartial: false },
    ],
    [
      "gross figures when net is false",
      [
        link({
          claim_counts: 4,
          promo_cost_cents: 5000,
          metrics: { earnings_cents: 15000, earnings_net_cents: 12000, fans_who_spent: 2, fans_counted: 4, claimers: 4, spend_unknown: 0, net_missing_count: 1 },
        }),
      ],
      false,
      { claims: 4, spendClaim: "50.00%", earningsCents: 15000, earningsPartial: false, promoCostCents: 5000, avgRoi: "200.00%", roiPartial: false, spendPartial: false },
    ],
    [
      "partial when net has missing count or sibling lacks earnings",
      [
        link({
          claim_counts: 4,
          promo_cost_cents: 5000,
          metrics: { earnings_cents: 15000, earnings_net_cents: 12000, fans_who_spent: 2, fans_counted: 4, claimers: 4, spend_unknown: 0, net_missing_count: 1 },
        }),
        link({
          claim_counts: 2,
          promo_cost_cents: 2000,
        }),
      ],
      true,
      { claims: 6, spendClaim: "50.00%", earningsCents: 12000, earningsPartial: true, promoCostCents: 7000, avgRoi: "140.00%", roiPartial: true, spendPartial: true },
    ],
    [
      "spend partial when most claimers have unknown spend",
      [
        link({
          claim_counts: 100,
          metrics: { earnings_cents: 500, earnings_net_cents: 400, fans_who_spent: 1, fans_counted: 1, claimers: 100, spend_unknown: 99, net_missing_count: 0 },
        }),
      ],
      true,
      { claims: 100, spendClaim: "100.00%", earningsCents: 400, earningsPartial: true, promoCostCents: 0, avgRoi: "—", roiPartial: false, spendPartial: true },
    ],
    [
      "partial when cached claimers fall short of live claims",
      [
        link({
          claim_counts: 100,
          metrics: { earnings_cents: 500, earnings_net_cents: 400, fans_who_spent: 1, fans_counted: 1, claimers: 1, spend_unknown: 0, net_missing_count: 0 },
        }),
      ],
      true,
      { claims: 100, spendClaim: "100.00%", earningsCents: 400, earningsPartial: true, promoCostCents: 0, avgRoi: "—", roiPartial: false, spendPartial: true },
    ],
  ])("%s", (_label, rows, net, want) => {
    expect(summarizeTrialLinks(rows, net)).toEqual(want);
  });
});
