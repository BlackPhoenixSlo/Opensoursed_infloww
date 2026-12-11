import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { cleanup, waitFor } from "@testing-library/react";

import { RelayError, type RelayContext, type VaultMedia } from "@/lib/relay";
import { perfLogSubscribe, type PerfEvent } from "@/lib/perfLog";
import { renderWithProviders } from "@/test-utils";
import { observerStub, relayGet, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { VaultPicker } from "./VaultPicker";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { username: "owner" } }), useOptionalUser: () => ({ user: { username: "owner" } }) }));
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
