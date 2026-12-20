import type { FanInsights } from "@/hooks/useFanInsights";
import { abortable, CELL_FANOUT_TIMEOUT_MS, cellIsDown, cellTimeoutSignal, eachCellSettled, timedOut, withCellRead } from "@/lib/cellMap";
import { type CellPartial, revenueSubtotals, type RevenueSubtotal } from "@/lib/cellStats";
import { type FanId } from "@/lib/fanId";
import { codeOf, currencyOf, sameCurrencyParts, subtotalsOf, type Subtotal } from "@/lib/format";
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
export const TIPS_LIST: PagedRoute<{ transaction_id: number; account_id: string; occurred_at: string | null }> = {
  at: (r) => r.occurred_at ?? "", id: (r) => r.transaction_id, account: (r) => r.account_id, resume: (r) => ({ before_id: String(r.transaction_id) }),
};

type CellPositions = Record<string, Record<string, string> | null>;
export interface CellCursor { token: string; positions: CellPositions }
export interface CellPart<R> { cell: string; rows: R[]; more: boolean }

export function mergeNewestFirst<R>(
  spec: PagedRoute<R>, parts: CellPart<R>[], cursor: CellPositions, limit: number,
): { rows: R[]; next: CellPositions | null } {
  const time = (r: R) => {
    const at = spec.at(r);
    const parsed = Date.parse(/T\d\d:\d\d:\d\d(?:\.\d+)?$/.test(at) ? `${at}Z` : at);
    return Number.isNaN(parsed) ? -Infinity : parsed;
  };
  const order = (a: R, b: R) => time(b) - time(a)
    || (time(a) === -Infinity && time(b) === -Infinity ? byCodePoint(spec.at(b), spec.at(a)) : 0)
    || byCodePoint(spec.account(b), spec.account(a)) || spec.id(b) - spec.id(a);
  const positions = parts.map(() => 0);
  const taken: R[] = [];
  while (taken.length < limit) {
    let best = -1;
    for (const [i, part] of parts.entries()) {
      if (positions[i] < part.rows.length && (best === -1 ||
          order(part.rows[positions[i]], parts[best].rows[positions[best]]) < 0)) best = i;
    }
    if (best === -1) break;
    const rows = parts[best].rows;
    const first = rows[positions[best]];
    do {
      taken.push(rows[positions[best]++]);
      const next = rows[positions[best]];
      if (!next || spec.account(next) !== spec.account(first) || spec.id(next) !== spec.id(first)) break;
    } while (true);
  }
  const next = { ...cursor };
  for (const [i, part] of parts.entries()) {
    const count = positions[i];
    if (!part.more && count === part.rows.length) next[part.cell] = null;
    else if (count) next[part.cell] = spec.resume(part.rows[count - 1]);
  }
  return { rows: taken, next: parts.some((p) => next[p.cell] !== null) ? next : null };
}

export const CELL_PAGE_LIMIT = 50;

export async function pagedAcrossCells<R>(
  route: string, spec: PagedRoute<R>, qs: URLSearchParams, cursor: CellCursor | null, signal?: AbortSignal,
  ctx?: RelayContext,
): Promise<{ rows: R[]; next: CellCursor | null; failedCells?: string[] }> {
  const limit = Number(qs.get("limit") ?? CELL_PAGE_LIMIT);
  return withCellRead(async (cells, token, m) => {
    if (cursor && cursor.token !== token) throw new Error("Cell map changed between pages");
    const wanted = qs.getAll("account_id");
    const placed = m.accounts;
    const ownedBy = (cell: string) => wanted.filter((id) => placed.some((a) => a.account_id === id && a.cell === cell));
    const positions: CellPositions = { ...cursor?.positions };
    if (wanted.length) for (const cell of cells) if (!ownedBy(cell).length) positions[cell] = null;
    const active = cells.filter((cell) => positions[cell] !== null);
    const settled = await Promise.allSettled(active.map(async (cell) => {
      const page = new URLSearchParams(qs);
      if (wanted.length) {
        page.delete("account_id");
        for (const id of ownedBy(cell)) page.append("account_id", id);
      }
      page.set("limit", String(limit));
      for (const [k, v] of Object.entries(positions[cell] ?? {})) page.set(k, v);
      const t = cellTimeoutSignal(signal, CELL_FANOUT_TIMEOUT_MS);
      try {
        const res = await abortable(
          relay.get<{ rows: R[]; next_before_id: number | null }>(`${route}?${page}`, { ...ctx, cellId: cell }, t.signal),
          t.signal,
        );
        return { cell, rows: res.rows ?? [], more: res.next_before_id != null };
      } finally {
        t.clear();
      }
    }));
    if (signal?.aborted) throw signal.reason;
    const parts: CellPart<R>[] = [];
    const failedCells: string[] = [];
    let firstError: unknown;
    for (const [i, s] of settled.entries()) {
      if (s.status === "fulfilled") parts.push(s.value);
      else {
        if (!cellIsDown(s.reason) && !timedOut(s.reason)) throw s.reason;
        failedCells.push(active[i]);
        if (firstError === undefined) firstError = s.reason;
      }
    }
    if (!parts.length && failedCells.length) throw firstError;
    const basePositions = { ...positions };
    for (const cell of failedCells) basePositions[cell] = null;
    const { rows, next } = mergeNewestFirst(spec, parts, basePositions, limit);
    return {
      rows,
      next: next && { token, positions: next },
      ...(failedCells.length ? { failedCells } : {}),
    };
  });
}

export function mergeTopTippers<R extends { rank: number; total_cents: number }>(limit: number) {
  return (parts: { rows: R[]; subtotals?: Subtotal[]; currency?: string | null }[]): { rows: R[]; subtotals?: Subtotal[]; currency?: string | null } => ({
    rows: sameCurrencyParts(parts).flatMap((p) => p.rows ?? []).sort((a, b) => b.total_cents - a.total_cents).slice(0, limit)
      .map((r, i) => ({ ...r, rank: i + 1 })),
    ...subtotalsOf(parts),
    ...currencyOf(parts),
  });
}

const REV_SUMS = ["total_cents", "count", "net_cents", "net_missing_count", "fee_cents", "vat_cents"] as const;
type RevSums = { [K in (typeof REV_SUMS)[number]]?: number };
export interface ReportRevRow extends RevSums {
  day?: string | null; kind: string | null; total_cents: number; count: number;
  weekday?: number; hour?: number; by_kind?: (RevSums & { kind: string | null; total_cents: number; count: number })[];
}
export interface ReportRevResp<R extends ReportRevRow = ReportRevRow> extends CellPartial {
  rows: R[]; history_missing_days?: number; currency?: string | null; subtotals?: RevenueSubtotal[];
}

function addSums<T extends RevSums>(into: T, from: RevSums): T {
  for (const f of REV_SUMS) if (from[f] !== undefined) into[f] = (into[f] ?? 0) + from[f];
  return into;
}

const byTotalThenKind = (a: { total_cents: number; kind: string | null }, b: { total_cents: number; kind: string | null }) =>
  b.total_cents - a.total_cents || byCodePoint(a.kind ?? "", b.kind ?? "");

export function mergeReportRevenue<R extends ReportRevRow>(parts: ReportRevResp<R>[]): ReportRevResp<R> {
  const rows = new Map<string, R>();
  for (const p of sameCurrencyParts(parts)) {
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
  const out = [...rows.values()].sort((a, b) => (a.day == null && b.day == null && a.weekday === undefined
    ? byTotalThenKind(a, b)
    : byCodePoint(a.day ?? "", b.day ?? "") || (a.weekday ?? 0) - (b.weekday ?? 0) || (a.hour ?? 0) - (b.hour ?? 0) || byTotalThenKind(a, b)));
  const gaps = parts.filter((p) => p.history_missing_days !== undefined);
  return { rows: out, ...currencyOf(parts), ...revenueSubtotals(parts),
    ...(gaps.length > 0 && { history_missing_days: gaps.reduce((n, p) => n + (p.history_missing_days ?? 0), 0) }) };
}

type PerAccount = { name: string; per_account: Record<string, number> };
export interface ScriptsOverviewParts<A extends { id: string }> { accounts: A[]; sequences: PerAccount[]; tags: PerAccount[] }

function mergePerAccount(lists: PerAccount[][]): PerAccount[] {
  const byName = new Map<string, Record<string, number>>();
  for (const row of lists.flat()) byName.set(row.name, { ...byName.get(row.name), ...row.per_account });
  return [...byName].sort(([a], [b]) => byCodePoint(a, b)).map(([name, per_account]) => ({ name, per_account }));
}

export function mergeScriptsOverview<A extends { id: string }>(parts: ScriptsOverviewParts<A>[]): ScriptsOverviewParts<A> {
  const seen = new Set<string>();
  return {
    accounts: parts.flatMap((p) => p.accounts ?? []).filter((a) => !seen.has(a.id) && !!seen.add(a.id)),
    sequences: mergePerAccount(parts.map((p) => p.sequences ?? [])),
    tags: mergePerAccount(parts.map((p) => p.tags ?? [])),
  };
}

function commonestCurrencyParts<T extends { currency?: string | null }>(parts: readonly T[]): readonly T[] {
  const n = new Map<string, number>();
  for (const p of parts) { const c = codeOf(p); if (c !== null) n.set(c, (n.get(c) ?? 0) + 1); }
  const [top] = [...n].sort(([a, x], [b, y]) => y - x || byCodePoint(a, b));
  return top ? parts.filter((p) => codeOf(p) === top[0]) : [];
}

export function mergeTopFans<F extends { total_cents?: number | null }>(limit: number) {
  return (parts: { top_fans?: F[]; subtotals?: Subtotal[]; currency?: string | null }[]): { top_fans: F[]; subtotals?: Subtotal[]; currency?: string | null } => {
    const same = sameCurrencyParts(parts);
    return {
      top_fans: (same.length ? same : commonestCurrencyParts(parts)).flatMap((p) => p.top_fans ?? [])
        .sort((a, b) => (b.total_cents ?? 0) - (a.total_cents ?? 0)).slice(0, limit),
      ...subtotalsOf(parts),
      ...currencyOf(parts),
    };
  };
}

export interface FanInsightsPart {
  spend_30d_cents: number; held: boolean; population: number; has_history: boolean;
  paid_cents: number; reversed_cents: number;
}

export interface FanInsightsCells extends CellPartial { sum?: FanInsightsPart; above?: number }

export const SPEND_TIERS: [number, string][] = [[0.01, "Top 1%"], [0.05, "Top 5%"], [0.10, "Top 10%"], [0.25, "Top 25%"], [0.50, "Top 50%"]];
export const MIN_POPULATION = 20;

export function spendingPowerLabel(spend: number, rank: number, population: number, hasHistory: boolean): string {
  if (!hasHistory) return "No Spending History";
  if (population < MIN_POPULATION) return "Insufficient Data";
  if (spend <= 0) return "Bottom";
  return SPEND_TIERS.find(([cut]) => rank / population <= cut)?.[1] ?? "Bottom";
}

function roundTenthHalfEvenLikePython(x: number): number {
  if (!Number.isInteger(x * 4) || (x * 4) % 2 === 0) return Number(x.toFixed(1));
  const n = Math.floor(x * 10);
  return (n % 2 ? n + 1 : n) / 10;
}

export function chargebackPct(paid: number, reversed: number): number | null {
  return paid ? roundTenthHalfEvenLikePython((100 * reversed) / paid) : null;
}

export function chargebackLabel(pct: number | null): string | null {
  return pct == null ? null : pct > 66 ? "High" : pct > 33 ? "Medium" : "Low";
}

export function sumFanInsightParts(parts: FanInsightsPart[]): FanInsightsPart {
  const held = parts.filter((p) => p.held).length;
  const sum = (k: "spend_30d_cents" | "population" | "paid_cents" | "reversed_cents") => parts.reduce((n, p) => n + p[k], 0);
  return {
    spend_30d_cents: sum("spend_30d_cents"), held: held > 0, population: sum("population") - Math.max(0, held - 1),
    has_history: parts.some((p) => p.has_history), paid_cents: sum("paid_cents"), reversed_cents: sum("reversed_cents"),
  };
}

const needsCellRank = (s: FanInsightsPart) => s.has_history && s.population >= MIN_POPULATION && s.spend_30d_cents > 0;

async function fanInsightsRound<T>(path: string): Promise<{ values: T[]; failedCells?: string[] }> {
  const parts = await eachCellSettled((cellId, signal) =>
    relay.get<T>(path, { cellId, priority: "background" }, signal), { exclude: true });
  const failedCells = parts.flatMap((p) => (p.ok ? [] : [p.cell]));
  return failedCells.length ? { values: [], failedCells } : { values: parts.flatMap((p) => (p.ok ? [p.value] : [])) };
}

export async function readFanInsightsCells(fanId: FanId, currency: string): Promise<FanInsightsCells> {
  const path = `/admin/fan-insights/${fanId}?currency=${encodeURIComponent(currency)}`;
  const first = await fanInsightsRound<FanInsightsPart>(path);
  if (first.failedCells) return { failedCells: first.failedCells };
  const sum = sumFanInsightParts(first.values);
  if (!needsCellRank(sum)) return { sum };
  const r = await fanInsightsRound<{ above: number }>(`${path}&total=${sum.spend_30d_cents}`);
  return r.failedCells ? { failedCells: r.failedCells } : { sum, above: r.values.reduce((n, p) => n + p.above, 0) };
}

export function mergeFanInsights(local: FanInsights, cells: FanInsightsCells | undefined): FanInsights & CellPartial {
  if (cells?.failedCells?.length) return { ...local, failedCells: cells.failedCells };
  const s = cells?.sum;
  if (!s) return local;
  const pct = chargebackPct(s.paid_cents, s.reversed_cents);
  return {
    ...local,
    spending_power: local.chargeback_risk.currency !== "USD" ? local.spending_power : {
      label: spendingPowerLabel(s.spend_30d_cents, 1 + (cells.above ?? 0), s.population, s.has_history),
      spend_30d_cents: s.spend_30d_cents, population: s.population,
    },
    chargeback_risk: { ...local.chargeback_risk, label: chargebackLabel(pct), pct, paid_cents: s.paid_cents, reversed_cents: s.reversed_cents },
  };
}
