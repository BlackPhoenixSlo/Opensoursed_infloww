import { readFileSync } from "node:fs";
import path from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import { FanslyManagerPage } from "@/components/fansly-manager/FanslyManagerPage";
import { buildMove } from "@/components/fansly-manager/fanslyVaultForm";
import { setBlurMode } from "@/hooks/useBlurMode";
import { vaultListsKey, vaultMediaKey } from "@/hooks/useVaultMedia";
import { VAULT_WRITES, vaultWrites, type VaultWritesAction } from "@/components/fanvue-manager/vaultWritesForm";
import { findNavLink } from "@/lib/nav";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({
  useFlags: () => flags,
  useFlag: (f?: keyof FeatureFlags) => (f ? flags?.[f] : true),
}));
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", async (orig) => ({
  ...(await orig<typeof import("@/components/shell/useGrantedPages")>()),
  useGrantedPages: () => granted,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: ACCOUNTS } }),
  useActiveAccounts: () => ACCOUNTS,
}));
const ACCOUNTS = [{ id: "fy-1", nickname: "Fixture Fansly", platform: "fansly", has_session: true }];

const BEACH = "900733873764769793";
const OUTFITS = "900733873764769801";
const MESSAGES = "900733873764769700";
const M1 = "900611155333562368";
const M2 = "900611155333562369";
const LISTS = {
  list: [
    { id: MESSAGES, type: "builtin", name: "Messages", hasMedia: true, mediaCount: 1 },
    { id: BEACH, type: "custom", name: "Fixture Beach", hasMedia: true, mediaCount: 1 },
    { id: OUTFITS, type: "custom", name: "Fixture Outfits", hasMedia: false, mediaCount: 0 },
  ],
  hasMore: false,
};
const media = (id: string, type = "photo") => ({ id, type, canView: true, isReady: true, files: { thumb: { url: `https://cdn.test/${id}.jpg` } } });
let lists: Response | null;
let all: string[];
let albums: Record<string, string[]>;
let refused: Set<string>;
let removeFails: boolean;

const page = (url: string, rows: string[]) => {
  const q = new URLSearchParams(url.split("?")[1]);
  const off = Number(q.get("offset"));
  const lim = Number(q.get("limit"));
  return jsonRes({ list: rows.slice(off, off + lim).map((id) => media(id, id === M2 ? "video" : "photo")), hasMore: off + lim < rows.length });
};
const body = (init?: RequestInit) => JSON.parse(String(init?.body)) as { media_ids: string[] };

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  flags = { ...NO_FLAGS, fansly_manager: true };
  granted = null;
  lists = null;
  all = [M1, M2];
  albums = { [MESSAGES]: [], [BEACH]: [M1], [OUTFITS]: [] };
  refused = new Set();
  removeFails = false;
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url.startsWith("/api/of/v2/vault/lists?")) return lists ?? jsonRes(LISTS);
    if (url.startsWith("/api/of/v2/vault/media?")) {
      const list = new URLSearchParams(url.split("?")[1]).get("list_id");
      return page(url, list ? albums[list] ?? [] : all);
    }
    if (method === "POST" && url === "/admin/vault-ai/of-folders") return jsonRes({ id: "900733873764769999", name: "Fixture New", added: 0 });
    const add = url.match(/^\/admin\/vault-ai\/of-folders\/(\d+)\/add$/);
    if (method === "POST" && add) {
      const ids = body(init).media_ids;
      albums[add[1]].push(...ids.filter((id) => !refused.has(id)));
      return jsonRes({ added: ids.length });
    }
    const rm = url.match(/^\/admin\/vault-ai\/of-folders\/(\d+)\/remove$/);
    if (method === "POST" && rm) {
      if (removeFails) return jsonRes({ detail: "Fansly said no" }, 502);
      const ids = body(init).media_ids;
      albums[rm[1]] = albums[rm[1]].filter((id) => !ids.includes(id));
      return jsonRes({ removed: ids.length });
    }
    if (method === "POST" && url.endsWith("/rename")) return jsonRes({ name: "Fixture Sun" });
    if (method === "DELETE" && url.startsWith("/admin/vault-ai/of-folders/")) return jsonRes({ deleted: true });
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setBlurMode("off");
});

const header = (call: unknown[], name: string) => new Headers((call[1] as RequestInit | undefined)?.headers).get(name);
const writes = () => fetchMock.mock.calls
  .filter(([u, i]) => ((i as RequestInit | undefined)?.method ?? "GET") !== "GET" && u !== "/admin/perflog/ingest")
  .map(([u, i]) => [(i as RequestInit).method, u, (i as RequestInit).body ? JSON.parse(String((i as RequestInit).body)) : null]);
const button = (name: string) => screen.getByRole("button", { name });
const album = (name: string) => within(screen.getByRole("group", { name: "Albums" })).getByRole("button", { name });

async function open() {
  renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/vault")!} />);
  await screen.findAllByRole("img", { name: /^(Photo|Video) \d+$/ });
}

async function openAlbum(name: string) {
  fireEvent.click(album(name));
  await waitFor(() => expect(album(name)).toHaveAttribute("aria-pressed", "true"));
  if (name === "Fixture Beach") await waitFor(() => expect(screen.getAllByRole("img", { name: /^(Photo|Video) \d+$/ })).toHaveLength(albums[BEACH].length));
  else await screen.findByText("No media in this album.");
}

function pageGrants(href: string): string[] {
  const src = readFileSync(path.join(process.cwd(), "../service/permissions.py"), "utf8");
  const me = src.match(/^_ME = "([^"]+)"$/m)![1];
  const tuple = src.match(new RegExp(`^ {4}"${href}": \\("[^"]+", \\(([^)]*)\\)\\),$`, "m"))![1];
  return tuple.split(",").map((t) => t.trim()).filter(Boolean).map((t) => (t === "_ME" ? me : JSON.parse(t)));
}

describe("Fansly Media Vault", () => {
  it("shows the creator's albums and media grid from the relay, and an album reads its media by its exact id", async () => {
    await open();
    expect(album("All media")).toHaveAttribute("aria-pressed", "true");
    for (const n of ["Messages", "Fixture Beach", "Fixture Outfits"]) expect(album(n)).toBeInTheDocument();
    expect(screen.getAllByRole("img", { name: /^(Photo|Video) \d+$/ }).map((i) => i.getAttribute("alt"))).toEqual(["Photo 1", "Video 2"]);
    const read = fetchMock.mock.calls.find(([u]) => String(u).startsWith("/api/of/v2/vault/media?"))!;
    expect(header(read, "X-Account-Id")).toBe("fy-1");
    await openAlbum("Fixture Beach");
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes(`list_id=${BEACH}`))).toBe(true);
    expect(writes()).toEqual([]);
  });

  it("reads only routes its FANSLY_PAGES tuple grants", async () => {
    await open();
    const grants = pageGrants("/fansly-manager/vault");
    const paths = [...new Set(fetchMock.mock.calls.map(([u]) => String(u).split("?")[0]))];
    expect(paths.filter((p) => !grants.some((g) => p === g || p.startsWith(`${g}/`)))).toEqual([]);
  });

  it("shows a retry when the albums fail to load", async () => {
    lists = jsonRes({ detail: "boom" }, 500);
    renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/vault")!} />);
    expect(await screen.findByText("Could not load the albums.")).toBeInTheDocument();
  });

  it("New album creates it through the vault folder route", async () => {
    await open();
    fireEvent.click(button("New album"));
    fireEvent.change(screen.getByLabelText("Album name"), { target: { value: " Fixture New " } });
    fireEvent.click(button("Create"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Created "Fixture New"'));
    expect(writes()).toEqual([["POST", "/admin/vault-ai/of-folders", { account_id: "fy-1", name: "Fixture New", media_ids: [] }]]);
    const post = fetchMock.mock.calls.find(([u]) => u === "/admin/vault-ai/of-folders")!;
    expect(header(post, "X-Account-Id")).toBe("fy-1");
  });

  it("Rename and Delete stay off on All media and on Fansly's own albums", async () => {
    await open();
    expect(button("Rename album")).toBeDisabled();
    expect(button("Delete album")).toBeDisabled();
    await openAlbum("Messages");
    expect(button("Rename album")).toBeDisabled();
    expect(button("Delete album")).toBeDisabled();
  });

  it("Rename posts the new name for the album's exact id", async () => {
    await open();
    await openAlbum("Fixture Beach");
    fireEvent.click(button("Rename album"));
    fireEvent.change(screen.getByLabelText("Album name"), { target: { value: "Fixture Sun" } });
    fireEvent.click(button("Rename"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Renamed to "Fixture Sun"'));
    expect(writes()).toEqual([["POST", `/admin/vault-ai/of-folders/${BEACH}/rename`, { account_id: "fy-1", name: "Fixture Sun" }]]);
  });

  it("Delete asks first, deletes the album only and goes back to All media", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await open();
    await openAlbum("Fixture Beach");
    fireEvent.click(button("Delete album"));
    expect(confirm).toHaveBeenCalledWith('Delete the album "Fixture Beach"? Its media stay in the vault.');
    expect(writes()).toEqual([]);
    confirm.mockReturnValue(true);
    fireEvent.click(button("Delete album"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Deleted "Fixture Beach". Its media are still in the vault.'));
    expect(writes()).toEqual([["DELETE", `/admin/vault-ai/of-folders/${BEACH}?account_id=fy-1`, null]]);
    expect(album("All media")).toHaveAttribute("aria-pressed", "true");
  });

  it("Move takes picked media out of the open album into another, keeping the snowflake ids exact", async () => {
    await open();
    await openAlbum("Fixture Beach");
    fireEvent.click(button("Select"));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Photo 1" }));
    fireEvent.click(button("Move to album"));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByRole("radio", { name: "Messages" })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("radio", { name: "Fixture Beach" })).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("radio", { name: "Fixture Outfits" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Move 1" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Moved 1 item to "Fixture Outfits"'));
    expect(writes()).toEqual([
      ["POST", `/admin/vault-ai/of-folders/${OUTFITS}/add`, { account_id: "fy-1", media_ids: [M1] }],
      ["POST", `/admin/vault-ai/of-folders/${BEACH}/remove`, { account_id: "fy-1", media_ids: [M1] }],
    ]);
  });

  it("from All media the picked media are only added, and Remove from album is not offered", async () => {
    await open();
    fireEvent.click(button("Select"));
    expect(screen.queryByRole("button", { name: "Remove from album" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Video 2" }));
    fireEvent.click(button("Add to album"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("radio", { name: "Fixture Beach" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Add 1" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Added 1 item to "Fixture Beach"'));
    expect(writes()).toEqual([["POST", `/admin/vault-ai/of-folders/${BEACH}/add`, { account_id: "fy-1", media_ids: [M2] }]]);
  });

  it("Remove from album unlinks the picked media from the open album", async () => {
    await open();
    await openAlbum("Fixture Beach");
    fireEvent.click(button("Select"));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Photo 1" }));
    fireEvent.click(button("Remove from album"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Removed 1 from "Fixture Beach"'));
    expect(writes()).toEqual([["POST", `/admin/vault-ai/of-folders/${BEACH}/remove`, { account_id: "fy-1", media_ids: [M1] }]]);
  });
  it("reads through Vault Pro's shared vault cache, then revalidates both reads once so changes made on Fansly show up", async () => {
    const { queryClient } = renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/vault")!} />);
    await screen.findAllByRole("img", { name: /^(Photo|Video) \d+$/ });
    const reads = () => fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.startsWith("/api/of/v2/vault/"));
    await waitFor(() => expect(reads().filter((u) => u.includes("revalidate=1"))).toHaveLength(2));
    expect(reads().filter((u) => !u.includes("revalidate=1"))).toHaveLength(2);
    expect(queryClient.getQueryData(vaultListsKey("fy-1"))).toBeDefined();
    expect(queryClient.getQueriesData({ queryKey: vaultMediaKey("fy-1") }).length).toBeGreaterThan(0);
  });

  it("an album write refreshes the shared vault cache that Vault Pro and the chat picker read", async () => {
    const { queryClient } = renderWithProviders(<FanslyManagerPage link={findNavLink("/fansly-manager/vault")!} />);
    await screen.findAllByRole("img", { name: /^(Photo|Video) \d+$/ });
    const spy = vi.spyOn(queryClient, "invalidateQueries");
    fireEvent.click(button("New album"));
    fireEvent.change(screen.getByLabelText("Album name"), { target: { value: "Fixture New" } });
    fireEvent.click(button("Create"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Created "Fixture New"'));
    const keys = spy.mock.calls.map(([f]) => JSON.stringify(f?.queryKey));
    expect(keys).toEqual(expect.arrayContaining([JSON.stringify(vaultListsKey("fy-1")), JSON.stringify(vaultMediaKey("fy-1"))]));
  });

  it("hides every album write without the Vault Pro page grant, which the folder routes need", async () => {
    granted = new Set(["/fansly-manager/vault"]);
    await open();
    for (const n of ["New album", "Rename album", "Delete album", "Select"]) expect(screen.queryByRole("button", { name: n })).not.toBeInTheDocument();
    cleanup();
    granted = new Set(["/fansly-manager/vault", "/growth/vault-pro"]);
    await open();
    for (const n of ["New album", "Rename album", "Delete album", "Select"]) expect(button(n)).toBeInTheDocument();
  });

  it("blurs the thumbnails in SFW mode", async () => {
    act(() => setBlurMode("constant"));
    await open();
    for (const img of screen.getAllByRole("img", { name: /^(Photo|Video) \d+$/ })) expect(img).toHaveClass("blur-md");
  });

  it("Load more reads the next page past the first 24", async () => {
    all = Array.from({ length: 30 }, (_, i) => String(900611155333562368n + BigInt(i)));
    await open();
    expect(screen.getAllByRole("img", { name: /^(Photo|Video) \d+$/ })).toHaveLength(24);
    fireEvent.click(button("Load more"));
    await waitFor(() => expect(screen.getAllByRole("img", { name: /^(Photo|Video) \d+$/ })).toHaveLength(30));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("offset=24"))).toBe(true);
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("Move takes out of the open album only what really landed in the target", async () => {
    albums[BEACH] = [M1, M2];
    refused = new Set([M2]);
    await open();
    await openAlbum("Fixture Beach");
    fireEvent.click(button("Select"));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Photo 1" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Video 2" }));
    fireEvent.click(button("Move to album"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("radio", { name: "Fixture Outfits" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Move 2" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(
      'Moved 1 of 2 to "Fixture Outfits". 1 item didn\'t reach it. They stay in "Fixture Beach".'));
    expect(writes()).toEqual([
      ["POST", `/admin/vault-ai/of-folders/${OUTFITS}/add`, { account_id: "fy-1", media_ids: [M1, M2] }],
      ["POST", `/admin/vault-ai/of-folders/${BEACH}/remove`, { account_id: "fy-1", media_ids: [M1] }],
    ]);
    expect(albums[BEACH]).toEqual([M2]);
    expect(screen.getByText("1 selected")).toBeInTheDocument();
  });

  it("a failed take-out after the add says so, and Remove from album retries only the take-out", async () => {
    removeFails = true;
    await open();
    await openAlbum("Fixture Beach");
    fireEvent.click(button("Select"));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Photo 1" }));
    fireEvent.click(button("Move to album"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("radio", { name: "Fixture Outfits" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Move 1" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(
      'Added 1 item to "Fixture Outfits", but couldn\'t take them out of "Fixture Beach"'));
    expect(screen.getByRole("checkbox", { name: "Select Photo 1" })).toBeChecked();
    removeFails = false;
    fireEvent.click(button("Remove from album"));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent('Removed 1 from "Fixture Beach"'));
    expect(writes().map(([m, u]) => `${m} ${u}`)).toEqual([
      `POST /admin/vault-ai/of-folders/${OUTFITS}/add`,
      `POST /admin/vault-ai/of-folders/${BEACH}/remove`,
      `POST /admin/vault-ai/of-folders/${BEACH}/remove`,
    ]);
    expect(albums).toMatchObject({ [BEACH]: [], [OUTFITS]: [M1] });
  });
});

describe("buildMove", () => {
  const run = (actions: VaultWritesAction[]) => actions.reduce(vaultWrites, VAULT_WRITES);
  const picked: VaultWritesAction[] = [{ type: "selecting", on: true }, { type: "toggle", id: M1 }];
  const CUSTOM = { type: "custom" };
  it.each<[string, VaultWritesAction[], { type: string } | null, ReturnType<typeof buildMove>]>([
    ["no dialog", picked, CUSTOM, null],
    ["no target", [...picked, { type: "addTo" }], CUSTOM, null],
    ["nothing picked", [{ type: "addTo" }, { type: "target", id: OUTFITS }], CUSTOM, null],
    ["from All media: add only", [...picked, { type: "addTo" }, { type: "target", id: OUTFITS }], null,
      { add: { listId: OUTFITS, mediaIds: [M1] }, remove: null }],
    ["from a Fansly album: add only", [{ type: "folder", id: MESSAGES }, ...picked, { type: "addTo" }, { type: "target", id: OUTFITS }], { type: "builtin" },
      { add: { listId: OUTFITS, mediaIds: [M1] }, remove: null }],
    ["from a custom album: add then remove", [{ type: "folder", id: BEACH }, ...picked, { type: "addTo" }, { type: "target", id: OUTFITS }], CUSTOM,
      { add: { listId: OUTFITS, mediaIds: [M1] }, remove: { listId: BEACH, mediaIds: [M1] } }],
    ["into the open album", [{ type: "folder", id: BEACH }, ...picked, { type: "addTo" }, { type: "target", id: BEACH }], CUSTOM, null],
  ])("%s", (_, actions, from, want) => {
    expect(buildMove(run(actions), from)).toEqual(want);
  });
});
