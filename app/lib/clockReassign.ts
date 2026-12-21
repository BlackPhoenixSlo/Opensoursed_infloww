import type { AttributeTo } from "@/lib/batchAttribute";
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

export interface CellAnswer {
  updated: number; tx_ids: number[]; skipped_split: number; attributed_employee_id: number | null;
  already?: number[]; superseded?: number[];
}
export type CellOutcome =
  | { cell: string | null; accountId: string; ok: true; updated: number; already?: number; note?: string }
  | {
    cell: string | null; accountId: string; ok: false; unknown: boolean; reason: string;
    stale?: true; final?: true; superseded?: number[]; updated?: number; already?: number; note?: string;
  };

export const staleOutcome = (cell: string | null, accountId: string, superseded: number[], updated = 0): CellOutcome => ({
  cell, accountId, ok: false, unknown: false, stale: true, superseded, updated,
  reason: `${superseded.length} sale${superseded.length === 1 ? "" : "s"} changed since — refresh`,
});

function counted(cell: string | null, accountId: string, updated: number, already: number, superseded: number[]): CellOutcome {
  const more = already ? { already } : {};
  return superseded.length
    ? { ...staleOutcome(cell, accountId, superseded, updated), ...more }
    : { cell, accountId, ok: true, updated, ...more };
}

export function boxOutcomes(
  r: { tx_ids: number[]; moved?: number[]; already?: number[]; superseded?: number[] }, accountOf: (txId: number) => string | undefined,
): CellOutcome[] {
  const by = new Map<string, { moved: number; already: number; superseded: number[] }>();
  for (const tx of r.tx_ids) {
    const accountId = accountOf(tx);
    const kind = r.moved?.includes(tx) ? "moved" : r.already?.includes(tx) ? "already" : r.superseded?.includes(tx) ? "superseded" : null;
    if (accountId === undefined || !kind) continue;
    const t = by.get(accountId) ?? { moved: 0, already: 0, superseded: [] };
    if (kind === "superseded") t.superseded.push(tx);
    else t[kind]++;
    by.set(accountId, t);
  }
  return [...by].map(([accountId, t]) => counted(null, accountId, t.moved, t.already, t.superseded));
}

export function mergeCellAnswers(
  posts: Pick<CellPost, "cell" | "accountId">[], settled: PromiseSettledResult<CellAnswer>[], unmapped: string[] = [],
) {
  const cells: CellOutcome[] = unmapped.map((accountId) => ({
    accountId, cell: null, ok: false, unknown: false, reason: "Creator missing from the Cell map",
  }));
  let updated = 0, skipped = 0;
  const txIds: number[] = [];
  let employee: number | null = null;
  posts.forEach(({ cell, accountId }, i) => {
    const s = settled[i];
    if (s.status === "fulfilled") {
      const answer = s.value;
      cells.push(counted(cell, accountId, answer.updated, answer.already?.length ?? 0, answer.superseded ?? []));
      updated += answer.updated;
      skipped += answer.skipped_split;
      txIds.push(...answer.tx_ids);
      employee = answer.attributed_employee_id;
    } else {
      cells.push(errorOutcome(s.reason, accountId, cell));
    }
  });
  return { updated, attributed_employee_id: employee, tx_ids: txIds, skipped_split: skipped, cells };
}

const REFUSALS: Record<number, string> = {
  401: "signed out, sign in and retry", 403: "not allowed for this login", 404: "sales not found on this Creator",
  409: "changed meanwhile, refresh and retry", 429: "too many requests, retry in a minute",
};

export function errorOutcome(error: unknown, accountId: string, cell: string | null = null): CellOutcome {
  if (error instanceof RelayError && error.status >= 400 && error.status < 500 && error.status !== 408) {
    return { cell, accountId, ok: false, unknown: false, reason: refusal(error), ...(isFinal(error) ? { final: true as const } : {}) };
  }
  const reason = cellIsDown(error) ? "Cell did not answer, the move may have applied" : "Cell error, the move may have applied";
  return { cell, accountId, ok: false, unknown: true, reason };
}

function isFinal(e: RelayError): boolean {
  const detail = (e.body as { detail?: { error?: unknown } } | null)?.detail;
  const routed = !!detail && typeof detail === "object" && "error" in detail;
  if (e.status === 401) return !(routed && detail.error === "actor_stale");
  return e.status === 403 || (e.status === 409 && !routed);
}

function refusal(e: RelayError): string {
  const detail = (e.body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail.length <= 160 && !/[{[]|\d{4,}/.test(detail)) return detail;
  if (e.status === 401 && (detail as { error?: unknown } | null)?.error === "actor_stale") return "access changed on that Cell, retry";
  return REFUSALS[e.status] ?? `refused (HTTP ${e.status}), refresh and retry`;
}

export function reconcileAsked(cells: CellOutcome[], asked: string[] | undefined): CellOutcome[] {
  const seen = new Set(cells.map((c) => c.accountId));
  return [...cells, ...(asked ?? []).filter((id) => !seen.has(id)).map((accountId): CellOutcome => ({
    cell: null, accountId, ok: false, unknown: true, reason: "Creator left this shift's sales window, the move may have applied",
  }))];
}

export function mergeOutcomes(prev: CellOutcome[] | undefined, next: CellOutcome[] | undefined): CellOutcome[] {
  const out = new Map((prev ?? []).map((c) => [c.accountId, c]));
  for (const c of next ?? []) {
    const was = out.get(c.accountId);
    const wasUnknown = !!was && !was.ok && was.unknown;
    if (wasUnknown && !c.ok && !c.unknown && !c.stale) {
      out.set(c.accountId, { ...c, unknown: true, reason: `${c.reason}; the earlier move may have applied` });
      continue;
    }
    if (!(wasUnknown || was?.note) || (!c.ok && c.unknown)) {
      out.set(c.accountId, c);
      continue;
    }
    const nothing = c.ok && !c.updated && !c.already;
    out.set(c.accountId, {
      ...c, note: nothing ? "nothing left to move, the earlier move may have applied" : "the earlier move may have applied too",
    });
  }
  return [...out.values()];
}

export interface ReassignRound { employeeId: AttributeTo; skipped: number; cells: CellOutcome[] }

export const nextReassignRound = (
  prev: ReassignRound | null | undefined, employeeId: AttributeTo, result: { skipped_split: number; cells?: CellOutcome[] },
): ReassignRound => ({ employeeId, skipped: (prev?.skipped ?? 0) + result.skipped_split, cells: mergeOutcomes(prev?.cells, result.cells) });

export const reassignText = (round: ReassignRound | null | undefined, creatorName: (id: string) => string | null | undefined) =>
  round ? reassignResult(round.skipped, round.cells, creatorName) : { note: null, error: null };

export const failedAccounts = (cells: CellOutcome[] | undefined): string[] =>
  (cells ?? []).filter((c) => !c.ok && !c.stale && !c.final).map((c) => c.accountId);

export const retryableUnconfirmed = (c: CellOutcome | null | undefined): boolean =>
  !!c && !c.ok && c.unknown && !c.final;

export const failureText = (c: CellOutcome & { ok: false }): string =>
  c.unknown ? `unconfirmed: ${c.reason}${retryableUnconfirmed(c) ? ". Retry is safe" : ""}` : `not moved: ${c.reason}`;

export function reassignResult(skipped: number, cells: CellOutcome[] | undefined, creatorName: (id: string) => string | null | undefined) {
  const moved = [];
  const left = [];
  const failed = [];
  for (const c of cells ?? []) {
    const known = creatorName(c.accountId);
    const label = known && known !== c.accountId ? known : "Unnamed Creator";
    const name = c.cell ? `${label} (${c.cell})` : label;
    if (c.updated || c.already || (c.ok && !c.note)) {
      moved.push(`${name} ${c.updated ?? 0}${c.already ? ` (${c.already} already assigned)` : ""}`);
    }
    if (c.note) left.push(`${name} — ${c.note}.`);
    if (!c.ok) failed.push(`${name} — ${failureText(c)}`);
  }
  const split = skipped > 0
    ? `${skipped} split sale${skipped === 1 ? " was" : "s were"} left unchanged: shared with other employees on the shift.`
    : null;
  const movedNote = moved.length ? `Sales moved by Creator — ${moved.join(", ")}.` : null;
  return {
    note: [split, movedNote, ...left].filter(Boolean).join(" ") || null,
    error: failed.length ? failed.join(". ") + "." : null,
  };
}
