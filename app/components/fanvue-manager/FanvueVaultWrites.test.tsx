import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { aiFixtureFetch } from "@/lib/fanvueAiFixtures";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const w = vi.hoisted(() => ({
  createOfFolder: vi.fn(), renameOfFolder: vi.fn(), deleteOfFolder: vi.fn(), addToOfFolder: vi.fn(), removeFromOfFolder: vi.fn(),
  uploadToVault: vi.fn(),
}));
vi.mock("@/hooks/useVaultCache", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useVaultCache")>()),
  createOfFolder: w.createOfFolder, renameOfFolder: w.renameOfFolder, deleteOfFolder: w.deleteOfFolder,
  addToOfFolder: w.addToOfFolder, removeFromOfFolder: w.removeFromOfFolder,
}));
vi.mock("@/hooks/useComposerUploads", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useComposerUploads")>()),
  uploadToVault: w.uploadToVault,
}));

const nav = vi.hoisted(() => {
  const go = (write: "replaceState" | "pushState") => (url: string) => {
    window.history[write](null, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return { replace: vi.fn(go("replaceState")), push: vi.fn(go("pushState")) };
});
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
    redirect: (to: string) => {
      throw new Error(`NEXT_REDIRECT ${to}`);
    },
  };
});

let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));

let accounts: AccountMeta[] = [];
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts } }),
  useActiveAccounts: () => accounts,
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { withFlags } from "@/test-support/flags";

const A: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };

let overrides: FixtureOverrides = {};
let tweaks: Partial<FanvueReads> = {};
let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (spied) return spied as unknown as FanvueReads;
  const base: FanvueReads = { ...fixtureFanvueReads(overrides), ...tweaks };
  spied = Object.fromEntries(Object.entries(base).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  return spied as unknown as FanvueReads;
};
const reads = () => spied!;

const viewport = { wide: true };
const realMatchMedia = window.matchMedia;
let ai: ReturnType<typeof aiFixtureFetch>;
beforeEach(() => {
  flags = withFlags({ fansly_manager: true, fanvue_manager: true });
  accounts = [A];
  overrides = {};
  tweaks = {};
  spied = null;
  viewport.wide = true;
  window.matchMedia = ((query: string) => ({
    matches: query === "(min-width: 1024px)" && viewport.wide,
    media: query, onchange: null,
    addEventListener: () => {}, removeEventListener: () => {},
    addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
  for (const f of Object.values(w)) f.mockReset();
  w.createOfFolder.mockResolvedValue({ id: 700000000400009, name: "x" });
  w.renameOfFolder.mockResolvedValue({ id: 700000000400001 });
  w.deleteOfFolder.mockResolvedValue({ ok: true });
  w.addToOfFolder.mockResolvedValue({ added: 2 });
  w.removeFromOfFolder.mockResolvedValue({ removed: 1 });
  let next = 700000000209000;
  w.uploadToVault.mockImplementation(async () => [{ id: ++next, type: "photo" }]);
  ai = aiFixtureFetch();
  vi.stubGlobal("fetch", vi.fn(ai.fetch));
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  expect(ai.calls.filter((c) => !c.key.startsWith("vault") || c.method !== "GET")).toEqual([]);
  cleanup();
  vi.unstubAllGlobals();
  window.matchMedia = realMatchMedia;
});

async function openRoute(url: string) {
  window.history.replaceState(null, "", url);
  const u = new URL(url, "http://localhost");
  const [section, ...path] = u.pathname.split("/").slice(2);
  const creator = u.searchParams.get("creator");
  const page = await Page({ params: Promise.resolve({ section, path }), searchParams: Promise.resolve(creator ? { creator } : {}) });
  return renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
}

const BEACH = 700000000400001;
const OUTFITS = 700000000400003;
const tiles = async () => within(await screen.findByRole("list", { name: "Vault media" })).findAllByRole("listitem");
const tab = (name: string) => screen.getByRole("tab", { name });
const button = (name: string) => screen.getByRole("button", { name });
const status = () => screen.getAllByRole("status").map((s) => s.textContent).join(" | ");
const file = (name: string, type: string) => new File(["x"], name, { type });
const upload = (...files: File[]) => userEvent.upload(screen.getByLabelText("Files to upload"), files);
const shownIds = async () => ((await reads().vaultMedia.mock.results.at(-1)!.value) as { list: { id: number }[] }).list.map((m) => m.id);
const writesCalled = () => Object.entries(w).filter(([, f]) => f.mock.calls.length > 0).map(([k]) => k);

async function openFolder(name: string, id: number) {
  await userEvent.click(await screen.findByRole("tab", { name }));
  await waitFor(() => expect(reads().vaultMedia).toHaveBeenLastCalledWith({ list_id: id }));
  await tiles();
}

describe("Vault upload", () => {
  it("uploads each picked file once, adds to no folder from All media, and re-reads the vault", async () => {
    await openRoute("/fanvue-manager/vault");
    await tiles();
    const before = { media: reads().vaultMedia.mock.calls.length, lists: reads().vaultLists.mock.calls.length };
    const a = file("a.jpg", "image/jpeg");
    const b = file("b.mp4", "video/mp4");
    expect(screen.getByLabelText("Files to upload")).toHaveAttribute("accept", "image/*,video/*,audio/*");
    await upload(a, b);
    await waitFor(() => expect(status()).toContain("Uploaded 2 items"));
    expect(w.uploadToVault.mock.calls).toEqual([["fv-a", a, null], ["fv-a", b, null]]);
    expect(writesCalled()).toEqual(["uploadToVault"]);
    await waitFor(() => expect(reads().vaultMedia.mock.calls.length).toBeGreaterThan(before.media));
    expect(reads().vaultLists.mock.calls.length).toBeGreaterThan(before.lists);
    const rows = within(screen.getByRole("status", { name: "Uploads" })).getAllByRole("listitem").map((r) => r.textContent);
    expect(rows).toEqual(["a.jpgUploaded", "b.mp4Uploaded"]);
  });

  it("a failed file shows plainly and the rest still land", async () => {
    w.uploadToVault.mockResolvedValueOnce([{ id: 700000000209101, type: "photo" }])
      .mockRejectedValueOnce(new RelayError(501, { detail: "platform_lacks:document_upload" }, "platform_lacks:document_upload"));
    await openRoute("/fanvue-manager/vault");
    await tiles();
    await upload(file("a.jpg", "image/jpeg"), file("b.mp3", "audio/mpeg"));
    await waitFor(() => expect(status()).toContain("Uploaded 1 of 2"));
    expect(status()).toContain("b.mp3Failed: Fanvue doesn't support this");
  });

  it("into the open folder: one add with every uploaded id after all files settle, Fanvue's added count shown", async () => {
    w.addToOfFolder.mockResolvedValue({ added: 1 });
    await openRoute("/fanvue-manager/vault");
    await openFolder("Beach day", BEACH);
    await upload(file("a.jpg", "image/jpeg"), file("b.jpg", "image/jpeg"));
    await waitFor(() => expect(status()).toContain('Uploaded 2 items. Added 1 item to "Beach day"'));
    expect(w.uploadToVault).toHaveBeenCalledTimes(2);
    expect(w.addToOfFolder.mock.calls).toEqual([["fv-a", BEACH, [700000000209001, 700000000209002]]]);
  });

  it("an add refused after upload reads as its own line, never as a failed upload", async () => {
    w.addToOfFolder.mockRejectedValue(new RelayError(404, { detail: { error: "not_in_mirror", detail: "x", media_ids: [1] } }, "{}"));
    await openRoute("/fanvue-manager/vault");
    await openFolder("Beach day", BEACH);
    await upload(file("a.jpg", "image/jpeg"));
    await waitFor(() => expect(status()).toContain("Uploaded 1 item. Couldn't add to the folder: the vault list hasn't picked up this media yet"));
    expect(status()).not.toContain("Failed");
  });
});

describe("Vault folders", () => {
  it("New folder trims the name, refuses a duplicate in any case and creates through the helper", async () => {
    await openRoute("/fanvue-manager/vault");
    await tiles();
    await userEvent.click(button("New folder"));
    const input = screen.getByRole("textbox", { name: "Folder name" });
    expect(input).toHaveAttribute("maxLength", "120");
    await userEvent.type(input, "outfits");
    expect(button("Create")).toBeDisabled();
    await userEvent.clear(input);
    await userEvent.type(input, "  Gym ");
    await userEvent.click(button("Create"));
    await waitFor(() => expect(status()).toContain('Created "Gym"'));
    expect(w.createOfFolder.mock.calls).toEqual([["fv-a", "Gym"]]);
    expect(screen.queryByRole("textbox", { name: "Folder name" })).toBeNull();
    await waitFor(() => expect(reads().vaultLists.mock.calls.length).toBeGreaterThan(1));
  });

  it("Rename and Delete folder stay off on All media", async () => {
    await openRoute("/fanvue-manager/vault");
    await tiles();
    expect(button("Rename folder")).toBeDisabled();
    expect(button("Delete folder")).toBeDisabled();
  });

  it("Rename keeps the folder id and the folder open", async () => {
    await openRoute("/fanvue-manager/vault");
    await openFolder("Beach day", BEACH);
    await userEvent.click(button("Rename folder"));
    const input = screen.getByRole("textbox", { name: "Folder name" });
    expect(input).toHaveValue("Beach day");
    expect(button("Rename")).toBeDisabled();
    await userEvent.clear(input);
    await userEvent.type(input, "Sun{Enter}");
    await waitFor(() => expect(status()).toContain('Renamed to "Sun"'));
    expect(w.renameOfFolder.mock.calls).toEqual([["fv-a", BEACH, "Sun"]]);
    expect(tab("Beach day")).toHaveAttribute("aria-selected", "true");
  });

  it("Delete folder asks first, says the media stay, never clears media and goes back to All media", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await openRoute("/fanvue-manager/vault");
    await openFolder("Beach day", BEACH);
    await userEvent.click(button("Delete folder"));
    expect(confirm).toHaveBeenCalledWith('Delete the folder "Beach day"? Its media stay in the vault.');
    expect(w.deleteOfFolder).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    await userEvent.click(button("Delete folder"));
    await waitFor(() => expect(status()).toContain('Deleted "Beach day". Its media are still in the vault.'));
    expect(w.deleteOfFolder.mock.calls).toEqual([["fv-a", BEACH]]);
    expect(tab("All media")).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(reads().vaultMedia).toHaveBeenLastCalledWith(undefined));
  });

  it("a refused create keeps the dialog open with a plain reason", async () => {
    w.createOfFolder.mockRejectedValue(new RelayError(501, { detail: "not_built:create_folder" }, "not_built:create_folder"));
    await openRoute("/fanvue-manager/vault");
    await tiles();
    await userEvent.click(button("New folder"));
    await userEvent.type(screen.getByRole("textbox", { name: "Folder name" }), "Gym");
    await userEvent.click(button("Create"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not available on Fanvue yet");
    expect(screen.getByRole("textbox", { name: "Folder name" })).toHaveValue("Gym");
  });
});

describe("Vault select mode", () => {
  it("checkboxes sit beside the tile, keyboard reachable; Add to folder sends the picked ids and shows the added count", async () => {
    await openRoute("/fanvue-manager/vault");
    await tiles();
    const ids = await shownIds();
    expect(screen.queryByRole("checkbox")).toBeNull();
    await userEvent.click(button("Select"));
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(12);
    for (const box of boxes) {
      expect(box).toHaveAttribute("data-oi-control", "/vault#select");
      expect(box.closest("button")).toBeNull();
    }
    expect(button("Add to folder")).toBeDisabled();
    expect(button("Remove from folder")).toBeDisabled();
    boxes[0].focus();
    await userEvent.keyboard(" ");
    await userEvent.click(boxes[2]);
    expect(within(screen.getByRole("group", { name: "Selection" })).getByText("2 selected")).toBeInTheDocument();
    await userEvent.click(button("Add to folder"));
    expect(button("Add 2")).toBeDisabled();
    await userEvent.click(screen.getByRole("radio", { name: "Outfits" }));
    await userEvent.click(button("Add 2"));
    await waitFor(() => expect(status()).toContain('Added 2 items to "Outfits"'));
    expect(w.addToOfFolder.mock.calls).toEqual([["fv-a", OUTFITS, [ids[0], ids[2]]]]);
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("Remove from folder sends the picked ids for the open folder; changing folder clears the picks", async () => {
    await openRoute("/fanvue-manager/vault");
    await openFolder("Beach day", BEACH);
    const ids = await shownIds();
    await userEvent.click(button("Select"));
    await userEvent.click(screen.getAllByRole("checkbox")[1]);
    await userEvent.click(button("Remove from folder"));
    await waitFor(() => expect(status()).toContain('Removed 1 from "Beach day"'));
    expect(w.removeFromOfFolder.mock.calls).toEqual([["fv-a", BEACH, [ids[1]]]]);

    await userEvent.click(button("Select"));
    await userEvent.click(screen.getAllByRole("checkbox")[0]);
    await openFolder("Outfits", OUTFITS);
    expect(within(screen.getByRole("group", { name: "Selection" })).getByText("0 selected")).toBeInTheDocument();
  });

  it("the add picker leaves out the open folder", async () => {
    await openRoute("/fanvue-manager/vault");
    await openFolder("Beach day", BEACH);
    await userEvent.click(button("Select"));
    await userEvent.click(screen.getAllByRole("checkbox")[0]);
    await userEvent.click(button("Add to folder"));
    expect(screen.getAllByRole("radio").map((r) => r.closest("label")!.textContent)).toEqual(["Behind the scenes", "Outfits", "Best sellers"]);
  });
});

describe("Vault media delete", () => {
  it("Delete and Remove from vault are greyed and send nothing", async () => {
    await openRoute("/fanvue-manager/vault");
    await tiles();
    const del = button("Delete");
    const hide = button("Remove from vault");
    expect(del).toHaveAttribute("aria-disabled", "true");
    expect(hide).toHaveAttribute("aria-disabled", "true");
    expect(hide).toHaveAttribute("data-oi-reason", "platform_lacks:hide_vault_media");
    await userEvent.click(del);
    await userEvent.click(hide);
    expect(writesCalled()).toEqual([]);
  });
});
