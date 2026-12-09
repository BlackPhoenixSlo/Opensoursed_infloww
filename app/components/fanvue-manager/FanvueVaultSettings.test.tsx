import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { aiFixtureFetch } from "@/lib/fanvueAiFixtures";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads, type FixtureOverrides } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

import { typeLabel } from "./FanvueVault";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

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
  flags = { fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false };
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

const root = () => screen.getByTestId("fanvue-manager");
const grid = () => screen.getByRole("list", { name: "Vault media" });
const gridTiles = async () => [...(await screen.findByRole("list", { name: "Vault media" })).children] as HTMLElement[];
const expectControlsTagged = () => {
  const controls = root().querySelectorAll("button, a, input, select, textarea, [role=combobox], [role=radio], [role=tab]");
  expect(controls.length).toBeGreaterThan(0);
  for (const el of controls) expect(el.closest("[data-oi-control]"), el.outerHTML.slice(0, 80)).not.toBeNull();
};
const expectNotWired = (el: HTMLElement, id: string) => {
  expect(el).toHaveAttribute("data-oi-control", id);
  expect(el).toHaveAttribute("aria-disabled", "true");
  expect(el).toHaveAttribute("data-oi-reason", "not wired: read-only for now");
  expect(el).not.toBeDisabled();
};

describe("Vault", () => {
  it("loaded: All media first, then the folders, and the grid through /img with type badges and dates", async () => {
    await openRoute("/fanvue-manager/vault");
    const tiles = await gridTiles();
    expect(tiles).toHaveLength(12);
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "All media", "Beach day", "Behind the scenes", "Outfits", "Best sellers",
    ]);
    expect(screen.getByRole("tab", { name: "All media" })).toHaveAttribute("aria-selected", "true");
    expect(reads().vaultMedia).toHaveBeenCalledWith(undefined);
    for (const img of grid().querySelectorAll("img")) {
      expect(img.getAttribute("src")).toMatch(/^\/img\?/);
      expect(img.getAttribute("src")).toContain("account_id=fv-a");
    }
    expect(within(tiles[0]).getByText("Photo")).toBeInTheDocument();
    expect(within(tiles[3]).getByText("Video")).toBeInTheDocument();
    expect(tiles[0].querySelector("time")).toHaveAttribute("dateTime", "2026-11-14T12:00:00.123Z");
    expect(within(tiles[0]).getByRole("img").getAttribute("src")).toContain(encodeURIComponent("/media/media-03.jpg"));
  });

  it("video and audio show as thumbnail and badge, never a player", async () => {
    tweaks = {
      vaultMedia: async () => ({ hasMore: false, list: [
        { id: 700000000200101, type: "audio", createdAt: "2026-11-10T12:00:00Z" },
        { id: 700000000200102, type: "video", createdAt: "2026-11-09T12:00:00Z", duration: 83, files: { thumb: { url: "https://media.fixture.example/thumb/v.jpg" } } },
        { id: 700000000200103, type: "gif", createdAt: "2026-11-08T12:00:00Z", files: { preview: { url: "https://media.fixture.example/main/g.gif" } } },
      ] }),
    };
    await openRoute("/fanvue-manager/vault");
    const tiles = await within(await screen.findByRole("list", { name: "Vault media" })).findAllByRole("listitem");
    expect(within(tiles[0]).getAllByText("Audio").length).toBeGreaterThan(0);
    expect(tiles[0].querySelector("img")).toBeNull();
    expect(within(tiles[1]).getByText("Video")).toBeInTheDocument();
    expect(within(tiles[1]).getByRole("img").getAttribute("src")).toMatch(/^\/img\?/);
    expect(within(tiles[1]).getByLabelText("Length 1:23")).toHaveTextContent("1:23");
    expect(within(tiles[0]).queryByLabelText(/^Length/)).toBeNull();
    expect(within(tiles[2]).getByText("GIF")).toBeInTheDocument();
    expect(root().querySelector("video, audio, iframe")).toBeNull();
  });

  it.each([
    ["sticker", "Sticker"], ["", "Media"], ["constructor", "Constructor"], ["toString", "ToString"],
  ])("unknown type %s badges as %s", (type, want) => {
    expect(typeLabel(type)).toBe(want);
  });


  it("picking a folder reads that folder's media, back to All media reads all", async () => {
    await openRoute("/fanvue-manager/vault");
    await within(await screen.findByRole("list", { name: "Vault media" })).findAllByRole("listitem");
    await userEvent.click(screen.getByRole("tab", { name: "Behind the scenes" }));
    await waitFor(() => expect(reads().vaultMedia).toHaveBeenLastCalledWith({ list_id: 700000000400002 }));
    expect(screen.getByRole("tab", { name: "Behind the scenes" })).toHaveAttribute("aria-selected", "true");
    await userEvent.click(screen.getByRole("tab", { name: "All media" }));
    expect(screen.getByRole("tab", { name: "All media" })).toHaveAttribute("aria-selected", "true");
    expect(reads().vaultLists).toHaveBeenCalledTimes(1);
  });

  it("delete is greyed Not wired and does nothing; upload is wired", async () => {
    await openRoute("/fanvue-manager/vault");
    await screen.findByRole("list", { name: "Vault media" });
    const upload = screen.getByRole("button", { name: "Upload" });
    const del = screen.getByRole("button", { name: "Delete" });
    expect(upload).toHaveAttribute("data-oi-control", "/vault#upload");
    expect(upload).not.toHaveAttribute("aria-disabled");
    expectNotWired(del, "/vault#delete");
    await userEvent.click(del);
    expect(reads().vaultMedia).toHaveBeenCalledTimes(1);
  });

  it("every control carries data-oi-control", async () => {
    await openRoute("/fanvue-manager/vault");
    await screen.findByRole("list", { name: "Vault media" });
    expect(screen.getByRole("tablist", { name: "Folders" }).closest("[data-oi-control]")).toHaveAttribute("data-oi-control", "/vault#folders");
    expect(grid()).toHaveAttribute("data-oi-control", "/vault#grid");
    expectControlsTagged();
  });

  it("a skeleton while the folders and the grid load", async () => {
    overrides = { vaultLists: "loading", vaultMedia: "loading" };
    await openRoute("/fanvue-manager/vault");
    await waitFor(() => expect(root().querySelectorAll("[data-loading]").length).toBeGreaterThan(12));
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByRole("list", { name: "Vault media" })).toBeNull();
  });

  it("an empty vault shows its line and only All media", async () => {
    overrides = { vaultLists: "empty", vaultMedia: "empty" };
    await openRoute("/fanvue-manager/vault");
    expect(await screen.findByText("No media in this folder.")).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["All media"]);
  });

  it("a failed grid read shows the error and Retry reads again without a forced refresh", async () => {
    overrides = { vaultMedia: "error" };
    await openRoute("/fanvue-manager/vault");
    expect(await screen.findByText("Couldn't load the vault.")).toBeInTheDocument();
    const retry = screen.getByRole("button", { name: "Retry" });
    expect(retry).toHaveAttribute("data-oi-control", "shell#retry");
    await userEvent.click(retry);
    await waitFor(() => expect(reads().vaultMedia).toHaveBeenCalledTimes(2));
    for (const call of reads().vaultMedia.mock.calls) expect(call).toEqual([undefined]);
    expect(await screen.findByText("Couldn't load the vault.")).toBeInTheDocument();
  });

  it("a failed folders read shows its error while All media still loads", async () => {
    overrides = { vaultLists: "error" };
    await openRoute("/fanvue-manager/vault");
    expect(await screen.findByText("Couldn't load the folders.")).toBeInTheDocument();
    expect(await gridTiles()).toHaveLength(12);
  });

  it("a read the Official API lacks shows greyed with its reason", async () => {
    overrides = { vaultMedia: { lacks: "vault_media" } };
    await openRoute("/fanvue-manager/vault");
    const lacks = await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:vault_media"] > p' });
    expect(lacks.closest("[aria-disabled='true']")).toHaveAttribute("data-oi-reason", "platform_lacks:vault_media");
    expect(screen.queryByText("Couldn't load the vault.")).toBeNull();
  });

  it("a gone connection replaces the body with the relink panel", async () => {
    overrides = { vaultLists: "relink" };
    await openRoute("/fanvue-manager/vault");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Manage creators" })).toHaveAttribute("href", "/creators");
    expect(screen.queryByText("Retry")).toBeNull();
  });

  it("on a phone: folders as a list, the grid in two columns", async () => {
    viewport.wide = false;
    await openRoute("/fanvue-manager/vault");
    await within(await screen.findByRole("list", { name: "Vault media" })).findAllByRole("listitem");
    expect(screen.queryByRole("tablist")).toBeNull();
    const folders = screen.getByRole("list", { name: "Folders" });
    expect(within(folders).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "All media", "Beach day", "Behind the scenes", "Outfits", "Best sellers",
    ]);
    expect(grid().className.split(" ")).toContain("grid-cols-2");
    await userEvent.click(within(folders).getByRole("button", { name: "Beach day" }));
    expect(within(folders).getByRole("button", { name: "Beach day" })).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(reads().vaultMedia).toHaveBeenLastCalledWith({ list_id: 700000000400001 }));
    expectControlsTagged();
  });
});

describe("Settings › Account", () => {
  const rowOf = (label: string) => screen.getByText(label, { selector: "dt" }).parentElement!;

  it("shows display name, handle and avatar read-only, each edit greyed Not wired", async () => {
    await openRoute("/fanvue-manager/settings/account");
    expect(await within(await screen.findByText("Display name", { selector: "dt" }).then((d) => d.parentElement!)).findByText("Serena Holt")).toBeInTheDocument();
    expect(within(rowOf("Handle")).getByText("@serenaholt")).toBeInTheDocument();
    const avatar = rowOf("Avatar").querySelector("img")!;
    expect(avatar.getAttribute("src")).toMatch(/^\/img\?/);
    expect(avatar.getAttribute("src")).toContain("account_id=fv-a");
    expectNotWired(screen.getByRole("button", { name: "Edit display name" }), "/settings/account#name");
    expectNotWired(screen.getByRole("button", { name: "Edit handle" }), "/settings/account#handle");
    expectNotWired(screen.getByRole("button", { name: "Change avatar" }), "/settings/account#avatar");
    expect(root().querySelector("input, textarea, select")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Edit display name" }));
    expect(screen.queryByRole("textbox")).toBeNull();
    expectControlsTagged();
  });

  it("a skeleton while /users/me loads", async () => {
    overrides = { me: "loading" };
    await openRoute("/fanvue-manager/settings/account");
    const card = screen.getByRole("heading", { name: "Profile" }).closest("section")!;
    expect(card.querySelector("[data-loading]")).toBeInTheDocument();
    expect(screen.queryByText("Display name")).toBeNull();
  });

  it("an empty profile shows dashes, like every /users/me page", async () => {
    overrides = { me: "empty" };
    await openRoute("/fanvue-manager/settings/account");
    expect(within(await screen.findByText("Display name", { selector: "dt" }).then((d) => d.parentElement!)).getByText("–")).toBeInTheDocument();
    expect(within(rowOf("Handle")).getByText("–")).toBeInTheDocument();
    expect(screen.queryByText("No account details yet.")).toBeNull();
  });

  it("a failed read shows the error and Retry reads again", async () => {
    overrides = { me: "error" };
    await openRoute("/fanvue-manager/settings/account");
    expect(await screen.findByText("Couldn't load the account.")).toBeInTheDocument();
    const before = reads().me.mock.calls.length;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads().me.mock.calls.length).toBeGreaterThan(before));
    for (const call of reads().me.mock.calls) expect(call).toEqual([]);
  });

  it("a read the Official API lacks shows greyed with its reason", async () => {
    overrides = { me: { lacks: "profile_settings" } };
    await openRoute("/fanvue-manager/settings/account");
    const lacks = await screen.findByText("Fanvue's official API doesn't offer this", { selector: '[data-oi-reason="platform_lacks:profile_settings"] > p' });
    expect(lacks.closest("[aria-disabled='true']")).toHaveAttribute("data-oi-reason", "platform_lacks:profile_settings");
  });

  it("a gone connection replaces the body with the relink panel", async () => {
    overrides = { me: "relink" };
    await openRoute("/fanvue-manager/settings/account");
    expect(await screen.findByText("This creator's Fanvue connection needs to be linked again.")).toBeInTheDocument();
    expect(screen.queryByText("Display name")).toBeNull();
  });
});
