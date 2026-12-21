import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";

import { relay, RelayError, type VaultMedia } from "@/lib/relay";
import type { FanVaultEntry, FanVaultHistoryResp } from "@/hooks/useFanVaultHistory";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { makeTestQueryClient, renderWithProviders, settled } from "@/test-utils";
import { observerStub, relayGet, relayPost, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";
import { VaultPicker } from "./VaultPicker";
import { SUMMARY_WAIT_MS } from "@/hooks/vaultRefresh";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
const session = vi.hoisted(() => ({
  user: { username: "owner" } as { username: string } | null,
  chatter: null as { id: number } | null,
}));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user }), useOptionalUser: () => ({ user: session.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }), useOptionalChatter: () => ({ chatter: session.chatter }) }));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()),
  useScope: () => ({ accountId: "acct-1" }),
}));


const MEDIA: VaultMedia[] = [
  { id: 7001, type: "photo", isReady: true, canView: true },
  { id: 7002, type: "video", isReady: true, canView: true, duration: 30 },
  { id: 7003, type: "video", isReady: true, canView: true, duration: 120 },
  { id: 7004, type: "video", isReady: true, canView: true, duration: 600 },
];

const FAN_HISTORY: FanVaultHistoryResp = {
  by_media: {
    "7001": {
      send_count: 1, last_sent_at: "2026-10-01T10:00:00Z", last_price_cents: 1500,
      was_purchased: true, last_purchase_at: "2026-10-01T11:00:00Z", total_paid_cents: 2500,
    },
    "7002": {
      send_count: 1, last_sent_at: "2026-10-02T10:00:00Z", last_price_cents: 0,
      was_purchased: false, last_purchase_at: null, total_paid_cents: 0,
    },
    "7003": {
      send_count: 1, last_sent_at: "2026-10-03T10:00:00Z", last_price_cents: 2000,
      was_purchased: false, last_purchase_at: null, total_paid_cents: 0,
    },
  },
};

const ALLOWED_PATHS = new Set([
  "/admin/settings/applied",
  "/admin/vault-ai/cache/summary",
  "/api/of/v2/vault/lists",
  "/chatter/me/folder-access",
  "/api/of/v2/vault/media",
  "/admin/vault-ai/items",
  "/admin/vault-ai/search-of",
  "/admin/vault/fan-history",
  "/admin/vault/fan-history/sync",
  "/admin/vault/wall-media",
  "/admin/vault/media-stats",
]);

const NEW_PLACEHOLDER = "Search hashtag, note or caption";
const TILE_HINT = "Click to select · double-click to attach";

const MIRROR_PHOTO = {
  ...MEDIA[0],
  _ai: { description: "Sunset walk on the beach", tags: ["beach", "sunset", "bikini", "golden hour"] },
};

let fanHistoryReply: () => unknown;
let mirrorCount: number;
let mirrorComplete: boolean | undefined;
let mediaReply: VaultMedia[];
let listsReply: { id: number; name: string; type: string; hasMedia: boolean; photosCount?: number; videosCount?: number }[];
let itemsReply: () => unknown;
let revalidateMedia: (() => unknown) | null;
let revalidateLists: (() => unknown) | null;
let mediaRoute: ((path: string) => unknown) | null;

beforeEach(() => {
  resetComposerHarness();
  fanHistoryReply = () => FAN_HISTORY;
  mirrorCount = 0;
  mirrorComplete = true;
  session.user = { username: "owner" };
  session.chatter = null;
  mediaReply = MEDIA;
  listsReply = [];
  itemsReply = () => ({ list: [MIRROR_PHOTO], hasMore: false, source: "mirror" });
  revalidateMedia = null;
  revalidateLists = null;
  mediaRoute = null;
  vi.stubGlobal("IntersectionObserver", observerStub);
  routeRelay("/admin/vault-ai/cache/summary", () => ({ account_id: "acct-1", count: mirrorCount, complete: mirrorComplete, running: false, last_run: null }));
  routeRelay("/api/of/v2/vault/lists", (path) =>
    revalidateLists && path.includes("revalidate=1") ? revalidateLists() : { list: listsReply, hasMore: false });
  routeRelay("/api/of/v2/vault/media", (path) => mediaRoute ? mediaRoute(path)
    : revalidateMedia && path.includes("revalidate=1") ? revalidateMedia() : { list: mediaReply, hasMore: false });
  routeRelay("/admin/vault/fan-history", () => fanHistoryReply());
  routeRelay("/admin/vault/wall-media", () => ({ media_ids: [], scanned_posts: 0, has_more: false }));
  routeRelay("/admin/vault-ai/items", () => itemsReply());
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderPicker(fanId: number | null, onConfirm: (picked: VaultMedia[]) => void = () => {}) {
  return renderWithProviders(
    <VaultPicker
      open
      onClose={() => {}}
      accountId="acct-1"
      fanId={fanId}
      initialSelectedIds={[]}
      onConfirm={onConfirm}
    />,
  );
}

const card = (id: number) => screen.getByTitle(new RegExp(`· ${id} ·`));

const cardTitles = () =>
  screen.getAllByRole("button").map((b) => b.title).filter((t) => t.endsWith(TILE_HINT));

const greyedTitles = () =>
  screen.queryAllByTestId("vault-card-greyed").map((o) => o.closest("button")!.title);

const detailsPanel = () => screen.getByRole("dialog", { name: "Media details" });
const HISTORY_LABELS = ["Purchased", "Sent (free or paid)", "Unsent (free or paid)", "Posted in feed"];
const detailsValue = (label: string) => within(detailsPanel()).getByText(label).nextElementSibling;

const requestedPaths = () =>
  [...relayGet.mock.calls, ...relayPost.mock.calls].map(([path]) => path);

describe("VaultPicker with a Fan in scope", () => {
  it("requests only the relay paths it requests today", async () => {
    renderPicker(42);
    await waitFor(() =>
      expect(requestedPaths().some((p) => p.startsWith("/admin/vault/fan-history?"))).toBe(true));

    const unknown = requestedPaths()
      .map((p) => p.split("?")[0])
      .filter((p) => !ALLOWED_PATHS.has(p));
    expect(unknown).toEqual([]);
  });

  it("says the search covers hashtags, notes and captions, and sends query= after the debounce", async () => {
    const user = userEvent.setup();
    renderPicker(42);
    const search = screen.getByPlaceholderText(NEW_PLACEHOLDER);
    const searches = () =>
      requestedPaths().filter((p) => p.startsWith("/api/of/v2/vault/media?") && p.includes("query="));

    await user.type(search, "beach");
    expect(searches()).toEqual([]);
    await waitFor(() => expect(searches()).toEqual([expect.stringContaining("query=beach")]));
  });
});

describe("VaultPicker source: mirror only once it is complete", () => {
  const paths = () => requestedPaths().map((p) => p.split("?")[0]);

  it.each([
    ["false", false],
    ["missing", undefined],
  ])("a partial mirror (complete %s, count > 0) stays on the live OF path", async (_l, complete) => {
    mirrorCount = 5;
    mirrorComplete = complete;
    renderPicker(42);
    await waitFor(() => expect(card(7002)).toBeInTheDocument());
    expect(paths()).toContain("/api/of/v2/vault/media");
    expect(paths()).not.toContain("/admin/vault-ai/items");
  });

  it("waits for the summary (loading, no grid read), then serves a complete mirror with no live read", async () => {
    mirrorCount = 5;
    let answer!: () => void;
    const summary = new Promise((r) => {
      answer = () => r({ account_id: "acct-1", count: 5, complete: true, running: false, last_run: null });
    });
    routeRelay("/admin/vault-ai/cache/summary", () => summary);
    renderPicker(42);
    await waitFor(() => expect(paths()).toContain("/admin/vault-ai/cache/summary"));
    expect(screen.getByText("Loading vault…")).toBeInTheDocument();
    expect(screen.queryByText("No media in this filter.")).toBeNull();
    expect(paths()).not.toContain("/api/of/v2/vault/media");
    expect(paths()).not.toContain("/admin/vault-ai/items");
    answer();
    await waitFor(() => expect(card(7001)).toBeInTheDocument());
    expect(paths()).toContain("/admin/vault-ai/items");
    expect(paths()).not.toContain("/api/of/v2/vault/media");
  });

  it("lists live once the summary has been pending SUMMARY_WAIT_MS", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const orig = relayGet.getMockImplementation()!;
    relayGet.mockImplementation((p, ...rest) =>
      p.includes("/admin/vault-ai/cache/summary") ? new Promise(() => {}) : orig(p, ...rest));
    onTestFinished(() => { relayGet.mockImplementation(orig); });
    renderPicker(42);
    await act(async () => { await vi.advanceTimersByTimeAsync(SUMMARY_WAIT_MS - 100); });
    expect(paths()).toContain("/admin/vault-ai/cache/summary");
    expect(screen.getByText("Loading vault…")).toBeInTheDocument();
    expect(paths()).not.toContain("/api/of/v2/vault/media");
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    await waitFor(() => expect(card(7002)).toBeInTheDocument());
    expect(paths()).toContain("/api/of/v2/vault/media");
  });

  it("a complete mirror serves a restricted chatter too (the server applies the folder limits)", async () => {
    session.user = null;
    session.chatter = { id: 3 };
    routeRelay("/chatter/me/folder-access", () => ({
      account_id: "acct-1", restricted: true, folders: [{ folder_id: 9, folder_name: "Allowed" }],
    }));
    mirrorCount = 5;
    renderPicker(42);
    await waitFor(() => expect(card(7001)).toBeInTheDocument());
    expect(paths()).toContain("/admin/vault-ai/items");
    expect(card(7001)).not.toHaveTextContent("beach");
    expect(screen.queryAllByRole("list", { name: "Tags" })).toEqual([]);
  });
});

describe("VaultPicker folder shortcuts", () => {
  const shortcuts = () => within(screen.getByRole("group", { name: "Folder shortcuts and actions" }));
  it("a restricted chatter only sees allowed folders, even with a stale MRU, and no All chip", async () => {
    session.user = null;
    session.chatter = { id: 3 };
    listsReply = [
      { id: 5, name: "Revoked", type: "custom", hasMedia: true },
      { id: 9, name: "Allowed", type: "custom", hasMedia: true },
    ];
    routeRelay("/chatter/me/folder-access", () => ({
      account_id: "acct-1", restricted: true,
      folders: [{ folder_id: 9, folder_name: "Allowed" }, { folder_id: 11, folder_name: "A very long granted folder name that must truncate" }],
    }));
    window.localStorage.setItem("chatterly:vault-mru:acct-1:42", JSON.stringify([5]));
    onTestFinished(() => window.localStorage.removeItem("chatterly:vault-mru:acct-1:42"));
    renderPicker(42);
    await waitFor(() => expect(shortcuts().getByRole("button", { name: /^Allowed$/ })).toBeInTheDocument());
    const long = shortcuts().getByRole("button", { name: /A very long granted folder/ });
    expect(long.className).toMatch(/truncate/);
    expect(long.className).toMatch(/min-w-0/);
    expect(shortcuts().queryByRole("button", { name: /Revoked/ })).toBeNull();
    expect(shortcuts().queryByRole("button", { name: "All" })).toBeNull();
    expect(shortcuts().getByRole("button", { name: /^Allowed$/ }).className).toMatch(/text-info/);
  });
  const revokedOrAllShown = () =>
    screen.queryByText("Revoked") ?? screen.queryByRole("button", { name: "All" }) ?? screen.queryByText("All media");
  it.each<[string, () => Promise<unknown>]>([
    ["while folder access is still loading", () => new Promise(() => {})],
    ["when folder access fails", () => Promise.reject(new RelayError(500, "boom"))],
  ])("a chatter with cached folder lists sees no folder names or All %s", async (_n, access) => {
    session.user = null;
    session.chatter = { id: 3 };
    listsReply = [{ id: 5, name: "Revoked", type: "custom", hasMedia: true }];
    routeRelay("/chatter/me/folder-access", access);
    renderPicker(42);
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => p.startsWith("/api/of/v2/vault/lists"))).toBe(true));
    await settled();
    await settled();
    expect(revokedOrAllShown()).toBeNull();
  });
});

describe("VaultPicker mirror errors", () => {
  it("a failed mirror read says so, not \"No media in this filter.\"", async () => {
    mirrorCount = 5;
    itemsReply = () => { throw new RelayError(403, null); };
    renderPicker(42);
    await waitFor(() => expect(screen.getByText(/^Failed:/)).toBeInTheDocument());
    expect(screen.queryByText("No media in this filter.")).toBeNull();
  });
});

describe("VaultPicker Refresh", () => {
  const syncs = () => relayPost.mock.calls.filter(([p]) => p.startsWith("/admin/vault-ai/sync"));
  it.each<[string, unknown, string]>([
    ["the sync failed", new RelayError(403, null), "Refresh failed"],
    ["OnlyFans unreachable", new RelayError(502, null), "Couldn't reach OnlyFans, showing saved vault"],
  ])("%s: disabled while it runs, then says so", async (_n, err, note) => {
    mirrorCount = 5;
    let fail!: (e: unknown) => void;
    relayPost.mockImplementation((path: string) =>
      path.startsWith("/admin/vault-ai/sync") ? new Promise((_r, rej) => { fail = rej; }) : Promise.resolve({}));
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    renderPicker(42);
    await waitFor(() => expect(card(7001)).toBeInTheDocument());
    const refresh = screen.getByRole("button", { name: "refresh" });
    fireEvent.click(refresh);
    await waitFor(() => expect(refresh).toBeDisabled());
    fireEvent.click(refresh);
    expect(syncs()).toHaveLength(1);
    await act(async () => fail(err));
    await waitFor(() => expect(screen.getByText(note)).toBeInTheDocument());
    expect(refresh).not.toBeDisabled();
  });
});

describe("VaultPicker cards with a Fan in scope", () => {
  it("greys out the purchased and free-sent cards only, and none while fan-history is pending", async () => {
    fanHistoryReply = () => new Promise(() => {});
    const pending = renderPicker(42);
    await waitFor(() =>
      expect(requestedPaths().some((p) => p.startsWith("/admin/vault/fan-history?"))).toBe(true));
    expect(screen.getAllByTitle(TILE_HINT)).toHaveLength(4);
    expect(greyedTitles()).toEqual([]);
    pending.unmount();

    fanHistoryReply = () => FAN_HISTORY;
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    expect(greyedTitles()).toEqual([
      expect.stringMatching(/^photo · 7001 · /),
      expect.stringMatching(/^video · 7002 · /),
    ]);
  });

  it("greys a never-sent free wall post and names it on the card; a priced wall post stays clear", async () => {
    const wallPath = "/admin/vault/wall-media?account_id=acct-1";
    routeRelayExact(wallPath, () => ({ media_ids: [7004], scanned_posts: 1, has_more: false }));
    const free = renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(3));
    expect(card(7004).title).toMatch(/^video · 7004 · on wall \(free\) · /);
    expect(greyedTitles()).toContain(card(7004).title);
    free.unmount();

    routeRelayExact(wallPath, () => ({ media_ids: [7004], media_prices: { "7004": 999 }, scanned_posts: 1, has_more: false }));
    renderPicker(42);
    await waitFor(() => expect(card(7004).title).toMatch(/^video · 7004 · on wall · /));
    expect(greyedTitles()).toHaveLength(2);
  });

  it("keeps sent, priced, bought, tagged and stats cards clean: a small Sent marker, no prices, rings, tags or stats", async () => {
    routeRelay("/admin/vault/media-stats", () => ({
      by_media: { "7001": { sent: 9, priced: 8, unlocks: 4, unlock_rate: 0.5, last_sent_at: "2026-12-01T00:00:00Z" } },
    }));
    const user = userEvent.setup();
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    const stats = () => requestedPaths().some((p) => p.startsWith("/admin/vault/media-stats"));
    expect(stats()).toBe(false);
    await user.selectOptions(screen.getByDisplayValue("Newest"), "Send count");
    await waitFor(() => expect(stats()).toBe(true));
    for (const id of [7001, 7002, 7003]) {
      const c = card(id);
      expect(within(c).getByRole("button", { name: "Sent" })).toHaveAttribute("title", "Price history");
      expect(c).not.toHaveTextContent(/\$|BOUGHT|SENT|Unlock/);
      expect(c.parentElement!.className).not.toMatch(/border-(err|ok|warn|info)\b/);
    }
    expect(within(document.querySelector<HTMLElement>('[data-tile-id="7004"]')!).queryByRole("button", { name: "Sent" })).toBeNull();
    expect(card(7001).title).toContain("$25");
    expect(screen.queryAllByRole("list", { name: "Tags" })).toEqual([]);
    expect(screen.queryAllByTestId("vault-card-stats")).toEqual([]);
  });

  it("keeps a greyed card selectable: confirming passes both picks in pick order", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    renderPicker(42, onConfirm);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));

    await user.click(card(7003));
    await user.click(card(7001));
    await user.click(screen.getByRole("button", { name: "Attach" }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onConfirm.mock.calls[0][0].map((m: VaultMedia) => m.id)).toEqual([7003, 7001]);
  });

  it("opens \"Media details\" from ⓘ and leaves the selection unchanged", async () => {
    const user = userEvent.setup();
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    await user.click(card(7003));
    expect(screen.getByText("1 item selected")).toBeInTheDocument();

    await user.click(within(card(7001)).getByRole("button", { name: "Media details" }));
    expect(await screen.findByRole("dialog", { name: "Media details" })).toBeInTheDocument();
    expect(screen.getByText("1 item selected")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Close media details" }));
    expect(screen.queryByRole("dialog", { name: "Media details" })).toBeNull();
    expect(screen.getByText("1 item selected")).toBeInTheDocument();
  });

  it("shows the four price history labels, \"—\" under Unsent and the total paid under Purchased", async () => {
    const user = userEvent.setup();
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    await user.click(within(card(7001)).getByRole("button", { name: "Media details" }));

    const history = within(detailsPanel()).getByRole("region", { name: "Price history" });
    expect(within(history).getAllByRole("term").map((t) => t.textContent)).toEqual(HISTORY_LABELS);
    expect(detailsValue("Unsent (free or paid)")).toHaveTextContent(/^—$/);
    expect(detailsValue("Purchased")).toHaveTextContent(/ · \$25$/);
  });

  it("opens \"Media details\" at the price history from the Sent marker", async () => {
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { value: scrollIntoView, configurable: true });
    onTestFinished(() => { delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView; });
    const user = userEvent.setup();
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));

    await user.click(within(card(7001)).getByRole("button", { name: "Media details" }));
    expect(scrollIntoView).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Close media details" }));

    await user.click(within(card(7001)).getByRole("button", { name: "Sent" }));
    const history = within(detailsPanel()).getByRole("region", { name: "Price history" });
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.contexts[0]).toBe(history);
    expect(screen.getByText("No items selected")).toBeInTheDocument();
  });

  it("narrows the loaded cards by length on the client, hiding non-videos", async () => {
    const user = userEvent.setup();
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    const length = screen.getByRole("combobox", { name: "Filter by length" });
    expect([...length.querySelectorAll("option")].map((o) => o.textContent))
      .toEqual(["Any length", "Under 1 min", "1–5 min", "Over 5 min"]);
    const requests = requestedPaths().length;

    await user.selectOptions(length, "1–5 min");
    expect(cardTitles()).toEqual([expect.stringMatching(/^video · 7003 · /)]);
    await user.selectOptions(length, "Under 1 min");
    expect(cardTitles()).toEqual([expect.stringMatching(/^video · 7002 · /)]);
    await user.selectOptions(length, "Over 5 min");
    expect(cardTitles()).toEqual([TILE_HINT]);
    await user.selectOptions(length, "Any length");
    expect(cardTitles()).toHaveLength(4);
    expect(requestedPaths()).toHaveLength(requests);
  });

  it("omits the dead unsend button on cards already sent to this Fan", async () => {
    renderPicker(42);
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    expect(screen.queryAllByRole("button", { name: "Unsend" })).toEqual([]);
  });
});

describe("VaultPicker Media details: Unsend the latest send", () => {
  const recent = () => new Date(Date.now() - 3_600_000).toISOString();
  const withIds = (ids: Record<string, string | null>, patch: Partial<FanVaultEntry> = {}): FanVaultHistoryResp => ({
    by_media: Object.fromEntries(Object.entries(FAN_HISTORY.by_media).map(([k, e]) =>
      [k, k in ids ? { ...e, last_sent_at: recent(), ...patch, last_message_id: ids[k] } : e])),
  });
  const zOf = (el: Element | null): number => {
    for (let at = el; at; at = at.parentElement) {
      const z = /(?:^|\s)z-(?:\[(\d+)\]|(\d+))(?:\s|$)/.exec(at.className);
      if (z && /(?:^|\s)fixed(?:\s|$)/.test(at.className)) return Number(z[1] ?? z[2]);
    }
    return 0;
  };

  async function openDetails(id: number) {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />
        <IfConfirmHost />
      </>,
    );
    await waitFor(() => expect(greyedTitles()).toHaveLength(2));
    await user.click(within(card(id)).getByRole("button", { name: "Media details" }));
    await screen.findByRole("dialog", { name: "Media details" });
    return user;
  }

  async function confirmUnsend(user: ReturnType<typeof userEvent.setup>, answer: "OK" | "Cancel") {
    await user.click(within(detailsPanel()).getByRole("button", { name: "Unsend" }));
    const ask = await screen.findByRole("dialog", { name: "Confirm" });
    expect(zOf(ask)).toBeGreaterThan(zOf(screen.getByRole("dialog", { name: "Vault picker" })));
    await user.click(within(ask).getByRole("button", { name: answer }));
  }

  it.each([
    ["an unbought send with a message id", 7003, { "7003": "555" }, {}, "enabled"],
    ["a bought send", 7001, { "7001": "556" }, {}, "hidden"],
    ["a send with no message id", 7003, { "7003": null }, {}, "hidden"],
    ["an old reply without the field", 7002, {}, {}, "hidden"],
    ["a send older than OnlyFans' unsend window", 7003, { "7003": "555" }, { last_sent_at: "2026-10-03T10:00:00Z" }, "disabled"],
  ] as const)("%s: Unsend %s", async (_l, id, ids, patch, state) => {
    fanHistoryReply = () => withIds(ids, patch);
    await openDetails(id);
    const button = within(detailsPanel()).queryByRole("button", { name: "Unsend" });
    if (state === "hidden") return expect(button).toBeNull();
    expect(detailsValue("Sent (free or paid)")).toContainElement(button);
    if (state === "enabled") expect(button).toBeEnabled();
    else expect(button).toBeDisabled();
  });

  it("hides Unsend from an Employee denied the unsend action", async () => {
    routeRelay("/admin/settings/applied", () => ({ permissions: { enforced: true, pages: null, scope: "all", denied_actions: ["messages#unsend"] } }));
    fanHistoryReply = () => withIds({ "7003": "555" });
    await openDetails(7003);
    await waitFor(() => expect(relayGet.mock.calls.some(([p]) => p.startsWith("/admin/settings/applied"))).toBe(true));
    await settled();
    expect(within(detailsPanel()).queryByRole("button", { name: "Unsend" })).toBeNull();
  });

  it("confirms above the picker, unsends the exact latest message id, then refetches the history", async () => {
    const big = "1234567890123456789";
    let afterUnsend = false;
    fanHistoryReply = () => withIds({ "7003": afterUnsend ? null : big });
    const del = vi.mocked(relay.delete);
    del.mockReset();
    del.mockImplementation(async () => { afterUnsend = true; return { success: true }; });
    const user = await openDetails(7003);

    await confirmUnsend(user, "Cancel");
    expect(del).not.toHaveBeenCalled();

    await confirmUnsend(user, "OK");
    await waitFor(() => expect(del).toHaveBeenCalledWith(`/api/of/v2/messages/${big}`, { accountId: "acct-1" }, { withUserId: 42 }));
    await waitFor(() => expect(within(detailsPanel()).queryByRole("button", { name: "Unsend" })).toBeNull());
  });

  it.each([
    ["it was bought meanwhile", { "7003": "555" }, { was_purchased: true }, null],
    ["a newer send replaced it", { "7003": "777" }, {}, "This send changed, check it again"],
  ] as const)("re-checks at confirm time: no DELETE once %s", async (_l, ids, patch, says) => {
    let reads = 0;
    fanHistoryReply = () => (reads++ === 0 ? withIds({ "7003": "555" }) : withIds(ids, patch));
    const del = vi.mocked(relay.delete);
    del.mockReset();
    const user = await openDetails(7003);

    await confirmUnsend(user, "OK");
    await waitFor(() => expect(reads).toBeGreaterThan(1));
    await settled();
    if (says) expect(await within(detailsPanel()).findByText(says)).toBeInTheDocument();
    else expect(within(detailsPanel()).queryByRole("button", { name: "Unsend" })).toBeNull();
    expect(del).not.toHaveBeenCalled();
  });

  it("a refused unsend says why and keeps the button", async () => {
    fanHistoryReply = () => withIds({ "7003": "555" });
    const del = vi.mocked(relay.delete);
    del.mockReset();
    del.mockResolvedValue({ success: false });
    const user = await openDetails(7003);

    await confirmUnsend(user, "OK");
    expect(await within(detailsPanel()).findByText(/OnlyFans did not confirm the unsend/)).toBeInTheDocument();
    expect(within(detailsPanel()).getByRole("button", { name: "Unsend" })).toBeEnabled();
  });
});

describe("VaultPicker with no Fan", () => {
  it("keeps today's search placeholder and adds no overlay, ⓘ, length filter, unsend, tags or notes", async () => {
    renderPicker(null);
    expect(screen.queryByPlaceholderText(NEW_PLACEHOLDER)).toBeNull();
    expect(screen.getByPlaceholderText("Search vault…")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByTitle(TILE_HINT)).toHaveLength(4));
    expect(greyedTitles()).toEqual([]);
    expect(screen.queryAllByRole("button", { name: "Media details" })).toEqual([]);
    expect(screen.queryByRole("combobox", { name: "Filter by length" })).toBeNull();
    expect(screen.queryAllByRole("button", { name: "Unsend" })).toEqual([]);
    expect(screen.queryAllByRole("list", { name: "Tags" })).toEqual([]);
  });
});


const HOVER_MEDIA: VaultMedia[] = [
  {
    id: 7101, type: "photo", isReady: true, canView: true,
    files: {
      thumb: { url: "https://cdn.example/7101-thumb.jpg" },
      preview: { url: "https://cdn.example/7101-preview.jpg" },
      full: { url: "https://cdn.example/7101-full.jpg" },
    },
  },
  {
    id: 7102, type: "video", isReady: true, canView: true, duration: 30,
    files: { thumb: { url: "https://cdn.example/7102-thumb.jpg" } },
    videoSources: { "240": "https://cdn.example/7102-240.mp4" },
  },
  {
    id: 7103, type: "photo", isReady: true, canView: true,
    files: { thumb: { url: "https://cdn.example/7103-thumb.jpg" } },
  },
];

const tiles = () => screen.getAllByTitle(TILE_HINT);
const photoPreview = () => screen.queryByAltText("Photo preview");
const selectedText = () => screen.getByText(/items? selected$/).textContent;
const confirmedIds = (onConfirm: ReturnType<typeof vi.fn>) =>
  onConfirm.mock.calls[0][0].map((m: VaultMedia) => m.id);

const hoverIn = (el: Element, pointerType = "mouse") => fireEvent.pointerEnter(el, { pointerType });
const hoverOut = (el: Element) => fireEvent.pointerLeave(el, { pointerType: "mouse" });
const scrubFrames = () => document.querySelectorAll('img[src^="/img/scrub?"]');
const cancelSids = (f: ReturnType<typeof vi.fn>) =>
  f.mock.calls
    .map(([u]) => new URL(String(u), "http://x"))
    .filter((u) => u.pathname === "/img/scrub/cancel")
    .map((u) => u.searchParams.get("sid"));

async function renderLoaded(onConfirm: (picked: VaultMedia[]) => void = () => {}) {
  renderPicker(null, onConfirm);
  await waitFor(() => expect(tiles()).toHaveLength(mediaReply.length));
}

describe("VaultPicker hover preview", () => {
  it("enlarges a hovered photo with its preview url only after the dwell, and closes on leave", async () => {
    mediaReply = HOVER_MEDIA;
    await renderLoaded();
    vi.useFakeTimers();

    hoverIn(tiles()[0]);
    act(() => { vi.advanceTimersByTime(399); });
    expect(photoPreview()).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    expect(photoPreview()).not.toBeNull();
    expect(photoPreview()!.getAttribute("src")).toContain(encodeURIComponent("https://cdn.example/7101-preview.jpg"));

    hoverOut(tiles()[0]);
    expect(photoPreview()).toBeNull();
  });

  it("falls back to the thumbnail, closes on scroll and on Esc, and never blocks a click", async () => {
    mediaReply = HOVER_MEDIA;
    await renderLoaded();
    vi.useFakeTimers();

    hoverIn(tiles()[2]);
    act(() => { vi.advanceTimersByTime(400); });
    expect(photoPreview()!.getAttribute("src")).toContain(encodeURIComponent("https://cdn.example/7103-thumb.jpg"));
    fireEvent.click(tiles()[2]);
    expect(selectedText()).toBe("1 item selected");

    fireEvent.scroll(tiles()[2].closest(".overflow-y-auto")!);
    expect(photoPreview()).toBeNull();

    hoverOut(tiles()[2]);
    hoverIn(tiles()[0]);
    act(() => { vi.advanceTimersByTime(400); });
    expect(photoPreview()).not.toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(photoPreview()).toBeNull();
  });

  it("still plays the video storyboard after the dwell", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null))));
    mediaReply = HOVER_MEDIA;
    await renderLoaded();
    vi.useFakeTimers();

    hoverIn(tiles()[1]);
    act(() => { vi.advanceTimersByTime(399); });
    expect(scrubFrames()).toHaveLength(0);
    act(() => { vi.advanceTimersByTime(1); });
    expect(scrubFrames()).toHaveLength(12);
    expect(photoPreview()).toBeNull();

    hoverOut(tiles()[1]);
    expect(scrubFrames()).toHaveLength(0);
  });

  it("drops the build shimmer and falls back to the thumb when the storyboard's frame 0 fails", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null))));
    mediaReply = HOVER_MEDIA;
    await renderLoaded();
    vi.useFakeTimers();
    const shimmer = () => tiles()[1].querySelector(".scrub-shimmer");

    hoverIn(tiles()[1]);
    act(() => { vi.advanceTimersByTime(400); });
    expect(shimmer()).not.toBeNull();
    expect(within(tiles()[1]).getByText("7s")).toBeInTheDocument();

    const frame0 = document.querySelector('img[src^="/img/scrub?"][src*="i=0"]')!;
    fireEvent.error(frame0);
    expect(shimmer()).toBeNull();
    expect(within(tiles()[1]).queryByText(/^\d+s$|^…$/)).toBeNull();
  });

  it("closing the picker mid-hover cancels the build and a reopen starts clean", async () => {
    const fetchMock = vi.fn((..._args: unknown[]) => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    mediaReply = HOVER_MEDIA;
    function Host() {
      const [open, setOpen] = useState(true);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>reopen</button>
          <VaultPicker open={open} onClose={() => setOpen(false)} accountId="acct-1" fanId={null}
            initialSelectedIds={[]} onConfirm={() => {}} />
        </>
      );
    }
    renderWithProviders(<Host />);
    await waitFor(() => expect(tiles()).toHaveLength(mediaReply.length));
    vi.useFakeTimers();

    hoverIn(tiles()[1]);
    act(() => { vi.advanceTimersByTime(400); });
    const sid = new URL(scrubFrames()[0].getAttribute("src")!, "http://x").searchParams.get("sid");
    expect(sid).toBeTruthy();
    expect(cancelSids(fetchMock)).toEqual([]);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryAllByTitle(TILE_HINT)).toHaveLength(0);
    expect(cancelSids(fetchMock)).toEqual([sid]);
    act(() => { vi.advanceTimersByTime(2000); });
    expect(cancelSids(fetchMock)).toEqual([sid]);

    fireEvent.click(screen.getByRole("button", { name: "reopen" }));
    expect(tiles()).toHaveLength(mediaReply.length);
    expect(scrubFrames()).toHaveLength(0);
  });

  it("closing during the dwell never commits the preview", async () => {
    const fetchMock = vi.fn((..._args: unknown[]) => Promise.resolve(new Response(null)));
    vi.stubGlobal("fetch", fetchMock);
    mediaReply = HOVER_MEDIA;
    const view = renderPicker(null);
    await waitFor(() => expect(tiles()).toHaveLength(mediaReply.length));
    vi.useFakeTimers();

    hoverIn(tiles()[1]);
    act(() => { vi.advanceTimersByTime(200); });
    view.rerender(<VaultPicker open={false} onClose={() => {}} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />);
    act(() => { vi.advanceTimersByTime(1000); });
    view.rerender(<VaultPicker open onClose={() => {}} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />);
    expect(scrubFrames()).toHaveLength(0);
    expect(cancelSids(fetchMock)).toEqual([]);
  });

  it("a touch tap neither previews a video nor enlarges a photo", async () => {
    mediaReply = HOVER_MEDIA;
    await renderLoaded();
    vi.useFakeTimers();

    hoverIn(tiles()[1], "touch");
    hoverIn(tiles()[0], "touch");
    act(() => { vi.advanceTimersByTime(1000); });
    expect(scrubFrames()).toHaveLength(0);
    expect(photoPreview()).toBeNull();
  });

  it("a DRM tile counts its poster ETA down until the first poster lands", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null))));
    mediaReply = [{
      id: 7104, type: "video", isReady: true, canView: true, duration: 30,
      files: {
        thumb: { url: "https://cdn.example/7104-thumb.jpg" },
        preview: { url: "https://cdn.example/7104-p.jpg", options: [
          { url: "https://cdn.example/7104-p0.jpg" }, { url: "https://cdn.example/7104-p1.jpg" },
        ] },
        drm: { manifest: { hls: "https://cdn.example/7104.m3u8" } },
      },
    } as VaultMedia];
    await renderLoaded();
    vi.useFakeTimers();

    hoverIn(tiles()[0]);
    act(() => { vi.advanceTimersByTime(400); });
    expect(scrubFrames()).toHaveLength(0);
    expect(within(tiles()[0]).getByText("2.5s")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1000); });
    expect(within(tiles()[0]).getByText("1.5s")).toBeInTheDocument();

    fireEvent.load(document.querySelector('img[src*="/admin/vault-ai/poster?"]')!);
    expect(within(tiles()[0]).queryByText(/^\d\.\ds$|^…$/)).toBeNull();
  });

  it("a pen hover previews a video like a mouse", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null))));
    mediaReply = HOVER_MEDIA;
    await renderLoaded();
    vi.useFakeTimers();

    hoverIn(tiles()[1], "pen");
    act(() => { vi.advanceTimersByTime(400); });
    expect(scrubFrames()).toHaveLength(12);
  });
});

describe("VaultPicker range select and keyboard", () => {
  it("says how to range-select and move", async () => {
    await renderLoaded();
    expect(screen.getByText(/Shift-click for a range · arrows to move/)).toBeInTheDocument();
  });

  it("shift-click selects every card between the anchor and the target", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    await renderLoaded(onConfirm);

    await user.click(tiles()[0]);
    await user.keyboard("{Shift>}");
    await user.click(tiles()[2]);
    await user.keyboard("{/Shift}");
    expect(selectedText()).toBe("3 items selected");
    await user.click(screen.getByRole("button", { name: "Attach" }));
    expect(confirmedIds(onConfirm)).toEqual([7001, 7002, 7003]);
  });

  it("shift-click adds the range to an existing selection", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    await renderLoaded(onConfirm);

    await user.click(tiles()[3]);
    await user.click(tiles()[0]);
    await user.keyboard("{Shift>}");
    await user.click(tiles()[2]);
    await user.keyboard("{/Shift}");
    expect(selectedText()).toBe("4 items selected");
    await user.click(screen.getByRole("button", { name: "Attach" }));
    expect(confirmedIds(onConfirm)).toEqual([7004, 7001, 7002, 7003]);
  });

  it("arrow keys move the focus ring and Space toggles the focused card", async () => {
    const user = userEvent.setup();
    await renderLoaded();

    await user.click(tiles()[0]);
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(tiles()[1]);
    expect(selectedText()).toBe("1 item selected");

    await user.keyboard(" ");
    expect(selectedText()).toBe("2 items selected");
    await user.keyboard(" ");
    expect(selectedText()).toBe("1 item selected");

    await user.keyboard("{ArrowLeft}");
    expect(document.activeElement).toBe(tiles()[0]);
  });

  it("Shift+arrow extends the range from the anchor", async () => {
    const user = userEvent.setup();
    await renderLoaded();

    await user.click(tiles()[1]);
    await user.keyboard("{Shift>}{ArrowRight}{ArrowRight}{/Shift}");
    expect(document.activeElement).toBe(tiles()[3]);
    expect(selectedText()).toBe("3 items selected");
  });

  it("Cmd+A and Ctrl+A select every loaded card", async () => {
    const user = userEvent.setup();
    await renderLoaded();

    act(() => tiles()[0].focus());
    await user.keyboard("{Meta>}a{/Meta}");
    expect(selectedText()).toBe("4 items selected");
    await user.click(tiles()[0]);
    await user.keyboard("{Control>}a{/Control}");
    expect(selectedText()).toBe("4 items selected");
  });

  it("Enter attaches the focused card when nothing is selected, else the selection", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const first = renderPicker(null, onConfirm);
    await waitFor(() => expect(tiles()).toHaveLength(4));
    act(() => tiles()[2].focus());
    await user.keyboard("{Enter}");
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(confirmedIds(onConfirm)).toEqual([7003]);
    first.unmount();

    const onConfirm2 = vi.fn();
    await renderLoaded(onConfirm2);
    await user.click(tiles()[0]);
    await user.keyboard("{ArrowRight}{Enter}");
    expect(onConfirm2).toHaveBeenCalledTimes(1);
    expect(confirmedIds(onConfirm2)).toEqual([7001]);
  });

  it("keys typed in the search input neither move the focus nor select", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    await renderLoaded(onConfirm);
    const search = screen.getByPlaceholderText("Search vault…");

    await user.click(search);
    await user.keyboard("{ArrowRight}{ArrowDown} {Meta>}a{/Meta}{Control>}a{/Control}{Enter}");
    expect(document.activeElement).toBe(search);
    expect(screen.getByText("No items selected")).toBeInTheDocument();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("double-click still attaches the card", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    await renderLoaded(onConfirm);

    await user.dblClick(tiles()[1]);
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(confirmedIds(onConfirm)).toEqual([7002]);
  });
});

describe("VaultPicker as a modal layer", () => {
  it("takes focus on open, keeps Tab inside, gives focus back to the opener on close", async () => {
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>Open vault</button>
          <VaultPicker open={open} onClose={() => setOpen(false)} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />
        </>
      );
    }
    renderWithProviders(<Host />);
    const opener = screen.getByRole("button", { name: "Open vault" });
    opener.focus();
    fireEvent.click(opener);
    const picker = screen.getByRole("dialog", { name: "Vault picker" });
    expect(picker).toContainElement(document.activeElement as HTMLElement);
    const items = Array.from(picker.querySelectorAll<HTMLElement>(
      'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'));
    const last = items[items.length - 1];
    last.focus();
    expect(fireEvent.keyDown(last, { key: "Tab" })).toBe(false);
    expect(items[0]).toHaveFocus();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Vault picker" })).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("leaves Escape to a modal layer opened over it (the idle overlay); takes it again once that goes", async () => {
    const { IfModal } = await import("@/components/ui/infloww");
    const { createPortal } = await import("react-dom");
    const onClose = vi.fn();
    function Host() {
      const [over, setOver] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOver((v) => !v)}>Toggle over</button>
          <VaultPicker open onClose={onClose} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />
          {over && createPortal(
            <IfModal title="Gone idle" closable={false} keyboard={false} onClose={() => {}}>idle</IfModal>, document.body)}
        </>
      );
    }
    renderWithProviders(<Host />);
    fireEvent.click(screen.getByRole("button", { name: "Toggle over" }));
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Toggle over" }));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("VaultPicker revalidates on open (fetch-diet 17)", () => {
  const FRESH: VaultMedia = { id: 7101, type: "photo", isReady: true, canView: true };
  const NEW_FOLDER = { id: 55, name: "Made on OF", type: "custom", hasMedia: true, videosCount: 0, photosCount: 1 };
  const reads = (path: string) => relayGet.mock.calls.map(([p]) => p).filter((p) => p.startsWith(`${path}?`));
  const revalidated = (path: string) => reads(path).filter((p) => p.includes("revalidate=1"));

  it("paints the cached page first, then one revalidate=1 read, then swaps the fresh page in", async () => {
    let release: (() => void) | null = null;
    revalidateMedia = () => new Promise((resolve) => {
      release = () => resolve({ list: [FRESH, ...MEDIA], hasMore: false });
    });
    revalidateLists = () => ({ list: [NEW_FOLDER], hasMore: false });
    fanHistoryReply = () => ({ by_media: { ...FAN_HISTORY.by_media, "7101": FAN_HISTORY.by_media["7002"] } });
    renderPicker(42);

    await waitFor(() => expect(card(7001)).toBeInTheDocument());
    await waitFor(() => expect(revalidated("/api/of/v2/vault/media")).toHaveLength(1));
    expect(screen.queryByTitle(/· 7101 ·/)).toBeNull();
    const media = reads("/api/of/v2/vault/media");
    expect(media[0]).not.toContain("revalidate=1");
    expect(media[media.length - 1]).toContain("revalidate=1");
    expect(revalidated("/api/of/v2/vault/media")[0]).toContain("offset=0");

    await act(async () => release!());
    await waitFor(() => expect(cardTitles()[0]).toMatch(/· 7101 ·/));
    expect(cardTitles()).toHaveLength(MEDIA.length + 1);
    expect(screen.getByRole("option", { name: /Made on OF/ })).toBeInTheDocument();
    expect(revalidated("/api/of/v2/vault/media")).toHaveLength(1);
    expect(revalidated("/api/of/v2/vault/lists")).toHaveLength(1);
    expect(relayPost.mock.calls.map(([p]) => p)).not.toContainEqual(expect.stringMatching(/\/admin\/vault(\/cache|-ai\/sync)/));
  });

  it("a changed page 1 restarts the view: page 2 re-read at the new offsets, nothing dropped or repeated", async () => {
    const m = (id: number): VaultMedia => ({ id, type: "photo", isReady: true, canView: true });
    const old = Array.from({ length: 40 }, (_, i) => m(8040 - i));
    const now = [...[8045, 8044, 8043, 8042, 8041].map(m), ...old];
    const page = (list: VaultMedia[], path: string) => {
      const off = Number(new URLSearchParams(path.split("?")[1]).get("offset"));
      return { list: list.slice(off, off + 24), hasMore: off + 24 < list.length };
    };
    let release: (() => void) | null = null;
    let dropped = false;
    mediaRoute = (path) => {
      if (!path.includes("revalidate=1")) return page(dropped ? now : old, path);
      return new Promise((resolve) => { release = () => { dropped = true; resolve(page(now, path)); }; });
    };
    const sentFree = FAN_HISTORY.by_media["7002"];
    fanHistoryReply = () => ({ by_media: Object.fromEntries(now.map((x) => [String(x.id), sentFree])) });
    renderPicker(42);

    await waitFor(() => expect(cardTitles()).toHaveLength(40));
    await waitFor(() => expect(release).not.toBeNull());
    await act(async () => release!());
    await waitFor(() => expect(cardTitles()).toHaveLength(45));
    await settled();
    const ids = cardTitles().map((t) => Number(/· (\d+) ·/.exec(t)![1]));
    expect(ids).toEqual(now.map((x) => x.id));
    expect(new Set(ids).size).toBe(45);
    expect(revalidated("/api/of/v2/vault/media").map((p) => /offset=(\d+)/.exec(p)![1])).toEqual(["0"]);
    expect(reads("/api/of/v2/vault/media").filter((p) => p.includes("offset=24"))).toHaveLength(2);
  });

  it("an unchanged page 1 leaves the view alone", async () => {
    revalidateMedia = () => ({ list: MEDIA, hasMore: false });
    renderPicker(42);
    await waitFor(() => expect(revalidated("/api/of/v2/vault/media")).toHaveLength(1));
    await settled();
    expect(cardTitles()).toHaveLength(MEDIA.length);
    expect(reads("/api/of/v2/vault/media")).toHaveLength(2);
  });

  it("a failed revalidate keeps the painted page", async () => {
    revalidateMedia = () => Promise.reject(new RelayError(502, "OnlyFans unavailable"));
    renderPicker(42);
    await waitFor(() => expect(revalidated("/api/of/v2/vault/media")).toHaveLength(1));
    await settled();
    await waitFor(() => expect(card(7001)).toBeInTheDocument());
    expect(cardTitles()).toHaveLength(MEDIA.length);
  });

  it("a complete mirror's grid is not revalidated on OF; the folder list is", async () => {
    mirrorCount = 5;
    renderPicker(42);
    await waitFor(() => expect(card(7001)).toBeInTheDocument());
    await waitFor(() => expect(revalidated("/api/of/v2/vault/lists")).toHaveLength(1));
    await settled();
    expect(reads("/api/of/v2/vault/media").filter((p) => p.includes("revalidate=1"))).toEqual([]);
  });
});

describe("VaultPicker fan-history sync", () => {
  const syncPosts = () => relayPost.mock.calls.filter(([p]) => p === "/admin/vault/fan-history/sync");

  it("syncs fan history once on open, merges into vault-history cache, and skips repeat opens", async () => {
    const client = makeTestQueryClient();
    const key = ["vault-history", "acct-1", 42];
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const synced = { by_media: { "7004": { was_purchased: true } } };
    relayPost.mockImplementation(async (path: string) =>
      path === "/admin/vault/fan-history/sync" ? { history: synced } : {});
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });

    const first = renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await waitFor(() => expect(client.getQueryData(key)).toEqual(synced));
    expect(syncPosts()).toHaveLength(1);
    expect(invalidate).not.toHaveBeenCalledWith({ queryKey: key });
    first.unmount();

    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await settled();
    expect(syncPosts()).toHaveLength(1);
  });

  it("skips fan-history sync when no fan is in scope", async () => {
    renderPicker(null);
    await waitFor(() => expect(cardTitles()).toHaveLength(MEDIA.length));
    await settled();
    expect(syncPosts()).toHaveLength(0);
  });

  it.each([
    ["fails", () => { throw new Error("transport"); }],
    ["omits history", () => ({})],
    ["omits the media map", () => ({ history: {} })],
  ])("keeps cached fan history when the sync POST %s", async (_label, respond) => {
    const client = makeTestQueryClient();
    const key = ["vault-history", "acct-1", 42];
    let ran = false;
    relayPost.mockImplementation(async (path: string) => {
      if (path === "/admin/vault/fan-history/sync") {
        ran = true;
        client.setQueryData(key, FAN_HISTORY, { updatedAt: 1 });
        return respond();
      }
      return {};
    });
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });

    renderWithProviders(
      <VaultPicker open onClose={() => {}} accountId="acct-1" fanId={42} initialSelectedIds={[]} onConfirm={() => {}} />,
      client,
    );
    await waitFor(() => expect(ran).toBe(true));
    await settled();
    expect(client.getQueryData(key)).toEqual(FAN_HISTORY);
  });

  it("starts fan-history sync immediately while vault media is still loading", async () => {
    mediaRoute = () => new Promise(() => {});
    renderPicker(42);
    await waitFor(() => expect(syncPosts()).toHaveLength(1));
  });

  it("disables Attach and shows checking purchases while fan-history sync is in flight", async () => {
    let settleSync!: (v: unknown) => void;
    relayPost.mockImplementation((path: string) =>
      path === "/admin/vault/fan-history/sync" ? new Promise((r) => { settleSync = r; }) : Promise.resolve({}));
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    const onConfirm = vi.fn();
    const user = userEvent.setup();
    renderPicker(42, onConfirm);

    const tile = () => document.querySelector<HTMLButtonElement>('[data-tile-id="7004"]');
    await waitFor(() => expect(tile()).not.toBeNull());
    await waitFor(() => expect(settleSync).toBeDefined());
    expect(screen.getByRole("status")).toHaveTextContent("Checking purchases…");
    await user.click(tile()!);
    const attach = screen.getByRole("button", { name: "Attach" });
    expect(attach).toBeDisabled();
    fireEvent.doubleClick(tile()!);
    expect(onConfirm).not.toHaveBeenCalled();

    await act(async () => settleSync({ history: { by_media: { "7004": { was_purchased: true, total_paid_cents: 1200 } } } }));
    await waitFor(() => expect(screen.queryByText("Checking purchases…")).toBeNull());
    expect(attach).toBeEnabled();
    expect(within(card(7004)).getByRole("button", { name: "Sent" })).toBeInTheDocument();
    expect(card(7004).title).toContain("$12");
  });
});

describe("VaultPicker Fresh only switch (VAULT_FRESH_FILTER)", () => {
  const freshOn = () => routeRelay("/admin/settings/applied", () => ({ vault: { fresh_filter: true } }));
  const shownIds = () => MEDIA.map((m) => m.id).filter((id) => screen.queryByTitle(new RegExp(`· ${id} ·`)));

  it("is absent with the flag off; the fan picker keeps Hide seen", async () => {
    renderPicker(42);
    await waitFor(() => expect(card(7001)).toBeTruthy());
    await settled();
    expect(screen.queryByRole("switch", { name: "Fresh only" })).toBeNull();
    expect(screen.getByText("Hide seen")).toBeTruthy();
  });

  it("fan picker: hides what this fan bought, got free, or saw on the feed", async () => {
    freshOn();
    routeRelay("/admin/vault/wall-media", () => ({ media_ids: [7004], scanned_posts: 1, has_more: false }));
    const user = userEvent.setup();
    renderPicker(42);
    const sw = await screen.findByRole("switch", { name: "Fresh only" });
    expect(screen.queryByText("Hide seen")).toBeNull();
    await waitFor(() => expect(requestedPaths().some((p) => p.startsWith("/admin/vault/wall-media"))).toBe(true));
    await settled();
    await user.click(sw);
    await waitFor(() => expect(shownIds()).toEqual([7003]));
  });

  it("mass attach waits for usage and drops selections hidden by Fresh only", async () => {
    freshOn();
    let settleUsage!: (data: { bought: number[]; sent_free: number[] }) => void;
    routeRelay("/admin/vault/used-media", () => new Promise((resolve) => { settleUsage = resolve; }));
    const onConfirm = vi.fn();
    const user = userEvent.setup();
    renderPicker(null, onConfirm);
    const sw = await screen.findByRole("switch", { name: "Fresh only" });
    await waitFor(() => expect(tiles()).toHaveLength(MEDIA.length));
    await user.click(tiles()[0]);
    await user.click(tiles()[1]);
    await user.click(sw);
    expect(sw).toHaveAttribute("aria-busy", "true");
    const attach = screen.getByRole("button", { name: "Attach" });
    expect(attach).toBeDisabled();
    await waitFor(() => expect(settleUsage).toBeDefined());
    await act(async () => settleUsage({ bought: [7001], sent_free: [] }));
    await waitFor(() => expect(attach).toBeEnabled());
    await user.click(attach);
    expect(onConfirm).toHaveBeenCalledWith([expect.objectContaining({ id: 7002 })]);
  });

  it("mass picker marks Fresh only unavailable when usage fails", async () => {
    freshOn();
    routeRelay("/admin/vault/used-media", () => Promise.reject(new RelayError(503, null)));
    const user = userEvent.setup();
    renderPicker(null);
    const sw = await screen.findByRole("switch", { name: "Fresh only" });
    await user.click(sw);
    expect(await screen.findByText("Fresh only unavailable")).toBeVisible();
    expect(sw).toBeDisabled();
    expect(sw).toHaveAttribute("aria-checked", "false");
    await waitFor(() => expect(tiles()).toHaveLength(MEDIA.length));
  });

  it("no-fan picker: hides media any fan bought or got free, account-wide", async () => {
    freshOn();
    routeRelay("/admin/vault/used-media", () => ({ bought: [7001], sent_free: [7003] }));
    const user = userEvent.setup();
    renderPicker(null);
    const sw = await screen.findByRole("switch", { name: "Fresh only" });
    await waitFor(() => expect(screen.getAllByTitle(TILE_HINT)).toHaveLength(4));
    expect(requestedPaths().some((p) => p.startsWith("/admin/vault/used-media"))).toBe(false);
    await user.click(sw);
    await waitFor(() => expect(screen.getAllByTitle(TILE_HINT)).toHaveLength(2));
  });
});

describe("VaultPicker selection UX & desktop folder sidebar", () => {
  it("shows Clear all in footer when items are selected and clears the selection", async () => {
    const user = userEvent.setup();
    renderPicker(null);
    await waitFor(() => expect(tiles()).toHaveLength(MEDIA.length));

    expect(screen.queryByRole("button", { name: "Clear all" })).toBeNull();
    await user.click(tiles()[0]);
    await user.click(tiles()[1]);
    expect(selectedText()).toBe("2 items selected");

    const clearBtn = screen.getByRole("button", { name: "Clear all" });
    await user.click(clearBtn);
    expect(screen.getByText("No items selected")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear all" })).toBeNull();
  });

  it("ignores backdrop dismiss while items are selected, and allows it when 0 are selected", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    renderWithProviders(
      <VaultPicker open onClose={onClose} accountId="acct-1" fanId={null} initialSelectedIds={[]} onConfirm={() => {}} />,
    );
    await waitFor(() => expect(tiles()).toHaveLength(MEDIA.length));

    await user.click(tiles()[0]);
    await user.click(screen.getByRole("button", { name: "Close vault picker" }));
    expect(onClose).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Clear all" }));
    await user.click(screen.getByRole("button", { name: "Close vault picker" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("renders a w-52 desktop folder sidebar alongside the grid and keeps the mobile folder select hidden on md+", async () => {
    const user = userEvent.setup();
    listsReply = [
      { id: 101, name: "Beach", type: "custom", hasMedia: true, photosCount: 4, videosCount: 0 },
      { id: 102, name: "Studio", type: "custom", hasMedia: true, photosCount: 2, videosCount: 1 },
    ];
    renderPicker(null);
    await waitFor(() => expect(tiles()).toHaveLength(MEDIA.length));

    const sidebar = await screen.findByRole("complementary", { name: "Folders" });
    expect(sidebar.className).toContain("hidden");
    expect(sidebar.className).toContain("md:block");
    expect(sidebar.className).toContain("w-52");
    expect(sidebar.className).toContain("overflow-y-auto");

    const filters = screen.getByRole("button", { name: "Search and filters" });
    expect(filters).toHaveAttribute("aria-expanded", "false");
    await user.click(filters);
    expect(filters).toHaveAttribute("aria-expanded", "true");
    const mobileSelect = screen.getByTitle("Filter by folder");
    expect(mobileSelect.className).toContain("md:hidden");

    const shortcuts = within(screen.getByRole("group", { name: "Folder shortcuts and actions" }));
    expect(shortcuts.getByRole("button", { name: "refresh" })).toBeVisible();
    expect(shortcuts.getByRole("button", { name: "captions" })).toBeVisible();
    await user.click(shortcuts.getByRole("button", { name: /Studio/ }));
    expect(within(sidebar).getByRole("button", { name: /Studio/ })).toHaveAttribute("aria-current", "true");

    const beachBtn = within(sidebar).getByRole("button", { name: /Beach/ });
    await user.click(beachBtn);
    expect(beachBtn).toHaveAttribute("aria-current", "true");
    await waitFor(() =>
      expect(requestedPaths().some((p) => p.startsWith("/api/of/v2/vault/media?") && p.includes("list_id=101"))).toBe(true),
    );
  });

  it("desktop sidebar renders one shrink-0 row per folder plus All media, and a click picks that folder", async () => {
    const user = userEvent.setup();
    listsReply = [
      { id: 101, name: "Beach", type: "custom", hasMedia: true, photosCount: 4, videosCount: 0 },
      { id: 102, name: "Studio", type: "custom", hasMedia: true, photosCount: 2, videosCount: 1 },
      { id: 103, name: "Gym", type: "custom", hasMedia: true, photosCount: 1, videosCount: 0 },
    ];
    renderPicker(null);
    await waitFor(() => expect(tiles()).toHaveLength(MEDIA.length));

    const sidebar = await screen.findByRole("complementary", { name: "Folders" });
    const rows = within(sidebar).getAllByRole("button");
    expect(rows.map((b) => b.querySelector(".text-sm")?.textContent?.replace("📁", "").trim())).toEqual([
      "All media",
      "Beach",
      "Studio",
      "Gym",
    ]);
    for (const row of rows) expect(row.className).toContain("shrink-0");
    expect(rows[0]).toHaveAttribute("aria-current", "true");

    await user.click(rows[2]);
    expect(rows[2]).toHaveAttribute("aria-current", "true");
    expect(rows[0]).not.toHaveAttribute("aria-current");
    await waitFor(() =>
      expect(requestedPaths().some((p) => p.startsWith("/api/of/v2/vault/media?") && p.includes("list_id=102"))).toBe(true),
    );
  });
});
