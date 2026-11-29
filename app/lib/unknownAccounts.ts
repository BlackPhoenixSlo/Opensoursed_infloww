import { useSyncExternalStore } from "react";

import type { AccountMeta } from "@/lib/relayTypes";

export interface Seen { revision: number }

export interface UnknownState extends Seen {
  principal: string | null;
  roster: string | null;
  ids: ReadonlySet<string>;
  directIds: ReadonlySet<string>;
}

export type Action =
  | { type: "roster"; principal: string; roster: string }
  | { type: "unknown" | "direct"; id: string; seen: Seen };

const NONE: ReadonlySet<string> = new Set();

export const initialUnknown: UnknownState = { principal: null, roster: null, revision: 0, ids: NONE, directIds: NONE };

// A 404 asked under an older principal or roster says nothing about the current one: the Creator may have reconnected since.
export function unknownReducer(s: UnknownState, a: Action): UnknownState {
  switch (a.type) {
    case "roster":
      if (s.principal === a.principal && s.roster === a.roster) return s;
      return { principal: a.principal, roster: a.roster, revision: s.revision + 1, ids: NONE, directIds: NONE };
    case "unknown":
    case "direct": {
      const key = a.type === "unknown" ? "ids" : "directIds";
      if (a.seen.revision !== s.revision || s[key].has(a.id)) return s;
      return { ...s, [key]: new Set([...s[key], a.id]) };
    }
  }
}

let state = initialUnknown;
const listeners = new Set<() => void>();

function dispatch(a: Action): void {
  const next = unknownReducer(state, a);
  if (next === state) return;
  state = next;
  for (const l of listeners) l();
}

export type RosterRow = Pick<AccountMeta, "id" | "has_session" | "session_dead_at" | "is_active" | "role">;

export function rosterKey(rows: readonly RosterRow[] | undefined): string {
  return (rows ?? []).map((r) =>
    `${r.id}:${r.has_session ? 1 : 0}:${r.session_dead_at ?? ""}:${r.is_active ? 1 : 0}:${r.role ?? ""}`
  ).sort().join("|");
}

export function noteRoster(principal: string, roster: string): void {
  dispatch({ type: "roster", principal, roster });
}

export function seenNow(): Seen {
  return { revision: state.revision };
}

export function markUnknown(id: string, seen: Seen): void {
  dispatch({ type: "unknown", id, seen });
}

export function markDirect(id: string, seen: Seen): void {
  dispatch({ type: "direct", id, seen });
}

export function directIds(): ReadonlySet<string> {
  return state.directIds;
}

export function unknownIds(): ReadonlySet<string> {
  return state.ids;
}

export function resetUnknownAccounts(): void {
  state = { ...initialUnknown, revision: state.revision + 1 };
  for (const l of listeners) l();
}

function subscribe(cb: () => void): () => void {
  listeners.add(cb);
  return () => { listeners.delete(cb); };
}

export function useUnknownAccounts(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, unknownIds, () => NONE);
}
