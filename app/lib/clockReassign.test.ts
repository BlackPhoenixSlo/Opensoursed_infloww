import { describe, expect, it } from "vitest";

import type { CellMap } from "./cellInbox";
import {
  failedAccounts, reassignResult, mergeCellAnswers, mergeOutcomes, reconcileAsked, windowPosts, type CellAnswer, type SalesWindow,
} from "./clockReassign";
import { RelayError } from "./relay";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "a1", cell: "s02" }, { platform: "onlyfans", account_id: "a2", cell: "s03" }],
};
const span = (account_id: string, from = "f", to = "t") => ({ account_id, from, to });

describe("windowPosts", () => {
  it.each<[string, SalesWindow, string[]]>([
    ["one post per Creator, sorted by Cell", { clock_event_id: 1, employee_id: 5, clock: [], spans: [span("a2"), span("a1"), span("a2", "g")] },
      ["s02:a1:1", "s03:a2:2"]],
    ["no Employee: nothing to move", { clock_event_id: 1, employee_id: null, clock: [], spans: [span("a1")] }, []],
    ["a Creator outside the map is skipped", { clock_event_id: 1, employee_id: 5, clock: [], spans: [span("zz")] }, []],
  ])("%s", (_n, w, want) => {
    expect(windowPosts(w, MAP).map((p) => `${p.cell}:${p.accountId}:${p.spans.length}`)).toEqual(want);
  });
});

describe("mergeCellAnswers + reassignResult", () => {
  const ans = (updated: number): PromiseSettledResult<CellAnswer> =>
    ({ status: "fulfilled", value: { updated, tx_ids: Array.from({ length: updated }, (_, i) => i), skipped_split: 1, attributed_employee_id: 9 } });
  const posts = windowPosts({ clock_event_id: 1, employee_id: 5, clock: [], spans: [span("a1"), span("a2")] }, MAP);

  const NAMES: Record<string, string> = { a1: "Ava", a2: "Bea" };
  const name = (id: string) => NAMES[id] ?? id;
  const rejected = (reason: unknown): PromiseSettledResult<CellAnswer> => ({ status: "rejected", reason });

  it("sums every Cell and names Creators", () => {
    const r = mergeCellAnswers(posts, [ans(2), ans(3)]);
    expect(r).toMatchObject({ updated: 5, skipped_split: 2, attributed_employee_id: 9 });
    expect(reassignResult(r.skipped_split, r.cells, name).note).toContain("Ava (s02) 2, Bea (s03) 3");
  });

  it.each<[string, unknown, boolean, string]>([
    ["a 500 may have applied: unconfirmed", new RelayError(500, { detail: "boom" }), true, "Bea (s03) — unconfirmed: Cell error, the move may have applied. Retry is safe."],
    ["a bare 502 may have applied: unconfirmed", new RelayError(502, null), true, "Bea (s03) — unconfirmed: Cell did not answer, the move may have applied. Retry is safe."],
    ["a timeout may have applied: unconfirmed", Object.assign(new Error("t"), { name: "TimeoutError" }), true, "Bea (s03) — unconfirmed: Cell did not answer, the move may have applied. Retry is safe."],
    ["a 408 may have applied: unconfirmed", new RelayError(408, null), true, "Bea (s03) — unconfirmed: Cell error, the move may have applied. Retry is safe."],
    ["a 4xx did not apply: not moved", new RelayError(403, null, "Forbidden"), false, "Bea (s03) — not moved: not allowed for this login."],
    ["a plain refusal text is shown", new RelayError(400, { detail: "op must be a string of 1 to 64 characters" }), false,
      "Bea (s03) — not moved: op must be a string of 1 to 64 characters."],
    ["a 409 object detail never leaks account ids", new RelayError(409, { detail: { error: "not_owner", accounts: ["a2", "3100005"] } }, '{"error":"not_owner","accounts":["a2","3100005"]}'),
      false, "Bea (s03) — not moved: changed meanwhile, refresh and retry."],
    ["a refusal text carrying an account number is replaced", new RelayError(404, { detail: "account 3100005 not found" }), false,
      "Bea (s03) — not moved: sales not found on this Creator."],
  ])("%s", (_n, reason, unknown, error) => {
    const r = mergeCellAnswers(posts, [ans(2), rejected(reason)]);
    expect(r.updated).toBe(2);
    expect(r.cells[1]).toMatchObject({ accountId: "a2", ok: false, unknown });
    const text = reassignResult(r.skipped_split, r.cells, name);
    expect(text.error).toBe(error);
    expect(`${text.note} ${text.error}`).not.toMatch(/\ba[12]\b|3100005/);
  });

  it.each<[string, PromiseSettledResult<CellAnswer>, boolean | null]>([
    ["a 403 after a 504 stays unconfirmed", rejected(new RelayError(403, null)), true],
    ["a 500 after a 504 stays unconfirmed", rejected(new RelayError(500, null)), true],
    ["a success after a 504 is moved", ans(1), null],
  ])("mergeOutcomes: %s", (_n, retried, unknown) => {
    const first = mergeCellAnswers(posts, [ans(2), rejected(new RelayError(504, null))]).cells;
    const retry = mergeCellAnswers([posts[1]], [retried]).cells;
    const merged = mergeOutcomes(first, retry);
    expect(merged.map((c) => c.accountId)).toEqual(["a1", "a2"]);
    const a2 = merged[1];
    expect(a2.ok ? null : a2.unknown).toBe(unknown);
  });

  it.each<[string, number, string, string[]]>([
    ["a 409 after a 504: refresh, no retry", 409, "Bea (s03) — unconfirmed: changed meanwhile, refresh and retry; the earlier move may have applied.", []],
    ["a 401 after a 504: sign in, no retry", 401, "Bea (s03) — unconfirmed: signed out, sign in and retry; the earlier move may have applied.", []],
    ["a 404 after a 504 is still retried", 404,
      "Bea (s03) — unconfirmed: sales not found on this Creator; the earlier move may have applied. Retry is safe.", ["a2"]],
  ])("mergeOutcomes: %s", (_n, status, error, retry) => {
    const first = mergeCellAnswers(posts, [ans(2), rejected(new RelayError(504, null))]).cells;
    const merged = mergeOutcomes(first, mergeCellAnswers([posts[1]], [rejected(new RelayError(status, null))]).cells);
    expect(reassignResult(0, merged, name).error).toBe(error);
    expect(failedAccounts(merged)).toEqual(retry);
  });

  it.each<[string, number, unknown]>([
    ["409 not_owner", 409, { detail: { error: "not_owner" } }],
    ["409 stale_cell_gen", 409, { detail: { error: "stale_cell_gen" } }],
    ["409 cell_held", 409, { detail: { error: "cell_held", why: "carve", op: "move" } }],
    ["401 actor_stale", 401, { detail: { error: "actor_stale" } }],
  ])("a Cell-routing %s after a 504 is still retried", (_n, status, body) => {
    const first = mergeCellAnswers(posts, [ans(2), rejected(new RelayError(504, null))]).cells;
    const merged = mergeOutcomes(first, mergeCellAnswers([posts[1]], [rejected(new RelayError(status, body))]).cells);
    expect(failedAccounts(merged)).toEqual(["a2"]);
  });

  it("a 401 actor_stale does not tell the user to sign in", () => {
    const r = mergeCellAnswers(posts, [ans(2), rejected(new RelayError(401, { detail: { error: "actor_stale" } }))]);
    expect(r.cells[1]).toMatchObject({ ok: false, unknown: false, reason: "access changed on that Cell, retry" });
  });

  it("a first 403 or 409 is not offered a retry", () => {
    const r = mergeCellAnswers(posts, [rejected(new RelayError(409, null)), rejected(new RelayError(403, null))]);
    expect(failedAccounts(r.cells)).toEqual([]);
  });

  it("a known refusal after a known refusal shows the newest reason", () => {
    const first = mergeCellAnswers(posts, [ans(2), rejected(new RelayError(403, null))]).cells;
    const merged = mergeOutcomes(first, mergeCellAnswers([posts[1]], [rejected(new RelayError(429, null))]).cells);
    expect(merged[1]).toMatchObject({ ok: false, unknown: false, reason: "too many requests, retry in a minute" });
  });

  it("reconcileAsked marks an asked Creator with no answer as unconfirmed", () => {
    const cells = reconcileAsked(mergeCellAnswers([posts[0]], [ans(1)]).cells, ["a1", "a2"]);
    expect(cells[1]).toMatchObject({ accountId: "a2", ok: false, unknown: true });
    expect(failedAccounts(cells)).toEqual(["a2"]);
    expect(reconcileAsked([], undefined)).toEqual([]);
  });

  it("a Creator without a name never shows its account number", () => {
    const r = mergeCellAnswers(posts, [ans(1), rejected(new RelayError(500, { detail: "x" }))], ["999"]);
    const text = reassignResult(r.skipped_split, r.cells, (id) => (id === "a1" ? "Ava" : id));
    expect(`${text.note} ${text.error}`).not.toMatch(/a2|999/);
    expect(text.error).toContain("Unnamed Creator — not moved: Creator missing from the Cell map");
  });

  it("failedAccounts lists every Creator not confirmed moved", () => {
    const r = mergeCellAnswers(posts, [ans(2), rejected(new Error("x"))], ["zz"]);
    expect(failedAccounts(r.cells)).toEqual(["zz", "a2"]);
    expect(failedAccounts(mergeCellAnswers(posts, [ans(1), ans(1)]).cells)).toEqual([]);
  });

  it("one Cell that moved some sales and found others changed since reports both counts", () => {
    const mixed: PromiseSettledResult<CellAnswer> =
      { status: "fulfilled", value: { updated: 2, tx_ids: [4, 5, 6], skipped_split: 0, attributed_employee_id: 9, superseded: [6] } };
    const r = mergeCellAnswers(posts, [ans(1), mixed]);
    expect(r.updated).toBe(3);
    expect(r.cells[1]).toMatchObject({ accountId: "a2", ok: false, unknown: false, stale: true, superseded: [6], updated: 2 });
    expect(failedAccounts(r.cells)).toEqual([]);
    expect(reassignResult(r.skipped_split, r.cells, name)).toEqual({
      note: "1 split sale was left unchanged: shared with other employees on the shift. Sales moved by Creator — Ava (s02) 1, Bea (s03) 2.",
      error: "Bea (s03) — not moved: 1 sale changed since — refresh.",
    });
  });

  it("nothing to send: no note", () => {
    expect(reassignResult(0, mergeCellAnswers([], []).cells, name)).toEqual({ note: null, error: null });
  });
});
