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

import { createElement, createRef } from "react";
import { QueryClient } from "@tanstack/react-query";
import type { SavedReply } from "@/lib/relay";
import { refreshFanSent } from "@/lib/savedRepliesKeys";
import { renderWithProviders } from "@/test-utils";
import { TemplatePicker, type TemplatePickerAnchor } from "./TemplatePicker";
import { HARNESS_FAN, HARNESS_FAN_SENT, renderComposer, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";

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

  it("revalidates stale native welcome template on reopen and does not fetch fan-sent while closed", async () => {
    resetComposerHarness();
    let welcomeText = "Welcome v1";
    let templateGets = 0;
    let fanSentGets = 0;
    routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
    routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
    routeRelay("/admin/saved-replies", () => ({ list: BIG_LIST.slice(0, 2) }));
    routeRelay("/messages/templates", () => {
      templateGets += 1;
      return [{ id: 1, template: "reply_on_subscribe", text: welcomeText, displayText: welcomeText, mediaCount: 0, media: [], price: 0 }];
    });
    routeRelayExact(HARNESS_FAN_SENT, () => {
      fanSentGets += 1;
      return { list: [] };
    });
    const qc = ownerCache();
    await renderComposer({}, qc);
    const pill = screen.getByRole("button", { name: "Scripts" });

    fireEvent.click(pill);
    const dlg1 = await screen.findByRole("dialog", { name: "Scripts" });
    await waitFor(() => expect(within(dlg1).getByText("Welcome v1")).toBeInTheDocument());
    expect(templateGets).toBe(1);
    const fanSentAfterOpen = fanSentGets;
    expect(fanSentAfterOpen).toBeGreaterThanOrEqual(1);

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull());

    await refreshFanSent(qc, "acct-1", HARNESS_FAN);
    await new Promise((r) => setTimeout(r, 20));
    expect(fanSentGets).toBe(fanSentAfterOpen);

    welcomeText = "Welcome v2";
    qc.invalidateQueries({ queryKey: ["templates", "acct-1"], refetchType: "none" });

    fireEvent.click(pill);
    const dlg2 = await screen.findByRole("dialog", { name: "Scripts" });
    await waitFor(() => expect(within(dlg2).getByText("Welcome v2")).toBeInTheDocument());
    expect(templateGets).toBe(2);
    expect(fanSentGets).toBeGreaterThan(fanSentAfterOpen);
  });

  it("re-measures button rect on cold first mount if button moved while lazy chunk loaded", async () => {
    const rootRef = createRef<HTMLDivElement>();
    const buttonRef = createRef<HTMLButtonElement>();
    const staleRect = { top: 100, bottom: 132, left: 100, right: 180, width: 80, height: 32, x: 100, y: 100, toJSON: () => ({}) } as DOMRect;
    const movedRect = { top: 500, bottom: 532, left: 400, right: 480, width: 80, height: 32, x: 400, y: 500, toJSON: () => ({}) } as DOMRect;
    const anchor: TemplatePickerAnchor = { rootRef, buttonRef, pillClicks: 1, rectRef: { current: staleRect } };
    const qc = ownerCache();
    renderWithProviders(
      createElement(
        "div",
        { ref: rootRef },
        createElement("button", {
          ref: (el: HTMLButtonElement | null) => {
            (buttonRef as { current: HTMLButtonElement | null }).current = el;
            if (el) el.getBoundingClientRect = () => movedRect;
          },
          type: "button",
        }, "Scripts"),
        createElement(TemplatePicker, { accountId: "acct-1", onPick: vi.fn(), messagesPro: true, externalAnchor: anchor }),
      ),
      qc,
    );
    const dlg = await screen.findByRole("dialog", { name: "Scripts" });
    expect(Number.parseFloat(dlg.style.bottom)).toBe(window.innerHeight - movedRect.top + 8);
  });

  it("re-measures button rect on warm reopen when viewport resized or activated by keyboard", async () => {
    await renderComposer({}, ownerCache());
    const pill = screen.getByRole("button", { name: "Scripts" });
    let curRect = { top: 100, bottom: 132, left: 100, right: 180, width: 80, height: 32, x: 100, y: 100, toJSON: () => ({}) } as DOMRect;
    pill.getBoundingClientRect = () => curRect;

    fireEvent.click(pill);
    await screen.findByRole("dialog", { name: "Scripts" });
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Scripts" })).toBeNull());

    fireEvent.pointerEnter(pill);
    curRect = { top: 500, bottom: 532, left: 400, right: 480, width: 80, height: 32, x: 400, y: 500, toJSON: () => ({}) } as DOMRect;
    fireEvent.click(pill, { detail: 0 });
    const dlg = await screen.findByRole("dialog", { name: "Scripts" });
    expect(Number.parseFloat(dlg.style.bottom)).toBe(window.innerHeight - curRect.top + 8);
  });
});
