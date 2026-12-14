import { money } from "@/lib/format";
import type { ManualPpv } from "@/hooks/useFanSpend";

export type PpvLevel = 0 | 1 | 2 | 3;

export const PPV_LEVEL_LABEL: Record<PpvLevel, string> = {
  0: "Never buys",
  1: "Rarely buys",
  2: "Sometimes buys",
  3: "Often buys",
};

const MIN_SENT = 5;
const NEVER_AFTER = 20;

export function ppvLevel(sent: number, bought: number): PpvLevel | null {
  if (sent < MIN_SENT) return null;
  if (bought === 0 && sent >= NEVER_AFTER) return 0;
  if (bought * 20 < sent) return 1;
  if (bought * 5 <= sent) return 2;
  return 3;
}

export interface PpvChip {
  level: PpvLevel;
  text: string;
  title: string;
}

export function ppvChip(ppv: ManualPpv, currency: string | null): PpvChip | null {
  const level = ppvLevel(ppv.sent, ppv.bought);
  if (level === null) return null;
  const pct = Math.round((100 * ppv.bought) / ppv.sent);
  const title = [
    `${PPV_LEVEL_LABEL[level]}: bought ${ppv.bought} of ${ppv.sent} manual PPVs (${pct}%)`,
    `highest ${money(ppv.highestCents, currency)}`,
    `lowest ${money(ppv.lowestCents, currency)}`,
  ].join(" · ");
  return { level, text: `${ppv.bought}/${ppv.sent}`, title };
}
