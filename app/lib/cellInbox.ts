import { isUnknownDetail } from "@/lib/relay";
import type { OFChatItem } from "@/lib/relayTypes";
import { compareFanIds } from "@/lib/fanId";

export const CELL_PAINT_MS = 3_500;
export const CELL_DEADLINE_MS = 2_250;
export const ROSTER_WAIT_MS = 1_000;
export const FOLLOW_UP_MS = [3_000, 7_000, 20_000] as const;

export interface PlacedAccount { platform: string; account_id: string; cell: string }
export interface CellMap {
  actor: string;
  grant_gen: number;
  placement_gen: number | null;
  accounts: PlacedAccount[];
  cells: string[];
  control?: string | null;
}

export function cellToken(m: CellMap): string {
  return `@${m.actor}:${m.grant_gen}:${m.placement_gen ?? ""}`;
}

export function tokenOf(accountKey: string): string {
  return accountKey.split(",").find((p) => p.startsWith("@")) ?? "";
}

export function groupByCell(accounts: readonly string[], m: CellMap): [string, string[]][] {
  const cellOf = new Map(m.accounts.map((a) => [a.account_id, a.cell]));
  const out = new Map<string, string[]>();
  for (const id of accounts) {
    const cell = cellOf.get(id);
    if (cell) out.set(cell, [...(out.get(cell) ?? []), id]);
  }
  return [...out].sort(([a], [b]) => a.localeCompare(b));
}

export type Outcome = "none" | "ok" | "slow" | "down";
export interface CellFetch {
  accounts: readonly string[]; asking: boolean; outcome: Outcome; partial: readonly string[];
  misses: Readonly<Record<string, number>>; late: boolean; failed: readonly string[];
}
export interface CellsState { scope: string; cells: Readonly<Record<string, CellFetch>> }
export const INITIAL_CELLS: CellsState = { scope: "", cells: {} };

export type Action =
  | { type: "ask"; scope: string; cell: string; accounts: readonly string[]; retry?: boolean }
  | { type: "answered"; scope: string; cell: string; partial: readonly string[]; refreshing?: readonly string[];
    failed?: readonly string[] }
  | { type: "late"; scope: string; cell: string }
  | { type: "timedOut"; scope: string; cell: string }
  | { type: "failed"; scope: string; cell: string }
  | { type: "followedUp"; scope: string; cell: string; asked: readonly string[]; partial: readonly string[];
    refreshing?: readonly string[]; failed?: readonly string[] }
  | { type: "followUpFailed"; scope: string; cell: string };

const union = (...lists: (readonly string[])[]) => [...new Set(lists.flat())];
const spent = (c: CellFetch, id: string) => (c.misses[id] ?? 0) > FOLLOW_UP_MS.length;
const missedAgain = (was: CellFetch, ids: readonly string[]) => Object.fromEntries(ids.map((id) => [id, (was.misses[id] ?? 0) + 1]));

function patch(s: CellsState, cell: string, p: Partial<CellFetch>): CellsState {
  const was = s.cells[cell];
  if (!was) return s;
  return { ...s, cells: { ...s.cells, [cell]: { ...was, ...p } } };
}

function followedUp(s: CellsState, a: Extract<Action, { type: "followedUp" }>): CellsState {
  const was = s.cells[a.cell];
  if (!was || was.outcome !== "ok") return s;
  const mine = new Set(was.accounts);
  const asked = new Set(a.asked.filter((id) => mine.has(id)));
  const others = (list: readonly string[]) => list.filter((id) => !asked.has(id));
  const now = (list: readonly string[] = []) => list.filter((id) => asked.has(id));
  return patch(s, a.cell, {
    partial: union(others(was.partial), now(a.partial)),
    misses: { ...Object.fromEntries(Object.entries(was.misses).filter(([id]) => !asked.has(id))),
      ...missedAgain(was, union(now(a.partial), now(a.refreshing))) },
    failed: union(others(was.failed), now(a.failed)),
  });
}

export function cellsReducer(s: CellsState, a: Action): CellsState {
  if (a.type === "ask") {
    const base = a.scope === s.scope ? s.cells : {};
    const was = base[a.cell];
    return { scope: a.scope, cells: { ...base, [a.cell]: {
      accounts: a.accounts, asking: true, outcome: was?.outcome ?? "none", partial: was?.partial ?? [],
      misses: a.retry ? {} : was?.misses ?? {}, late: false, failed: a.retry ? [] : was?.failed ?? [],
    } } };
  }
  if (a.scope !== s.scope) return s;
  const was = s.cells[a.cell];
  if (a.type === "answered") {
    return was ? patch(s, a.cell, {
      asking: false, late: false, outcome: "ok", partial: a.partial,
      misses: missedAgain(was, union(a.partial, a.refreshing ?? [])), failed: a.failed ?? [],
    }) : s;
  }
  if (a.type === "late") return was?.asking && !was.late ? patch(s, a.cell, { late: true }) : s;
  if (a.type === "followedUp") return followedUp(s, a);
  if (a.type === "followUpFailed") {
    return was?.outcome === "ok"
      ? patch(s, a.cell, { misses: { ...was.misses, ...missedAgain(was, Object.keys(was.misses).filter((id) => !spent(was, id))) } })
      : s;
  }
  return patch(s, a.cell, { asking: false, late: false, outcome: a.type === "timedOut" ? "slow" : "down" });
}

export interface FollowUp { cell: string; accounts: readonly string[]; tries: number; delayMs: number }

export function followUps(s: CellsState): FollowUp[] {
  return Object.entries(s.cells).flatMap(([cell, c]) => {
    const live = c.outcome === "ok" && !c.asking ? Object.keys(c.misses).filter((id) => !spent(c, id)) : [];
    if (!live.length) return [];
    const tries = Math.min(...live.map((id) => c.misses[id])) - 1;
    return [{ cell, accounts: live, tries, delayMs: FOLLOW_UP_MS[tries] }];
  });
}

function loadingIn(c: CellFetch): readonly string[] {
  if (c.outcome === "slow" || c.outcome === "down") return [];
  const pending = Object.keys(c.misses);
  const ids = c.late ? c.accounts : c.outcome !== "ok" ? [] : c.asking ? union(c.partial, pending) : pending;
  const failed = new Set(c.failed);
  return ids.filter((id) => !failed.has(id) && !spent(c, id));
}

export function loadingAccounts(s: CellsState): ReadonlySet<string> {
  return new Set(Object.values(s.cells).flatMap(loadingIn));
}

export function greyAccounts(s: CellsState): ReadonlySet<string> {
  const out = new Set<string>();
  for (const c of Object.values(s.cells)) {
    const loading = new Set(loadingIn(c));
    const ids = c.outcome === "slow" || c.outcome === "down" ? c.accounts
      : union(c.failed, Object.keys(c.misses).filter((id) => spent(c, id)));
    for (const id of ids) if (!loading.has(id)) out.add(id);
  }
  return out;
}

export function partialIds(partial: unknown): string[] {
  return Array.isArray(partial) ? partial.filter((p): p is string => typeof p === "string").map((p) => p.split(":").pop()!) : [];
}

export function compareCellChats(a: OFChatItem, b: OFChatItem): number {
  const ta = a.lastMessage?.createdAt ?? "";
  const tb = b.lastMessage?.createdAt ?? "";
  if (!ta !== !tb) return ta ? 1 : -1;
  if (ta !== tb) return tb.localeCompare(ta);
  return compareFanIds(a.__accountId, b.__accountId) || compareFanIds(a.withUser?.id, b.withUser?.id);
}

export function cellSort(order: "old" | "recent") {
  return order === "old" ? (a: OFChatItem, b: OFChatItem) => compareCellChats(b, a) : compareCellChats;
}

export function mergeCellRows(lists: readonly (readonly OFChatItem[])[], sort = compareCellChats): OFChatItem[] {
  const seen = new Map<string, OFChatItem>();
  for (const list of lists) for (const c of list) {
    const k = `${c.__accountId ?? ""}:${c.withUser?.id}`;
    if (!seen.has(k)) seen.set(k, c);
  }
  return [...seen.values()].sort(sort);
}

export interface BundleChats { accountId: string; body: unknown }

export interface BundleRead {
  chats: BundleChats[]; failed: string[]; late: string[]; partial: string[]; refreshing: string[]; gone: string[];
  unsupported: string[];
}

export function bundleChats(body: unknown): BundleRead {
  const b = (body ?? {}) as { answers?: unknown; partial?: unknown };
  const chats: BundleChats[] = [];
  const failed: string[] = [];
  const late: string[] = [];
  const refreshing: string[] = [];
  const gone: string[] = [];
  const unsupported: string[] = [];
  for (const a of Array.isArray(b.answers) ? b.answers : []) {
    const ans = a as { accountId?: unknown; read?: unknown; body?: unknown; status?: unknown; detail?: unknown; refreshing?: unknown };
    if (typeof ans.accountId !== "string" || (ans.read !== "chats" && ans.read !== "*")) continue;
    if (ans.status != null || ans.read === "*") {
      failed.push(ans.accountId);
      if (ans.status === 504 && (ans.detail as { upstream_status?: unknown } | null)?.upstream_status === "bundle_deadline") {
        late.push(ans.accountId);
      }
    } else {
      chats.push({ accountId: ans.accountId, body: ans.body });
      if (ans.refreshing === true) refreshing.push(ans.accountId);
    }
    if (ans.status === 404 && isUnknownDetail(ans.detail)) gone.push(ans.accountId);
    else if (ans.status === 404 && ans.read === "*") unsupported.push(ans.accountId);
  }
  // The Cell's `partial` names a Creator for any failed read; only a missing chats page leaves its rows out of date.
  const loaded = new Set(chats.map((c) => c.accountId));
  return { chats, failed, late, partial: partialIds(b.partial).filter((id) => !loaded.has(id)), refreshing, gone, unsupported };
}

export interface HeadPage {
  cellCursors?: Record<string, number>;
  rows: OFChatItem[]; hasMore: boolean; moreAccounts: string[]; scanned: number; partial?: boolean; missing?: string[];
}

export function nextCellCursors(page: HeadPage, cursor: number, limit: number, cursors?: Record<string, number>): Record<string, number> {
  const missing = new Set(page.missing);
  return Object.fromEntries(page.moreAccounts.map((id) => [id, (cursors?.[id] ?? cursor) + (missing.has(id) ? 0 : limit)]));
}

function splicePage<P extends HeadPage>(
  page0: P, head: HeadPage, ids: ReadonlySet<string>, sort: typeof compareCellChats, keepRows: boolean,
): P {
  const others = (list: readonly string[] | undefined) => (list ?? []).filter((id) => !ids.has(id));
  const moreAccounts = [...new Set([...others(page0.moreAccounts), ...head.moreAccounts,
    ...page0.moreAccounts.filter((id) => head.missing?.includes(id))])];
  const missing = [...others(page0.missing), ...(head.missing ?? [])];
  const failed = new Set(head.missing);
  const { partial: _p, missing: _m, ...rest } = page0;
  const cursors = page0.cellCursors || head.cellCursors ? {
    ...Object.fromEntries(Object.entries(page0.cellCursors ?? {}).filter(([id]) => !ids.has(id) || failed.has(id))),
    ...Object.fromEntries(Object.entries(head.cellCursors ?? {}).filter(([id]) => !failed.has(id) || page0.cellCursors?.[id] === undefined)),
  } : undefined;
  return {
    ...rest,
    ...(cursors ? { cellCursors: cursors } : {}),
    rows: mergeCellRows([head.rows, page0.rows.filter((r) => {
      const id = r.__accountId ?? "";
      return keepRows || !ids.has(id) || failed.has(id);
    })], sort),
    hasMore: moreAccounts.length > 0, moreAccounts,
    ...(missing.length ? { partial: true, missing } : {}),
  } as P;
}

export function spliceHead<P extends HeadPage>(
  page: P, head: HeadPage, ids: ReadonlySet<string>, sort = compareCellChats,
): P {
  return splicePage(page, head, ids, sort, false);
}

export function retryTail<P extends HeadPage>(
  page: P, retry: HeadPage, ids: ReadonlySet<string>, sort = compareCellChats,
): P {
  return splicePage(page, retry, ids, sort, true);
}
