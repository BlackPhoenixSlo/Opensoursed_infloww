import { afterEach, describe, expect, it, vi } from "vitest";

import { appliedQuery } from "./appliedSettings";
import { resetCellFlagForTests } from "./cellFlag";
import { forgetCellMap } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { relay } from "./relay";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }],
};

afterEach(() => {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  vi.restoreAllMocks();
});

describe("applied settings read", () => {
  it.each([
    ["env unset, all Creators", false, null, { accountId: null }],
    ["env unset, one Creator", false, "10", { accountId: "10" }],
    ["Cell mode, all Creators: the Control Cell answers", true, null, { cellId: "s01" }],
    ["Cell mode, one Creator: routed by the Creator", true, "10", { accountId: "10" }],
  ])("%s", async (_name, cells, accountId, ctx) => {
    if (cells) {
      const meta = document.createElement("meta");
      meta.name = "oi-cells";
      document.head.appendChild(meta);
    }
    resetCellFlagForTests();
    const get = vi.spyOn(relay, "get").mockImplementation(((path: string) =>
      Promise.resolve(path === "/auth/cells" ? MAP : {})) as typeof relay.get);
    await appliedQuery("u1", accountId).queryFn();
    expect(get.mock.calls.filter(([p]) => p === "/admin/settings/applied")).toEqual([["/admin/settings/applied", ctx]]);
  });
});
