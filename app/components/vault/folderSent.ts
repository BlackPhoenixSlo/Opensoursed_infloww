import type { VaultMediaStat } from "@/hooks/useVaultMediaStats";

export function folderSentTotal(
  items: readonly { id: number | string }[],
  byMedia: Record<string, VaultMediaStat> | undefined,
  complete: boolean,
): number | null {
  if (!complete || !byMedia) return null;
  const seen = new Set<string>();
  let total = 0;
  for (const m of items) {
    const id = String(m.id);
    if (seen.has(id)) continue;
    seen.add(id);
    total += byMedia[id]?.sent ?? 0;
  }
  return total > 0 ? total : null;
}
