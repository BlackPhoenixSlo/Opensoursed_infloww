import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (orig) =>
  (await import("@/components/chat/composerTestHarness")).mockRelayModule(await orig()));

const router = vi.hoisted(() => ({
  push: vi.fn(), replace: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn(),
}));
const nav = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
  redirect: vi.fn(),
  notFound: vi.fn(),
}));

vi.mock("@/contexts/UserContext", async (orig) => {
  const value = { user: { username: "owner" }, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/UserContext")>()), useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = { chatter: null, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const employee: import("@/lib/relay").Employee = { id: 300000001, display_name: "Fixture Employee", color: null, is_active: true };
  const value: ReturnType<typeof import("@/contexts/EmployeeContext")["useEmployee"]> = {
    current: employee, roster: [employee], hydrated: true,
  };
  return { ...(await orig<typeof import("@/contexts/EmployeeContext")>()), useEmployee: () => value };
});

vi.mock("@/components/chat/ChatSurface", async () => {
  const { OpenInNewTabButton } = await import("@/components/chat/FanTabs");
  return {
    ChatSurface: ({ accountId, fanId, chat, prefetchWindowMs }: {
      accountId: string; fanId: number | string; chat: { withUser?: { name?: string }; lastMessage?: unknown };
      prefetchWindowMs?: number;
    }) => (
      <>
        <section aria-label="Thread" data-chat={chat.lastMessage ? "row" : "deep-link"} data-prefetch-window={prefetchWindowMs ?? "none"}>
          {`Creator ${accountId}, Fan ${fanId}`}
        </section>
        <OpenInNewTabButton accountId={accountId} fanId={fanId} name={chat.withUser?.name ?? ""} />
      </>
    ),
  };
});

import AppShell from "@/components/shell/AppShell";
import { MoneyRail } from "@/components/MoneyRail";
import { ModelGroupProvider, useModelGroups } from "@/contexts/ModelGroupContext";
import { ScopeProvider, useScope } from "@/contexts/ScopeContext";
import { renderWithProviders } from "@/test-utils";
import { useInboxNotificationPick } from "@/hooks/useInboxPickGate";
import { readBlurMode } from "@/hooks/useBlurMode";
import { UNREAD_WARM_REUSE_MS } from "@/hooks/useUnreadMessagesPrefetch";
import { resetRosterCountsModuleState } from "@/hooks/useRosterCounts";
import {
  expectDomOrder, observerStub, relayGet, relayPost, resetComposerHarness, routeRelay, routeRelayExact, streamUp, tooltipOf,
} from "@/components/chat/composerTestHarness";
import { SETTINGS_KEY as RAIL_SETTINGS_KEY } from "@/lib/moneyRailStorage";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { eventBus } from "@/lib/events";
import { resetReadGate } from "@/lib/ofReadGate";
import { getPlatform, setPlatform } from "@/lib/platform";
import { holdLease } from "@/lib/viewLease";
import { modelGroupStorageKey, parseModelGroups } from "@/lib/modelGroups";
import { openNotification } from "@/lib/notificationLink";
import { relay, RelayError, type OFMessage } from "@/lib/relay";
import MessagesProPage from "./page";
import DeepLinkPage from "./[accountId]/[fanId]/page";

beforeEach(() => { vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", "0"); });


const ACCOUNT_ID = "100000001";
const OTHER_ACCOUNT_ID = "100000002";
const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
const account = (id: string, name: string) => ({
  id, nickname: name, name, platform: "onlyfans", color: "#e8618c",
  has_session: true, session_dead_at: null, created_at: ago(43_200), last_used_at: ago(5),
});
const ACCOUNTS = [account(ACCOUNT_ID, "Test Creator"), account(OTHER_ACCOUNT_ID, "Other Creator")];
const COUNTS = {
  [ACCOUNT_ID]: { unread: 2, owe_reply: 0 },
  [OTHER_ACCOUNT_ID]: { unread: 5, owe_reply: 0 },
};
const FANS = [
  { id: 200000001, name: "Fixture Fan One", username: "fixturefanone" },
  { id: 200000002, name: "Fixture Fan Two", username: "fixturefantwo" },
  { id: 200000003, name: "Fixture Fan Three", username: "fixturefanthree" },
];
const FAN_FOUR = { id: 200000004, name: "Fixture Fan Four", username: "fixturefanfour" };
const fanUser = (f: (typeof FANS)[number]) => ({ ...f, avatar: null, customNickname: null, displayName: null });
const chatOf = (f: (typeof FANS)[number], i: number) => ({
  withUser: fanUser(f),
  lastMessage: {
    id: 800000000 + i, text: `Hello from ${f.name}`, fromUser: fanUser(f), createdAt: ago(60 + i),
    mediaCount: 0, isFree: true, isTip: false, isOpened: true,
  },
  hasUnread: false, unreadMessagesCount: 0, isOnline: false,
  canSendMessage: true, canNotSendReason: null, isMutedNotifications: false,
});
const CHATS = FANS.map(chatOf);
const OTHER_CHATS = [FANS[2], FAN_FOUR].map(chatOf);
const PRESENCE = { online: new Set<number>(), lastSeen: new Map<number, string>() };

let holdCreatorChats = false;

function serveFixture(accounts = ACCOUNTS) {
  routeRelay("/admin/accounts/roster-counts", () => ({ counts: COUNTS }));
  routeRelay("/admin/accounts", () => ({ accounts, active_account_id: ACCOUNT_ID }));
  routeRelay("/api/of/v2/chats?", (path, ctx) => {
    if (holdCreatorChats && ctx?.accountId === ACCOUNT_ID) return new Promise(() => {});
    const offset = new URLSearchParams(path.split("?")[1]).get("offset") ?? "0";
    const list = (ctx?.accountId === OTHER_ACCOUNT_ID ? OTHER_CHATS : CHATS)
      .map((c) => ({
        ...c,
        withUser: { ...c.withUser, lastSeen: PRESENCE.lastSeen.get(c.withUser.id) ?? null },
        isOnline: PRESENCE.online.has(c.withUser.id),
      }));
    return { list: offset === "0" ? list : [], hasMore: false };
  });
  routeRelay("/api/of/v2/users/list", (path) => {
    const ids = new URLSearchParams(path.split("?")[1]).getAll("ids").flatMap((v) => v.split(","));
    return Object.fromEntries([...FANS, FAN_FOUR].filter((f) => ids.includes(String(f.id))).map((f) => [String(f.id), fanUser(f)]));
  });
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

let releaseLease: () => void = () => {};
beforeEach(() => {
  resetReadGate();
  releaseLease = holdLease("test", [ACCOUNT_ID, OTHER_ACCOUNT_ID]);
  resetComposerHarness();
  resetRosterCountsModuleState();
  PRESENCE.online.clear();
  PRESENCE.lastSeen.clear();
  for (const spy of Object.values(router)) spy.mockClear();
  nav.pathname = "/";
  holdCreatorChats = false;
  serveFixture();
  window.history.replaceState(null, "", "/");
  stubViewport(1440);
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("ResizeObserver", observerStub);
  streamUp(eventBus);
});

afterEach(() => {
  cleanup();
  releaseLease();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});


function ScopeSwitch() {
  const { setScope } = useScope();
  return (
    <button type="button" onClick={() => setScope({ kind: "model", accountId: OTHER_ACCOUNT_ID })}>
      Scope to Other Creator
    </button>
  );
}

function pageTree(url: string, shell = false) {
  window.history.replaceState(null, "", url);
  const link = /^\/messages-pro\/([^/]+)\/([^/?]+)/.exec(url);
  const value = link && { accountId: link[1], fanId: link[2] };
  const page = value
    ? <DeepLinkPage params={Object.assign(Promise.resolve(value), { status: "fulfilled", value })} />
    : <MessagesProPage />;
  return (
    <ScopeProvider>
      {shell ? <AppShell><ScopeSwitch />{page}</AppShell> : <><ScopeSwitch />{page}</>}
    </ScopeProvider>
  );
}

const renderPage = (url: string) => renderWithProviders(pageTree(url));

function navigateTo(rendered: ReturnType<typeof renderPage>, url: string) {
  rendered.rerender(pageTree(url));
}

const threadText = () => screen.queryByRole("region", { name: "Thread" })?.textContent ?? null;
const rowsOf = (f: (typeof FANS)[number]) =>
  screen.queryAllByText(f.name).filter((el) => !el.closest('[role="tablist"], [role="dialog"]')).map((el) => el.closest("button")!);
const row = (f: (typeof FANS)[number]) => {
  const rows = rowsOf(f);
  if (rows.length !== 1) throw new Error(`expected one Fan List row for ${f.name}, found ${rows.length}`);
  return rows[0];
};
const listedFans = () =>
  [...FANS, FAN_FOUR].flatMap((f) => rowsOf(f).map((el) => ({ el, name: f.name })))
    .sort((a, b) => (a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1))
    .map((r) => r.name);
const fanTabsStrip = () => within(screen.getByRole("tablist", { name: "Fan tabs strip" }));
const fanTabNames = () => fanTabsStrip().queryAllByRole("tab").map((t) => t.textContent);
const creatorTab = (name: RegExp) =>
  within(screen.getByRole("region", { name: "Window header" })).findByRole("tab", { name });

describe("the Messages Pro page", () => {
  it("index route: the Fan List lists the fixture Fans, and clicking a row puts that Fan in the Thread", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");

    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    expectDomOrder(FANS.map(row));
    expect(threadText()).toBeNull();

    await userEvent.click(row(FANS[1]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
  });

  it("the inbox Thread rides the unread warm: it is handed UNREAD_WARM_REUSE_MS (20 s) as its prefetch window, on the index and the Deep link route (fetch-diet 16)", async () => {
    expect(UNREAD_WARM_REUSE_MS).toBe(20_000);
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const first = renderPage("/messages-pro");
    await userEvent.click(await screen.findByText("Fixture Fan Two"));
    expect(screen.getByRole("region", { name: "Thread" })).toHaveAttribute("data-prefetch-window", "20000");
    first.unmount();

    renderPage(`/messages-pro/${ACCOUNT_ID}/200000003`);
    await vi.waitFor(() => expect(screen.getByRole("region", { name: "Thread" })).toHaveAttribute("data-prefetch-window", "20000"));
  });

  it("the Fan List's press warm-up skips a thread warmed inside UNREAD_WARM_REUSE_MS (17 s ago, past the 15 s default) and reads one warmed past it (23 s ago) (fetch-diet 16)", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const threadReads = (fanId: number) =>
      relayGet.mock.calls.filter(([path]) => path.startsWith(`/api/of/v2/chats/${fanId}/messages`));
    for (const f of FANS.slice(0, 2)) {
      routeRelay(`/api/of/v2/chats/${f.id}/messages`, () => ({ list: [], hasMore: false }));
    }
    const rendered = renderWithProviders(pageTree("/messages-pro"),
      new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fixture Fan Three");
    const warmed = (f: (typeof FANS)[number], agoMs: number) => rendered.queryClient.setQueryData(
      ["messages", ACCOUNT_ID, f.id], [{ id: 700000000 + f.id % 10, text: "warmed", fromUser: { id: f.id }, createdAt: ago(2) }],
      { updatedAt: Date.now() - agoMs });
    warmed(FANS[0], 17_000);
    warmed(FANS[1], 23_000);
    relayGet.mockClear();

    await userEvent.click(row(FANS[0]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
    expect(threadReads(FANS[0].id)).toHaveLength(0);

    await userEvent.click(row(FANS[1]));
    await vi.waitFor(() => expect(threadReads(FANS[1].id)).toHaveLength(1));
  });

  it("Deep link route: the page opens with the link's Creator and Fan in the Thread", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const link = `/messages-pro/${OTHER_ACCOUNT_ID}/200000003`;

    async function expectArrived() {
      expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000003`);
      await vi.waitFor(() => expect(row(FANS[2])).toHaveAttribute("aria-current", "true"));
      expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000003`);
    }

    const first = renderPage(link);
    await expectArrived();
    first.unmount();

    const rendered = renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan One")).toBeInTheDocument();
    navigateTo(rendered, link);
    await expectArrived();
  });

  it("index route: switching the scope to another Creator clears the selection", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");

    await userEvent.click(await screen.findByText("Fixture Fan One"));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);

    await userEvent.click(screen.getByRole("button", { name: "Scope to Other Creator" }));
    expect(threadText()).toBeNull();
  });
  it("Home, the Creator tabs, Add a Creator, SFW, Online Fans and Notifications, in document order on the index route and the Deep link route; Home links to the inbox root, not the app; no roster", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);

    async function expectChromeInOrder(scoped: string) {
      const header = within(screen.getByRole("region", { name: "Window header" }));
      expect(header.queryByRole("link", { name: "Home" })).toBeNull();
      const home = within(screen.getByRole("region", { name: "Fan tabs" })).getByRole("link", { name: "Home" });
      expect(home).toHaveAttribute("href", "/messages-pro");
      const test = await header.findByRole("tab", { name: "Test Creator 2 unread" });
      const other = header.getByRole("tab", { name: "Other Creator 5 unread" });
      expect(header.getAllByRole("tab")).toEqual([test, other]);
      expectDomOrder([
        test,
        other,
        header.getByRole("button", { name: "Add a Creator" }),
        header.getByRole("switch", { name: "SFW" }),
        home,
        screen.getByRole("button", { name: "Online Fans" }),
        await screen.findByRole("button", { name: /^Notifications\b/ }),
      ]);
      await vi.waitFor(() => {
        expect(test).toHaveAttribute("aria-selected", String(scoped === ACCOUNT_ID));
        expect(other).toHaveAttribute("aria-selected", String(scoped === OTHER_ACCOUNT_ID));
      });
      expect(screen.queryByRole("button", { name: "Expand roster" })).toBeNull();
    }

    const first = renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    await expectChromeInOrder(ACCOUNT_ID);
    first.unmount();

    renderPage(`/messages-pro/${OTHER_ACCOUNT_ID}/200000003`);
    expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000003`);
    await expectChromeInOrder(OTHER_ACCOUNT_ID);
  });

  it("clicking a Creator tab switches the Fan List to that Creator and selects its tab", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Test Creator" })).toBeInTheDocument();

    const header = within(screen.getByRole("region", { name: "Window header" }));
    const other = await header.findByRole("tab", { name: "Other Creator 5 unread" });
    await userEvent.click(other);

    expect(await screen.findByRole("heading", { level: 2, name: "Other Creator" })).toBeInTheDocument();
    expect(window.localStorage.getItem("chatterly:scope")).toBe(`model:${OTHER_ACCOUNT_ID}`);
    expect(other).toHaveAttribute("aria-selected", "true");
    expect(header.getByRole("tab", { name: "Test Creator 2 unread" })).toHaveAttribute("aria-selected", "false");
  });

  it("Window header SFW: flipping it flips the shared blur store, and a chatterly-blur-mode-change event flips it back", async () => {
    window.localStorage.setItem("chatterly:blur-mode-last", "constant");
    renderPage("/messages-pro");
    const sfw = within(screen.getByRole("region", { name: "Window header" })).getByRole("switch", { name: "SFW" });
    expect(sfw).toHaveAttribute("aria-checked", "false");

    await userEvent.click(sfw);
    expect(readBlurMode()).toBe("constant");
    expect(sfw).toHaveAttribute("aria-checked", "true");

    window.localStorage.removeItem("chatterly:blur-mode");
    act(() => { window.dispatchEvent(new Event("chatterly-blur-mode-change")); });
    expect(sfw).toHaveAttribute("aria-checked", "false");
  });

  it("with no Fan selected the Thread reads the Clone's empty state under an empty Fan tabs row; at phone width neither top row renders", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const desktop = renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    expect(threadText()).toBeNull();
    expect(screen.getByText("Select any conversation to start")).toBeInTheDocument();
    const fanTabsRow = screen.getByRole("region", { name: "Fan tabs" });
    expect(fanTabsRow.childElementCount).toBe(2);
    expect(within(fanTabsRow).getByRole("tablist", { name: "Fan tabs strip" })).toBeEmptyDOMElement();
    desktop.unmount();

    stubViewport(390);
    renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Window header" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Fan tabs" })).toBeNull();
  });

  it("the Window header has no Extras overflow and no logo, All Models comes first as one split button with the Model groups caret, and neither Group chat nor the scope switcher sits in the two top rows (TODO.md B2)", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    const headerEl = screen.getByRole("region", { name: "Window header" });
    const header = within(headerEl);
    const fanTabs = screen.getByRole("region", { name: "Fan tabs" });

    expect(header.queryByRole("button", { name: "Inflowwww extras" })).toBeNull();
    const allModels = header.getByRole("button", { name: "All Models" });
    expect(header.queryByRole("link")).toBeNull();
    expect(headerEl.querySelector("svg:not(button svg)")).toBeNull();
    const caret = header.getByRole("button", { name: "Model groups" });
    expect(caret).toHaveAttribute("aria-expanded", "false");
    expect(header.queryByRole("button", { name: "Model group" })).toBeNull();
    expect(tooltipOf(allModels)).toBe("Inflowwww extra — All Models\nAll models");
    const test = await header.findByRole("tab", { name: "Test Creator 2 unread" });
    expectDomOrder([allModels, caret, test]);
    for (const name of ["Group chat", "Scope switcher"]) {
      expect(headerEl).not.toHaveTextContent(name);
      expect(fanTabs).not.toHaveTextContent(name);
    }
  });

  it("All Models stays in the strip after a Creator tab is picked, and picking it scopes the page to every Creator and warms the others", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    renderPage("/messages-pro");
    const header = within(screen.getByRole("region", { name: "Window header" }));
    expect(await screen.findByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    expect(header.getByRole("button", { name: "All Models" })).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(await header.findByRole("tab", { name: "Test Creator 2 unread" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Test Creator" })).toBeInTheDocument();
    const allModels = header.getByRole("button", { name: "All Models" });
    expect(allModels).toHaveAttribute("aria-pressed", "false");
    relayGet.mockClear();

    await userEvent.click(allModels);
    expect(await screen.findByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    expect(window.localStorage.getItem("chatterly:scope")).toBe("all");
    expect(allModels).toHaveAttribute("aria-pressed", "true");
    await vi.waitFor(() => {
      const busts = relayGet.mock.calls.map(([path]) => path).filter((p) => p.includes("roster-counts?bust="));
      expect(busts).toContain(`/admin/accounts/roster-counts?bust=${OTHER_ACCOUNT_ID}`);
    });
  });

  it("a Fan tab shows only under its own Creator: another Creator's strip leaves it out, All Models and its own Creator show it", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    await userEvent.click(await screen.findByText("Fixture Fan One"));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    expect(fanTabNames()).toEqual(["Fixture Fan One"]);

    await userEvent.click(await creatorTab(/^Other Creator/));
    expect(await screen.findByText("Fixture Fan Four")).toBeInTheDocument();
    expect(threadText()).toBeNull();
    expect(fanTabNames()).toEqual([]);

    await userEvent.click(await creatorTab(/^Test Creator/));
    await vi.waitFor(() => expect(listedFans()).toEqual(["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"]));
    expect(fanTabNames()).toEqual(["Fixture Fan One"]);
    expect(router.push).not.toHaveBeenCalled();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("under All Models, a Fan tab click opens its Thread and leaves the scope at All Models", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    renderPage("/messages-pro");
    expect(await screen.findByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    await userEvent.click(await screen.findByText("Fixture Fan One"));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FAN_FOUR));
    expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000004`);

    await userEvent.click(fanTabsStrip().getByRole("tab", { name: "Fixture Fan One" }));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);
    expect(screen.getByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    expect(row(FAN_FOUR)).toBeInTheDocument();
    expect(window.localStorage.getItem("chatterly:scope")).toBe("all");
  });

  it("a Fan List row click selects the Fan without adding a Fan tab and marks its tab active; switching Creator tabs hides it until its Creator is back", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    await userEvent.click(await screen.findByText("Fixture Fan One"));
    expect(fanTabNames()).toEqual([]);
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    const tabOne = fanTabsStrip().getByRole("tab", { name: "Fixture Fan One" });

    await userEvent.click(row(FANS[1]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    expect(fanTabNames()).toEqual(["Fixture Fan One"]);
    expect(tabOne).toHaveAttribute("aria-selected", "false");

    await userEvent.click(row(FANS[0]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);
    expect(fanTabNames()).toEqual(["Fixture Fan One"]);
    expect(tabOne).toHaveAttribute("aria-selected", "true");
    const thread = screen.getByRole("region", { name: "Thread" });
    expect(thread).toHaveAttribute("data-chat", "row");
    await userEvent.click(tabOne);
    expect(screen.getByRole("region", { name: "Thread" })).toHaveAttribute("data-chat", "row");

    await userEvent.click(await creatorTab(/^Other Creator/));
    expect(await screen.findByText("Fixture Fan Four")).toBeInTheDocument();
    expect(fanTabNames()).toEqual([]);
    await userEvent.click(await creatorTab(/^Test Creator/));
    await vi.waitFor(() => expect(listedFans()).toEqual(["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"]));
    expect(fanTabNames()).toEqual(["Fixture Fan One"]);
  });

  it("✕ on the active Fan tab opens the last remaining tab's Thread", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    await userEvent.click(await screen.findByText("Fixture Fan One"));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FANS[1]));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FANS[2]));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FANS[0]));
    expect(fanTabNames()).toEqual(["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);

    await userEvent.click(fanTabsStrip().getByRole("button", { name: "Close Fixture Fan One" }));
    expect(fanTabNames()).toEqual(["Fixture Fan Two", "Fixture Fan Three"]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000003`);
    expect(fanTabsStrip().getByRole("tab", { name: "Fixture Fan Three" })).toHaveAttribute("aria-selected", "true");
  });

  it("Ctrl+W closes the open Fan's tab and opens the last remaining one; with no tab for the open Fan it still claims the key (Electron's Ctrl+W would close the window) and changes nothing", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    const ctrlW = () => {
      const e = new KeyboardEvent("keydown", { key: "w", code: "KeyW", ctrlKey: true, bubbles: true, cancelable: true });
      act(() => { window.dispatchEvent(e); });
      return e.defaultPrevented;
    };
    await userEvent.click(await screen.findByText("Fixture Fan One"));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FANS[1]));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FANS[0]));

    expect(ctrlW()).toBe(true);
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);

    await userEvent.click(row(FANS[2]));
    expect(ctrlW()).toBe(true);
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000003`);
  });

  it("Cmd+Shift+S and Ctrl+Shift+S flip the Window header's SFW", async () => {
    renderPage("/messages-pro");
    const sfw = within(screen.getByRole("region", { name: "Window header" })).getByRole("switch", { name: "SFW" });
    expect(sfw).toHaveAttribute("aria-checked", "false");
    act(() => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "S", code: "KeyS", metaKey: true, shiftKey: true })); });
    expect(sfw).toHaveAttribute("aria-checked", "true");
    act(() => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "S", code: "KeyS", ctrlKey: true, shiftKey: true })); });
    expect(sfw).toHaveAttribute("aria-checked", "false");
  });

  it("closing the last pin clears the thread only when its fan is open", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    await userEvent.click(await screen.findByText("Fixture Fan One"));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(fanTabsStrip().getByRole("button", { name: "Close Fixture Fan One" }));
    expect(threadText()).toBeNull();
    expect(screen.getByText("Select any conversation to start")).toBeInTheDocument();
    expect(fanTabNames()).toEqual([]);

    await userEvent.click(row(FANS[0]));
    await userEvent.click(screen.getByRole("button", { name: "Open in new tab" }));
    await userEvent.click(row(FANS[1]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    await userEvent.click(fanTabsStrip().getByRole("button", { name: "Close Fixture Fan One" }));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    const fanTabsRow = screen.getByRole("region", { name: "Fan tabs" });
    expect(fanTabsRow.childElementCount).toBe(2);
    expect(within(fanTabsRow).getByRole("tablist", { name: "Fan tabs strip" })).toBeEmptyDOMElement();
  });

  const CREATOR_TABS_KEY = "chatterly:creator-tabs:v1:300000001";
  const creatorTabs = () => within(screen.getByRole("region", { name: "Window header" })).queryAllByRole("tab");

  it("?account=<id> opens on that Creator: its tab is active and the Fan List shows its rows, while the saved scope stays", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage(`/messages-pro?window=1&account=${OTHER_ACCOUNT_ID}`);

    expect(await screen.findByRole("heading", { level: 2, name: "Other Creator" })).toBeInTheDocument();
    await vi.waitFor(() => expect(listedFans()).toEqual(["Fixture Fan Three", "Fixture Fan Four"]));
    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "true");
    expect(await creatorTab(/^Test Creator/)).toHaveAttribute("aria-selected", "false");
    expect(window.localStorage.getItem("chatterly:scope")).toBe(`model:${ACCOUNT_ID}`);

    window.localStorage.setItem("chatterly:scope", `model:${OTHER_ACCOUNT_ID}`);
    const testTab = await creatorTab(/^Test Creator/);
    await userEvent.click(testTab);
    expect(await screen.findByRole("heading", { level: 2, name: "Test Creator" })).toBeInTheDocument();
    await vi.waitFor(() => expect(listedFans()).toEqual(["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"]));
    expect(testTab).toHaveAttribute("aria-selected", "true");
    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "false");
    expect(window.localStorage.getItem("chatterly:scope")).toBe(`model:${ACCOUNT_ID}`);
  });

  it("?account=<id> naming a Creator whose tab was stored as closed reopens and activates that tab", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    window.localStorage.setItem(CREATOR_TABS_KEY, JSON.stringify({ order: [], closed: [OTHER_ACCOUNT_ID] }));
    renderPage(`/messages-pro?window=1&account=${OTHER_ACCOUNT_ID}`);

    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "true");
    await vi.waitFor(() => expect(listedFans()).toEqual(["Fixture Fan Three", "Fixture Fan Four"]));
    expect(creatorTabs()).toEqual([await creatorTab(/^Test Creator 2 unread$/), await creatorTab(/^Other Creator 5 unread$/)]);
    expect(JSON.parse(window.localStorage.getItem(CREATOR_TABS_KEY)!)).toEqual({ order: [], closed: [] });
    expect(window.localStorage.getItem("chatterly:scope")).toBe(`model:${ACCOUNT_ID}`);
  });

  it("?account=<unknown id> leaves the window as it would open without the parameter", async () => {
    const stored = JSON.stringify({ order: [], closed: [OTHER_ACCOUNT_ID] });
    async function windowAt(url: string) {
      window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
      window.localStorage.setItem(CREATOR_TABS_KEY, stored);
      const rendered = renderPage(url);
      await vi.waitFor(() => expect(listedFans()).toEqual(["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"]));
      const testTab = await creatorTab(/^Test Creator 2 unread$/);
      expect(testTab).toHaveAttribute("aria-selected", "true");
      const seen = {
        heading: screen.getByRole("heading", { level: 2 }).textContent,
        onlyTestTab: creatorTabs().length === 1 && creatorTabs()[0] === testTab,
        thread: threadText(),
        savedScope: window.localStorage.getItem("chatterly:scope"),
        savedTabs: window.localStorage.getItem(CREATOR_TABS_KEY),
      };
      rendered.unmount();
      return seen;
    }

    const without = await windowAt("/messages-pro?window=1");
    expect(without).toEqual({
      heading: "Test Creator", onlyTestTab: true, thread: null,
      savedScope: `model:${ACCOUNT_ID}`, savedTabs: stored,
    });
    expect(await windowAt("/messages-pro?window=1&account=100000099")).toEqual(without);
  });


  const onlineFans = () => screen.getByRole("button", { name: "Online Fans" });
  const ONLINE_LIST = "/api/of/v2/subscribers/online-ids";
  const onlineListReads = () => relayGet.mock.calls.filter(([path]) => path.includes(ONLINE_LIST));
  const dotOf = (f: (typeof FANS)[number]) => within(row(f)).getByRole("img", { name: /^(Online|Offline)$/ });
  const popup = () => within(screen.getByRole("dialog", { name: "Online fans" }));
  const onlineFan = (f: { id: number; name: string; username: string }) => ({ id: String(f.id), name: f.name, username: f.username, avatar: null });
  const serveOnline = (byAccount: Record<string, (typeof FANS)[number][]>) =>
    routeRelay(ONLINE_LIST, (_path, ctx) => {
      const fans = byAccount[ctx?.accountId ?? ""] ?? [];
      return { ids: fans.map((f) => String(f.id)), fans: fans.map(onlineFan), capped: false, age_s: 0 };
    });

  it("hides online controls for a scoped Fansly Creator", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    resetComposerHarness();
    const previousPlatform = getPlatform();
    setPlatform("fansly");
    onTestFinished(() => setPlatform(previousPlatform));
    serveFixture(ACCOUNTS.map((a) => a.id === ACCOUNT_ID ? { ...a, platform: "fansly" } : a));
    renderPage("/messages-pro");
    const tab = await screen.findByRole("tab", { name: /^Test Creator/ });
    await userEvent.click(tab);
    await vi.waitFor(() => expect(tab).toHaveAttribute("aria-selected", "true"));
    expect(screen.queryByRole("button", { name: "Online Fans" })).toBeNull();
    expect(onlineListReads()).toHaveLength(0);
  });

  it("\"Online Fans\" sits between the Fan List header and its filters; the list and its dots read no online list until it opens a panel of the Creator's online Fans with their spend, read once; Escape closes it and the list keeps every row", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    serveOnline({ [ACCOUNT_ID]: [FANS[1]] });
    routeRelay(`/admin/fans/${ACCOUNT_ID}/spend-batch`, () => ({
      spend: { [FANS[1].id]: { spend_cents: 1559, last_purchase_at: null, subscription_status: null, expired_at: null } },
    }));
    renderPage("/messages-pro");

    const all = ["Fixture Fan One", "Fixture Fan Two", "Fixture Fan Three"];
    await vi.waitFor(() => expect(listedFans()).toEqual(all));
    const button = onlineFans();
    expectDomOrder([
      screen.getByRole("group", { name: "Fan List header" }),
      button,
      screen.getByRole("group", { name: "Inbox, settings and sort" }),
    ]);
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(dotOf(FANS[1])).toHaveAccessibleName("Offline");
    expect(onlineListReads()).toHaveLength(0);

    await userEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const onlineDialog = within(await screen.findByRole("dialog", { name: "Online fans" }));
    const fanRow = await onlineDialog.findByRole("button", { name: /^Fixture Fan Two/ });
    await vi.waitFor(() => expect(fanRow).toHaveTextContent("$15.59"));
    expect(popup().queryByText("Test Creator")).toBeNull();
    expect(popup().getByRole("button", { name: "Message all online fans" })).toBeInTheDocument();
    expect(onlineListReads()).toHaveLength(1);
    expect(onlineListReads()[0][1]?.accountId).toBe(ACCOUNT_ID);
    await vi.waitFor(() => expect(dotOf(FANS[1])).toHaveAccessibleName("Online"));
    expect(listedFans()).toEqual(all);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Online fans" })).toBeNull();
    expect(button).toHaveAttribute("aria-expanded", "false");
  });

  it("a Fan's row in the Online fans panel opens that Fan's chat and closes the panel; its chat icon does the same", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    serveOnline({ [ACCOUNT_ID]: [FANS[0], FANS[2]] });
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toHaveLength(3));

    await userEvent.click(onlineFans());
    await userEvent.click(await popup().findByRole("button", { name: /^Fixture Fan Three/ }));
    expect(screen.queryByRole("dialog", { name: "Online fans" })).toBeNull();
    await vi.waitFor(() => expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan ${FANS[2].id}`));

    await userEvent.click(onlineFans());
    await userEvent.click(await popup().findByRole("button", { name: "Open chat with Fixture Fan One" }));
    await vi.waitFor(() => expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan ${FANS[0].id}`));
    expect(onlineListReads()).toHaveLength(1);
  });

  it("the Online fans panel spins while the relay says pending and reads again at its retry time; no Fan online says so; a failed read says the status is unavailable; refresh reads again", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    let answer: "pending" | "none" | "fail" = "pending";
    routeRelay(ONLINE_LIST, () => answer === "pending" ? { ids: [], pending: true, retry_after_s: 1 }
      : answer === "none" ? { ids: [], fans: [], capped: false, age_s: 0 }
      : Promise.reject(new Error("HTTP 502")));
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toHaveLength(3));

    await userEvent.click(onlineFans());
    expect(await popup().findByRole("status", { name: "Loading online fans" })).toBeInTheDocument();
    answer = "none";
    expect(await popup().findByText("No fans online now", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(onlineListReads()).toHaveLength(2);

    answer = "fail";
    await userEvent.click(popup().getByRole("button", { name: "Refresh online fans" }));
    expect(await popup().findByText("Online status unavailable")).toBeInTheDocument();
    expect(onlineListReads()).toHaveLength(3);
  });

  it("the Online fans panel shows a kept list at once with its age, a + count while partial, and a spinner; the full list swaps in at the retry", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    let full = false;
    routeRelay(ONLINE_LIST, () => full
      ? { ids: [FANS[0], FANS[2]].map((f) => String(f.id)), fans: [FANS[0], FANS[2]].map(onlineFan), capped: false, age_s: 0 }
      : { ids: [String(FANS[0].id)], fans: [onlineFan(FANS[0])], capped: false, partial: true,
          stale: true, refreshing: true, age_s: 900, retry_after_s: 1 });
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toHaveLength(3));

    await userEvent.click(onlineFans());
    expect(await popup().findByRole("button", { name: /^Fixture Fan One/ })).toBeInTheDocument();
    expect(popup().getByText("updated 15 min ago")).toBeInTheDocument();
    expect(popup().getByTitle("Offline")).toBeInTheDocument();
    expect(popup().getByText("1+")).toBeInTheDocument();
    expect(popup().getByRole("status", { name: "Refreshing" })).toBeInTheDocument();
    expect(popup().queryByRole("status", { name: "Loading online fans" })).toBeNull();
    full = true;
    expect(await popup().findByRole("button", { name: /^Fixture Fan Three/ }, { timeout: 3000 })).toBeInTheDocument();
    expect(popup().getByText("2")).toBeInTheDocument();
    expect(popup().getByText("updated just now")).toBeInTheDocument();
    await vi.waitFor(() => expect(popup().queryByRole("status", { name: "Refreshing" })).toBeNull());
    expect(onlineListReads()).toHaveLength(2);
  });

  it("shows online status unavailable when one Creator fails and the other is empty", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    routeRelay(ONLINE_LIST, (_path, ctx) => ctx?.accountId === ACCOUNT_ID
      ? Promise.reject(new Error("HTTP 502"))
      : { ids: [], fans: [], age_s: 30 });
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Four"));
    await userEvent.click(onlineFans());
    expect(await popup().findByText("Online status unavailable")).toBeInTheDocument();
    expect(popup().queryByText("No fans online now")).toBeNull();
  });

  it("under All Models the Online fans panel reads each Creator with rows loaded once, names each Fan's Creator, and offers no \"Message all online fans\"", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    serveOnline({ [ACCOUNT_ID]: [FANS[0]], [OTHER_ACCOUNT_ID]: [FAN_FOUR] });
    renderPage("/messages-pro");
    expect(await screen.findByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Four"));

    await userEvent.click(onlineFans());
    expect(await popup().findByRole("button", { name: /^Fixture Fan One\s*Test Creator/ })).toBeInTheDocument();
    expect(await popup().findByRole("button", { name: /^Fixture Fan Four\s*Other Creator/ })).toBeInTheDocument();
    expect(popup().queryByRole("button", { name: "Message all online fans" })).toBeNull();
    expect(onlineListReads().map(([, c]) => c?.accountId).sort()).toEqual([ACCOUNT_ID, OTHER_ACCOUNT_ID]);
  });


  const NOTIF_COUNT = "/api/of/v2/users/notifications/count";
  const countReads = () => relayGet.mock.calls.filter(([path]) => path.includes(NOTIF_COUNT));
  const countReadsFor = (accountId: string) => countReads().filter(([, ctx]) => ctx?.accountId === accountId);
  const notifications = () => screen.getByRole("button", { name: /^Notifications\b/ });
  const serveCounts = (all: Record<string, number>) =>
    routeRelay(NOTIF_COUNT, (_path, ctx) => ({ all: all[ctx?.accountId ?? ""] ?? 0, subscribed: 1, purchases: 0, tip: 0 }));
  const NOTIF_READ = "/api/of/v2/users/notifications/read";
  const answerMarkRead = (all: number) => {
    relayPost.mockImplementation((path: string) => Promise.resolve(path.startsWith(NOTIF_READ) ? { counters: { all } } : {}));
    onTestFinished(() => { relayPost.mockReset(); relayPost.mockImplementation(() => Promise.resolve({})); });
  };
  const markReads = () => relayPost.mock.calls.filter(([path]) => String(path).startsWith(NOTIF_READ));

  it("\"Notifications\" sits beside Online Fans, and its badge shows `all` from the count route for the scoped Creator, following a scope change; Creator tabs read and show no notification count", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    serveCounts({ [ACCOUNT_ID]: 7, [OTHER_ACCOUNT_ID]: 120 });
    renderPage("/messages-pro");

    await vi.waitFor(() => expect(notifications()).toHaveAccessibleName("Notifications 7"));
    expectDomOrder([onlineFans(), notifications(), screen.getByRole("group", { name: "Inbox, settings and sort" })]);
    expect(countReadsFor(ACCOUNT_ID)).toHaveLength(1);
    expect(countReadsFor(OTHER_ACCOUNT_ID)).toHaveLength(0);
    expect(within(screen.getByRole("tablist", { name: "Creator tabs" })).queryByText("notifications")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Scope to Other Creator" }));
    await vi.waitFor(() => expect(notifications()).toHaveAccessibleName("Notifications 120"));
    expect(countReadsFor(OTHER_ACCOUNT_ID)).toHaveLength(1);
  });

  it("\"Notifications\" hides its badge at zero and on a failed read; under All Models nothing reads a count", async () => {
    let reply: () => unknown = () => ({ all: 0, subscribed: 0, purchases: 0, tip: 0 });
    routeRelay(NOTIF_COUNT, () => reply());
    answerMarkRead(0);
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const zero = renderPage("/messages-pro");
    await vi.waitFor(() => expect(countReadsFor(ACCOUNT_ID)).toHaveLength(1));
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan One"));
    expect(notifications()).toHaveAccessibleName("Notifications");
    zero.unmount();

    relayGet.mockClear();
    reply = () => ({ all: 4, subscribed: 4, purchases: 0, tip: 0 });
    const failed = renderPage("/messages-pro");
    await vi.waitFor(() => expect(notifications()).toHaveAccessibleName("Notifications 4"));
    reply = () => Promise.reject(new Error("HTTP 502"));
    await userEvent.click(notifications());
    await userEvent.keyboard("{Escape}");
    await vi.waitFor(() => expect(countReadsFor(ACCOUNT_ID)).toHaveLength(2));
    await vi.waitFor(() => expect(notifications()).toHaveAccessibleName("Notifications"));
    failed.unmount();

    relayGet.mockClear();
    reply = () => ({ all: 7, subscribed: 7, purchases: 0, tip: 0 });
    window.localStorage.setItem("chatterly:scope", "all");
    renderPage("/messages-pro");
    expect(await screen.findByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Four"));
    expect(countReads()).toHaveLength(0);
    expect(notifications()).toHaveAccessibleName("Notifications");
  });

  it("clicking \"Notifications\" opens the bell's panel and filters for the scoped Creator; the shown tab is read on open, an emptied tab sends nothing; closing it reads the count again", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    serveCounts({ [ACCOUNT_ID]: 3 });
    answerMarkRead(0);
    routeRelay("/api/of/v2/users/notifications?", (_path, ctx) => ctx?.accountId === ACCOUNT_ID
      ? [{ id: 900000001, type: "subscribed", text: "subscribed to your profile", createdAt: ago(3), user: fanUser(FANS[1]) }]
      : []);
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(notifications()).toHaveAccessibleName("Notifications 3"));
    expect(screen.queryByText("subscribed to your profile")).toBeNull();

    await userEvent.click(notifications());
    expect(await screen.findByText("subscribed to your profile")).toBeInTheDocument();
    await vi.waitFor(() => expect(markReads().map(([path, , ctx]) => [path, ctx?.accountId]))
      .toEqual([[`${NOTIF_READ}?type=subscribed`, ACCOUNT_ID]]));
    await vi.waitFor(() => expect(notifications()).toHaveAccessibleName("Notifications"));
    const panel = within(screen.getByRole("dialog", { name: "Notifications" }));
    for (const name of ["Subscriptions", "Tips", "Purchases", "OnlyFans"]) {
      expect(panel.getByRole("button", { name: new RegExp(`^${name}`) })).toBeInTheDocument();
    }
    expect(panel.queryByRole("button", { name: "Comments" })).toBeNull();
    expect(panel.getByRole("button", { name: "Notification settings" })).toBeInTheDocument();
    const listReads = relayGet.mock.calls.filter(([path]) => path.includes("/api/of/v2/users/notifications?"));
    expect(listReads.map(([, ctx]) => ctx?.accountId)).toEqual([ACCOUNT_ID]);

    await userEvent.click(panel.getByRole("button", { name: /^OnlyFans/ }));
    const onlyFansList = () => relayGet.mock.calls.findIndex(([path, ctx]) =>
      path.includes("/api/of/v2/users/notifications?") && !path.includes("type=") && ctx?.accountId === ACCOUNT_ID);
    await vi.waitFor(() => expect(onlyFansList()).toBeGreaterThanOrEqual(0));
    await act(async () => { await relayGet.mock.results[onlyFansList()].value; });
    expect(await screen.findByText("subscribed to your profile")).toBeInTheDocument();
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(markReads()).toHaveLength(1);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByText("subscribed to your profile")).toBeNull();
    await vi.waitFor(() => expect(countReadsFor(ACCOUNT_ID)).toHaveLength(2));
  });


  const railSwitch = () => screen.getByRole("switch", { name: "Box notifications" });
  const railShown = () => screen.queryByRole("button", { name: /Buys & tips/ }) !== null;
  const storedSurfaces = () => JSON.parse(window.localStorage.getItem(RAIL_SETTINGS_KEY) ?? "null")?.surfaces;
  const renderWithRail = () => {
    nav.pathname = "/messages-pro";
    return renderWithProviders(<>{pageTree("/messages-pro")}<MoneyRail /></>);
  };

  it("a \"BoxNotif\" (Buys & tips) switch sits in the one-row Window header after SFW, then PopNotif at the far right, on with the rail shown; off hides the rail on this page, on brings it back, and Notifications still opens its panel", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderWithRail();
    await vi.waitFor(() => expect(railSwitch()).toBeEnabled());

    const header = within(screen.getByRole("region", { name: "Window header" }));
    expect(header.getByRole("switch", { name: "Box notifications" })).toHaveTextContent("Box");
    const switches = header.getAllByRole("switch");
    expect(switches.slice(-3)).toEqual([header.getByRole("switch", { name: "SFW" }), railSwitch(),
      header.getByRole("switch", { name: "Pop notifications" })]);
    expect(within(screen.getByRole("group", { name: "Fan List header" })).queryByRole("switch")).toBeNull();
    expect(railSwitch()).toHaveAttribute("aria-checked", "true");
    expect(tooltipOf(railSwitch())).toBe("BoxNotif on: Buys & tips notifications panel shown, click to hide it on this page");
    await vi.waitFor(() => expect(railShown()).toBe(true));

    await userEvent.click(railSwitch());
    expect(railSwitch()).toHaveAttribute("aria-checked", "false");
    expect(tooltipOf(railSwitch())).toBe("BoxNotif off: Buys & tips notifications panel hidden, click to show it on this page");
    await vi.waitFor(() => expect(railShown()).toBe(false));
    expect(storedSurfaces()).toEqual(["group"]);

    await userEvent.click(notifications());
    await vi.waitFor(() => expect(screen.getByRole("button", { name: "Notification settings" })).toBeInTheDocument());

    await userEvent.click(railSwitch());
    expect(railSwitch()).toHaveAttribute("aria-checked", "true");
    await vi.waitFor(() => expect(railShown()).toBe(true));
    expect(storedSurfaces()).toEqual(["inbox", "group"]);
  });

  it("the Buys & tips choice survives a reload, and follows the rail's settings written elsewhere", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const first = renderWithRail();
    await vi.waitFor(() => expect(railSwitch()).toBeEnabled());
    await userEvent.click(railSwitch());
    expect(railSwitch()).toHaveAttribute("aria-checked", "false");
    first.unmount();

    renderWithRail();
    await vi.waitFor(() => expect(railSwitch()).toBeEnabled());
    expect(railSwitch()).toHaveAttribute("aria-checked", "false");
    expect(railShown()).toBe(false);

    window.localStorage.setItem(RAIL_SETTINGS_KEY, JSON.stringify({ ...JSON.parse(window.localStorage.getItem(RAIL_SETTINGS_KEY)!), surfaces: null }));
    act(() => { window.dispatchEvent(new StorageEvent("storage", { key: RAIL_SETTINGS_KEY })); });
    expect(railSwitch()).toHaveAttribute("aria-checked", "true");
    await vi.waitFor(() => expect(railShown()).toBe(true));
  });

  it("at phone width there is no Notif switch: Messages Pro draws the rail from lg up only, so the switch did nothing there; a rail hidden here still comes back from Notifications", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    window.localStorage.setItem(RAIL_SETTINGS_KEY, JSON.stringify({ smallRows: 1, bigRows: 6, accounts: null, surfaces: ["popup", "group"] }));
    stubViewport(390);
    renderWithRail();
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Box notifications" })).toBeNull();
    expect(railShown()).toBe(false);

    await userEvent.click(notifications());
    await userEvent.click(await screen.findByRole("button", { name: /rail is hidden here/ }));
    expect(storedSurfaces()).toEqual(["inbox", "popup", "group"]);
    expect(railShown()).toBe(false);

    cleanup();
    stubViewport(1280);
    renderWithRail();
    await vi.waitFor(() => expect(railShown()).toBe(true));
    expect(screen.getByRole("button", { name: /Buys & tips/ }).closest(".fixed")).toHaveClass("hidden", "lg:flex");
  });


  const FAN_TABS_KEY = "chatterly:fan-tabs:v1:300000001";
  const serveNotificationAboutFanTwo = () => routeRelay("/api/of/v2/users/notifications?", (_path, ctx) =>
    ctx?.accountId === ACCOUNT_ID
      ? [{ id: 900000002, type: "tip", text: "sent you a tip", createdAt: ago(2), user: fanUser(FANS[1]) }]
      : []);
  const notificationRow = () => screen.findByRole("button", { name: "Open chat with Fixture Fan Two" });

  it("a notification row about a Fan opens that Fan in a Fan tab in this window, and opening it again reuses the tab", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    serveNotificationAboutFanTwo();
    const windowOpen = vi.fn();
    vi.stubGlobal("open", windowOpen);
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Two"));
    expect(fanTabNames()).toEqual([]);

    await userEvent.click(notifications());
    await userEvent.click(await notificationRow());
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
    expect(fanTabsStrip().getByRole("tab", { name: "Fixture Fan Two" })).toHaveAttribute("aria-selected", "true");
    expect(windowOpen).not.toHaveBeenCalled();
    expect(screen.queryByText("Fan tab limit reached (100)")).toBeNull();

    await userEvent.click(row(FANS[0]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);
    await userEvent.click(notifications());
    await userEvent.click(await notificationRow());
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
    expect(JSON.parse(window.localStorage.getItem(FAN_TABS_KEY)!)).toEqual([
      { accountId: ACCOUNT_ID, fanId: "200000002", name: "Fixture Fan Two" },
    ]);
  });

  it("a notification's link (?fanTab) opening the window adds the Fan's tab once and drops the parameter; a plain Deep link adds none", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const first = renderPage(`/messages-pro/${ACCOUNT_ID}/200000002?fanTab=Fixture+Fan+Two`);
    await vi.waitFor(() => expect(fanTabNames()).toEqual(["Fixture Fan Two"]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    expect(fanTabsStrip().getByRole("tab", { name: "Fixture Fan Two" })).toHaveAttribute("aria-selected", "true");
    expect(window.location.search).toBe("");
    expect(JSON.parse(window.localStorage.getItem(FAN_TABS_KEY)!)).toEqual([
      { accountId: ACCOUNT_ID, fanId: "200000002", name: "Fixture Fan Two" },
    ]);
    first.unmount();

    renderPage(`/messages-pro/${ACCOUNT_ID}/200000001`);
    await vi.waitFor(() => expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`));
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
  });

  it("a notification clicked in this window (a toast) adds the Fan's tab in place, with no new window", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const windowOpen = vi.fn();
    vi.stubGlobal("open", windowOpen);
    const { queryClient } = renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Two"));
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");

    act(() => openNotification(`/messages-pro/${ACCOUNT_ID}/200000002?fanTab=Fixture+Fan+Two`));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
    expect(windowOpen).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe("/messages-pro");
    expect(invalidate).not.toHaveBeenCalledWith({ queryKey: ["messages", ACCOUNT_ID, 200000002] });

    act(() => openNotification(`/messages-pro/${ACCOUNT_ID}/200000002?refresh=media&fanTab=Fixture+Fan+Two`));
    expect(fanTabNames()).toEqual(["Fixture Fan Two"]);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["messages", ACCOUNT_ID, 200000002] });
    expect(windowOpen).not.toHaveBeenCalled();
  });

  it("a press undone after a notification opened another Fan leaves the notification's Thread", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Three"));
    fireEvent.pointerDown(row(FANS[2]), { pointerType: "mouse", button: 0 });
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000003`);
    act(() => openNotification(`/messages-pro/${ACCOUNT_ID}/200000002?fanTab=Fixture+Fan+Two`));
    fireEvent.pointerCancel(window, { pointerType: "mouse" });
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
  });

  it("a press undone on a Deep link puts back its Fan and its msg anchor", async () => {
    renderPage(`/messages-pro/${ACCOUNT_ID}/200000001?msg=555`);
    await vi.waitFor(() => expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`));
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Three"));
    fireEvent.pointerDown(row(FANS[2]), { pointerType: "mouse", button: 0 });
    expect(new URL(window.location.href).searchParams.get("msg")).toBeNull();
    fireEvent.pointerUp(document.body, { pointerType: "mouse", button: 0 });
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);
    expect(new URL(window.location.href).searchParams.get("msg")).toBe("555");
  });

  it("at 100 Fan tabs a notification row still opens the Fan's Thread, adds no tab, and the panel says \"Fan tab limit reached (100)\"", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const seed = JSON.stringify(Array.from({ length: 100 }, (_, i) =>
      ({ accountId: ACCOUNT_ID, fanId: String(700000000 + i), name: `Fixture Seeded Fan ${i}` })));
    window.localStorage.setItem(FAN_TABS_KEY, seed);
    serveNotificationAboutFanTwo();
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Two"));
    expect(fanTabNames()).toHaveLength(100);

    await userEvent.click(notifications());
    const notificationButton = await notificationRow();
    await userEvent.click(notificationButton);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    const listRow = rowsOf(FANS[1]).filter((el) => el !== notificationButton);
    expect(listRow).toHaveLength(1);
    expect(listRow[0]).toHaveAttribute("aria-current", "true");
    expect(fanTabNames()).toHaveLength(100);
    expect(fanTabNames()).not.toContain("Fixture Fan Two");
    expect(window.localStorage.getItem(FAN_TABS_KEY)).toBe(seed);
    const notice = screen.getByText("Fan tab limit reached (100)");
    expect(notice).toHaveAttribute("role", "status");
    expect(notice.parentElement).toContainElement(screen.getByText("sent you a tip"));
  });

  it("at 100 Fan tabs a toast or another window's notification still opens the Thread, adds no tab, and says \"Fan tab limit reached (100)\"", async () => {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    const seed = JSON.stringify(Array.from({ length: 100 }, (_, i) =>
      ({ accountId: ACCOUNT_ID, fanId: String(700000000 + i), name: `Fixture Seeded Fan ${i}` })));
    window.localStorage.setItem(FAN_TABS_KEY, seed);
    const first = renderPage(`/messages-pro/${ACCOUNT_ID}/200000001?fanTab=Fixture+Fan+One`);
    expect(await screen.findByText("Fan tab limit reached (100)")).toHaveAttribute("role", "status");
    expect(window.localStorage.getItem(FAN_TABS_KEY)).toBe(seed);
    first.unmount();

    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Two"));
    expect(screen.queryByText("Fan tab limit reached (100)")).toBeNull();
    act(() => openNotification(`/messages-pro/${ACCOUNT_ID}/200000002?fanTab=Fixture+Fan+Two`));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000002`);
    expect(fanTabNames()).not.toContain("Fixture Fan Two");
    expect(window.localStorage.getItem(FAN_TABS_KEY)).toBe(seed);
    expect(screen.getByText("Fan tab limit reached (100)")).toHaveAttribute("role", "status");
  });


  const serveMessageFromFanFour = () => routeRelay("/api/of/v2/users/notifications?", (_path, ctx) =>
    ctx?.accountId === OTHER_ACCOUNT_ID
      ? [{ id: 900000003, type: "message", text: "sent you a message", createdAt: ago(1), user: fanUser(FAN_FOUR) }]
      : []);
  const THREAD_OF_FAN_FOUR = `/api/of/v2/chats/${FAN_FOUR.id}/messages`;
  async function openReply() {
    onTestFinished(() => { relayPost.mockReset(); });
    window.localStorage.setItem("chatterly:scope", "all");
    window.localStorage.setItem("chatterly:notif-filter-pro:v1", "all");
    serveMessageFromFanFour();
    const { queryClient } = renderPage("/messages-pro");
    queryClient.setQueryDefaults(["messages"], { gcTime: Infinity });
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Four"));
    await userEvent.click(notifications());
    await screen.findByText("sent you a message");
    expect(threadReads()).toEqual([]);
    await userEvent.click(replyField());
    expect(threadReads()).toEqual([]);
    const fanFourMessages = () =>
      queryClient.getQueryData<OFMessage[]>(["messages", OTHER_ACCOUNT_ID, FAN_FOUR.id]) ?? [];
    return { field: replyField, fanFourMessages };
  }
  const threadReads = () => relayGet.mock.calls.filter(([path]) => path.startsWith(`${THREAD_OF_FAN_FOUR}?`))
    .map(([, ctx]) => ctx?.accountId);
  const replyField = () => screen.getByRole("textbox", { name: "Reply to Fixture Fan Four" });
  it("a message notification's Reply posts the text to the Fan's chat messages route as the notification's Creator, then clears and reads \"Sent\"", async () => {
    const { field } = await openReply();
    relayPost.mockImplementation((path: string) => Promise.resolve(path === THREAD_OF_FAN_FOUR
      ? { id: 810000001, text: "Fixture quick reply", fromUser: { id: 100000002 }, createdAt: ago(0) }
      : {}));

    await userEvent.type(field(), "Fixture quick reply");
    await vi.waitFor(() => expect(threadReads()).toEqual([OTHER_ACCOUNT_ID]));
    await userEvent.click(screen.getByRole("button", { name: "Send reply to Fixture Fan Four" }));

    await vi.waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));
    expect(field()).toHaveValue("");
    const sends = relayPost.mock.calls.filter(([path]) => path === THREAD_OF_FAN_FOUR);
    expect(sends).toHaveLength(1);
    expect(sends[0]).toEqual([
      THREAD_OF_FAN_FOUR,
      { text: "Fixture quick reply", locked_text: false, price: 0, media_files: [] },
      { accountId: OTHER_ACCOUNT_ID, employeeId: 300000001, opId: expect.any(String), up: [expect.any(String)] },
    ]);
    expect(threadText()).toBeNull();
    expect(fanTabNames()).toEqual([]);
  });

  it("a rejected Reply keeps the text and shows the error, with no \"Sent\", and leaves its failed bubble in the Fan's messages", async () => {
    const { field, fanFourMessages } = await openReply();
    relayPost.mockImplementation((path: string) => path === THREAD_OF_FAN_FOUR
      ? Promise.reject(new RelayError(400, { detail: { message: "Fixture relay refused the send" } }))
      : Promise.resolve({}));

    await userEvent.type(field(), "Fixture quick reply");
    await userEvent.click(screen.getByRole("button", { name: "Send reply to Fixture Fan Four" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Fixture relay refused the send");
    expect(field()).toHaveValue("Fixture quick reply");
    expect(screen.queryByText("Sent")).toBeNull();
    expect(relayPost.mock.calls.filter(([path]) => path === THREAD_OF_FAN_FOUR)).toHaveLength(1);
    expect(fanFourMessages().filter((m) => m._failed).map((m) => m.text)).toEqual(["Fixture quick reply"]);
  });

  it("replies from a reopened panel keep each reply in the Fan's messages", async () => {
    const { fanFourMessages } = await openReply();
    let serverId = 810000010;
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(path === THREAD_OF_FAN_FOUR
      ? { id: ++serverId, text: (body as { text: string }).text, fromUser: { id: 100000002 }, createdAt: ago(0) }
      : {}));
    const field = replyField;

    await userEvent.type(field(), "Fixture first reply");
    await userEvent.click(screen.getByRole("button", { name: "Send reply to Fixture Fan Four" }));
    await vi.waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));
    await userEvent.click(notifications());
    await userEvent.click(notifications());
    await screen.findByText("sent you a message");
    await userEvent.type(field(), "Fixture second reply");
    await userEvent.click(screen.getByRole("button", { name: "Send reply to Fixture Fan Four" }));
    await vi.waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Sent"));

    expect(fanFourMessages().map((m) => [m.id, m.text])).toEqual([
      [810000011, "Fixture first reply"],
      [810000012, "Fixture second reply"],
    ]);
  });


  const storedTab = (f: (typeof FANS)[number]) => ({ accountId: ACCOUNT_ID, fanId: String(f.id), name: f.name });
  const otherWindowWritesFanTabs = (tabs: ReturnType<typeof storedTab>[]) =>
    act(() => {
      window.localStorage.setItem(FAN_TABS_KEY, JSON.stringify(tabs));
      window.dispatchEvent(new StorageEvent("storage", { key: FAN_TABS_KEY, newValue: JSON.stringify(tabs) }));
    });

  async function openFanOneWithTabs(width: number, fans = FANS) {
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    window.localStorage.setItem(FAN_TABS_KEY, JSON.stringify(fans.map(storedTab)));
    stubViewport(width);
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(rowsOf(FANS[0])).toHaveLength(1));
    await userEvent.click(row(FANS[0]));
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000001`);
  }

  it("at phone width, another window closing the open Fan's tab moves the Thread to the last remaining tab; closing an inactive one changes nothing", async () => {
    await openFanOneWithTabs(390);
    expect(screen.queryByRole("region", { name: "Fan tabs" })).toBeNull();

    await otherWindowWritesFanTabs([storedTab(FANS[1]), storedTab(FANS[2])]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000003`);

    await otherWindowWritesFanTabs([storedTab(FANS[2])]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000003`);
  });

  it("at phone width, another window closing the last Fan tab clears the Thread to \"Select any conversation to start\"", async () => {
    await openFanOneWithTabs(390, [FANS[0]]);

    await otherWindowWritesFanTabs([]);
    expect(threadText()).toBeNull();
    expect(screen.getByText("Select any conversation to start")).toBeInTheDocument();
  });

  it("at desktop width, another window closing the open Fan's tab moves the Thread and the active tab to the last remaining tab", async () => {
    await openFanOneWithTabs(1440);
    expect(fanTabsStrip().getByRole("tab", { name: "Fixture Fan One" })).toHaveAttribute("aria-selected", "true");

    await otherWindowWritesFanTabs([storedTab(FANS[1]), storedTab(FANS[2])]);
    expect(fanTabNames()).toEqual(["Fixture Fan Two", "Fixture Fan Three"]);
    expect(threadText()).toBe(`Creator ${ACCOUNT_ID}, Fan 200000003`);
    expect(fanTabsStrip().getByRole("tab", { name: "Fixture Fan Three" })).toHaveAttribute("aria-selected", "true");

    await otherWindowWritesFanTabs([]);
    expect(threadText()).toBeNull();
    expect(screen.getByText("Select any conversation to start")).toBeInTheDocument();
  });
});


describe("Messages Pro model groups", () => {
  const GROUP_KEY = modelGroupStorageKey("300000001");
  const saveGroup = (accountIds: string[]) => window.localStorage.setItem(GROUP_KEY, JSON.stringify({
    groups: [{ id: "g1", name: "Night", accountIds }], active: "g1",
  }));
  const stored = () => parseModelGroups(window.localStorage.getItem(GROUP_KEY));
  const header = () => within(screen.getByRole("region", { name: "Window header" }));

  it("the active group names the split button and narrows only the All Models inbox, every Creator tab stays; All Models in the menu lifts it", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([OTHER_ACCOUNT_ID]);
    renderPage("/messages-pro");
    await creatorTab(/^Other Creator/);
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Four"));
    expect(await creatorTab(/^Test Creator/)).toBeInTheDocument();
    expect(rowsOf(FANS[0])).toEqual([]);
    const pick = header().getByRole("button", { name: "Night" });
    expect(pick).toHaveAttribute("aria-pressed", "true");
    expect(pick).toHaveAttribute("title", "Inflowwww extra — All Models\nGroup: Night");
    expect(header().queryByRole("button", { name: "All Models" })).toBeNull();
    expect(screen.getByRole("heading", { level: 2, name: "Night" })).toBeInTheDocument();

    await userEvent.click(header().getByRole("button", { name: "Model groups" }));
    expect(header().getByRole("button", { name: "Model groups" })).toHaveAttribute("aria-expanded", "true");
    const menu = within(screen.getByRole("region", { name: "Model groups" }));
    expect(menu.getByRole("button", { name: /^Night/ })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(menu.getByRole("button", { name: "All Models" }));
    expect(screen.queryByRole("region", { name: "Model groups" })).toBeNull();
    expect(header().getByRole("button", { name: "All Models" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("heading", { level: 2, name: "All Models" })).toBeInTheDocument();
    expect(await creatorTab(/^Test Creator/)).toBeInTheDocument();
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan One"));
    expect(stored()).toEqual({ groups: [{ id: "g1", name: "Night", accountIds: [OTHER_ACCOUNT_ID] }], active: null });
  });

  it("a group with no available members stays selected with an empty inbox and every Creator tab", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup(["100000999"]);
    renderPage("/messages-pro");
    expect(await header().findByRole("button", { name: "Night" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByText("No conversations found")).toBeInTheDocument();
    expect(await creatorTab(/^Test Creator/)).toBeInTheDocument();
    expect(await creatorTab(/^Other Creator/)).toBeInTheDocument();
    expect(listedFans()).toEqual([]);
  });

  async function pickNight() {
    await userEvent.click(header().getByRole("button", { name: "Model groups" }));
    await userEvent.click(within(screen.getByRole("region", { name: "Model groups" })).getByRole("button", { name: /^Night/ }));
  }

  it("drops out-of-group placeholder rows while the narrower inbox is still loading", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    window.localStorage.setItem(GROUP_KEY, JSON.stringify({ ...stored(), active: null }));
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan Four"));
    holdCreatorChats = true;
    await pickNight();
    expect(listedFans()).toContain("Fixture Fan One");
    expect(listedFans()).not.toContain("Fixture Fan Four");
  });

  it("filters another Creator out of the cold inbox seed", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    holdCreatorChats = true;
    routeRelay("/admin/chats/recent?", () => ({
      list: [
        { ...CHATS[0], __accountId: ACCOUNT_ID },
        { ...OTHER_CHATS[1], __accountId: OTHER_ACCOUNT_ID },
      ],
      source: "local-db",
    }));
    renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan One")).toBeInTheDocument();
    expect(rowsOf(FAN_FOUR)).toEqual([]);
  });

  it("paints only the saved group's seed rows before the Creator roster loads", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    routeRelayExact("/admin/accounts", () => new Promise(() => {}));
    routeRelay("/admin/chats/recent?", () => ({
      list: [
        { ...CHATS[0], __accountId: ACCOUNT_ID },
        { ...OTHER_CHATS[1], __accountId: OTHER_ACCOUNT_ID },
      ],
      source: "local-db",
    }));
    renderPage("/messages-pro");
    expect(await screen.findByText("Fixture Fan One")).toBeInTheDocument();
    expect(rowsOf(FAN_FOUR)).toEqual([]);
    expect(header().queryAllByRole("tab")).toEqual([]);
  });

  it("clears the open thread when selecting a group that excludes its Creator", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    window.localStorage.setItem(GROUP_KEY, JSON.stringify({ ...stored(), active: null }));
    renderPage("/messages-pro");
    await userEvent.click(await screen.findByText("Fixture Fan Four"));
    expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000004`);
    await pickNight();
    expect(threadText()).toBeNull();
  });

  it("Split Inbox saves the agency default for every Creator while a group is active", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    routeRelay("/admin/split-inbox?", () => ({ config: { group_count: 1, assignments: {} } }));
    const patch = vi.mocked(relay.patch).mockResolvedValueOnce({});
    patch.mockClear();
    renderPage("/messages-pro");
    await userEvent.click(await screen.findByRole("button", { name: "All inboxes" }));
    await userEvent.click(screen.getByRole("button", { name: "Split Inbox settings" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Split Inbox settings" }));
    await userEvent.selectOptions(await dialog.findByRole("combobox", { name: "Choose the number of groups" }), "2");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(patch).toHaveBeenCalledWith("/admin/split-inbox", {
      account_ids: [ACCOUNT_ID, OTHER_ACCOUNT_ID], group_count: 2, as_default: true,
    });
  });

  it("?account outside the group reopens the Creator and preserves the saved group", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    window.localStorage.setItem("chatterly:creator-tabs:v1:300000001", JSON.stringify({ order: [], closed: [OTHER_ACCOUNT_ID] }));
    saveGroup([ACCOUNT_ID]);
    renderPage(`/messages-pro?account=${OTHER_ACCOUNT_ID}`);
    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "true");
    expect(header().getByRole("button", { name: "Night" })).toHaveAttribute("aria-pressed", "false");
    expect(stored().active).toBe("g1");
  });

  it("?account opens a Cell-pending Creator and returning to All Models restores the saved group", async () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.append(meta);
    resetCellFlagForTests();
    onTestFinished(() => {
      meta.remove();
      resetCellFlagForTests();
      forgetCellMap();
    });
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    routeRelayExact("/auth/cells", () => ({
      actor: "user:owner", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
      accounts: [
        { account_id: ACCOUNT_ID, platform: "onlyfans", cell: "s02" },
        { account_id: OTHER_ACCOUNT_ID, platform: "onlyfans", cell: "s03" },
      ],
    }));
    routeRelayExact("/admin/accounts", (_path, ctx) => ctx?.cellId === "s03"
      ? Promise.reject(new RelayError(502, null, "HTTP 502"))
      : { accounts: [ACCOUNTS[0]], active_account_id: ACCOUNT_ID });
    renderPage(`/messages-pro?account=${OTHER_ACCOUNT_ID}`);
    expect(await creatorTab(new RegExp(`^${OTHER_ACCOUNT_ID}`))).toHaveAttribute("aria-selected", "true");
    expect(stored().active).toBe("g1");
    await userEvent.click(header().getByRole("button", { name: "Night" }));
    expect(header().getByRole("button", { name: "Night" })).toHaveAttribute("aria-pressed", "true");
  });

  it("a notification for a Creator outside the group opens that Creator's tab; All Models then shows the group again", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    vi.stubGlobal("open", vi.fn());
    saveGroup([ACCOUNT_ID]);
    renderPage("/messages-pro");
    await vi.waitFor(() => expect(listedFans()).toContain("Fixture Fan One"));
    act(() => openNotification(`/messages-pro/${OTHER_ACCOUNT_ID}/200000004?fanTab=Fixture+Fan+Four`));
    await vi.waitFor(() => expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000004`));
    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "true");
    await userEvent.click(header().getByRole("button", { name: "Night" }));
    expect(header().getByRole("button", { name: "Night" })).toHaveAttribute("aria-pressed", "true");
    await vi.waitFor(() => expect(listedFans()).not.toContain("Fixture Fan Four"));
    expect(await creatorTab(/^Other Creator/)).toBeInTheDocument();
  });

  it("New group saves the name and the ticked Creators, and picks the group", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    renderPage("/messages-pro");
    await creatorTab(/^Other Creator/);
    await userEvent.click(header().getByRole("button", { name: "Model groups" }));
    await userEvent.click(screen.getByRole("button", { name: "New group…" }));
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: "Group name" }), "Day");
    expect(save).toBeDisabled();
    await userEvent.click(within(screen.getByRole("group", { name: "Creators in this group" })).getByRole("checkbox", { name: "Test Creator" }));
    await userEvent.click(save);

    const { groups, active } = stored();
    expect(groups).toEqual([{ id: expect.any(String), name: "Day", accountIds: [ACCOUNT_ID] }]);
    expect(active).toBe(groups[0].id);
    expect(header().getByRole("button", { name: "Day" })).toHaveAttribute("aria-pressed", "true");
    await vi.waitFor(() => expect(listedFans()).not.toContain("Fixture Fan Four"));
    expect(await creatorTab(/^Other Creator/)).toBeInTheDocument();
  });

  it("Escape discards the group draft and returns focus to the caret", async () => {
    renderPage("/messages-pro");
    await creatorTab(/^Other Creator/);
    const caret = header().getByRole("button", { name: "Model groups" });
    await userEvent.click(caret);
    await userEvent.click(screen.getByRole("button", { name: "New group…" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Group name" }), "Draft");
    await userEvent.keyboard("{Escape}");
    expect(caret).toHaveFocus();
    expect(caret).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(caret);
    expect(screen.queryByRole("textbox", { name: "Group name" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "New group…" }));
    expect(screen.getByRole("textbox", { name: "Group name" })).toHaveValue("");
  });

  it("windows share the group pick; a scoped window keeps its Creator and pings, the group gates the rest", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    saveGroup([ACCOUNT_ID]);
    function WindowProbe() {
      const { scope, setScope } = useScope();
      const modelGroups = useModelGroups();
      const { allows } = useInboxNotificationPick();
      return (
        <>
          <button onClick={() => setScope({ kind: "model", accountId: OTHER_ACCOUNT_ID }, { persist: false })}>
            Scope to Other Creator
          </button>
          <output aria-label="Active group">{modelGroups?.active?.name ?? "All Models"}</output>
          <output aria-label="Scope">{scope.kind === "model" ? scope.accountId : "all"}</output>
          <output aria-label="Other Creator ping">{String(allows(OTHER_ACCOUNT_ID, FAN_FOUR.id))}</output>
          <output aria-label="Outside Creator ping">{String(allows("300000099", null))}</output>
        </>
      );
    }
    const renderWindow = () => within(renderWithProviders(
      <ScopeProvider><ModelGroupProvider><WindowProbe /></ModelGroupProvider></ScopeProvider>,
    ).container);
    const allWindow = renderWindow();
    const scopedWindow = renderWindow();
    await userEvent.click(scopedWindow.getByRole("button", { name: "Scope to Other Creator" }));
    expect(allWindow.getByLabelText("Active group")).toHaveTextContent("Night");
    expect(scopedWindow.getByLabelText("Active group")).toHaveTextContent("Night");
    expect(scopedWindow.getByLabelText("Other Creator ping")).toHaveTextContent("true");
    expect(scopedWindow.getByLabelText("Outside Creator ping")).toHaveTextContent("false");
    expect(stored().active).toBe("g1");

    await act(async () => {
      const next = JSON.stringify({ groups: [{ id: "g2", name: "Day", accountIds: [ACCOUNT_ID] }], active: "g2" });
      window.localStorage.setItem(GROUP_KEY, next);
      window.dispatchEvent(new StorageEvent("storage", { key: GROUP_KEY, newValue: next }));
    });
    expect(allWindow.getByLabelText("Active group")).toHaveTextContent("Day");
    expect(scopedWindow.getByLabelText("Active group")).toHaveTextContent("Day");
    expect(scopedWindow.getByLabelText("Scope")).toHaveTextContent(OTHER_ACCOUNT_ID);
    expect(scopedWindow.getByLabelText("Other Creator ping")).toHaveTextContent("true");
    expect(stored().active).toBe("g2");
  });

  it("Select all ticks every listed Creator and Deselect all clears them, Save following", async () => {
    window.localStorage.setItem("chatterly:scope", "all");
    renderPage("/messages-pro");
    await creatorTab(/^Other Creator/);
    await userEvent.click(header().getByRole("button", { name: "Model groups" }));
    await userEvent.click(screen.getByRole("button", { name: "New group…" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Group name" }), "Everyone");
    const boxes = () => within(screen.getByRole("group", { name: "Creators in this group" })).getAllByRole("checkbox");
    const save = screen.getByRole("button", { name: "Save" });

    await userEvent.click(screen.getByRole("button", { name: "Select all" }));
    expect(boxes().map((b) => (b as HTMLInputElement).checked)).toEqual([true, true]);
    expect(save).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Deselect all" }));
    expect(boxes().map((b) => (b as HTMLInputElement).checked)).toEqual([false, false]);
    expect(save).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Select all" }));
    await userEvent.click(save);
    expect([...stored().groups[0].accountIds].sort()).toEqual([ACCOUNT_ID, OTHER_ACCOUNT_ID]);
  });

  it("a Deep link to a Creator outside the group clears the group and keeps the Creator's scope", async () => {
    saveGroup([ACCOUNT_ID]);
    renderPage(`/messages-pro/${OTHER_ACCOUNT_ID}/200000004`);
    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "true");
    expect(stored().active).toBe("g1");
    expect(stored().groups).toHaveLength(1);
    expect(threadText()).toBe(`Creator ${OTHER_ACCOUNT_ID}, Fan 200000004`);
    expect(await creatorTab(/^Test Creator/)).toBeInTheDocument();
    expect(await creatorTab(/^Other Creator/)).toHaveAttribute("aria-selected", "true");
  });

  it("a Creator inside the group keeps the group", async () => {
    saveGroup([ACCOUNT_ID]);
    renderPage(`/messages-pro/${ACCOUNT_ID}/200000002`);
    expect(await creatorTab(/^Test Creator/)).toBeInTheDocument();
    expect(stored().active).toBe("g1");
    expect(await creatorTab(/^Other Creator/)).toBeInTheDocument();
  });
});

describe("the Messages Pro page through the app shell", () => {
  function renderInShell(url: string) {
    nav.pathname = url.split("?")[0];
    return renderWithProviders(pageTree(url, true));
  }

  for (const url of ["/messages-pro", "/messages-pro?window=1", `/messages-pro/${ACCOUNT_ID}/200000002`]) {
    it(`at desktop ${url} has no Top bar, sidebar or app controls, in the Window header or anywhere`, async () => {
      window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
      renderInShell(url);
      const header = within(await screen.findByRole("region", { name: "Window header" }));
      expect(screen.queryByRole("banner")).toBeNull();
      expect(document.getElementById("app-sidebar")).toBeNull();
      expect(screen.queryByRole("button", { name: "Toggle sidebar" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Account menu" })).toBeNull();
      expect(header.queryByTitle("Your time zone")).toBeNull();
      expect(header.getByRole("switch", { name: "SFW" })).toBeInTheDocument();
    });
  }

  it("below lg the page fills the tab too: no Top bar and no Window header", async () => {
    stubViewport(390);
    window.localStorage.setItem("chatterly:scope", `model:${ACCOUNT_ID}`);
    renderInShell("/messages-pro");
    expect(await screen.findByText("Fixture Fan Three")).toBeInTheDocument();
    expect(screen.queryByRole("banner")).toBeNull();
    expect(screen.queryByRole("region", { name: "Window header" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Toggle sidebar" })).toBeNull();
  });
});
