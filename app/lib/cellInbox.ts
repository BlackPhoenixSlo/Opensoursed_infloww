import { isExpiredSession, isUnknownDetail } from "@/lib/relay";
import type { OFChatItem } from "@/lib/relayTypes";
import { compareFanIds } from "@/lib/fanId";
import type { WaitCause } from "@/lib/perfSpans";

export const CELL_PAINT_MS = 3_500;
export const CELL_DEADLINE_MS = 2_250;
export const ROSTER_WAIT_MS = 1_000;
export const FOLLOW_UP_MS = [3_000, 7_000, 20_000, 60_000, 90_000] as const;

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

export const cellGrant = (token: string): string => token.slice(0, token.lastIndexOf(":"));

function splitAccountKey(accountKey: string): { accounts: string; token: string } {
  const at = accountKey.lastIndexOf(",");
  const token = accountKey.slice(at + 1);
  return token.startsWith("@") ? { accounts: accountKey.slice(0, Math.max(at, 0)), token } : { accounts: accountKey, token: "" };
}

export function tokenOf(accountKey: string): string {
  return splitAccountKey(accountKey).token;
}

export function actorOfToken(accountKey: string): string {
  const token = tokenOf(accountKey);
  if (!token) return "";
  const last = token.lastIndexOf(":");
  const prev = last > 0 ? token.lastIndexOf(":", last - 1) : -1;
  return prev > 0 ? token.slice(0, prev) : token;
}

export function accountsWithoutToken(accountKey: string): string {
  return splitAccountKey(accountKey).accounts;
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
interface CellFetch {
  offset: number;
  accounts: readonly string[];
  asking: readonly string[];
  outcome: Outcome;
  late: boolean;
  recovering: boolean;
  failed: readonly string[];
  misses: Readonly<Record<string, { count: number; retryable: boolean; rereading?: boolean }>>;
}
export interface CellsState { scope: string; cells: Readonly<Record<string, Readonly<Record<number, CellFetch>>>> }
export const INITIAL_CELLS: CellsState = { scope: "", cells: {} };

type CellPage = { scope: string; cell: string; offset: number };
export type CellAnswer = {
  asked: readonly string[];
  failed: readonly string[];
  refreshing?: readonly string[];
  retryable: readonly string[];
};

export type Action = (CellPage & (
  | { type: "ask"; accounts: readonly string[]; retry?: boolean }
  | ({ type: "answered" } & CellAnswer)
  | ({ type: "followedUp" } & CellAnswer)
  | { type: "late" | "timedOut" | "failed" }
  | { type: "followUpFailed"; asked: readonly string[] }))
  | { type: "up"; scope: string; cell: string };

const union = (...lists: (readonly string[])[]) => [...new Set(lists.flat())];
const spent = (misses: number) => misses > FOLLOW_UP_MS.length;
const unavailable = (page: CellFetch) => page.outcome === "slow" || page.outcome === "down";
export const missedIds = (a: CellAnswer): string[] => union(a.failed, a.retryable, a.refreshing ?? []);

function withPage(s: CellsState, cell: string, page: CellFetch): CellsState {
  return { ...s, cells: { ...s.cells, [cell]: { ...s.cells[cell], [page.offset]: page } } };
}

export function cellsReducer(s: CellsState, a: Action): CellsState {
  if (a.type === "ask") {
    const base = a.scope === s.scope ? s : { scope: a.scope, cells: {} };
    const was = base.cells[a.cell]?.[a.offset];
    const retry = new Set(a.retry ? a.accounts : []);
    const recovering = was?.recovering === true;
    return withPage(base, a.cell, {
      offset: a.offset, accounts: union(was?.accounts ?? [], a.accounts), asking: a.accounts,
      outcome: recovering ? "none" : was?.outcome ?? "none", late: recovering || (!!was?.late && was.asking.length > 0), recovering: false,
      failed: (was?.failed ?? []).filter((id) => !retry.has(id)),
      misses: Object.fromEntries(Object.entries(was?.misses ?? {}).map(([id, miss]) => [id, retry.has(id) ? { ...miss, count: 0 } : miss])),
    });
  }
  if (a.scope !== s.scope) return s;
  if (a.type === "up") {
    const down = Object.values(s.cells[a.cell] ?? {}).filter((page) => unavailable(page) && !page.recovering);
    return down.reduce((n, page) => withPage(n, a.cell, { ...page, recovering: true }), s);
  }
  const was = s.cells[a.cell]?.[a.offset];
  if (!was) return s;
  if (a.type === "late") return was.asking.length && !was.late ? withPage(s, a.cell, { ...was, late: true }) : s;
  if (a.type === "answered" || a.type === "followedUp") {
    if (a.type === "followedUp" && was.outcome !== "ok") return s;
    const asked = new Set(a.asked.filter((id) => was.accounts.includes(id)));
    const misses = { ...was.misses };
    for (const id of asked) delete misses[id];
    const rereading = new Set(a.refreshing ?? []);
    const retryable = new Set(union(a.retryable, [...rereading]));
    for (const id of missedIds(a)) {
      if (asked.has(id)) misses[id] = {
        count: Math.min((was.misses[id]?.count ?? 0) + 1, FOLLOW_UP_MS.length + 1),
        retryable: retryable.has(id),
        ...(rereading.has(id) && { rereading: true }),
      };
    }
    const previousFailures = unavailable(was) ? was.accounts : was.failed;
    return withPage(s, a.cell, {
      ...was,
      asking: a.type === "answered" ? [] : was.asking,
      late: a.type === "followedUp" && was.late,
      outcome: "ok", misses,
      failed: union(previousFailures.filter((id) => !asked.has(id)), a.failed.filter((id) => asked.has(id))),
    });
  }
  if (a.type === "followUpFailed") {
    const asking = was.asking.filter((id) => !a.asked.includes(id));
    const misses = { ...was.misses };
    for (const id of a.asked) {
      const miss = misses[id];
      if (miss?.retryable && !spent(miss.count)) misses[id] = { ...miss, count: miss.count + 1 };
    }
    return withPage(s, a.cell, { ...was, asking, late: was.late && asking.length > 0, misses });
  }
  return withPage(s, a.cell, { ...was, asking: [], late: false, outcome: a.type === "timedOut" ? "slow" : "down" });
}

export interface FollowUp { cell: string; offset: number; accounts: readonly string[]; tries: number; delayMs: number }

export function followUps(s: CellsState): FollowUp[] {
  return Object.entries(s.cells).flatMap(([cell, pages]) => Object.values(pages).flatMap((page) => {
    if (page.outcome !== "ok" || page.asking.length) return [];
    return FOLLOW_UP_MS.flatMap((delayMs, tries) => {
      const accounts = Object.keys(page.misses).filter((id) => page.misses[id].retryable && page.misses[id].count === tries + 1);
      return accounts.length ? [{ cell, offset: page.offset, accounts, tries, delayMs }] : [];
    });
  }));
}

export function loadingAccounts(s: CellsState, offset?: number): ReadonlySet<string> {
  const out = new Set<string>();
  for (const pages of Object.values(s.cells)) {
    const selected = offset === undefined ? Object.values(pages) : [pages[offset]];
    for (const page of selected) {
      if (!page || unavailable(page)) continue;
      const pending = union(Object.keys(page.misses), page.late ? page.asking : []);
      for (const id of pending) {
        if (!page.failed.includes(id) && !spent(page.misses[id]?.count ?? 0)) out.add(id);
      }
    }
  }
  return out;
}

export function rereadingAccounts(s: CellsState): ReadonlySet<string> {
  const out = new Set<string>();
  for (const page of Object.values(s.cells).flatMap(Object.values)) {
    if (unavailable(page)) continue;
    for (const id of Object.keys(page.misses)) {
      const miss = page.misses[id];
      if (miss.rereading && !page.failed.includes(id) && !spent(miss.count)) out.add(id);
    }
  }
  return out;
}

export function answeredAccounts(s: CellsState, offset: number): ReadonlySet<string> {
  const out = new Set<string>();
  for (const pages of Object.values(s.cells)) {
    const page = pages[offset];
    if (page?.outcome !== "ok") continue;
    for (const id of page.accounts) if (!page.failed.includes(id) && !page.misses[id]) out.add(id);
  }
  return out;
}

export function greyAccounts(s: CellsState): ReadonlySet<string> {
  const out = new Set<string>();
  for (const page of Object.values(s.cells).flatMap(Object.values)) {
    const ids = unavailable(page) ? page.accounts
      : union(page.failed, Object.keys(page.misses).filter((id) => spent(page.misses[id].count)));
    for (const id of ids) out.add(id);
  }
  return out;
}

export function inboxCauses(s: CellsState): Map<string, WaitCause> {
  const out = new Map<string, WaitCause>();
  const note = (id: string, cause: WaitCause) => { if (!out.has(id)) out.set(id, cause); };
  for (const page of Object.values(s.cells).flatMap(Object.values)) {
    if (unavailable(page)) for (const id of page.accounts) note(id, page.outcome === "slow" ? "deadline" : "answer_failed");
    for (const id of page.failed) note(id, "answer_failed");
    for (const id of Object.keys(page.misses)) note(id, page.misses[id].retryable ? "deadline" : "answer_failed");
    if (page.late) for (const id of page.asking) note(id, "deadline");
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
  chats: BundleChats[]; retryable: string[]; expired: string[]; failed: string[]; partial: string[]; refreshing: string[]; gone: string[]; unsupported: string[];
}

export function bundleChats(body: unknown): BundleRead {
  const b = (body ?? {}) as { answers?: unknown; partial?: unknown };
  const chats: BundleChats[] = [];
  const failed: string[] = [];
  const retryable: string[] = [];
  const expired: string[] = [];
  const refreshing: string[] = [];
  const gone: string[] = [];
  const unsupported: string[] = [];
  for (const a of Array.isArray(b.answers) ? b.answers : []) {
    const ans = a as { accountId?: unknown; read?: unknown; body?: unknown; status?: unknown; detail?: unknown; refreshing?: unknown };
    if (typeof ans.accountId !== "string" || (ans.read !== "chats" && ans.read !== "*")) continue;
    if (ans.status != null || ans.read === "*") failed.push(ans.accountId);
    else {
      chats.push({ accountId: ans.accountId, body: ans.body });
      if (ans.refreshing === true) refreshing.push(ans.accountId);
    }
    const status = (ans.detail as { upstream_status?: unknown } | null)?.upstream_status;
    if ((ans.status === 504 && status === "bundle_deadline") || ans.status === 429 || status === 429) {
      retryable.push(ans.accountId);
    }
    if (isExpiredSession(ans.status, status)) expired.push(ans.accountId);
    if (ans.status === 404 && isUnknownDetail(ans.detail)) gone.push(ans.accountId);
    else if (ans.status === 404 && ans.read === "*") unsupported.push(ans.accountId);
  }
  // The Cell's `partial` names a Creator for any failed read; only a missing chats page leaves its rows out of date.
  const loaded = new Set(chats.map((c) => c.accountId));
  return { chats, failed, retryable, expired, partial: partialIds(b.partial).filter((id) => !loaded.has(id)), refreshing, gone, unsupported };
}

export interface HeadPage {
  cellCursors?: Record<string, number>;
  rows: OFChatItem[]; hasMore: boolean; moreAccounts: string[]; scanned: number; partial?: boolean; missing?: string[];
}

export function nextCellCursors(page: HeadPage, cursor: number, limit: number, cursors?: Record<string, number>): Record<string, number> {
  const missing = new Set(page.missing);
  return Object.fromEntries(page.moreAccounts.map((id) => [id, (cursors?.[id] ?? cursor) + (missing.has(id) ? 0 : limit)]));
}

export function spliceHead<P extends HeadPage>(
  page0: P, head: HeadPage, ids: ReadonlySet<string>, sort = compareCellChats,
): P {
  const others = (list: readonly string[] | undefined) => (list ?? []).filter((id) => !ids.has(id));
  const failed = new Set(head.missing);
  const keepCursor = (id: string) => failed.has(id) && (head.cellCursors === undefined || head.cellCursors[id] !== undefined);
  const moreAccounts = [...new Set([...others(page0.moreAccounts), ...head.moreAccounts,
    ...page0.moreAccounts.filter(keepCursor)])];
  const missing = [...others(page0.missing), ...(head.missing ?? [])];
  const { partial: _p, missing: _m, ...rest } = page0;
  const cursors = page0.cellCursors || head.cellCursors ? {
    ...Object.fromEntries(Object.entries(page0.cellCursors ?? {}).filter(([id]) => !ids.has(id) || keepCursor(id))),
    ...Object.fromEntries(Object.entries(head.cellCursors ?? {}).filter(([id]) => !failed.has(id) || page0.cellCursors?.[id] === undefined)),
  } : undefined;
  return {
    ...rest,
    ...(cursors ? { cellCursors: cursors } : {}),
    rows: mergeCellRows([head.rows, page0.rows.filter((r) => {
      const id = r.__accountId ?? "";
      return !ids.has(id) || failed.has(id);
    })], sort),
    hasMore: moreAccounts.length > 0, moreAccounts,
    ...(missing.length ? { partial: true, missing } : {}),
  } as P;
}
