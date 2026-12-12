import { describe, expect, it } from "vitest";

import { missingCells, relaysOf, type RelayPart } from "@/lib/cellRelays";
import {
  auditAcross, mergeAudit, mergeAutomations, mergeErrors, mergeGrants, mergeKeyStatus, mergeRuns, partsOf, settleAll,
} from "@/lib/relayParts";

const ok = <T,>(cell: string | null, value: T, control = cell === "s01"): RelayPart<T> =>
  ({ cell, control, ok: true, value });
const down = (cell: string, error: unknown = new Error(`${cell} down`)): RelayPart<never> =>
  ({ cell, control: cell === "s01", ok: false, error });

describe("relaysOf", () => {
  it.each([
    [{ control: "s01", cells: ["s02", "s03"] }, ["s01", "s02", "s03"]],
    [{ control: "s01", cells: ["s01", "s02"] }, ["s01", "s02"]],
    [{ control: null, cells: ["s02"] }, ["s02"]],
  ])("%j -> %j", (m, want) => {
    expect(relaysOf(m as never)).toEqual(want);
  });
});

describe("settleAll and missingCells", () => {
  it("passes when every Relay answered", () => {
    expect(() => settleAll([ok("s01", 1), ok("s02", 1)])).not.toThrow();
  });
  it("names the Cells that did not save", () => {
    expect(() => settleAll([ok("s01", 1), down("s02"), down("s03")])).toThrow("Not saved on s02, s03: try again");
  });
  it("rethrows the first error when nothing answered", () => {
    const e = new Error("relay 401");
    expect(() => settleAll([down("s01", e), down("s02")])).toThrow(e);
  });
  it("env unset: one unnamed part is never missing", () => {
    expect(missingCells([ok(null, 1, true)])).toEqual([]);
  });
});

const err = (id: number, occurred_at: string) => ({ id, occurred_at });

describe("mergeErrors", () => {
  it("env unset: one part keeps the Relay's order and is tagged with no Cell", () => {
    const value = { count: 2, since_hours: 24, list: [err(1, "2026-11-30T01"), err(2, "2026-11-30T02")] };
    expect(mergeErrors([ok(null, value, true)])).toEqual({
      value: { ...value, list: value.list.map((r) => ({ ...r, cell: null })) }, missing: [],
    });
  });
  it("sums counts, tags rows newest first and marks a down Cell missing", () => {
    const got = mergeErrors([
      ok("s01", { count: 1, since_hours: 24, list: [err(7, "2026-11-30T01")] }),
      ok("s02", { count: 3, since_hours: 24, list: [err(7, "2026-11-30T03"), err(8, "2026-11-30T02")] }),
      down("s03"),
    ]);
    expect(got.value.count).toBe(4);
    expect(got.value.list.map((r) => `${r.cell}:${r.id}`)).toEqual(["s02:7", "s02:8", "s01:7"]);
    expect(got.missing).toEqual(["s03"]);
  });
});

describe("mergeAutomations and mergeRuns", () => {
  it("tags accounts by Cell and sums mismatches", () => {
    const got = mergeAutomations([
      ok("s01", { accounts: [{ account_id: "1" }], mismatch_count: 1 }),
      ok("s02", { accounts: [{ account_id: "2" }], mismatch_count: 2 }),
    ]);
    expect(got.value).toEqual({
      accounts: [{ account_id: "1", cell: "s01" }, { account_id: "2", cell: "s02" }], mismatch_count: 3,
    });
  });
  it("orders runs and jobs newest first across Cells, nulls last", () => {
    const got = mergeRuns([
      ok("s01", { runs: [{ id: 1, started_at: "2026-11-30T01" }], jobs: [{ id: 1, run_at: null as string | null }] }),
      ok("s02", { runs: [{ id: 2, started_at: "2026-11-30T02" }], jobs: [{ id: 2, run_at: "2026-11-30T05" }] }),
      down("s03"),
    ]);
    expect(got.value.runs.map((r) => r.cell)).toEqual(["s02", "s01"]);
    expect(got.value.jobs.map((j) => j.cell)).toEqual(["s02", "s01"]);
    expect(got.missing).toEqual(["s03"]);
  });
});

describe("partsOf", () => {
  it("keeps one answer per Relay with its control flag", () => {
    expect(partsOf([ok("s01", "a"), ok("s02", "b"), down("s03")])).toEqual({
      value: [{ cell: "s01", control: true, value: "a" }, { cell: "s02", control: false, value: "b" }],
      missing: ["s03"],
    });
  });
});

describe("audit across Cells", () => {
  it.each([
    ["kind=x", 0, 50, "kind=x&offset=0&limit=50"],
    ["kind=x&offset=100&limit=50", 100, 50, "kind=x&offset=0&limit=150"],
    ["", 480, 50, "offset=0&limit=500"],
  ])("%s at offset %d -> %s", (q, offset, page, want) => {
    expect(auditAcross(q, offset, page)).toBe(want);
  });
  it("merges newest first, then slices the page", () => {
    const a = (id: number, at: string | null) => ({ id, at });
    const got = mergeAudit([
      ok("s01", { actions: [a(1, "2026-11-30T04"), a(2, "2026-11-30T01")], limit: 4, offset: 0 }),
      ok("s02", { actions: [a(3, "2026-11-30T03"), a(4, "2026-11-30T02")], limit: 4, offset: 0 }),
    ], 2, 2);
    expect(got.value).toEqual({ actions: [{ ...a(4, "2026-11-30T02"), cell: "s02" }, { ...a(2, "2026-11-30T01"), cell: "s01" }],
      limit: 2, offset: 2 });
  });
});

const ks = (user_id: string, username: string, accounts: number, live: number, blocked: number) =>
  ({ user_id, username, accounts, live_accounts: live, blocked_accounts: blocked });

describe("mergeKeyStatus", () => {
  it("one answering Relay is returned as is", () => {
    const value = { agencies: [ks("1", "b", 0, 0, 0), ks("2", "a", 3, 3, 0)] };
    expect(mergeKeyStatus([ok(null, value, true)]).value).toBe(value);
  });
  it("sums Creators per user across Cells and sorts like the Relay", () => {
    const got = mergeKeyStatus([
      ok("s01", { agencies: [ks("1", "Zed", 0, 0, 0), ks("2", "amy", 0, 0, 0), ks("3", "Bo", 0, 0, 0)] }),
      ok("s02", { agencies: [ks("1", "Zed", 2, 1, 1), ks("3", "Bo", 1, 1, 0)] }),
      ok("s03", { agencies: [ks("1", "Zed", 1, 1, 0)] }),
      down("s04"),
    ]);
    expect(got.value.agencies).toEqual([ks("1", "Zed", 3, 2, 1), ks("3", "Bo", 1, 1, 0), ks("2", "amy", 0, 0, 0)]);
    expect(got.missing).toEqual(["s04"]);
  });
});

describe("mergeGrants", () => {
  const g = (account_id: string, nickname: string | null) => ({ account_id, nickname });
  it("a Creator granted on any Cell is granted, never also available", () => {
    const got = mergeGrants([
      ok("s01", { granted: [], available: [] }),
      ok("s02", { granted: [g("2", "bea")], available: [g("3", null), g("1", "Ann")] }),
      ok("s03", { granted: [g("1", "Ann")], available: [g("2", "bea")] }),
    ]);
    expect(got.value).toEqual({ granted: [g("1", "Ann"), g("2", "bea")], available: [g("3", null)] });
  });
});
