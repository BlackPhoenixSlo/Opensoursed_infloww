import { ofSearchCopy } from "@/components/vault/VaultManagePanel";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { EXTRAS_OVERFLOW_LABEL } from "@/lib/openinflowwwwExtras";
import type { VaultList, VaultMedia } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

type Tile = VaultMedia & { _ai?: Record<string, unknown> };
const h = vi.hoisted(() => {
  const BEACH = { id: 29271410, name: "Beach", type: "custom", hasMedia: true };
  return {
    standardList: [] as { id: number; kind: "photo" | "video"; slug: string; name: string; items: number; priceable: boolean }[],
    mirrorOptions: vi.fn(),
    liveOptions: vi.fn(),
    BEACH,
    FOLDERS: [BEACH],
    ALL: [
      {
        id: 1, type: "photo", createdAt: "2024-05-27T12:00:00Z",
        listStates: [
          { id: 29271410, type: "custom", name: "Beach", hasMedia: true },
          { id: 5, type: "custom", name: "Not in it", hasMedia: false },
        ],
        _ai: {
          description: "old desc", tags: ["a", "b"], describe_status: "described", suggested_price_cents: 1250,
          jev_ai: { lane: "$50", breasts: "bare", crotch: "thong_covered", butt: "not_visible", penetration: "n" },
          fields: {
            acts: ["posing"], _prompt_version: "v2",
            _jev: {
              v: 8, status: "ok", lane5: "$50", lane: "$50", settled: true, breasts_bare: true, crotch_bare: false,
              penetration: "n", state: { breasts: "bare", crotch: "thong_covered", butt: "not_visible" },
              nn: { B: 0.91, G: 0.04 }, feet_subject: 0.12, tags: { outfit: "lingerie", toy_any: false },
              P: { feet_focus: 0.12 }, passes: ["1"], tok: 1234, px: [800, 1200], at: "2026-11-11T10:00:00Z",
              C: { toy: { none: 1 } },
            },
          },
        },
      },
      { id: 2, type: "photo" },
      { id: 3, type: "video", _ai: { fields: { _jev: { v: 8, status: "error", at: "2026-11-11T10:00:00Z" } } } },
    ] as Tile[],
    IN_BEACH: [{ id: 10, type: "photo" }] as Tile[],
    describeMedia: vi.fn(),
    addToOfFolder: vi.fn(),
    patch: vi.fn(),
    searchingOf: false,
    ofFailed: false,
    ofRetry: vi.fn(),
    placeholder: false,
    mirrorItems: [] as Tile[],
    get: vi.fn(),
    summary: { data: { count: 0 } as { count: number; complete?: boolean }, isLoading: false },
    access: { isLoading: false, isError: false } as { isLoading: boolean; isError: boolean; data?: { restricted: boolean } },
  };
});
const AID = "1000001";
const { BEACH } = h;

vi.mock("next/navigation", async (orig) => ({
  ...(await orig<typeof import("next/navigation")>()),
  usePathname: () => "/growth/vault-pro",
}));
vi.mock("@/components/vault/VaultAccount", () => ({
  useVaultAccountId: () => "1000001",
  useVaultAccount: () => ({ account: { id: "1000001", nickname: "Amy" } }),
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: [{ id: "1000001" }], watchers: [] } }),
}));
vi.mock("@/lib/relay", async (orig) => {
  const mod = await orig<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, patch: h.patch, post: vi.fn(), get: h.get } };
});
vi.mock("@/hooks/useStandardFolders", () => ({
  standardFoldersKey: (id: string) => ["vault-standard-folders", id],
  useStandardFolders: () => ({ data: { list: h.standardList, pending: 0 }, refresh: () => {}, syncing: false }),
}));
vi.mock("@/hooks/useVaultSettings", async (orig) => {
  const mod = await orig<typeof import("@/hooks/useVaultSettings")>();
  return {
    ...mod,
    useVaultSettings: (id: string) =>
      ({ ...mod.useVaultSettings(id, false), data: { folder_price_final: true, standard_folders: true } }),
  };
});
vi.mock("@/components/vault/VaultSettingsSwitches", () => ({ default: () => null }));
vi.mock("@/components/vault/VaultStandardFolders", () => ({
  default: ({ folders, onSelect }: { folders: { id: number; name: string }[]; onSelect: (folder: unknown) => void }) =>
    <div>{folders.map((f) => <button key={f.id} onClick={() => onSelect(f)}>standard:{f.name}</button>)}</div>,
}));
vi.mock("@/hooks/useVaultMedia", async (orig) => {
  const mod = await orig<typeof import("@/hooks/useVaultMedia")>();
  const lists = { data: { list: h.FOLDERS }, isLoading: false, isError: false, refetch: () => {} };
  return {
    ...mod,
    useVaultLists: () => lists,
    useChatterFolderAccess: () => h.access,
    useVaultMedia: (o: { listId: unknown; type: string; enabled?: boolean }) => { h.liveOptions(o); return ({
      items: (o.listId == null ? h.ALL : h.IN_BEACH).filter((m) => o.type === "all" || m.type === o.type),
      hasMore: false, isLoading: false, isFetchingNextPage: false, isPlaceholderData: h.placeholder, error: null,
      loadMore: () => {},
    }); },
  };
});
vi.mock("@/hooks/useVaultCache", async (orig) => {
  const mod = await orig<typeof import("@/hooks/useVaultCache")>();
  const plan = { data: undefined, refetch: () => {} };
  return {
    ...mod,
    useVaultCacheSummary: () => h.summary,
    useDescribePlan: () => plan,
    useOfFoldersMirror: () => ({ data: undefined }),
    useMirrorItems: (o: unknown) => { h.mirrorOptions(o); return ({
      items: h.mirrorItems, hasMore: false, isLoading: false, isFetchingNextPage: false, error: null, loadMore: () => {},
    }); },
    describeMedia: h.describeMedia,
    addToOfFolder: h.addToOfFolder,
    useOfSearch: (_a: string, q: string, on: boolean) => ({ searching: on && !!q && h.searchingOf,
                                                            failed: on && !!q && h.ofFailed, retry: h.ofRetry }),
  };
});
vi.mock("@/hooks/useVaultSweep", async (orig) => {
  const mod = await orig<typeof import("@/hooks/useVaultSweep")>();
  return { ...mod, useVaultSweep: () => ({ busy: false, progress: null, start: () => {} }) };
});
vi.mock("@/components/vault/VaultFolderRail", () => ({
  default: ({ folders, onSelect, standardRows }: { folders: VaultList[]; onSelect: (id: unknown) => void; standardRows?: React.ReactNode }) => (
    <nav>
      {standardRows}
      <button type="button" onClick={() => onSelect(null)}>rail:All media</button>
      <button type="button" onClick={() => onSelect(4242)}>rail:not loaded</button>
      {folders.map((f) => (
        <button key={String(f.id)} type="button" onClick={() => onSelect(f.id)}>rail:{f.name}</button>
      ))}
    </nav>
  ),
  FolderCounts: () => null,
}));
vi.mock("@/components/vault/VaultTile", () => ({
  default: ({ media, selectMode, checked, onClick, onCheck }: {
    media: VaultMedia; selectMode: boolean; checked: boolean;
    onClick: (m: VaultMedia) => void; onCheck: (m: VaultMedia) => void;
  }) => (
    <div>
      <button type="button" aria-pressed={checked} onClick={() => (selectMode ? onCheck(media) : onClick(media))}>
        tile {media.id}
      </button>
      <span
        role="checkbox"
        aria-checked={checked}
        aria-label={`Select media #${media.id}`}
        onClick={(e) => {
          e.stopPropagation();
          onCheck(media);
        }}
      />
    </div>
  ),
}));
vi.mock("@/components/vault/VaultPreviewMedia", () => ({ default: () => null }));
vi.mock("@/components/chat/VaultPicker", () => ({ VaultVideoPreview: () => null }));

import { VaultBrowseMemory } from "./VaultBrowseMemory";
import { VaultDownloadHost } from "./VaultDownloadHost";
import VaultManagePanel, { FOLDER_LOADING, preloadVaultOverlays } from "./VaultManagePanel";

const renderPanel = (extrasOpen = false, onCloseExtras = () => {}) =>
  renderWithProviders(
    <VaultDownloadHost><VaultBrowseMemory><VaultManagePanel extrasOpen={extrasOpen} onCloseExtras={onCloseExtras} /></VaultBrowseMemory></VaultDownloadHost>,
  );

beforeAll(async () => {
  await Promise.all([import("./VaultDownloadPanel"), preloadVaultOverlays()]);
  const { unmount } = renderWithProviders(<VaultDownloadHost>{null}</VaultDownloadHost>);
  await act(() => new Promise((r) => setTimeout(r, 0)));
  unmount();
});

beforeAll(() => {
  globalThis.IntersectionObserver = class {
    observe() {}
    disconnect() {}
  } as unknown as typeof IntersectionObserver;
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as
    unknown as typeof window.matchMedia;
});
beforeEach(() => {
  h.standardList = [];
  h.mirrorOptions.mockClear();
  h.liveOptions.mockClear();
  h.summary.data = { count: 0 };
  h.searchingOf = false;
  h.ofFailed = false;
  h.ofRetry.mockReset();
  h.placeholder = false;
  h.mirrorItems = [];
  h.access = { isLoading: false, isError: false };
  h.describeMedia.mockReset();
  h.addToOfFolder.mockReset().mockResolvedValue({});
  h.patch.mockReset().mockResolvedValue({ item: {}, locked: [] });
  h.get.mockReset();
});
afterEach(cleanup);

const click = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const selectionBar = () => screen.queryByText("Selected");
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

describe("selection across a change of view", () => {
  it("while the live grid still shows the previous folder's tiles, none of them can be ticked (#430)", () => {
    renderPanel();
    click("rail:Beach");
    h.placeholder = true;
    click("Select");
    click("tile 10");
    expect(selectionBar()).toBeNull();
    expect(screen.getByRole("button", { name: "Select all" })).toBeDisabled();
  });

  it("switching folder clears the ticks, and Add to category sends only what is ticked now", async () => {
    renderPanel();
    click("Select");
    click("tile 1");
    click("tile 2");
    expect(selectionBar()).toBeInTheDocument();

    click("rail:Beach");
    expect(selectionBar()).toBeNull();

    click("tile 10");
    click("Add to category");
    click("Beach");
    await flush();
    expect(h.addToOfFolder).toHaveBeenCalledTimes(1);
    expect(h.addToOfFolder).toHaveBeenCalledWith(AID, BEACH.id, [10]);
  });

  it("the Photo / Video filter keeps the ticks; Download selected takes every one (hidden too), then clears them", async () => {
    const fetched: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (u: string) => {
      fetched.push(u);
      return new Response(new Uint8Array(2), { status: 200, headers: { "content-length": "2" } });
    }));
    const root = {
      getDirectoryHandle: async () => root,
      getFileHandle: async () => ({ createWritable: async () => new WritableStream<Uint8Array>() }),
    };
    (window as unknown as { showDirectoryPicker: unknown }).showDirectoryPicker = vi.fn(async () => root);
    vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      renderPanel();
      click("Photo");
      click("Select");
      click("tile 1");
      click("Video");
      expect(screen.queryByRole("button", { name: "tile 1" })).toBeNull();
      click("tile 3");
      const count = () => screen.queryByTestId("selection-count");
      expect(count()).toHaveTextContent(/^2 selected · 1 hidden by filter$/);
      click("All");
      expect(count()).toHaveTextContent(/^Selected\s*2$/);
      click("Video");
      click("Download selected");
      await waitFor(() => expect(count()).toBeNull());
      await waitFor(() => expect(fetched.length).toBe(2));
      expect(fetched.map((u) => new URL(u, "http://x").searchParams.get("media_id")).sort()).toEqual(["1", "3"]);
    } finally {
      delete (window as unknown as { showDirectoryPicker?: unknown }).showDirectoryPicker;
      vi.unstubAllGlobals();
      vi.restoreAllMocks();
    }
  });
});

describe("the item editor under a Re-describe", () => {
  const redescribe = () => h.describeMedia.mockResolvedValue({
    media_id: 1, ok: true, status: "described", description: "new desc", tags: ["x", "y"],
  });
  const descBox = () => screen.getByPlaceholderText("Full description…") as HTMLTextAreaElement;
  const chips = () => screen.queryAllByRole("button", { name: /^Remove hashtag / }).map((b) => b.getAttribute("aria-label")!.slice(15));
  const saveBtn = () => screen.getByRole("button", { name: "Save & lock" });

  it("shows the new description, and nothing reads as edited", async () => {
    redescribe();
    renderPanel();
    click("tile 1");
    expect(descBox().value).toBe("old desc");
    click("Re-describe");
    await flush();
    expect(descBox().value).toBe("new desc");
    expect(chips()).toEqual(["x", "y"]);
    expect(saveBtn()).toBeDisabled();
  });

  it("keeps the operator's edit, and Save & lock sends only that field", async () => {
    redescribe();
    renderPanel();
    click("tile 1");
    fireEvent.change(descBox(), { target: { value: "mine" } });
    click("Re-describe");
    await flush();
    expect(descBox().value).toBe("mine");
    click("Save & lock");
    await flush();
    expect(h.patch).toHaveBeenCalledWith(
      "/admin/vault-ai/items/1", { account_id: AID, fields: { description: "mine" } }, { accountId: AID },
    );
    await waitFor(() => expect(screen.getByText("Saved — locked 1 field")).toBeInTheDocument());
  });
});

describe("the item editor's price", () => {
  it("letters in the price box are not a $0 price", async () => {
    renderPanel();
    click("tile 1");
    fireEvent.change(screen.getByTitle(/Your price for this media/), { target: { value: "abc" } });
    // Bug: "abc" → "" → Number("") === 0, so Save sent suggested_price_cents: 0 and locked it.
    fireEvent.click(screen.getByRole("button", { name: "Save & lock" }));
    await flush();
    expect(h.patch).not.toHaveBeenCalled();
  });
});

describe("the Extras drawer's full download", () => {
  const button = () => screen.getByTestId("vault-extras-download");
  const closeExtras = vi.fn();
  const render = () => renderPanel(true, closeExtras);
  beforeEach(() => {
    closeExtras.mockReset();
    (window as { showDirectoryPicker?: unknown }).showDirectoryPicker = () => Promise.resolve(null);
  });
  afterEach(() => {
    delete (window as { showDirectoryPicker?: unknown }).showDirectoryPicker;
  });

  it.each([
    { who: "owner", access: { isLoading: false, isError: false }, off: false },
    { who: "unrestricted chatter", access: { isLoading: false, isError: false, data: { restricted: false } }, off: false },
    { who: "restricted chatter", access: { isLoading: false, isError: false, data: { restricted: true } }, off: true },
    { who: "chatter, folder access not read yet", access: { isLoading: true, isError: false }, off: true },
    { who: "chatter, folder access read failed", access: { isLoading: false, isError: true }, off: true },
  ])("$who: off=$off", ({ access, off }) => {
    h.summary.data = { count: 12, complete: false };
    h.access = access;
    render();
    expect(screen.getByRole("dialog", { name: EXTRAS_OVERFLOW_LABEL })).toContainElement(button());
    expect(button()).toHaveTextContent("Download full vault");
    if (off) {
      expect(button()).toBeDisabled();
      expect(button()).toHaveAttribute("title", "Your access is by folder: download a folder");
    } else {
      expect(button()).toBeEnabled();
    }
  });

  it("follows the selected folder: a restricted chatter can download the folder it sees", () => {
    h.access = { isLoading: false, isError: false, data: { restricted: true } };
    render();
    expect(button()).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "rail:Beach" }));
    expect(button()).toHaveTextContent("Download full folder");
    expect(button()).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "rail:All media" }));
    expect(button()).toHaveTextContent("Download full vault");
  });

  it("a selected folder not in the loaded list: off, says why, a click starts nothing", () => {
    h.access = { isLoading: false, isError: false };
    render();
    fireEvent.click(screen.getByRole("button", { name: "rail:not loaded" }));
    expect(button()).toHaveTextContent("Download full folder");
    expect(button()).toBeDisabled();
    expect(button()).toHaveAttribute("title", FOLDER_LOADING);
    fireEvent.click(button());
    expect(screen.queryByLabelText("Vault download")).toBeNull();
    expect(closeExtras).not.toHaveBeenCalled();
  });

  it.each<[string, string, string | null]>([
    ["a resolved folder: on", "rail:Beach", null],
    ["a folder not in the loaded list: off", "rail:not loaded", FOLDER_LOADING],
  ])("Download selected in %s", (_n, railClick, off) => {
    h.access = { isLoading: false, isError: false };
    render();
    fireEvent.click(screen.getByRole("button", { name: railClick }));
    fireEvent.click(screen.getByRole("button", { name: "Select" }));
    fireEvent.click(screen.getByRole("button", { name: "tile 10" }));
    const dlSel = screen.getByRole("button", { name: "Download selected" });
    if (off) {
      expect(dlSel).toBeDisabled();
      expect(dlSel).toHaveAttribute("title", off);
    } else {
      expect(dlSel).toBeEnabled();
    }
  });

  it("a run busy, the scope off: the drawer item and the selection bar say Download, the title why", async () => {
    (window as { showDirectoryPicker?: unknown }).showDirectoryPicker = () => Promise.resolve({});
    h.access = { isLoading: false, isError: false };
    h.get.mockImplementation((p: string) => (String(p).startsWith("/admin/vault-ai/download/info")
      ? Promise.resolve({ direct: false }) : new Promise(() => {})));
    h.standardList = [{ id: 501, kind: "photo", slug: "beach", name: "Photos Beach", items: 1, priceable: true }];
    render();
    fireEvent.click(button());
    await waitFor(() => expect(button()).toHaveTextContent("Add full vault to queue"));
    click("standard:Photos Beach");
    expect(button()).toHaveTextContent("Download full folder");
    expect(button()).toHaveAttribute("title", "Select media to download from this category");
    click("rail:not loaded");
    click("Select");
    click("tile 10");
    const dlSel = screen.getByRole("button", { name: "Download selected" });
    expect(dlSel).toBeDisabled();
    expect(dlSel).toHaveAttribute("title", FOLDER_LOADING);
  });

  it.each<[string, string | null, string | null]>([
    ["All media: the whole vault", null, null],
    ["a selected folder: that folder", "rail:Beach", String(BEACH.id)],
  ])("%s", async (_n, railClick, listId) => {
    (window as { showDirectoryPicker?: unknown }).showDirectoryPicker = () => Promise.resolve({});
    h.summary.data = { count: 12, complete: false };
    h.access = { isLoading: false, isError: false };
    h.get.mockResolvedValue({ list: [], hasMore: false });
    render();
    if (railClick) fireEvent.click(screen.getByRole("button", { name: railClick }));
    fireEvent.click(button());
    expect(closeExtras).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(h.get.mock.calls.some(([p]) => String(p).startsWith("/api/of/v2/vault/media?"))).toBe(true));
    const listing = h.get.mock.calls.map(([p]) => String(p)).filter((p) => p.startsWith("/api/of/v2/vault/media?"));
    expect(listing.map((p) => new URLSearchParams(p.split("?")[1]).get("list_id"))).toEqual([listId]);
  });

  it("while Chrome's picker is open, says Desktop/Documents/Downloads themselves are refused; gone once closed", async () => {
    let close!: (v: null) => void;
    (window as { showDirectoryPicker?: unknown }).showDirectoryPicker = () => new Promise((r) => { close = r; });
    h.summary.data = { count: 12, complete: false };
    h.access = { isLoading: false, isError: false };
    render();
    fireEvent.click(button());
    expect(await screen.findByTestId("dl-pick-hint")).toHaveTextContent(/New Folder/);
    expect(button()).toBeDisabled();
    close(null);
    await flush();
    expect(screen.queryByTestId("dl-pick-hint")).toBeNull();
    expect(button()).toBeEnabled();
  });
});

describe("search while OF's own search runs", () => {
  it("an empty grid spins 'Searching OnlyFans…', not 'No data', until OF answered", async () => {
    h.summary.data = { count: 12, complete: true };
    h.searchingOf = true;
    const { rerender } = renderPanel();
    fireEvent.change(screen.getByPlaceholderText("Search media by PPV caption"), { target: { value: "leggings" } });
    expect(await screen.findByText("Searching OnlyFans…")).toBeInTheDocument();
    expect(screen.queryByText("No data")).toBeNull();
    h.searchingOf = false;
    rerender(<VaultDownloadHost><VaultBrowseMemory><VaultManagePanel /></VaultBrowseMemory></VaultDownloadHost>);
    expect(await screen.findByText("No data")).toBeInTheDocument();
    expect(screen.queryByText("Searching OnlyFans…")).toBeNull();
  });

  it("OF's search failed or ran out of time: an empty grid says so with a Retry, not 'No data'", async () => {
    h.summary.data = { count: 12, complete: true };
    h.ofFailed = true;
    renderPanel();
    fireEvent.change(screen.getByPlaceholderText("Search media by PPV caption"), { target: { value: "leggings" } });
    expect(await screen.findByText("OnlyFans search failed")).toBeInTheDocument();
    expect(screen.queryByText("No data")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(h.ofRetry).toHaveBeenCalledTimes(1);
  });

  it("with mirror hits already shown, a small line says more may come", async () => {
    h.summary.data = { count: 12, complete: true };
    h.mirrorItems = h.ALL;
    h.searchingOf = true;
    renderPanel();
    fireEvent.change(screen.getByPlaceholderText("Search media by PPV caption"), { target: { value: "leggings" } });
    expect(await screen.findByText("Searching OnlyFans for more…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "tile 1" })).toBeInTheDocument();
  });

  it("the live path (no mirror) never says it is searching OnlyFans: its listing is OF's search", async () => {
    h.searchingOf = true;
    renderPanel();
    fireEvent.change(screen.getByPlaceholderText("Search media by PPV caption"), { target: { value: "leggings" } });
    await flush();
    await new Promise((r) => setTimeout(r, 300));
    await flush();
    expect(screen.queryByText(/Searching OnlyFans/)).toBeNull();
    expect(screen.getByRole("button", { name: "tile 1" })).toBeInTheDocument();
  });
});

describe("the item popup", () => {
  const dialog = () => screen.queryByRole("dialog", { name: /^Media #/ });
  const descBox = () => screen.getByPlaceholderText("Full description…") as HTMLTextAreaElement;

  it("opens on a tile as a modal: date chip, folder chips, the four Infloww fields; More info closed", () => {
    renderPanel();
    click("tile 1");
    expect(dialog()).toHaveAccessibleName("Media #1");
    expect(screen.getByText("Media details")).toBeInTheDocument();
    expect(screen.getByText("May 27, 2024")).toBeInTheDocument();
    expect(screen.getByText("Beach", { selector: "span" })).toBeInTheDocument();
    expect(screen.queryByText("Not in it")).toBeNull();
    expect(descBox().value).toBe("old desc");
    expect(screen.getByTitle(/Your price for this media/)).toHaveValue("12.50");
    const more = screen.getByRole("button", { name: /More info/ });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("jev-reading")).toBeNull();
    expect(screen.queryByPlaceholderText("One-line PPV/DM caption…")).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Tier" })).toBeNull();
  });

  it("More info shows the Jev reading, the exposure / tier / caption / script and the AI rows; no [object Object]", () => {
    renderPanel();
    click("tile 1");
    click(/More info/);
    const jev = screen.getByTestId("jev-reading");
    expect(jev).toHaveTextContent("$50");
    expect(jev).toHaveTextContent("thong covered");
    expect(jev).toHaveTextContent("not visible");
    expect(jev).toHaveTextContent("B 91% · G 4%");
    expect(jev).toHaveTextContent("12%");
    expect(jev).toHaveTextContent("outfit: lingerie");
    expect(jev).toHaveTextContent("toy any: no");
    for (const k of ["tok", "passes", "1234", "800"]) expect(jev).not.toHaveTextContent(k);
    expect(screen.getByRole("combobox", { name: "Tier" })).toBeInTheDocument();
    expect(screen.getByPlaceholderText("One-line PPV/DM caption…")).toBeInTheDocument();
    expect(screen.getByText("posing")).toBeInTheDocument();
    expect(screen.queryByText(/prompt version/)).toBeNull();
    expect(dialog()).not.toHaveTextContent("[object Object]");
  });

  it("an item with no _jev shows no Jev block; a failed pass shows only its status", () => {
    renderPanel();
    click("tile 2");
    click(/More info/);
    expect(screen.queryByTestId("jev-reading")).toBeNull();
    click("Next item");
    expect(screen.getByRole("button", { name: /More info/ })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("jev-reading")).toHaveTextContent("status: error");
    expect(screen.getByTestId("jev-reading")).not.toHaveTextContent("lane");
  });

  it("‹ › and ← → step through the grid; the ends are off; keys typed into a field do not step", () => {
    renderPanel();
    click("tile 1");
    expect(screen.getByRole("button", { name: "Previous item" })).toBeDisabled();
    click("Next item");
    expect(dialog()).toHaveAccessibleName("Media #2");
    fireEvent.keyDown(dialog()!, { key: "ArrowRight" });
    expect(dialog()).toHaveAccessibleName("Media #3");
    expect(screen.getByRole("button", { name: "Next item" })).toBeDisabled();
    fireEvent.keyDown(descBox(), { key: "ArrowLeft" });
    expect(dialog()).toHaveAccessibleName("Media #3");
    fireEvent.keyDown(dialog()!, { key: "ArrowLeft" });
    expect(dialog()).toHaveAccessibleName("Media #2");
  });

  it("Escape and the backdrop close it", () => {
    renderPanel();
    click("tile 1");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(dialog()).toBeNull();
    click("tile 1");
    fireEvent.click(dialog()!.parentElement!);
    expect(dialog()).not.toBeNull();
    fireEvent.pointerDown(dialog()!.parentElement!);
    expect(dialog()).toBeNull();
  });

  it("with unsaved edits, Escape / ✕ / backdrop / stepping ask first; Cancel keeps the edit", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    try {
      renderPanel();
      click("tile 1");
      fireEvent.change(descBox(), { target: { value: "new desc" } });
      fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
      click("Close details");
      fireEvent.pointerDown(dialog()!.parentElement!);
      click("Next item");
      await flush();
      expect(ask).toHaveBeenCalledTimes(4);
      expect(dialog()).toHaveAccessibleName("Media #1");
      expect(descBox().value).toBe("new desc");
      ask.mockReturnValue(true);
      click("Close details");
      await flush();
      expect(dialog()).toBeNull();
    } finally {
      ask.mockRestore();
    }
  });

  it("a hashtag removed with × and one typed + Enter go in the save, and nothing else", async () => {
    renderPanel();
    click("tile 1");
    click("Remove hashtag a");
    const add = screen.getByRole("textbox", { name: "Add hashtag" });
    fireEvent.change(add, { target: { value: "beach" } });
    fireEvent.keyDown(add, { key: "Enter" });
    fireEvent.change(add, { target: { value: "sun," } });
    click("Save & lock");
    await flush();
    expect(h.patch).toHaveBeenCalledWith(
      "/admin/vault-ai/items/1", { account_id: AID, fields: { tags: "b, beach, sun" } }, { accountId: AID },
    );
  });

  it("More info: the Jev picker shows the AI's answers; a pick and a detail go in the save as `jev`", async () => {
    renderPanel();
    click("tile 1");
    click(/More info/);
    const lane = screen.getByRole("combobox", { name: "Jev price lane" }) as HTMLSelectElement;
    expect(lane.value).toBe("");
    expect(lane.options[0].textContent).toBe("auto: $50");
    expect((screen.getByRole("combobox", { name: "Jev butt" }) as HTMLSelectElement).options[0].textContent)
      .toBe("AI: not visible");
    expect(screen.queryByRole("combobox", { name: "Jev watermark" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "vulva" })).toBeNull();
    fireEvent.change(lane, { target: { value: "$100" } });
    click("Details");
    fireEvent.change(screen.getByRole("combobox", { name: "Jev watermark" }), { target: { value: "y" } });
    expect((screen.getByRole("combobox", { name: "Jev wears socks" }) as HTMLSelectElement).options[0].textContent)
      .toBe("None");
    click("Save & lock");
    await flush();
    expect(h.patch).toHaveBeenCalledWith(
      "/admin/vault-ai/items/1", { account_id: AID, fields: { jev: { lane: "$100", watermark: "y" } } },
      { accountId: AID },
    );
  });

  it("removing then re-adding the same hashtag is no edit", () => {
    renderPanel();
    click("tile 1");
    click("Remove hashtag b");
    const add = screen.getByRole("textbox", { name: "Add hashtag" });
    fireEvent.change(add, { target: { value: "b" } });
    fireEvent.keyDown(add, { key: "Enter" });
    expect(screen.getByRole("button", { name: "Save & lock" })).toBeDisabled();
  });
});


it("a standard category scopes the mirror and disables the live whole-vault fallback", () => {
  h.standardList = [{ id: 501, kind: "photo", slug: "beach", name: "Photos Beach", items: 1, priceable: true }];
  renderPanel();
  click("standard:Photos Beach");
  expect(h.mirrorOptions).toHaveBeenLastCalledWith(expect.objectContaining({
    internalFolderId: 501, ofFolderId: null, type: "photo", enabled: true,
  }));
  expect(h.liveOptions).toHaveBeenLastCalledWith(expect.objectContaining({ enabled: false }));
  click("rail:All media");
  expect(h.mirrorOptions).toHaveBeenLastCalledWith(expect.objectContaining({ internalFolderId: null }));
});

it("an unrestricted chatter's access loading → all keeps the hook order and shows the standard categories", () => {
  h.standardList = [{ id: 501, kind: "photo", slug: "beach", name: "Photos Beach", items: 1, priceable: true }];
  h.access = { isLoading: true, isError: false };
  const { rerender } = renderPanel();
  expect(screen.queryByRole("button", { name: "standard:Photos Beach" })).toBeNull();
  h.access = { isLoading: false, isError: false };
  rerender(<VaultDownloadHost><VaultBrowseMemory><VaultManagePanel /></VaultBrowseMemory></VaultDownloadHost>);
  expect(screen.getByRole("button", { name: "standard:Photos Beach" })).toBeInTheDocument();
});

describe("Vault search copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["searching", (p) => ofSearchCopy(p).searching, "onlyfans", "Searching OnlyFans…"],
    ["searching", (p) => ofSearchCopy(p).searching, "privacy", "Searching privacy.com.br…"],
    ["failed", (p) => ofSearchCopy(p).failed, "onlyfans", "OnlyFans search failed"],
    ["failed", (p) => ofSearchCopy(p).failed, "privacy", "privacy.com.br search failed"],
    ["more", (p) => ofSearchCopy(p).more, "onlyfans", "Searching OnlyFans for more…"],
    ["more", (p) => ofSearchCopy(p).more, "privacy", "Searching privacy.com.br for more…"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});

describe("table view toggle and toolbar cleanup", () => {
  beforeEach(() => {
    window.localStorage.removeItem("vaultView");
  });

  it("direct checkbox selection shows the selection bar while tile body click still opens preview", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select media #1" }));
    expect(screen.getByTestId("selection-count")).toHaveTextContent(/^Selected\s*1$/);
    expect(screen.queryByRole("dialog", { name: /^Media #/ })).toBeNull();

    click("tile 2");
    expect(screen.getByRole("dialog", { name: "Media #2" })).toBeInTheDocument();
  });

  it("switches between Grid view and Table view, rendering stats, duration, caption/ID, preview, and selection", async () => {
    const prevAll = h.ALL;
    h.ALL = [
      { ...prevAll[0] },
      { id: 3, type: "video", duration: 95 },
      { id: 4, type: "photo", _ai: { description: "internal note", suggested_caption: "miss me?" } },
    ];
    h.get.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/vault/media-stats")) {
        return {
          by_media: {
            "1": { sent: 14, priced: 10, unlocks: 4, unlock_rate: 0.4, last_sent_at: null },
            "3": { sent: 5, priced: 5, unlocks: 1, unlock_rate: 0.2, last_sent_at: null },
          },
        };
      }
      return null;
    });
    try {
      renderPanel();
      expect(screen.getByRole("button", { name: "tile 1" })).toBeInTheDocument();
      expect(screen.queryByRole("table", { name: "Vault media" })).toBeNull();

      const gridBtn = screen.getByRole("button", { name: "Grid view" });
      const tableBtn = screen.getByRole("button", { name: "Table view" });
      expect(gridBtn).toHaveAttribute("aria-pressed", "true");
      expect(tableBtn).toHaveAttribute("aria-pressed", "false");
      expect(tableBtn).toBeEnabled();

      fireEvent.click(tableBtn);
      expect(tableBtn).toHaveAttribute("aria-pressed", "true");
      expect(gridBtn).toHaveAttribute("aria-pressed", "false");
      expect(screen.queryByRole("button", { name: "tile 1" })).toBeNull();

      const table = screen.getByRole("table", { name: "Vault media" });
      await waitFor(() => expect(within(table).getByText("14")).toBeInTheDocument());
      expect(within(table).getByText("40%")).toBeInTheDocument();
      expect(within(table).getByText("old desc")).toBeInTheDocument();
      expect(within(table).getByText("#1")).toBeInTheDocument();
      expect(within(table).getByText("1:35")).toBeInTheDocument();
      expect(within(table).getByText("5")).toBeInTheDocument();
      expect(within(table).getByText("20%")).toBeInTheDocument();
      expect(within(table).getByText("#3")).toBeInTheDocument();
      expect(within(table).getByText("miss me?")).toBeInTheDocument();
      expect(within(table).queryByText("internal note")).toBeNull();

      fireEvent.click(within(table).getByText("old desc").closest("tr")!);
      expect(await screen.findByPlaceholderText("Full description…")).toBeInTheDocument();
      click("Close details");

      click("Select");
      fireEvent.click(within(table).getByText("#3").closest("tr")!);
      expect(selectionBar()).toBeInTheDocument();

      fireEvent.click(gridBtn);
      expect(screen.queryByRole("table", { name: "Vault media" })).toBeNull();
      expect(screen.getByRole("button", { name: "tile 1" })).toBeInTheDocument();
    } finally {
      h.ALL = prevAll;
    }
  });

  it("omits unbacked disabled placeholders from search type, sort popover, and Video tab", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("combobox", { name: "Search type" }));
    expect(screen.queryByText("Note")).toBeNull();
    expect(screen.queryByText("Hashtag")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Recent" }));
    const menu = screen.getByRole("menu");
    const labels = Array.from(menu.querySelectorAll("[role^=menuitem]")).map((el) => el.textContent);
    expect(labels).toEqual(["All time", "Recent", "Ascending", "Descending"]);

    click("Video");
    expect(screen.queryByText("Video length:")).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Video length" })).toBeNull();
  });
});
