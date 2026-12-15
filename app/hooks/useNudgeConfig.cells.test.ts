import { createElement, type ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import type { CellMap } from "@/lib/cellInbox";
import { forgetCellMap } from "@/lib/cellMap";
import { relay, RelayError } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";
import {
  bulkApplyAcrossCells,
  formatNudgeBulkError,
  NudgeBulkWriteError,
  useBulkApplyNudgeConfig,
} from "./useNudgeConfig";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "a1", cell: "s02" },
    { platform: "onlyfans", account_id: "a2", cell: "s02" },
    { platform: "onlyfans", account_id: "a3", cell: "s03" },
  ],
};

function cellsOn() {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.appendChild(meta);
  resetCellFlagForTests();
}

afterEach(() => {
  cleanup();
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  vi.restoreAllMocks();
});

describe("bulkApplyAcrossCells", () => {
  it("Box mode sends one bulk PUT without cellId and returns server result", async () => {
    const put = vi.spyOn(relay, "put").mockResolvedValue({
      applied: [{ account_id: "a1", rule: "updated" }, { account_id: "a3", rule: "created" }],
      count: 2,
      enabled: true,
    });
    const r = await bulkApplyAcrossCells({ account_ids: ["a1", "a3"], config: { enabled: true } });
    expect(put).toHaveBeenCalledWith("/admin/nudge-config/bulk", { account_ids: ["a1", "a3"], config: { enabled: true } });
    expect(r).toEqual({
      applied: [{ account_id: "a1", rule: "updated" }, { account_id: "a3", rule: "created" }],
      count: 2,
      enabled: true,
    });
  });

  it("Cell mode groups targets per Cell with cellId and merges applied results", async () => {
    cellsOn();
    vi.spyOn(relay, "get").mockResolvedValue(MAP);
    const put = vi.spyOn(relay, "put").mockImplementation(async (_p, body) => {
      const ids = (body as { account_ids: string[] }).account_ids;
      return { applied: ids.map((account_id) => ({ account_id, rule: "updated" as const })), count: ids.length, enabled: true };
    });

    const r = await bulkApplyAcrossCells({ account_ids: ["a1", "a3", "a2", "a1"], config: { enabled: true } });
    expect(put).toHaveBeenCalledTimes(2);
    expect(put).toHaveBeenNthCalledWith(1, "/admin/nudge-config/bulk", { account_ids: ["a1", "a2"], config: { enabled: true } }, { cellId: "s02" });
    expect(put).toHaveBeenNthCalledWith(2, "/admin/nudge-config/bulk", { account_ids: ["a3"], config: { enabled: true } }, { cellId: "s03" });
    expect(r).toEqual({
      applied: [
        { account_id: "a1", rule: "updated" },
        { account_id: "a2", rule: "updated" },
        { account_id: "a3", rule: "updated" },
      ],
      count: 3,
      enabled: true,
    });
  });

  it("partial failure throws NudgeBulkWriteError and useBulkApplyNudgeConfig still invalidates caches via onSettled", async () => {
    cellsOn();
    vi.spyOn(relay, "get").mockResolvedValue(MAP);
    vi.spyOn(relay, "put").mockImplementation(async (_p, _b, ctx) => {
      if (ctx?.cellId === "s03") throw new RelayError(502, null, "Cell down");
      return { applied: [{ account_id: "a1", rule: "updated" }], count: 1, enabled: false };
    });

    const qc = makeTestQueryClient();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    const { result } = renderHook(() => useBulkApplyNudgeConfig(), { wrapper });

    let thrown: unknown;
    await act(async () => {
      try {
        await result.current.mutateAsync({ account_ids: ["a1", "a3"], config: { enabled: false } });
      } catch (e) {
        thrown = e;
      }
    });

    expect(thrown).toBeInstanceOf(NudgeBulkWriteError);
    const err = thrown as NudgeBulkWriteError;
    expect(err.applied).toEqual([{ account_id: "a1", rule: "updated" }]);
    expect(err.count).toBe(1);
    expect(err.failed).toHaveLength(1);
    expect(err.failed[0]).toMatchObject({ cell: "s03", accounts: ["a3"], ok: false });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["nudge-config"] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["automation-rules"] });
  });

  it("unplaced account id throws NudgeBulkWriteError with cell null", async () => {
    cellsOn();
    vi.spyOn(relay, "get").mockResolvedValue(MAP);
    vi.spyOn(relay, "put").mockResolvedValue({ applied: [{ account_id: "a1", rule: "updated" }], count: 1, enabled: true });

    let thrown: unknown;
    try {
      await bulkApplyAcrossCells({ account_ids: ["a1", "stray"], config: { enabled: true } });
    } catch (e) {
      thrown = e;
    }
    expect(thrown).toBeInstanceOf(NudgeBulkWriteError);
    const err = thrown as NudgeBulkWriteError;
    expect(err.count).toBe(1);
    expect(err.failed).toMatchObject([{ cell: null, accounts: ["stray"], ok: false }]);
  });
});

describe("formatNudgeBulkError", () => {
  const names: Record<string, string> = { a1: "Nova One", a3: "Nova Three" };
  const nameOf = (id: string) => names[id];

  it("formats partial failure with creatorList and cellFailure", () => {
    const err = new NudgeBulkWriteError(
      [{ account_id: "a1", rule: "updated" }],
      [{ cell: "s03", accounts: ["a3"], ok: false, error: new RelayError(502, null) }],
      true,
    );
    expect(formatNudgeBulkError(err, nameOf)).toBe("Shared to 1 model, failed for Nova Three: Request failed (HTTP 502)");
  });

  it("formats total failure with creatorList and cellFailure", () => {
    const err = new NudgeBulkWriteError(
      [],
      [
        { cell: "s02", accounts: ["a1"], ok: false, error: new RelayError(502, null) },
        { cell: null, accounts: ["missing"], ok: false, error: new Error("not placed on any Cell") },
      ],
      false,
    );
    expect(formatNudgeBulkError(err, nameOf)).toBe(
      "Failed: Nova One: Request failed (HTTP 502); 1 Creator: No Cell placement",
    );
  });
});
