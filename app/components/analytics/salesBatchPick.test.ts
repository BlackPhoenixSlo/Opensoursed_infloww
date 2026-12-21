import { expect, it } from "vitest";
import type { AttributeTo, BatchAttributeResp, SaleRef } from "@/lib/batchAttribute";
import { reassignResult, reassignText, staleOutcome, type CellOutcome } from "@/lib/clockReassign";
import { batchSubmit, canRetry, INITIAL_PICK, pickedNow, pickReducer, type PickState } from "./salesBatchPick";

const NAMES: Record<string, string> = { a1: "Ava", a2: "Bea", a3: "Cleo" };
const name = (id: string) => NAMES[id] ?? id;
const SALES: SaleRef[] = [
  { txId: 1, accountId: "a1", attributed: null }, { txId: 2, accountId: "a2", attributed: null },
  { txId: 3, accountId: "a2", attributed: 5 }, { txId: 4, accountId: "a3", attributed: null },
];
const ok = (accountId: string, updated = 1): CellOutcome => ({ cell: "s02", accountId, ok: true, updated });
const unknown = (accountId: string): CellOutcome =>
  ({ cell: "s03", accountId, ok: false, unknown: true, reason: "Cell did not answer, the move may have applied" });
const refused = (accountId: string): CellOutcome =>
  ({ cell: "s03", accountId, ok: false, unknown: false, reason: "not allowed for this login", final: true });
const busy = (accountId: string): CellOutcome =>
  ({ cell: "s03", accountId, ok: false, unknown: false, reason: "too many requests, retry in a minute" });
const resp = (cells: CellOutcome[] | undefined): BatchAttributeResp =>
  ({ updated: 0, tx_ids: [], skipped_split: 0, attributed_employee_id: 9, cells });
const Q = "from=2026-12-01";
const selected = pickReducer(INITIAL_PICK, { type: "select", query: Q, ids: SALES });
const saved = (state: PickState, sales: SaleRef[], cells: CellOutcome[] | undefined, employeeId: AttributeTo = 9) =>
  pickReducer(state, { type: "saved", query: Q, employeeId, sales, result: resp(cells) });

it.each<[string, CellOutcome[] | undefined, number[], string[] | null]>([
  ["full success clears the pick and the retry", [ok("a1"), ok("a2", 2), ok("a3")], [], null],
  ["one box (no Cells): cleared", undefined, [], null],
  ["a failure keeps only the failed Creators' sales", [ok("a1"), unknown("a2"), ok("a3")], [2, 3], ["a2"]],
  ["a passing refusal is retried too", [ok("a1"), ok("a2", 2), busy("a3")], [4], ["a3"]],
  ["a 403 is kept but not retried", [ok("a1"), ok("a2", 2), refused("a3")], [4], null],
])("first save: %s", (_n, cells, ids, retryIds) => {
  const s = saved(selected, SALES, cells);
  expect(s.ids.map((r) => r.txId)).toEqual(ids);
  expect((s.retry && batchSubmit(s.retry, undefined, s.ids)?.sales.map((r) => r.accountId)) ?? null)
    .toEqual(retryIds && SALES.filter((r) => retryIds.includes(r.accountId)).map((r) => r.accountId));
});

it("sales changed by someone else since are never shown as moved and never retried", () => {
  const s = saved(selected, SALES, [ok("a1"), staleOutcome("s03", "a2", [2, 3]), ok("a3")]);
  expect(reassignText(s.retry, name).error).toBe("Bea (s03) — not moved: 2 sales changed since — refresh.");
  expect(s.ids.map((r) => r.txId)).toEqual([2, 3]);
  expect(canRetry(s.retry)).toBe(false);
  expect(batchSubmit(s.retry, 4, s.ids)).toBeNull();
});

it.each<[string, CellOutcome[], number[], string | null]>([
  ["retry success clears everything", [ok("a2", 2)], [], null],
  ["retry refused after an unanswered write stays unconfirmed, shows the refusal, no retry", [refused("a2")], [2, 3],
    "Bea (s03) — unconfirmed: not allowed for this login; the earlier move may have applied."],
  ["retry finds the sales changed since: refresh, not success", [staleOutcome("s03", "a2", [2, 3])], [2, 3],
    "Bea (s03) — not moved: 2 sales changed since — refresh."],
])("retry: %s", (_n, cells, ids, error) => {
  const failed = saved(selected, SALES, [ok("a1"), unknown("a2"), ok("a3")]);
  const submit = batchSubmit(failed.retry, 4, failed.ids);
  expect(submit).toEqual({ employeeId: 9, sales: [SALES[1], SALES[2]] });
  const after = saved(failed, submit!.sales, cells, submit!.employeeId);
  expect(after.ids.map((r) => r.txId)).toEqual(ids);
  expect(reassignText(after.retry, name).error).toBe(error);
  if (after.retry) expect(after.retry.employeeId).toBe(9);
});

it.each<[string, CellOutcome[], number[], string | null, string | null]>([
  ["one moved and one changed since on one Creator: both counts, only the changed one stays",
    [ok("a1"), staleOutcome("s03", "a2", [3], 1), ok("a3")], [3],
    "Sales moved by Creator — Ava (s02) 1, Bea (s03) 1, Cleo (s02) 1.", "Bea (s03) — not moved: 1 sale changed since — refresh."],
  ["changed since on one Creator, unconfirmed on another: both stay",
    [ok("a1"), staleOutcome("s03", "a2", [2]), unknown("a3")], [2, 4],
    "Sales moved by Creator — Ava (s02) 1.",
    "Bea (s03) — not moved: 1 sale changed since — refresh. Cleo (s03) — unconfirmed: Cell did not answer, the move may have applied. Retry is safe."],
])("mixed outcomes: %s", (_n, cells, ids, note, error) => {
  const s = saved(selected, SALES, cells);
  expect(s.ids.map((r) => r.txId)).toEqual(ids);
  expect(reassignResult(0, s.retry?.cells, name)).toEqual({ note, error });
});

it("a retry that succeeds never hides an earlier changed-since sale", () => {
  const first = saved(selected, SALES, [ok("a1"), staleOutcome("s03", "a2", [2]), unknown("a3")]);
  const submit = batchSubmit(first.retry, undefined, first.ids);
  expect(submit?.sales.map((r) => r.txId)).toEqual([4]);
  const after = saved(first, submit!.sales, [ok("a3")]);
  expect(after.ids.map((r) => r.txId)).toEqual([2]);
  expect(reassignText(after.retry, name).error).toBe("Bea (s03) — not moved: 1 sale changed since — refresh.");
  expect(canRetry(after.retry)).toBe(false);
});

it("selecting again or changing the filters drops the retry", () => {
  const failed = saved(selected, SALES, [refused("a1")]);
  expect(pickedNow(failed, Q).retry).not.toBeNull();
  expect(pickedNow(failed, "from=2026-12-02")).toEqual({ ids: [], retry: null, busy: false });
  expect(pickReducer(failed, { type: "select", query: Q, ids: [SALES[0]] }).retry).toBeNull();
});

it.each<[string, "saved" | "failed", number[]]>([
  ["answered", "saved", [2]],
  ["failed outright", "failed", [2, 4]],
])("a retry in flight freezes the selection until it is %s, so no earlier changed-since sale is wiped", (_n, end, ids) => {
  const first = saved(selected, SALES, [ok("a1"), staleOutcome("s03", "a2", [2]), unknown("a3")]);
  const busy = pickReducer(first, { type: "submit" });
  expect(pickedNow(busy, Q).busy).toBe(true);
  const clicked = pickReducer(busy, { type: "select", query: Q, ids: [SALES[3]] });
  expect(clicked).toBe(busy);
  const after = end === "saved" ? saved(clicked, [SALES[3]], [ok("a3")]) : pickReducer(clicked, { type: "failed" });
  expect(after.busy).toBe(false);
  expect(after.ids.map((r) => r.txId)).toEqual(ids);
  expect(reassignText(after.retry, name).error).toContain("Bea (s03) — not moved: 1 sale changed since — refresh.");
  expect(pickReducer(after, { type: "select", query: Q, ids: [] }).ids).toEqual([]);
});

it.each<[string, AttributeTo | undefined, SaleRef[], ReturnType<typeof batchSubmit>]>([
  ["no Employee chosen", undefined, SALES, null],
  ["nothing selected", 4, [], null],
  ["unassign is a choice", null, SALES, { employeeId: null, sales: SALES }],
  ["chosen Employee", 4, SALES, { employeeId: 4, sales: SALES }],
])("first submit: %s", (_n, chosen, sales, want) => {
  expect(batchSubmit(null, chosen, sales)).toEqual(want);
});
