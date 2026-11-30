import { withCellRead } from "@/lib/cellMap";
import { relay, type RelayContext } from "@/lib/relay";

const byCodePoint = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

export interface CustomsResp<C extends { tipped_at: string | null }, U extends { account_id: string }> {
  customs: C[];
  count?: number;
  untracked?: U[];
}

export function mergeCustoms<C extends { tipped_at: string | null }, U extends { account_id: string }>(
  parts: CustomsResp<C, U>[],
): CustomsResp<C, U> {
  const customs = parts.flatMap((p) => p.customs ?? []).sort((a, b) => byCodePoint(a.tipped_at ?? "9999", b.tipped_at ?? "9999"));
  const untracked = parts.flatMap((p) => p.untracked ?? []).sort((a, b) => byCodePoint(a.account_id, b.account_id));
  return { customs, count: customs.length, untracked };
}

export function mergeByAccount<R extends { account_id: string }>(parts: { rows: R[] }[]): { rows: R[] } {
  return { rows: parts.flatMap((p) => p.rows ?? []).sort((a, b) => byCodePoint(a.account_id, b.account_id)) };
}

export interface PagedRoute<R> {
  at: (r: R) => string;
  id: (r: R) => number;
  account: (r: R) => string;
  resume: (r: R) => Record<string, string>;
}

export const SALES_RECORDS: PagedRoute<{ tx_id: number; occurred_at: string; account_id: string }> = {
  at: (r) => r.occurred_at, id: (r) => r.tx_id, account: (r) => r.account_id, resume: (r) => ({ before_id: String(r.tx_id) }),
};
export const PAID_MESSAGES: PagedRoute<{ message_id: number; sent_at: string | null; account_id: string }> = {
  at: (r) => r.sent_at ?? "", id: (r) => r.message_id, account: (r) => r.account_id,
  resume: (r): Record<string, string> => (r.sent_at ? { before_id: String(r.message_id), before_sent_at: r.sent_at } : { before_id: String(r.message_id) }),
};
export const TIPS_LIST: PagedRoute<{ transaction_id: number; account_id: string }> = {
  at: () => "", id: (r) => r.transaction_id, account: (r) => r.account_id, resume: (r) => ({ before_id: String(r.transaction_id) }),
};

type CellPositions = Record<string, Record<string, string> | null>;
export interface CellCursor { token: string; positions: CellPositions }
export interface CellPart<R> { cell: string; rows: R[]; more: boolean }

export function mergeNewestFirst<R>(
  spec: PagedRoute<R>, parts: CellPart<R>[], cursor: CellPositions, limit: number,
): { rows: R[]; next: CellPositions | null } {
  const order = (a: R, b: R) => byCodePoint(spec.at(b), spec.at(a)) || spec.id(b) - spec.id(a)
    || byCodePoint(spec.account(b), spec.account(a));
  const all = parts.flatMap((p) => p.rows.map((row) => ({ cell: p.cell, row }))).sort((a, b) => order(a.row, b.row));
  const taken: typeof all = [];
  for (const item of all) {
    const prev = taken[taken.length - 1]?.row;
    const sameSale = prev !== undefined && spec.account(prev) === spec.account(item.row) && spec.id(prev) === spec.id(item.row);
    if (taken.length >= limit && !sameSale) break;
    taken.push(item);
  }
  const next = { ...cursor };
  for (const p of parts) {
    const mine = taken.filter((t) => t.cell === p.cell);
    if (!p.more && mine.length === p.rows.length) next[p.cell] = null;
    else if (mine.length) next[p.cell] = spec.resume(mine[mine.length - 1].row);
  }
  return { rows: taken.map((t) => t.row), next: parts.some((p) => next[p.cell] !== null) ? next : null };
}

export const CELL_PAGE_LIMIT = 50;

export async function pagedAcrossCells<R>(
  route: string, spec: PagedRoute<R>, qs: URLSearchParams, cursor: CellCursor | null, signal?: AbortSignal,
  ctx?: RelayContext,
): Promise<{ rows: R[]; next: CellCursor | null }> {
  const limit = Number(qs.get("limit") ?? CELL_PAGE_LIMIT);
  return withCellRead(async (cells, token) => {
    if (cursor && cursor.token !== token) throw new Error("Cell map changed between pages");
    const positions = cursor?.positions ?? {};
    const parts = await Promise.all(cells.filter((cell) => positions[cell] !== null).map(async (cell) => {
      const page = new URLSearchParams(qs);
      page.set("limit", String(limit));
      for (const [k, v] of Object.entries(positions[cell] ?? {})) page.set(k, v);
      const res = await relay.get<{ rows: R[]; next_before_id: number | null }>(`${route}?${page}`, { ...ctx, cellId: cell }, signal);
      return { cell, rows: res.rows ?? [], more: res.next_before_id != null };
    }));
    const { rows, next } = mergeNewestFirst(spec, parts, positions, limit);
    return { rows, next: next && { token, positions: next } };
  });
}

export function mergeTopTippers<R extends { rank: number; total_cents: number }>(limit: number) {
  return (parts: { rows: R[] }[]): { rows: R[] } => ({
    rows: parts.flatMap((p) => p.rows ?? []).sort((a, b) => b.total_cents - a.total_cents).slice(0, limit)
      .map((r, i) => ({ ...r, rank: i + 1 })),
  });
}

const REV_SUMS = ["total_cents", "count", "net_cents", "net_missing_count", "fee_cents", "vat_cents"] as const;
type RevSums = { [K in (typeof REV_SUMS)[number]]?: number };
export interface ReportRevRow extends RevSums {
  day: string | null; kind: string | null; total_cents: number; count: number;
  weekday?: number; hour?: number; by_kind?: (RevSums & { kind: string | null; total_cents: number; count: number })[];
}
export interface ReportRevResp { rows: ReportRevRow[]; history_missing_days?: number }

function addSums<T extends RevSums>(into: T, from: RevSums): T {
  for (const f of REV_SUMS) if (from[f] !== undefined) into[f] = (into[f] ?? 0) + from[f];
  return into;
}

const byTotalThenKind = (a: { total_cents: number; kind: string | null }, b: { total_cents: number; kind: string | null }) =>
  b.total_cents - a.total_cents || byCodePoint(a.kind ?? "", b.kind ?? "");

export function mergeReportRevenue(parts: ReportRevResp[]): ReportRevResp {
  const rows = new Map<string, ReportRevRow>();
  for (const p of parts) {
    for (const r of p.rows ?? []) {
      const key = `${r.day ?? ""}|${r.kind ?? ""}|${r.weekday ?? ""}|${r.hour ?? ""}`;
      const was = rows.get(key);
      if (!was) {
        rows.set(key, { ...r, ...(r.by_kind ? { by_kind: r.by_kind.map((k) => ({ ...k })) } : {}) });
        continue;
      }
      addSums(was, r);
      if (r.by_kind) {
        const kids = was.by_kind ?? (was.by_kind = []);
        for (const k of r.by_kind) {
          const same = kids.find((x) => x.kind === k.kind);
          if (same) addSums(same, k);
          else kids.push({ ...k });
        }
        kids.sort(byTotalThenKind);
      }
    }
  }
  const out = [...rows.values()].sort((a, b) => (a.day === null && b.day === null && a.weekday === undefined
    ? byTotalThenKind(a, b)
    : byCodePoint(a.day ?? "", b.day ?? "") || (a.weekday ?? 0) - (b.weekday ?? 0) || (a.hour ?? 0) - (b.hour ?? 0)));
  const gaps = parts.filter((p) => p.history_missing_days !== undefined);
  return gaps.length ? { rows: out, history_missing_days: gaps.reduce((n, p) => n + (p.history_missing_days ?? 0), 0) } : { rows: out };
}
