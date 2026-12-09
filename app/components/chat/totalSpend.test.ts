import { describe, expect, it } from "vitest";

import { drawerSpend, totalSpendOf } from "./totalSpend";

const entry = (spend_cents: number | null) => ({ spend_cents, expired_at: null, subscription_status: null, last_purchase_at: null, currency: null });

describe("totalSpendOf", () => {
  it.each([
    [undefined, undefined, null],
    [entry(null), undefined, null],
    [entry(null), 0, null],
    [entry(null), 900, 900],
    [entry(0), undefined, 0],
    [entry(2000), 900, 2000],
    [entry(500), 900, 900],
  ] as const)("entry %j with ledger %s reads %s", (e, ledger, want) => {
    expect(totalSpendOf(e, ledger)).toBe(want);
  });
});

describe("drawerSpend", () => {
  const base = { recentCents: 0, storedCents: 0, recentLast: null };
  it.each([
    ["OF keeps the largest of OF, recent feed and stored", false, { ...base, ofTotalDollars: 12, recentCents: 2000, storedCents: 900, insightsCents: 9900 }, 2000, null],
    ["OF Last spend is the transactions feed", false, { ...base, recentLast: "2026-11-05T18:00:00Z", ledgerLast: "2026-12-06T02:14:55" }, 0, "2026-11-05T18:00:00Z"],
    ["ledger ignores a feed-only sale", true, { ...base, recentCents: 2000, recentLast: "2026-11-05T18:00:00Z", insightsCents: null }, 0, null],
    ["ledger reads a banked sale and its date", true, { ...base, insightsCents: 300, ledgerLast: "2026-12-06T02:14:55" }, 300, "2026-12-06T02:14:55"],
    ["ledger keeps the stored total", true, { ...base, storedCents: 1500, insightsCents: null }, 1500, null],
  ] as const)("%s", (_l, ledger, s, cents, last) => {
    expect(drawerSpend(ledger, s)).toEqual({ cents, last });
  });
});
