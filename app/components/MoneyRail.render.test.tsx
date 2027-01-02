import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { focusManager } from "@tanstack/react-query";

const { relayGet, route, accounts } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  route: { pathname: "/messages-pro" },
  accounts: [
    { id: "1001", nickname: "ava" },
    { id: "1002", nickname: "mia" },
  ],
}));

vi.mock("next/navigation", () => ({
  usePathname: () => route.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

vi.mock("@/lib/relay", () => ({
  relay: { get: (...args: unknown[]) => relayGet(...args) },
  RelayError: class RelayError extends Error {
    constructor(public status: number, public body: unknown) { super(`relay ${status}`); }
  },
  proxyImage: () => "",
}));

vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => accounts,
}));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp-1" }));
vi.mock("@/hooks/useDeferredMount", () => ({
  useDeferredMount: () => true,
}));

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import {
  DEFAULT_SETTINGS,
  SETTINGS_KEY,
  writeDock,
  writeSettings,
  type NotificationItem,
  type RailSettings,
} from "@/lib/moneyRailStorage";
import { holdLease } from "@/lib/viewLease";
import { armRead, resetReadGate } from "@/lib/ofReadGate";
import { APP_OPEN_WARM_FALLBACK_MS } from "@/lib/viewLease";
import { SELECTED_SOURCE } from "@/lib/viewLeaseState";
import { RailSwitch } from "./chat/WindowHeader";
import { MoneyRail, MoneyRailRestoreButton } from "./MoneyRail";
import { SURFACE_LABELS } from "./MoneyRailSettings";
import ChatTogglesSection from "./settings/ChatTogglesSection";

const OF_NOTIFICATIONS = "/api/of/v2/users/notifications";
const OF_MONEY = "/api/of/v2/users/notifications/money";
const OF_CHAT_DETAIL = "/api/of/v2/chats/";

const FANOUT = accounts.length * 2;

function callsTo(prefix: string): string[] {
  return relayGet.mock.calls.map((c) => String(c[0])).filter((p) => p.startsWith(prefix));
}

function listReads(aid?: string): string[] {
  return relayGet.mock.calls.flatMap((c) => {
    const [path, ctx] = [String(c[0]), c[1] as { accountId?: string } | undefined];
    if (!path.startsWith(OF_NOTIFICATIONS) || (aid && ctx?.accountId !== aid)) return [];
    const q = new URLSearchParams(path.split("?")[1] ?? "");
    const types = path.startsWith(OF_MONEY) ? (q.get("types") ?? "").split(",") : [q.get("type") ?? ""];
    return types.map((t) => `${ctx?.accountId}:${t}`);
  });
}

function notif(id: number, name: string, amount: string): NotificationItem {
  return {
    id,
    type: "purchase",
    text: `${name} has purchased your message for $${amount}!`,
    createdAt: "2026-08-25T10:00:00.000Z",
    user: { id: 9000 + id, name },
  };
}

const ROWS: Record<string, NotificationItem[]> = {
  "1001:purchases": [notif(1, "Jim", "25.22"), notif(2, "Dana", "144.00"), notif(3, "Joe", "12.00")],
};

function seedRelay(): void {
  relayGet.mockImplementation((path: string, opts?: { accountId?: string }) => {
    if (path.startsWith(OF_MONEY)) {
      const types = (new URLSearchParams(path.split("?")[1] ?? "").get("types") ?? "").split(",");
      return Promise.resolve(Object.fromEntries(types.map((t) => [t, { list: ROWS[`${opts?.accountId}:${t}`] ?? [] }])));
    }
    if (path.startsWith(OF_NOTIFICATIONS)) {
      const type = new URLSearchParams(path.split("?")[1] ?? "").get("type") ?? "";
      return Promise.resolve({ list: ROWS[`${opts?.accountId}:${type}`] ?? [] });
    }
    if (path.startsWith(OF_CHAT_DETAIL)) return Promise.resolve({});
    return Promise.resolve({ by_msg_id: {} });
  });
}

async function flush(): Promise<void> {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

beforeAll(async () => {
  seedRelay();
  writeSettings(DEFAULT_SETTINGS);
  route.pathname = "/messages-pro";
  renderWithProviders(<MoneyRail />);
  await screen.findByTitle("Expand");
  cleanup();
});

let release: () => void = () => {};
beforeEach(() => {
  window.localStorage.clear();
  relayGet.mockReset();
  seedRelay();
  route.pathname = "/messages-pro";
  writeSettings(DEFAULT_SETTINGS);
  resetReadGate();
  release = holdLease("test", accounts.map((a) => a.id));
});

afterEach(() => {
  cleanup();
  release();
});

describe("MoneyRail surface gate", () => {
  it("issues no requests at all on a surface it is not shown on", async () => {
    route.pathname = "/stats";
    const { container } = renderWithProviders(<MoneyRail />);
    await flush();

    expect(relayGet).not.toHaveBeenCalled();
    expect(container).toBeEmptyDOMElement();
  });

  it("stays off and issues no requests in solo-chat pop-out windows by default", async () => {
    route.pathname = "/messages-pro/1001/9001";
    const { container } = renderWithProviders(<MoneyRail />);
    await flush();

    expect(relayGet).not.toHaveBeenCalled();
    expect(container).toBeEmptyDOMElement();
  });

  it("fans out within one turn on a surface it IS shown on", async () => {
    route.pathname = "/messages-pro";
    renderWithProviders(<MoneyRail />);
    await flush();

    expect(listReads()).toHaveLength(FANOUT);
    expect(callsTo(OF_MONEY)).toEqual(accounts.map(() => `${OF_MONEY}?types=purchases%2Ctip&limit=20&offset=0`));
    expect(await screen.findByText("Jim")).toBeInTheDocument();
    await waitFor(() => expect(callsTo(OF_CHAT_DETAIL)).not.toHaveLength(0));
  });

  it("keeps rendering smallRows while COLLAPSED on a visible surface", async () => {
    writeSettings({ ...DEFAULT_SETTINGS, smallRows: 2 });
    route.pathname = "/messages-pro";
    const { container } = renderWithProviders(<MoneyRail />);

    expect(await screen.findByTitle("Expand")).toBeInTheDocument();
    expect(listReads()).toHaveLength(FANOUT);
    const body = await waitFor(() => {
      const el = container.querySelector<HTMLElement>(".overflow-y-auto");
      expect(el).not.toBeNull();
      return el!;
    });
    expect(body.style.maxHeight).toBe("136px");
    expect(screen.getByText("Jim")).toBeInTheDocument();
    expect(screen.getByText("Joe")).toBeInTheDocument();
  });

  it("rides a client-side nav between two visible surfaces, then leaves", async () => {
    route.pathname = "/messages-pro";
    const { rerender, container } = renderWithProviders(<MoneyRail />);
    expect(await screen.findByText("Jim")).toBeInTheDocument();
    const fetched = listReads().length;

    route.pathname = "/group";
    await act(async () => {
      rerender(<MoneyRail />);
    });
    expect(screen.getByText("Jim")).toBeInTheDocument();
    expect(listReads()).toHaveLength(fetched);

    route.pathname = "/stats";
    await act(async () => {
      rerender(<MoneyRail />);
    });
    expect(container).toBeEmptyDOMElement();
  });

  it("mounts and fetches when the surface is ticked on AFTER mount", async () => {
    route.pathname = "/stats";
    renderWithProviders(<MoneyRail />);
    await flush();
    expect(relayGet).not.toHaveBeenCalled();

    await act(async () => {
      writeSettings({ ...DEFAULT_SETTINGS, surfaces: null });
      await new Promise((r) => setTimeout(r, 0));
    });

    await waitFor(() => expect(listReads()).toHaveLength(FANOUT));
    expect(await screen.findByText("Jim")).toBeInTheDocument();
  });
});

describe("MoneyRailRestoreButton", () => {
  const LABEL = /rail is hidden here/i;

  it("offers the way back only where the rail is actually hidden", async () => {
    route.pathname = "/stats";
    const hidden = renderWithProviders(<MoneyRailRestoreButton />);
    expect(await screen.findByText(LABEL)).toBeInTheDocument();
    hidden.unmount();

    route.pathname = "/messages-pro";
    const { container } = renderWithProviders(<MoneyRailRestoreButton />);
    await flush();
    expect(container).toBeEmptyDOMElement();
  });

  it("follows a hide performed in ANOTHER tab", async () => {
    route.pathname = "/messages-pro";
    renderWithProviders(<MoneyRailRestoreButton />);
    await flush();
    expect(screen.queryByText(LABEL)).toBeNull();

    await act(async () => {
      const next: RailSettings = { ...DEFAULT_SETTINGS, surfaces: ["group"] };
      window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
      window.dispatchEvent(new StorageEvent("storage", { key: SETTINGS_KEY }));
    });

    expect(await screen.findByText(LABEL)).toBeInTheDocument();
  });
});

describe("showing the rail on this page", () => {
  it.each([
    ["Settings", <ChatTogglesSection key="s" />, "switch", SURFACE_LABELS.inbox],
    ["the header switch", <RailSwitch key="h" />, "switch", "Box notifications"],
    ["the restore button", <MoneyRailRestoreButton key="r" />, "button", /show it on this page/i],
  ] as const)("%s keeps a pick another window stored whose storage event is still on its way", async (_, ui, role, name) => {
    route.pathname = "/messages-pro";
    writeSettings({ ...DEFAULT_SETTINGS, surfaces: ["group"] });
    renderWithProviders(ui);
    await flush();
    window.localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...DEFAULT_SETTINGS, smallRows: 4, surfaces: ["popup"] }));
    fireEvent.click(screen.getByRole(role, { name }));
    expect(JSON.parse(window.localStorage.getItem(SETTINGS_KEY)!)).toMatchObject({ smallRows: 4, surfaces: ["inbox", "popup"] });
  });

  const pickRows = (name: string, value: string) => () => fireEvent.change(screen.getByRole("combobox", { name }), { target: { value } });
  const tick = (name: string) => () => fireEvent.click(screen.getByRole("checkbox", { name }));
  const other: RailSettings = { smallRows: 4, bigRows: 8, accounts: ["1002", "1003"], surfaces: ["inbox", "popup"] };
  it.each([
    ["small rows", pickRows("Rows when small", "2"), other, { ...other, smallRows: 2 }],
    ["big rows", pickRows("Rows when big", "5"), other, { ...other, bigRows: 5 }],
    ["a surface tick", tick(SURFACE_LABELS.other), other, { ...other, surfaces: ["inbox", "popup", "other"] }],
    ["a model untick", tick("mia"), other, { ...other, accounts: ["1003"] }],
    ["a model untick the other window already did", tick("ava"), other, other],
    ["a model untick that leaves none", tick("mia"), { ...other, accounts: ["1002"] }, { ...other, accounts: null }],
  ] as const)("the panel's %s keeps a pick another window stored whose storage event is still on its way", async (_, change, theirs, want) => {
    renderWithProviders(<MoneyRail />);
    fireEvent.click(await screen.findByTitle("Rail settings"));
    window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(theirs));
    change();
    expect(JSON.parse(window.localStorage.getItem(SETTINGS_KEY)!)).toEqual(want);
  });

  it.each([
    ["the last missing model means all, even with an id no longer on the list", ["1002", "1003"], null],
    ["a model the other window already added is not doubled", ["1001", "1003"], ["1003", "1001"]],
  ] as const)("ticking %s", async (_, theirs, want) => {
    writeSettings({ ...DEFAULT_SETTINGS, accounts: ["1002", "1003"] });
    renderWithProviders(<MoneyRail />);
    fireEvent.click(await screen.findByTitle("Rail settings"));
    window.localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...DEFAULT_SETTINGS, accounts: theirs }));
    tick("ava")();
    expect(JSON.parse(window.localStorage.getItem(SETTINGS_KEY)!).accounts).toEqual(want);
  });
});

describe("MoneyRail OF call budget", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    focusManager.setFocused(undefined);
  });

  async function hideAndReturn(): Promise<void> {
    await act(async () => { focusManager.setFocused(false); });
    await act(async () => { focusManager.setFocused(true); });
    await flush();
  }

  it("a tab return does not refetch OF's lists even once stale", async () => {
    renderWithProviders(<MoneyRail />);
    await flush();
    expect(listReads()).toHaveLength(FANOUT);

    await hideAndReturn();
    expect(listReads()).toHaveLength(FANOUT);

    const later = Date.now() + 5 * 60_000 + 1;
    vi.spyOn(Date, "now").mockReturnValue(later);
    await hideAndReturn();
    expect(listReads()).toHaveLength(FANOUT);
  });

  it("skips GET /chats/{fanId} for payers already cached in ['chats'] with a lastMessage", async () => {
    const client = makeTestQueryClient();
    client.setQueryData(["chats", "all", "1001,1002", null, null, null, 25, "recent", false], {
      pages: [{
        rows: [{
          __accountId: "1001",
          withUser: { id: 9001, name: "Jim" },
          hasUnread: false,
          unreadMessagesCount: 0,
          lastMessage: { id: 55, text: "thanks!", fromUser: { id: 9001 }, createdAt: "2026-08-25T10:01:00.000Z" },
        }],
        hasMore: false,
      }],
      pageParams: [0],
    });
    renderWithProviders(<MoneyRail />, client);
    await waitFor(() => expect(callsTo(OF_CHAT_DETAIL)).toContain("/api/of/v2/chats/9002"));
    expect(callsTo(OF_CHAT_DETAIL)).not.toContain("/api/of/v2/chats/9001");
  });

  it("uses fresher ['chats'] state instead of sticking on disabled stale chat-detail data", async () => {
    relayGet.mockImplementation((path: string, opts?: { accountId?: string }) => {
      if (path.startsWith(OF_MONEY)) {
        const types = (new URLSearchParams(path.split("?")[1] ?? "").get("types") ?? "").split(",");
        return Promise.resolve(Object.fromEntries(types.map((t) => [t, { list: ROWS[`${opts?.accountId}:${t}`] ?? [] }])));
      }
      if (path === "/api/of/v2/chats/9001") {
        return Promise.resolve({
          withUser: { id: 9001, name: "Jim" },
          lastReadMessageId: 40,
          lastMessage: { id: 50, text: "old reply", fromUser: { id: 1001 }, createdAt: "2026-08-25T10:00:00.000Z" },
        });
      }
      if (path.startsWith("/admin/messages/1001/9001/attribution")) {
        return Promise.resolve({ by_msg_id: { "55": { automation_kind: "bump" } } });
      }
      if (path.startsWith(OF_CHAT_DETAIL)) return Promise.resolve({});
      return Promise.resolve({ by_msg_id: {} });
    });

    const client = makeTestQueryClient();
    renderWithProviders(<MoneyRail />, client);
    await waitFor(() => expect(screen.getByTitle("old reply")).toBeInTheDocument());
    expect(screen.getByTitle("Delivered — not opened yet")).toBeInTheDocument();

    act(() => {
      client.setQueryData(["chats", "all", "1001,1002", null, null, null, 25, "recent", false], {
        pages: [{
          rows: [{
            __accountId: "1001",
            withUser: { id: 9001, name: "Jim" },
            hasUnread: false,
            unreadMessagesCount: 0,
            lastReadMessageId: 55,
            lastMessage: { id: 55, text: "fresh bot reply", fromUser: { id: 1001 }, createdAt: "2026-08-25T10:05:00.000Z" },
          }],
          hasMore: false,
        }],
        pageParams: [0],
      });
    });

    await waitFor(() => expect(screen.getByTitle("fresh bot reply")).toBeInTheDocument());
    expect(screen.getByTitle("Seen by the fan")).toBeInTheDocument();
    expect(screen.getByTitle("Only the AI has answered — no human reply yet")).toBeInTheDocument();
    expect(callsTo("/api/of/v2/chats/9001")).toHaveLength(1);
  });
});

describe("MoneyRail lease gate", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    focusManager.setFocused(undefined);
  });

  const listsOf = (aid: string) => listReads(aid);

  it("an unleased Creator reads nothing until its creator_warmed, then once, with no focus re-read", async () => {
    release();
    renderWithProviders(<MoneyRail />);
    await flush();
    expect(listReads()).toHaveLength(0);

    await act(async () => { armRead("1001"); });
    await flush();
    expect(listsOf("1001")).toHaveLength(2);
    expect(listsOf("1002")).toHaveLength(0);

    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 10 * 60_000);
    await act(async () => { focusManager.setFocused(false); });
    await act(async () => { focusManager.setFocused(true); });
    await flush();
    expect(listReads()).toHaveLength(2);
  });

  it("an unleased Creator whose warm never came reads at the fallback deadline after the load", async () => {
    release();
    resetReadGate(Date.now() - APP_OPEN_WARM_FALLBACK_MS);
    renderWithProviders(<MoneyRail />);
    await flush();
    await flush();
    expect(listReads()).toHaveLength(FANOUT);
  });

  it("a lease gain refetches a list older than 30 s, not a fresher one", async () => {
    release();
    armRead("1001");
    armRead("1002");
    renderWithProviders(<MoneyRail />);
    await flush();
    expect(listReads()).toHaveLength(FANOUT);

    const t0 = Date.now();
    const off1 = holdLease("chat", ["1001"]);
    await flush();
    expect(listReads()).toHaveLength(FANOUT);

    vi.spyOn(Date, "now").mockReturnValue(t0 + 31_000);
    const off2 = await act(async () => holdLease("strip", ["1002"]));
    await flush();
    expect(listsOf("1002")).toHaveLength(4);
    expect(listsOf("1001")).toHaveLength(2);
    off1();
    off2();
  });

  it("a selection refetches its stale lists even if already leased", async () => {
    renderWithProviders(<MoneyRail />);
    await flush();
    expect(listReads()).toHaveLength(FANOUT);
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 31_000);
    const off = await act(async () => holdLease(SELECTED_SOURCE, ["1002"]));
    await flush();
    expect(listsOf("1002")).toHaveLength(4);
    expect(listsOf("1001")).toHaveLength(2);
    off();
  });

  it("a Dead-session Creator issues no query, leased or not", async () => {
    const dead = { id: "1003", nickname: "gone", session_dead_at: "2026-11-01T00:00:00Z" };
    (accounts as { id: string; nickname: string }[]).push(dead);
    const off = holdLease("strip", ["1003"]);
    try {
      renderWithProviders(<MoneyRail />);
      await flush();
      expect(listReads()).toHaveLength(FANOUT);
      expect(listsOf("1003")).toHaveLength(0);
    } finally {
      off();
      accounts.pop();
    }
  });

  it("does not mount or fetch on a narrow phone or tablet viewport where the rail is hidden (including popup)", async () => {
    const prev = window.matchMedia;
    window.matchMedia = vi.fn((query: string) => ({
      matches: query === "(max-width: 1023px)",
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })) as unknown as typeof window.matchMedia;
    const prevPath = route.pathname;
    try {
      writeSettings({ ...DEFAULT_SETTINGS, surfaces: ["inbox", "popup", "group"] });
      route.pathname = "/messages-pro/1001/fan-9";
      renderWithProviders(<MoneyRail />);
      await flush();
      expect(relayGet).not.toHaveBeenCalled();
    } finally {
      route.pathname = prevPath;
      window.matchMedia = prev;
    }
  });
});

describe("MoneyRail split inbox tag", () => {
  it("shows Inbox N on purchase rows when the Creator is split and hides it when unsplit", async () => {
    let count = 2;
    relayGet.mockImplementation((path: string, opts?: { accountId?: string }) => {
      if (path.startsWith(OF_MONEY)) {
        const types = (new URLSearchParams(path.split("?")[1] ?? "").get("types") ?? "").split(",");
        return Promise.resolve(Object.fromEntries(types.map((t) => [t, { list: ROWS[`${opts?.accountId}:${t}`] ?? [] }])));
      }
      if (path.startsWith("/admin/split-inbox")) {
        const aid = new URL(path, "http://x").searchParams.get("account_id")!;
        return Promise.resolve({
          account_id: aid,
          config: aid === "1001"
            ? { group_count: count, assignments: count > 1 ? { 9001: 2, 9002: 1, 9003: 1 } : {} }
            : { group_count: 1, assignments: {} },
        });
      }
      if (path.startsWith(OF_CHAT_DETAIL)) return Promise.resolve({});
      return Promise.resolve({ by_msg_id: {} });
    });

    const first = renderWithProviders(<MoneyRail />);
    const tags = await screen.findAllByText(/^Inbox [12]$/);
    expect(tags.map((el) => el.getAttribute("data-inbox-group"))).toEqual(["2", "1", "1"]);
    first.unmount();

    count = 1;
    renderWithProviders(<MoneyRail />);
    await screen.findByText("Jim");
    await flush();
    expect(screen.queryByText(/^Inbox \d+$/)).toBeNull();
  });
});

describe("MoneyRail viewport height cap", () => {
  it("caps outer panel and settings height to viewport so header stays reachable to minimize", async () => {
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerHeight", { value: 640, configurable: true });
    writeDock("inbox", { open: true, x: 24, y: 50, anchor: "bottom" });
    try {
      renderWithProviders(<MoneyRail />);
      const collapseBtn = await screen.findByTitle("Collapse");
      const header = collapseBtn.parentElement!;
      const panel = header.parentElement!;
      expect(header.className).toContain("shrink-0");
      expect(panel.style.bottom).toBe("50px");
      expect(panel.style.maxHeight).toBe("578px");

      fireEvent.click(screen.getByTitle("Rail settings"));
      const showOn = await screen.findByText("Show on");
      const settingsBox = showOn.closest("div.overflow-y-auto") as HTMLElement;
      expect(settingsBox).not.toBeNull();
      expect(settingsBox.style.maxHeight).toBe("540px");
    } finally {
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });
});

describe("MoneyRail and the list under it", () => {
  const railH = () => document.documentElement.style.getPropertyValue("--rail-h");
  let height: { mockRestore: () => void };
  beforeEach(() => { height = vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(107); });
  afterEach(() => height.mockRestore());

  it("docked over the inbox column it reports its height, and stops when it leaves", async () => {
    const view = renderWithProviders(<MoneyRail />);
    await screen.findByTitle("Expand");
    expect(railH()).toBe("107px");
    view.unmount();
    expect(railH()).toBe("");
  });

  it("dragged away, or on a page without the inbox column, it reports nothing", async () => {
    writeDock("inbox", { open: false, x: 500, y: 50, anchor: "bottom" });
    const view = renderWithProviders(<MoneyRail />);
    await screen.findByTitle("Expand");
    expect(railH()).toBe("");
    view.unmount();

    route.pathname = "/group";
    renderWithProviders(<MoneyRail />);
    await screen.findByTitle("Expand");
    expect(railH()).toBe("");
  });
});
