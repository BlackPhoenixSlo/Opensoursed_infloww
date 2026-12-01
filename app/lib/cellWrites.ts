import { groupByCell, type CellMap } from "@/lib/cellInbox";

export type CellWrite<T> = { cell: string | null; accounts: string[] } & ({ ok: true; value: T } | { ok: false; error: unknown });

export class CellWriteError extends Error {
  readonly accounts: string[];
  constructor(readonly failed: { cell: string | null; accounts: string[] }[], readonly cause: unknown) {
    const accounts = failed.flatMap((r) => r.accounts);
    super(`Not saved for ${accounts.length} Creator${accounts.length === 1 ? "" : "s"}: their Cell did not answer.`);
    this.accounts = accounts;
  }
}

export function creatorList(accounts: readonly string[], nameOf: (id: string) => string, cell: string | null): string {
  const names = accounts.map(nameOf).filter((n, i) => n !== accounts[i]);
  const unnamed = accounts.length - names.length;
  if (unnamed) names.push(`${unnamed} Creator${unnamed === 1 ? "" : "s"}${cell ? ` on Cell ${cell}` : ""}`);
  return names.join(", ");
}

export async function writeByCell<T>(
  m: CellMap, accounts: readonly string[], write: (cell: string, accounts: string[]) => Promise<T>,
): Promise<CellWrite<T>[]> {
  const ids = [...new Set(accounts)];
  const groups = groupByCell(ids, m);
  const settled = await Promise.allSettled(groups.map(([cell, part]) => write(cell, part)));
  const out = groups.map(([cell, part], i): CellWrite<T> => {
    const s = settled[i];
    return s.status === "fulfilled" ? { cell, accounts: part, ok: true, value: s.value } : { cell, accounts: part, ok: false, error: s.reason };
  });
  const placed = new Set(groups.flatMap(([, part]) => part));
  const lost = ids.filter((a) => !placed.has(a));
  return lost.length ? [...out, { cell: null, accounts: lost, ok: false, error: new Error("not placed on any Cell") }] : out;
}

export interface CopyCounts { copied: number; skipped: number; media_dropped: number }
export interface CopyCell { cell: string | null; accounts: string[]; copied: number | null }

export function mergeCopies(results: CellWrite<CopyCounts>[]): CopyCounts & { cells: CopyCell[] } {
  const total: CopyCounts = { copied: 0, skipped: 0, media_dropped: 0 };
  for (const r of results) {
    if (!r.ok) continue;
    total.copied += r.value.copied;
    total.skipped += r.value.skipped;
    total.media_dropped += r.value.media_dropped;
  }
  return { ...total, cells: results.map((r) => ({ cell: r.cell, accounts: r.accounts, copied: r.ok ? r.value.copied : null })) };
}

export function mergeSplitConfigs<C>(results: CellWrite<{ configs: Record<string, C> }>[]): Record<string, C> {
  return Object.assign({}, ...results.flatMap((r) => (r.ok ? [r.value.configs] : [])));
}
