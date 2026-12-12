import type { FanSpend } from "@/hooks/useFanSpend";
import { FAN_SPEND_SOURCES } from "@/lib/chatSlots";
import type { FanRecord } from "@/lib/relayTypes";

export function storedSpendCents(fan: FanRecord | null | undefined): number {
  if (!fan) return 0;
  return largerSpendCents(fan.lifetime_spend_cents || 0, ...FAN_SPEND_SOURCES.map((f) => f(fan)));
}

// Larger of the figures, never their sum: each can miss what another saw.
export function largerSpendCents(ledgerCents: number, ...others: (number | null | undefined)[]): number {
  return Math.max(ledgerCents, ...others.map((c) => c ?? 0));
}

// Null = unknown (no spend-batch entry, or the entry's spend is unknown), not 0.
export function totalSpendOf(entry: Pick<FanSpend, "spend_cents"> | undefined, ledgerCents: number | undefined): number | null {
  if (!entry || (entry.spend_cents === null && !ledgerCents)) return null;
  return Math.max(entry.spend_cents ?? 0, ledgerCents ?? 0);
}

export interface DrawerSpendInputs {
  ofTotalDollars?: number;
  recentCents: number;
  storedCents: number;
  insightsCents?: number | null;
  recentLast: string | null;
  ledgerLast?: string | null;
  ledgerNetCents?: number | null;
}

export function drawerSpend(fromLedger: boolean, s: DrawerSpendInputs): { cents: number; last: string | null; net: boolean } {
  if (fromLedger) return { cents: Math.max(s.storedCents, s.insightsCents ?? 0), last: s.ledgerLast ?? null, net: false };
  const of = typeof s.ofTotalDollars === "number" ? Math.round(s.ofTotalDollars * 100) : 0;
  if (s.ledgerNetCents != null) return { cents: Math.max(of, s.ledgerNetCents), last: s.recentLast, net: true };
  return { cents: Math.max(of, s.recentCents, s.storedCents), last: s.recentLast, net: false };
}
