import { expect, it } from "vitest";
import type { BatchAttributeResp } from "@/lib/batchAttribute";
import type { CellOutcome, SalesWindow } from "@/lib/clockReassign";
import { canReassignSales, INITIAL_RECORD, recordReducer, recordRetry, recordsView, recordText, shiftKey } from "./shiftRecordRow";

it.each([[0, false, false], [0, true, true], [2, false, true]])(
  "can reassign %s sales in Cells = %s", (sales, inCells, expected) => {
    expect(canReassignSales(sales, inCells)).toBe(expected);
  },
);

const NAMES: Record<string, string> = { a1: "Ava", a2: "Bea" };
const name = (id: string) => NAMES[id] ?? id;
const WINDOW: SalesWindow = { clock_event_id: 7, employee_id: 9, clock: [], spans: [] };
const failedA1: CellOutcome = { cell: "s02", accountId: "a1", ok: false, unknown: false, reason: "not allowed for this login" };
const unknownA2: CellOutcome = { cell: "s03", accountId: "a2", ok: false, unknown: true, reason: "Cell did not answer, the move may have applied" };
const refusedA2: CellOutcome = { cell: "s03", accountId: "a2", ok: false, unknown: false, reason: "not allowed for this login", final: true };
const movedA1: CellOutcome = { cell: "s02", accountId: "a1", ok: true, updated: 2 };
const movedA2: CellOutcome = { cell: "s03", accountId: "a2", ok: true, updated: 1 };
const SHIFT = { employee_id: 7, account_id: "a1", in_utc: "2026-12-01T09:00:00Z", out_utc: "2026-12-01T10:00:00Z" };
const KEY = shiftKey(SHIFT);
const resp = (cells: CellOutcome[], skipped = 0): BatchAttributeResp =>
  ({ updated: 0, tx_ids: [], skipped_split: skipped, attributed_employee_id: 9, cells, window: WINDOW });
const save = (cells: CellOutcome[], skipped = 0) => recordReducer({ ...INITIAL_RECORD, mode: "reassign" },
  { type: "reassigned", employeeId: 9, result: resp(cells, skipped), retry: false, shift: KEY });

it("one result closes the form and keeps split, failed Creator names and the retry scope", () => {
  const state = save([failedA1, movedA2], 1);
  expect(state.mode).toBeNull();
  const text = recordText(state, name);
  expect(text.error).toBe("Ava (s02) — not moved: not allowed for this login.");
  expect(text.note).toContain("1 split sale");
  expect(text.note).toContain("Bea (s03) 1");
  expect(recordRetry(state, KEY)).toEqual({ employeeId: 9, scope: { window: WINDOW, accountIds: ["a1"] } });
});

it.each<[string, CellOutcome[], string[] | null, string | null]>([
  ["retry still failing keeps only the failed Creators", [movedA1, unknownA2], ["a2"],
    "Bea (s03) — unconfirmed: Cell did not answer, the move may have applied. Retry is safe."],
  ["retry succeeding clears the error and the retry", [movedA1, movedA2], null, null],
  ["a refusal after an unanswered write stays unconfirmed, shows the refusal, no retry", [movedA1, refusedA2], null,
    "Bea (s03) — unconfirmed: not allowed for this login; the earlier move may have applied."],
])("%s", (_n, cells, retryIds, error) => {
  const failed = save([failedA1, unknownA2]);
  expect(recordRetry(failed, KEY)?.scope.accountIds).toEqual(["a1", "a2"]);
  const after = recordReducer(failed, { type: "reassigned", employeeId: 9, result: { ...resp(cells), window: undefined }, retry: true, shift: KEY });
  expect(recordRetry(after, KEY)).toEqual(retryIds && { employeeId: 9, scope: { window: WINDOW, accountIds: retryIds } });
  expect(recordText(after, name).error).toBe(error);
  expect(recordText(after, name).note).toContain("Ava (s02) 2");
});

it("a shift whose Creator moved some sales and found one changed since shows both, retries nothing", () => {
  const state = save([movedA1, { cell: "s03", accountId: "a2", ok: false, unknown: false, stale: true, superseded: [8], updated: 3,
    reason: "1 sale changed since — refresh" }]);
  expect(recordText(state, name)).toEqual({
    note: "Sales moved by Creator — Ava (s02) 2, Bea (s03) 3.", error: "Bea (s03) — not moved: 1 sale changed since — refresh.",
  });
  expect(recordRetry(state, KEY)).toBeNull();
});

it("a retry that finds nothing left after an unanswered write says so, neither moved nor failed, and offers no retry", () => {
  const unknown = save([movedA1, unknownA2]);
  const after = recordReducer(unknown,
    { type: "reassigned", employeeId: 9, result: resp([{ cell: "s03", accountId: "a2", ok: true, updated: 0 }]), retry: true, shift: KEY });
  expect(recordText(after, name)).toEqual({
    note: "Sales moved by Creator — Ava (s02) 2. Bea (s03) — nothing left to move, the earlier move may have applied.", error: null,
  });
  expect(recordRetry(after, KEY)).toBeNull();
  expect(after.reassigned?.cells?.find((c) => c.accountId === "a2"))
    .toEqual({ cell: "s03", accountId: "a2", ok: true, updated: 0, note: "nothing left to move, the earlier move may have applied" });
});

const staleA2: CellOutcome = { cell: "s03", accountId: "a2", ok: false, unknown: false, stale: true, superseded: [8], updated: 1,
  reason: "1 sale changed since — refresh" };
const retryWith = (state: ReturnType<typeof save>, cells: CellOutcome[]) =>
  recordReducer(state, { type: "reassigned", employeeId: 9, result: resp(cells), retry: true, shift: KEY });

it.each<[string, CellOutcome[][], string, string | null]>([
  ["a retry that moves sales", [[{ ...movedA2, updated: 3 }]],
    "Sales moved by Creator — Ava (s02) 2, Bea (s03) 3. Bea (s03) — the earlier move may have applied too.", null],
  ["a retry that moves some and finds one changed since", [[staleA2]],
    "Sales moved by Creator — Ava (s02) 2, Bea (s03) 1. Bea (s03) — the earlier move may have applied too.",
    "Bea (s03) — not moved: 1 sale changed since — refresh."],
  ["a later retry after that still keeps it", [[staleA2], [movedA2]],
    "Sales moved by Creator — Ava (s02) 2, Bea (s03) 1. Bea (s03) — the earlier move may have applied too.", null],
])("after an unanswered write, %s keeps the earlier uncertainty next to the counts", (_n, retries, note, error) => {
  const after = retries.reduce(retryWith, save([movedA1, unknownA2]));
  expect(recordText(after, name)).toEqual({ note, error });
});

it("a fresh reassign drops the old outcome instead of merging", () => {
  const failed = save([failedA1]);
  const fresh = recordReducer(failed, { type: "reassigned", employeeId: 4, result: resp([movedA2]), retry: false, shift: KEY });
  expect(recordRetry(fresh, KEY)).toBeNull();
  expect(recordText(fresh, name)).toEqual({ note: "Sales moved by Creator — Bea (s03) 1.", error: null });
});

it.each<[string, Partial<typeof SHIFT>, boolean]>([
  ["same shift keeps the retry", {}, true],
  ["clock-in edited drops it", { in_utc: "2026-12-01T08:30:00Z" }, false],
  ["clock-out edited drops it", { out_utc: "2026-12-01T11:00:00Z" }, false],
  ["Creator changed drops it", { account_id: "a2" }, false],
  ["Employee changed drops it", { employee_id: 8 }, false],
])("a shift edited after the reassign: %s", (_n, edit, kept) => {
  expect(recordRetry(save([failedA1]), shiftKey({ ...SHIFT, ...edit })) !== null).toBe(kept);
});

it("no window (single box): no retry offered", () => {
  const plain = recordReducer(INITIAL_RECORD,
    { type: "reassigned", employeeId: 9, result: { ...resp([failedA1]), window: undefined }, retry: false, shift: KEY });
  expect(recordRetry(plain, KEY)).toBeNull();
});

it("a delete error shows over an older reassign result; deleting clears both", () => {
  const failed = save([failedA1]);
  const deleting = recordReducer(failed, { type: "deleting" });
  expect(recordText(deleting, name)).toEqual({ note: null, error: null });
  expect(recordRetry(deleting, KEY)).toBeNull();
  const deleted = recordReducer(deleting, { type: "deleted", error: "nope" });
  expect(recordText(deleted, name).error).toBe("nope");
});

it.each<[string, Parameters<typeof recordsView>[0], ReturnType<typeof recordsView>]>([
  ["first load", { isLoading: true, isError: false, data: undefined, error: null }, { show: "loading" }],
  ["first load failed", { isLoading: false, isError: true, data: undefined, error: new Error("503") }, { show: "error", error: "503" }],
  ["loaded", { isLoading: false, isError: false, data: { records: [] }, error: null }, { show: "rows", stale: null }],
  ["refetch after a batch failed: rows stay mounted with a banner, so failed Creators and Retry survive",
    { isLoading: false, isError: true, data: { records: [] }, error: new Error("Control unavailable") },
    { show: "rows", stale: "Control unavailable" }],
])("records view: %s", (_name, query, want) => {
  expect(recordsView(query)).toEqual(want);
});
