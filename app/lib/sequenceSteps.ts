import type { SavedReply } from "@/lib/relay";

export const NO_STEP = "–";

export function sequenceSteps(rows: readonly SavedReply[]): Array<{ r: SavedReply; label: string }> {
  const order = (r: SavedReply) => r.script_step ?? Number.POSITIVE_INFINITY;
  const sorted = [...rows].sort((a, b) => (order(a) === order(b) ? 0 : order(a) < order(b) ? -1 : 1) || a.id - b.id);
  const perStep = new Map<number, number>();
  for (const r of sorted) if (r.script_step != null) perStep.set(r.script_step, (perStep.get(r.script_step) ?? 0) + 1);
  const seen = new Map<number, number>();
  return sorted.map((r) => {
    const step = r.script_step;
    if (step == null) return { r, label: NO_STEP };
    const i = (seen.get(step) ?? 0) + 1;
    seen.set(step, i);
    return { r, label: (perStep.get(step) ?? 1) > 1 ? `${step}.${i}` : String(step) };
  });
}
