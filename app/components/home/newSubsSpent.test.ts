import { describe, expect, it } from "vitest";

import type { NewSubsSpent, NewSubsWindow, PerModelRow } from "@/hooks/useStats";

import { nssKeyFor, nssText, nssTip } from "./newSubsSpent";
import { STAT_COLS, cellText, rangeEndsNow } from "./reportsMath";

const win = (of_subs: number, spent: number, seen: number, extra: Partial<NewSubsWindow> = {}): NewSubsWindow => ({
  of_subs, source: "of_chart", seen, deleted: Math.max(0, of_subs - seen), new_fans: seen - 37, returning: 37,
  spent, usd: 1234.5, partial: false, ...extra,
});
const NSS: NewSubsSpent = {
  covered_since: "2026-12-15T10:00:00",
  "24h": win(128, 10, 128, { source: "ws" }), "48h": win(203, 14, 203, { source: "ws" }),
  "7d": win(513, 40, 492, { partial: true }), "30d": win(1415, 141, 1290, { partial: true }),
};

describe("nssKeyFor", () => {
  it.each([[0, "24h"], [24, "24h"], [25, "48h"], [48, "48h"], [72, "7d"], [168, "7d"], [169, "30d"], [720, "30d"]] as const)(
    "%d h → %s", (h, want) => expect(nssKeyFor(h)).toBe(want));
});

describe("nssText: spent / OF new subs", () => {
  it.each([
    [NSS, "24h", "10/128 · 7.8%"],
    [NSS, "48h", "14/203 · 6.9%"],
    [NSS, "7d", "40/513 · 7.8%"],
    [NSS, "30d", "141/1,415 · 10.0%"],
    [{ ...NSS, "7d": null }, "7d", "collecting"],
    [undefined, "24h", "-"],
    [{ ...NSS, "24h": win(0, 0, 0) }, "24h", "0/0 · -"],
  ] as const)("%#", (nss, key, want) => expect(nssText(nss as NewSubsSpent | undefined, key)).toBe(want));
});

describe("nssTip: the full calc", () => {
  it("shows OF count, held, deleted gap, new vs returning, spenders, $ and the formula", () => {
    const tip = nssTip(NSS, "7d");
    expect(tip).toContain("Last 7d: 40 spent / 513 new subs · 7.8%");
    expect(tip).toContain("OF new subs: 513 (OF's subscribers chart)");
    expect(tip).toContain("Fans we hold: 492 (fans seen since 2026-12-15T10:00:00)");
    expect(tip).toContain("Deleted / removed: 21");
    expect(tip).toContain("Brand-new: 455 · returning: 37");
    expect(tip).toContain("Spenders: 40 · $1,235 spent");
    expect(tip).toMatch(/deleted fans count as non-spenders/);
  });
  it("names the live events for 24h and no seen-since note when covered", () => {
    const tip = nssTip(NSS, "24h");
    expect(tip).toContain("OF's live subscribe events");
    expect(tip).toContain("Fans we hold: 128\n");
  });
  it("drops money a non-USD Creator can't sum", () =>
    expect(nssTip({ ...NSS, "24h": win(128, 10, 128, { usd: null }) }, "24h")).toContain("Spenders: 10\n"));
  it("says collecting with the start", () => expect(nssTip({ ...NSS, "30d": null }, "30d")).toContain("since 2026-12-15T10:00:00"));
  it("says when nothing came in yet", () =>
    expect(nssTip({ ...NSS, covered_since: null, "24h": null }, "24h")).toContain("no subscribe events yet"));
  it("is empty without the flag", () => expect(nssTip(undefined, "24h")).toBe(""));
});

describe("New subs → spent column on a past range", () => {
  const col = STAT_COLS.find((c) => c.key === "newSubsSpent")!;
  const m = { new_subs_spent: NSS } as unknown as PerModelRow;
  const now = Date.parse("2026-12-17T12:00:00Z");
  it.each([
    ["range ending today", "2026-12-17T23:59:59.999Z", "10/128 · 7.8%"],
    ["no end", null, "10/128 · 7.8%"],
    ["yesterday", "2026-12-16T23:59:59.999Z", "-"],
  ] as const)("%s", (_n, toIso, want) => {
    const ctx = { hours: 24, agencyCents: 0, net: false, endsNow: rangeEndsNow(toIso, now) };
    expect(cellText(col, m, ctx)).toBe(want);
    if (want === "-") expect(col.tip!(m, ctx)).toBe("Rolling windows ending now; pick a range ending today");
  });
});
