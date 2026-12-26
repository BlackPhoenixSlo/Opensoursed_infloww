import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let pathname = "/settings/account";
const push = vi.fn();
const router = { push, prefetch: vi.fn() };
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => router,
}));

let session: { user: { username: string; is_admin?: boolean } | null; chatter: { username: string } | null };
let salesArchiveEnabled = true;
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }) }));
vi.mock("@/lib/appliedSettings", () => ({ useLeftCreatorSalesEnabled: () => salesArchiveEnabled }));

import SettingsNav from "@/components/settings/SettingsNav";
import { idlePreloader } from "@/lib/idlePreload";

function screenWidth(phone: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: phone && query === "(max-width: 767px)",
    media: query, addEventListener: () => {}, removeEventListener: () => {},
  }));
}
const listed = () => screen.getAllByRole("link").map((l) => l.getAttribute("href"));

beforeEach(() => {
  pathname = "/settings/account";
  session = { user: { username: "owner" }, chatter: null };
  salesArchiveEnabled = true;
  push.mockClear();
  router.prefetch.mockClear();
});

afterEach(() => {
  cleanup();
  idlePreloader.reset();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("SettingsNav", () => {
  it("shows the Backup tab to the owner", () => {
    render(<SettingsNav />);
    const link = screen.getByRole("link", { name: "Backup" });
    expect(link).toHaveAttribute("href", "/settings/backup");
  });

  it("desktop: loads a tab in full on hover or focus only, never the open one", async () => {
    vi.useFakeTimers();
    screenWidth(false);
    render(<SettingsNav />);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(router.prefetch).not.toHaveBeenCalled();
    fireEvent.pointerEnter(screen.getByRole("link", { name: "Backup" }));
    fireEvent.focus(screen.getByRole("link", { name: /^About / }));
    fireEvent.pointerEnter(document.querySelector('[aria-current="page"]')!);
    expect(router.prefetch.mock.calls).toEqual([
      ["/settings/backup", { kind: "full" }], ["/settings/about", { kind: "full" }],
    ]);
  });

  it("phone: nothing at mount, then every other tab in full, once, when idle", async () => {
    vi.useFakeTimers();
    screenWidth(true);
    const { rerender } = render(<SettingsNav />);
    expect(router.prefetch).not.toHaveBeenCalled();
    const others = listed().filter((h) => h !== pathname);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(router.prefetch.mock.calls).toEqual(others.map((h) => [h, { kind: "full" }]));
    pathname = "/settings/about";
    rerender(<SettingsNav />);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(router.prefetch.mock.calls.map(([h]) => h)).toEqual([...others, "/settings/account"]);
  });

  it("hides the Backup tab for a chatter-only session", () => {
    session = { user: null, chatter: { username: "chatter1" } };
    render(<SettingsNav />);
    expect(screen.queryByRole("link", { name: "Backup" })).toBeNull();
  });

  it("hides the Backup tab when left-creator sales is disabled", () => {
    salesArchiveEnabled = false;
    render(<SettingsNav />);
    expect(screen.queryByRole("link", { name: "Backup" })).toBeNull();
  });

  it("scrolls the active tab into view on mount and pathname change", () => {
    const spy = vi.fn();
    const prev = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = spy;
    try {
      pathname = "/settings/ofm-writes";
      const { rerender } = render(<SettingsNav />);
      expect(spy).toHaveBeenCalledTimes(1);
      expect(spy).toHaveBeenLastCalledWith({ block: "nearest" });
      expect(spy.mock.contexts[0]).toBe(screen.getByRole("link", { name: "OF Manager writes" }));

      pathname = "/settings/about";
      rerender(<SettingsNav />);
      expect(spy).toHaveBeenCalledTimes(2);
      expect(spy.mock.contexts[1]).toBe(screen.getByRole("link", { name: /^About / }));
    } finally {
      Element.prototype.scrollIntoView = prev;
    }
  });
});
