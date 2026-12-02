import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { askCells, cellIsDown, eachCell, eachCellSettled, forgetCellMap, loadCellMap, onCellsUp, retryDownCells, useDownCells } from "./cellMap";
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
    ["TypeError in app code", new TypeError("Cannot read properties of undefined"), false],
    ["JSON parse failure", new SyntaxError("invalid JSON"), false],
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
    const got = await act(() => acrossCells("/admin/proxies", merge, { exclude: true }));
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
    await act(() => expect(acrossCells("/x", merge, { exclude: true })).rejects.toThrow("forbidden"));
    expect(hook.result.current).toEqual([]);
  });

  it("an inbox / roster answer from that Cell clears it", async () => {
    cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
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
    await act(() => acrossCells("/x", merge, { exclude: true }));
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

  it("failed health reads preserve down state and distinguish other failures", async () => {
    const get = cells(new Set(["s03"]));
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    get.mockImplementation((async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") return MAP;
      throw new RelayError(ctx?.cellId === "s03" ? 502 : 403, null);
    }) as typeof relay.get);
    const got = await act(() => eachCellSettled((cellId) => relay.get("/health", { cellId })));
    expect(got).toMatchObject([{ cell: "s02", ok: false, down: false }, { cell: "s03", ok: false, down: true }]);
    expect(hook.result.current.map(({ cell }) => cell)).toEqual(["s03"]);
  });

  it("roster paint timeout excludes a slow Cell without marking it down", async () => {
    cells(new Set());
    const hook = renderHook(() => useDownCells());
    const read = (cell: string, signal?: AbortSignal) =>
      cell === "s02" ? Promise.resolve(cell) : new Promise<string>((_, reject) => {
        signal?.addEventListener("abort", () => reject(signal.reason));
      });
    const got = await act(() => eachCell(read, { exclude: true }));
    expect(got).toEqual(["s02"]);
    expect(hook.result.current).toEqual([]);
  });

  it("the paint cutoff never marks a slow Cell down or fires recovery", async () => {
    vi.useFakeTimers();
    cells(new Set());
    const m = await loadCellMap();
    const hook = renderHook(() => useDownCells());
    const up = vi.fn();
    const off = onCellsUp(up);
    const late = vi.fn();
    const read = askCells(m, ["30"], undefined, async () => {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      return { value: 1, partial: [] };
    }, { greyAfterMs: 1000, onLate: late });
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(await read).toEqual([]);
    expect(hook.result.current).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(late).toHaveBeenCalledOnce();
    expect(up).not.toHaveBeenCalled();
    off();
  });

  it("Retry probes now", async () => {
    const down = new Set(["s03"]);
    cells(down);
    const hook = renderHook(() => useDownCells());
    await act(() => acrossCells("/x", merge, { exclude: true }));
    down.clear();
    await act(async () => { retryDownCells(); await new Promise((r) => setTimeout(r, 0)); });
    expect(hook.result.current).toEqual([]);
  });
});
