import type { QueryKey } from "@tanstack/react-query";

import type { CellMap } from "@/lib/cellInbox";
import { RETRY_MAX_MS, RETRY_MIN_MS, type Link, type Scope } from "@/lib/eventBusReducer";

export type Proto = "ok" | "h1" | "unknown";

// "" is a cached/bfcache entry, not a protocol: unknown opens every stream (badges too) rather than banner a working h2 page or miss a Cell's alerts.
export function protoOf(nextHop: string | null | undefined): Proto {
  if (!nextHop) return "unknown";
  return /^h[23]/.test(nextHop) ? "ok" : "h1";
}

export interface Planned { cell: string; scope: Scope; accounts: readonly string[] }

export function planStreams(m: CellMap, scope: Scope, proto: Proto): Planned[] {
  if (proto === "h1") return [];
  const out: Planned[] = m.control ? [{ cell: m.control, scope: "all", accounts: m.accounts.filter((a) => a.cell === m.control).map((a) => a.account_id) }] : [];
  const one = scope.startsWith("model:") ? scope.slice("model:".length) : null;
  for (const cell of [...m.cells].sort()) {
    if (cell === m.control) continue;
    const accounts = m.accounts.filter((a) => a.cell === cell).map((a) => a.account_id);
    if (one === null) out.push({ cell, scope: "all", accounts });
    else if (accounts.includes(one)) out.push({ cell, scope, accounts: [one] });
    else if (accounts.length) out.push({ cell, scope: "badges", accounts });
  }
  return out;
}

export interface CellBusState { proto: Proto | null; planned: readonly Planned[]; link: Readonly<Record<string, Link>> }
export const INITIAL_CELL_BUS: CellBusState = { proto: null, planned: [], link: {} };

export type CellBusAction =
  | { type: "Plan"; map: CellMap; scope: Scope; proto: Proto }
  | { type: "Live"; cell: string; link: Link };

export function cellBusReducer(s: CellBusState, a: CellBusAction): CellBusState {
  if (a.type === "Live") {
    if (!s.planned.some((p) => p.cell === a.cell) || s.link[a.cell] === a.link) return s;
    return { ...s, link: { ...s.link, [a.cell]: a.link } };
  }
  const planned = planStreams(a.map, a.scope, a.proto);
  const link: Record<string, Link> = {};
  for (const p of planned) if (p.cell in s.link) link[p.cell] = s.link[p.cell];
  return { proto: a.proto, planned, link };
}

export interface StreamDiff { open: Planned[]; close: string[]; rescope: Planned[] }

export function streamDiff(prev: readonly Planned[], next: readonly Planned[]): StreamDiff {
  const was = new Map(prev.map((p) => [p.cell, p]));
  const now = new Set(next.map((p) => p.cell));
  return {
    open: next.filter((p) => !was.has(p.cell)),
    close: prev.filter((p) => !now.has(p.cell)).map((p) => p.cell),
    rescope: next.filter((p) => was.has(p.cell) && was.get(p.cell)!.scope !== p.scope),
  };
}

export function blocked(s: CellBusState): boolean {
  return s.proto === "h1";
}

export function allLive(s: CellBusState): boolean {
  const streamedCells = s.planned.filter((p) => p.scope !== "badges");
  return streamedCells.length > 0 && streamedCells.every((p) => s.link[p.cell] === "up");
}

function streamed(p: Planned | undefined): readonly string[] {
  return !p || p.scope === "badges" ? [] : p.accounts;
}

export function streamedPlan(s: CellBusState, accountId: string): Planned | undefined {
  return s.planned.find((x) => streamed(x).includes(accountId));
}

export function accountLive(s: CellBusState, accountId: string): boolean {
  const p = streamedPlan(s, accountId);
  return !!p && s.link[p.cell] === "up";
}

export function downAccounts(s: CellBusState): ReadonlySet<string> {
  const out = new Set<string>();
  for (const p of s.planned) if (s.link[p.cell] === "down") for (const id of streamed(p)) out.add(id);
  return out;
}

export interface LiveChange { cell: string; live: boolean; accounts: readonly string[] }

export function liveChanges(prev: CellBusState, next: CellBusState): LiveChange[] {
  const out: LiveChange[] = [];
  for (const p of prev.planned) {
    const kept = next.planned.find((n) => n.cell === p.cell);
    const removed = streamed(p).filter((id) => !streamed(kept).includes(id));
    const gone = !kept && p.scope !== "badges";
    if (prev.link[p.cell] === "up" && (removed.length || gone)) out.push({ cell: p.cell, live: false, accounts: removed });
  }
  for (const p of next.planned) {
    if (next.link[p.cell] === undefined || p.scope === "badges") continue;
    const now = next.link[p.cell] === "up";
    const was = prev.link[p.cell] === undefined ? undefined : prev.link[p.cell] === "up";
    const prior = prev.planned.find((x) => x.cell === p.cell);
    if (now !== was) out.push({ cell: p.cell, live: now, accounts: p.accounts });
    else if (now) {
      const added = p.accounts.filter((id) => !streamed(prior).includes(id));
      if (added.length) out.push({ cell: p.cell, live: true, accounts: added });
    }
  }
  return out;
}

export type ResyncAction = "skip" | "invalidate" | "splice" | "retryTail";

const ACCOUNT_ROOTS = new Set<unknown>([
  "chat-messages", "messages", "mass-messages", "vault", "scheduled-sends", "automation-rules",
  "full-ai-today", "of-notif-count", "notif-list", "automation-restrict",
]);

function keyAccounts(key: QueryKey): string[] | null {
  if (key[0] === "chats") return typeof key[2] === "string" ? key[2].split(",") : [];
  let candidate = key[1];
  if (key[0] === "accounts" || key[0] === "roster-counts") return [];
  if (key[0] === "chats-local-seed") candidate = key[2];
  if (key[0] === "chatter") candidate = key[1] === "folder-access" ? key[2] : undefined;
  if (key[0] === "stats") {
    if (key[1] === "per-fan-data") candidate = key[2];
    else if (key[1] === "coverage" || key[1] === "fan-report" || key[1] === "referrals") candidate = key[4];
    else if (key[1] === "sales-records" && typeof key[2] === "string") {
      candidate = new URLSearchParams(key[2]).get("account_id");
    } else if (key[1] === "automation-runs") candidate = undefined;
    else return null;
  } else if (key[0] !== "chats-local-seed" && key[0] !== "chatter" && !ACCOUNT_ROOTS.has(key[0])) return null;
  const account = candidate && typeof candidate === "object" && !Array.isArray(candidate)
    ? (candidate as { accountId?: unknown }).accountId : candidate;
  return typeof account === "string" || typeof account === "number" ? [String(account)] : [];
}

function names(part: unknown, accounts: ReadonlySet<string>): boolean {
  if (part && typeof part === "object") return Object.values(part).some((p) => names(p, accounts));
  return (typeof part === "string" || typeof part === "number") && String(part).split(",").some((id) => accounts.has(id));
}

// accounts empty = control's resync: refetch what names no placed Creator (agency reads), leave every Cell's alone.
export function resyncAction(
  key: QueryKey, accounts: ReadonlySet<string>, placed: ReadonlySet<string> | null, retryTail = false, namedOnly = false,
): ResyncAction {
  const ids = keyAccounts(key);
  if (ids === null) return namedOnly && !names(key, accounts) ? "skip" : "invalidate";
  const named = placed ? ids.filter((id) => placed.has(id)) : ids;
  if (!accounts.size) return named.length ? "skip" : "invalidate";
  const hit = named.filter((id) => accounts.has(id));
  if (!hit.length) return "skip";
  if (key[0] === "chats" && retryTail) return "retryTail";
  return key[0] === "chats" && hit.length < named.length ? "splice" : "invalidate";
}

export type MapLoad =
  | { phase: "ready" | "waiting"; delay: number } | { phase: "loading"; delay: number; load: number; woke?: true } | { phase: "denied" };
export const INITIAL_MAP_LOAD: MapLoad = { phase: "ready", delay: RETRY_MIN_MS };

type MapLoadAction = "reset" | "retry" | "woke" | { type: "start" | "failed" | "denied"; load: number };

export function mapLoadReducer(state: MapLoad, action: MapLoadAction): MapLoad {
  if (action === "reset") return INITIAL_MAP_LOAD;
  if (typeof action === "object") {
    if (action.type === "start") return state.phase === "ready" ? { phase: "loading", delay: state.delay, load: action.load } : state;
    if (state.phase !== "loading" || state.load !== action.load) return state;
    if (action.type === "denied") return { phase: "denied" };
    return state.woke ? { phase: "ready", delay: Math.min(state.delay * 2, RETRY_MAX_MS) } : { phase: "waiting", delay: state.delay };
  }
  if (state.phase === "loading" && action === "woke") return { ...state, woke: true };
  if (state.phase === "waiting") return { phase: "ready", delay: Math.min(state.delay * 2, RETRY_MAX_MS) };
  return state;
}
