import type { Scope } from "@/contexts/ScopeContext";
import type { FanId } from "@/lib/fanId";
import { groupOf, type SplitInboxConfig, type SplitInboxEdits } from "@/lib/splitInbox";

export const GROUP_COUNTS = [1, 2, 3, 4, 5, 6, 7, 8, 9] as const;

export type Stored = ReadonlyMap<string, SplitInboxConfig>;

export interface SplitInboxForm {
  groupCount: number | null;
  unbound: readonly string[];
  fanMoves: Record<string, number | null>;
}

export type Action =
  | { type: "count"; n: number }
  | { type: "moveFan"; fanId: string; group: number | null }
  | { type: "resetFans"; stored: readonly string[] }
  | { type: "unbindChatter"; chatterId: string };

export const initialForm: SplitInboxForm = { groupCount: null, unbound: [], fanMoves: {} };

export function splitInboxFormReducer(state: SplitInboxForm, action: Action): SplitInboxForm {
  switch (action.type) {
    case "count":
      return { ...state, groupCount: action.n };
    case "moveFan":
      return { ...state, fanMoves: { ...state.fanMoves, [action.fanId]: action.group } };
    case "resetFans":
      return { ...state, fanMoves: Object.fromEntries(action.stored.map((id) => [id, null])) };
    case "unbindChatter":
      return state.unbound.includes(action.chatterId) ? state : { ...state, unbound: [...state.unbound, action.chatterId] };
  }
}

const countOf = (state: SplitInboxForm, cfg: SplitInboxConfig | undefined) => state.groupCount ?? cfg?.group_count ?? 1;

export function shownGroupCount(state: SplitInboxForm, stored: Stored): number | null {
  if (state.groupCount != null) return state.groupCount;
  const counts = new Set([...stored.values()].map((c) => c.group_count));
  return counts.size > 1 ? null : ([...counts][0] ?? 1);
}

export function widestGroupCount(state: SplitInboxForm, stored: Stored): number {
  return state.groupCount ?? Math.max(1, ...[...stored.values()].map((c) => c.group_count));
}

function homeGroupOf(state: SplitInboxForm, cfg: SplitInboxConfig, fanId: FanId): number {
  return groupOf(fanId, { group_count: countOf(state, cfg), assignments: {} });
}

function finalPin(state: SplitInboxForm, cfg: SplitInboxConfig, id: string): number | null {
  const n = countOf(state, cfg);
  const stored = Object.hasOwn(cfg.assignments, id) && cfg.assignments[id] <= n ? cfg.assignments[id] : null;
  if (!Object.hasOwn(state.fanMoves, id)) return stored;
  const g = state.fanMoves[id];
  if (g != null && g > n) return stored;
  return g == null || g === homeGroupOf(state, cfg, id) ? null : g;
}

export function fanGroupOf(state: SplitInboxForm, cfg: SplitInboxConfig, fanId: FanId): number {
  return finalPin(state, cfg, String(fanId)) ?? homeGroupOf(state, cfg, fanId);
}

export function isMoved(state: SplitInboxForm, cfg: SplitInboxConfig, fanId: FanId): boolean {
  return fanGroupOf(state, cfg, fanId) !== homeGroupOf(state, cfg, fanId);
}

export function movedFans(state: SplitInboxForm, cfg: SplitInboxConfig): string[] {
  const ids = new Set([...Object.keys(cfg.assignments), ...Object.keys(state.fanMoves)]);
  return [...ids].filter((id) => isMoved(state, cfg, id));
}

export function lockedChatters(
  state: SplitInboxForm, stored: Stored,
): { locks: { id: string; group: number | "mixed" }[]; dropped: string[] } {
  const groups = new Map<string, Set<number>>();
  const dropped = new Set<string>();
  for (const cfg of stored.values()) {
    const n = countOf(state, cfg);
    for (const [id, g] of Object.entries(cfg.chatter_groups ?? {})) {
      if (state.unbound.includes(id) || g < 1 || g > cfg.group_count) continue;
      if (g > n) dropped.add(id);
      else if (n > 1) groups.set(id, (groups.get(id) ?? new Set()).add(g));
    }
  }
  return {
    locks: [...groups].map(([id, gs]) => ({ id, group: gs.size === 1 ? [...gs][0] : "mixed" })),
    dropped: [...dropped],
  };
}

export function buildEdits(
  state: SplitInboxForm, accountIds: readonly string[], scope: Scope["kind"], model?: SplitInboxConfig,
): SplitInboxEdits | null {
  const edits: SplitInboxEdits = { account_ids: [...accountIds] };
  if (state.groupCount != null) edits.group_count = state.groupCount;
  if (state.unbound.length) edits.chatter_groups = Object.fromEntries(state.unbound.map((id) => [id, null]));
  if (scope === "model" && model) {
    const moves = Object.keys(state.fanMoves).flatMap((id) => {
      const pin = finalPin(state, model, id);
      return pin === (model.assignments[id] ?? null) ? [] : [[id, pin] as const];
    });
    if (moves.length) edits.assignments = Object.fromEntries(moves);
  }
  if (Object.keys(edits).length === 1) return null;
  return scope === "all" ? { ...edits, as_default: true } : edits;
}
