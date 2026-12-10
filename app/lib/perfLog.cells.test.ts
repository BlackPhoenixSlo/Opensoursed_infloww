import { afterEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap, loadCellMap } from "./cellMap";
import { perfLog } from "./perfLog";
import { relay } from "./relay";

const MAP = { actor: "u", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }] };

function cells(on: boolean) {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  if (on) document.head.append(Object.assign(document.createElement("meta"), { name: "oi-cells" }));
  resetCellFlagForTests();
}

async function flushedTo(): Promise<string[]> {
  const fetch = vi.fn(() => Promise.resolve(new Response("{}")));
  vi.stubGlobal("fetch", fetch);
  for (let i = 0; i < 50; i++) perfLog(`op${i}`, "chat.list", "requested");
  await new Promise((r) => setTimeout(r, 0));
  return fetch.mock.calls.map((c) => String((c as unknown[])[0]));
}

afterEach(() => { cells(false); forgetCellMap(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it.each([
  ["env unset: same path as main", false, false, ["/admin/perflog/ingest"]],
  ["cell mode: sent to the Control Cell", true, true, ["/admin/perflog/ingest?cell=s01"]],
  ["cell mode, no Cell map yet: held, not sent", true, false, []],
])("perf beacons, %s", async (_n, on, mapped, want) => {
  cells(on);
  if (mapped) {
    vi.spyOn(relay, "get").mockResolvedValue(MAP);
    await loadCellMap();
  }
  expect(await flushedTo()).toEqual(want);
});
