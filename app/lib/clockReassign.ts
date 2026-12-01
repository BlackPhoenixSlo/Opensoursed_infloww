import { groupByCell, type CellMap } from "@/lib/cellInbox";

export interface WindowSpan { account_id: string; from: string; to: string }
export interface SalesWindow { clock_event_id: number; employee_id: number | null; spans: WindowSpan[] }

export interface CellPost { cell: string; accountId: string; spans: WindowSpan[] }

export function windowPosts(w: SalesWindow, m: CellMap): CellPost[] {
  if (w.employee_id == null) return [];
  const byAccount = new Map<string, WindowSpan[]>();
  for (const sp of w.spans) byAccount.set(sp.account_id, [...(byAccount.get(sp.account_id) ?? []), sp]);
  return groupByCell([...byAccount.keys()], m)
    .flatMap(([cell, ids]) => ids.map((accountId) => ({ cell, accountId, spans: byAccount.get(accountId)! })));
}

export interface CellAnswer { updated: number; tx_ids: number[]; skipped_split: number; attributed_employee_id: number | null }
export interface CellOutcome { cell: string; ok: boolean; updated: number }

export function mergeCellAnswers(posts: CellPost[], settled: PromiseSettledResult<CellAnswer>[]) {
  const byCell = new Map<string, CellOutcome>();
  let updated = 0, skipped = 0;
  const txIds: number[] = [];
  let employee: number | null = null;
  posts.forEach((p, i) => {
    const s = settled[i];
    const was = byCell.get(p.cell) ?? { cell: p.cell, ok: true, updated: 0 };
    if (s.status === "fulfilled") {
      was.updated += s.value.updated;
      updated += s.value.updated;
      skipped += s.value.skipped_split;
      txIds.push(...s.value.tx_ids);
      employee = s.value.attributed_employee_id;
    } else {
      was.ok = false;
    }
    byCell.set(p.cell, was);
  });
  return { updated, attributed_employee_id: employee, tx_ids: txIds, skipped_split: skipped, cells: [...byCell.values()] };
}

export function cellsNote(cells: CellOutcome[] | undefined): string | null {
  if (!cells?.length) return null;
  const down = cells.filter((c) => !c.ok).map((c) => c.cell);
  const moved = cells.filter((c) => c.ok).map((c) => `${c.cell}: ${c.updated}`).join(", ");
  if (!down.length) return `Sales moved per Cell: ${moved}.`;
  return `${down.join(", ")} did not answer; ${down.length === 1 ? "its" : "their"} sales were not moved. Try again.${moved ? ` Moved: ${moved}.` : ""}`;
}
