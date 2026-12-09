import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

import * as cellFlag from "@/lib/cellFlag";
import * as cellMap from "@/lib/cellMap";
import { cellToken, ROSTER_WAIT_MS, type CellMap } from "@/lib/cellInbox";
import { fanvueRosterSettled } from "@/lib/fanvueManagerRoute";
import { fetchAccounts, type AccountsResp } from "@/lib/ownerAccounts";
import { relay } from "@/lib/relay";

const M: CellMap = {
  actor: "u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"],
  accounts: [{ account_id: "fv-a", cell: "s02", platform: "fanvue" }, { account_id: "fv-b", cell: "s03", platform: "fanvue" }],
};
const A = { id: "fv-a", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
const B = { id: "fv-b", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
const KEY = ["accounts", "u1"];

describe("a Cells roster refresh", () => {
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

  it("leaves the Fanvue roster unsettled while a Cell's stale answer stands in, until its late answer lands", async () => {
    vi.useFakeTimers();
    vi.spyOn(cellFlag, "cellMode").mockReturnValue(true);
    vi.spyOn(cellMap, "loadCellMap").mockResolvedValue(M);
    vi.spyOn(cellMap, "cellScopeToken").mockReturnValue(cellToken(M));
    let late!: (r: AccountsResp) => void;
    let refreshing = false;
    vi.spyOn(relay, "get").mockImplementation(((_path: string, opts?: { cellId?: string }) => {
      if (opts?.cellId === "s02") return Promise.resolve({ accounts: [A], active_account_id: null });
      if (!refreshing) return Promise.resolve({ accounts: [], active_account_id: null });
      return new Promise<AccountsResp>((resolve) => { late = resolve; });
    }) as never);
    const qc = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });
    const read = () => qc.fetchQuery({ queryKey: KEY, queryFn: fetchAccounts, staleTime: 0 });
    const roster = () => qc.getQueryData<AccountsResp>(KEY);

    await read();
    expect(fanvueRosterSettled(roster())).toBe(true);

    refreshing = true;
    const second = read();
    await vi.advanceTimersByTimeAsync(ROSTER_WAIT_MS);
    await second;
    expect(roster()?.accounts.find((a) => a.id === "fv-b")).toMatchObject({ proxy_down: true });
    expect(roster()?.accounts.find((a) => a.id === "fv-b")?.rosterPending).toBeUndefined();
    expect(fanvueRosterSettled(roster())).toBe(false);

    late({ accounts: [B], active_account_id: null });
    await vi.advanceTimersByTimeAsync(0);
    expect(roster()?.accounts.find((a) => a.id === "fv-b")).toMatchObject({ has_session: true });
    expect(fanvueRosterSettled(roster())).toBe(true);
  });
});
