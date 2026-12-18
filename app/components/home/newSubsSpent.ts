import type { NewSubsSpent, NewSubsWindow, NssKey } from "@/hooks/useStats";
import { fmtCents, fmtInt } from "@/lib/format";

export const NSS_KEYS: readonly NssKey[] = ["24h", "48h", "7d", "30d"];
const FORMULA = "Spent % = fans who paid a tip, PPV or post after subscribing (sub price not counted) ÷ OF new subs; deleted fans count as non-spenders.";

export function nssKeyFor(hours: number): NssKey {
  if (hours <= 24) return "24h";
  if (hours <= 48) return "48h";
  if (hours <= 168) return "7d";
  return "30d";
}

export const nssPct = (w: NewSubsWindow): string => (w.of_subs ? `${((100 * w.spent) / w.of_subs).toFixed(1)}%` : "-");

export function nssText(nss: NewSubsSpent | undefined, key: NssKey): string {
  if (!nss) return "-";
  const w = nss[key];
  if (!w) return "collecting";
  return `${w.spent}/${fmtInt(w.of_subs)} · ${nssPct(w)}`;
}

export function nssTip(nss: NewSubsSpent | undefined, key: NssKey): string {
  if (!nss) return "";
  const w = nss[key];
  if (!w) return `Last ${key}: still collecting (${nss.covered_since ? `data since ${nss.covered_since}` : "no subscribe events yet"})`;
  const seen = w.partial && nss.covered_since ? ` (fans seen since ${nss.covered_since})` : "";
  return [
    `Last ${key}: ${w.spent} spent / ${fmtInt(w.of_subs)} new subs · ${nssPct(w)}`,
    `OF new subs: ${fmtInt(w.of_subs)} (${w.source === "of_chart" ? "OF's subscribers chart" : "OF's live subscribe events"})`,
    `Fans we hold: ${fmtInt(w.seen)}${seen}`,
    `Deleted / removed: ${fmtInt(w.deleted)} (OF count − fans we hold)`,
    `Brand-new: ${fmtInt(w.new_fans)} · returning: ${fmtInt(w.returning)}`,
    `Spenders: ${fmtInt(w.spent)}${w.usd == null ? "" : ` · ${fmtCents(Math.round(w.usd * 100))} spent`}`,
    FORMULA,
  ].join("\n");
}
