import { cleanup, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { username: "owner" } }), useOptionalUser: () => ({ user: { username: "owner" } }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: null }), useOptionalChatter: () => ({ chatter: null }) }));

import { renderWithProviders } from "@/test-utils";
import type { VaultMedia } from "@/lib/relay";
import { observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { VaultPicker } from "./VaultPicker";
import { loadFanState } from "./vaultPickerPersist";

const MEDIA: VaultMedia[] = Array.from({ length: 120 }, (_, i) => ({
  id: 9000 + i,
  type: "photo",
  isReady: true,
  canView: true,
  files: { thumb: { url: `https://cdn.example/${9000 + i}.jpg` } },
}));

beforeEach(() => {
  localStorage.clear();
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  routeRelay("/admin/vault-ai/cache/summary", () => ({ account_id: "acct-1", count: 120, complete: true, running: false, last_run: null }));
  routeRelay("/api/of/v2/vault/lists", () => ({ list: [], hasMore: false }));
  routeRelay("/api/of/v2/vault/media", () => ({ list: MEDIA, hasMore: false }));
  routeRelay("/admin/vault/wall-media", () => ({ media_ids: [], scanned_posts: 0, has_more: false }));
  routeRelay("/admin/vault-ai/items", () => ({ list: MEDIA, hasMore: false, source: "mirror" }));
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("VaultPicker per-fan scroll position persistence (NRU)", () => {
  it("saves scrollTop per fan on close and restores both renderCap and scrollTop on reopen", async () => {
    const first = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48);
    });

    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    Object.defineProperty(scroller, "scrollHeight", { value: 2400, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 600, configurable: true });
    scroller.scrollTop = 640;
    fireEvent.scroll(scroller);

    first.unmount();
    expect(loadFanState("acct-1", 7)?.scrollTop).toBe(640);

    const reopen = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBeGreaterThanOrEqual(60);
    });
    const scroller2 = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    expect(scroller2.scrollTop).toBe(640);
    reopen.unmount();

    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={8} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48);
    });
    const scrollerOther = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    expect(scrollerOther.scrollTop).toBe(0);
  });
});
