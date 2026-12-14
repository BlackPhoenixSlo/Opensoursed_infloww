export const CELL_PROBE_MS = 2_000;
export const CELL_QUIET_MS = 37_000;
export const CHIP_TEXT = "updating, sends wait";

export interface CellUpdating { cells: readonly string[]; down: readonly string[]; loud: readonly string[] }
export type CellUpdatingAction =
  | { type: "cells"; cells: readonly string[] }
  | { type: "down"; cell: string; loud?: boolean }
  | { type: "loud"; cell: string }
  | { type: "ready"; cell: string };

export const CELLS_OK: CellUpdating = { cells: [], down: [], loud: [] };

const sorted = (xs: Iterable<string>) => [...new Set(xs)].sort((a, b) => a.localeCompare(b));
const same = (a: readonly string[], b: readonly string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

export function cellUpdatingReducer(s: CellUpdating, a: CellUpdatingAction): CellUpdating {
  switch (a.type) {
    case "cells": {
      const cells = sorted(a.cells);
      if (same(cells, s.cells)) return s;
      const down = s.down.filter((c) => cells.includes(c));
      return { cells, down, loud: s.loud.filter((c) => down.includes(c)) };
    }
    case "down": {
      const alreadyDown = s.down.includes(a.cell);
      const wantLoud = !!a.loud && !s.loud.includes(a.cell);
      if (alreadyDown && !wantLoud) return s;
      return {
        ...s,
        down: alreadyDown ? s.down : sorted([...s.down, a.cell]),
        loud: wantLoud ? sorted([...s.loud, a.cell]) : s.loud,
      };
    }
    case "loud":
      return !s.down.includes(a.cell) || s.loud.includes(a.cell) ? s : { ...s, loud: sorted([...s.loud, a.cell]) };
    case "ready":
      return s.down.includes(a.cell) || s.loud.includes(a.cell)
        ? { ...s, down: s.down.filter((c) => c !== a.cell), loud: s.loud.filter((c) => c !== a.cell) }
        : s;
  }
}

export type CellVerdict = "down" | "check" | null;

export function cellVerdict(f: { down: boolean; timedOut: boolean; controlWait: boolean }): CellVerdict {
  if (!f.down) return null;
  if (!f.timedOut) return "down";
  return f.controlWait ? null : "check";
}

export const shownDown = (s: CellUpdating): CellUpdating =>
  s.loud.length === s.down.length ? s : { ...s, down: s.loud };

export const bannerOn = (s: CellUpdating): boolean => s.cells.length > 0 && s.cells.every((c) => s.down.includes(c));

export const chipAccounts = <A extends { cell: string }>(s: CellUpdating, accounts: readonly A[]): { cell: string; accounts: A[] }[] =>
  s.down.map((cell) => ({ cell, accounts: accounts.filter((a) => a.cell === cell) }));

export interface Readiness { ready: boolean; ledger: boolean | null }

export async function cellReadiness(cell: string, timeoutMs = 4_000): Promise<Readiness> {
  try {
    const r = await fetch(`/livez?cell=${encodeURIComponent(cell)}`, {
      cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(timeoutMs),
    });
    if (!r.ok) return { ready: false, ledger: null };
    const j = await r.json() as { cell?: unknown; ready?: unknown; ledger?: unknown };
    const legacy = !("cell" in j) && !("ready" in j);
    return { ready: legacy || (j.ready === true && j.cell === cell), ledger: j.ledger === undefined ? null : j.ledger === "on" };
  } catch {
    return { ready: false, ledger: null };
  }
}
