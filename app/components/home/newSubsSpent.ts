import type { NewSubsPart, NewSubsSpent, NewSubsWindow, NssKey } from "@/hooks/useStats";
import { fmtCents } from "@/lib/format";

export const NSS_KEYS: readonly NssKey[] = ["24h", "48h", "7d", "30d"];
const PART_LABELS: readonly [keyof NewSubsWindow, string][] = [
  ["subs", "All subs"], ["fans", "Distinct fans"], ["new_fans", "New to us"],
  ["returning", "Returning"], ["repeat", "Repeat subs"],
];

export function nssKeyFor(hours: number): NssKey {
  if (hours <= 24) return "24h";
  if (hours <= 48) return "48h";
  if (hours <= 168) return "7d";
  return "30d";
}

export const nssPct = (p: NewSubsPart): string => (p.n ? `${((100 * p.spent) / p.n).toFixed(1)}%` : "-");

export function nssText(nss: NewSubsSpent | undefined, key: NssKey): string {
  if (!nss) return "-";
  const w = nss[key];
  if (!w) return "collecting";
  return `${w.subs.spent}/${w.subs.n} · ${nssPct(w.subs)}`;
}

export function nssTip(nss: NewSubsSpent | undefined, key: NssKey): string {
  const w = nss?.[key];
  if (!nss) return "";
  if (!w) return `Last ${key}: still collecting (${nss.covered_since ? `data since ${nss.covered_since}` : "no subscribe events yet"})`;
  return [`Last ${key}, spent after subscribing:`, ...PART_LABELS.map(([k, label]) => {
    const p = w[k];
    const money = p.usd == null ? "" : ` · ${fmtCents(Math.round(p.usd * 100))}`;
    return `${label}: ${p.spent}/${p.n} · ${nssPct(p)}${money}`;
  })].join("\n");
}
