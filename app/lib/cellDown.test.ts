import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { askCells, cellIsDown, eachCell, forgetCellMap, loadCellMap, onCellsUp, retryDownCells, useDownCells } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { acrossCells } from "./cellStats";
import { relay, RelayError } from "./relay";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "fansly", account_id: "10", cell: "s03" },
    { platform: "onlyfans", account_id: "30", cell: "s03" },
  ],
};
const gone = () => new RelayError(502, null, "HTTP 502");

let meta: HTMLMetaElement;
beforeEach(() => {
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
});
afterEach(() => { meta.remove(); resetCellFlagForTests(); forgetCellMap(); vi.restoreAllMocks(); vi.useRealTimers(); });

function cells(down: Set<string>, rows: (cell: string) => unknown = (c) => ({ rows: [c] })) {
  return vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
    if (path === "/auth/cells") return MAP;
    if (ctx?.cellId && down.has(ctx.cellId)) throw gone();
    return rows(ctx?.cellId ?? "");
  }) as typeof relay.get);
}
const merge = (parts: { rows: string[] }[]) => ({ rows: parts.flatMap((p) => p.rows) });

describe("cellIsDown", () => {
  it.each([
    ["edge 502", gone(), true],
    ["edge 504", new RelayError(504, null), true],
    ["OF upstream 502 through a live Relay", new RelayError(502, { detail: { upstream_status: 500 } }), false],
    ["403 refusal", new RelayError(403, null), false],
    ["500 bug", new RelayError(500, null), false],
    ["network failure", new TypeError("Failed to fetch"), true],
    ["deadline", Object.assign(new Error("t"), { name: "TimeoutError" }), true],
    ["caller abort", Object.assign(new Error("a"), { name: "AbortError" }), false],
  ])("%s -> %s", (_n, e, want) => {
    expect(cellIsDown(e)).toBe(want);
  });
});

describe("down Cell rule in the fan-out helper", () => {
  it("exclude: answered Cells merge, the down Cell's Creators (platform, id) are listed", async () => {
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    const got = await act(() => acrossCells("/admin/proxies", merge, undefined, { exclude: true }));
    expect(got).toEqual({ rows: ["s02"] });
    expect(hook.result.current).toEqual([{ cell: "s03", accounts: [MAP.accounts[1], MAP.accounts[2]] }]);
  });

  it("default stays strict: a down Cell fails the read but is still listed", async () => {
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => expect(acrossCells("/admin/stats/revenue", merge)).rejects.toThrow("HTTP 502"));
    expect(hook.result.current.map((d) => d.cell)).toEqual(["s03"]);
  });

  it("exclude: every Cell down still fails; a 4xx is a refusal, not a down Cell", async () => {
    cells(new Set(["s02", "s03"]));
    await expect(eachCell((c) => relay.get(`/x`, { cellId: c }), { exclude: true })).rejects.toThrow("HTTP 502");
    vi.restoreAllMocks();
    forgetCellMap();
    vi.spyOn(relay, "get").mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return MAP;
      if (ctx?.cellId === "s03") throw new RelayError(403, null, "forbidden");
      return { rows: ["s02"] };
    }) as typeof relay.get);
    const hook = renderHook(() => useDownCells());
    await act(() => expect(acrossCells("/x", merge, undefined, { exclude: true })).rejects.toThrow("forbidden"));
    expect(hook.result.current).toEqual([]);
  });

  it("an inbox / roster answer from that Cell clears it", async () => {
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, undefined, { exclude: true }));
    expect(hook.result.current).toHaveLength(1);
    await act(async () => { await askCells(await loadCellMap(), ["30"], undefined, async () => ({ value: 1, partial: [] })); });
    expect(hook.result.current).toEqual([]);
  });

  it("a probe brings a restarted Cell back on its own, then tells listeners once", async () => {
    vi.useFakeTimers();
    const down = new Set(["s03"]);
    const get = cells(down);
    const up = vi.fn();
    const off = onCellsUp(up);
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, undefined, { exclude: true }));
    const probes = () => get.mock.calls.filter(([p]) => p === "/admin/automation-kinds").map(([, c]) => c?.cellId);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(probes()).toEqual(["s03"]);
    expect(hook.result.current).toHaveLength(1);
    down.clear();
    await act(() => vi.advanceTimersByTimeAsync(19_999));
    expect(probes()).toEqual(["s03"]);
    await act(() => vi.advanceTimersByTimeAsync(1));
    expect(probes()).toEqual(["s03", "s03"]);
    expect(hook.result.current).toEqual([]);
    expect(up).toHaveBeenCalledTimes(1);
    off();
  });

  it("Retry probes now", async () => {
    const down = new Set(["s03"]);
    cells(down);
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, undefined, { exclude: true }));
    down.clear();
    await act(async () => { retryDownCells(); await new Promise((r) => setTimeout(r, 0)); });
    expect(hook.result.current).toEqual([]);
  });
});
