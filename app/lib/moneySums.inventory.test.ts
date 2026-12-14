import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const DISPOSITIONS = {
  subtotals: "USD figure over USD rows; each other currency shows as its own subtotal",
  of: "OnlyFans/Fansly-only figure; privacy Creators never reach it",
  creator: "one Creator's own money (a fan's buys, a picked set's prices), in that Creator's currency",
  cells: "Cell merge: rows add only across Cells that agree on currency (sameCurrencyParts); the rest are subtotals",
} as const;

const SUM_SITES: Record<string, [number, keyof typeof DISPOSITIONS]> = {
  "components/assistant/MarkerCards.tsx": [1, "subtotals"],
  "components/chat/composerDraft.ts": [1, "creator"],
  "components/fansly-manager/FanslyEarnings.tsx": [1, "of"],
  "components/fanvue-manager/insightsView.ts": [2, "creator"],
  "components/fanvue-manager/trackingLinksView.ts": [1, "creator"],
  "components/growth/OfferClaimers.tsx": [1, "of"],
  "components/growth/TrackingDashboard.tsx": [2, "of"],
  "components/growth/TrackingLinkDetails.tsx": [1, "of"],
  "components/growth/linkMetrics.ts": [3, "of"],
  "components/growth/scriptStats.ts": [1, "of"],
  "components/home/CompetitorReports.tsx": [2, "subtotals"],
  "components/home/DashboardHeader.tsx": [3, "subtotals"],
  "components/home/ReportsCharts.tsx": [1, "subtotals"],
  "components/home/oneCurrency.ts": [1, "subtotals"],
  "components/home/reportsMath.ts": [3, "subtotals"],
  "components/messages/CustomsTab.tsx": [1, "of"],
  "components/stats/ChattingStatsTable.tsx": [4, "subtotals"],
  "components/stats/PerEmployeeTable.tsx": [5, "subtotals"],
  "components/stats/SalesNeedingAttributionCard.tsx": [1, "subtotals"],
  "components/training/inbox/PracticeInsights.tsx": [1, "creator"],
  "components/vault/vaultManageActions.ts": [1, "creator"],
  "hooks/useLastPurchases.ts": [1, "creator"],
  "hooks/useReferrals.ts": [2, "of"],
  "lib/cellMerges.ts": [1, "subtotals"],
  "lib/cellReads.ts": [1, "cells"],
  "lib/cellStats.ts": [1, "cells"],
  "lib/fanvueFixtures.ts": [1, "creator"],
  "lib/format.ts": [1, "subtotals"],
};

const MONEY = /cents|_SUMS\b/i;
const SITE = /\.reduce\(|\bsum\(|\+=|\?\? 0\) \+ /g;

function sites(src: string): number {
  return src.replace(/\s+/g, " ").split(";").filter((stmt) => MONEY.test(stmt))
    .reduce((n, stmt) => n + (stmt.match(SITE)?.length ?? 0), 0);
}

const ROOTS = ["app", "components", "contexts", "hooks", "lib", "plugins"];

function sources(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) return e.name === "node_modules" || e.name === ".next" ? [] : sources(p);
    return /\.tsx?$/.test(e.name) && !/\.test\.tsx?$/.test(e.name) ? [p] : [];
  });
}

describe("money sum inventory", () => {
  it("a sum split over lines is one site", () => {
    expect(sites("const t = rows.reduce(\n  (n, r) =>\n    n + r.total_cents,\n  0);")).toBe(1);
    expect(sites("was.revenue_cents\n  += e.revenue_cents;")).toBe(1);
    expect(sites("const n = rows.reduce((a, r) => a + r.count, 0);")).toBe(0);
  });

  it("every cross-row money sum in the app is filed with a disposition", () => {
    const root = process.cwd();
    const found: Record<string, number> = {};
    for (const file of ROOTS.flatMap((r) => sources(path.join(root, r)))) {
      const n = sites(fs.readFileSync(file, "utf8"));
      if (n) found[path.relative(root, file)] = n;
    }
    expect(Object.values(SUM_SITES).every(([, d]) => d in DISPOSITIONS)).toBe(true);
    expect(Object.fromEntries(Object.entries(SUM_SITES).map(([f, [n]]) => [f, n]))).toEqual(found);
  });
});
