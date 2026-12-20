import { afterEach, describe, expect, it, vi } from "vitest";

import { copyPlatformName, type Platform } from "@/lib/platform";
import type { OfTrackingLink } from "@/hooks/useGrowth";
import { dateOnly, notOnPlatformTitle, reconnectText, unreachableText } from "./LinksListFrame";
import { summarizeTrackingFunnel } from "./trackingFunnel";

afterEach(() => vi.unstubAllEnvs());

describe("dateOnly", () => {
  it("read a naive stamp as UTC in a New York browser", () => {
    vi.stubEnv("TZ", "America/New_York");
    expect(dateOnly("2026-10-19T23:30:00", "UTC"))
      .toBe(new Date("2026-10-19T12:00:00Z").toLocaleDateString(undefined, { timeZone: "UTC" }));
    expect(dateOnly(null, "UTC")).toBe("—");
  });
});

describe("LinksListFrame copy names the Creator's platform", () => {
  it.each<[string, (p: string) => unknown, Platform, unknown]>([
    ["reconnect", reconnectText, "onlyfans",
      { text: "Creator's OnlyFans account is disconnected from Infloww", relink: "Relink OnlyFans account" }],
    ["reconnect", reconnectText, "privacy",
      { text: "Creator's privacy.com.br account is disconnected from Infloww", relink: "Relink privacy.com.br account" }],
    ["unreachable", (p) => unreachableText(p), "onlyfans", "OnlyFans not reachable — showing nothing."],
    ["unreachable", (p) => unreachableText(p), "privacy", "privacy.com.br not reachable — showing nothing."],
    ["row box title", notOnPlatformTitle, "onlyfans", "Not on OnlyFans"],
    ["row box title", notOnPlatformTitle, "privacy", "Not on privacy.com.br"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toEqual(want);
  });
});

const link = (over: Partial<OfTrackingLink>): OfTrackingLink => ({
  id: 1, code: 1, name: "L", url: "https://example.test/1", url_verified: false,
  clicks: 0, subscribers: 0, created_at: null, end_date: null, is_deleted: false, source: "onlyfans",
  ...over,
});

describe("summarizeTrackingFunnel", () => {
  it.each([
    [
      "complete funnel",
      [
        link({ clicks: 100, subscribers: 20, fans_who_spent: 5, fans_counted: 20 }),
        link({ id: 2, clicks: 300, subscribers: 60, fans_who_spent: 15, fans_counted: 60 }),
      ],
      0,
      { clicks: 400, subscribers: 80, subCvr: "20.00%", fansWhoSpent: 20, fansCounted: 80, spendingCvr: "25.00%", spendPartial: false },
    ],
    [
      "marks partial when fans_counted missing on a link with subscribers",
      [
        link({ clicks: 100, subscribers: 10, fans_who_spent: 4, fans_counted: 10 }),
        link({ id: 2, clicks: 100, subscribers: 10, fans_who_spent: null, fans_counted: null }),
      ],
      0,
      { clicks: 200, subscribers: 20, subCvr: "10.00%", fansWhoSpent: 4, fansCounted: 10, spendingCvr: "40.00%", spendPartial: true },
    ],
    [
      "marks partial when fewer fans counted than subscribers",
      [link({ clicks: 100, subscribers: 10, fans_who_spent: 2, fans_counted: 8 })],
      0,
      { clicks: 100, subscribers: 10, subCvr: "10.00%", fansWhoSpent: 2, fansCounted: 8, spendingCvr: "25.00%", spendPartial: true },
    ],
    [
      "marks partial when pending > 0",
      [link({ clicks: 100, subscribers: 10, fans_who_spent: 2, fans_counted: 10 })],
      1,
      { clicks: 100, subscribers: 10, subCvr: "10.00%", fansWhoSpent: 2, fansCounted: 10, spendingCvr: "20.00%", spendPartial: true },
    ],
    [
      "returns dashes without partial when earnings absent",
      [link({ clicks: 50, subscribers: 5 })],
      0,
      { clicks: 50, subscribers: 5, subCvr: "10.00%", fansWhoSpent: null, fansCounted: 0, spendingCvr: "—", spendPartial: false },
    ],
  ])("%s", (_label, rows, pending, want) => {
    expect(summarizeTrackingFunnel(rows, pending)).toEqual(want);
  });
});
