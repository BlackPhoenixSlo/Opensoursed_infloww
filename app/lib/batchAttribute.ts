import { cellMode } from "@/lib/cellFlag";
import { groupByCell } from "@/lib/cellInbox";
import { CELL_FANOUT_TIMEOUT_MS, cellTimeoutSignal, loadCellMap } from "@/lib/cellMap";
import { boxOutcomes, mergeCellAnswers, reconcileAsked, windowPosts, type CellOutcome, type SalesWindow } from "@/lib/clockReassign";
import { relay, type RelayContext } from "@/lib/relay";

export type AttributeTo = number | "no_one" | null;

const BG_CTX: RelayContext = { priority: "background" };

export const MAX_BATCH = 500;

export interface SaleRef {
  txId: number;
  accountId: string;
  attributed?: number | null;
}

export interface BatchAttributeResp {
  updated: number;
  attributed_employee_id: number | null;
  tx_ids: number[];
  skipped_split: number;
  moved?: number[];
  already?: number[];
  superseded?: number[];
  tx_accounts?: Record<number, string>;
  cells?: CellOutcome[];
  window?: SalesWindow;
}

export interface BatchRetryScope { accountIds: string[]; window: SalesWindow }

const BATCH_ROUTE = "/admin/ingest/transactions/attribute";

async function cellWrite(body: object, accountId: string): Promise<BatchAttributeResp> {
  const t = cellTimeoutSignal(undefined, CELL_FANOUT_TIMEOUT_MS);
  try {
    return await relay.post<BatchAttributeResp>(BATCH_ROUTE, body, { ...BG_CTX, accountId }, t.signal);
  } finally {
    t.clear();
  }
}

async function clockEventAcrossCells(
  employeeId: AttributeTo, clockEventId: number, retry?: BatchRetryScope,
): Promise<BatchAttributeResp> {
  const w = retry?.window ?? await relay.get<SalesWindow>(`/admin/shifts/clock-events/${clockEventId}/sales-window`, BG_CTX);
  const asked = (id: string) => !retry || retry.accountIds.includes(id);
  const posts = windowPosts(w, await loadCellMap()).filter((p) => asked(p.accountId));
  const routed = new Set(posts.map((p) => p.accountId));
  const unmapped = w.employee_id == null ? [] : [...new Set(w.spans.map((s) => s.account_id))]
    .filter((id) => asked(id) && !routed.has(id));
  const settled = await Promise.allSettled(posts.map((p) => cellWrite({
    employee_id: employeeId, account_id: p.accountId,
    clock_window: { employee_id: w.employee_id, spans: p.spans, clock: w.clock.filter((s) => s.account_id === p.accountId) },
  }, p.accountId)));
  const merged = mergeCellAnswers(posts, settled, unmapped);
  return { ...merged, cells: reconcileAsked(merged.cells, retry?.accountIds), window: w };
}

export async function postBatchAttribute(
  { employeeId, sales, clockEventId, retry }: {
    employeeId: AttributeTo; sales?: SaleRef[]; clockEventId?: number; retry?: BatchRetryScope;
  },
): Promise<BatchAttributeResp> {
  if (clockEventId != null) {
    if (cellMode()) return clockEventAcrossCells(employeeId, clockEventId, retry);
    const r = await relay.post<BatchAttributeResp>(BATCH_ROUTE, { employee_id: employeeId, clock_event_id: clockEventId }, BG_CTX);
    return { ...r, cells: boxOutcomes(r, (tx) => r.tx_accounts?.[tx]) };
  }
  const refs = sales ?? [];
  const expect = (rs: SaleRef[]) => Object.fromEntries(rs.flatMap((r) => (r.attributed === undefined ? [] : [[r.txId, r.attributed]])));
  if (!cellMode()) {
    const r = await relay.post<BatchAttributeResp>(
      BATCH_ROUTE, { employee_id: employeeId, tx_ids: [...new Set(refs.map((x) => x.txId))], expect: expect(refs) }, BG_CTX);
    const accountOf = new Map(refs.map((x) => [x.txId, x.accountId]));
    return { ...r, cells: boxOutcomes(r, (tx) => accountOf.get(tx)) };
  }
  const byAccount = new Map<string, number[]>();
  for (const r of refs) {
    const ids = byAccount.get(r.accountId) ?? [];
    if (!ids.includes(r.txId)) ids.push(r.txId);
    byAccount.set(r.accountId, ids);
  }
  const posts = groupByCell([...byAccount.keys()], await loadCellMap())
    .flatMap(([cell, ids]) => ids.map((accountId) => ({ cell, accountId })));
  const routed = new Set(posts.map((p) => p.accountId));
  const settled = await Promise.allSettled(posts.map(({ accountId }) => cellWrite({
    employee_id: employeeId, tx_ids: byAccount.get(accountId), account_id: accountId,
    expect: expect(refs.filter((r) => r.accountId === accountId)),
  }, accountId)));
  return mergeCellAnswers(posts, settled, [...byAccount.keys()].filter((id) => !routed.has(id)));
}
