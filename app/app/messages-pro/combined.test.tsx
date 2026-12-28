import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { relayGet, relayPost, nav, who } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  relayPost: vi.fn(async (..._a: unknown[]) => ({})),
  nav: { pathname: "/", search: "" },
  who: { chatter: false },
}));

let cachedSearch = { key: "\u0000", value: new URLSearchParams() };
function searchParams() {
  if (cachedSearch.key !== nav.search) cachedSearch = { key: nav.search, value: new URLSearchParams(nav.search) };
  return cachedSearch.value;
}
const router = { push: vi.fn(), replace: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn() };

vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => nav.pathname,
  useSearchParams: () => searchParams(),
  useParams: () => ({}),
  redirect: vi.fn(),
  notFound: vi.fn(),
}));

vi.mock("@/lib/relay", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/relay")>();
  const ok = vi.fn(async () => ({}));
  return {
    ...actual,
    relay: {
      get: (...args: unknown[]) => relayGet(...args),
      post: (...args: unknown[]) => relayPost(...args), patch: ok, put: ok, delete: ok, uploadFile: ok, uploadForm: ok,
    },
  };
});

vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/UserContext")>();
  const owner = { user: { username: "owner" }, logout: vi.fn() };
  const none = { user: null, logout: vi.fn() };
  const value = () => (who.chatter ? none : owner);
  return { ...actual, useUser: value, useOptionalUser: value };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/ChatterContext")>();
  const none = { chatter: null, logout: vi.fn() };
  const chatter = { chatter: { chatter_id: "ch-1", username: "chatter", display_name: "Chatter" }, logout: vi.fn() };
  const value = () => (who.chatter ? chatter : none);
  return { ...actual, useChatter: value, useOptionalChatter: value };
});
vi.mock("@/contexts/EmployeeContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { streamUp } from "@/components/chat/composerTestHarness";
import { ScopeProvider } from "@/contexts/ScopeContext";
import { usePlatformAccounts } from "@/hooks/useAccounts";
import { resetVisibleWaitForTests } from "@/hooks/useVisibleWait";
import { eventBus } from "@/lib/events";
import { perfLogSubscribe, type PerfEvent } from "@/lib/perfLog";
import { resetPlatformForTests, setPlatform } from "@/lib/platform";
import AppShell from "@/components/shell/AppShell";
import MessagesProLayout from "./layout";
import MessagesProPage from "./page";
import DeepLinkPage from "./[accountId]/[fanId]/page";

const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();

const OF_ID = "100000001";
const OF_FAN = { id: 200000001, name: "Fixture Fan One", username: "fixturefanone" };
const OF_TEXT = "OnlyFans fixture opener";
const FY_ID = "900000000000000010";
const FY_FAN = { id: "900000000000000011", name: "Fansly Fixture Fan", username: "fanslyfixturefan" };
const FY_TEXT = "Fansly fixture opener";

const OF_ACCOUNT = {
  id: OF_ID, nickname: "Olive Fixture", name: "Olive Fixture", platform: "onlyfans", color: "#e8618c",
  has_session: true, session_dead_at: null, created_at: ago(43_200), last_used_at: ago(5),
};
const FY_ACCOUNT = { ...OF_ACCOUNT, id: FY_ID, nickname: "Nova Fixture", name: "Nova Fixture", platform: "fansly" };
const PV_ID = "10000001";
const PV_ACCOUNT = { ...OF_ACCOUNT, id: PV_ID, nickname: "Paula Fixture", name: "Paula Fixture", platform: "privacy" };
const PV_FAN = { id: "10000002", name: "Pia Fixture Fan", username: "piafixturefan" };
const PV_TEXT = "privacy.com.br fixture opener";
let roster: (typeof OF_ACCOUNT)[] = [OF_ACCOUNT, FY_ACCOUNT];

const fanUser = (f: { id: number | string; name: string; username: string }) =>
  ({ ...f, avatar: null, customNickname: null, displayName: null });
const chatOf = (f: typeof OF_FAN | typeof FY_FAN, messageId: number | string, text: string) => ({
  withUser: fanUser(f),
  lastMessage: { id: messageId, text, fromUser: fanUser(f), createdAt: ago(60), mediaCount: 0, isFree: true, isTip: false, isOpened: true },
  hasUnread: false, unreadMessagesCount: 0, isOnline: false,
  canSendMessage: true, canNotSendReason: null, isMutedNotifications: false,
});
const messageOf = (id: number | string, text: string, f: typeof OF_FAN | typeof FY_FAN, creator: { id: number | string }) => ({
  id, text, fromUser: fanUser(f), toUser: creator, createdAt: ago(30), isFree: true, isOpened: true, isTip: false,
  price: 0, media: [], mediaCount: 0, isLiked: false, isPinned: false,
});

const CHATTER_ROWS = [
  { account_id: FY_ID, nickname: "Nova Fixture", color: "#0ea5e9", owner_id: "o", owner_username: "owner", is_active: true, platform: "fansly" },
  { account_id: OF_ID, nickname: "Olive Fixture", color: "#e8618c", owner_id: "o", owner_username: "owner", is_active: true },
  { account_id: "100000009", nickname: "Watcher Fixture", color: null, owner_id: "o", owner_username: "owner", is_active: true, role: "watcher" },
];

async function fixture(path: string, opts?: { accountId?: string }): Promise<unknown> {
  const [p, qs = ""] = String(path).split("?");
  if (p === "/admin/accounts") return { accounts: roster, active_account_id: OF_ID };
  if (p === "/admin/settings/applied") {
    return {
      preferences: { tz: null, report_tz: null, week_start: "monday" }, messaging: { ai_translation: true },
      permissions: { enforced: false, pages: null, scope: "all" }, flags: {},
    };
  }
  if (p === "/api/of/v2/chats") {
    const q = new URLSearchParams(qs);
    const first = (q.get("offset") ?? "0") === "0" && !q.get("filter") && !q.get("query") && !q.get("list_id");
    if (!first || opts?.accountId === PV_ID) return { list: [], hasMore: false };
    return { list: [opts?.accountId === FY_ID ? chatOf(FY_FAN, "900000000000000101", FY_TEXT) : chatOf(OF_FAN, 800000001, OF_TEXT)], hasMore: false };
  }
  if (p === `/api/of/v2/chats/${OF_FAN.id}/messages`) {
    return { list: [messageOf(900000001, OF_TEXT, OF_FAN, { id: Number(OF_ID) })], hasMore: false };
  }
  if (p === `/api/of/v2/chats/${FY_FAN.id}/messages`) {
    return { list: [messageOf("900000000000000101", FY_TEXT, FY_FAN, { id: FY_ID })], hasMore: false };
  }
  if (p === `/api/of/v2/chats/${PV_FAN.id}/messages`) {
    return { list: [messageOf("10000003", PV_TEXT, PV_FAN, { id: PV_ID })], hasMore: false };
  }
  if (p === `/api/of/v2/users/${PV_FAN.id}`) return fanUser(PV_FAN);
  if (p === `/api/of/v2/users/${OF_FAN.id}`) return fanUser(OF_FAN);
  if (p === `/api/of/v2/users/${FY_FAN.id}`) return fanUser(FY_FAN);
  return { list: [], items: [], rows: [], hasMore: false, next_cursor: null };
}

function stubViewport(width: number) {
  window.matchMedia = ((query: string) => {
    const min = /min-width:\s*(\d+)px/.exec(query);
    const max = /max-width:\s*(\d+)px/.exec(query);
    const matches = (!min || width >= Number(min[1])) && (!max || width <= Number(max[1])) && !!(min || max);
    return {
      matches, media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
      addListener: vi.fn(), removeListener: vi.fn(), dispatchEvent: vi.fn(),
    };
  }) as unknown as typeof window.matchMedia;
}

class NoopObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() { return []; }
}
class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  readyState = 0;
  onopen: unknown = null;
  onmessage: unknown = null;
  onerror: unknown = null;
  addEventListener() {}
  removeEventListener() {}
  close() {}
}
Object.defineProperty(globalThis, "EventSource", { value: FakeEventSource, configurable: true, writable: true });

beforeEach(() => {
  roster = [OF_ACCOUNT, FY_ACCOUNT];
  who.chatter = false;
  nav.pathname = "/";
  nav.search = "";
  window.history.replaceState(null, "", "/");
  relayGet.mockReset();
  relayPost.mockReset();
  relayGet.mockImplementation(fixture);
  window.localStorage.clear();
  resetPlatformForTests();
  setPlatform("onlyfans");
  stubViewport(1440);
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("IntersectionObserver", NoopObserver);
  vi.stubGlobal("ResizeObserver", NoopObserver);
  streamUp(eventBus);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
  resetPlatformForTests();
});

function signInChatter() {
  who.chatter = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (String(url).startsWith("/chatter/me/accounts")
    ? { ok: true, status: 200, json: async () => CHATTER_ROWS }
    : { ok: false, status: 404, json: async () => ({}) })));
}

function routePage(pathname: string) {
  const deepLink = /^\/messages-pro\/([^/]+)\/([^/]+)$/.exec(pathname);
  if (!deepLink) return <MessagesProPage />;
  const value = { accountId: deepLink[1], fanId: deepLink[2] };
  const params = Object.assign(Promise.resolve(value), { status: "fulfilled", value });
  return <DeepLinkPage params={params} />;
}

function routeTree(url: string, page = routePage(url.split("?")[0])) {
  const [pathname, search = ""] = url.split("?");
  nav.pathname = pathname;
  nav.search = search;
  window.history.replaceState(null, "", url);
  return (
    <ScopeProvider>
      <AppShell>
        <MessagesProLayout>{page}</MessagesProLayout>
      </AppShell>
    </ScopeProvider>
  );
}

const renderRoute = (url: string, page?: React.ReactNode) => renderWithProviders(routeTree(url, page as never), makeTestQueryClient());

const tabs = () => within(screen.getByRole("tablist", { name: "Creator tabs" }));
const tabOf = (name: string) => tabs().getByRole("tab", { name: new RegExp(name) });

function ShellProbe() {
  return <ul aria-label="Shell creators">{usePlatformAccounts().map((a) => <li key={a.id}>{a.nickname}</li>)}</ul>;
}

describe("Combined Messages Pro", () => {
  it("owner, switch on OnlyFans: both Creators' tabs, the badge on the Fansly one only, and each Thread its own Platform's rich text", async () => {
    renderRoute("/messages-pro");
    await vi.waitFor(() => expect(tabs().getAllByRole("tab")).toHaveLength(2));
    expect(within(tabOf("Nova Fixture")).getByTestId("platform-logo-fansly")).toBeInTheDocument();
    expect(within(tabOf("Olive Fixture")).queryByTestId(/^platform-logo-/)).toBeNull();
    expect(await screen.findByText(FY_TEXT)).toBeInTheDocument();
    expect(screen.getByText(OF_TEXT)).toBeInTheDocument();
    cleanup();

    renderRoute(`/messages-pro/${FY_ID}/${FY_FAN.id}`);
    expect(await screen.findByRole("toolbar", { name: "Composer toolbar" })).toBeInTheDocument();
    await vi.waitFor(() => expect(tabs().getAllByRole("tab")).toHaveLength(2));
    expect(screen.queryByRole("button", { name: "Aa" })).toBeNull();
    cleanup();

    act(() => setPlatform("fansly"));
    renderRoute(`/messages-pro/${OF_ID}/${OF_FAN.id}`);
    expect(await screen.findByRole("button", { name: "Aa" })).toBeInTheDocument();
  });

  it("privacy.com.br: with the switch on OnlyFans its Creator is a tab, picker row and phone option, each with the privacy.com.br badge", async () => {
    roster = [OF_ACCOUNT, FY_ACCOUNT, PV_ACCOUNT];
    renderRoute("/messages-pro");
    await vi.waitFor(() => expect(tabs().getAllByRole("tab")).toHaveLength(3));
    expect(within(tabOf("Paula Fixture")).getByTestId("platform-logo-privacy")).toBeInTheDocument();
    expect(tabOf("Paula Fixture")).toHaveTextContent("privacy.com.br");
    expect(within(tabOf("Olive Fixture")).queryByTestId(/^platform-logo-/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /Add a Creator/ }));
    const rows = within(await screen.findByRole("region", { name: "Creator picker" })).getAllByRole("button");
    expect(within(rows.find((r) => r.textContent?.includes("Paula Fixture"))!).getByTestId("platform-logo-privacy")).toBeInTheDocument();
    cleanup();

    stubViewport(390);
    renderRoute("/messages-pro");
    await userEvent.click(await screen.findByRole("combobox", { name: "Creator" }));
    const paula = (await screen.findAllByRole("option")).find((o) => o.textContent?.includes("Paula Fixture"))!;
    expect(within(paula).getByTestId("platform-logo-privacy")).toBeInTheDocument();
  });

  it("privacy.com.br switch: the window lists only its Creators, badged, in tabs, picker and phone select", async () => {
    roster = [OF_ACCOUNT, FY_ACCOUNT, PV_ACCOUNT];
    act(() => setPlatform("privacy"));
    renderRoute("/messages-pro");
    await vi.waitFor(() => expect(tabs().getAllByRole("tab").map((t) => t.getAttribute("title")?.split(" — ")[0])).toEqual(["Paula Fixture"]));
    expect(within(tabOf("Paula Fixture")).getByTestId("platform-logo-privacy")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Add a Creator/ }));
    const rows = within(await screen.findByRole("region", { name: "Creator picker" })).getAllByRole("button");
    expect(rows.map((r) => r.textContent?.includes("Paula Fixture"))).toEqual([true]);
    cleanup();

    stubViewport(390);
    renderRoute("/messages-pro");
    await userEvent.click(await screen.findByRole("combobox", { name: "Creator" }));
    const creators = (await screen.findAllByRole("option")).filter((o) => o.textContent?.includes("Fixture"));
    expect(creators.map((o) => o.textContent?.includes("Paula Fixture"))).toEqual([true]);
  });

  it("privacy.com.br Thread: a confirmed send settles under the Privacy Creator", async () => {
    roster = [OF_ACCOUNT, FY_ACCOUNT, PV_ACCOUNT];
    const path = `/api/of/v2/chats/${PV_FAN.id}/messages`;
    relayPost.mockImplementation(async (requestPath) => requestPath === path ? {
      id: "419", text: "hi from paula", fromUser: { id: PV_ID }, createdAt: ago(0), media: [], mediaCount: 0,
    } : {});
    renderRoute(`/messages-pro/${PV_ID}/${PV_FAN.id}`);
    expect(await screen.findByText(PV_TEXT)).toBeInTheDocument();
    expect(await screen.findByRole("toolbar", { name: "Composer toolbar" })).toBeInTheDocument();
    await userEvent.type(screen.getByPlaceholderText(/search scripts/), "hi from paula");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await vi.waitFor(() => expect(relayPost.mock.calls.some(([p]) => p === path)).toBe(true));
    const sent = relayPost.mock.calls.find(([p]) => p === path)!;
    expect(sent[1]).toMatchObject({ text: "hi from paula" });
    expect(sent[2]).toMatchObject({ opId: expect.any(String) });
    await vi.waitFor(() => expect(document.querySelector('[data-msg-id="419"]')).toHaveTextContent("hi from paula"));
    const target = ([path, , ctx]: unknown[]) =>
      (ctx as { accountId?: string } | undefined)?.accountId ?? /^\/admin\/messages\/([^/]+)\//.exec(String(path))?.[1];
    expect(relayPost.mock.calls.map(target)).toEqual(relayPost.mock.calls.map(() => PV_ID));
  });

  it("the Creator picker lists both, the Fansly row badged", async () => {
    renderRoute("/messages-pro");
    await vi.waitFor(() => expect(tabs().getAllByRole("tab")).toHaveLength(2));
    await userEvent.click(screen.getByRole("button", { name: /Add a Creator/ }));
    const picker = within(await screen.findByRole("region", { name: "Creator picker" }));
    const rows = picker.getAllByRole("button");
    expect(rows).toHaveLength(2);
    const row = (name: string) => rows.find((r) => r.textContent?.includes(name))!;
    expect(within(row("Nova Fixture")).getByTestId("platform-logo-fansly")).toBeInTheDocument();
    expect(within(row("Olive Fixture")).queryByTestId(/^platform-logo-/)).toBeNull();
  });

  it("phone: the scope select lists both, the Fansly option badged", async () => {
    stubViewport(390);
    renderRoute("/messages-pro");
    await userEvent.click(await screen.findByRole("combobox", { name: "Creator" }));
    const options = await screen.findAllByRole("option");
    const nova = options.find((o) => o.textContent?.includes("Nova Fixture"))!;
    const olive = options.find((o) => o.textContent?.includes("Olive Fixture"))!;
    expect(within(nova).getByTestId("platform-logo-fansly")).toBeInTheDocument();
    expect(within(olive).queryByTestId(/^platform-logo-/)).toBeNull();
  });

  it("chatter: a granted Fansly Creator and a legacy OnlyFans row are tabs, the watcher is not", async () => {
    signInChatter();
    renderRoute(`/messages-pro/${FY_ID}/${FY_FAN.id}`);
    await vi.waitFor(() => expect(tabs().getAllByRole("tab").map((t) => t.getAttribute("title")?.split(" — ")[0]))
      .toEqual(["Nova Fixture", "Olive Fixture"]));
    expect(within(tabOf("Nova Fixture")).getByTestId("platform-logo-fansly")).toBeInTheDocument();
    expect(within(tabOf("Olive Fixture")).queryByTestId(/^platform-logo-/)).toBeNull();
    expect(await screen.findByRole("toolbar", { name: "Composer toolbar" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Aa" })).toBeNull();
  });

  it("a switch in the main window leaves the window's Creator alone; the main shell lists only the switch's Platform", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${OF_ID}`);
    renderRoute("/messages-pro");
    await vi.waitFor(() => expect(tabOf("Olive Fixture")).toHaveAttribute("aria-selected", "true"));
    act(() => setPlatform("fansly"));
    await new Promise((r) => setTimeout(r, 50));
    expect(tabOf("Olive Fixture")).toHaveAttribute("aria-selected", "true");
    expect(window.localStorage.getItem("chatterly:scope")).toBe(`model:${OF_ID}`);
    cleanup();

    act(() => setPlatform("onlyfans"));
    renderRoute("/", <ShellProbe />);
    const shell = within(await screen.findByRole("list", { name: "Shell creators" }));
    await vi.waitFor(() => expect(shell.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Olive Fixture"]));
  });

  it("chat.open: a row click starts it, Home before the paint aborts it, the reopen gets its own span that settles painted", async () => {
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "chat.open") seen.push(e); });
    let hold = true;
    relayGet.mockImplementation((path: string, opts?: { accountId?: string }) =>
      hold && String(path).startsWith(`/api/of/v2/chats/${OF_FAN.id}/messages`) ? new Promise(() => {}) : fixture(path, opts));
    try {
      renderRoute("/messages-pro");
      const list = () => within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!);
      await userEvent.click(await list().findByText(OF_FAN.name));
      await vi.waitFor(() => expect(seen.map((e) => e.phase)).toEqual(["start"]));
      hold = false;
      await userEvent.click(screen.getByRole("link", { name: "Home" }));
      await userEvent.click(await list().findByText(OF_FAN.name));
      await vi.waitFor(() => expect(seen.map((e) => e.phase)).toEqual(["start", "error", "start", "done"]));
      expect(seen[1].opId).toBe(seen[0].opId);
      expect(seen[2].opId).not.toBe(seen[0].opId);
      expect([seen[1].meta?.errName, seen[3].opId, seen[3].meta?.empty]).toEqual(["aborted", seen[2].opId, false]);
      expect(seen.map((e) => e.meta?.start)).toEqual(["press", "press", "press", "press"]);
    } finally {
      off();
    }
  });

  it("chat.open: a fan-tab click starts it; the auto-select after closing the open tab gets its own span, tagged tab", async () => {
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "chat.open") seen.push(e); });
    window.localStorage.setItem("chatterly:fan-tabs:v1:anon", JSON.stringify([
      { accountId: OF_ID, fanId: String(OF_FAN.id), name: OF_FAN.name },
      { accountId: OF_ID, fanId: "200000099", name: "Fixture Fan Two" },
    ]));
    try {
      renderRoute("/messages-pro");
      const strip = () => within(screen.getByRole("tablist", { name: "Fan tabs strip" }));
      await userEvent.click(await strip().findByRole("tab", { name: new RegExp(OF_FAN.name) }));
      await vi.waitFor(() => expect(seen.map((e) => e.phase)).toEqual(["start", "done"]));
      expect(seen[0].meta?.start).toBe("click");
      await userEvent.click(strip().getByRole("button", { name: `Close ${OF_FAN.name}` }));
      await vi.waitFor(() => expect(strip().getByRole("tab", { name: /Fixture Fan Two/ })).toHaveAttribute("aria-selected", "true"));
      await screen.findByText("No messages yet");
      await vi.waitFor(() => expect(seen.map((e) => [e.phase, e.meta?.start])).toEqual([
        ["start", "click"], ["done", "click"], ["start", "tab"], ["done", "tab"],
      ]));
    } finally {
      off();
    }
  });

  it("chat.open: a deep link (pop-out) opens with one span, tagged link", async () => {
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "chat.open") seen.push(e); });
    try {
      renderRoute(`/messages-pro/${OF_ID}/${OF_FAN.id}`);
      await vi.waitFor(() => expect(seen.map((e) => [e.phase, e.meta?.start, e.meta?.accountId])).toEqual([
        ["start", "link", OF_ID], ["done", "link", OF_ID],
      ]));
      await act(() => new Promise((r) => setTimeout(r, 100)));
      expect(seen).toHaveLength(2);
    } finally {
      off();
    }
  });

  it("below lg a mouse press only warms; the click opens the chat, tagged click", async () => {
    stubViewport(800);
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "chat.open") seen.push(e); });
    try {
      renderRoute("/messages-pro");
      const name = await within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!).findByText(OF_FAN.name);
      fireEvent.pointerDown(name.closest("button")!, { pointerType: "mouse", button: 0 });
      await act(() => new Promise((r) => setTimeout(r, 50)));
      expect(seen).toEqual([]);
      expect(document.querySelector("[data-composer-area]")).toBeNull();
      await userEvent.click(name);
      await vi.waitFor(() => expect(seen.map((e) => [e.phase, e.meta?.start])).toEqual([["start", "click"], ["done", "click"]]));
    } finally {
      off();
    }
  });

  it.each([["desktop", 1440, 1], ["below lg", 800, 0]])("%s: picking a chat reads the fan panel's profile and media before the thread answers", async (_n, width, reads) => {
    stubViewport(width);
    relayGet.mockImplementation((path: string, opts?: { accountId?: string }) =>
      (/\/messages([/?]|$)/.test(path) ? new Promise(() => {}) : fixture(path, opts)));
    renderRoute("/messages-pro");
    const name = await within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!).findByText(OF_FAN.name);
    const count = (re: RegExp) => relayGet.mock.calls.filter(([path]) => re.test(String(path))).length;
    const profile = () => count(new RegExp(`/api/of/v2/users/${OF_FAN.id}$`));
    const media = () => count(new RegExp(`/chats/${OF_FAN.id}/media\\?limit=50`));
    expect([profile(), media()]).toEqual([0, 0]);
    await userEvent.click(name);
    await vi.waitFor(() => expect(document.querySelector("[data-composer-area]")).not.toBeNull());
    expect([profile(), media()]).toEqual([reads, reads]);
  });

  it.each([
    ["pointercancel", () => fireEvent.pointerCancel(window, { pointerType: "mouse" })],
    ["release off the row", () => fireEvent.pointerUp(document.body, { pointerType: "mouse", button: 0 })],
  ])("desktop: a press undone by %s marks nothing read; a committed press marks once", async (_n, undo) => {
    renderRoute("/messages-pro");
    const row = (await within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!).findByText(OF_FAN.name)).closest("button")!;
    const marks = () => relayPost.mock.calls.map(([path]) => String(path)).filter((path) => /mark-(as-)?read$/.test(path));
    fireEvent.pointerDown(row, { pointerType: "mouse", button: 0 });
    await vi.waitFor(() => expect(document.querySelector("[data-composer-area]")).not.toBeNull());
    undo();
    await act(() => new Promise((r) => setTimeout(r, 600)));
    expect(document.querySelector("[data-composer-area]")).toBeNull();
    expect(marks()).toEqual([]);
    fireEvent.pointerDown(row, { pointerType: "mouse", button: 0 });
    fireEvent.pointerUp(row, { pointerType: "mouse", button: 0 });
    fireEvent.click(row, { detail: 1 });
    await vi.waitFor(() => expect(marks()).toEqual([
      `/admin/messages/${OF_ID}/${OF_FAN.id}/mark-read`, `/api/of/v2/chats/${OF_FAN.id}/mark-as-read`,
    ]));
  });

  it("desktop: a press-opened chat takes focus into its composer, from the fan search box and between chats", async () => {
    renderRoute("/messages-pro");
    const list = () => within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!);
    const inComposer = () => expect(document.activeElement?.closest("[data-composer-area]")).not.toBeNull();
    await userEvent.click(await screen.findByRole("button", { name: "Search" }));
    expect(screen.getByPlaceholderText("Search…")).toHaveFocus();
    await userEvent.click(await list().findByText(OF_FAN.name));
    await vi.waitFor(inComposer);
    screen.getByPlaceholderText("Search…").focus();
    await userEvent.click(await list().findByText(FY_FAN.name));
    await vi.waitFor(inComposer);
  });

  it("model.switch: a Creator tab click ends when that Creator's list paints; the active tab starts nothing", async () => {
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "model.switch") seen.push(e); });
    try {
      renderRoute("/messages-pro");
      await vi.waitFor(() => expect(tabs().getAllByRole("tab")).toHaveLength(2));
      await userEvent.click(tabOf("Nova Fixture"));
      await vi.waitFor(() => expect(seen.map((e) => [e.phase, e.meta?.accountId])).toEqual([["start", FY_ID], ["done", FY_ID]]));
      const list = within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!);
      expect([list.queryByText(FY_FAN.name) !== null, list.queryByText(OF_FAN.name)]).toEqual([true, null]);
      await userEvent.click(tabOf("Nova Fixture"));
      await act(() => new Promise((r) => setTimeout(r, 100)));
      expect(seen).toHaveLength(2);
    } finally {
      off();
    }
  });

  it("model.switch: a second tab click before the paint aborts the first; leaving the page aborts the open one", async () => {
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "model.switch") seen.push(e); });
    relayGet.mockImplementation((path: string, opts?: { accountId?: string }) =>
      opts?.accountId === FY_ID && String(path).startsWith("/api/of/v2/chats?") ? new Promise(() => {}) : fixture(path, opts));
    try {
      renderRoute("/messages-pro");
      await vi.waitFor(() => expect(tabs().getAllByRole("tab")).toHaveLength(2));
      await userEvent.click(tabOf("Nova Fixture"));
      await act(() => new Promise((r) => setTimeout(r, 100)));
      expect(seen.map((e) => e.phase)).toEqual(["start"]);
      await userEvent.click(tabOf("Olive Fixture"));
      await vi.waitFor(() => expect(seen.map((e) => [e.phase, e.meta?.accountId, e.meta?.errName])).toEqual([
        ["start", FY_ID, undefined], ["error", FY_ID, "aborted"], ["start", OF_ID, undefined], ["done", OF_ID, undefined],
      ]));
      await userEvent.click(tabOf("Nova Fixture"));
      await vi.waitFor(() => expect(seen).toHaveLength(5));
      cleanup();
      expect(seen.slice(4).map((e) => [e.phase, e.meta?.accountId, e.meta?.errName])).toEqual([["start", FY_ID, undefined], ["error", FY_ID, "aborted"]]);
    } finally {
      off();
    }
  });

  it("chat.warm: a dwell hover then click stores chat.warm trigger=hover and chat.open warm=hit warmedBy=hover", async () => {
    const seen: PerfEvent[] = [];
    const off = perfLogSubscribe((e) => { if (e.kind === "chat.warm" || e.kind === "chat.open") seen.push(e); });
    try {
      const { queryClient } = renderRoute("/messages-pro");
      queryClient.setQueryDefaults(["messages"], { gcTime: Infinity });
      const row = (await within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!).findByText(OF_FAN.name)).closest("button")!;
      fireEvent.mouseEnter(row);
      await vi.waitFor(() => expect(seen.map((e) => [e.kind, e.meta?.trigger])).toEqual([["chat.warm", "hover"]]));
      await vi.waitFor(() => expect(queryClient.getQueryData(["messages", OF_ID, OF_FAN.id])).toBeDefined());
      await userEvent.click(row);
      await vi.waitFor(() => expect(seen.filter((e) => e.kind === "chat.open").map((e) => e.phase)).toEqual(["start", "done"]));
      const open = seen.filter((e) => e.kind === "chat.open");
      expect(open.map((e) => [e.meta?.warm, e.meta?.warmedBy])).toEqual([["hit", "hover"], ["hit", "hover"]]);
      expect(seen.find((e) => e.kind === "chat.warm" && e.meta?.trigger === "press")).toBeDefined();
      expect(JSON.stringify(seen)).not.toContain(String(OF_FAN.id));
    } finally {
      off();
    }
  });

  it("chat.open: a stale empty message cache is no warm hit", async () => {
    const seen: PerfEvent[] = [];
    resetVisibleWaitForTests();
    const off = perfLogSubscribe((e) => { if (e.kind === "chat.open") seen.push(e); });
    try {
      const { queryClient } = renderRoute("/messages-pro");
      const row = (await within(document.querySelector<HTMLElement>('[data-mp-pane="fan-list"]')!).findByText(OF_FAN.name)).closest("button")!;
      queryClient.setQueryData(["messages", OF_ID, OF_FAN.id], []);
      fireEvent.click(row);
      await vi.waitFor(() => expect(seen.map((e) => [e.phase, e.meta?.warm, e.meta?.warmedBy])[0]).toEqual(["start", "miss", "none"]));
    } finally {
      off();
    }
  });
});
