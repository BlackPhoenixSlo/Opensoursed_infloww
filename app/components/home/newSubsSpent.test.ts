import { describe, expect, it } from "vitest";

import type { NewSubsSpent, NewSubsWindow } from "@/hooks/useStats";

import { nssKeyFor, nssText, nssTip } from "./newSubsSpent";

const part = (n: number, spent: number, usd: number | null = 0) => ({ n, spent, usd });
const win = (n: number, spent: number): NewSubsWindow => ({
  subs: part(n, spent, 123.4), fans: part(n - 1, spent), new_fans: part(n - 2, 0), returning: part(1, spent), repeat: part(1, 0),
});
const NSS: NewSubsSpent = { covered_since: "2026-12-15T10:00:00", "24h": win(106, 9), "48h": win(169, 14), "7d": null, "30d": null };

describe("nssKeyFor", () => {
  it.each([[0, "24h"], [24, "24h"], [25, "48h"], [48, "48h"], [72, "7d"], [168, "7d"], [169, "30d"], [720, "30d"]] as const)(
    "%d h → %s", (h, want) => expect(nssKeyFor(h)).toBe(want));
});

describe("nssText", () => {
  it.each([
    [NSS, "24h", "9/106 · 8.5%"],
    [NSS, "48h", "14/169 · 8.3%"],
    [NSS, "7d", "collecting"],
    [undefined, "24h", "-"],
    [{ ...NSS, "24h": win(0, 0) }, "24h", "0/0 · -"],
  ] as const)("%#", (nss, key, want) => expect(nssText(nss as NewSubsSpent | undefined, key)).toBe(want));
});

describe("nssTip", () => {
  it("lists every part with its money", () => {
    const tip = nssTip(NSS, "24h");
    expect(tip).toContain("All subs: 9/106 · 8.5% · $123");
    expect(tip).toContain("Distinct fans: 9/105");
    expect(tip).toContain("Returning: 9/1");
    expect(tip).toContain("Repeat subs: 0/1 · 0.0%");
  });
  it("says collecting with the start", () => expect(nssTip(NSS, "30d")).toContain("since 2026-12-15T10:00:00"));
  it("drops money a non-USD Creator can't sum", () =>
    expect(nssTip({ ...NSS, "24h": { ...win(106, 9), subs: part(106, 9, null) } }, "24h")).toContain("All subs: 9/106 · 8.5%\n"));
  it("says when nothing came in yet", () =>
    expect(nssTip({ ...NSS, covered_since: null, "24h": null }, "24h")).toContain("no subscribe events yet"));
  it("is empty without the flag", () => expect(nssTip(undefined, "24h")).toBe(""));
});
