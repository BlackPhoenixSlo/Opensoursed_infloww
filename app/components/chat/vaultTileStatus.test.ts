import { describe, expect, it } from "vitest";

import type { FanVaultEntry } from "@/hooks/useFanVaultHistory";
import type { VaultMedia } from "@/lib/relay";
import {
  describeTile, resolveStatus, tileGreyed, tileTitle, wallStateOf, type WallState,
} from "./vaultTileStatus";

const entry = (p: Partial<FanVaultEntry> = {}): FanVaultEntry => ({
  send_count: 1, last_sent_at: null, last_price_cents: 0, was_purchased: false,
  last_purchase_at: null, total_paid_cents: 0, ...p,
});
const m = { id: 42, type: "video" } as VaultMedia;

const UNLOCKED = entry({ was_purchased: true, last_price_cents: 699, total_paid_cents: 1500 });
const LOCKED = entry({ last_price_cents: 1250, send_count: 2 });
const FREE = entry({ send_count: 3 });

describe("resolveStatus", () => {
  it.each<[string, FanVaultEntry | undefined, boolean, string | null]>([
    ["unlocked beats everything", UNLOCKED, true, "unlocked"],
    ["sent paid, not bought → locked", LOCKED, true, "locked"],
    ["sent free", FREE, false, "free"],
    ["wall only", undefined, true, "on-wall"],
    ["nothing", undefined, false, null],
  ])("%s", (_n, e, onWall, want) => expect(resolveStatus(e, onWall)).toBe(want));
});

describe("describeTile", () => {
  it.each<[string, FanVaultEntry, WallState, string]>([
    ["unlocked with total paid", UNLOCKED, null, "video · 42 · UNLOCKED (fan paid) ($15)"],
    ["unlocked, nothing paid recorded, on wall", entry({ was_purchased: true }), "priced", "video · 42 · UNLOCKED (fan paid) · also on wall"],
    ["locked", LOCKED, null, "video · 42 · locked · sent at $12.50 (2×)"],
    ["locked, free on wall", LOCKED, "free", "video · 42 · locked · sent at $12.50 (2×) · also on wall (free)"],
    ["free on wall", FREE, "priced", "video · 42 · sent free (3×) · also on wall"],
  ])("%s", (_n, e, wall, want) => expect(describeTile(m, e, wall)).toBe(want));
});

describe("a EUR Creator's vault history reads in EUR", () => {
  it("tile title uses the entry's currency; a mixed ledger reads —", () => {
    const eur = entry({ was_purchased: true, last_price_cents: 1250, total_paid_cents: 20011, currency: "EUR" });
    expect(describeTile(m, eur, null)).toBe("video · 42 · UNLOCKED (fan paid) (€200.11)");
    expect(describeTile(m, { ...eur, was_purchased: false, send_count: 1 }, null)).toBe("video · 42 · locked · sent at €12.50 (1×)");
    expect(describeTile(m, { ...eur, currency: null }, null)).toBe("video · 42 · UNLOCKED (fan paid) (—)");
  });
});

describe("tileGreyed", () => {
  it.each<[string, FanVaultEntry | undefined, WallState, boolean]>([
    ["unlocked", UNLOCKED, null, true],
    ["sent free", FREE, "priced", true],
    ["locked, free on wall", LOCKED, "free", true],
    ["locked, priced wall", LOCKED, "priced", false],
    ["free wall only", undefined, "free", true],
    ["priced wall only", undefined, "priced", false],
    ["nothing", undefined, null, false],
  ])("%s", (_n, e, wall, want) => expect(tileGreyed(e, wall)).toBe(want));
});

describe("wallStateOf", () => {
  const wall = { set: new Set([1, 2]), priceById: new Map([[2, 999]]) };
  it.each<[number, WallState]>([[1, "free"], [2, "priced"], [3, null]])("%s → %s", (id, want) => expect(wallStateOf(wall, id)).toBe(want));
});

describe("tileTitle", () => {
  it.each<[string, FanVaultEntry | undefined, WallState, string | null]>([
    ["sent wins over wall", FREE, "free", "video · 42 · sent free (3×) · also on wall (free)"],
    ["free wall only", undefined, "free", "video · 42 · on wall (free)"],
    ["priced wall only", undefined, "priced", "video · 42 · on wall"],
    ["nothing", undefined, null, null],
  ])("%s", (_n, e, wall, want) => expect(tileTitle(m, e, wall)).toBe(want));
});
