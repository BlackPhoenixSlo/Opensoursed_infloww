import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import type { CellMap } from "@/lib/cellInbox";

const state = vi.hoisted(() => ({
  cells: true,
  map: null as CellMap | null,
  relayGet: vi.fn(),
  noteCellLive: vi.fn(),
}));

vi.mock("@/lib/cellFlag", () => ({
  cellMode: () => state.cells,
}));

vi.mock("@/lib/cellMap", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/cellMap")>();
  return {
    ...actual,
    loadCellMap: vi.fn(async () => state.map!),
    currentCellMap: vi.fn(() => state.map),
    noteCellLive: state.noteCellLive,
    eachCellSettled: vi.fn(async (read: (cell: string, signal?: AbortSignal) => Promise<ChatterFlatAccountDTO[]>) => {
      const cells = [...new Set(state.map!.accounts.map((a) => a.cell))].sort((a, b) => a.localeCompare(b));
      return Promise.all(cells.map(async (cell) => {
        try {
          return { cell, ok: true as const, value: await read(cell, undefined) };
        } catch (error) {
          const rErr = error as { status?: number; name?: string };
          const late = rErr?.name === "TimeoutError";
          const down = error instanceof TypeError || (typeof rErr?.status === "number" && rErr.status >= 502 && rErr.status <= 504);
          return { cell, ok: false as const, down, late, error };
        }
      }));
    }),
  };
});

vi.mock("@/lib/relay", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...actual,
    relay: {
      ...actual.relay,
      get: state.relayGet,
    },
  };
});

import { chatterAccountsQuery, chatterSeedRows } from "@/lib/chatterAccounts";
import { loadCellMap } from "@/lib/cellMap";
import { RelayError } from "@/lib/relay";

function dto(overrides: Partial<ChatterFlatAccountDTO> & { account_id: string }): ChatterFlatAccountDTO {
  return {
    nickname: `Model ${overrides.account_id}`,
    color: null,
    owner_id: "owner-1",
    owner_username: "agency_a",
    in_reports: true,
    is_active: true,
    platform: "onlyfans",
    role: null,
    session_dead_at: null,
    session_dead_reason: null,
    freshness: undefined,
    ...overrides,
  };
}

function fakeClient(prior?: ChatterFlatAccountDTO[]) {
  return {
    getQueryState: () => ({ isInvalidated: false }),
    getQueryData: () => prior,
  };
}

describe("chatterAccountsQuery in Cell mode", () => {
  beforeEach(() => {
    state.cells = true;
    state.relayGet.mockReset();
    state.noteCellLive.mockReset();
    vi.mocked(loadCellMap).mockClear();
    state.map = {
      actor: "chatter:c1",
      grant_gen: 3,
      placement_gen: 1,
      cells: ["s02", "s03"],
      control: "s01",
      accounts: [
        { platform: "onlyfans", account_id: "100", cell: "s02" },
        { platform: "fansly", account_id: "200", cell: "s03" },
        { platform: "onlyfans", account_id: "300", cell: "s03" },
      ],
    };
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("uses single Control fetch in Box mode without loading CellMap", async () => {
    state.cells = false;
    const expected = [dto({ account_id: "100" })];
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(expected), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient() });
    expect(rows).toEqual(expected);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(loadCellMap).not.toHaveBeenCalled();
    expect(state.relayGet).not.toHaveBeenCalled();
  });

  it("fans out per Cell and preserves health, deactivated, platform, watcher, and freshness fields sorted", async () => {
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") {
        return [
          dto({
            account_id: "100",
            nickname: "Zed",
            owner_username: "alpha",
            session_dead_at: "2026-12-15T10:00:00Z",
            session_dead_reason: "wrong_user",
            is_active: false,
            in_reports: false,
            freshness: { account_id: "100", boot: 1, seq: 2, now: 3, at: 3, cycle_s: 120, live: "up", live_since: null, values: {} },
          }),
        ];
      }
      if (ctx?.cellId === "s03") {
        return [
          dto({ account_id: "200", nickname: "Amy", owner_username: "alpha", platform: "fansly", role: "watcher", in_reports: false }),
          dto({ account_id: "300", nickname: "Bea", owner_username: "beta" }),
        ];
      }
      throw new Error(`unexpected cell ${ctx?.cellId}`);
    });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient() });
    expect(state.relayGet.mock.calls.map((c) => c[1]?.cellId)).toEqual(["s02", "s03"]);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(rows.map((r) => r.account_id)).toEqual(["200", "100", "300"]);
    expect(rows[0]).toMatchObject({ platform: "fansly", role: "watcher" });
    expect(rows[1]).toMatchObject({ session_dead_reason: "wrong_user", is_active: false });
    expect(rows[1].freshness?.cycle_s).toBe(120);
  });

  it("filters each Cell response to its placed accounts to stay safe across rolling deploys", async () => {
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") {
        return [dto({ account_id: "100" }), dto({ account_id: "200", platform: "onlyfans" })];
      }
      if (ctx?.cellId === "s03") {
        return [dto({ account_id: "200", platform: "fansly", role: "watcher" }), dto({ account_id: "300" })];
      }
      return [];
    });

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient() });
    expect(rows.map((r) => r.account_id)).toEqual(["100", "200", "300"]);
    expect(rows.find((r) => r.account_id === "200")).toMatchObject({ platform: "fansly", role: "watcher" });
  });

  it("keeps prior cached rows for a down Cell on warm refresh without hitting Control", async () => {
    const prior = [
      dto({ account_id: "100", nickname: "Old100" }),
      dto({ account_id: "200", nickname: "Prior200", platform: "fansly", role: "watcher" }),
      dto({ account_id: "300", nickname: "Prior300", session_dead_reason: "otp_required" }),
    ];
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", nickname: "Live100" })];
      throw new RelayError(503, "down");
    });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(prior) });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(rows.find((r) => r.account_id === "100")?.nickname).toBe("Live100");
    expect(rows.find((r) => r.account_id === "200")?.platform).toBe("fansly");
    expect(rows.find((r) => r.account_id === "300")?.session_dead_reason).toBe("otp_required");
  });

  it("falls back to Control on cold boot for a failed Cell and patches platform from CellMap", async () => {
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", nickname: "Live100" })];
      throw new RelayError(503, "down");
    });
    const controlRows = [
      dto({ account_id: "100", nickname: "ControlStale100" }),
      dto({ account_id: "200", nickname: "Control200", platform: "onlyfans" }),
      dto({ account_id: "300", nickname: "Control300" }),
    ];
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(controlRows), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(undefined) });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(rows.find((r) => r.account_id === "100")?.nickname).toBe("Live100");
    expect(rows.find((r) => r.account_id === "200")?.platform).toBe("fansly");
    expect(rows.find((r) => r.account_id === "300")?.nickname).toBe("Control300");
  });

  it("rethrows 401/403 from a Cell immediately without masking with prior cache or Control", async () => {
    const prior = [dto({ account_id: "100" }), dto({ account_id: "200" }), dto({ account_id: "300" })];
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100" })];
      throw new RelayError(403, { detail: "revoked" });
    });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(chatterAccountsQuery.queryFn({ client: fakeClient(prior) })).rejects.toMatchObject({ status: 403 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not resurrect a revoked account from prior cache when its healthy Cell returns []", async () => {
    const prior = [
      dto({ account_id: "100" }),
      dto({ account_id: "200" }),
      dto({ account_id: "300" }),
    ];
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100" })];
      if (ctx?.cellId === "s03") return [];
      return [];
    });

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(prior) });
    expect(rows.map((r) => r.account_id)).toEqual(["100"]);
  });

  it("throws when all Cells fail on cold boot and Control fallback also fails", async () => {
    state.relayGet.mockRejectedValue(new RelayError(503, "down"));
    vi.stubGlobal("fetch", vi.fn(async () => new Response("err", { status: 503 })));

    await expect(chatterAccountsQuery.queryFn({ client: fakeClient(undefined) })).rejects.toThrow();
  });

  it("throws when all Cells fail with warm prior cache so React Query keeps prior data and marks errored", async () => {
    const prior = [dto({ account_id: "100" })];
    state.relayGet.mockRejectedValue(new RelayError(503, "down"));
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(chatterAccountsQuery.queryFn({ client: fakeClient(prior) })).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("prunes revoked accounts from prior cache even when all remaining Cells fail", async () => {
    const prior = [dto({ account_id: "100" }), dto({ account_id: "999", nickname: "Revoked" })];
    state.map = {
      ...state.map!,
      accounts: [{ platform: "onlyfans", account_id: "100", cell: "s02" }],
    };
    state.relayGet.mockRejectedValue(new RelayError(503, "down"));
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(prior) });
    expect(rows.map((r) => r.account_id)).toEqual(["100"]);
    expect(rows[0].cell_stale).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("marks fallback rows cell_stale, excludes them from chatterSeedRows, and notes timed-out Cells down", async () => {
    const liveFresh = { account_id: "100", boot: 1, seq: 2, now: 3, at: 3, cycle_s: 120, live: "up" as const, live_since: null, values: {} };
    const staleFresh = { account_id: "300", boot: 1, seq: 1, now: 1, at: 1, cycle_s: 120, live: "up" as const, live_since: null, values: {} };
    const prior = [
      dto({ account_id: "100", freshness: liveFresh }),
      dto({ account_id: "200", platform: "fansly", role: "watcher" }),
      dto({ account_id: "300", freshness: staleFresh }),
    ];
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", freshness: liveFresh })];
      const err = new Error("timeout");
      err.name = "TimeoutError";
      throw err;
    });

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(prior) });
    expect(state.noteCellLive).toHaveBeenCalledWith("s03", false);
    expect(rows.find((r) => r.account_id === "100")?.cell_stale).toBeUndefined();
    expect(rows.find((r) => r.account_id === "300")?.cell_stale).toBe(true);
    expect(chatterSeedRows(rows).map((r) => r.id)).toEqual(["100"]);
  });

  it("preserves healthy Cells live rows when Control fallback fails on partial outage", async () => {
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", nickname: "Live100" })];
      throw new RelayError(503, "down");
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("err", { status: 503 })));

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(undefined) });
    expect(rows.map((r) => r.account_id)).toEqual(["100"]);
    expect(rows[0].nickname).toBe("Live100");
    expect(rows[0].cell_stale).toBeUndefined();
    expect(rows.partial).toBe(true);
  });

  it("never reuses prior cache across different actors", async () => {
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", nickname: "C1-100" })];
      return [dto({ account_id: "200" }), dto({ account_id: "300" })];
    });
    const first = await chatterAccountsQuery.queryFn({ client: fakeClient(undefined) });

    state.map = { ...state.map!, actor: "chatter:c2" };
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", nickname: "C2-100" })];
      throw new RelayError(503, "down");
    });
    const fetchMock = vi.fn(async () => new Response(JSON.stringify([dto({ account_id: "200", nickname: "Ctl200" }), dto({ account_id: "300", nickname: "Ctl300" })]), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient(first) });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(rows.find((r) => r.account_id === "200")?.nickname).toBe("Ctl200");
    expect(rows.find((r) => r.account_id === "200")?.cell_stale).toBe(true);
    expect(rows.find((r) => r.account_id === "200")?.role_unknown).toBe(true);

    const clonedPrior = first.map((r) => ({ ...r }));
    const rowsAfterClone = await chatterAccountsQuery.queryFn({ client: fakeClient(clonedPrior) });
    expect(rowsAfterClone.find((r) => r.account_id === "200")?.nickname).toBe("Ctl200");
  });

  it("returns empty immediately when CellMap has no granted accounts", async () => {
    state.map = { ...state.map!, accounts: [] };
    const fetchMock = vi.fn(async () => new Response("err", { status: 503 }));
    vi.stubGlobal("fetch", fetchMock);
    const rows = await chatterAccountsQuery.queryFn({ client: fakeClient([dto({ account_id: "100" })]) });
    expect(rows).toEqual([]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("aborts committing a partial result if grants change while awaiting Control fallback", async () => {
    state.relayGet.mockImplementation(async (_path: string, ctx?: { cellId?: string }) => {
      if (ctx?.cellId === "s02") return [dto({ account_id: "100", nickname: "Live100" })];
      throw new RelayError(503, "down");
    });
    vi.stubGlobal("fetch", vi.fn(async () => {
      state.map = { ...state.map!, grant_gen: state.map!.grant_gen + 1, accounts: [] };
      return new Response(JSON.stringify([dto({ account_id: "200" })]), { status: 200 });
    }));
    await expect(chatterAccountsQuery.queryFn({ client: fakeClient(undefined) }))
      .rejects.toThrow("Cell map changed during read");
  });

  it("structuralSharing preserves reference identity on equal refetches and tracks .partial transitions", () => {
    const a = [dto({ account_id: "100" })];
    const b = [dto({ account_id: "100" })];
    expect(chatterAccountsQuery.structuralSharing(a, b)).toBe(a);

    const partialNext = Object.defineProperty([dto({ account_id: "100" })], "partial", { value: true, enumerable: false });
    const transitioned = chatterAccountsQuery.structuralSharing(a, partialNext) as typeof a & { partial?: boolean };
    expect(transitioned).not.toBe(a);
    expect(transitioned.partial).toBe(true);

    const partialSame = Object.defineProperty([dto({ account_id: "100" })], "partial", { value: true, enumerable: false });
    expect(chatterAccountsQuery.structuralSharing(transitioned, partialSame)).toBe(transitioned);

    const recovered = chatterAccountsQuery.structuralSharing(transitioned, [dto({ account_id: "100" })]) as typeof a & { partial?: boolean };
    expect(recovered).not.toBe(transitioned);
    expect(recovered.partial).toBeUndefined();
  });
});
