import { act, render } from "@testing-library/react";
import { IsRestoringProvider, QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  pathname: "/",
  chatterOnly: true,
  desktop: true,
  grantedPages: new Set(["/", "/messages-pro"]) as Set<string> | null,
  prefetch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => state.pathname,
  useRouter: () => ({ prefetch: state.prefetch }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({
  useIsChatterOnly: () => state.chatterOnly,
}));
vi.mock("@/components/shell/useGrantedPages", () => ({
  useGrantedPages: () => state.grantedPages,
}));
vi.mock("@/hooks/useIsDesktop", () => ({
  useIsDesktop: () => state.desktop,
}));
vi.mock("@/lib/platform", () => ({
  usePlatform: () => "onlyfans",
}));
vi.mock("@/components/chat/chatChunks", () => ({
  chatSurfaceMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  fanDrawerMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  vaultPickerMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  chatSearchMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  emojiPopoverMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  richTextEditorMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  chatGalleryMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  templatePickerMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  onlineFansPanelMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  fanListBulkBarMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  folderPickerMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
}));
vi.mock("@/components/shell/shellChunks", () => ({
  mobileDrawerMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  bellPanelMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  confirmModalMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  clockConfirmMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
  clockDialogMod: { preload: vi.fn(() => Promise.resolve({})), prime: vi.fn(), current: undefined },
}));

import {
  IDLE_TIMEOUT_MS,
  idlePreloader,
  INITIAL_SETTLE_MS,
  NETWORK_SETTLE_MS,
} from "@/lib/idlePreload";
import { IdlePreloader } from "./IdlePreloader";

describe("IdlePreloader", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    idlePreloader.reset();
    state.pathname = "/";
    state.chatterOnly = true;
    state.desktop = true;
    state.grantedPages = new Set(["/", "/messages-pro"]);
    state.prefetch.mockReset();
  });

  afterEach(() => {
    idlePreloader.reset();
    vi.useRealTimers();
  });

  it("holds off while restoring or fetching, then full-prefetches /messages-pro for a chatter on /", async () => {
    const qc = new QueryClient();
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <IsRestoringProvider value={true}>
          <IdlePreloader />
        </IsRestoringProvider>
      </QueryClientProvider>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(state.prefetch).not.toHaveBeenCalled();

    rerender(
      <QueryClientProvider client={qc}>
        <IsRestoringProvider value={false}>
          <IdlePreloader />
        </IsRestoringProvider>
      </QueryClientProvider>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(40 + INITIAL_SETTLE_MS + NETWORK_SETTLE_MS + IDLE_TIMEOUT_MS);
    });
    expect(state.prefetch).toHaveBeenCalledWith("/messages-pro", { kind: "full" });
  });

  it("full-prefetches /messages-pro first for an owner on / too", async () => {
    state.chatterOnly = false;
    state.grantedPages = null;
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <IsRestoringProvider value={false}>
          <IdlePreloader />
        </IsRestoringProvider>
      </QueryClientProvider>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(40 + INITIAL_SETTLE_MS + IDLE_TIMEOUT_MS);
    });
    expect(state.prefetch).toHaveBeenCalledWith("/messages-pro", { kind: "full" });
  });

  it("walks the cache when a fetch ends, not on every observer event", async () => {
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <IsRestoringProvider value={false}>
          <IdlePreloader />
        </IsRestoringProvider>
      </QueryClientProvider>,
    );
    expect(idlePreloader.hasPending()).toBe(true);
    const walks = vi.spyOn(qc, "isFetching");

    const stops = Array.from({ length: 50 }, (_, i) =>
      new QueryObserver(qc, { queryKey: ["row", i], enabled: false }).subscribe(() => {}));
    stops.forEach((stop) => stop());
    expect(walks).not.toHaveBeenCalled();

    let finish = (_: string) => {};
    const done = qc.fetchQuery({ queryKey: ["slow"], queryFn: () => new Promise<string>((r) => { finish = r; }) });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(walks).not.toHaveBeenCalled();

    const poke = vi.spyOn(idlePreloader, "poke");
    finish("ok");
    await act(async () => { await done; });
    expect(poke).toHaveBeenCalled();
    poke.mockRestore();
  });
});
