import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLayoutEffect } from "react";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/events", () => ({ eventBus: { setScope: vi.fn(), on: () => () => {}, onStateChange: () => () => {}, onStreamState: () => () => {} } }));
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  return { path: "/of-manager/home", search: "", replace, router: { replace, push: vi.fn() } };
});
vi.mock("next/navigation", () => ({ usePathname: () => nav.path, useSearchParams: () => new URLSearchParams(nav.search), useRouter: () => nav.router }));
vi.mock("@/components/chat/FanDrawer", () => ({
  FanDrawer: (p: { pinned?: boolean; accountId: string; fanId: number | string; chat: { withUser: { id: number | string; name?: string } }; onClose: () => void }) => (
    <aside aria-label="Fan insights" data-pinned={String(!!p.pinned)} data-account={p.accountId} data-fan={String(p.fanId)}>
      {p.chat.withUser.name ?? "bare"}
      <button type="button" onClick={p.onClose}>Close insights</button>
    </aside>
  ),
}));
const SCRIPT = vi.hoisted(() => ({ source: "local", text: "Script hi", displayText: "Script hi", mediaCount: 1, price: 0, lockedText: false, isWelcome: false, media: [{ id: 61, type: "photo" }], previews: [], taggedUsers: [] }));
vi.mock("@/components/chat/TemplatePicker", () => ({
  TemplatePicker: (p: { accountId: string; onPick(t: unknown): void }) => <button type="button" data-account={p.accountId} onClick={() => p.onPick(SCRIPT)}>Scripts</button>,
}));
const media = vi.hoisted(() => ({ desktop: true }));
vi.stubGlobal("matchMedia", (q: string) => ({ matches: media.desktop, media: q, addEventListener: () => {}, removeEventListener: () => {} }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));
vi.mock("@/contexts/UserContext", () => { const v = () => ({ user: { user_id: "owner-1" } }); return { useUser: v, useOptionalUser: v }; });
const TAGS = { tab: "account", config: { creators: { profiles: { "2": { tag: "VIP" } } } } };
const get = vi.fn(async (path: string, _opts?: unknown): Promise<unknown> => (path === "/admin/settings/account" ? TAGS : { all: 250 }));
vi.mock("@/lib/relay", () => ({ relay: { get: (path: string, opts?: unknown) => get(path, opts) }, RelayError: class extends Error {} }));
let accounts: { id: string; nickname: string; platform?: string; has_session: boolean; session_dead_at?: string }[] = [];
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
let rosterCounts: Record<string, { unread: number; owe_reply: number }> = {};
vi.mock("@/hooks/useRosterCounts", () => ({ useRosterCounts: () => rosterCounts }));
let watchers: { id: string; nickname?: string | null; name?: string | null; has_session?: boolean; role: "watcher" }[] = [];
let readFailed = false;
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => (readFailed ? { isSuccess: false, isError: true, data: undefined } : { isSuccess: true, data: { accounts, watchers } }),
  usePlatformAccounts: (platform = getPlatform()) => accounts.filter((a) => (a.platform ?? "onlyfans") === platform),
  useWatcherAccounts: () => watchers,
  useOfManagerAccounts: () => [...accounts, ...watchers.filter((w) => w.has_session)],
  ofManagerWatcher: (w: { has_session?: boolean; is_active?: boolean }) => !!w.has_session && w.is_active !== false,
}));

import { makeTestQueryClient, renderWithProviders as renderBare } from "@/test-utils";

function renderWithProviders(ui: Parameters<typeof renderBare>[0]) {
  const client = makeTestQueryClient();
  client.setQueryData(["accounts", "owner-1"], { accounts, watchers });
  return renderBare(ui, client);
}
import { ScopeProvider, useScope } from "@/contexts/ScopeContext";
import { chatDraftKey } from "@/lib/ofMirrorChat";
import { getPlatform, resetPlatformForTests, setPlatform } from "@/lib/platform";
import { useStandIn } from "@/lib/ofMirrorProfile";
import { resetReadGate } from "@/lib/ofReadGate";
import { holdLease } from "@/lib/viewLease";
import { CreatorColumn } from "./CreatorColumn";
import { OfManagerChrome } from "./OfManagerChrome";

const ui = () => renderWithProviders(<ScopeProvider><OfManagerChrome><p>OF view</p></OfManagerChrome></ScopeProvider>);

let release: () => void = () => {};
beforeEach(() => { localStorage.clear(); resetPlatformForTests(); watchers = []; readFailed = false; granted = null; rosterCounts = {}; nav.path = "/of-manager/home"; nav.search = ""; nav.replace.mockClear(); media.desktop = true; resetReadGate(); release = holdLease("test", ["1", "2", "3"]); });
afterEach(() => { cleanup(); get.mockClear(); release(); });

describe("OfManagerChrome", () => {
  it("commits an OnlyFans New Post stand-in from the first render with the switch on Fansly", () => {
    setPlatform("fansly");
    nav.path = "/of-manager/new-post";
    accounts = [
      { id: "2", nickname: "Fansly Creator", platform: "fansly", has_session: true },
      { id: "1", nickname: "OnlyFans Creator", has_session: true },
    ];
    const committed: (string | null)[][] = [];
    function Probe() {
      const { accountId } = useScope();
      const standIn = useStandIn("/of-mirror/pages/new-post/index.html");
      useLayoutEffect(() => { committed.push([accountId, standIn]); }, [accountId, standIn]);
      return null;
    }
    renderWithProviders(<ScopeProvider><OfManagerChrome><Probe /></OfManagerChrome></ScopeProvider>);
    expect(committed[0]).toEqual(["1", "1"]);
  });

  it("heads the page with the section and lists the creators with their OF notification count", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    ui();
    expect(screen.getByRole("heading", { name: "Home" })).toBeInTheDocument();
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(2);
    await waitFor(() => expect(screen.getAllByText("99+")).toHaveLength(2));
    expect(get).toHaveBeenCalledWith("/api/of/v2/users/notifications/count", { accountId: "1", priority: "background" });
    expect(screen.getByText("OF view")).toBeInTheDocument();
  });

  it("on a phone the header drops the time zone on every page so the section title keeps its room", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    nav.path = "/of-manager/statistics";
    ui();
    const tz = screen.getByText(/UTC|GMT|[+-]\d\d:\d\d/, { selector: "span" });
    expect(tz.className).toContain("max-md:hidden");
  });

  it("a row with unread chats shows Infloww's red unread chip beside the notification count; none at 0", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    rosterCounts = { "1": { unread: 3, owe_reply: 1 }, "2": { unread: 0, owe_reply: 4 } };
    ui();
    const chip = screen.getByLabelText("3 unread chats");
    expect(chip).toHaveTextContent("3");
    expect(chip).toHaveClass("bg-[#FF7C71]", "rounded-[22px]", "text-white");
    expect(screen.getByTitle("asdf")).toContainElement(chip);
    expect(screen.getAllByLabelText(/unread chats/)).toHaveLength(1);
    await waitFor(() => expect(screen.getAllByText("99+")).toHaveLength(2));
  });

  it("the unread chip reads the exact count, \"99+\" past 99, never \"N+\"", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    rosterCounts = { "1": { unread: 25, owe_reply: 0 }, "2": { unread: 150, owe_reply: 0 } };
    ui();
    expect(screen.getByLabelText("25 unread chats")).toHaveTextContent(/^25$/);
    expect(screen.getByLabelText("150 unread chats")).toHaveTextContent(/^99\+$/);
  });

  it("picks a creator as the scope and filters by search once typing stops", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    ui();
    fireEvent.click(screen.getByTitle("jade"));
    expect(screen.getByTitle("jade")).toHaveAttribute("aria-current", "true");
    expect(localStorage.getItem("chatterly:scope")).toBe("model:2");
    fireEvent.change(screen.getByLabelText("Search creators"), { target: { value: "asd" } });
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(2);
    await waitFor(() => expect(screen.getAllByTestId("of-creator-row")).toHaveLength(1));
  });

  it("labels a logged-out creator and reads no OF count for it", async () => {
    accounts = [
      { id: "1", nickname: "asdf", has_session: true, session_dead_at: "2026-10-19T00:00:00Z" },
      { id: "3", nickname: "kim", has_session: true },
    ];
    ui();
    const [dead, live] = screen.getAllByTestId("of-creator-row");
    expect(dead).toHaveTextContent("Disconnected");
    expect(dead).toHaveAttribute("title", "asdf · Disconnected");
    expect(live).toHaveAttribute("title", "kim");
    await waitFor(() => expect(live).toHaveTextContent("99+"));
    const ofCounts = get.mock.calls.filter(([path]) => path === "/api/of/v2/users/notifications/count");
    expect(ofCounts.map((c) => (c[1] as { accountId: string }).accountId)).toEqual(["3"]);
  });

  it("collapses to the 70px strip, unfiltered and kept across loads, and Search expands it", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    ui();
    fireEvent.change(screen.getByLabelText("Search creators"), { target: { value: "asd" } });
    await waitFor(() => expect(screen.getAllByTestId("of-creator-row")).toHaveLength(1));
    fireEvent.click(screen.getByLabelText("Collapse creators"));
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(2);
    const column = screen.getByTestId("of-creator-column");
    expect(column).toHaveClass("w-[70px]", "transition-[width]", "duration-200", "ease-linear");
    const [firstRow, secondRow] = screen.getAllByTestId("of-creator-row");
    expect(within(firstRow).getByTestId("of-creator-avatar")).toHaveClass("ring-[3px]", "ring-[#3467ff]", "rounded-lg", "p-[2px]");
    expect(within(secondRow).getByTestId("of-creator-avatar")).not.toHaveClass("ring-[#3467ff]");
    expect(localStorage.getItem("chatterly:ofm:column-collapsed")).toBe("1");
    expect(screen.getAllByTestId("of-creator-row")[0]).not.toHaveTextContent("asdf");
    expect(within(column).queryByText("All creators")).toBeNull();
    cleanup();
    ui();
    expect(screen.getByTestId("of-creator-column")).toHaveAttribute("data-collapsed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Search creators" }));
    expect(screen.getByTestId("of-creator-column")).not.toHaveAttribute("data-collapsed");
    expect(within(screen.getAllByTestId("of-creator-row")[0]).getByTestId("of-creator-avatar")).not.toHaveClass("ring-[#3467ff]");
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Search creators" })).toHaveFocus());
    expect(localStorage.getItem("chatterly:ofm:column-collapsed")).toBeNull();
  });

  it("warms a live creator's users/me after a 150ms hover or focus, not a passing one's or a dead one's", async () => {
    accounts = [
      { id: "1", nickname: "asdf", has_session: true },
      { id: "2", nickname: "jade", has_session: true, session_dead_at: "x" },
      { id: "3", nickname: "kim", has_session: true },
      { id: "4", nickname: "lu", has_session: true },
    ];
    localStorage.setItem("chatterly:scope", "model:3");
    ui();
    const meFor = (id: string) => get.mock.calls.some((c) => c[0] === "/api/of/v2/users/me" && (c[1] as { accountId: string }).accountId === id);
    fireEvent.mouseEnter(screen.getByTitle("asdf"));
    fireEvent.mouseEnter(screen.getByTitle("jade · Disconnected"));
    fireEvent.focus(screen.getByTitle("kim"));
    fireEvent.blur(screen.getByTitle("kim"));
    fireEvent.focus(screen.getByTitle("lu"));
    await waitFor(() => expect(meFor("1") && meFor("4")).toBe(true));
    await new Promise((r) => setTimeout(r, 200));
    expect(meFor("2")).toBe(false);
    expect(meFor("3")).toBe(false);
  });

  it("/ focuses Search only with nothing focused, arrows walk the rows and Enter picks one", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    ui();
    const search = screen.getByRole("textbox", { name: "Search creators" });
    const outside = document.createElement("button");
    document.body.appendChild(outside);
    outside.focus();
    fireEvent.keyDown(outside, { key: "/" });
    expect(outside).toHaveFocus();
    outside.remove();
    fireEvent.keyDown(document.body, { key: "/" });
    expect(search).toHaveFocus();
    fireEvent.keyDown(search, { key: "ArrowDown" });
    expect(screen.getByTitle("asdf")).toHaveFocus();
    fireEvent.keyDown(screen.getByTitle("asdf"), { key: "ArrowDown" });
    expect(screen.getByTitle("jade")).toHaveFocus();
    fireEvent.keyDown(screen.getByTitle("jade"), { key: "ArrowDown" });
    expect(screen.getByTitle("jade")).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByTitle("jade")).toHaveAttribute("aria-current", "true");
    expect(localStorage.getItem("chatterly:scope")).toBe("model:2");
    fireEvent.keyDown(screen.getByTitle("jade"), { key: "ArrowUp" });
    fireEvent.keyDown(screen.getByTitle("asdf"), { key: "ArrowUp" });
    expect(search).toHaveFocus();
  });

  it("offers each Tag as a creator group that narrows the rows; no All creators pick", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    ui();
    fireEvent.click(await screen.findByRole("button", { name: "All tags" }));
    expect(screen.queryByText("All creators")).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "VIP" }));
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(1);
    expect(screen.getByTitle("jade")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "VIP" }));
    fireEvent.click(screen.getByRole("button", { name: "All tags" }));
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(2);
    expect(localStorage.getItem("chatterly:scope")).toBeNull();
  });

  it("with no Tags there is no menu", async () => {
    get.mockImplementation(async (path: string) => (path === "/admin/settings/account" ? { tab: "account", config: {} } : { all: 250 }));
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    ui();
    await waitFor(() => expect(get.mock.calls.some((c) => c[0] === "/admin/settings/account")).toBe(true));
    await new Promise((r) => setTimeout(r, 50));
    get.mockImplementation(async (path: string) => (path === "/admin/settings/account" ? TAGS : { all: 250 }));
    expect(screen.queryByRole("button", { name: "All tags" })).toBeNull();
    expect(screen.queryByText("All creators")).toBeNull();
  });

  it("a saved All creators scope (Messages Pro's) shows the first live creator here, not saved", () => {
    accounts = [{ id: "1", nickname: "dead", has_session: true, session_dead_at: "x" }, { id: "2", nickname: "jade", has_session: true }];
    localStorage.setItem("chatterly:scope", "all");
    ui();
    expect(screen.getByTitle("jade")).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("jade");
    expect(localStorage.getItem("chatterly:scope")).toBe("all");
  });

  it("the automatic pick for a saved All creators is a stand-in (settings locked, hint shown); clicking the Creator unlocks", () => {
    accounts = [{ id: "1", nickname: "dead", has_session: true, session_dead_at: "x" }, { id: "2", nickname: "jade", has_session: true }];
    localStorage.setItem("chatterly:scope", "all");
    function Frame() {
      return <p data-testid="stand-in">{useStandIn("/of-mirror/pages/settings/account.html") ?? "none"}</p>;
    }
    renderWithProviders(<ScopeProvider><OfManagerChrome><Frame /></OfManagerChrome></ScopeProvider>);
    expect(screen.getByTestId("stand-in")).toHaveTextContent("2");
    fireEvent.click(screen.getByTitle("jade"));
    expect(screen.getByTestId("stand-in")).toHaveTextContent("none");
    expect(localStorage.getItem("chatterly:scope")).toBe("model:2");
  });

  it("lists a watcher after the creators as a pickable row with a watcher badge; its pick stays OF Manager's", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", name: null, has_session: true, role: "watcher" }];
    localStorage.setItem("chatterly:scope", "model:1");
    ui();
    const rows = screen.getAllByTestId("of-creator-row");
    expect(rows).toHaveLength(3);
    const row = rows[2];
    expect(row).toHaveAttribute("data-watcher", "true");
    expect(within(row).getByText("watcher")).toBeInTheDocument();
    expect(screen.queryByTestId("of-creator-watcher-row")).toBeNull();
    fireEvent.click(row);
    expect(row).toHaveAttribute("aria-current", "true");
    expect(localStorage.getItem("chatterly:scope")).toBe("model:1");
    expect(localStorage.getItem("chatterly:ofm-watcher")).toBe(JSON.stringify({ id: "9", over: "model:1" }));
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    fireEvent.click(screen.getByTitle("jade"));
    expect(localStorage.getItem("chatterly:scope")).toBe("model:2");
    expect(localStorage.getItem("chatterly:ofm-watcher")).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "All tags" }));
    fireEvent.click(await screen.findByRole("button", { name: "VIP" }));
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(1);
  });

  it("a reload keeps the watcher picked; the header select names it a watcher", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", has_session: true, role: "watcher" }];
    localStorage.setItem("chatterly:scope", "model:1");
    localStorage.setItem("chatterly:ofm-watcher", JSON.stringify({ id: "9", over: "model:1" }));
    ui();
    expect(screen.getByTitle("Company Account")).toHaveAttribute("aria-current", "true");
    expect(screen.getByTitle("asdf")).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("combobox", { name: "Creator" })).toHaveTextContent("Company Account (watcher)");
  });

  it("a Creator picked elsewhere since (Messages Pro) wins over the saved watcher pick", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", has_session: true, role: "watcher" }];
    localStorage.setItem("chatterly:ofm-watcher", JSON.stringify({ id: "9", over: "model:1" }));
    localStorage.setItem("chatterly:scope", "model:2");
    ui();
    expect(screen.getByTitle("jade")).toHaveAttribute("aria-current", "true");
    expect(screen.getByTitle("Company Account")).not.toHaveAttribute("aria-current");
  });

  it("a Pop-out window on a Creator wins over the saved watcher pick (accounts already read)", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", has_session: true, role: "watcher" }];
    localStorage.setItem("chatterly:scope", "model:1");
    localStorage.setItem("chatterly:ofm-watcher", JSON.stringify({ id: "9", over: "model:1" }));
    window.history.replaceState(null, "", "/of-manager/home?account=2");
    try {
      ui();
      expect(screen.getByTitle("jade")).toHaveAttribute("aria-current", "true");
      expect(screen.getByTitle("Company Account")).not.toHaveAttribute("aria-current");
      expect(localStorage.getItem("chatterly:scope")).toBe("model:1");
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("a failed accounts read applies no unknown Pop-out `?account=` (it may be a watcher): the window keeps its scope", () => {
    readFailed = true;
    accounts = [];
    localStorage.setItem("chatterly:scope", "model:1");
    const out: { scope?: ReturnType<typeof useScope> } = {};
    function Outer() { out.scope = useScope(); return null; }
    window.history.replaceState(null, "", "/of-manager/home?account=9");
    try {
      renderWithProviders(<ScopeProvider><Outer /><OfManagerChrome><p>OF view</p></OfManagerChrome></ScopeProvider>);
      expect(out.scope!.accountId).toBe("1");
      expect(localStorage.getItem("chatterly:scope")).toBe("model:1");
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("a saved pick of a watcher with no session is dropped: the Creator in scope, no watcher reads", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", has_session: false, role: "watcher" }];
    localStorage.setItem("chatterly:scope", "model:1");
    localStorage.setItem("chatterly:ofm-watcher", JSON.stringify({ id: "9", over: "model:1" }));
    ui();
    expect(screen.getByTitle("asdf")).toHaveAttribute("aria-current", "true");
    expect(localStorage.getItem("chatterly:ofm-watcher")).toBeNull();
  });

  it("a watcher with no captured session is not listed", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", has_session: false, role: "watcher" }];
    ui();
    expect(screen.getAllByTestId("of-creator-row")).toHaveLength(1);
  });

  it("a lone watcher is an account to browse: the view shows, not the no-creator body", () => {
    accounts = [];
    watchers = [{ id: "9", nickname: null, name: "Company Account", has_session: true, role: "watcher" }];
    ui();
    expect(screen.getByTestId("of-creator-row")).toHaveAttribute("data-watcher", "true");
    expect(screen.queryByText(/You have not yet tied a creator/)).toBeNull();
    expect(screen.getByText("OF view")).toBeInTheDocument();
  });

  it("a Pop-out window on a watcher picks it there, never as the window's scope", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    watchers = [{ id: "9", nickname: "Company Account", has_session: true, role: "watcher" }];
    localStorage.setItem("chatterly:scope", "model:1");
    window.history.replaceState(null, "", "/of-manager/home?account=9");
    try {
      ui();
      expect(screen.getByTitle("Company Account")).toHaveAttribute("aria-current", "true");
      expect(localStorage.getItem("chatterly:scope")).toBe("model:1");
      expect(localStorage.getItem("chatterly:ofm-watcher")).toBeNull();
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("shows Infloww's empty state with Link account when no creator is linked", () => {
    accounts = [];
    ui();
    expect(screen.queryByText("OF view")).not.toBeInTheDocument();
    expect(screen.getByText(/You have not yet tied a creator/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Link account" })).toHaveAttribute("href", "/creators");
    expect(screen.getByText("No data")).toBeInTheDocument();
  });

  it("no creators renders the data illustration above the text and a 32px Link account", () => {
    accounts = [];
    ui();
    const text = screen.getByText(/You have not yet tied a creator/);
    const art = text.parentElement!.querySelector('[data-empty-art="data"]')!;
    expect(art).toBeInTheDocument();
    expect(art.compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(text.querySelector("br")).not.toBeNull();
    expect(screen.getByRole("link", { name: "Link account" })).toHaveClass("h-8");
  });

  it("a chatter sees the no-permission text, not the link", () => {
    accounts = [];
    granted = new Set(["/", "/messages-pro"]);
    ui();
    expect(screen.queryByRole("link", { name: "Link account" })).not.toBeInTheDocument();
    expect(screen.getByText(/you don't have permission for this page/)).toBeInTheDocument();
  });

  it("a creator with session_dead_at shows the expired state, not the mirror", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true, session_dead_at: "2026-10-19T00:00:00Z" }];
    ui();
    expect(screen.queryByText("OF view")).not.toBeInTheDocument();
    expect(screen.getByTestId("of-session-gone")).toHaveTextContent("This creator's OnlyFans connection has expired.");
    expect(screen.getByRole("link", { name: "Go To Creators Management" })).toHaveAttribute("href", "/creators");
  });

  it("shows fullscreen and reload only for one picked creator with a live session", () => {
    accounts = [
      { id: "1", nickname: "asdf", has_session: true },
      { id: "2", nickname: "dead", has_session: true, session_dead_at: "2026-10-19T00:00:00Z" },
      { id: "3", nickname: "none", has_session: false },
    ];
    localStorage.setItem("chatterly:scope", "model:2");
    ui();
    expect(screen.queryByLabelText("Fullscreen")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Reload")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTitle("dead · Disconnected"));
    expect(screen.queryByLabelText("Reload")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTitle("none · Disconnected"));
    expect(screen.queryByLabelText("Reload")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTitle("asdf"));
    expect(screen.getByLabelText("Fullscreen")).toBeInTheDocument();
    expect(screen.getByLabelText("Reload")).toBeInTheDocument();
  });

  it("keeps the width limit inside fullscreen and the creator switcher outside", () => {
    accounts = [{ id: "1", nickname: "A long creator name", has_session: true }];
    localStorage.setItem("chatterly:scope", "model:1");
    ui();
    const manager = screen.getByTestId("of-manager-chrome");
    const content = screen.getByText("OF view").parentElement!;
    const viewport = content.parentElement!;
    const enter = vi.fn();
    viewport.requestFullscreen = enter;
    fireEvent.click(screen.getByLabelText("Fullscreen"));
    expect(enter).toHaveBeenCalledOnce();
    expect(viewport).not.toContainElement(screen.getByTestId("of-creator-column"));
    expect(manager).toHaveClass("mx-auto", "max-w-[100rem]");
    expect(content).toHaveClass("mx-auto", "max-w-[100rem]", "h-full");
  });

  it("ignores a second reload within 2s", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    localStorage.setItem("chatterly:scope", "model:1");
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    ui();
    const first = screen.getByText("OF view");
    fireEvent.click(screen.getByLabelText("Reload"));
    const second = screen.getByText("OF view");
    expect(second).not.toBe(first);
    now.mockReturnValue(11_000);
    fireEvent.click(screen.getByLabelText("Reload"));
    expect(screen.getByText("OF view")).toBe(second);
    now.mockReturnValue(12_500);
    fireEvent.click(screen.getByLabelText("Reload"));
    expect(screen.getByText("OF view")).not.toBe(second);
    now.mockRestore();
  });

  it("column No data shows the illustration", async () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }];
    ui();
    fireEvent.change(screen.getByLabelText("Search creators"), { target: { value: "zzz" } });
    const column = screen.getByTestId("of-creator-column");
    await waitFor(() => expect(column.querySelector('[data-empty-art="data"]')).toBeInTheDocument());
    expect(column).toHaveTextContent("No data");
  });

  it("Pop out opens this page in its own window on the picked creator, which that window takes without saving", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    ui();
    fireEvent.click(screen.getByTitle("jade"));
    fireEvent.click(screen.getByRole("button", { name: "Pop out" }));
    expect(open).toHaveBeenLastCalledWith("/of-manager/home?account=2", "_blank", "popup");
    open.mockRestore();
    cleanup();

    localStorage.setItem("chatterly:scope", "model:1");
    window.history.replaceState(null, "", "/of-manager/home?account=2");
    try {
      ui();
      expect(screen.getByTitle("jade")).toHaveAttribute("aria-current", "true");
      expect(localStorage.getItem("chatterly:scope")).toBe("model:1");
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });
});

describe("OfManagerChrome Fan insights", () => {
  const chatPage = (search = "?chat=42") => { nav.path = "/of-manager/messages/chat"; nav.search = search; };
  beforeEach(() => { accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }]; });

  it("no Fan insights on a watcher's chat (its chats are with Creators, not fans)", () => {
    chatPage();
    watchers = [{ id: "9", nickname: "Company Account", has_session: true, role: "watcher" }];
    localStorage.setItem("chatterly:ofm-watcher", JSON.stringify({ id: "9", over: "all" }));
    ui();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
  });

  it("pins Messages Pro's Fan insights beside an open chat of one creator, with the chat row from the chats cache", () => {
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    const { queryClient } = ui();
    const aside = screen.getByRole("complementary", { name: "Fan insights" });
    expect(aside).toHaveAttribute("data-pinned", "true");
    expect(aside).toHaveAttribute("data-account", "1");
    expect(aside).toHaveAttribute("data-fan", "42");
    expect(aside).toHaveTextContent("bare");
    expect((aside.closest(".absolute") as HTMLElement).style.getPropertyValue("--inf-insights")).toBe("#0d0d0d");
    expect(screen.getByText("OF view")).toBeInTheDocument();
    act(() => queryClient.setQueryData(["chats", "model", "1", null, null, null, 20], {
      pages: [{ rows: [{ __accountId: "1", withUser: { id: 42, name: "Fan Forty-Two" } }], hasMore: false }], pageParams: [0],
    }));
    expect(screen.getByRole("complementary", { name: "Fan insights" })).toHaveTextContent("Fan Forty-Two");
  });

  it("shows no Fan insights without ?chat= or off the chat page", () => {
    chatPage("");
    localStorage.setItem("chatterly:scope", "model:1");
    ui();
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
    expect(screen.queryByLabelText("Fan insights")).toBeNull();
    cleanup();
    nav.path = "/of-manager/messages"; nav.search = "?chat=42";
    ui();
    expect(screen.queryByLabelText("Fan insights")).toBeNull();
  });

  it("?fan_info=1 (the fan's @handle in the chat's ⋮ menu) re-pins a hidden column on desktop and drops the param", () => {
    chatPage("?chat=42&fan_info=1");
    localStorage.setItem("chatterly:scope", "model:1");
    localStorage.setItem("oi:ofm:insights", "0");
    window.history.replaceState({}, "", "/of-manager/messages/chat?chat=42&fan_info=1");
    ui();
    expect(screen.getByRole("complementary", { name: "Fan insights" })).toHaveAttribute("data-pinned", "true");
    expect(nav.replace).toHaveBeenCalledWith("/of-manager/messages/chat?chat=42", { scroll: false });
  });

  it("?fan_info=1 on a phone opens the Fan insights sheet", () => {
    media.desktop = false;
    chatPage("?chat=42&fan_info=1");
    localStorage.setItem("chatterly:scope", "model:1");
    window.history.replaceState({}, "", "/of-manager/messages/chat?chat=42&fan_info=1");
    ui();
    expect(screen.getByRole("complementary", { name: "Fan insights" })).toHaveAttribute("data-pinned", "false");
    expect(nav.replace).toHaveBeenCalledWith("/of-manager/messages/chat?chat=42", { scroll: false });
  });

  it("?fan_info=1 on a phone: closing the sheet before the param drops keeps it closed", () => {
    media.desktop = false;
    chatPage("?chat=42&fan_info=1");
    localStorage.setItem("chatterly:scope", "model:1");
    window.history.replaceState({}, "", "/of-manager/messages/chat?chat=42&fan_info=1");
    ui();
    expect(screen.getByRole("complementary", { name: "Fan insights" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close insights" }));
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
  });

  it("the header toggle hides and shows the column and keeps the choice", () => {
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    ui();
    const toggle = screen.getByRole("button", { name: "Fan insights" });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(toggle);
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(localStorage.getItem("oi:ofm:insights")).toBe("0");
    cleanup();
    ui();
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Fan insights" }));
    expect(screen.getByRole("complementary", { name: "Fan insights" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close insights" }));
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
    expect(localStorage.getItem("oi:ofm:insights")).toBe("0");
  });

  it("lies over the view's right edge and marks the OF page to leave it the room, unmarked once hidden", () => {
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    renderWithProviders(<ScopeProvider><OfManagerChrome><iframe title="OF view" /></OfManagerChrome></ScopeProvider>);
    const page = () => (screen.getByTitle("OF view") as HTMLIFrameElement).contentDocument!.documentElement;
    const aside = screen.getByRole("complementary", { name: "Fan insights" });
    expect(aside.closest(".absolute")).toHaveClass("absolute", "right-0");
    expect(aside.closest(".absolute")!.parentElement).toContainElement(screen.getByTitle("OF view"));
    expect(page()).toHaveAttribute("data-oi-insights");
    fireEvent.click(screen.getByRole("button", { name: "Fan insights" }));
    expect(page()).not.toHaveAttribute("data-oi-insights");
  });

  it("is the chat's one Fan insights, with the chat the mirror's page reads when the chats cache has no row", async () => {
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    get.mockImplementation(async (path: string) => (path === "/api/of/v2/chats/42" ? { withUser: { id: 42, name: "Mirror Fan" } } : { all: 250 }));
    ui();
    expect(await screen.findByText("Mirror Fan")).toBeInTheDocument();
    expect(screen.getAllByRole("complementary", { name: "Fan insights" })).toHaveLength(1);
    expect(get).toHaveBeenCalledWith("/api/of/v2/chats/42", { accountId: "1" });
    get.mockImplementation(async (path: string) => (path === "/admin/settings/account" ? TAGS : { all: 250 }));
  });

  it("a script picked over the column goes on the chat's draft", () => {
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    sessionStorage.clear();
    ui();
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    expect(JSON.parse(sessionStorage.getItem(chatDraftKey("1", "42"))!)).toMatchObject({ text: "Script hi", media_files: [61] });
  });

  it("a frame mid-swap (a document with no <html> yet) is skipped, not a TypeError", () => {
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    const blank = document.createElement("iframe");
    Object.defineProperty(blank, "contentDocument", { value: { documentElement: null } });
    const Swap = () => <div ref={(el) => { if (el && !el.contains(blank)) el.appendChild(blank); }} />;
    expect(() => renderWithProviders(<ScopeProvider><OfManagerChrome><Swap /></OfManagerChrome></ScopeProvider>)).not.toThrow();
    expect(() => fireEvent.click(screen.getByRole("button", { name: "Fan insights" }))).not.toThrow();
  });

  it("below lg the toggle opens the slide-over, closed by default", () => {
    media.desktop = false;
    chatPage();
    localStorage.setItem("chatterly:scope", "model:1");
    ui();
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Fan insights" }));
    expect(screen.getByRole("complementary", { name: "Fan insights" })).toHaveAttribute("data-pinned", "false");
    fireEvent.click(screen.getByRole("button", { name: "Close insights" }));
    expect(screen.queryByRole("complementary", { name: "Fan insights" })).toBeNull();
    expect(localStorage.getItem("oi:ofm:insights")).toBeNull();
  });
});

describe("CreatorColumn s4s", () => {
  it("shows the S4S tag and the new-request count, no All creators menu, and reads no OF notification count", () => {
    accounts = [{ id: "1", nickname: "asdf", has_session: true }, { id: "2", nickname: "jade", has_session: true }];
    const onChange = vi.fn();
    renderWithProviders(
      <CreatorColumn variant="s4s" accounts={accounts.map((a) => ({ ...a, is_active: true, proxy_down: false }))} value="1" onChange={onChange}
        marks={{ "1": { optedIn: true, pending: 2 }, "2": { optedIn: false, pending: 0 } }} />,
    );
    const [one, two] = screen.getAllByTestId("of-creator-row");
    expect(one).toHaveAttribute("aria-current", "true");
    expect(one).toHaveTextContent("S4S");
    expect(screen.getByLabelText("2 new requests")).toHaveTextContent("2");
    expect(two).not.toHaveTextContent("S4S");
    expect(screen.queryByText("All creators")).toBeNull();
    fireEvent.click(two);
    expect(onChange).toHaveBeenCalledWith("2");
    expect(get).not.toHaveBeenCalled();
  });
});
