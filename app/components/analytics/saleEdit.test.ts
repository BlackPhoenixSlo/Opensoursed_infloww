import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";
import { INITIAL_SALE_EDIT, saleEditReducer, saleError, saleWrite, type SaleEditAction } from "./saleEdit";

describe("saleEditReducer + saleError", () => {
  const failed = (error: unknown): SaleEditAction => ({ type: "failed", error, accountId: "a1", write: { employeeId: 9, attributed: null } });
  const UNCONFIRMED = "Unconfirmed: Cell error, the move may have applied. Retry is safe.";
  it.each<[string, SaleEditAction[], string | null, boolean, boolean]>([
    ["a stale view is a safe refresh hint", [failed(new RelayError(409, { detail: "Sale changed since — refresh" }))],
      "Not moved: Sale changed since — refresh.", true, false],
    ["a stale view after a lost answer stays final, no retry",
      [failed(new RelayError(504, { detail: "gateway" })), failed(new RelayError(409, { detail: "Sale changed since — refresh" }))],
      "Unconfirmed: Sale changed since — refresh; the earlier move may have applied.", true, false],
    ["a detail carrying ids never reaches the screen", [failed(new RelayError(403, { detail: { tx: 1234567, account_id: "3000001" } }))],
      "Not moved: not allowed for this login.", true, false],
    ["a lost answer is unconfirmed", [failed(new RelayError(504, { detail: "gateway" }))], UNCONFIRMED, true, true],
    ["a refusal after a lost answer stays unconfirmed, shows the refusal, offers no retry",
      [failed(new RelayError(504, { detail: "gateway" })), failed(new RelayError(403, null))],
      "Unconfirmed: not allowed for this login; the earlier move may have applied.", true, false],
    ["a 429 after a lost answer stays a safe retry", [failed(new RelayError(504, { detail: "gateway" })), failed(new RelayError(429, null))],
      "Unconfirmed: too many requests, retry in a minute; the earlier move may have applied. Retry is safe.", true, true],
    ["reopening keeps an unconfirmed write", [failed(new RelayError(504, null)), { type: "cancel" }, { type: "open" }],
      "Unconfirmed: Cell did not answer, the move may have applied. Retry is safe.", true, true],
    ["reopening drops a plain refusal", [failed(new RelayError(403, null)), { type: "cancel" }, { type: "open" }], null, true, false],
    ["a save closes and clears", [failed(new RelayError(504, null)), { type: "saved" }], null, false, false],
  ])("%s", (_n, actions, error, open, held) => {
    const state = actions.reduce(saleEditReducer, saleEditReducer(INITIAL_SALE_EDIT, { type: "open" }));
    expect(saleError(state)).toBe(error);
    expect(state.open).toBe(open);
    expect(state.held !== null).toBe(held);
  });
});

describe("saleWrite", () => {
  const lost = saleEditReducer(INITIAL_SALE_EDIT, { type: "failed", error: new RelayError(504, null), accountId: "a1", write: { employeeId: 9, attributed: 4 } });
  it.each<[string, typeof INITIAL_SALE_EDIT, number, { employeeId: number; attributed: number | null }]>([
    ["a fresh edit expects what the row shows", INITIAL_SALE_EDIT, 9, { employeeId: 9, attributed: 7 }],
    ["a retry to the same Employee expects what the lost write saw", lost, 9, { employeeId: 9, attributed: 4 }],
    ["a different Employee starts a fresh write", lost, 8, { employeeId: 8, attributed: 7 }],
  ])("%s", (_n, state, employeeId, want) => {
    expect(saleWrite(state, employeeId, 7)).toEqual(want);
  });
});
