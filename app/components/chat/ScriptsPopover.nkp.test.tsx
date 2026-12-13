import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()),
  useScope: () => ({ accountId: null }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { QueryClient } from "@tanstack/react-query";
import type { SavedReply } from "@/lib/relay";
import { renderComposer, resetComposerHarness, routeRelay } from "./composerTestHarness";

const BIG_LIST: SavedReply[] = Array.from({ length: 120 }, (_, i) => ({
  id: i + 1,
  account_id: "acct-1",
  title: `Script ${i + 1}`,
  text: i === 119 ? "Tail needle script body" : `Body text for script ${i + 1}`,
  price: 0,
  locked_text: false,
  media: [],
  script_id: null,
  script_step: null,
}));

const ownerCache = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acct-1", platform: "onlyfans" }], active_account_id: null });
  return c;
};

beforeEach(() => {
  resetComposerHarness();
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
  routeRelay("/admin/saved-replies/fan-sent", () => ({ list: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: BIG_LIST }));
  routeRelay("/messages/templates", () => []);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("NKP guard: ScriptsPopover open budget", () => {
  it("caps initial rendered script cards at 24 on a 120-script library while keeping full search", async () => {
    await renderComposer({}, ownerCache());
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    const dlg = await screen.findByRole("dialog", { name: "Scripts" });
    await waitFor(() => expect(dlg.querySelectorAll('[data-track="script-card"]').length).toBeGreaterThan(0));

    expect(dlg.querySelectorAll('[data-track="script-card"]').length).toBeLessThanOrEqual(24);
    const showMore = within(dlg).getByRole("button", { name: /Show more/i });
    fireEvent.click(showMore);
    await waitFor(() => expect(dlg.querySelectorAll('[data-track="script-card"]').length).toBe(48));

    const search = within(dlg).getByRole("textbox", { name: "Search script names and text" });
    fireEvent.change(search, { target: { value: "Tail needle" } });
    await waitFor(() => expect(within(dlg).getByText("Tail needle script body")).toBeInTheDocument());
  });

  it("avoids per-card getComputedStyle and keeps layout reads bounded on reopen", async () => {
    const styleSpy = vi.spyOn(window, "getComputedStyle");
    const rectSpy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect");
    await renderComposer({}, ownerCache());
    const pill = screen.getByRole("button", { name: "Scripts" });
    fireEvent.click(pill);
    await screen.findByRole("dialog", { name: "Scripts" });
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull());

    styleSpy.mockClear();
    rectSpy.mockClear();
    fireEvent.click(pill);
    const dlg = await waitFor(() => {
      const el = document.querySelector('[role="dialog"][aria-label="Scripts"]');
      expect(el?.querySelectorAll('[data-track="script-card"]').length).toBeGreaterThan(0);
      return el!;
    });
    const cardStyleReads = styleSpy.mock.calls.filter(([el]) => el instanceof Element && !!el.closest('[data-track="script-card"]'));
    expect(cardStyleReads).toHaveLength(0);
    expect(dlg.querySelectorAll('[data-track="script-card"]').length).toBeLessThanOrEqual(24);
    expect(rectSpy.mock.calls.length).toBeLessThanOrEqual(1);
  });
});
