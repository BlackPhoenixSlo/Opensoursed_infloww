import type { CellMap } from "@/lib/cellInbox";

export type RelayPart<T> =
  | { cell: string | null; control: boolean; ok: true; value: T }
  | { cell: string | null; control: boolean; ok: false; error: unknown };

export interface Merged<T> { value: T; missing: string[] }

export function relaysOf(m: CellMap): string[] {
  return [...new Set([...(m.control ? [m.control] : []), ...m.cells])];
}

export function missingCells(parts: readonly RelayPart<unknown>[]): string[] {
  return parts.flatMap((p) => (!p.ok && p.cell ? [p.cell] : []));
}
