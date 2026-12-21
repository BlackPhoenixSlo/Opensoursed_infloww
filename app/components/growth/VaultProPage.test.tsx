import { preloadVaultOverlays } from "@/components/vault/VaultManagePanel";
import { sessionDroppedText } from "@/components/growth/VaultProPage";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeAll, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
const platform = vi.hoisted(() => ({ current: "onlyfans" as "onlyfans" | "fansly" }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<typeof import("next/navigation")>()),
  usePathname: () => "/growth/vault-pro",
}));
vi.mock("@/hooks/useCan", async () => {
  const { can } = await import("@/lib/platform");
  return { useCan: (_: unknown, cap: Parameters<typeof can>[1]) => can(platform.current, cap), useAccountPlatform: () => platform.current };
});
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(),
      delete: vi.fn(), uploadFile: vi.fn(), uploadForm: vi.fn(),
    },
  };
});
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/UserContext")>()),
  useUser: () => ({ user: { user_id: "owner-1" } }),
}));
const dlRun = vi.hoisted(() => ({
  sink: undefined as "folder" | undefined,
  calls: [] as Array<{ a: { accountId: string; creator: string; label: string }; signal: AbortSignal }>,
}));
vi.mock("@/components/vault/vaultDownload", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/components/vault/vaultDownload")>();
  return {
    ...mod,
    downloadSink: () => dlRun.sink ?? mod.downloadSink(),
    startDownload: (a: { accountId: string; creator: string; label: string; mode: "vault" },
      d: { send: (x: unknown) => void; signal: AbortSignal }, kind: "folder",
      started: (s: unknown, attempt: number, root: unknown) => void) => {
      dlRun.calls.push({ a, signal: d.signal });
      d.send({ type: "start", mode: a.mode, label: a.label, accountId: a.accountId, creator: a.creator, sink: kind });
      started(async () => null, 1, {});
      return new Promise(() => {});
    },
  };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/ChatterContext")>()),
  useChatter: () => ({ chatter: null }),
}));

import VaultProPage from "@/components/growth/VaultProPage";
import { VaultDownloadHost } from "@/components/vault/VaultDownloadHost";
import { relay } from "@/lib/relay";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { copyPlatformName, PLATFORM_KEY, resetPlatformForTests, setPlatform, type Platform } from "@/lib/platform";
import { renderWithProviders } from "@/test-utils";
import { DOWNLOAD_OFF, SHARE_MODE_OFF } from "@/components/vault/vaultDownloadReducer";

const Page = () => <VaultDownloadHost><VaultProPage /></VaultDownloadHost>;

beforeAll(async () => {
  await import("@/components/vault/VaultDownloadPanel");
  const { unmount } = renderWithProviders(<VaultDownloadHost>{null}</VaultDownloadHost>);
  await act(() => new Promise((r) => setTimeout(r, 0)));
  unmount();
});

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayPut = relay.put as unknown as Mock;
const relayPatch = relay.patch as unknown as Mock;
const relayDelete = relay.delete as unknown as Mock;


const CAPTURE = readFileSync(
  resolve(__dirname, "../../../docs/infloww-layouts/growth-vault-pro.md"),
  "utf8",
);

function expectInCapture(id: string, label: string) {
  const row = CAPTURE.split("\n").find((l) => l.startsWith(`| ${id} |`));
  expect(row, `capture row ${id}`).toBeTruthy();
  expect(row, `capture row ${id} holds "${label}"`).toContain(label);
}

function expectBefore(a: Element, b: Element) {
  expect(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
}


const A = { id: "1000001", nickname: "Creator A", has_session: true };
const B = { id: "1000002", nickname: "Creator B", has_session: true };
const FOLDERS = [
  { id: 11, name: "Folder one", type: "custom", hasMedia: true, photosCount: 3, videosCount: 1, gifsCount: 0, audiosCount: 0 },
  { id: 12, name: "Folder two", type: "custom", hasMedia: false, photosCount: 0, videosCount: 0, gifsCount: 0, audiosCount: 0 },
];
const ALL = { photosCount: 7, videosCount: 5, gifsCount: 2, audiosCount: 1, medias: [{ id: 1, type: "photo", url: "https://cdn/signed" }] };
const ALL_NO_VIDEO = { ...ALL, videosCount: 0, audiosCount: 0 };
let listsAll: typeof ALL | undefined = ALL;

const FV = { id: "f1c7a5e0-0000-4000-8000-000000000001", nickname: "Fanvue Fiona", has_session: true, platform: "fanvue" };
let roster: Array<typeof A & { platform?: string }> = [A, B];

beforeAll(async () => {
  await preloadVaultOverlays();
});

beforeEach(() => {
  dlRun.sink = undefined;
  roster = [A, B];
  listsAll = ALL;
  window.localStorage.clear();
  window.localStorage.setItem("vaultProOnboarding", JSON.stringify({ uploadPageStep: "1" }));
  for (const m of [relayGet, relayPost, relayPut, relayPatch, relayDelete]) m.mockReset();
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    if (p === "/admin/accounts") return Promise.resolve({ accounts: roster, active_account_id: null });
    if (p.startsWith("/api/of/v2/vault/lists")) return Promise.resolve({ list: FOLDERS, hasMore: false, all: listsAll });
    if (p.startsWith("/api/of/v2/vault/media")) return Promise.resolve({ list: [], hasMore: false });
    if (p.startsWith("/api/of/v2/vault/upload/status")) return Promise.resolve({ running: false });
    if (p.startsWith("/admin/vault-ai/cache/summary")) return Promise.resolve({ count: 0, running: false, last_run: null });
    return Promise.resolve({});
  });
  relayPost.mockResolvedValue({});
  relayDelete.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  platform.current = "onlyfans";
});

async function mount() {
  renderWithProviders(<Page />);
  await waitFor(() => expect(within(rail()).getByText("Folder one")).toBeTruthy());
}

const tools = () => screen.getByTestId("vault-tools");
const heading = () => screen.getByRole("heading", { level: 1, name: "Vault Pro" });
const creatorSelect = () => screen.getByRole("combobox", { name: "Creator" }) as HTMLSelectElement;
const pickedName = () => creatorSelect().selectedOptions[0]?.textContent ?? "";
function pickCreator(name: string) {
  const opt = within(creatorSelect()).getByRole("option", { name }) as HTMLOptionElement;
  fireEvent.change(creatorSelect(), { target: { value: opt.value } });
}
function openTools() {
  fireEvent.click(screen.getByRole("button", { name: "Tools" }));
}

function rail(): HTMLElement {
  return screen.getAllByText("All media").map((el) => el.closest("aside")).find(Boolean) as HTMLElement;
}

function railRow(name: string): HTMLElement {
  return within(rail()).getByText(name).closest("[role=button]") as HTMLElement;
}

describe("Vault Pro header, tools and rail, grid-first", () => {
  it("opens on the title, a Creator dropdown, Add media and Tools, then straight into the box", async () => {
    await mount();
    expect(pickedName()).toBe("Creator A");
    const shell = heading().closest(".max-w-shell") as HTMLElement;
    expect(shell.className).toContain("mx-auto");
    const add = screen.getByRole("button", { name: "Add media" });
    const toolsBtn = screen.getByRole("button", { name: "Tools" });
    expect(add).toHaveAttribute("aria-expanded", "false");
    expect(toolsBtn).toHaveAttribute("aria-expanded", "false");
    expectBefore(heading(), creatorSelect());
    expectBefore(creatorSelect(), add);
    expectBefore(add, toolsBtn);
    expectBefore(toolsBtn, rail());
    expect(screen.queryByRole("list", { name: "Upload steps" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Collect all" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Learn" })).toBeNull();
  });

  it("Add media and Tools each reveal the existing card and tools above the box, and hide them again", async () => {
    await mount();
    fireEvent.click(screen.getByRole("button", { name: "Add media" }));
    const steps = await screen.findByRole("list", { name: "Upload steps" });
    expect(screen.getByRole("button", { name: "Add media" })).toHaveAttribute("aria-expanded", "true");
    expectBefore(steps, rail());
    openTools();
    expect(screen.getByRole("button", { name: "Collect all" })).toBeTruthy();
    expectBefore(tools(), rail());
    fireEvent.click(screen.getByRole("button", { name: "Add media" }));
    openTools();
    expect(screen.queryByRole("list", { name: "Upload steps" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Collect all" })).toBeNull();
  });

  it("keeps a pending Drive-only import and its failure visible", async () => {
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) =>
      path.startsWith("/api/of/v2/vault/upload/status")
        ? Promise.resolve({ running: false, drive_import_configured: true })
        : base(path, ctx));
    let fail!: (error: Error) => void;
    (relay.uploadForm as Mock).mockReturnValueOnce(new Promise((_, reject) => { fail = reject; }));
    await mount();
    const add = screen.getByRole("button", { name: "Add media" });
    fireEvent.click(add);
    const drive = await screen.findByText(/Import from Google Drive/, { selector: "summary" });
    fireEvent.click(drive);
    fireEvent.change(drive.parentElement!.querySelector("textarea")!, {
      target: { value: "https://drive.google.com/drive/folders/example" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Start import/ }));
    await waitFor(() => expect(relay.uploadForm).toHaveBeenCalled());
    fireEvent.click(add);
    expect(drive).toBeVisible();
    fail(new Error("Drive unavailable"));
    expect(await screen.findByText(/Drive unavailable/)).toBeVisible();
  });

  it("keeps Add media open while an upload runs", async () => {
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) =>
      String(path).startsWith("/api/of/v2/vault/upload/status")
        ? Promise.resolve({ running: true, total: 3, done: 1 })
        : base(path, ctx));
    await mount();
    expect(await screen.findByRole("list", { name: "Upload steps" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add media" })).toHaveAttribute("aria-expanded", "true");
  });

  it("leaves Add media open with its result once an upload it forced open ends", async () => {
    const base = relayGet.getMockImplementation()!;
    let running = true;
    relayGet.mockImplementation((path: string, ctx?: unknown) =>
      String(path).startsWith("/api/of/v2/vault/upload/status")
        ? Promise.resolve(running ? { running: true, total: 3, done: 1 } : { running: false, total: 3, done: 3 })
        : base(path, ctx));
    await mount();
    const steps = await screen.findByRole("list", { name: "Upload steps" });
    const add = screen.getByRole("button", { name: "Add media" });
    fireEvent.click(add);
    expect(add).toHaveAttribute("aria-expanded", "true");
    running = false;
    await waitFor(() => expect(relayGet.mock.calls.filter(([p]) => String(p).includes("upload/status")).length).toBeGreaterThan(1), { timeout: 4000 });
    await waitFor(() => expect(screen.queryByText(/Uploading/i)).toBeNull());
    expect(add).toHaveAttribute("aria-expanded", "true");
    expect(steps).toBeVisible();
    fireEvent.click(add);
    expect(add).toHaveAttribute("aria-expanded", "false");
  });

  it("puts the rail and the grid in one bordered box of fixed height", async () => {
    await mount();
    const box = rail().parentElement as HTMLElement;
    for (const c of ["rounded-xl", "border", "overflow-hidden", "h-[70vh]", "md:h-[74vh]", "md:flex-row"]) {
      expect(box.className).toContain(c);
    }
    for (const c of ["md:w-56", "max-h-44", "overflow-y-auto", "hidden", "md:block"]) expect(rail().className).toContain(c);
  });

  it("drops the long description paragraph", async () => {
    await mount();
    expect(screen.queryByText(/Browse and organize/)).toBeNull();
  });

  it("opens the rail on All media, then the Folders row with sort, search and add, then the folders", async () => {
    await mount();
    const r = rail();
    const all = within(r).getByText("All media");
    const label = within(r).getByText("Folders");
    const sort = within(r).getByRole("button", { name: "Default" });
    expect(sort.getAttribute("title")).toMatch(/not read back\)$/);
    const one = within(r).getByText("Folder one");
    const two = within(r).getByText("Folder two");
    expectBefore(all, label);
    expectBefore(label, sort);
    expectBefore(sort, within(r).getByRole("button", { name: "Search" }));
    expectBefore(within(r).getByRole("button", { name: "New category" }), one);
    expectBefore(one, two);
    expect(railRow("Folder one").textContent).toContain("📁");
    expectBefore(r, screen.getByPlaceholderText("Search media…"));
  });

  it("shows each folder's counts, or \"empty\" when it has none", async () => {
    await mount();
    expectInCapture("growth-vault-pro#30", "\"empty\" when all are 0");
    expect(within(railRow("Folder two")).getByText("empty")).toBeTruthy();
    expect(within(railRow("Folder one")).queryByText("empty")).toBeNull();
    expect(within(railRow("Folder one")).getByText("3 photos · 1 video")).toBeTruthy();
  });

  it("draws no per-folder statistics line: no read reports them, so no dash placeholders", async () => {
    await mount();
    for (const name of ["Folder one", "Folder two"]) {
      const row = railRow(name);
      expect(within(row).queryByLabelText("Statistics")).toBeNull();
      expect(row.textContent).not.toContain("—");
    }
  });

  it("shows the whole vault's per-type counts (OF's `all`) on the All media row", async () => {
    listsAll = ALL_NO_VIDEO;
    await mount();
    const all = () => within(rail()).getByText("All media").closest("button") as HTMLElement;
    await waitFor(() => expect(all()).toHaveTextContent("7 photos · 2 GIFs"));
    expect(all().textContent).not.toContain("video");
    cleanup();
    listsAll = undefined;
    await mount();
    await waitFor(() => expect(all()).toHaveTextContent("0 items"));
  });

  it("counts unique unfiltered media when totals are missing and keeps them after switching folders", async () => {
    listsAll = undefined;
    vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) =>
      path.startsWith("/api/of/v2/vault/media")
        ? Promise.resolve({ list: path.includes("list_id=") ? [] : [...MEDIA, MEDIA[0], { id: 503, type: "photo" }], hasMore: false })
        : base(path, ctx));
    await mount();
    const counts = () => within(rail()).getByText("1 photo · 2 audio");
    await waitFor(() => expect(counts()).toBeVisible());
    fireEvent.click(railRow("Folder one"));
    await waitFor(() => expect(mediaReads().some((p) => p.has("list_id"))).toBe(true));
    expect(counts()).toBeVisible();
  });

  it("labels a partial vault as loaded instead of reporting a total", async () => {
    listsAll = undefined;
    vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) =>
      path.startsWith("/api/of/v2/vault/media")
        ? Promise.resolve({ list: MEDIA, hasMore: true })
        : base(path, ctx));
    await mount();
    expect(await within(rail()).findByText("2 loaded")).toBeVisible();
  });

  it("opens the sort popover with its options, in order", async () => {
    await mount();
    fireEvent.click(within(rail()).getByRole("button", { name: "Default" }));
    const menu = screen.getByRole("menu");
    const labels = ["Default", "Name", "Recent", "Media", "Custom", "Ascending", "Descending", "Customize order"];
    for (const l of labels) expectInCapture("growth-vault-pro#22", `"${l}"`);
    const items = Array.from(menu.querySelectorAll("[role^=menuitem]")).map((el) => el.textContent);
    expect(items).toEqual(labels);
  });

  it("names the row menu's items as before", async () => {
    await mount();
    fireEvent.click(within(railRow("Folder one")).getByRole("button", { name: "More" }));
    const items = within(screen.getByRole("menu")).getAllByRole("menuitem").map((el) => el.textContent);
    expectInCapture("growth-vault-pro#34", "Rename / Delete");
    expect(items).toEqual(["Rename", "Set price", "Delete", "Download folder"]);
    const dl = within(screen.getByRole("menu")).getByRole("menuitem", { name: "Download folder" });
    expect(dl).toBeDisabled();
    expect(dl).toHaveAttribute("title", DOWNLOAD_OFF);
  });

  it("filters the rail by folder name from its search, with no relay call", async () => {
    await mount();
    const calls = relayGet.mock.calls.length;
    fireEvent.click(within(rail()).getByRole("button", { name: "Search" }));
    const input = within(rail()).getByPlaceholderText("Search");
    expect(input).toHaveAttribute("maxLength", "100");
    fireEvent.change(input, { target: { value: "two" } });
    expect(within(rail()).queryByText("Folder one")).toBeNull();
    expect(within(rail()).getByText("Folder two")).toBeTruthy();
    expect(relayGet.mock.calls.length).toBe(calls);
  });
});

describe("the tools row's full download", () => {
  const dl = () => within(tools()).getByTestId("vault-extras-download");
  afterEach(() => {
    delete (window as { showDirectoryPicker?: unknown }).showDirectoryPicker;
    delete (navigator as { canShare?: unknown }).canShare;
  });

  it("sits inline before Collect all, and names the vault or the selected folder", async () => {
    (window as { showDirectoryPicker?: unknown }).showDirectoryPicker = () => Promise.resolve(null);
    await mount();
    openTools();
    expect(screen.queryByRole("dialog")).toBeNull();
    expectBefore(dl(), within(tools()).getByRole("button", { name: "Collect all" }));
    expect(dl()).toHaveTextContent("Download full vault");
    expect(dl()).toBeEnabled();
    fireEvent.click(railRow("Folder one"));
    await waitFor(() => expect(dl()).toHaveTextContent("Download full folder"));
    expect(dl()).toBeEnabled();
    fireEvent.click(within(rail()).getByText("All media"));
    await waitFor(() => expect(dl()).toHaveTextContent("Download full vault"));
  });

  it("is on a phone too, off with the desktop-only reason (share sheet only)", async () => {
    (navigator as { canShare?: unknown }).canShare = () => true;
    await mount();
    openTools();
    expect(dl()).toBeDisabled();
    expect(dl()).toHaveAttribute("title", SHARE_MODE_OFF);
    expect(dl().closest(".hidden")).toBeNull();
  });

  it("is off with the browser reason where nothing can save", async () => {
    await mount();
    openTools();
    expect(dl()).toBeDisabled();
    expect(dl()).toHaveAttribute("title", DOWNLOAD_OFF);
  });

  it("while the model accounts are still read, there are no tools", async () => {
    relayGet.mockImplementation(() => new Promise(() => {}));
    renderWithProviders(<Page />);
    expect(screen.getByRole("status", { name: "Loading" })).toBeTruthy();
    expect(screen.queryByTestId("vault-tools")).toBeNull();
  });

  it("with no Creator, there are no tools", async () => {
    roster = [];
    renderWithProviders(<Page />);
    await screen.findAllByText("No model accounts with a live session.");
    expect(screen.queryByTestId("vault-tools")).toBeNull();
  });
});

describe("the upload guide (#118, #119)", () => {
  const seen = () => JSON.parse(window.localStorage.getItem("vaultProOnboarding") || "{}");
  const tour = () => screen.queryByRole("dialog", { name: "Guided tour" });

  it("walks its three steps to Start upload on a first visit with a Creator, once", async () => {
    window.localStorage.clear();
    await mount();
    const add = screen.getByRole("button", { name: "Add media" });
    expect(add).toHaveAttribute("aria-expanded", "false");
    expect(tour()).toBeNull();
    fireEvent.click(add);
    const t = await screen.findByRole("dialog", { name: "Guided tour" });
    expect(screen.getByRole("list", { name: "Upload steps" })).toBeTruthy();
    expect(seen()).toEqual({ uploadPageStep: "1" });
    expect(within(t).getByText("First, you’ll need to link a fan account")).toBeTruthy();
    expect(within(t).getByText(/^Easily start uploading content by linking your fan account\./)).toBeTruthy();
    fireEvent.click(within(t).getByRole("button", { name: "Next" }));
    expect(within(t).getByText("Next, choose the media you want to upload")).toBeTruthy();
    expect(within(t).getByText("You can drag and drop media file(s) here or select them from your computer")).toBeTruthy();
    fireEvent.click(within(t).getByRole("button", { name: "Next" }));
    expect(within(t).getByText("Then, add your media details")).toBeTruthy();
    expect(within(t).queryByRole("button", { name: "Next" })).toBeNull();
    fireEvent.click(within(t).getByRole("button", { name: "Start upload" }));
    expect(tour()).toBeNull();
    cleanup();
    await mount();
    fireEvent.click(screen.getByRole("button", { name: "Add media" }));
    await screen.findByRole("list", { name: "Upload steps" });
    expect(tour()).toBeNull();
  });

  it("shows no tour and marks nothing seen while there is no Creator", async () => {
    window.localStorage.clear();
    roster = [];
    renderWithProviders(<Page />);
    await screen.findByText("No model accounts with a live session.");
    expect(tour()).toBeNull();
    expect(seen()).toEqual({});
  });

  it("lets the step markers jump, and Skip, ours and labelled, closes it without a write", async () => {
    window.localStorage.removeItem("vaultProOnboarding");
    await mount();
    fireEvent.click(screen.getByRole("button", { name: "Add media" }));
    const t = await screen.findByRole("dialog", { name: "Guided tour" });
    fireEvent.click(within(t).getByRole("button", { name: "3" }));
    expect(within(t).getByText("Then, add your media details")).toBeTruthy();
    fireEvent.click(within(t).getByRole("button", { name: "1" }));
    expect(within(t).getByText("First, you’ll need to link a fan account")).toBeTruthy();
    const skip = within(t).getByRole("button", { name: "Skip" });
    expect(skip.getAttribute("title")).toMatch(new RegExp(`^${EXTRA_LABEL}`));
    fireEvent.click(skip);
    expect(tour()).toBeNull();
    for (const m of [relayPost, relayPut, relayPatch, relayDelete]) expect(m).not.toHaveBeenCalled();
  });
});

describe("the on-demand tools", () => {
  it("show every named tool above the box from Tools, outside any dialog", async () => {
    await mount();
    expect(screen.queryByRole("button", { name: "Duplicates" })).toBeNull();
    openTools();
    const box = tools();
    const named = [
      screen.getByRole("button", { name: "Collect all" }),
      screen.getByRole("button", { name: /^Describe all/ }),
      screen.getByRole("button", { name: /^Harvest OF/ }),
      screen.getByRole("button", { name: "Duplicates" }),
      screen.getByRole("button", { name: "Feet pack" }),
      screen.getByRole("button", { name: "Build AI folders" }),
    ];
    for (const t of named) expect(box.contains(t)).toBe(true);
    for (const t of named) expect(t.closest(".hidden")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    expectBefore(box, rail());
  });
});

describe("the Creator picker", () => {
  it("is one dropdown listing every Creator, the picked one selected, with no chips", async () => {
    await mount();
    expect(screen.queryByTestId("of-creator-column")).toBeNull();
    expect([...creatorSelect().options].map((o) => o.textContent)).toEqual(["Creator A", "Creator B"]);
    expect(creatorSelect().value).toBe(A.id);
    expect(screen.queryByRole("button", { name: "Creator B" })).toBeNull();
  });

  it("remounts the grid and the import card, and the next read carries the new account_id", async () => {
    await mount();
    const cardBefore = (await screen.findByText(/Import to/)).closest("section");
    fireEvent.click(within(rail()).getByRole("button", { name: "Search" }));
    expect(within(rail()).getByPlaceholderText("Search")).toBeTruthy();
    const gridBefore = rail();
    relayGet.mockClear();

    pickCreator("Creator B");
    await waitFor(() => expect(within(rail()).getByText("Folder one")).toBeTruthy());
    expect(pickedName()).toBe("Creator B");

    expect(rail()).not.toBe(gridBefore);
    expect(within(rail()).queryByPlaceholderText("Search")).toBeNull();
    expect((await screen.findByText(/Import to/)).closest("section")).not.toBe(cardBefore);

    await waitFor(() => {
      const calls = relayGet.mock.calls.map(([p, ctx]) => ({ p: String(p), acc: ctx?.accountId }));
      expect(calls.find((c) => c.p.startsWith("/api/of/v2/vault/lists"))?.acc).toBe(B.id);
      expect(calls.find((c) => c.p.startsWith("/api/of/v2/vault/media"))?.acc).toBe(B.id);
      expect(calls.find((c) => c.p.startsWith("/api/of/v2/vault/upload/status"))?.acc).toBe(B.id);
      expect(calls.some((c) => c.acc === A.id || c.p.includes(`account_id=${A.id}`))).toBe(false);
    });
  });

  it("keeps a running download going, and its card up, when another Creator is picked", async () => {
    dlRun.calls.length = 0;
    dlRun.sink = "folder";
    await mount();
    openTools();
    fireEvent.click(within(tools()).getByTestId("vault-extras-download"));
    await waitFor(() => expect(dlRun.calls).toHaveLength(1));
    expect(dlRun.calls[0].a.accountId).toBe(A.id);
    expect(screen.getByRole("region", { name: "Vault download" })).toHaveTextContent("Creator A: whole vault");

    pickCreator("Creator B");
    await waitFor(() => expect(pickedName()).toBe("Creator B"));
    await waitFor(() => expect(within(rail()).getByText("Folder one")).toBeTruthy());

    expect(dlRun.calls[0].signal.aborted).toBe(false);
    expect(screen.getByRole("region", { name: "Vault download" })).toHaveTextContent("Creator A: whole vault");
    const add = await within(await screen.findByTestId("vault-tools")).findByTestId("vault-extras-download");
    expect(add).toHaveTextContent("Add full vault to queue");
    expect(add).toBeEnabled();
    fireEvent.click(add);
    const card = screen.getByRole("region", { name: "Vault download" });
    await waitFor(() => expect(card).toHaveAttribute("data-queued", "1"));
    expect(card).toHaveTextContent("Creator B: whole vault");
    expect(dlRun.calls).toHaveLength(1);
    fireEvent.click(within(tools()).getByTestId("vault-extras-download"));
    expect(card).toHaveAttribute("data-queued", "1");
  });

  it("says a dropped session and writes nothing", async () => {
    const { queryClient } = renderWithProviders(<Page />);
    await waitFor(() => expect(within(rail()).getByText("Folder one")).toBeTruthy());
    roster = [{ ...A, has_session: false }, B];
    await act(async () => { await queryClient.invalidateQueries({ queryKey: ["accounts"] }); });
    expect(await screen.findByText(/session has dropped/)).toBeTruthy();
    expect(pickedName()).toBe("Creator A");
    expect([...creatorSelect().options].map((o) => o.textContent)).toEqual(["Creator A", "Creator B"]);
    expect(within(rail()).getByText("Folder one")).toBeTruthy();
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    for (const m of [relayPost, relayPut, relayPatch, relayDelete]) expect(m).not.toHaveBeenCalled();
  });

  it("with no session at all draws the empty frame, offers no import or tools and writes nothing", async () => {
    roster = [];
    renderWithProviders(<Page />);
    const line = await screen.findByText("No model accounts with a live session.");
    expect(line).toHaveAttribute("title", EXTRA_LABEL);
    const r = rail();
    expect(within(r).getByText("empty")).toBeTruthy();
    expect(within(r).getByText("Folders")).toBeTruthy();
    const search = screen.getByPlaceholderText("Search media…");
    expect(search).toBeDisabled();
    expectBefore(r, search);
    expectBefore(search, line);
    expect(screen.getByRole("combobox", { name: "Sort" })).toBeDisabled();
    for (const l of ["All", "Photo", "Refresh", "Grid view", "Table view", "Select"]) {
      expect(screen.getByRole("button", { name: l })).toBeDisabled();
    }
    expect(screen.queryByText(/Import to/)).toBeNull();
    expect(screen.queryByTestId("vault-tools")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add media" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Tools" })).toBeNull();
    for (const m of [relayPost, relayPut, relayPatch, relayDelete]) expect(m).not.toHaveBeenCalled();
  });
});

describe("the page's loading state", () => {
  it("is a status line while the models load", async () => {
    relayGet.mockImplementation(() => new Promise(() => {}));
    renderWithProviders(<Page />);
    expect(screen.getByRole("status", { name: "Loading" })).toHaveTextContent("Loading models…");
  });
});

describe("folder writes reach the same Vault routes as before", () => {
  it("creates a folder from the rail's + button, through the New category modal", async () => {
    await mount();
    fireEvent.click(within(rail()).getByRole("button", { name: "New category" }));
    const dlg = screen.getByRole("dialog", { name: "New category" });
    expectInCapture("growth-vault-pro#36", "\"Enter category name\"");
    const input = within(dlg).getByLabelText("Category");
    expect(input).toHaveAttribute("placeholder", "Enter category name");
    expect(input).toHaveAttribute("maxLength", "64");
    fireEvent.change(input, { target: { value: "Fresh" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/vault-ai/of-folders",
      { account_id: A.id, name: "Fresh", media_ids: [] },
      { accountId: A.id },
    ));
  });

  it("on a phone a Folder dropdown picks All media or a folder; Manage folders shows the rail with every row's menu", async () => {
    await mount();
    const folder = screen.getByRole("combobox", { name: "Folder" }) as HTMLSelectElement;
    expect(folder.closest(".md\\:hidden")).toBeTruthy();
    expect([...folder.options].map((o) => o.textContent)).toEqual(["All media", "Folder one", "Folder two"]);
    fireEvent.change(folder, { target: { value: "11" } });
    await waitFor(() => expect(within(grid()).getByText("Folder one")).toBeTruthy());
    fireEvent.change(folder, { target: { value: "" } });
    await waitFor(() => expect(within(grid()).getByText("All media")).toBeTruthy());
    const manage = screen.getByRole("button", { name: "Manage folders" });
    expect(manage).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(manage);
    expect(manage).toHaveAttribute("aria-expanded", "true");
    expect(rail().className).not.toContain("hidden");
    const more = within(railRow("Folder one")).getByRole("button", { name: "More" });
    expect((more.closest("span.shrink-0") as HTMLElement).className).toContain("opacity-100 md:opacity-0");
    for (const row of rail().querySelectorAll("div[role=button]")) expect(row.className).toContain("shrink-0");
    fireEvent.click(more);
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    expect(within(screen.getByRole("dialog", { name: "Rename category" })).getByLabelText("Category")).toHaveValue("Folder one");
  });

  it("renames a folder from its row menu, through the Rename category modal", async () => {
    await mount();
    fireEvent.click(within(railRow("Folder one")).getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
    const dlg = screen.getByRole("dialog", { name: "Rename category" });
    const input = within(dlg).getByLabelText("Category");
    expect(input).toHaveValue("Folder one");
    expect(within(dlg).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(input, { target: { value: "Folder uno" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/vault-ai/of-folders/11/rename",
      { account_id: A.id, name: "Folder uno" },
      { accountId: A.id },
    ));
  });

  it("deletes a folder from its row menu, through the Delete category modal, and never removes its media", async () => {
    await mount();
    fireEvent.click(within(railRow("Folder one")).getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    const dlg = screen.getByRole("dialog", { name: "Delete category" });
    expectInCapture("growth-vault-pro#37", "This will permanently remove the category from the vault.");
    expect(within(dlg).getByText(/This will permanently remove the category from the vault/)).toBeTruthy();
    expect(within(dlg).queryByRole("checkbox")).toBeNull();
    fireEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(relayDelete).toHaveBeenCalledWith(
      `/admin/vault-ai/of-folders/11?account_id=${A.id}`,
      { accountId: A.id },
    ));
    for (const [url] of relayDelete.mock.calls) expect(String(url)).not.toContain("clear_media");
  });

  it("offers no media box for an empty folder", async () => {
    await mount();
    fireEvent.click(within(railRow("Folder two")).getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
    const dlg = screen.getByRole("dialog", { name: "Delete category" });
    expect(within(dlg).queryByRole("checkbox")).toBeNull();
  });

  it("reorders folders by drag after Customize order, writing the custom order on Done", async () => {
    await mount();
    fireEvent.click(within(rail()).getByRole("button", { name: "Default" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Customize order" }));
    expect(within(rail()).getByText("Drag folders to reorder")).toBeTruthy();
    const one = railRow("Folder one");
    const two = railRow("Folder two");
    fireEvent.dragStart(two);
    fireEvent.dragOver(one);
    fireEvent.drop(one);
    expectBefore(within(rail()).getByText("Folder two"), within(rail()).getByText("Folder one"));
    expect(relayPost).not.toHaveBeenCalled();
    fireEvent.click(within(rail()).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/vault-ai/of-folders/sort",
      { account_id: A.id, sort: undefined, order: undefined, custom_order: [12, 11] },
      { accountId: A.id },
    ));
    expect(await within(rail()).findByRole("button", { name: "Custom" })).toBeTruthy();
  });

  it("starts the same Customize order from the rail's ⇅ button", async () => {
    await mount();
    fireEvent.click(within(rail()).getByRole("button", { name: "⇅" }));
    expect(within(rail()).getByText("Drag folders to reorder")).toBeTruthy();
  });

  it("drops a dragged order on Cancel, writing nothing", async () => {
    await mount();
    fireEvent.click(within(rail()).getByRole("button", { name: "Default" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Customize order" }));
    const one = railRow("Folder one");
    const two = railRow("Folder two");
    fireEvent.dragStart(two);
    fireEvent.dragOver(one);
    fireEvent.drop(one);
    fireEvent.click(within(rail()).getByRole("button", { name: "Cancel" }));
    expect(within(rail()).getByRole("button", { name: "Default" })).toBeTruthy();
    expectBefore(within(rail()).getByText("Folder one"), within(rail()).getByText("Folder two"));
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("sorts folders from the popover through the folder sort route", async () => {
    await mount();
    fireEvent.click(within(rail()).getByRole("button", { name: "Default" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Name" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/vault-ai/of-folders/sort",
      { account_id: A.id, sort: "name", order: "asc", custom_order: undefined },
      { accountId: A.id },
    ));
    expect(within(rail()).getByRole("button", { name: "Name" })).toBeTruthy();
  });
});

describe("the flags review banner", () => {
  it("appears in the tools when a describe sweep ends with items worth a look", async () => {
    let sweep: Record<string, unknown> = { running: false };
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) => {
      const p = String(path);
      if (p.startsWith("/admin/vault-ai/cache/summary")) return Promise.resolve({ count: 5, running: false, last_run: null });
      if (p.startsWith("/admin/vault-ai/describe-all/plan")) return Promise.resolve({ total: 5, undescribed: 5, restage: 0 });
      if (p.startsWith("/admin/vault-ai/describe-all/status")) return Promise.resolve(sweep);
      return base(path, ctx);
    });
    relayPost.mockImplementation((path: string) => {
      if (String(path) === "/admin/vault-ai/describe-all") sweep = { running: true, progress: { done: 0, total: 5 } };
      return Promise.resolve({});
    });
    const { queryClient } = renderWithProviders(<Page />);
    await waitFor(() => expect(within(rail()).getByText("Folder one")).toBeTruthy());
    openTools();

    const describe = await within(tools()).findByRole("button", { name: /^Describe all/ });
    await waitFor(() => expect(describe).toBeEnabled());
    fireEvent.click(describe);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/vault-ai/describe-all", expect.objectContaining({ account_id: A.id }), { accountId: A.id },
    ));
    await within(tools()).findByRole("button", { name: /^Describing/ });

    sweep = { running: false, progress: { done: 5, total: 5, needs_review: 2 } };
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ["vault-sweep", "describe-all", A.id] });
    });
    const check = await screen.findByRole("button", { name: "Check them" });
    expect(tools()).toContainElement(check);
  });
});


function grid(): HTMLElement {
  return screen.getByPlaceholderText("Search media…").closest("section") as HTMLElement;
}

function mediaReads(): URLSearchParams[] {
  return relayGet.mock.calls
    .map(([p]) => String(p))
    .filter((p) => p.startsWith("/api/of/v2/vault/media?"))
    .map((p) => new URLSearchParams(p.split("?")[1]));
}

const MEDIA = [
  { id: 501, type: "audio", files: {} },
  { id: 502, type: "audio", files: {} },
];
function withMedia() {
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  const base = relayGet.getMockImplementation()!;
  relayGet.mockImplementation((path: string, ctx?: unknown) =>
    String(path).startsWith("/api/of/v2/vault/media")
      ? Promise.resolve({ list: MEDIA, hasMore: false })
      : base(path, ctx));
}
async function mountWithMedia() {
  withMedia();
  await mount();
  await waitFor(() => expect(within(grid()).getAllByTitle(/^#50[12] /)).toHaveLength(2));
}

const sortSelect = () => within(grid()).getByRole("combobox", { name: "Sort" }) as HTMLSelectElement;

describe("the section header", () => {
  it("shows the folder title, the search, the sort select, the type pills and the tools in order", async () => {
    await mount();
    const g = grid();
    const title = within(g).getByText("All media");
    expect(title.className).toContain("uppercase");
    const input = within(g).getByPlaceholderText("Search media…");
    expect(input).toHaveAttribute("maxLength", "100");
    expect([...sortSelect().options].map((o) => o.textContent)).toEqual(["Newest", "Oldest"]);
    const pills = ["All", "Photo", "Video", "GIF", "Audio"].map((l) => within(g).getByRole("button", { name: l }));
    expect(pills[0]).toHaveAttribute("aria-pressed", "true");
    const toolButtons = ["Refresh", "Select all", "Grid view", "Table view"].map((l) => within(g).getByRole("button", { name: l }));
    const order = [title, input, sortSelect(), ...pills, ...toolButtons];
    for (let i = 1; i < order.length; i++) expectBefore(order[i - 1], order[i]);
    expectBefore(rail(), input);
    expect(within(g).queryByRole("combobox", { name: "Search type" })).toBeNull();
    expect(within(g).queryByText("Media:")).toBeNull();
  });

  it("names the picked folder in the title", async () => {
    await mount();
    fireEvent.click(railRow("Folder one"));
    await waitFor(() => expect(within(grid()).getByText("Folder one")).toBeTruthy());
  });

  it("says \"No media here.\" for an empty grid", async () => {
    await mount();
    expect(await within(grid()).findByText("No media here.")).toBeTruthy();
  });

  it("lays the grid out in 3 to 5 columns", async () => {
    await mountWithMedia();
    const tile = within(grid()).getAllByTitle(/^#501 /)[0];
    const cols = tile.closest(".grid") as HTMLElement;
    for (const c of ["grid-cols-3", "md:grid-cols-4", "lg:grid-cols-5", "gap-2"]) expect(cols.className).toContain(c);
    expect(cols.className).not.toContain("grid-cols-2");
  });
});

describe("the wired toolbar controls call the reads they used before", () => {
  it("each type pill calls the media read with the matching type", async () => {
    await mount();
    await waitFor(() => expect(mediaReads().length).toBeGreaterThan(0));
    expect(mediaReads()[0].get("type")).toBe("all");
    for (const [label, type] of [["Photo", "photo"], ["Video", "video"], ["GIF", "gif"], ["Audio", "audio"]]) {
      fireEvent.click(within(grid()).getByRole("button", { name: label }));
      await waitFor(() => expect(mediaReads().at(-1)?.get("type")).toBe(type));
      expect(within(grid()).getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
    }
  });

  it("search calls the media read with its query, at 3 characters or more", async () => {
    await mount();
    const input = within(grid()).getByPlaceholderText("Search media…");
    fireEvent.change(input, { target: { value: "ab" } });
    await act(async () => { await new Promise((r) => setTimeout(r, 400)); });
    expect(mediaReads().some((q) => q.has("query"))).toBe(false);
    fireEvent.change(input, { target: { value: "abc" } });
    await waitFor(() => expect(mediaReads().at(-1)?.get("query")).toBe("abc"));
  });

  it("Oldest and Newest call the media read with the direction", async () => {
    await mount();
    await waitFor(() => expect(mediaReads().length).toBeGreaterThan(0));
    expect(mediaReads()[0].get("sort")).toBe("desc");
    fireEvent.change(sortSelect(), { target: { value: "oldest" } });
    await waitFor(() => expect(mediaReads().at(-1)?.get("sort")).toBe("asc"));
    fireEvent.click(within(grid()).getByRole("button", { name: "Photo" }));
    await waitFor(() => expect(mediaReads().at(-1)?.toString()).toContain("type=photo&sort=asc"));
    fireEvent.change(sortSelect(), { target: { value: "newest" } });
    await waitFor(() => expect(mediaReads().at(-1)?.toString()).toContain("type=photo&sort=desc"));
  });

  it("Refresh reads the grid again through the same read", async () => {
    await mount();
    await waitFor(() => expect(mediaReads().length).toBeGreaterThan(0));
    const n = mediaReads().length;
    fireEvent.click(within(grid()).getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(mediaReads().length).toBeGreaterThan(n));
  });

  it("disables a type pill whose count in the chosen folder is 0", async () => {
    listsAll = ALL_NO_VIDEO;
    await mount();
    await waitFor(() => expect(within(grid()).getByRole("button", { name: "Video" })).toBeDisabled());
    expect(within(grid()).getByRole("button", { name: "Audio" })).toBeDisabled();
    expect(within(grid()).getByRole("button", { name: "Photo" })).toBeEnabled();
    expect(within(grid()).getByRole("button", { name: "GIF" })).toBeEnabled();
    fireEvent.click(within(rail()).getByText("Folder one"));
    await waitFor(() => expect(within(grid()).getByRole("button", { name: "GIF" })).toBeDisabled());
    expect(within(grid()).getByRole("button", { name: "Audio" })).toBeDisabled();
    expect(within(grid()).getByRole("button", { name: "Photo" })).toBeEnabled();
    expect(within(grid()).getByRole("button", { name: "Video" })).toBeEnabled();
    fireEvent.click(within(rail()).getByText("All media"));
    await waitFor(() => expect(within(grid()).getByRole("button", { name: "Video" })).toBeDisabled());
    expect(within(grid()).getByRole("button", { name: "GIF" })).toBeEnabled();
  });

  it("Select all selects every loaded file and opens the selection bar above the box, whose move adds them to a folder", async () => {
    await mountWithMedia();
    fireEvent.click(within(grid()).getByRole("button", { name: "Select all" }));
    const move = await screen.findByRole("button", { name: "Add to category" });
    const bar = move.parentElement as HTMLElement;
    expect(bar.className).toContain("border-accent/40");
    const count = within(bar).getByTestId("selection-count");
    expect(count).toHaveTextContent("2 selected");
    expectBefore(count, move);
    expectBefore(move, within(bar).getByRole("button", { name: "Delete" }));
    expectBefore(bar, rail());
    fireEvent.click(move);
    const modal = screen.getByRole("dialog", { name: "Add to category" });
    const rows = within(modal).getAllByRole("button", { name: /^Folder/ }).map((b) => b.textContent);
    expect(rows).toEqual([expect.stringContaining("Folder one"), expect.stringContaining("Folder two")]);
    fireEvent.click(within(modal).getByRole("button", { name: /^Folder one/ }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/vault-ai/of-folders/11/add",
      { account_id: A.id, media_ids: [501, 502] },
      { accountId: A.id },
    ));
  });
});

describe("the view switch and the selection bar's Delete", () => {
  it("switches cleanly to Table view and removes the selection from the vault", async () => {
    await mountWithMedia();
    const g = grid();
    fireEvent.click(within(g).getByRole("button", { name: "Table view" }));
    expect(within(g).getByRole("table", { name: "Vault media" })).toBeTruthy();
    fireEvent.click(within(g).getByRole("button", { name: "Grid view" }));
    expect(within(g).queryByRole("table", { name: "Vault media" })).toBeNull();
    fireEvent.click(within(g).getByRole("button", { name: "Select all" }));
    const del = await screen.findByRole("button", { name: "Delete" });
    expect(del).toBeEnabled();
    const confirmMock = vi.fn(() => true);
    vi.stubGlobal("confirm", confirmMock);
    relayPost.mockResolvedValue({});
    fireEvent.click(del);
    expect(confirmMock).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      `/admin/vault-ai/items/${MEDIA[0].id}/hide`,
      { account_id: A.id },
      { accountId: A.id },
    ));
  });

  it("has no video length picker on the Video tab", async () => {
    await mount();
    fireEvent.click(within(grid()).getByRole("button", { name: "Video" }));
    expect(within(grid()).queryByText("Video length:")).toBeNull();
    expect(within(grid()).queryByRole("combobox", { name: "Video length" })).toBeNull();
  });
});

describe("the toolbar's Inflowwww extras", () => {
  it("carry EXTRA_LABEL: the Select toggle, the search's tag match, the shown count and the selection bar's own tools", async () => {
    await mountWithMedia();
    const g = grid();
    expect(within(g).getByRole("button", { name: "Select" })).toHaveAttribute("title", EXTRA_LABEL);
    expect(within(g).getByPlaceholderText("Search media…").getAttribute("title")).toMatch(new RegExp(`^${EXTRA_LABEL}\\n`));
    expect(within(g).getByText("2 shown")).toHaveAttribute("title", EXTRA_LABEL);
    fireEvent.click(within(g).getByRole("button", { name: "Select all" }));
    for (const name of ["+ New OF folder with these", "Describe selected", "Clear"]) {
      expect((await screen.findByRole("button", { name })).getAttribute("title")).toMatch(new RegExp(`^${EXTRA_LABEL}`));
    }
    fireEvent.click(within(rail()).getByText("Folder one"));
    const boxes = await within(grid()).findAllByPlaceholderText("#");
    expect(boxes).toHaveLength(2);
    for (const b of boxes) expect(b.getAttribute("title")).toMatch(new RegExp(`^${EXTRA_LABEL}\\n`));
  });
});

describe("Vault pro on a Fansly Creator", () => {
  it.each([["onlyfans", true], ["fansly", false]] as const)(
    "%s: Delete in the selection bar, Duplicates in the tools and Remove from vault in the viewer shown: %s",
    async (p, shown) => {
      platform.current = p;
      await mountWithMedia();
      const tile = within(grid()).getAllByTitle(/^#501 /)[0];
      fireEvent.click(tile);
      const viewer = await screen.findByRole("dialog", { name: /#501|Media/ });
      expect(!!within(viewer).queryByRole("button", { name: "Remove from vault" })).toBe(shown);
      fireEvent.keyDown(document, { key: "Escape" });

      fireEvent.click(within(grid()).getByRole("button", { name: "Select all" }));
      const bar = (await screen.findByRole("button", { name: "Add to category" })).parentElement as HTMLElement;
      expect(!!within(bar).queryByRole("button", { name: "Delete" })).toBe(shown);
      openTools();
      expect(!!within(tools()).queryByRole("button", { name: "Duplicates" })).toBe(shown);
    },
  );
});

describe("Vault pro lists the picked Platform's Creators", () => {
  const vaultReads = () => relayGet.mock.calls
    .filter(([p]) => String(p).startsWith("/api/of/v2/vault/lists"))
    .map(([, ctx]) => (ctx as { accountId?: string } | undefined)?.accountId);
  afterEach(() => {
    window.localStorage.removeItem(PLATFORM_KEY);
    resetPlatformForTests();
  });

  it("with Fanvue picked: only the Fanvue Creator, picked over a remembered OnlyFans one, and its vault read", async () => {
    roster = [A, B, FV];
    window.localStorage.setItem("vault.accountId", A.id);
    window.localStorage.setItem(PLATFORM_KEY, "fanvue");
    resetPlatformForTests();
    await mount();
    expect(pickedName()).toBe("Fanvue Fiona");
    expect(screen.queryByRole("option", { name: "Creator A" })).toBeNull();
    expect(screen.queryByRole("option", { name: "Creator B" })).toBeNull();
    expect(new Set(vaultReads())).toEqual(new Set([FV.id]));
    expect(screen.queryByText(/session has dropped/)).toBeNull();
  });

  it("in OnlyFans mode the Fanvue Creator is not listed; switching to Fanvue re-picks it instead of calling the OnlyFans pick lost", async () => {
    roster = [A, B, FV];
    await mount();
    expect(pickedName()).toBe("Creator A");
    expect(screen.queryByRole("option", { name: "Fanvue Fiona" })).toBeNull();
    relayGet.mockClear();
    act(() => setPlatform("fanvue"));
    await waitFor(() => expect(pickedName()).toBe("Fanvue Fiona"));
    await waitFor(() => expect(vaultReads()).toContain(FV.id));
    expect(vaultReads()).not.toContain(A.id);
    expect(screen.queryByText(/session has dropped/)).toBeNull();
  });

  it("a dropped Fanvue session names Fanvue, not OnlyFans", async () => {
    roster = [FV];
    window.localStorage.setItem(PLATFORM_KEY, "fanvue");
    resetPlatformForTests();
    const { queryClient } = renderWithProviders(<Page />);
    await waitFor(() => expect(within(rail()).getByText("Folder one")).toBeTruthy());
    roster = [{ ...FV, has_session: false }];
    await act(async () => { await queryClient.invalidateQueries({ queryKey: ["accounts"] }); });
    expect(await screen.findByText(/^Fanvue Fiona's Fanvue session has dropped/)).toBeTruthy();
  });
});

describe("Vault Pro grid with media stats", () => {
  it("fetches media-stats for the active creator but keeps grid tiles clean", async () => {
    vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((path: string, ctx?: unknown) => {
      const p = String(path);
      if (p.startsWith("/api/of/v2/vault/media")) return Promise.resolve({ list: MEDIA, hasMore: false });
      if (p.startsWith("/admin/vault/media-stats")) {
        return Promise.resolve({
          by_media: {
            "501": { sent: 9, priced: 8, unlocks: 4, unlock_rate: 0.5, last_sent_at: "2026-12-01T00:00:00Z" },
            "502": { sent: 0, priced: 0, unlocks: 0, unlock_rate: null, last_sent_at: null },
          },
        });
      }
      return base(path, ctx);
    });
    await mount();
    await waitFor(() => expect(within(grid()).getAllByTitle(/^#50[12] /)).toHaveLength(2));
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => String(p).startsWith("/admin/vault/media-stats"))).toBe(true));
    expect(within(grid()).queryAllByTestId("vault-tile-stats")).toEqual([]);
    expect(grid()).not.toHaveTextContent("Sent 9");
  });
});

describe("Vault Pro copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["session dropped", (p) => sessionDroppedText("Ava", p), "onlyfans", "Ava's OnlyFans session has dropped — nothing on this page can load until it is re-captured. Pick another model above to keep working."],
    ["session dropped", (p) => sessionDroppedText("Ava", p), "privacy", "Ava's privacy.com.br session has dropped — nothing on this page can load until it is re-captured. Pick another model above to keep working."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
