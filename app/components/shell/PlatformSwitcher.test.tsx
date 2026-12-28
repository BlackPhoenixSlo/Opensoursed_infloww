import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

let pathname = "/";
let search = "";
const push = vi.fn();
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push, replace: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock("@/lib/loyalfans-mirror-pages", () => ({ LOYALFANS_MIRROR_PAGES: { home: "Home", messages: "Messages" } }));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
let owner = { user_id: "u1", username: "owner" };
let chatterOnly = false;
const chatter = { chatter_id: "c1" };
vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: chatterOnly ? null : owner, loading: false, logout: vi.fn() }),
  useOptionalUser: () => ({ user: chatterOnly ? null : owner }),
}));
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: chatterOnly ? chatter : null }),
  useOptionalChatter: () => ({ chatter: chatterOnly ? chatter : null }),
}));
let counts: Record<string, { unread: number; owe_reply: number }> = {};
vi.mock("@/hooks/useRosterCounts", () => ({ useRosterCounts: () => counts }));
const resolvedSettings = { data: { flags: { fansly_manager: true, leak_tracker: false, loyalfans_manager: false, privacy_manager: false } as { fansly_manager: boolean; leak_tracker: boolean; privacy_manager: boolean; fanvue_manager?: boolean; loyalfans_manager?: boolean } } };
let settings: { data?: typeof resolvedSettings.data; isPlaceholderData?: boolean; isError?: boolean };
vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => settings }));
// ScopeProvider pushes its scope to the SSE bus.
vi.mock("@/lib/events", () => ({ eventBus: { setScope: vi.fn(), on: () => () => {}, onStateChange: () => () => {}, onStreamState: () => () => {} } }));

import PlatformGate, { LOAD_FAILED_LINE, PlatformSync } from "@/components/shell/PlatformGate";
import PlatformSwitcher, { CreatorPlatformBadge, platformUnread } from "@/components/shell/PlatformSwitcher";
import Sidebar from "@/components/shell/Sidebar";
import { ScopeProvider, useScope } from "@/contexts/ScopeContext";
import { useActiveAccounts, usePlatformAccounts } from "@/hooks/useAccounts";
import { firstPage } from "@/lib/nav";
import { PLATFORMS, PLATFORM_KEY, resetPlatformForTests, setPlatform, usePlatform } from "@/lib/platform";
import { relay } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;

type Acct = { id: string; nickname?: string; platform?: "onlyfans" | "fansly" | "fanvue" | "privacy" | "loyalfans" | "newsite" | null; has_session?: boolean; session_dead_at?: string };
let accounts: Acct[];
let client: QueryClient;

function Providers({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={client}>
      <ScopeProvider>{children}</ScopeProvider>
    </QueryClientProvider>
  );
}

function Probe() {
  const { scope } = useScope();
  return <output data-testid="probe">{`${usePlatform()} ${scope.kind === "model" ? scope.accountId : "all"}`}</output>;
}
const probe = () => screen.getByTestId("probe").textContent;

beforeEach(() => {
  window.localStorage.clear();
  resetPlatformForTests();
  pathname = "/";
  search = "";
  owner = { user_id: "u1", username: "owner" };
  chatterOnly = false;
  push.mockReset();
  counts = {};
  settings = resolvedSettings;
  accounts = [
    { id: "of-1", nickname: "Oscar", platform: "onlyfans", has_session: true },
    { id: "of-2", nickname: "Olive", has_session: true },
    { id: "fy-1", nickname: "Fiona", platform: "fansly", has_session: true },
    { id: "fy-2", nickname: "Faye", platform: "fansly", has_session: false },
  ];
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  relayGet.mockReset();
  relayGet.mockImplementation((path: string) => {
    if (path === "/admin/accounts") return Promise.resolve({ accounts, active_account_id: null });
    return Promise.resolve({});
  });
});
afterEach(cleanup);

describe("usePlatformAccounts follows the platform", () => {
  it("lists the platform's accounts with a session; an account with no platform is OnlyFans'", async () => {
    const { result } = renderHook(() => usePlatformAccounts().map((a) => a.id), { wrapper: Providers });
    await waitFor(() => expect(result.current).toEqual(["of-1", "of-2"]));
    act(() => setPlatform("fansly"));
    expect(result.current).toEqual(["fy-1"]);
  });

  it("useActiveAccounts stays on every platform, so global listeners keep hearing OnlyFans in Fansly mode", async () => {
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    const { result } = renderHook(() => useActiveAccounts().map((a) => a.id), { wrapper: Providers });
    await waitFor(() => expect(result.current).toEqual(["of-1", "of-2", "fy-1"]));
  });
});

describe("PlatformSwitcher", () => {
  const trigger = () => screen.getByRole("button", { name: /OnlyFans|Fansly/ });
  const row = (name: string) => screen.getByRole("menuitemradio", { name: new RegExp(`^${name}`) });

  it("lists OnlyFans, Fansly and Fanvue, checks the active one, and counts each platform's unread", async () => {
    counts = { "of-1": { unread: 3, owe_reply: 0 }, "of-2": { unread: 2, owe_reply: 1 }, "fy-1": { unread: 120, owe_reply: 0 }, "fy-2": { unread: 9, owe_reply: 0 } };
    render(<Providers><PlatformSwitcher /></Providers>);
    await waitFor(() => expect(screen.getByTestId("platform-unread-dot")).toBeInTheDocument());
    expect(trigger()).toHaveTextContent("OnlyFans");
    fireEvent.click(trigger());
    const menu = screen.getByRole("menu", { name: "Platform" });
    expect(within(menu).getAllByRole("menuitemradio").map((r) => r.textContent)).toEqual(["OnlyFans5", "Fansly99+", "Fanvue", "privacy.com.br", "LoyalFans"]);
    expect(row("OnlyFans")).toHaveAttribute("aria-checked", "true");
    expect(row("Fansly")).toHaveAttribute("aria-checked", "false");
  });

  it("lists privacy.com.br with its logo and unread count; picking it draws the Privacy Manager group", async () => {
    accounts = [...accounts, { id: "pv-1", nickname: "Paula", platform: "privacy", has_session: true }, { id: "pv-2", platform: "privacy", has_session: false }];
    counts = { "pv-1": { unread: 4, owe_reply: 0 }, "pv-2": { unread: 7, owe_reply: 0 } };
    settings = { data: { flags: { ...resolvedSettings.data.flags, privacy_manager: true } } };
    render(<Providers><Sidebar /></Providers>);
    await waitFor(() => expect(screen.getByTestId("platform-unread-dot")).toBeInTheDocument());
    fireEvent.click(trigger());
    const privacy = row("privacy.com.br");
    expect(privacy.textContent).toBe("privacy.com.br4");
    expect(within(privacy).getByLabelText("4 unread")).toBeInTheDocument();
    expect(within(privacy).getByTestId("platform-logo-privacy").querySelector("path")).toHaveAttribute("fill", "#F2683C");
    fireEvent.click(privacy);
    expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("privacy");
    expect(screen.getByRole("button", { name: "privacy.com.br" })).toHaveAttribute("aria-haspopup", "menu");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("button", { name: "Privacy Manager" })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Dashboard" })).toBeNull();
  });

  describe("LoyalFans", () => {
    const flag = (on: boolean) => { settings = { data: { flags: { ...resolvedSettings.data.flags, loyalfans_manager: on } } }; };
    const nav = () => within(screen.getByRole("navigation", { name: "Main" }));
    const platforms = () => within(screen.getByRole("menu", { name: "Platform" }));

    it.each([true, false])("one row with its logo and unread count, loyalfans_manager %s", async (on) => {
      flag(on);
      accounts = [...accounts, { id: "lf-1", nickname: "Lena", platform: "loyalfans", has_session: true }];
      counts = { "lf-1": { unread: 3, owe_reply: 0 } };
      render(<Providers><PlatformSwitcher /></Providers>);
      await waitFor(() => expect(screen.getByTestId("platform-unread-dot")).toBeInTheDocument());
      fireEvent.click(trigger());
      expect(platforms().getAllByText("LoyalFans")).toHaveLength(1);
      expect(row("LoyalFans").textContent).toBe("LoyalFans3");
      expect(within(row("LoyalFans")).getByTestId("platform-logo-loyalfans")).toBeInTheDocument();
    });

    it("flag on: picking it draws the LoyalFans Manager group and Messages Pro", () => {
      flag(true);
      render(<Providers><Sidebar /></Providers>);
      fireEvent.click(trigger());
      fireEvent.click(row("LoyalFans"));
      expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("loyalfans");
      expect(nav().getByRole("button", { name: "LoyalFans Manager" })).toBeInTheDocument();
      expect(nav().getByRole("link", { name: "Messages Pro" })).toBeInTheDocument();
      expect(nav().queryByRole("link", { name: "Vault Pro" })).toBeNull();
    });

    it.each([["the flag off", false, "fansly,loyalfans,privacy"], ["no mirror in the build", true, "fansly,privacy"]])("%s: no Manager group, Messages Pro stays", (_, on, mirrors) => {
      flag(on);
      vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", mirrors);
      try {
        act(() => setPlatform("loyalfans"));
        render(<Providers><Sidebar /></Providers>);
        expect(nav().queryByRole("button", { name: "LoyalFans Manager" })).toBeNull();
        expect(nav().getByRole("link", { name: "Messages Pro" })).toBeInTheDocument();
      } finally {
        vi.unstubAllEnvs();
      }
    });

    it.each(PLATFORMS.map((p) => p.key).filter((k) => k !== "loyalfans"))("from %s to LoyalFans and back, on a shared page", (other) => {
      pathname = "/creators";
      act(() => setPlatform(other));
      render(<Providers><PlatformSync /><PlatformSwitcher /></Providers>);
      const pick = (label: string) => {
        fireEvent.click(screen.getByRole("button", { expanded: false }));
        fireEvent.click(row(label));
      };
      pick("LoyalFans");
      expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("loyalfans");
      pick(PLATFORMS.find((p) => p.key === other)!.label);
      expect(window.localStorage.getItem(PLATFORM_KEY)).toBe(other);
      expect(push).not.toHaveBeenCalled();
    });

    it.each(["home", "notifications"])("/loyalfans-manager/%s switches the shell to LoyalFans; every other pick leaves for that Platform's first page", (page) => {
      pathname = `/loyalfans-manager/${page}`;
      render(<Providers><PlatformSync /><PlatformSwitcher /></Providers>);
      expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("loyalfans");
      for (const { key, label } of PLATFORMS.filter((p) => p.key !== "loyalfans")) {
        act(() => setPlatform("loyalfans"));
        push.mockReset();
        fireEvent.click(screen.getByRole("button", { name: /LoyalFans/ }));
        expect(platforms().getAllByRole("menuitemradio", { checked: true }).map((r) => r.textContent)).toEqual(["LoyalFans"]);
        fireEvent.click(row(label));
        expect(push).toHaveBeenCalledExactlyOnceWith(firstPage(key));
      }
    });
  });

  it("lists mym after them as a disabled Coming soon row that picks nothing", async () => {
    render(<Providers><PlatformSwitcher /></Providers>);
    fireEvent.click(trigger());
    const menu = screen.getByRole("menu", { name: "Platform" });
    const soon = within(menu).getAllByRole("menuitem");
    expect(soon.map((r) => [...r.querySelectorAll("span")].map((s) => s.textContent))).toEqual([["mym", "Coming soon"]]);
    expect(soon[0]).toBeDisabled();
    expect(within(soon[0]).getByTestId("platform-logo-mym")).toBeInTheDocument();
    fireEvent.click(soon[0]);
    expect(screen.getByRole("menu", { name: "Platform" })).toBeInTheDocument();
    expect(window.localStorage.getItem(PLATFORM_KEY)).toBeNull();
    expect(push).not.toHaveBeenCalled();
    expect(trigger()).toHaveTextContent("OnlyFans");
  });

  it("Fanvue is a platform pick with the green tile and no unread chip; picking it stores Fanvue and PlatformSync opens the Manager", async () => {
    render(<Providers><PlatformSync /><PlatformSwitcher /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    fireEvent.click(trigger());
    const fanvue = row("Fanvue");
    expect(fanvue).toHaveAttribute("aria-checked", "false");
    expect(fanvue.textContent).toBe("Fanvue");
    expect(within(fanvue).getByTestId("platform-logo-fanvue").querySelector("path")).toHaveAttribute("fill", "#6CE57A");
    fireEvent.click(fanvue);
    expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("fanvue");
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith("/fanvue-manager/home");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  describe("on a Fanvue Manager path", () => {
    const fanvueTrigger = () => screen.getByRole("button", { name: /Fanvue/ });
    beforeEach(() => { pathname = "/fanvue-manager/home"; });

    it.each(["onlyfans", "fansly"] as const)("the trigger shows the Fanvue tile and name, and the menu ticks Fanvue alone (stored %s)", (stored) => {
      window.localStorage.setItem(PLATFORM_KEY, stored);
      render(<Providers><PlatformSwitcher /></Providers>);
      expect(fanvueTrigger()).toHaveTextContent("Fanvue");
      expect(within(fanvueTrigger()).getByTestId("platform-logo-fanvue")).toBeInTheDocument();
      fireEvent.click(fanvueTrigger());
      expect(row("Fanvue")).toHaveAttribute("aria-checked", "true");
      expect(row("OnlyFans")).toHaveAttribute("aria-checked", "false");
      expect(row("Fansly")).toHaveAttribute("aria-checked", "false");
      expect(window.localStorage.getItem(PLATFORM_KEY)).toBe(stored);
    });

    it("the rail names Fanvue for screen readers", () => {
      render(<Providers><PlatformSwitcher collapsed /></Providers>);
      expect(screen.getByRole("button", { name: "Platform: Fanvue" })).toBeInTheDocument();
    });

    it.each<["onlyfans" | "fansly", "OnlyFans" | "Fansly", string]>([
      ["onlyfans", "OnlyFans", "/"],
      ["onlyfans", "Fansly", "/growth/scripts"],
      ["fansly", "Fansly", "/growth/scripts"],
      ["fansly", "OnlyFans", "/"],
    ])("stored %s, picking %s opens that Platform's first page", async (stored, pick, first) => {
      window.localStorage.setItem(PLATFORM_KEY, stored);
      render(<Providers><PlatformSync /><PlatformSwitcher /><Probe /></Providers>);
      await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
      fireEvent.click(fanvueTrigger());
      fireEvent.click(row(pick));
      expect(push).toHaveBeenCalledTimes(1);
      expect(push).toHaveBeenCalledWith(first);
      expect(window.localStorage.getItem(PLATFORM_KEY)).toBe(pick === "OnlyFans" ? "onlyfans" : "fansly");
      expect(screen.queryByRole("menu")).toBeNull();
    });
  });

  it.each([
    [25, "27"],
    [120, "99+"],
  ])("a platform's sum is the exact count, never \"N+\" (%i + 2 → %s)", async (n, chip) => {
    counts = { "of-1": { unread: n, owe_reply: 0 }, "of-2": { unread: 2, owe_reply: 1 } };
    render(<Providers><PlatformSwitcher /></Providers>);
    await waitFor(() => expect(screen.getByTestId("platform-unread-dot")).toBeInTheDocument());
    fireEvent.click(trigger());
    expect(row("OnlyFans").textContent).toBe(`OnlyFans${chip}`);
    expect(within(row("OnlyFans")).getByLabelText(`${n + 2} unread`)).toBeInTheDocument();
  });

  it("builds one unread bucket per Platform table row", () => {
    expect(Object.keys(platformUnread(undefined, {}))).toEqual(PLATFORMS.map((p) => p.key));
  });

  it("counts an account with an unregistered platform (mym) on no platform", () => {
    const out = platformUnread([{ id: "x-1", platform: "mym", has_session: true }], { "x-1": { unread: 4, owe_reply: 0 } });
    expect(out).toEqual({ onlyfans: { count: 0 }, fansly: { count: 0 }, fanvue: { count: 0 }, privacy: { count: 0 }, loyalfans: { count: 0 } });
  });

  it.each<[string, string, string | null, string]>([
    ["an unregistered key: no logo, the name Unknown platform", "mym", null, " Unknown platform"],
    ["Fansly: the Fansly logo and name", "fansly", "platform-logo-fansly", " Fansly"],
  ])("CreatorPlatformBadge, %s", (_, platform, logo, name) => {
    const { container } = render(<CreatorPlatformBadge account={{ platform }} always />);
    expect(container.querySelector("svg")?.getAttribute("data-testid") ?? null).toBe(logo);
    expect(container.querySelector(".sr-only")?.textContent).toBe(name);
  });

  it("no unread: no chip and no dot", async () => {
    render(<Providers><PlatformSwitcher /></Providers>);
    fireEvent.click(trigger());
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    expect(screen.queryByTestId("platform-unread-dot")).toBeNull();
    expect(row("Fansly").textContent).toBe("Fansly");
  });

  it("picking Fansly saves it, drops a scope on an OnlyFans creator, and leaves an OnlyFans-only page", async () => {
    window.localStorage.setItem("chatterly:scope", "model:of-1");
    pathname = "/analytics/fan-reports";
    render(<Providers><PlatformSync /><PlatformSwitcher /><Probe /></Providers>);
    await waitFor(() => expect(probe()).toBe("onlyfans of-1"));
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    fireEvent.click(trigger());
    fireEvent.click(row("Fansly"));
    expect(probe()).toBe("fansly all");
    expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("fansly");
    expect(push).toHaveBeenCalledWith("/growth/scripts");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger()).toHaveTextContent("Fansly");
  });

  it("on a page both platforms show, switching stays put and keeps a scope on that platform's creator", async () => {
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    window.localStorage.setItem("chatterly:scope", "model:fy-1");
    pathname = "/growth/scripts";
    render(<Providers><PlatformSync /><PlatformSwitcher /><Probe /></Providers>);
    await waitFor(() => expect(probe()).toBe("fansly fy-1"));
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    fireEvent.click(trigger());
    fireEvent.click(row("OnlyFans"));
    expect(probe()).toBe("onlyfans all");
    expect(push).not.toHaveBeenCalled();
  });

  it("the rail draws the logo and the dot, named for screen readers", () => {
    render(<Providers><PlatformSwitcher collapsed /></Providers>);
    expect(screen.getByRole("button", { name: "Platform: OnlyFans" })).not.toHaveTextContent("OnlyFans");
  });

  it("portals the menu to document.body with fixed positioning, closes on outside click and Escape, and picks inside the portal", () => {
    const { container } = render(<Providers><aside><PlatformSwitcher collapsed /></aside><button type="button">outside</button></Providers>);
    const btn = screen.getByRole("button", { name: "Platform: OnlyFans" });
    fireEvent.click(btn);
    const menu = screen.getByRole("menu", { name: "Platform" });
    expect(menu.parentElement).toBe(document.body);
    expect(container.querySelector("aside")).not.toContainElement(menu);
    expect(menu).toHaveClass("fixed", "z-50", "w-56");

    fireEvent.mouseDown(screen.getByRole("button", { name: "outside" }));
    expect(screen.queryByRole("menu", { name: "Platform" })).toBeNull();

    fireEvent.click(btn);
    expect(screen.getByRole("menu", { name: "Platform" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Platform" })).toBeNull();

    fireEvent.click(btn);
    const fansly = row("Fansly");
    fireEvent.mouseDown(fansly);
    fireEvent.click(fansly);
    expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("fansly");
    expect(screen.queryByRole("menu", { name: "Platform" })).toBeNull();
  });

  it("draws Infloww's 20px brand marks: the OnlyFans swirl on the trigger, the Fansly one in the list", () => {
    render(<Providers><PlatformSwitcher /></Providers>);
    const logo = within(trigger()).getByTestId("platform-logo-onlyfans");
    expect(logo.tagName.toLowerCase()).toBe("svg");
    expect(logo).toHaveClass("w-5", "h-5");
    expect([...logo.querySelectorAll("path")].map((p) => p.getAttribute("fill"))).toEqual(["#00AEEF", "#008CCF"]);
    fireEvent.click(trigger());
    expect(within(row("Fansly")).getByTestId("platform-logo-fansly").querySelector("path")).toHaveAttribute("fill", "#2699F7");
  });
});

describe("PlatformSync: a platform change from another window", () => {
  const otherTabPicks = (p: "onlyfans" | "fansly") =>
    act(() => {
      window.localStorage.setItem(PLATFORM_KEY, p);
      window.dispatchEvent(new StorageEvent("storage", { key: PLATFORM_KEY, newValue: p }));
    });

  it("drops a scope on the other platform's creator and leaves a page only the other platform shows", async () => {
    window.localStorage.setItem("chatterly:scope", "model:of-1");
    pathname = "/analytics/fan-reports";
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    await waitFor(() => expect(probe()).toBe("onlyfans of-1"));
    otherTabPicks("fansly");
    await waitFor(() => expect(probe()).toBe("fansly all"));
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith("/growth/scripts");
  });

  it("keeps a scope until accounts load, then drops it only if the creator is on the other platform", async () => {
    let release!: () => void;
    relayGet.mockImplementation((path: string) =>
      path === "/admin/accounts"
        ? new Promise((r) => { release = () => r({ accounts, active_account_id: null }); })
        : Promise.resolve({}),
    );
    window.localStorage.setItem("chatterly:scope", "model:of-1");
    pathname = "/growth/scripts";
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    otherTabPicks("fansly");
    expect(probe()).toBe("fansly of-1");
    await act(async () => release());
    await waitFor(() => expect(probe()).toBe("fansly all"));
    expect(push).not.toHaveBeenCalled();
  });

  it("keeps a scope on an unknown creator and a creator already on the new platform", async () => {
    window.localStorage.setItem("chatterly:scope", "model:fy-1");
    pathname = "/growth/scripts";
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    otherTabPicks("fansly");
    await waitFor(() => expect(probe()).toBe("fansly fy-1"));
    accounts = accounts.filter((a) => a.id !== "fy-1");
    await act(async () => { await client.invalidateQueries({ queryKey: ["accounts"] }); });
    otherTabPicks("onlyfans");
    await waitFor(() => expect(probe()).toBe("onlyfans fy-1"));
    expect(push).not.toHaveBeenCalled();
  });
});

describe("PlatformSync: a saved Creator that left the Agency", () => {
  it("drops to All and saves it once a fresh roster lacks the Creator", async () => {
    window.localStorage.setItem("chatterly:scope", "model:left-1");
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(probe()).toBe("onlyfans all"));
    expect(window.localStorage.getItem("chatterly:scope")).toBe("all");
  });

  it("trusts only a roster fetched this page load, not a stale cached one that still lists the Creator", async () => {
    client.setQueryData(["accounts", "u1"], { accounts: [...accounts, { id: "left-1" }], active_account_id: null }, { updatedAt: 1 });
    window.localStorage.setItem("chatterly:scope", "model:left-1");
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    await waitFor(() => expect(probe()).toBe("onlyfans all"));
  });

  it("keeps a saved Creator the roster lists, and a Watcher", async () => {
    relayGet.mockImplementation((path: string) => Promise.resolve(path === "/admin/accounts"
      ? { accounts, active_account_id: null, watchers: [{ id: "w-1" }] } : {}));
    for (const id of ["of-2", "w-1"]) {
      window.localStorage.setItem("chatterly:scope", `model:${id}`);
      const { unmount } = render(<Providers><PlatformSync /><Probe /></Providers>);
      await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
      await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
      expect(probe()).toBe(`onlyfans ${id}`);
      unmount();
      client.clear();
      relayGet.mockClear();
    }
  });

  it("keeps a saved Creator when the roster is stale or partial, then drops it once a complete fresh roster lacks it", async () => {
    let roster: Record<string, unknown> = { accounts, active_account_id: null, staleAccounts: ["of-9"] };
    relayGet.mockImplementation((path: string) => Promise.resolve(path === "/admin/accounts" ? roster : {}));
    window.localStorage.setItem("chatterly:scope", "model:left-1");
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(probe()).toBe("onlyfans left-1");
    expect(window.localStorage.getItem("chatterly:scope")).toBe("model:left-1");

    roster = { accounts, active_account_id: null, partial: true };
    await act(async () => { await client.refetchQueries({ queryKey: ["accounts"] }); });
    expect(probe()).toBe("onlyfans left-1");
    expect(window.localStorage.getItem("chatterly:scope")).toBe("model:left-1");

    roster = { accounts, active_account_id: null };
    await act(async () => { await client.refetchQueries({ queryKey: ["accounts"] }); });
    await waitFor(() => expect(probe()).toBe("onlyfans all"));
    expect(window.localStorage.getItem("chatterly:scope")).toBe("all");
  });

  it("persists 'all' when a stale-cached cross-platform Creator is absent from the fresh roster, and re-checks on principal switch", async () => {
    client.setQueryData(
      ["accounts", "u1"],
      { accounts: [...accounts, { id: "fy-gone", platform: "fansly", has_session: true }], active_account_id: null },
      { updatedAt: 1 },
    );
    window.localStorage.setItem("chatterly:scope", "model:fy-gone");
    const { rerender } = render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(window.localStorage.getItem("chatterly:scope")).toBe("all"));
    expect(probe()).toBe("onlyfans all");

    window.localStorage.setItem("chatterly:scope", "model:of-1");
    owner = { user_id: "u2", username: "owner2" };
    accounts = [{ id: "of-9", nickname: "Other", platform: "onlyfans", has_session: true }];
    client.clear();
    rerender(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledTimes(2));
    expect(probe()).toBe("onlyfans all");
  });
});

describe("PlatformSync: the scope fix-up stays in memory, so Messages Pro keeps its saved Creator", () => {
  const SCOPE_KEY = "chatterly:scope";
  const cookie = () => document.cookie.match(/(?:^|; )chatterly_scope=([^;]*)/)?.[1];
  afterEach(() => { document.cookie = "chatterly_scope=; path=/; max-age=0"; });

  it("waits for a delayed chatter roster before dropping a foreign saved Creator", async () => {
    chatterOnly = true;
    localStorage.setItem(SCOPE_KEY, "model:fy-1");
    let answer!: (response: Response) => void;
    const roster = new Promise<Response>((resolve) => { answer = resolve; });
    const fetch = vi.fn(() => roster);
    vi.stubGlobal("fetch", fetch);
    try {
      render(<Providers><PlatformSync /><Probe /></Providers>);
      await waitFor(() => expect(fetch).toHaveBeenCalledWith("/chatter/me/accounts", expect.anything()));
      expect(probe()).toBe("onlyfans fy-1");
      answer(Response.json([{ account_id: "fy-1", platform: "fansly" }]));
      await waitFor(() => expect(probe()).toBe("onlyfans all"));
      expect(localStorage.getItem(SCOPE_KEY)).toBe("model:fy-1");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each([["fetched", false], ["already cached", true]])("on load (accounts %s), a saved Creator from the other Platform drops to All; the saved scope and the boot cookie keep their value", async (_, cached) => {
    if (cached) client.setQueryData(["accounts", "u1"], { accounts, active_account_id: null });
    window.localStorage.setItem(SCOPE_KEY, "model:fy-1");
    pathname = "/growth/scripts";
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(cookie()).toBe("model"));
    await waitFor(() => expect(probe()).toBe("onlyfans all"));
    expect(window.localStorage.getItem(SCOPE_KEY)).toBe("model:fy-1");
    expect(cookie()).toBe("model");
  });

  it.each([
    ["the selector", () => { fireEvent.click(screen.getByRole("button", { name: /OnlyFans/ })); fireEvent.click(screen.getByRole("menuitemradio", { name: /^Fansly/ })); }],
    ["another tab", () => act(() => {
      window.localStorage.setItem(PLATFORM_KEY, "fansly");
      window.dispatchEvent(new StorageEvent("storage", { key: PLATFORM_KEY, newValue: "fansly" }));
    })],
  ])("on a switch from %s, a Creator from the other Platform drops to All without a write", async (_, pick) => {
    window.localStorage.setItem(SCOPE_KEY, "model:of-1");
    pathname = "/growth/scripts";
    render(<Providers><PlatformSync /><PlatformSwitcher /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    await waitFor(() => expect(probe()).toBe("onlyfans of-1"));
    pick();
    await waitFor(() => expect(probe()).toBe("fansly all"));
    expect(window.localStorage.getItem(SCOPE_KEY)).toBe("model:of-1");
    expect(cookie()).toBe("model");
  });

  it("OnlyFans only: a saved OnlyFans Creator stays on load and nothing is written", async () => {
    accounts = accounts.filter((a) => a.platform !== "fansly");
    window.localStorage.setItem(SCOPE_KEY, "model:of-2");
    pathname = "/of-manager/new-post";
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    try {
      render(<Providers><PlatformSync /><Probe /></Providers>);
      await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
      await act(async () => { await client.refetchQueries({ queryKey: ["accounts"] }); });
      expect(probe()).toBe("onlyfans of-2");
      expect(setItem).not.toHaveBeenCalled();
      expect(cookie()).toBe("model");
    } finally {
      setItem.mockRestore();
    }
  });
});

describe("Sidebar per platform", () => {
  it("swaps to Fansly's page set and back (Fansly Manager on by default)", async () => {
    render(<Providers><Sidebar /></Providers>);
    const nav = () => screen.getByRole("navigation", { name: "Main" });
    expect(within(nav()).getByRole("link", { name: "Dashboard" })).toBeInTheDocument();
    expect(within(nav()).queryByRole("button", { name: "Fansly Manager" })).toBeNull();

    act(() => setPlatform("fansly"));
    expect(within(nav()).queryByRole("link", { name: "Dashboard" })).toBeNull();
    expect(within(nav()).getByRole("button", { name: "Fansly Manager" })).toBeInTheDocument();
    expect(within(nav()).getAllByRole("link").map((l) => l.textContent)).toEqual(expect.arrayContaining(["Scripts", "Messages Pro", "Vault Pro"]));
    expect(within(nav()).getByRole("button", { name: "Creators" })).toBeInTheDocument();

    act(() => setPlatform("onlyfans"));
    expect(within(nav()).getByRole("link", { name: "Dashboard" })).toBeInTheDocument();
  });

  it.each([
    ["unavailable", {}],
    ["from another scope", { ...resolvedSettings, isPlaceholderData: true }],
    ["a failed refetch with cached flags", { ...resolvedSettings, isError: true }],
  ] satisfies [string, typeof settings][])("hides Fansly Manager when settings are %s", (_, value) => {
    settings = value;
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    render(<Providers><Sidebar /></Providers>);
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("button", { name: "Fansly Manager" })).toBeNull();
    expect(within(nav).getByRole("link", { name: "Vault Pro" })).toBeInTheDocument();
  });

  it("a build without the Fansly mirror has no Fansly Manager group", () => {
    vi.stubEnv("NEXT_PUBLIC_MIRRORS_PRESENT", "privacy");
    try {
      window.localStorage.setItem(PLATFORM_KEY, "fansly");
      render(<Providers><Sidebar /></Providers>);
      const nav = screen.getByRole("navigation", { name: "Main" });
      expect(within(nav).queryByRole("button", { name: "Fansly Manager" })).toBeNull();
      expect(within(nav).getAllByRole("link").map((l) => l.textContent)).toEqual(["Scripts", "Messages Pro", "Vault Pro"]);
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it.each([
    ["the section itself", "/fanvue-manager/home"],
    ["a path under it", "/fanvue-manager/home/x"],
  ])("on a Fanvue Manager path, in either stored Platform: the Fanvue Manager group, a divider and the common groups, highlighting %s", (_, path) => {
    pathname = path;
    for (const stored of ["onlyfans", "fansly"] as const) {
      window.localStorage.setItem(PLATFORM_KEY, stored);
      resetPlatformForTests();
      const { unmount } = render(<Providers><Sidebar /></Providers>);
      const nav = screen.getByRole("navigation", { name: "Main" });
      expect(within(nav).getAllByRole("button").map((b) => b.textContent).filter(Boolean)).toEqual(["Fanvue Manager", "Creators", "Employees"]);
      expect(within(nav).getAllByRole("link").map((l) => l.textContent)).toEqual(expect.arrayContaining(["Scripts", "Messages Pro", "Vault Pro"]));
      const home = within(nav).getByRole("link", { name: "Home" });
      expect(home).toHaveAttribute("href", "/fanvue-manager/home");
      expect(home).toHaveAttribute("aria-current", "page");
      expect(home).toHaveAttribute("data-oi-control", "nav#/home");
      expect(within(nav).queryByRole("link", { name: "Dashboard" })).toBeNull();
      expect(within(nav).queryByRole("button", { name: "Fansly Manager" })).toBeNull();
      unmount();
    }
  });

  it("with fanvue_manager off, a Fanvue Manager path draws no Fanvue entry", () => {
    settings = { data: { flags: { ...resolvedSettings.data.flags, fanvue_manager: false } } };
    pathname = "/fanvue-manager/home";
    render(<Providers><Sidebar /></Providers>);
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("button", { name: "Fanvue Manager" })).toBeNull();
    expect(within(nav).getByRole("button", { name: "Creators" })).toBeInTheDocument();
  });

  it.each([
    ["expanded", false, "link"],
    ["rail", true, "menuitem"],
  ] as const)("%s: LoyalFans Manager links keep ?creator= on LoyalFans pages, common links do not", (_, collapsed, role) => {
    settings = { data: { flags: { ...resolvedSettings.data.flags, loyalfans_manager: true } } };
    pathname = "/loyalfans-manager/home";
    search = "creator=lf-b";
    act(() => setPlatform("loyalfans"));
    render(<Providers><Sidebar collapsed={collapsed} /></Providers>);
    if (collapsed) fireEvent.click(screen.getByRole("button", { name: "LoyalFans Manager" }));
    expect(screen.getByRole(role, { name: "Messages" })).toHaveAttribute("href", "/loyalfans-manager/messages?creator=lf-b");
    expect(document.querySelectorAll('a[href*="creator="]:not([href^="/loyalfans-manager/"])')).toHaveLength(0);
  });

  describe("carries the open Fanvue Creator", () => {
    beforeEach(() => {
      pathname = "/fanvue-manager/home";
      search = "creator=fv-b";
    });

    it("expanded: every Manager link keeps ?creator=, and a query-only replace updates the hrefs on the next render", () => {
      const { rerender } = render(<Providers><Sidebar /></Providers>);
      const nav = screen.getByRole("navigation", { name: "Main" });
      expect(within(nav).getByRole("link", { name: "Home" })).toHaveAttribute("href", "/fanvue-manager/home?creator=fv-b");
      const hub = () => within(nav).getByRole("link", { name: "My Automations" });
      expect(hub()).toHaveAttribute("href", "/fanvue-manager/automations?creator=fv-b");
      search = "creator=fv-a";
      rerender(<Providers><Sidebar /></Providers>);
      expect(hub()).toHaveAttribute("href", "/fanvue-manager/automations?creator=fv-a");
    });

    it("rail: the group menu items keep ?creator=", () => {
      render(<Providers><Sidebar collapsed /></Providers>);
      fireEvent.click(screen.getByRole("button", { name: "Fanvue Manager" }));
      expect(screen.getByRole("menuitem", { name: "My Automations" })).toHaveAttribute("href", "/fanvue-manager/automations?creator=fv-b");
      expect(screen.getByRole("menuitem", { name: "Vault" })).toHaveAttribute("href", "/fanvue-manager/vault?creator=fv-b");
    });

    it.each([
      ...(["expanded", "rail"] as const).flatMap((layout) => (["Create", "My AI"] as const).flatMap((label) =>
        (["click", "Enter", "Space"] as const).map((how) => [layout, label, how] as const))),
    ])("%s: greyed %s carries its reason as description and %s shows the note without navigating", (layout, label, how) => {
      render(<Providers><Sidebar collapsed={layout === "rail"} /></Providers>);
      if (layout === "rail") fireEvent.click(screen.getByRole("button", { name: "Fanvue Manager" }));
      const el = layout === "rail" ? screen.getByRole("menuitem", { name: label }) : screen.getByRole("link", { name: label });
      expect(el.getAttribute("data-oi-reason")).toMatch(label === "Create" ? /^not wired: read-only for now$/ : /^platform_lacks:my_ai; /);
      const reason = el.getAttribute("title") ?? "";
      expect(reason).toMatch(label === "Create" ? /^Read-only for now$/ : /^Fanvue's official API doesn't offer this · /);
      expect(el).toHaveAttribute("aria-disabled", "true");
      expect(el).toHaveAccessibleDescription(reason);
      expect(screen.queryByRole("status")).toBeNull();
      const went = how === "click" ? fireEvent.click(el) : fireEvent.keyDown(el, { key: how === "Enter" ? "Enter" : " " });
      expect(went).toBe(false);
      expect(screen.getByRole("status")).toHaveTextContent(label === "Create" ? /^Read-only for now$/ : /^Fanvue's official API doesn't offer this · /);
      expect(push).not.toHaveBeenCalled();
      if (layout === "rail") expect(screen.getByRole("menu", { name: "Fanvue Manager" })).toBeInTheDocument();
    });

    it("off a Manager path, nothing is carried", () => {
      pathname = "/growth/scripts";
      render(<Providers><Sidebar /></Providers>);
      expect(screen.getByRole("link", { name: "Scripts" })).toHaveAttribute("href", "/growth/scripts");
    });
  });

  it("privacy.com.br draws the built pages and Full AI Chat; opening one keeps privacy.com.br", async () => {
    window.localStorage.setItem(PLATFORM_KEY, "privacy");
    pathname = "/full-ai-chatter";
    render(<Providers><PlatformSync /><Sidebar /><Probe /></Providers>);
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getAllByRole("link").map((l) => l.textContent)).toEqual(expect.arrayContaining(["Scripts", "Messages Pro", "Vault Pro", "Full AI Chat"]));
    expect(within(nav).getByRole("link", { name: "Full AI Chat" })).toHaveAttribute("aria-current", "page");
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    expect(probe()).toBe("privacy all");
  });

  it("scrolls the active entry into view, so one at the bottom of a long list is not cut off", () => {
    const scroll = vi.fn();
    const orig = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = scroll;
    try {
      pathname = "/employees/shifts";
      render(<Providers><Sidebar /></Providers>);
      expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
      expect(scroll.mock.contexts.at(-1)).toBe(screen.getByRole("link", { name: "Shift schedule" }));
    } finally {
      Element.prototype.scrollIntoView = orig;
    }
  });

  it("the rail swaps too", () => {
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    render(<Providers><Sidebar collapsed /></Providers>);
    expect(screen.getByRole("button", { name: "Platform: Fansly" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fansly Manager" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Vault Pro" })).toBeInTheDocument();
  });
});

describe.each(["/growth/auto-mass"])("PlatformSync on %s opened for a Creator", (page) => {
  beforeEach(() => {
    accounts = [...accounts, { id: "fv-a", platform: "fanvue", has_session: true }, { id: "new-1", platform: "newsite", has_session: true }];
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    window.localStorage.setItem("chatterly:scope", "model:fy-1");
    pathname = page;
  });
  const settle = async () => {
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    await act(async () => { await client.refetchQueries({ queryKey: ["accounts"] }); });
  };

  it.each([["Fanvue", "fv-a"], ["Fansly", "fy-1"], ["unregistered platform's", "new-1"]])("from Fansly with a scoped Creator, a %s ?creator= keeps the Platform and the scope", async (_, id) => {
    search = `creator=${id}`;
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await settle();
    expect(probe()).toBe("fansly fy-1");
    expect(window.localStorage.getItem(PLATFORM_KEY)).toBe("fansly");
    expect(push).not.toHaveBeenCalled();
  });

  it.each([
    ["no ?creator=", ""],
    ["an OnlyFans ?creator=", "creator=of-1"],
    ["an unknown ?creator=", "creator=nobody"],
  ])("with %s the page still switches to OnlyFans", async (_, q) => {
    search = q;
    render(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(probe()).toBe("onlyfans all"));
  });

  it.each([["an OnlyFans ?creator=", "creator=of-1"], ["no ?creator=", ""]])("a query-only navigation from a Fanvue ?creator= to %s switches to OnlyFans", async (_, q) => {
    search = "creator=fv-a";
    const { rerender } = render(<Providers><PlatformSync /><Probe /></Providers>);
    await settle();
    expect(probe()).toBe("fansly fy-1");
    search = q;
    rerender(<Providers><PlatformSync /><Probe /></Providers>);
    await waitFor(() => expect(probe()).toBe("onlyfans all"));
  });
});

it("PlatformSync keeps privacy.com.br on /growth/auto-mass opened for a privacy.com.br Creator", async () => {
  accounts = [...accounts, { id: "pv-a", platform: "privacy", has_session: true }];
  window.localStorage.setItem(PLATFORM_KEY, "privacy");
  pathname = "/growth/auto-mass";
  search = "creator=pv-a";
  render(<Providers><PlatformSync /><Probe /></Providers>);
  await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
  await act(async () => { await client.refetchQueries({ queryKey: ["accounts"] }); });
  expect(probe()).toBe("privacy all");
});

describe("PlatformGate", () => {
  it("a page only one platform shows switches the shell to it", async () => {
    pathname = "/fansly-manager/lists";
    render(<Providers><PlatformSync /><PlatformGate /><Probe /></Providers>);
    await waitFor(() => expect(probe()).toBe("fansly all"));
  });

  it("does not undo a switch made on a shared page", async () => {
    pathname = "/growth/scripts";
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    render(<Providers><PlatformSync /><PlatformGate /><Probe /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    expect(probe()).toBe("fansly all");
  });

  it("Fansly mode with no live Fansly session prompts the Fansly login, which opens the Fansly paste step", async () => {
    accounts = [{ id: "fy-1", platform: "fansly", has_session: true, session_dead_at: "2026-10-01T00:00:00Z" }];
    pathname = "/growth/scripts";
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    render(<Providers><PlatformGate /></Providers>);
    const d = await screen.findByRole("dialog", { name: "Fansly Login" });
    expect(d).toHaveTextContent("Please login Fansly");
    fireEvent.click(within(d).getByRole("button", { name: "Log in" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Fansly paste session" })).toBeInTheDocument();
  });

  const ADD_CREATOR = "@/components/setup/AddCreatorModal";
  afterEach(() => {
    vi.doUnmock(ADD_CREATOR);
  });
  const AddCreatorStandIn = () => <p>Link Fansly account</p>;
  async function holdAddCreator() {
    let release!: () => void;
    let fail!: () => void;
    const gate = new Promise<void>((res, rej) => {
      release = res;
      fail = () => rej(new Error("chunk load failed"));
    });
    gate.catch(() => {});
    vi.doMock(ADD_CREATOR, async () => {
      await gate;
      return { default: AddCreatorStandIn };
    });
    await vi.importActual(ADD_CREATOR);
    return { release, fail };
  }
  const settle = async () => {
    await act(async () => {
      await import(ADD_CREATOR).catch(() => {});
    });
    await act(() => new Promise((r) => setTimeout(r, 0)));
  };
  const fanslyPrompt = () => {
    accounts = [];
    pathname = "/growth/scripts";
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
  };

  it("Log in, then Cancel before the flow has loaded: the late load opens nothing", async () => {
    const chunk = await holdAddCreator();
    fanslyPrompt();
    render(<Providers><PlatformGate /></Providers>);
    const d = await screen.findByRole("dialog", { name: "Fansly Login" });
    fireEvent.click(within(d).getByRole("button", { name: "Log in" }));
    fireEvent.click(within(d).getByRole("button", { name: "Cancel" }));
    chunk.release();
    await settle();
    expect(screen.queryByText("Link Fansly account")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("a failed preload is silent: the prompt shows no error before a Log in", async () => {
    const chunk = await holdAddCreator();
    fanslyPrompt();
    render(<Providers><PlatformGate /></Providers>);
    await screen.findByRole("dialog", { name: "Fansly Login" });
    chunk.fail();
    await settle();
    await expect(import(ADD_CREATOR)).rejects.toHaveProperty("cause.message", "chunk load failed");
    expect(screen.getByRole("dialog", { name: "Fansly Login" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("Log in, then Cancel, then the load fails: the next Fansly page's prompt shows no error", async () => {
    const chunk = await holdAddCreator();
    fanslyPrompt();
    const { rerender } = render(<Providers><PlatformGate /></Providers>);
    const d = await screen.findByRole("dialog", { name: "Fansly Login" });
    fireEvent.click(within(d).getByRole("button", { name: "Log in" }));
    fireEvent.click(within(d).getByRole("button", { name: "Cancel" }));
    chunk.fail();
    await settle();
    await expect(import(ADD_CREATOR)).rejects.toHaveProperty("cause.message", "chunk load failed");
    pathname = "/growth/vault-pro";
    rerender(<Providers><PlatformGate /></Providers>);
    expect(await screen.findByRole("dialog", { name: "Fansly Login" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("a failed load drops the Log in: the prompt stays, a later load opens nothing unasked, and Log in retries", async () => {
    let chunk = await holdAddCreator();
    fanslyPrompt();
    const { rerender } = render(<Providers><PlatformGate /></Providers>);
    const d = await screen.findByRole("dialog", { name: "Fansly Login" });
    fireEvent.click(within(d).getByRole("button", { name: "Log in" }));
    chunk.fail();
    await settle();
    expect(screen.getByRole("dialog", { name: "Fansly Login" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(LOAD_FAILED_LINE);
    expect(screen.queryByText("Link Fansly account")).toBeNull();

    chunk = await holdAddCreator();
    pathname = "/creators";
    rerender(<Providers><PlatformGate /></Providers>);
    pathname = "/growth/scripts";
    rerender(<Providers><PlatformGate /></Providers>);
    chunk.release();
    await settle();
    expect(screen.queryByText("Link Fansly account")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    fireEvent.click(within(screen.getByRole("dialog", { name: "Fansly Login" })).getByRole("button", { name: "Log in" }));
    expect(await screen.findByText("Link Fansly account")).toBeInTheDocument();
  });

  it("Cancel hides the prompt on this page", async () => {
    accounts = [];
    pathname = "/fansly-manager/lists";
    render(<Providers><PlatformSync /><PlatformGate /></Providers>);
    const d = await screen.findByRole("dialog", { name: "Fansly Login" });
    fireEvent.click(within(d).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("no prompt with a live Fansly session, in OnlyFans mode, or on a common page", async () => {
    window.localStorage.setItem(PLATFORM_KEY, "fansly");
    pathname = "/growth/scripts";
    const { unmount } = render(<Providers><PlatformGate /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/accounts"));
    expect(screen.queryByRole("dialog")).toBeNull();
    unmount();

    accounts = [];
    client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    pathname = "/creators";
    render(<Providers><PlatformGate /></Providers>);
    await waitFor(() => expect(relayGet).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog")).toBeNull();
    act(() => setPlatform("onlyfans"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
