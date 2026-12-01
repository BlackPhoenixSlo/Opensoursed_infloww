import type { IngestHealthResp } from "@/hooks/useStats";

export type CellHealth = { cell: string; ok: true; value: IngestHealthResp } | { cell: string; ok: false };

export interface PayFreshness { final: boolean; down: string[]; behind: string[] }

export function payFreshness(parts: CellHealth[]): PayFreshness {
  const down = parts.filter((p) => !p.ok).map((p) => p.cell);
  const behind = parts.filter((p) => p.ok && p.value.overall_status !== "green").map((p) => p.cell);
  return { final: parts.length > 0 && !down.length && !behind.length, down, behind };
}

export function payFreshnessText(f: PayFreshness): string {
  if (f.final) return "Every Cell's sales are up to date: these figures are final.";
  const why = [
    f.down.length ? `${f.down.join(", ")} not answering` : null,
    f.behind.length ? `${f.behind.join(", ")} sales behind` : null,
  ].filter(Boolean).join("; ");
  return `Not final yet: ${why || "no Cell answered"}. Earnings can still change.`;
}
