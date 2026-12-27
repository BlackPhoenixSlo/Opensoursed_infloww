import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { swipeRuntimeMod } from "@/hooks/useSwipe";
import { mobileDrawerMod } from "@/components/shell/shellChunks";

beforeAll(() => swipeRuntimeMod.preload());

let pathname = "/";
let onlyfansUnread = 0;
vi.mock("next/navigation", () => ({ usePathname: () => pathname, useSearchParams: () => new URLSearchParams() }));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { username: "owner" }, logout: vi.fn() }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: null, logout: vi.fn() }) }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null, clear: vi.fn() }) }));
vi.mock("@/components/NotificationBell", () => ({ NotificationBell: () => null }));
vi.mock("@/components/AgencyNotifications", () => ({ useAgencyUnread: () => null, useAgencyPinned: () => [], pinnedName: () => "", AgencyFeed: () => null }));
vi.mock("@/components/agencyNotificationsQuery", () => ({ useAgencyUnread: () => null, useAgencyPinned: () => [], pinnedName: () => "", consentFixHref: () => null }));
vi.mock("@/components/ErrorBadge", () => ({ ErrorBadge: () => null }));
vi.mock("@/components/shifts/ClockButton", () => ({ default: () => null }));
vi.mock("@/components/shifts/ClockHeartbeat", () => ({
  ClockHeartbeat: () => <span data-testid="clock-heartbeat" />,
}));
vi.mock("@/lib/appliedSettings", () => ({
  useAppliedSettings: () => ({ data: undefined }),
  useAppliedSettingsAfterMount: () => ({ settings: undefined, failed: false }),
  useAgencyTimeZone: () => Intl.DateTimeFormat().resolvedOptions().timeZone,
}));
vi.mock("@/components/shell/PlatformSwitcher", () => ({
  default: () => null,
  usePlatformUnread: () => ({ onlyfans: { count: onlyfansUnread }, fansly: { count: 0 } }),
}));
vi.mock("@/components/shell/PlatformGate", () => ({ default: () => null, PlatformSync: () => null }));

import BootSkeleton from "@/components/shell/BootSkeleton";
import AppShell, { fullAppShell } from "@/components/shell/AppShell";
import * as nav from "@/lib/nav";
import { useContext } from "react";
import { AllPlatformsContext } from "@/lib/platform";
import { settled } from "@/test-utils";

beforeAll(async () => { await fullAppShell.preload(); await mobileDrawerMod.preload(); });

beforeEach(() => {
  pathname = "/";
  onlyfansUnread = 0;
  window.matchMedia = vi.fn().mockReturnValue({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }) as unknown as typeof window.matchMedia;
});

const toggle = () => screen.getByRole("button", { name: "Toggle sidebar", hidden: true });

describe("AppShell drawer below lg", () => {
  it("opens from the top bar toggle, closes on Escape and hands focus back to the toggle", async () => {
    render(<AppShell>page</AppShell>);
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    expect(toggle()).toHaveAttribute("aria-controls", "app-sidebar-drawer");

    toggle().focus();
    fireEvent.click(toggle());
    const dialog = await screen.findByRole("dialog", { name: "Menu" });
    expect(dialog).toHaveAttribute("id", "app-sidebar-drawer");
    expect(toggle()).toHaveAttribute("aria-expanded", "true");

    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(toggle());
  });

  it.each(["/", "/fanvue-manager/messages"])("on %s the phone drawer starts closed", (path) => {
    pathname = path;
    render(<AppShell>page</AppShell>);
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes on a swipe left on the drawer or its backdrop, not on a swipe right", async () => {
    const width = vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(160);
    render(<AppShell>page</AppShell>);
    const pt = (x: number) => ({ clientX: x, clientY: 300 });
    const swipe = (el: Element, x0: number, x1: number) => {
      fireEvent.touchStart(el, { touches: [pt(x0)], changedTouches: [pt(x0)] });
      fireEvent.touchMove(el, { touches: [pt(x1)], changedTouches: [pt(x1)] });
      fireEvent.touchEnd(el, { touches: [], changedTouches: [pt(x1)] });
    };
    fireEvent.click(toggle());
    const dialog = await screen.findByRole("dialog", { name: "Menu" });
    swipe(dialog, 100, 250);
    await settled();
    expect(screen.getByRole("dialog", { name: "Menu" })).toBeInTheDocument();
    swipe(dialog, 250, 100);
    await settled();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(toggle()).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(toggle());
    swipe(document.querySelector("[data-state='open'].fixed.inset-0")!, 350, 200);
    await settled();
    expect(screen.queryByRole("dialog")).toBeNull();
    width.mockRestore();
  });

  it("opens on a swipe right from mid-screen; not from the OS edge zone, a scroll, a field, or over a dialog", async () => {
    render(<AppShell><input aria-label="field" /></AppShell>);
    const swipe = (el: Element, x0: number, x1: number, y1 = 300) => {
      fireEvent.touchStart(el, { touches: [{ clientX: x0, clientY: 300 }], changedTouches: [{ clientX: x0, clientY: 300 }] });
      fireEvent.touchMove(el, { touches: [{ clientX: x1, clientY: y1 }], changedTouches: [{ clientX: x1, clientY: y1 }] });
      fireEvent.touchEnd(el, { touches: [], changedTouches: [{ clientX: x1, clientY: y1 }] });
    };
    const page = main();
    swipe(page, 10, 200);
    swipe(page, 150, 160, 600);
    swipe(screen.getByLabelText("field"), 150, 300);
    const modal = document.createElement("div");
    modal.setAttribute("role", "dialog");
    document.body.appendChild(modal);
    swipe(page, 150, 300);
    modal.remove();
    expect(screen.queryByRole("dialog")).toBeNull();

    swipe(page, 150, 300);
    expect(await screen.findByRole("dialog", { name: "Menu" })).toBeInTheDocument();
    expect(toggle()).toHaveAttribute("aria-expanded", "true");
  });

  it("closes when the route changes", async () => {
    const { rerender } = render(<AppShell>page</AppShell>);
    fireEvent.click(toggle());
    expect(await screen.findByRole("dialog", { name: "Menu" })).toBeInTheDocument();

    pathname = "/analytics/fan-reports";
    act(() => rerender(<AppShell>page</AppShell>));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("opens without forcing getComputedStyle layout reads or injecting scroll-lock styles", async () => {
    const gcs = vi.spyOn(window, "getComputedStyle");
    try {
      render(<AppShell>page</AppShell>);
      const btn = toggle();
      fireEvent.click(btn);
      await screen.findByRole("dialog", { name: "Menu" });
      fireEvent.keyDown(document.getElementById("app-sidebar-drawer")!, { key: "Escape" });
      gcs.mockClear();
      fireEvent.click(btn);
      const drawer = document.getElementById("app-sidebar-drawer");
      expect(drawer).not.toBeNull();
      expect(gcs).not.toHaveBeenCalled();
      expect(document.head.querySelector("style")).toBeNull();
      expect(drawer).toHaveClass("touch-none", "overflow-y-auto");
      const backdrop = document.querySelector<HTMLElement>('[data-track="dialog-backdrop"]');
      expect(backdrop).not.toBeNull();
      expect(backdrop).toHaveClass("touch-none");
      expect(document.querySelector("main")).toHaveAttribute("inert");
      fireEvent.keyDown(drawer!, { key: "Escape" });
      expect(document.querySelector("main")).not.toHaveAttribute("inert");
    } finally {
      gcs.mockRestore();
    }
  });

  it("a wheel over the open drawer's backdrop does not scroll the page; the drawer's nav keeps its scroll", async () => {
    render(<AppShell>page</AppShell>);
    fireEvent.click(toggle());
    const dialog = await screen.findByRole("dialog", { name: "Menu" });
    const backdrop = document.querySelector<HTMLElement>('[data-track="dialog-backdrop"]')!;
    const wheel = new WheelEvent("wheel", { deltaY: 100, bubbles: true, cancelable: true });
    backdrop.dispatchEvent(wheel);
    expect(wheel.defaultPrevented).toBe(true);
    expect(dialog.querySelector("nav")).toHaveClass("overscroll-contain");
  });

  it("leaves the page usable while the drawer chunk has not landed", () => {
    const current = vi.spyOn(mobileDrawerMod, "current", "get").mockReturnValue(undefined);
    const preload = vi.spyOn(mobileDrawerMod, "preload").mockReturnValue(new Promise(() => {}));
    try {
      render(<AppShell>page</AppShell>);
      fireEvent.click(toggle());
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(document.querySelector("main")).not.toHaveAttribute("inert");
    } finally {
      current.mockRestore();
      preload.mockRestore();
    }
  });
});

const desktop = () => {
  window.matchMedia = vi.fn().mockReturnValue({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }) as unknown as typeof window.matchMedia;
};

const main = () => document.querySelector("main")!;

describe("AppShell swipe to open, off a phone", () => {
  it("no swipe opens the drawer at desktop width or on Messages Pro", () => {
    const swipe = () => {
      fireEvent.touchStart(main(), { touches: [{ clientX: 150, clientY: 300 }], changedTouches: [{ clientX: 150, clientY: 300 }] });
      fireEvent.touchMove(main(), { touches: [{ clientX: 300, clientY: 300 }], changedTouches: [{ clientX: 300, clientY: 300 }] });
      fireEvent.touchEnd(main(), { touches: [], changedTouches: [{ clientX: 300, clientY: 300 }] });
    };
    pathname = "/messages-pro";
    const { unmount } = render(<AppShell>page</AppShell>);
    swipe();
    expect(screen.queryByRole("dialog")).toBeNull();
    unmount();

    pathname = "/";
    desktop();
    render(<AppShell>page</AppShell>);
    swipe();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("AppShell on Messages Pro: a window of its own (ADR-0002)", () => {
  for (const [width, setWidth] of [["desktop", desktop], ["phone", () => {}]] as const) {
    for (const path of ["/messages-pro", "/messages-pro/acc1/123"]) {
      it(`on ${path} at ${width} width only the page renders: no Top bar, sidebar or toggle, and --shell-top is 0`, () => {
        setWidth();
        pathname = path;
        const { container } = render(<AppShell>page</AppShell>);
        expect(screen.queryByRole("banner")).toBeNull();
        expect(container.querySelector("#app-sidebar")).toBeNull();
        expect(screen.queryByRole("button", { name: "Toggle sidebar" })).toBeNull();
        expect(main().style.getPropertyValue("--shell-top")).toBe("calc(0px + var(--shadow-h, 0px) + var(--impersonate-h, 0px))");
        expect(main()).toHaveTextContent("page");
        expect(screen.getByTestId("clock-heartbeat")).toBeInTheDocument();
      });
    }
  }

  it("the sidebar's Messages Pro row and rail icon open the one named Messages Pro window, and this page stays put", () => {
    desktop();
    const popup = { location: { pathname: "blank", search: "", href: "about:blank" }, focus: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    const { container } = render(<AppShell>page</AppShell>);
    const sidebar = container.querySelector("#app-sidebar") as HTMLElement;
    expect(sidebar.querySelector('a[aria-label="Open Messages Pro in a new tab"]')).toBeNull();
    const row = [...sidebar.querySelectorAll("a")].find((a) => a.textContent === "Messages Pro")!;
    expect(row).toHaveAttribute("href", "/messages-pro");

    fireEvent.click(row);
    expect(open).toHaveBeenCalledWith("", "messages-pro", expect.stringContaining("popup"));
    expect(popup.location.href).toBe("/messages-pro");
    expect(popup.focus).toHaveBeenCalled();
    expect(screen.getByRole("banner")).toBeInTheDocument();

    popup.location = { pathname: "/messages-pro/acc1/123", search: "", href: "kept" };
    fireEvent.click(row);
    expect(open).toHaveBeenCalledTimes(2);
    expect(popup.location.href).toBe("kept");

    fireEvent.click(toggle());
    fireEvent.click(sidebar.querySelector('a[aria-label="Messages Pro"]')!);
    expect(open).toHaveBeenCalledTimes(3);
    expect(popup.location.href).toBe("kept");
    open.mockRestore();
  });

  it("the Messages Pro row carries the platform's unread chip, none at 0", () => {
    desktop();
    onlyfansUnread = 3;
    const { container, unmount } = render(<AppShell>page</AppShell>);
    expect(container.querySelector('#app-sidebar [aria-label="3 unread"]')).toHaveTextContent("3");
    unmount();
    onlyfansUnread = 0;
    const again = render(<AppShell>page</AppShell>);
    expect(again.container.querySelector('#app-sidebar [aria-label$=" unread"]')).toBeNull();
  });

  it("the Messages Pro row has a button opening one more window", () => {
    desktop();
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    render(<AppShell>page</AppShell>);
    const extra = screen.getByRole("button", { name: "Open another Messages Pro window" });
    expect(extra.closest("a")).toBeNull();
    fireEvent.click(extra);
    expect(open).toHaveBeenCalledWith("/messages-pro", "_blank", expect.stringContaining("popup"));
    open.mockRestore();
  });

  describe("in the phone apps (Capacitor)", () => {
    beforeEach(() => {
      window.Capacitor = { isNativePlatform: () => true, getPlatform: () => "ios", Plugins: {} };
    });
    afterEach(() => {
      delete window.Capacitor;
    });

    it("Messages Pro is a page inside the shell: top bar and menu toggle stay, so the drawer is the way back", () => {
      pathname = "/messages-pro";
      render(<AppShell>page</AppShell>);
      expect(screen.getByRole("banner")).toBeInTheDocument();
      expect(toggle()).toBeInTheDocument();
      expect(main()).toHaveTextContent("page");
      expect(main().classList.contains("messages-pro-viewport")).toBe(false);
    });

    it("changes all-platform scope without remounting shell content", () => {
      pathname = "/messages-pro";
      function PlatformScope() {
        return <span data-testid="platform-scope">{String(useContext(AllPlatformsContext))}</span>;
      }
      const { rerender } = render(<AppShell><PlatformScope /></AppShell>);
      const scope = screen.getByTestId("platform-scope");
      expect(scope).toHaveTextContent("true");
      pathname = "/creators";
      rerender(<AppShell><PlatformScope /></AppShell>);
      expect(screen.getByTestId("platform-scope")).toBe(scope);
      expect(scope).toHaveTextContent("false");
    });

    it("boots Messages Pro inside the shell", () => {
      const { container } = render(<BootSkeleton pathname="/messages-pro" />);
      expect(container.querySelector("[data-boot-skeleton]")).toHaveAttribute("data-boot-skeleton", "page");
    });

    it("the Messages Pro row navigates in place and offers no extra window", async () => {
      const open = vi.spyOn(window, "open").mockReturnValue(null);
      render(<AppShell>page</AppShell>);
      fireEvent.click(toggle());
      const drawer = await screen.findByRole("dialog", { name: "Menu" });
      const row = [...drawer.querySelectorAll("a")].find((a) => a.textContent === "Messages Pro")!;
      expect(fireEvent.click(row)).toBe(true);
      expect(open).not.toHaveBeenCalled();
      expect(screen.queryByRole("button", { name: "Open another Messages Pro window" })).toBeNull();
      open.mockRestore();
    });
  });

  describe("in the desktop app's main window (no opener, not named messages-pro)", () => {
    const realLocation = window.location;
    const replace = vi.fn();
    const popup = { location: { pathname: "blank", search: "", href: "about:blank" }, focus: vi.fn() };
    let open: ReturnType<typeof vi.spyOn>;
    const at = (path: string, search = "") => {
      pathname = path;
      Object.defineProperty(window, "location", { configurable: true, value: { ...realLocation, search, replace } });
    };
    beforeEach(() => {
      replace.mockClear();
      popup.location.href = "about:blank";
      open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
      window.fasttShell = { isDesktop: true };
    });
    afterEach(() => {
      open.mockRestore();
      delete window.fasttShell;
      window.name = "";
      Object.defineProperty(window, "location", { configurable: true, value: realLocation });
    });

    it("Messages Pro (the shell's old /inbox start, a restored route) goes to the Dashboard and opens no window", () => {
      at("/messages-pro");
      render(<AppShell>page</AppShell>);
      expect(replace).toHaveBeenCalledWith("/");
      expect(open).not.toHaveBeenCalled();
    });

    it("a Deep link (a notification, an app link) opens in the Messages Pro window, then the Dashboard loads", () => {
      at("/messages-pro/acc1/123", "?x=1");
      render(<AppShell>page</AppShell>);
      expect(open).toHaveBeenCalledWith("", "messages-pro", expect.stringContaining("popup"));
      expect(popup.location.href).toBe("/messages-pro/acc1/123?x=1");
      expect(replace).toHaveBeenCalledWith("/");
    });

    it("the Messages Pro window itself, and Messages Pro on the web, stay put", () => {
      at("/messages-pro/acc1/123");
      window.name = "messages-pro";
      const { unmount } = render(<AppShell>page</AppShell>);
      unmount();
      window.name = "";
      delete window.fasttShell;
      render(<AppShell>page</AppShell>);
      expect(replace).not.toHaveBeenCalled();
      expect(open).not.toHaveBeenCalled();
    });
  });

  // The error triage badge beside the pill (ErrorBadge, mocked here) has its own test.
  it("the top bar keeps the Inflowwww wordmark, shows the Operational pill, and the content sits in the rounded panel", () => {
    desktop();
    render(<AppShell>page</AppShell>);
    expect(screen.getByRole("link", { name: "Inflowwww" })).toHaveAttribute("href", "/");
    expect(screen.getByText("Operational")).toBeInTheDocument();
    expect(main()).toHaveClass("bg-bg", "rounded-tl-2xl", "overflow-clip");
  });

  it("on / the toggle still collapses the docked sidebar", () => {
    desktop();
    const { container } = render(<AppShell>page</AppShell>);
    expect(container.querySelector("#app-sidebar")).toHaveClass("lg:flex");
    expect(toggle()).toHaveAttribute("aria-controls", "app-sidebar");
    expect(toggle()).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(toggle());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    const rail = container.querySelector("#app-sidebar") as HTMLElement;
    expect(rail).toHaveClass("lg:flex", "w-[60px]");
    expect(rail.querySelector('a[aria-label="Dashboard"]')).not.toBeNull();
    expect(rail.textContent).not.toContain("Dashboard");
  });

  it("opens one sidebar group at a time: opening one closes the open one (owner decision)", () => {
    desktop();
    pathname = "/analytics/creator-reports";
    render(<AppShell>page</AppShell>);
    const group = (name: string) => screen.getByRole("button", { name });
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "true");
    expect(group("Growth")).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(group("Growth"));
    expect(group("Growth")).toHaveAttribute("aria-expanded", "true");
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(group("My Automations"));
    expect(group("My Automations")).toHaveAttribute("aria-expanded", "true");
    expect(group("Growth")).toHaveAttribute("aria-expanded", "false");
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");
    // Full AI Chat and Welcome chat are My Automations links; the My AI Chatter group and AI rules are not drawn (owner 11-15).
    expect(screen.getByRole("link", { name: "Full AI Chat" })).toHaveAttribute("href", "/full-ai-chatter");
    expect(screen.getByRole("link", { name: "Welcome chat" })).toHaveAttribute("href", "/growth/get-to-know-fans");
    expect(screen.queryByRole("button", { name: "My AI Chatter" })).toBeNull();
    for (const name of ["Auto-reply", "AI rules"]) expect(screen.queryByRole("link", { name })).toBeNull();

    fireEvent.click(group("My Automations"));
    expect(group("My Automations")).toHaveAttribute("aria-expanded", "false");
    expect(group("Growth")).toHaveAttribute("aria-expanded", "false");
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");
  });

  it("navigation opens the new page's group and closes the rest", () => {
    desktop();
    pathname = "/analytics/creator-reports";
    const { rerender } = render(<AppShell>page</AppShell>);
    const group = (name: string) => screen.getByRole("button", { name });
    fireEvent.click(group("Analytics"));
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");

    pathname = "/analytics/fan-reports";
    act(() => rerender(<AppShell>page</AppShell>));
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(group("Growth"));
    pathname = "/growth/auto-mass";
    act(() => rerender(<AppShell>page</AppShell>));
    expect(group("My Automations")).toHaveAttribute("aria-expanded", "true");
    expect(group("Growth")).toHaveAttribute("aria-expanded", "false");
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");
  });

  it("a group click holds only until the next navigation, also on the way back", () => {
    desktop();
    pathname = "/analytics/creator-reports";
    const { rerender } = render(<AppShell>page</AppShell>);
    const group = (name: string) => screen.getByRole("button", { name });
    fireEvent.click(group("Growth"));
    expect(group("Growth")).toHaveAttribute("aria-expanded", "true");
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");

    pathname = "/growth/auto-mass";
    act(() => rerender(<AppShell>page</AppShell>));
    pathname = "/analytics/creator-reports";
    act(() => rerender(<AppShell>page</AppShell>));
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "true");
    expect(group("Growth")).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(group("Analytics"));
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "false");
    pathname = "/growth/auto-mass";
    act(() => rerender(<AppShell>page</AppShell>));
    pathname = "/analytics/creator-reports";
    act(() => rerender(<AppShell>page</AppShell>));
    expect(group("Analytics")).toHaveAttribute("aria-expanded", "true");
  });
});

describe("AppShell on OF Manager from lg up: Infloww's icon rail", () => {
  it("docks the sidebar as the 60px rail; the toggle still expands it", () => {
    desktop();
    pathname = "/of-manager/home";
    const { container } = render(<AppShell>page</AppShell>);
    const rail = container.querySelector("#app-sidebar")!;
    expect(rail).toHaveClass("lg:flex", "w-[60px]");
    expect(rail).not.toHaveTextContent("Dashboard");
    expect(rail).not.toHaveTextContent(/Version/);
    expect(screen.getByRole("link", { name: "Dashboard" })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
    expect(toggle()).not.toBeDisabled();
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle());
    expect(rail).toHaveClass("w-64");
    expect(rail).toHaveTextContent("Dashboard");
    expect(toggle()).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(toggle());
    expect(rail).toHaveClass("w-[60px]");
  });

  it("opens a group's pages in a flyout on hover, marks the current one, and closes on Escape", () => {
    vi.useFakeTimers();
    try {
      desktop();
      pathname = "/of-manager/home";
      render(<AppShell>page</AppShell>);
      const group = screen.getByRole("button", { name: "OF Manager" });
      expect(group).toHaveAttribute("aria-expanded", "false");

      fireEvent.mouseEnter(group);
      act(() => vi.advanceTimersByTime(100));
      const flyout = screen.getByRole("menu", { name: "OF Manager" });
      expect(group).toHaveAttribute("aria-expanded", "true");
      expect(screen.getByRole("menuitem", { name: "Home" })).toHaveAttribute("aria-current", "page");
      expect(screen.getByRole("menuitem", { name: "Vault" })).toHaveAttribute("href", "/of-manager/vault");

      fireEvent.keyDown(flyout, { key: "Escape" });
      expect(screen.queryByRole("menu")).toBeNull();

      fireEvent.click(group);
      expect(screen.getByRole("menu")).toBeInTheDocument();
      fireEvent.mouseLeave(group);
      act(() => vi.advanceTimersByTime(100));
      expect(screen.queryByRole("menu")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("dismisses a click-opened RailGroup flyout on outside pointerdown without closing on inside pointerdown", () => {
    desktop();
    pathname = "/of-manager/home";
    render(<AppShell>page</AppShell>);
    const group = screen.getByRole("button", { name: "OF Manager" });
    fireEvent.click(group);
    const menu = screen.getByRole("menu", { name: "OF Manager" });
    fireEvent.pointerDown(screen.getByRole("menuitem", { name: "Vault" }));
    expect(menu).toBeInTheDocument();
    fireEvent.pointerDown(main());
    expect(screen.queryByRole("menu", { name: "OF Manager" })).toBeNull();
  });

  it("opens a single-option flyout on hover for standalone rail links (e.g. Vault Pro) without a native title tooltip", () => {
    vi.useFakeTimers();
    try {
      desktop();
      pathname = "/of-manager/home";
      render(<AppShell>page</AppShell>);
      const vault = screen.getByRole("link", { name: "Vault Pro" });
      expect(vault).not.toHaveAttribute("title");

      fireEvent.mouseEnter(vault);
      act(() => vi.advanceTimersByTime(100));
      const flyout = screen.getByRole("menu", { name: "Vault Pro" });
      const items = screen.getAllByRole("menuitem");
      expect(items).toHaveLength(1);
      expect(items[0]).toHaveTextContent("Vault Pro");
      expect(items[0]).toHaveAttribute("href", "/growth/vault-pro");

      fireEvent.keyDown(flyout, { key: "Escape" });
      expect(screen.queryByRole("menu")).toBeNull();

      fireEvent.mouseEnter(vault);
      act(() => vi.advanceTimersByTime(100));
      expect(screen.getByRole("menu", { name: "Vault Pro" })).toBeInTheDocument();
      fireEvent.mouseLeave(vault);
      act(() => vi.advanceTimersByTime(100));
      expect(screen.queryByRole("menu")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("RailGroup click cancels a pending hover-open timer, and Escape closes a greyed RailLink flyout", () => {
    vi.useFakeTimers();
    try {
      desktop();
      pathname = "/of-manager/home";
      const drawn = vi.spyOn(nav, "drawnSidebar").mockImplementation((nodes) => [
        ...nodes,
        {
          label: "Greyed Tool",
          href: "/greyed-tool",
          greyed: { reason: "not wired", text: "Read-only" },
        },
      ]);
      try {
        render(<AppShell>page</AppShell>);
        const group = screen.getByRole("button", { name: "OF Manager" });
        fireEvent.click(group);
        const menu = screen.getByRole("menu", { name: "OF Manager" });
        fireEvent.mouseEnter(menu);
        fireEvent.click(screen.getByRole("menuitem", { name: "Vault" }));
        expect(screen.queryByRole("menu")).toBeNull();
        act(() => vi.advanceTimersByTime(150));
        expect(screen.queryByRole("menu")).toBeNull();

        const greyLink = screen.getByRole("link", { name: "Greyed Tool" });
        fireEvent.mouseEnter(greyLink);
        act(() => vi.advanceTimersByTime(100));
        expect(screen.getByRole("menu", { name: "Greyed Tool" })).toBeInTheDocument();
        fireEvent.keyDown(greyLink, { key: "Escape" });
        expect(screen.queryByRole("menu")).toBeNull();
      } finally {
        drawn.mockRestore();
      }
    } finally {
      vi.useRealTimers();
    }
  });

  it("below lg OF Manager keeps the full sidebar in the drawer", async () => {
    pathname = "/of-manager/home";
    render(<AppShell>page</AppShell>);
    expect(toggle()).not.toBeDisabled();
    fireEvent.click(toggle());
    const dialog = await screen.findByRole("dialog", { name: "Menu" });
    expect(dialog.querySelector(".w-\\[60px\\]")).toBeNull();
    expect(dialog).toHaveTextContent("Dashboard");
  });

  it("Settings docks the same rail, expandable", () => {
    desktop();
    pathname = "/settings/account";
    const { container } = render(<AppShell>page</AppShell>);
    const rail = container.querySelector("#app-sidebar")!;
    expect(rail).toHaveClass("lg:flex", "w-[60px]");
    expect(rail).not.toHaveTextContent("Dashboard");
    fireEvent.click(toggle());
    expect(rail).toHaveTextContent("Dashboard");
  });

  it("other pages keep the full sidebar", () => {
    desktop();
    pathname = "/analytics/fan-reports";
    const { container } = render(<AppShell>page</AppShell>);
    const sidebar = container.querySelector("#app-sidebar")!;
    expect(sidebar).toHaveClass("w-64");
    expect(sidebar).toHaveTextContent("Dashboard");
    expect(toggle()).not.toBeDisabled();
    fireEvent.click(toggle());
    expect(sidebar).toHaveClass("w-[60px]");
  });
});
