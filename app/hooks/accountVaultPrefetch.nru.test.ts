import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { relayGet, preloaded } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  preloaded: [] as string[][],
}));

vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: relayGet, post: vi.fn() },
}));
vi.mock("@/lib/ofMedia", async (orig) => ({
  ...(await orig<typeof import("@/lib/ofMedia")>()),
  preloadImages: (urls: string[]) => { preloaded.push(urls.slice()); },
}));
vi.mock("@/lib/idle", async (orig) => ({
  ...(await orig<typeof import("@/lib/idle")>()),
  onIdle: (cb: () => void) => {
    const id = setTimeout(cb, 0);
    return () => clearTimeout(id);
  },
}));

import { bumpAccountCount, saveFanState } from "@/components/chat/vaultPickerPersist";
import {
  pickWarmFolders,
  resetVaultWarmForTests,
  vaultWarmBudget,
  warmAccountMirrorFolders,
  warmVaultThumbs,
} from "@/hooks/accountVaultPrefetch";
import { mirrorItemsQuery } from "@/hooks/useVaultCacheRead";
import { vaultTileThumb } from "@/lib/mediaUrl";
import type { VaultMedia } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";

function makeMedia(count: number, prefix: string): VaultMedia[] {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    type: "photo",
    isReady: true,
    canView: true,
    _thumb: `/admin/vault-ai/thumb?account_id=${prefix}&media_id=${i + 1}`,
  }));
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  preloaded.length = 0;
  relayGet.mockReset();
  relayGet.mockImplementation(() => Promise.resolve({ list: [], hasMore: false, source: "mirror" }));
  resetVaultWarmForTests();
});

afterEach(() => {
  resetVaultWarmForTests();
  localStorage.clear();
  vi.useRealTimers();
});

describe("adaptive idle vault thumbnail warming and multi-model cap (NRU)", () => {
  it("scales thumbnail and folder warm budgets by device memory and network class, with conservative unknown default", () => {
    expect(vaultWarmBudget({ saveData: true, deviceMemory: 16 })).toEqual({ thumbs: 12, folders: 2 });
    expect(vaultWarmBudget({ effectiveType: "3g", deviceMemory: 16 })).toEqual({ thumbs: 12, folders: 2 });
    expect(vaultWarmBudget({ effectiveType: "4g", downlink: 1.45, deviceMemory: 16 })).toEqual({ thumbs: 12, folders: 2 });
    expect(vaultWarmBudget({ effectiveType: "4g", rtt: 550, deviceMemory: 16 })).toEqual({ thumbs: 12, folders: 2 });
    expect(vaultWarmBudget({})).toEqual({ thumbs: 20, folders: 3 });
    expect(vaultWarmBudget({ effectiveType: "4g", deviceMemory: 4 })).toEqual({ thumbs: 20, folders: 3 });
    expect(vaultWarmBudget({ effectiveType: "4g", deviceMemory: 6 })).toEqual({ thumbs: 28, folders: 5 });
    expect(vaultWarmBudget({ effectiveType: "4g", deviceMemory: 8 })).toEqual({ thumbs: 40, folders: 7 });
  });

  it("mirror thumb warming skips items without a local mirror thumb URL (never falls back to /img OF proxy)", () => {
    const mixed: VaultMedia[] = [
      { id: 1, type: "photo", isReady: true, canView: true, _thumb: "/admin/vault-ai/thumb?account_id=m&media_id=1" },
      { id: 2, type: "photo", isReady: true, canView: true, files: { thumb: { url: "https://cdn.onlyfans.com/2.jpg" } } },
    ];
    warmVaultThumbs(mixed, "m", { mirror: true, budget: 20 });
    vi.runAllTimers();
    expect(preloaded.flat()).toEqual([vaultTileThumb(mixed[0], "m")]);
  });

  it("trickles up to 40 mirror thumbs in batches of 8, caps non-mirror at 12, and still warms model 4 and model 20", () => {
    warmVaultThumbs(makeMedia(50, "live"), "live", { mirror: false, budget: 40 });
    vi.runAllTimers();
    const liveUrls = preloaded.flat();
    expect(liveUrls).toHaveLength(12);
    expect(preloaded[0]).toHaveLength(8);

    resetVaultWarmForTests();
    preloaded.length = 0;

    warmVaultThumbs(makeMedia(50, "m1"), "m1", { mirror: true, budget: 40 });
    expect(preloaded).toHaveLength(1);
    expect(preloaded[0]).toHaveLength(8);
    vi.runAllTimers();
    expect(preloaded.flat()).toHaveLength(40);

    const perModel: number[] = [];
    for (let m = 2; m <= 19; m++) {
      preloaded.length = 0;
      warmVaultThumbs(makeMedia(50, `m${m}`), `m${m}`, { mirror: true, budget: 40 });
      vi.runAllTimers();
      const warmed = preloaded.flat().length;
      expect(warmed).toBeGreaterThan(0);
      expect(warmed).toBeLessThanOrEqual(40);
      perModel.push(warmed);
    }
    expect(perModel[2]).toBe(40);

    preloaded.length = 0;
    warmVaultThumbs(makeMedia(50, "m20-live"), "m20-live", { mirror: false, budget: 40 });
    vi.runAllTimers();
    expect(preloaded.flat()).toHaveLength(12);

    preloaded.length = 0;
    warmVaultThumbs(makeMedia(50, "m19"), "m19", { mirror: true, budget: 40 });
    vi.runAllTimers();
    expect(preloaded.flat()).toHaveLength(0);
  });

  it("warms the fan's saved folder plus top used folders using saved type/sort from local mirror only (zero OF calls) and skips already-cached multi-page folders", async () => {
    saveFanState("acc-1", 42, { listId: 901, sort: "oldest", type: "video" });
    for (let i = 0; i < 5; i++) bumpAccountCount("acc-1", 200);
    for (let i = 0; i < 3; i++) bumpAccountCount("acc-1", 300);
    bumpAccountCount("acc-1", 400);

    expect(pickWarmFolders("acc-1", 42, 3)).toEqual([901, 200, 300]);

    const qc = makeTestQueryClient();
    qc.setDefaultOptions({
      ...qc.getDefaultOptions(),
      queries: { ...qc.getDefaultOptions().queries, gcTime: Infinity },
    });
    const cachedMq = mirrorItemsQuery({ accountId: "acc-1", ofFolderId: 300, type: "video", sort: "oldest" });
    qc.setQueryData(cachedMq.queryKey, {
      pages: [
        { list: [{ id: 1, type: "photo" }], hasMore: true, source: "mirror" },
        { list: [{ id: 2, type: "photo" }], hasMore: false, source: "mirror" },
      ],
      pageParams: [0, 40],
    });
    vi.advanceTimersByTime(60_000);

    warmAccountMirrorFolders(qc, "acc-1", 42, 3);
    await vi.runAllTimersAsync();

    const called = relayGet.mock.calls.map(([p, ctx]) => [p as string, ctx?.priority]);
    expect(called).toHaveLength(2);
    expect(called[0][0]).toContain("/admin/vault-ai/items?");
    expect(called[0][0]).toContain("of_folder_id=901");
    expect(called[0][0]).toContain("type=video");
    expect(called[0][0]).toContain("sort=oldest");
    expect(called[1][0]).toContain("of_folder_id=200");
    expect(called[1][0]).toContain("type=video");
    expect(called[1][0]).toContain("sort=oldest");
    for (const [path, prio] of called) {
      expect(path).not.toContain("/api/of/");
      expect(prio).toBe("background");
    }
  });

  it("pauses thumbnail trickle while tab is hidden and resumes when visible again", () => {
    let hidden = true;
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    try {
      warmVaultThumbs(makeMedia(20, "vis"), "vis", { mirror: true, budget: 20 });
      vi.runAllTimers();
      expect(preloaded.flat()).toHaveLength(0);

      hidden = false;
      document.dispatchEvent(new Event("visibilitychange"));
      vi.runAllTimers();
      expect(preloaded.flat()).toHaveLength(20);
    } finally {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
    }
  });
});
