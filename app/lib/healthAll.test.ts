import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { fetchHealthAll, mergeCellHealth, type HealthAllResp } from "@/lib/healthAll";

const row = (account_id: string, ok = true) => ({ account_id, ok });
const yes = (accounts: HealthAllResp["accounts"]): PromiseSettledResult<HealthAllResp> =>
  ({ status: "fulfilled", value: { ok: accounts.every((a) => a.ok), accounts } });
const no = (reason: unknown = new Error("down")): PromiseSettledResult<HealthAllResp> => ({ status: "rejected", reason });

describe("mergeCellHealth", () => {
  const groups = [["s02", ["1", "2"]], ["s03", ["3"]]] as const;
  it.each([
    ["every Cell answers", [yes([row("1"), row("2")]), yes([row("3")])], true, ["1", "2", "3"]],
    ["a row the Cell does not own is dropped", [yes([row("1"), row("3", false)]), yes([row("3")])], true, ["1", "3"]],
    ["a down session makes ok false", [yes([row("1", false)]), yes([row("3")])], false, ["1", "3"]],
    ["a failed Cell leaves its Creators out", [yes([row("1"), row("2")]), no()], false, ["1", "2"]],
  ] as const)("%s", (_, answers, ok, ids) => {
    const got = mergeCellHealth(groups, answers);
    expect(got.ok).toBe(ok);
    expect(got.accounts.map((a) => a.account_id)).toEqual(ids);
  });
  it("throws when no Cell answers", () => {
    const err = new Error("all down");
    expect(() => mergeCellHealth(groups, [no(err), no()])).toThrow(err);
  });
  it("no placed Creator is an empty answer", () => {
    expect(mergeCellHealth([], [])).toEqual({ ok: false, accounts: [] });
  });
});

describe("fetchHealthAll", () => {
  let meta: HTMLMetaElement | null = null;
  const calls: { url: string; cell: string | null }[] = [];
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

  beforeEach(() => {
    calls.length = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      const url = String(input);
      const cell = new Headers(init?.headers).get("X-Cell-Id");
      calls.push({ url, cell });
      if (url.startsWith("/auth/actor")) return json({ ok: true });
      if (url.startsWith("/auth/cells")) {
        return json({ actor: "u", grant_gen: 1, placement_gen: 1, cells: ["s01", "s02", "s03"], control: "s01",
          accounts: [{ platform: "onlyfans", account_id: "1", cell: "s02" }, { platform: "onlyfans", account_id: "3", cell: "s03" }] });
      }
      if (cell === "s02") return json({ ok: true, accounts: [row("1"), row("3", false)] });
      if (cell === "s03") return json({ ok: true, accounts: [row("3")] });
      return json({ ok: false, accounts: [] });
    }));
  });
  afterEach(() => {
    meta?.remove();
    meta = null;
    resetCellFlagForTests();
    forgetCellMap();
    vi.unstubAllGlobals();
  });

  it("asks only the app's relay with cell mode off", async () => {
    expect(await fetchHealthAll()).toEqual({ ok: false, accounts: [] });
    expect(calls.map((c) => [c.url, c.cell])).toEqual([["/health?all_accounts=1", null]]);
  });

  it("asks each Cell that holds a Creator and keeps the rows it owns", async () => {
    meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.append(meta);
    resetCellFlagForTests();
    const got = await fetchHealthAll();
    expect(got).toEqual({ ok: true, accounts: [row("1"), row("3")] });
    const asks = calls.filter((c) => c.url.startsWith("/health"));
    expect(asks.map((c) => c.cell).sort()).toEqual(["s02", "s03"]);
  });
});
