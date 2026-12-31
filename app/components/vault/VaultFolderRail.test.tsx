import { sortTitle } from "@/components/vault/VaultFolderRail";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import { vaultListsKey } from "@/hooks/useVaultMedia";
import type { VaultList, VaultListsResp } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const h = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock("@/components/vault/VaultAccount", () => ({ useVaultAccountId: () => "1000001" }));
vi.mock("@/lib/relay", async (orig) => {
  const mod = await orig<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, post: h.post } };
});

import VaultFolderRail, { FolderCounts } from "@/components/vault/VaultFolderRail";
import { loadFolderSort, saveFolderSort } from "@/components/vault/vaultFolderSort";

const AID = "1000001";
const folder = (id: number, name: string): VaultList => ({ id, name, type: "custom", hasMedia: false });
const FOLDERS = [folder(1, "Alpha"), folder(2, "Beta"), folder(3, "Gamma")];
const sortButton = () => screen.getByTitle(/^Sort — the name shown is saved in this browser/);

const newClient = () => new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } });

function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => ((resolve = res), (reject = rej)));
  return { promise, resolve, reject };
}

function setup(qc?: QueryClient) {
  const onChanged = vi.fn();
  const utils = renderWithProviders(
    <VaultFolderRail folders={FOLDERS} loading={false} error={false} onRetry={() => {}} selectedId={null}
      onSelect={() => {}} onChanged={onChanged} onDownloadFolder={() => {}}
      downloadFolderGate={{ reason: "", desktopOnly: false, queues: false }} />,
    qc ?? newClient(),
  );
  if (!qc) utils.queryClient.setQueryData<VaultListsResp>(vaultListsKey(AID), { list: FOLDERS });
  const cached = () => utils.queryClient.getQueryData<VaultListsResp>(vaultListsKey(AID))?.list.map((f) => f.name);
  const label = () => sortButton().textContent;
  return { onChanged, cached, label };
}

async function customizeGammaFirst() {
  fireEvent.click(sortButton());
  fireEvent.click(screen.getByRole("menuitem", { name: "Customize order" }));
  const row = (name: string) => within(screen.getByRole("complementary", { name: "Folders" })).getByText(name).closest("[role=button]")!;
  fireEvent.dragStart(row("Gamma"));
  fireEvent.dragOver(row("Alpha"));
  fireEvent.drop(row("Alpha"));
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
}

beforeEach(() => {
  h.post.mockReset();
  window.localStorage.clear();
});
afterEach(cleanup);

describe("VaultFolderRail Customize order → Done", () => {
  it("the cache takes the dragged order once OF took it, not before, with no refetch", async () => {
    const sort = deferred();
    h.post.mockReturnValue(sort.promise);
    const { onChanged, cached, label } = setup();
    await customizeGammaFirst();

    expect(h.post).toHaveBeenCalledWith("/admin/vault-ai/of-folders/sort", expect.objectContaining({ custom_order: [3, 1, 2] }), { accountId: AID });
    expect(cached()).toEqual(["Alpha", "Beta", "Gamma"]);
    expect(onChanged).not.toHaveBeenCalled();
    expect(label()).toBe("Default");

    await act(async () => sort.resolve({}));
    expect(cached()).toEqual(["Gamma", "Alpha", "Beta"]);
    expect(label()).toBe("Custom");
    expect(loadFolderSort(AID).sort).toBe("custom");
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("OF refusing keeps OF's order in the cache and the label, and still asks the parent to refetch", async () => {
    const sort = deferred();
    h.post.mockReturnValue(sort.promise);
    const { onChanged, cached, label } = setup();
    await customizeGammaFirst();

    await act(async () => sort.reject(new Error("502")));
    expect(cached()).toEqual(["Alpha", "Beta", "Gamma"]);
    expect(label()).toBe("Default");
    expect(onChanged).toHaveBeenCalledTimes(1);
  });
});

describe("VaultFolderRail sort", () => {
  it("a picked sort OF took is the label, the same one stored", async () => {
    h.post.mockResolvedValue({});
    const { label } = setup();
    fireEvent.click(sortButton());
    await act(async () => fireEvent.click(screen.getByRole("menuitemradio", { name: "Name" })));
    expect(label()).toBe("Name");
    expect(loadFolderSort(AID).sort).toBe("name");
  });

  it("a sort saved elsewhere (the OF mirror, a second rail) is the label here, and a reload keeps it", () => {
    const { label } = setup();
    act(() => saveFolderSort(AID, { sort: "name", order: "desc" }));
    expect(label()).toBe("Name");
    cleanup();
    expect(setup().label()).toBe("Name");
  });

  it("the rail has its cached folder list read again at mount", () => {
    const qc = newClient();
    qc.setQueryData<VaultListsResp>(vaultListsKey(AID), { list: FOLDERS });
    setup(qc);
    expect(qc.getQueryState(vaultListsKey(AID))?.isInvalidated).toBe(true);
  });
});

describe("VaultFolderRail sort menu keyboard", () => {
  it("ArrowDown twice lands on the second item and Escape gives focus back to the trigger", () => {
    setup();
    sortButton().focus();
    fireEvent.click(sortButton());
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getAllByRole("menuitemradio")[1]);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(sortButton());
  });
});

describe("FolderCounts", () => {
  afterEach(cleanup);
  it.each([
    [{ photosCount: 2, mediaCount: 5 }, "2"],
    [{ mediaCount: 4 }, "4 items"],
    [{ mediaCount: 1 }, "1 item"],
    [{ mediaCount: 0 }, "empty"],
    [{}, "empty"],
  ])("%j → %s", (f, want) => {
    renderWithProviders(<FolderCounts f={f} />);
    expect(screen.getByText(want)).toBeTruthy();
  });
});

describe("Folder rail copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["sort title", sortTitle, "onlyfans", "Sort — the name shown is saved in this browser, per Creator (OnlyFans' own sort is not read back)"],
    ["sort title", sortTitle, "privacy", "Sort — the name shown is saved in this browser, per Creator (privacy.com.br's own sort is not read back)"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});

describe("VaultFolderRail selected folder sent total", () => {
  it("shows Sent only on the selected folder", () => {
    renderWithProviders(
      <VaultFolderRail folders={FOLDERS} loading={false} error={false} onRetry={() => {}} selectedId={2}
        onSelect={() => {}} onChanged={() => {}} onDownloadFolder={() => {}} selectedSent={9}
        downloadFolderGate={{ reason: "", desktopOnly: false, queues: false }} />,
      newClient(),
    );
    const sent = screen.getAllByTestId("folder-sent");
    expect(sent.length).toBeGreaterThan(0);
    for (const el of sent) {
      expect(el).toHaveTextContent("Sent 9");
      expect(el.closest("[role=button]")).toHaveTextContent("Beta");
    }
  });
});

describe("VaultFolderRail load error on phone", () => {
  it("shows the error and Refresh outside the phone-hidden rail until Manage folders opens it", () => {
    const onRetry = vi.fn();
    renderWithProviders(
      <VaultFolderRail folders={[]} loading={false} error onRetry={onRetry} selectedId={null}
        onSelect={() => {}} onChanged={() => {}} onDownloadFolder={() => {}}
        downloadFolderGate={{ reason: "", desktopOnly: false, queues: false }} />,
      newClient(),
    );
    const rail = screen.getByRole("complementary", { name: "Folders" });
    expect(rail.className).toContain("hidden");
    const phone = screen.getAllByText(/Couldn.t load the folders/).find((el) => !rail.contains(el))!.parentElement!;
    expect(phone.className).toContain("md:hidden");
    fireEvent.click(within(phone).getByRole("button", { name: "Refresh" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Manage folders" }));
    expect(screen.getAllByText(/Couldn.t load the folders/)).toHaveLength(1);
  });
});

describe("VaultFolderRail layout", () => {
  it("one scrolling aside: All media with the cached count, a Folders label row, then 📁 rows that never shrink", () => {
    renderWithProviders(
      <VaultFolderRail folders={FOLDERS} loading={false} error={false} onRetry={() => {}} selectedId={1}
        onSelect={() => {}} onChanged={() => {}} onDownloadFolder={() => {}} cachedCount={42}
        downloadFolderGate={{ reason: "", desktopOnly: false, queues: false }} />,
      newClient(),
    );
    const rail = screen.getByRole("complementary", { name: "Folders" });
    expect(rail.className).toContain("md:w-56");
    expect(rail.className).toContain("max-h-44");
    expect(rail.className).toContain("overflow-y-auto");
    expect(within(rail).getByRole("button", { name: /All media/ })).toHaveTextContent("42 cached");
    expect(screen.getByText("Folders")).toHaveClass("uppercase");
    expect(screen.getByRole("button", { name: "New category" })).toHaveTextContent("+");
    const rows = FOLDERS.map((f) => within(rail).getByText(f.name).closest("[role=button]")!);
    for (const r of rows) {
      expect(r.className).toContain("shrink-0");
      expect(r.textContent).toContain("📁");
    }
    expect(rows[0].className).toContain("bg-accent/10");
    expect(rows[1].className).not.toContain("bg-accent/10");
  });
});
