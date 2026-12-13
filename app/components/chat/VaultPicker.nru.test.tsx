import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const scrubHook = vi.hoisted(() => ({ notifications: 0, track: false }));

vi.mock("react", async (orig) => {
  const actual = await orig<typeof import("react")>();
  return {
    ...actual,
    useSyncExternalStore<T>(
      subscribe: (onStoreChange: () => void) => () => void,
      getSnapshot: () => T,
      getServerSnapshot?: () => T,
    ): T {
      const wrappedSubscribe = (onStoreChange: () => void) => subscribe(() => {
        if (scrubHook.track) scrubHook.notifications += 1;
        onStoreChange();
      });
      return actual.useSyncExternalStore(wrappedSubscribe, getSnapshot, getServerSnapshot);
    },
  };
});

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { username: "owner" } }), useOptionalUser: () => ({ user: { username: "owner" } }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: null }), useOptionalChatter: () => ({ chatter: null }) }));

import { renderWithProviders } from "@/test-utils";
import type { VaultMedia } from "@/lib/relay";
import { observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { useScrubOwner } from "./tileScrub";
import { VaultPicker } from "./VaultPicker";
import { VaultPickerTile } from "./VaultPickerTile";

beforeEach(() => {
  scrubHook.notifications = 0;
  scrubHook.track = false;
  resetComposerHarness();
});

afterEach(() => {
  scrubHook.track = false;
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("tileScrub O(1) owner notification (NRU)", () => {
  it("notifies only the previous and next owner subscribers instead of broadcasting to all mounted tiles", () => {
    const openers: (() => void)[] = [];

    function Tile({ idx }: { idx: number }) {
      const scrub = useScrubOwner();
      openers[idx] = scrub.open;
      return <span data-live={String(scrub.live)} />;
    }

    render(<>{Array.from({ length: 60 }, (_, i) => <Tile key={i} idx={i} />)}</>);
    scrubHook.notifications = 0;
    scrubHook.track = true;

    act(() => { openers[5](); });
    act(() => { openers[12](); });
    scrubHook.track = false;

    expect(scrubHook.notifications).toBeLessThanOrEqual(4);
  });
});

describe("VaultPickerTile lazy offscreen images (NRU)", () => {
  it("honors eager=false even when useLocalVault is true so offscreen mirror tiles stay lazy", () => {
    const m: VaultMedia = {
      id: 901, type: "photo", isReady: true, canView: true,
      files: { thumb: { url: "https://cdn.example/901.jpg" } },
    };
    const thumbs = {
      tile: () => ({ src: "/img?u=901", onError: vi.fn() }),
      refreshed: new Map(),
    } as never;
    const snap = { phase: "idle", sid: 0 };
    const hover = {
      hoveredId: () => null,
      getSnapshot: () => snap,
      subscribe: () => () => {},
      start: vi.fn(),
      stop: vi.fn(),
      onPosterLoad: vi.fn(),
    } as never;
    const { container } = render(
      <VaultPickerTile
        m={m}
        selected={false}
        accountId="acc-1"
        fanId={7}
        sheetTile={undefined}
        useLocalVault
        eager={false}
        blurCls=""
        captionOn={false}
        fanEntry={undefined}
        stat={undefined}
        onWall={false}
        wallCents={0}
        hover={hover}
        photoHover={{ start: vi.fn(), close: vi.fn() }}
        onTileClick={vi.fn()}
        onAttach={vi.fn()}
        onPreview={vi.fn()}
        onDetails={vi.fn()}
        thumbs={thumbs}
      />,
    );
    expect(container.querySelector("img")?.getAttribute("loading")).toBe("lazy");
  });
});

describe("VaultPicker progressive render footer (NRU)", () => {
  it("does not flash End of vault while more loaded items remain beyond the progressive render window", async () => {
    vi.stubGlobal("IntersectionObserver", observerStub);
    const sixty: VaultMedia[] = Array.from({ length: 60 }, (_, i) => ({
      id: 8000 + i,
      type: "photo",
      isReady: true,
      canView: true,
      files: { thumb: { url: `https://cdn.example/${8000 + i}.jpg` } },
    }));
    routeRelay("/admin/vault-ai/cache/summary", () => ({ account_id: "acct-1", count: 0, complete: true, running: false, last_run: null }));
    routeRelay("/api/of/v2/vault/lists", () => ({ list: [], hasMore: false }));
    routeRelay("/api/of/v2/vault/media", () => ({ list: sixty, hasMore: false }));
    routeRelay("/admin/vault/wall-media", () => ({ media_ids: [], scanned_posts: 0, has_more: false }));
    routeRelay("/admin/vault-ai/items", () => ({ list: [], hasMore: false, source: "mirror" }));

    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={7} initialSelectedIds={[]} onConfirm={() => {}} />,
    );

    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(48);
    });
    expect(screen.queryByText("End of vault.")).toBeNull();

    const scroller = document.querySelector('[role="dialog"] .overflow-y-auto') as HTMLElement;
    Object.defineProperty(scroller, "scrollHeight", { value: 900, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 600, configurable: true });
    Object.defineProperty(scroller, "scrollTop", { value: 300, configurable: true });
    fireEvent.scroll(scroller);

    await waitFor(() => {
      expect(document.querySelectorAll('[role="dialog"] img').length).toBe(60);
    });
    expect(screen.getByText("End of vault.")).toBeTruthy();
  });
});
