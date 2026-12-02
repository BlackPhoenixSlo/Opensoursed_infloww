import { cellIsDown } from "@/lib/cellMap";
import { RelayError } from "@/lib/relay";
import { groupByCell, type CellMap } from "@/lib/cellInbox";

export interface WindowSpan { account_id: string; from: string; to: string }
export interface PeerSpan extends WindowSpan { employee_id: number }
export interface SalesWindow {
  clock_event_id: number;
  employee_id: number | null;
  spans: WindowSpan[];
  clock: PeerSpan[];
}

export interface CellPost { cell: string; accountId: string; spans: WindowSpan[] }

export function windowPosts(w: SalesWindow, m: CellMap): CellPost[] {
  if (w.employee_id == null) return [];
  const byAccount = new Map<string, WindowSpan[]>();
  for (const sp of w.spans) byAccount.set(sp.account_id, [...(byAccount.get(sp.account_id) ?? []), sp]);
  return groupByCell([...byAccount.keys()], m)
    .flatMap(([cell, ids]) => ids.map((accountId) => ({ cell, accountId, spans: byAccount.get(accountId)! })));
}

export interface CellAnswer { updated: number; tx_ids: number[]; skipped_split: number; attributed_employee_id: number | null }
export type CellOutcome =
  | { cell: string; accountId: string; ok: true; updated: number }
  | { cell: string | null; accountId: string; ok: false; reason: string };

export function mergeCellAnswers(posts: CellPost[], settled: PromiseSettledResult<CellAnswer>[], unmapped: string[] = []) {
  const cells: CellOutcome[] = unmapped.map((accountId) => ({
    accountId, cell: null, ok: false, reason: "Creator missing from the Cell map",
  }));
  let updated = 0, skipped = 0;
  const txIds: number[] = [];
  let employee: number | null = null;
  posts.forEach(({ cell, accountId }, i) => {
    const s = settled[i];
    if (s.status === "fulfilled") {
      const answer = s.value;
      cells.push({ cell, accountId, ok: true, updated: answer.updated });
      updated += answer.updated;
      skipped += answer.skipped_split;
      txIds.push(...answer.tx_ids);
      employee = answer.attributed_employee_id;
    } else {
      const error = s.reason;
      const reason = cellIsDown(error) ? "Cell did not answer, move unconfirmed"
        : error instanceof RelayError && error.status < 500 ? error.message : "Move unconfirmed";
      cells.push({ cell, accountId, ok: false, reason });
    }
  });
  return { updated, attributed_employee_id: employee, tx_ids: txIds, skipped_split: skipped, cells };
}

export function reassignResult(skipped: number, cells: CellOutcome[] | undefined) {
  const moved = [];
  const failed = [];
  for (const c of cells ?? []) {
    const name = c.cell ? `${c.accountId} (${c.cell})` : c.accountId;
    if (c.ok) moved.push(`${name} ${c.updated}`);
    else failed.push(`${name} — ${c.reason}`);
  }
  const split = skipped > 0
    ? `${skipped} split sale${skipped === 1 ? " was" : "s were"} left unchanged: shared with other employees on the shift.`
    : null;
  const movedNote = moved.length ? `Sales moved by Creator — ${moved.join(", ")}.` : null;
  return {
    note: [split, movedNote].filter(Boolean).join(" ") || null,
    error: failed.length ? failed.join(". ") + "." : null,
  };
}
