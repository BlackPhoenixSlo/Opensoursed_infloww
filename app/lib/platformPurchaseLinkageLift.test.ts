import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { fanActivityFrom, type TransactionRow } from "@/hooks/useLastPurchases";
import { capabilityPresentation } from "@/lib/capabilityPresentation";
import { CAPABILITIES, accountCan, can, platformRow, type Capability } from "@/lib/platform";

type Entry = { kind: "can" | "lacks" | "unproven"; relay: string[] };
const fixture = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "__fixtures__", name), "utf8"));
const SHIPPED: Record<Capability, Entry> = fixture("platform-reasons.json").platforms.fanvue;
const INSIGHTS = fixture("fanvue-insights.json");
const TRANSACTIONS: TransactionRow[] =
  INSIGHTS[Object.keys(INSIGHTS).find((k) => k.startsWith("GET /api/of/v2/payouts/transactions"))!].list;
const ACCOUNTS = [{ id: "fv", platform: "fanvue" }];

const rowKind = (cap: Capability) => {
  const unproven: readonly Capability[] = platformRow("fanvue").unproven;
  return can("fanvue", cap) ? "can" : unproven.includes(cap) ? "unproven" : "lacks";
};
const kinds = (entries: Record<Capability, Entry>) => Object.fromEntries(CAPABILITIES.map((c) => [c, entries[c].kind]));

describe("shipped table: PURCHASE_LINKAGE lifted", () => {
  it("every Fanvue Capability reads as the Relay table, fan_activity shown", () => {
    expect(SHIPPED.fan_activity).toEqual({ kind: "can", relay: [] });
    expect(Object.fromEntries(CAPABILITIES.map((c) => [c, rowKind(c)]))).toEqual(kinds(SHIPPED));
    expect(capabilityPresentation("fanvue", "fan_activity")).toEqual({ mode: "show" });
    expect(accountCan(ACCOUNTS, "fv", "fan_activity")).toBe(true);
  });

  it("the payouts-transactions answer feeds last purchase, last PPV purchase and recent spend per fan", () => {
    const got = fanActivityFrom([["fv", TRANSACTIONS]]);
    const qp = "fv:100000000000000";
    const orchid = "fv:100000000000001";
    expect([...got.lastPpvPurchase]).toEqual([[qp, "2026-11-05T18:00:00+00:00"], [orchid, "2026-11-03T09:00:00+00:00"]]);
    expect(got.lastPurchase.get(orchid)).toBe("2026-11-04T08:00:00+00:00");
    expect([...got.recentSpend]).toEqual([[qp, 2000], [orchid, 3499]]);
  });
});
