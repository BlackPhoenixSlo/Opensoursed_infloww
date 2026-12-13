import { FOLLOW_UP_MS, missedIds, type Action, type CellsState } from "@/lib/cellInbox";

export const STREAM_HOLD_MS = FOLLOW_UP_MS.reduce((sum, ms) => sum + ms, 0);

export interface HoldState {
  readonly last: Readonly<Record<string, boolean>>;
  readonly downSince: Readonly<Record<string, number>>;
}
export const INITIAL_HOLD: HoldState = { last: {}, downSince: {} };

export type HoldAction =
  | { type: "read"; ok: readonly string[]; failed: readonly string[] }
  | { type: "stream"; down: ReadonlySet<string>; now: number };

export function holdReducer(s: HoldState, a: HoldAction): HoldState {
  if (a.type === "read") {
    const changed = [...a.ok.map((id) => [id, true] as const), ...a.failed.map((id) => [id, false] as const)]
      .filter(([id, ok]) => s.last[id] !== ok);
    return changed.length ? { ...s, last: { ...s.last, ...Object.fromEntries(changed) } } : s;
  }
  const kept = Object.entries(s.downSince).filter(([id]) => a.down.has(id));
  const added = [...a.down].filter((id) => s.downSince[id] === undefined);
  if (!added.length && kept.length === Object.keys(s.downSince).length) return s;
  return { ...s, downSince: Object.fromEntries([...kept, ...added.map((id) => [id, a.now] as const)]) };
}

export function heldAccounts(s: HoldState, now: number): Set<string> {
  return new Set(Object.entries(s.downSince).filter(([id, since]) => s.last[id] === true && now - since < STREAM_HOLD_MS).map(([id]) => id));
}

export function holdExpiry(s: HoldState, now: number): number | null {
  const ends = Object.entries(s.downSince).filter(([id, since]) => s.last[id] === true && now - since < STREAM_HOLD_MS)
    .map(([, since]) => since + STREAM_HOLD_MS);
  return ends.length ? Math.min(...ends) : null;
}

export function inboxReads(prev: CellsState, a: Action): HoldAction | null {
  if (a.type === "answered" || a.type === "followedUp") {
    const miss = new Set(missedIds(a));
    return { type: "read", ok: a.asked.filter((id) => !miss.has(id)), failed: a.failed.filter((id) => a.asked.includes(id)) };
  }
  if (a.type === "failed" || a.type === "timedOut") {
    return { type: "read", ok: [], failed: prev.cells[a.cell]?.[a.offset]?.asking ?? [] };
  }
  return null;
}
