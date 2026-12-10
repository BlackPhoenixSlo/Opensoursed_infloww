import { afterEach, describe, expect, it, vi } from "vitest";

import { appliedQuery } from "./appliedSettings";
import { resetCellFlagForTests } from "./cellFlag";
import { forgetCellMap } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { resetInline, seedInline } from "./inlineBoot";
import { inlinePaths, startInline } from "./inlineBoot.server";
import { relay } from "./relay";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }],
};

afterEach(() => {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  resetInline();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function cellsOn() {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.appendChild(meta);
  resetCellFlagForTests();
}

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

describe("Cell mode: the SSR-inlined agency answer", () => {
  async function ssrSeed(answer: Response) {
    vi.stubEnv("OI_CELL_MAP", "/cells/placement.json");
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(answer.clone())));
    const data = startInline(inlinePaths("/messages-pro", () => undefined), "chatterly_session=A; oi_actor=t", "http://relay")!;
    await Promise.all(Object.values(data));
    seedInline(data);
    const net = vi.fn((url: string) => Promise.resolve(new Response(
      JSON.stringify(url.startsWith("/auth/cells") ? MAP : { net: true }), { status: 200 },
    )));
    vi.stubGlobal("fetch", net);
    return net;
  }
  const appliedCalls = (net: ReturnType<typeof vi.fn>) =>
    net.mock.calls.filter(([u]) => String(u).startsWith("/admin/settings/applied"));

  it("all Creators: the Control-routed first read is the inline answer, no network; one Creator never takes it", async () => {
    cellsOn();
    const net = await ssrSeed(new Response('{"inline":true}', { status: 200 }));
    expect(await appliedQuery("u1", "10").queryFn()).toEqual({ net: true });
    expect(appliedCalls(net)).toHaveLength(1);
    expect(await appliedQuery("u1", null).queryFn()).toEqual({ inline: true });
    expect(appliedCalls(net)).toHaveLength(1);
    expect(await appliedQuery("u1", null).queryFn()).toEqual({ net: true });
  });

  it("a Control 401 at render is not inlined: the browser asks live", async () => {
    cellsOn();
    const net = await ssrSeed(new Response('{"detail":{"error":"actor_stale"}}', { status: 401 }));
    expect(await appliedQuery("u1", null).queryFn()).toEqual({ net: true });
    expect(appliedCalls(net)).toHaveLength(1);
  });
});
