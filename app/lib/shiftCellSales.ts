import type { CellPartial } from "@/lib/cellStats";
import { cellMode } from "@/lib/cellFlag";
import { cellScopeToken, controlCell, eachCellSettled } from "@/lib/cellMap";
import { codeOf, mergeSubtotals, type Subtotal } from "@/lib/format";
import { registerIdentityReset } from "@/lib/identityReset";
import { relay } from "@/lib/relay";
import type { TimesheetGroup } from "@/lib/shiftsTime";

export interface ShiftEventWire {
  clock_event_id: number;
  employee_id: number | null;
  account_id: string | null;
  in_utc: string;
  out_utc: string | null;
}

export interface ShiftSalesShare {
  clock_event_id: number;
  employee_id: number;
  account_id: string;
  cents: number;
  currency?: string | null;
  sales: number;
}

interface SalesRow { clock_event_id: number; sales: number; sales_cents: number; subtotals?: Subtotal[] }
interface EarningsRow { key: string; recorded_earnings_cents: number; subtotals?: Subtotal[] }

interface Tally { usd: number; subs: Subtotal[]; sales: number }

function tally<K>(shares: ShiftSalesShare[], keyOf: (s: ShiftSalesShare) => K): Map<K, Tally> {
  const by = new Map<K, Tally>();
  for (const s of shares) {
    const k = keyOf(s);
    const t = by.get(k) ?? { usd: 0, subs: [], sales: 0 };
    const cur = codeOf(s);
    by.set(k, {
      usd: t.usd + (cur === "USD" ? s.cents : 0),
      subs: cur === null ? t.subs : mergeSubtotals([t.subs, [{ currency: cur, cents: s.cents }]]),
      sales: t.sales + s.sales,
    });
  }
  return by;
}

export function addRecordSales<R extends SalesRow>(records: R[], shares: ShiftSalesShare[]): R[] {
  if (!shares.length) return records;
  const by = tally(shares, (s) => s.clock_event_id);
  return records.map((r) => {
    const t = by.get(r.clock_event_id);
    return t
      ? { ...r, sales_cents: r.sales_cents + t.usd, sales: r.sales + t.sales, subtotals: mergeSubtotals([r.subtotals, t.subs]) }
      : r;
  });
}

export function addTimesheetSales<R extends EarningsRow>(rows: R[], shares: ShiftSalesShare[], group: TimesheetGroup): R[] {
  if (!shares.length) return rows;
  const by = tally(shares, (s) => group === "employee" ? String(s.employee_id) : s.account_id);
  return rows.map((r) => {
    const t = by.get(r.key);
    return t
      ? { ...r, recorded_earnings_cents: r.recorded_earnings_cents + t.usd, subtotals: mergeSubtotals([r.subtotals, t.subs]) }
      : r;
  });
}

const wire = ({ clock_event_id, employee_id, account_id, in_utc, out_utc }: ShiftEventWire): ShiftEventWire =>
  ({ clock_event_id, employee_id, account_id, in_utc, out_utc });

export interface CellShiftSales extends CellPartial {
  shares: ShiftSalesShare[];
  failedCells: string[];
}

interface SalesRange { from: Date; to: Date }

const lastGood = new Map<string, Map<string, ShiftSalesShare[]>>();
const MAX_CACHED_REQUESTS = 32;

export const forgetShiftCellSales = (): void => lastGood.clear();
registerIdentityReset(forgetShiftCellSales);

export async function cellShiftSales(events: ShiftEventWire[], range?: SalesRange): Promise<CellShiftSales> {
  if (!cellMode() || !events.length) return { shares: [], failedCells: [] };
  const control = await controlCell();
  const scope = cellScopeToken();
  const body = { events: events.map(wire), ...(range ? { from: range.from.toISOString(), to: range.to.toISOString() } : {}) };
  const settled = await eachCellSettled((cell, signal) => cell === control
    ? Promise.resolve({ shares: [] as ShiftSalesShare[] })
    : relay.post<{ shares: ShiftSalesShare[] }>("/admin/stats/shift-sales", body, { cellId: cell }, signal), { exclude: true });
  const key = scope !== null && scope === cellScopeToken() ? JSON.stringify([scope, body]) : null;
  const cached = (key === null ? undefined : lastGood.get(key)) ?? new Map<string, ShiftSalesShare[]>();
  const failedCells: string[] = [];
  for (const cell of settled) {
    if (cell.ok) {
      cached.set(cell.cell, cell.value.shares);
    } else {
      failedCells.push(cell.cell);
    }
  }
  if (key !== null) {
    lastGood.delete(key);
    lastGood.set(key, cached);
    if (lastGood.size > MAX_CACHED_REQUESTS) lastGood.delete(lastGood.keys().next().value!);
  }
  return { shares: settled.flatMap((cell) => cached.get(cell.cell) ?? []), failedCells };
}
