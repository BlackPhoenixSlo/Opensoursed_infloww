import { RelayError } from "@/lib/relay";
import { groupByCell, type CellMap } from "@/lib/cellInbox";

export type CellWrite<T> = { cell: string | null; accounts: string[] } & ({ ok: true; value: T } | { ok: false; error: unknown });

export type FailedCell = Extract<CellWrite<never>, { ok: false }>;

export function relayErrorKey(error: unknown): string | undefined {
  if (!(error instanceof RelayError)) return undefined;
  const body = error.body;
  if (!body || typeof body !== "object" || !("detail" in body)) return undefined;
  const detail = body.detail;
  if (!detail || typeof detail !== "object" || !("error" in detail)) return undefined;
  return typeof detail.error === "string" ? detail.error : undefined;
}

export function cellFailure(error: unknown, cell?: string | null): string {
  if (cell === null) return "No Cell placement";
  if (error instanceof RelayError) {
    const key = relayErrorKey(error);
    return `Request failed (HTTP ${error.status}${key ? `, ${key}` : ""})`;
  }
  return error instanceof TypeError ? "Connection failed" : error instanceof Error ? error.message : "Request failed";
}

export function creatorList(accounts: readonly string[], nameOf: (id: string) => string | undefined, cell: string | null): string {
  const names = accounts.flatMap((id) => {
    const name = nameOf(id);
    return name ? [name] : [];
  });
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
export type CopyCell = { cell: string | null; accounts: string[] } &
  ({ copied: number } | { copied: null; failure: string });

export function copyOutcome(cells: readonly CopyCell[] | undefined): "success" | "partial" | "failed" {
  if (!cells?.some((c) => c.copied === null)) return "success";
  return cells.every((c) => c.copied === null) ? "failed" : "partial";
}

export function mergeCopies(results: CellWrite<CopyCounts>[]): CopyCounts & { cells: CopyCell[] } {
  const total: CopyCounts = { copied: 0, skipped: 0, media_dropped: 0 };
  for (const r of results) {
    if (!r.ok) continue;
    total.copied += r.value.copied;
    total.skipped += r.value.skipped;
    total.media_dropped += r.value.media_dropped;
  }
  return { ...total, cells: results.map((r) => ({ cell: r.cell, accounts: r.accounts, ...(r.ok ? { copied: r.value.copied } : { copied: null, failure: cellFailure(r.error, r.cell) }) })) };
}

export function mergeSplitConfigs<C>(results: CellWrite<{ configs: Record<string, C> }>[]): Record<string, C> {
  return Object.assign({}, ...results.flatMap((r) => (r.ok ? [r.value.configs] : [])));
}
