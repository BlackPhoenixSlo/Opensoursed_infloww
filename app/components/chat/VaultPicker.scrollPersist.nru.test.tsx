import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({
  user: { username: "owner" } as { username: string } | null,
  chatter: null as { id: number } | null,
}));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user }), useOptionalUser: () => ({ user: session.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }), useOptionalChatter: () => ({ chatter: session.chatter }) }));

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import type { VaultMedia } from "@/lib/relay";
import { mirrorItemsQuery } from "@/hooks/useVaultCacheRead";
import { observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { VaultPicker } from "./VaultPicker";
import { loadFanState, saveFanMru, saveFanState } from "./vaultPickerPersist";

const MEDIA: VaultMedia[] = Array.from({ length: 120 }, (_, i) => ({
  id: 9000 + i,
  type: "photo",
  isReady: true,
  canView: true,
  files: { thumb: { url: `https://cdn.example/${9000 + i}.jpg` } },
}));

let summaryReply: () => unknown;
let listsReply: () => unknown;
let mediaReply: (path: string) => unknown;
let itemsReply: (path: string) => unknown;
let folderAccessReply: () => unknown;

beforeEach(() => {
  session.user = { username: "owner" };
  session.chatter = null;
  localStorage.clear();
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  summaryReply = () => ({ account_id: "acct-1", count: 120, complete: true, running: false, last_run: null });
  listsReply = () => ({ list: [], hasMore: false });
  mediaReply = () => ({ list: MEDIA, hasMore: false });
  itemsReply = () => ({ list: MEDIA, hasMore: false, source: "mirror" });
  folderAccessReply = () => ({ account_id: "acct-1", restricted: false, folders: [] });
  routeRelay("/admin/vault-ai/cache/summary", () => summaryReply());
  routeRelay("/api/of/v2/vault/lists", () => listsReply());
  routeRelay("/api/of/v2/vault/media", (p) => mediaReply(p));
  routeRelay("/admin/vault/wall-media", () => ({ media_ids: [], scanned_posts: 0, has_more: false }));
  routeRelay("/admin/vault-ai/items", (p) => itemsReply(p));
  routeRelay("/chatter/me/folder-access", () => folderAccessReply());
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

  it("resets scroll on every subsequent filter change and ignores search-view scroll", async () => {
    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48);
    });

    fireEvent.click(screen.getByRole("radio", { name: "Photos" }));
    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    Object.defineProperty(scroller, "scrollHeight", { value: 2400, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 600, configurable: true });
    scroller.scrollTop = 520;
    fireEvent.scroll(scroller);

    fireEvent.click(screen.getByRole("radio", { name: "Videos" }));
    await waitFor(() => {
      expect(loadFanState("acct-1", 7)).toEqual({ listId: null, sort: "newest", type: "video" });
    });
    expect(scroller.scrollTop).toBe(0);

    scroller.scrollTop = 400;
    fireEvent.scroll(scroller);
    await waitFor(() => {
      expect(loadFanState("acct-1", 7)?.scrollTop).toBe(400);
    });

    const search = screen.getByRole("searchbox");
    fireEvent.change(search, { target: { value: "red" } });
    await act(async () => { await new Promise((r) => setTimeout(r, 350)); });
    scroller.scrollTop = 180;
    fireEvent.scroll(scroller);
    await act(async () => { await new Promise((r) => setTimeout(r, 250)); });
    expect(loadFanState("acct-1", 7)?.scrollTop).toBe(400);

    fireEvent.click(screen.getByRole("radio", { name: "Photos" }));
    await waitFor(() => {
      expect(loadFanState("acct-1", 7)).toEqual({ listId: null, sort: "newest", type: "photo" });
    });
  });

  it("reopening a saved folder performs zero localStorage writes (no MRU or count churn)", async () => {
    saveFanState("acct-1", 7, { listId: 55, sort: "newest", type: "all" });
    saveFanMru("acct-1", 7, [55]);
    listsReply = () => ({ list: [{ id: 55, name: "VIP", type: "custom", hasMedia: true }], hasMore: false });
    const client = makeTestQueryClient();
    const { rerender } = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48));
    rerender(<VaultPicker open={false} onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />);
    const lsSet = vi.spyOn(Storage.prototype, "setItem");
    rerender(<VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />);
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(lsSet).not.toHaveBeenCalled();
    lsSet.mockRestore();
  });

  it("revoked saved folder never paints cached media for a restricted chatter", async () => {
    session.user = null;
    session.chatter = { id: 3 };
    saveFanState("acct-1", 7, { listId: 99, sort: "newest", type: "all" });
    const client = makeTestQueryClient();
    const revokedMq = mirrorItemsQuery({ accountId: "acct-1", ofFolderId: 99 });
    client.setQueryData(revokedMq.queryKey, {
      pages: [{ list: [{ id: 77777, type: "photo", isReady: true, canView: true, files: { thumb: { url: "https://cdn/secret.jpg" } } }], hasMore: false, source: "mirror" }],
      pageParams: [0],
    });
    client.setQueryData(["chatter", "folder-access", "acct-1"], {
      account_id: "acct-1", restricted: true, folders: [],
    });
    folderAccessReply = () => ({
      account_id: "acct-1", restricted: true, folders: [],
    });
    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    expect(document.querySelector('[data-tile-id="77777"]')).toBeNull();
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(document.querySelector('[data-tile-id="77777"]')).toBeNull();
  });

  it("deep scroll restore paginates across 40-item pages until the saved scroll target is reached", async () => {
    saveFanState("acct-1", 7, { listId: null, sort: "newest", type: "all", scrollTop: 1100 });
    itemsReply = (path) => {
      const offset = Number(new URL(path, "http://x").searchParams.get("offset") ?? 0);
      return { list: MEDIA.slice(offset, offset + 40), hasMore: offset + 40 < MEDIA.length, source: "mirror" };
    };
    const origScrollTop = Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop");
    const clampedTop = new WeakMap<Element, number>();
    Object.defineProperty(Element.prototype, "scrollTop", {
      configurable: true,
      get() { return clampedTop.get(this) ?? 0; },
      set(v: number) {
        const imgs = this.querySelectorAll("img").length;
        const maxTop = Math.max(0, imgs * 15);
        clampedTop.set(this, Math.min(v, maxTop));
      },
    });
    try {
      renderWithProviders(
        <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
      );
      await waitFor(() => {
        const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
        expect(scroller.scrollTop).toBe(1100);
      });
      expect(document.querySelectorAll('[role="dialog"] img').length).toBeGreaterThanOrEqual(80);
    } finally {
      if (origScrollTop) Object.defineProperty(Element.prototype, "scrollTop", origScrollTop);
    }
  });

  it("tall non-overflowing grid loads next page after renderCap catches up to loaded items", async () => {
    let ioCb: ((entries: IntersectionObserverEntry[]) => void) | null = null;
    class TallIO {
      constructor(cb: (entries: IntersectionObserverEntry[]) => void) { ioCb = cb; }
      observe() { ioCb?.([{ isIntersecting: true } as IntersectionObserverEntry]); }
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("IntersectionObserver", TallIO);
    itemsReply = (path) => {
      const offset = Number(new URL(path, "http://x").searchParams.get("offset") ?? 0);
      return { list: MEDIA.slice(offset, offset + 40), hasMore: offset + 40 < MEDIA.length, source: "mirror" };
    };

    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48);
    });
    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    Object.defineProperty(scroller, "clientHeight", { value: 2000, configurable: true });
    Object.defineProperty(scroller, "scrollHeight", { value: 1200, configurable: true });
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(120);
    }, { timeout: 3000 });
  });

  it("keyboard ArrowRight across tile 48 expands renderCap and focuses tile 49", async () => {
    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48);
    });
    const tile48 = document.querySelector(`[data-tile-id="${MEDIA[47].id}"]`) as HTMLElement;
    tile48.focus();
    fireEvent.keyDown(tile48, { key: "ArrowRight" });
    await waitFor(() => {
      expect(document.querySelector(`[data-tile-id="${MEDIA[48].id}"]`)).not.toBeNull();
    });
    expect(document.activeElement).toBe(document.querySelector(`[data-tile-id="${MEDIA[48].id}"]`));
  });

  it("switching fanId while open flushes old fan state under old fan and hydrates new fan without bleeding", async () => {
    saveFanState("acct-1", 8, { listId: null, sort: "oldest", type: "video", scrollTop: 0 });
    const { rerender } = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48));
    fireEvent.click(screen.getByRole("radio", { name: "Photos" }));
    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    scroller.scrollTop = 300;
    fireEvent.scroll(scroller);

    rerender(<VaultPicker open onClose={() => {}} accountId="acct-1" fanId={8} initialSelectedIds={[]} onConfirm={() => {}} />);
    await waitFor(() => {
      expect(screen.getByRole("radio", { name: "Videos" })).toHaveAttribute("aria-checked", "true");
    });
    expect(loadFanState("acct-1", 7)).toEqual({ listId: null, sort: "newest", type: "photo", scrollTop: 300 });
    expect(loadFanState("acct-1", 8)).toEqual({ listId: null, sort: "oldest", type: "video" });
  });

  it("reopening a kept-mounted picker with duration filter active still persists subsequent type changes", async () => {
    const client = makeTestQueryClient();
    const { rerender } = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48));
    fireEvent.change(screen.getByTitle("Filter by length"), { target: { value: "under-1" } });

    rerender(<VaultPicker open={false} onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />);
    rerender(<VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />);
    fireEvent.click(screen.getByRole("radio", { name: "Photos" }));
    await waitFor(() => {
      expect(loadFanState("acct-1", 7)).toEqual({ listId: null, sort: "newest", type: "photo" });
    });
  });

  it("short grid stops auto-paging after a next-page error and offers manual retry", async () => {
    let ioCb: ((entries: IntersectionObserverEntry[]) => void) | null = null;
    class TallIO {
      constructor(cb: (entries: IntersectionObserverEntry[]) => void) { ioCb = cb; }
      observe() { ioCb?.([{ isIntersecting: true } as IntersectionObserverEntry]); }
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("IntersectionObserver", TallIO);
    let page2Calls = 0;
    itemsReply = (path) => {
      const offset = Number(new URL(path, "http://x").searchParams.get("offset") ?? 0);
      if (offset === 0) return { list: MEDIA.slice(0, 40), hasMore: true, source: "mirror" };
      page2Calls += 1;
      return Promise.reject(new Error("mirror down"));
    };

    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Failed to load more/i })).toBeInTheDocument();
    });
    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    Object.defineProperty(scroller, "clientHeight", { value: 2000, configurable: true });
    Object.defineProperty(scroller, "scrollHeight", { value: 1200, configurable: true });
    await act(async () => { await new Promise((r) => setTimeout(r, 900)); });
    expect(page2Calls).toBe(1);
  });

  it("live (non-mirror) creator deep scroll restore does not auto-fetch extra OF pages", async () => {
    saveFanState("acct-1", 7, { listId: null, sort: "newest", type: "all", scrollTop: 1100 });
    summaryReply = () => ({ account_id: "acct-1", count: 0, complete: false, running: false, last_run: null });
    const offsets: number[] = [];
    mediaReply = (path) => {
      const offset = Number(new URL(path, "http://x").searchParams.get("offset") ?? 0);
      offsets.push(offset);
      return { list: MEDIA.slice(offset, offset + 24), hasMore: offset + 24 < MEDIA.length };
    };
    const origScrollTop = Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop");
    const clampedTop = new WeakMap<Element, number>();
    Object.defineProperty(Element.prototype, "scrollTop", {
      configurable: true,
      get() { return clampedTop.get(this) ?? 0; },
      set(v: number) { clampedTop.set(this, Math.min(v, 300)); },
    });
    try {
      renderWithProviders(
        <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
      );
      await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBeGreaterThanOrEqual(24));
      await act(async () => { await new Promise((r) => setTimeout(r, 100)); });
      expect(Math.max(...offsets)).toBeLessThanOrEqual(24);
    } finally {
      if (origScrollTop) Object.defineProperty(Element.prototype, "scrollTop", origScrollTop);
    }
  });

  it("closing a kept-mounted picker after expanding past 48 tiles resets initial cap on reopen", async () => {
    const client = makeTestQueryClient();
    const { rerender } = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48));
    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    Object.defineProperty(scroller, "scrollHeight", { value: 900, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 600, configurable: true });
    scroller.scrollTop = 200;
    fireEvent.scroll(scroller);
    await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBe(96));

    rerender(<VaultPicker open={false} onClose={() => {}} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />);
    rerender(<VaultPicker open onClose={() => {}} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />);
    await waitFor(() => expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48));
  });
});
