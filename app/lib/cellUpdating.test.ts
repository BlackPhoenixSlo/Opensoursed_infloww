import { afterEach, describe, expect, it, vi } from "vitest";

import {
  bannerOn, CELLS_OK, cellReadiness, cellUpdatingReducer, cellVerdict, chipAccounts, shownDown,
  type CellUpdating, type CellUpdatingAction, type CellVerdict,
} from "./cellUpdating";

const ACCOUNTS = [
  { platform: "onlyfans", account_id: "10", cell: "s02" },
  { platform: "fansly", account_id: "10", cell: "s03" },
  { platform: "onlyfans", account_id: "30", cell: "s03" },
];
const run = (actions: CellUpdatingAction[], from: CellUpdating = CELLS_OK) => actions.reduce(cellUpdatingReducer, from);
const placed: CellUpdatingAction = { type: "cells", cells: ["s03", "s02", "s03"] };

afterEach(() => vi.unstubAllGlobals());

describe("cellUpdatingReducer", () => {
  it.each<[string, CellUpdatingAction[], string[], boolean, string[]]>([
    ["nothing down", [placed], [], false, []],
    ["one Cell down: chip for its Creators, no banner", [placed, { type: "down", cell: "s03" }], ["s03"], false, ["fansly:10", "onlyfans:30"]],
    ["every Cell down: banner", [placed, { type: "down", cell: "s03" }, { type: "down", cell: "s02" }], ["s02", "s03"], true, ["onlyfans:10", "fansly:10", "onlyfans:30"]],
    ["recovery clears the chip", [placed, { type: "down", cell: "s03" }, { type: "ready", cell: "s03" }], [], false, []],
    ["one of two back: banner goes, chip stays", [placed, { type: "down", cell: "s02" }, { type: "down", cell: "s03" }, { type: "ready", cell: "s02" }], ["s03"], false, ["fansly:10", "onlyfans:30"]],
    ["no Cells known: never a banner", [{ type: "down", cell: "s03" }], ["s03"], false, ["fansly:10", "onlyfans:30"]],
    ["a new map drops Cells the chatter no longer uses", [placed, { type: "down", cell: "s03" }, { type: "cells", cells: ["s02"] }], [], false, []],
  ])("%s", (_name, actions, down, banner, chips) => {
    const s = run(actions);
    expect(s.down).toEqual(down);
    expect(bannerOn(s)).toBe(banner);
    expect(chipAccounts(s, ACCOUNTS).flatMap((d) => d.accounts).map((a) => `${a.platform}:${a.account_id}`)).toEqual(chips);
  });

  it.each<[string, CellUpdatingAction]>([
    ["down twice", { type: "down", cell: "s03" }],
    ["ready while up", { type: "ready", cell: "s02" }],
    ["same Cells again", { type: "cells", cells: ["s02", "s03"] }],
  ])("%s is a no-op (same object)", (_name, a) => {
    const s = run([placed, { type: "down", cell: "s03" }]);
    expect(cellUpdatingReducer(s, a)).toBe(s);
  });

  it("loud state lives in CellUpdating and clears with ready/cells", () => {
    const quiet = run([placed, { type: "down", cell: "s03" }]);
    expect(quiet.loud).toEqual([]);
    expect(shownDown(quiet).down).toEqual([]);
    const loud = run([{ type: "loud", cell: "s03" }], quiet);
    expect(loud.loud).toEqual(["s03"]);
    expect(shownDown(loud).down).toEqual(["s03"]);
    expect(cellUpdatingReducer(loud, { type: "loud", cell: "s03" })).toBe(loud);
    expect(cellUpdatingReducer(quiet, { type: "loud", cell: "s02" })).toBe(quiet);
    expect(run([{ type: "ready", cell: "s03" }], loud).loud).toEqual([]);
    expect(run([{ type: "cells", cells: ["s02"] }], loud).loud).toEqual([]);
  });
});

describe("cellVerdict: time spent waiting for Control is not the Cell's; a timeout alone asks /livez", () => {
  it.each<[string, { down: boolean; timedOut: boolean; controlWait: boolean }, CellVerdict]>([
    ["timeout with a valid pass", { down: true, timedOut: true, controlWait: false }, "check"],
    ["timeout while the pass renews", { down: true, timedOut: true, controlWait: true }, null],
    ["refused connection while the pass renews", { down: true, timedOut: false, controlWait: true }, "down"],
    ["edge 502", { down: true, timedOut: false, controlWait: false }, "down"],
    ["not a down answer", { down: false, timedOut: false, controlWait: false }, null],
  ])("%s -> %s", (_name, f, want) => {
    expect(cellVerdict(f)).toBe(want);
  });
});

describe("cellReadiness", () => {
  it.each<[string, () => Promise<Response>, { ready: boolean; ledger: boolean | null }]>([
    ["ready + ledger on", async () => Response.json({ cell: "s 03", ready: true, ledger: "on" }), { ready: true, ledger: true }],
    ["booting", async () => Response.json({ cell: "s 03", ready: false, ledger: "off" }), { ready: false, ledger: false }],
    ["old relay without fields counts ready (fleet READY_PY)", async () => Response.json({ ok: true }), { ready: true, ledger: null }],
    ["another Cell's ready is not this Cell's", async () => Response.json({ cell: "s02", ready: true, ledger: "on" }), { ready: false, ledger: true }],
    ["ready without a cell is not ready", async () => Response.json({ ready: true }), { ready: false, ledger: null }],
    ["edge 502", async () => new Response(null, { status: 502 }), { ready: false, ledger: null }],
    ["network down", async () => { throw new TypeError("Failed to fetch"); }, { ready: false, ledger: null }],
  ])("%s", async (_name, answer, want) => {
    const fetch = vi.fn((_url: string) => answer());
    vi.stubGlobal("fetch", fetch);
    await expect(cellReadiness("s 03")).resolves.toEqual(want);
    expect(fetch.mock.calls[0][0]).toBe("/livez?cell=s%2003");
  });
});
