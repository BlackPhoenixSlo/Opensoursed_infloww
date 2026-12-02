import type { IngestHealthResp } from "@/hooks/useStats";

export type CellHealth = { cell: string; ok: true; value: IngestHealthResp }
  | { cell: string; ok: false; down: boolean };

export function payFreshness(parts: CellHealth[]) {
  const down = parts.filter((p) => !p.ok && p.down).map((p) => p.cell);
  const failed = parts.filter((p) => !p.ok && !p.down).map((p) => p.cell);
  const behind = parts.filter((p) => p.ok && p.value.overall_status !== "green").map((p) => p.cell);
  return { healthy: parts.length > 0 && !down.length && !behind.length && !failed.length, down, behind, failed };
}

export const PAY_SCOPE = "These figures exclude sales from Creators on data Cells.";

export function payFreshnessText(f: ReturnType<typeof payFreshness>): string {
  if (f.healthy) return PAY_SCOPE;
  const why = [
    f.down.length ? `${f.down.join(", ")} not answering` : null,
    f.behind.length ? `${f.behind.join(", ")} sales behind` : null,
    f.failed.length ? `${f.failed.join(", ")} health check failed` : null,
  ].filter(Boolean).join("; ");
  return `${PAY_SCOPE} ${why || "No Cell reported sales health"}.`;
}
