import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

import { RelayError, type RelayContext, type VaultMedia } from "@/lib/relay";
import { perfLogSubscribe, type PerfEvent } from "@/lib/perfLog";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { observerStub, relayGet, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { VaultPicker } from "./VaultPicker";
import { TILE_HINT } from "./VaultPickerTile";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { username: "owner" } }), useOptionalUser: () => ({ user: { username: "owner" } }) }));
const counts = vi.hoisted(() => ({ tiles: new Map<number, number>(), grid: 0 }));
vi.mock("./vaultTilePreview", async (orig) => {
  const mod = await orig<typeof import("./vaultTilePreview")>();
  return {
    ...mod,
    tilePreview: (...args: Parameters<typeof mod.tilePreview>) => {
      counts.tiles.set(args[1].id, (counts.tiles.get(args[1].id) ?? 0) + 1);
      return mod.tilePreview(...args);
    },
  };
});
vi.mock("./vaultPickerSelection", async (orig) => {
  const mod = await orig<typeof import("./vaultPickerSelection")>();
  return {
    ...mod,
    useGridSelection: (...args: Parameters<typeof mod.useGridSelection>) => {
      counts.grid++;
      return mod.useGridSelection(...args);
    },
  };
});
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: null }), useOptionalChatter: () => ({ chatter: null }) }));

const MEDIA: VaultMedia[] = [{ id: 7001, type: "photo", isReady: true, canView: true }];
let mediaRoute: ((path: string, ctx?: RelayContext) => unknown) | null;

beforeEach(() => {
  resetComposerHarness();
  mediaRoute = null;
  vi.stubGlobal("IntersectionObserver", observerStub);
  routeRelay("/admin/vault-ai/cache/summary", () => ({ account_id: "acct-1", count: 0, complete: true, running: false, last_run: null }));
  routeRelay("/api/of/v2/vault/lists", () => ({ list: [], hasMore: false }));
  routeRelay("/api/of/v2/vault/media", (path, ctx) => mediaRoute ? mediaRoute(path, ctx) : { list: MEDIA, hasMore: false });
  routeRelay("/admin/vault/wall-media", () => ({ media_ids: [], scanned_posts: 0, has_more: false }));
  routeRelay("/admin/vault-ai/items", () => ({ list: [], hasMore: false, source: "mirror" }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderPicker(fanId: number) {
  return renderWithProviders(
    <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={fanId} initialSelectedIds={[]} onConfirm={() => {}} />,
  );
}

describe("VaultPicker vault.open rid", () => {
  const delivered = (seen: PerfEvent[]) => seen.find((e) => e.kind === "vault.open" && e.phase === "delivered");

  const RID = "a1b2c3d4e5";
  const seen: PerfEvent[] = [];
  beforeEach(() => {
    seen.length = 0;
    onTestFinished(perfLogSubscribe((e) => { seen.push(e); }));
  });

  it("a failed vault read stores rid", async () => {
    mediaRoute = (_path, ctx) => {
      ctx!.rid = RID;
      return Promise.reject(new RelayError(503, null));
    };
    renderPicker(42);
    await waitFor(() => expect(delivered(seen)?.meta).toMatchObject({ hadError: true, rid: RID }));
  });

  it("a fast 200 stores no rid, a slow 200 stores it", async () => {
    mediaRoute = (_path, ctx) => {
      ctx!.rid = RID;
      return { list: MEDIA, hasMore: false };
    };
    renderPicker(42);
    await waitFor(() => expect(delivered(seen)?.meta).toMatchObject({ hadError: false }));
    expect(delivered(seen)?.meta).not.toHaveProperty("rid");
    cleanup();
    seen.length = 0;
    const t0 = performance.now();
    const now = vi.spyOn(performance, "now");
    onTestFinished(() => now.mockRestore());
    mediaRoute = (_path, ctx) => {
      ctx!.rid = RID;
      now.mockReturnValue(t0 + 60_000);
      return { list: MEDIA, hasMore: false };
    };
    renderPicker(43);
    await waitFor(() => expect(delivered(seen)?.meta).toMatchObject({ hadError: false, rid: RID }));
  });

  it("a slow cache summary read that gates the open stores its rid", async () => {
    const t0 = performance.now();
    let at = t0;
    const now = vi.spyOn(performance, "now").mockImplementation(() => at);
    onTestFinished(() => now.mockRestore());
    const orig = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((p, ctx, ...rest) => {
      if (!p.includes("/admin/vault-ai/cache/summary")) return orig(p, ctx, ...rest);
      ctx!.rid = "5abc0de001";
      return new Promise((r) => setTimeout(() => {
        at = t0 + 60_000;
        r({ account_id: "acct-1", count: 0, complete: false, running: false, last_run: null });
      }, 0));
    });
    onTestFinished(() => { relayGet.mockImplementation(orig); });
    renderPicker(42);
    await waitFor(() => expect(delivered(seen)?.meta).toMatchObject({ hadError: false, rid: "5abc0de001" }));
  });

  it("every vault.open phase carries the Creator", async () => {
    renderPicker(42);
    await waitFor(() => expect(seen.find((e) => e.kind === "vault.open" && e.phase === "painted")).toBeDefined());
    const ev = seen.filter((e) => e.kind === "vault.open");
    expect(new Set(ev.map((e) => e.phase))).toEqual(new Set(["requested", "delivered", "painted"]));
    for (const e of ev) expect(e.accountId).toBe("acct-1");
  });

  it("a warm reopen logs delivered for its own open without waiting for a filter change", async () => {
    const client = makeTestQueryClient();
    const picker = <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />;
    renderWithProviders(picker, client);
    await waitFor(() => expect(delivered(seen)).toBeDefined());
    cleanup();
    seen.length = 0;
    renderWithProviders(picker, client);
    await waitFor(() => expect(seen.find((e) => e.kind === "vault.open" && e.phase === "painted")).toBeDefined());
    const requested = seen.find((e) => e.kind === "vault.open" && e.phase === "requested");
    await waitFor(() => expect(delivered(seen)?.opId).toBe(requested?.opId));
  });

  it("the open is timed from the opener's click", async () => {
    const openedAt = performance.timeOrigin + performance.now() - 250;
    renderWithProviders(
      <VaultPicker open openedAt={openedAt} onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]}
        onConfirm={() => {}} />,
    );
    await waitFor(() => expect(seen.find((e) => e.kind === "vault.open")).toBeDefined());
    expect(seen.find((e) => e.kind === "vault.open" && e.phase === "requested")?.ts).toBe(openedAt);
  });
});

describe("VaultPicker render cost", () => {
  const VIDEOS: VaultMedia[] = Array.from({ length: 30 }, (_, i) => ({
    id: 8000 + i, type: "video", isReady: true, canView: true, duration: 30,
    files: { thumb: { url: `https://cdn.example/${8000 + i}-thumb.jpg` } },
    videoSources: { "240": `https://cdn.example/${8000 + i}-240.mp4` },
  }));
  const tiles = () => screen.getAllByTitle(TILE_HINT);
  const othersRenders = () => VIDEOS.slice(1).reduce((n, m) => n + (counts.tiles.get(m.id) ?? 0), 0);

  async function renderVideos() {
    mediaRoute = () => ({ list: VIDEOS, hasMore: false });
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null))));
    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => expect(tiles()).toHaveLength(30));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    counts.tiles.clear();
    counts.grid = 0;
  }

  afterEach(() => { vi.useRealTimers(); });

  it("hovering a video tile for 2 s re-renders neither the grid nor the other 29 tiles", async () => {
    await renderVideos();
    vi.useFakeTimers();
    fireEvent.pointerEnter(tiles()[0].parentElement!, { pointerType: "mouse" });
    act(() => { vi.advanceTimersByTime(400); });
    for (let i = 0; i < 20; i++) act(() => { vi.advanceTimersByTime(100); });
    const hovered = counts.tiles.get(VIDEOS[0].id) ?? 0;
    const others = othersRenders();
    const grid = counts.grid;
    console.info(`[vault-hover-perf] grid=${grid} hovered=${hovered} others=${others}`);
    expect(hovered).toBeGreaterThanOrEqual(20);
    expect(others).toBe(0);
    expect(grid).toBe(0);
  });

  it("NIZ2 guard: no tile runs a CSS transition, so a sweep fires no transition events into React's root", async () => {
    await renderVideos();
    expect(tiles().filter((t) => /\btransition/.test(t.parentElement!.className))).toHaveLength(0);
  });

  it("selecting a tile re-renders only that tile", async () => {
    await renderVideos();
    fireEvent.click(tiles()[0]);
    await waitFor(() => expect(screen.getByText("1 item selected")).toBeTruthy());
    const others = othersRenders();
    console.info(`[vault-select-perf] grid=${counts.grid} selected=${counts.tiles.get(VIDEOS[0].id) ?? 0} others=${others}`);
    expect(counts.tiles.get(VIDEOS[0].id)).toBeGreaterThan(0);
    expect(others).toBe(0);
  });

  it("NKP guard: warm reopen writes zero localStorage, focuses with preventScroll, and avoids multi-pass tile renders", async () => {
    mediaRoute = () => ({ list: VIDEOS, hasMore: false });
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null))));
    const client = makeTestQueryClient();
    const { rerender } = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await waitFor(() => expect(tiles()).toHaveLength(30));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

    rerender(<VaultPicker open={false} onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />);
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });

    counts.tiles.clear();
    counts.grid = 0;
    const lsSet = vi.spyOn(Storage.prototype, "setItem");
    const focusSpy = vi.spyOn(HTMLElement.prototype, "focus");

    rerender(<VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />);
    expect(counts.grid).toBeLessThanOrEqual(2);
    await waitFor(() => expect(tiles()).toHaveLength(30));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

    expect(lsSet).not.toHaveBeenCalled();
    expect(focusSpy.mock.calls.length).toBeGreaterThan(0);
    for (const [opts] of focusSpy.mock.calls) {
      expect(opts).toEqual({ preventScroll: true });
    }
    expect(counts.tiles.get(VIDEOS[0].id)).toBe(1);

    fireEvent.click(screen.getByRole("radio", { name: "Photos" }));
    await waitFor(() => expect(lsSet).toHaveBeenCalled());
    lsSet.mockRestore();
    focusSpy.mockRestore();
  });
});
