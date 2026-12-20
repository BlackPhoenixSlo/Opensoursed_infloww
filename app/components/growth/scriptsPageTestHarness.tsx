// vi.mock is hoisted per test file, so each ScriptsPage suite declares the relay, hook and VaultPicker mocks itself.
import { afterEach, beforeEach, expect, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import ScriptsPage from "@/components/growth/ScriptsPage";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

export const ownerCache = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  c.setQueryData(["accounts", "owner-A"], {
    accounts: [{ id: "acc-a", platform: "onlyfans" }, { id: "acc-b", platform: "onlyfans" }], active_account_id: null,
  });
  return c;
};

export const get = relay.get as unknown as Mock;
export const post = relay.post as unknown as Mock;
export const put = relay.put as unknown as Mock;
export const patch = relay.patch as unknown as Mock;
export const del = relay.delete as unknown as Mock;

export function expectInOrder(els: Element[]) {
  for (let i = 1; i < els.length; i++) {
    expect(
      els[i - 1].compareDocumentPosition(els[i]) & Node.DOCUMENT_POSITION_FOLLOWING,
      `element ${i} follows element ${i - 1}`,
    ).toBeTruthy();
  }
}

export const ROSTER = [
  { id: "acc-a", nickname: "Creator A", has_session: true },
  { id: "acc-b", nickname: "Creator B", has_session: true },
];
export const TEMPLATES = "/api/of/v2/messages/templates";
export const SETTINGS = "/api/of/v2/users/me/settings";
export const LIST_A = "/admin/saved-replies?account_id=acc-a";
export const LIST_B = "/admin/saved-replies?account_id=acc-b";
export const OVERVIEW = "/admin/saved-replies/overview";
export const RELABEL = "/admin/saved-replies/relabel?account_id=acc-a";
export const overview = { counts: {} as Record<string, number>, fail: false };

export const REPLIES = [
  {
    id: 1, account_id: "acc-a", title: "Greeting", text: "Hey there", price: 0, locked_text: false,
    media: [{ id: 501, type: "photo", files: null }], tagged_users: [9001, 9002],
  },
  { id: 2, account_id: "acc-a", title: "Unlock", text: "Unlock this one", price: 12.5, locked_text: true, media: [] },
];

export const TAGGED = [
  { ...REPLIES[0], tags: ["Opener", "VIP"], notes: "use after 9pm", updated_at: "2026-10-01T00:00:00" },
  { ...REPLIES[1], tags: [], updated_at: "2026-10-02T00:00:00" },
  { id: 3, account_id: "acc-a", title: "ask location", text: "where are you from?", price: 0, locked_text: false,
    media: [], tags: ["Opener"], script_id: "New Sub", script_step: 1, updated_at: "2026-09-01T00:00:00" },
  { id: 4, account_id: "acc-a", title: "answer job", text: "a waitress", price: 0, locked_text: false,
    media: [], script_id: "New Sub", script_step: 2, updated_at: "2026-09-02T00:00:00" },
  { id: 5, account_id: "acc-a", title: "ask fantasy", text: "any fantasies?", price: 0, locked_text: false,
    media: [], script_id: "New Sub", script_step: 2, updated_at: "2026-09-03T00:00:00" },
];

export function serve() {
  get.mockImplementation((path: string, ctx?: { accountId?: string }) => {
    if (path === TEMPLATES) return Promise.resolve([]);
    if (path === SETTINGS) return Promise.resolve({ replyOnSubscribe: ctx?.accountId === "acc-a" });
    if (path === LIST_A) return Promise.resolve({ list: REPLIES });
    if (path === OVERVIEW) {
      return overview.fail ? Promise.reject(new Error("overview down")) : Promise.resolve({
        accounts: Object.entries(overview.counts).map(([id, scripts]) => ({ id, scripts })), sequences: [], tags: [],
      });
    }
    switch (path) {
      case LIST_B:
      case "/admin/saved-replies/sequences?account_id=acc-a":
      case "/admin/saved-replies/sequences?account_id=acc-b":
        return Promise.resolve({ list: [] });
      case "/admin/saved-replies/stats?account_id=acc-a":
      case "/admin/saved-replies/stats?account_id=acc-b":
        return Promise.resolve({ stats: [] });
    }
    return Promise.reject(new Error(`unmocked GET ${path}`));
  });
  post.mockResolvedValue({});
  put.mockResolvedValue({});
  patch.mockResolvedValue({});
  del.mockResolvedValue({});
}

export function scriptsPageHooks(resetMocks: () => void) {
  beforeEach(() => {
    vi.clearAllMocks();
    resetMocks();
    overview.counts = { "acc-a": 2, "acc-b": 0 };
    overview.fail = false;
    window.history.replaceState(null, "", "/growth/scripts");
    serve();
    vi.stubGlobal("confirm", () => true);
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q }));
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });
}

export async function mount() {
  renderWithProviders(<ScriptsPage />, ownerCache());
  await screen.findByText("Hey there");
}

export async function mountList(list: object[], ready: string) {
  const reads = get.getMockImplementation()!;
  get.mockImplementation((path: string, ctx?: { accountId?: string }) =>
    path === LIST_A ? Promise.resolve({ list }) : reads(path, ctx));
  renderWithProviders(<ScriptsPage />, ownerCache());
  await screen.findByText(ready);
}

export const mountTagged = () => mountList(TAGGED, "Hey there");

type Relabel = { kind: "tag" | "sequence"; from?: string; to?: string; ids?: number[] };
export type Live = { id: number; tags?: string[]; script_id?: string | null; [k: string]: unknown };
export async function mountLive(extra: Live[] = []) {
  let data = structuredClone([...TAGGED, ...extra]) as Live[];
  const reads = get.getMockImplementation()!;
  get.mockImplementation((path: string, ctx?: { accountId?: string }) =>
    path === LIST_A ? Promise.resolve({ list: data }) : reads(path, ctx));
  post.mockImplementation((path: string, b: Relabel) => {
    if (path !== RELABEL) return Promise.resolve({});
    data = data.map((r) => {
      if (b.ids && !b.ids.includes(r.id)) return r;
      if (b.kind === "sequence") return r.script_id === b.from ? { ...r, script_id: b.to ?? null } : r;
      const tags = r.tags ?? [];
      if (b.from) return tags.includes(b.from) ? { ...r, tags: [...tags.filter((t) => t !== b.from), ...(b.to ? [b.to] : [])] } : r;
      return tags.includes(b.to!) ? r : { ...r, tags: [...tags, b.to!] };
    });
    return Promise.resolve({ updated: 1 });
  });
  await mount();
}

export const rows = () => screen.getAllByRole("listitem").filter((li) => li.closest("[aria-label='Scripts list']"));
export function rowMenuOpen(row: HTMLElement) {
  const trigger = within(row).getByRole("button", { name: "Script actions" });
  if (trigger.getAttribute("aria-expanded") !== "true") fireEvent.click(trigger);
  return screen.getByRole("menu", { name: "Script actions" });
}
export const rowItem = (row: HTMLElement, name: string) => within(rowMenuOpen(row)).getByRole("menuitem", { name });
export const nameBox = () => screen.getByPlaceholderText("Enter name");
export const sidebar = (name: string) => screen.getByRole("complementary", { name });
export const box = (title: string) => screen.getByRole("checkbox", { name: `Select ${title}` });
