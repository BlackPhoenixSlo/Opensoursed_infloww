import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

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

import { resetComposerHarness, routeRelay } from "./composerTestHarness";
import { TemplatePicker } from "./TemplatePicker";
import type { SavedReply, SavedReplySequenceMeta } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const MEDIA_REPLY: SavedReply = {
  id: 42,
  account_id: "acct-1",
  title: "Shower tease",
  text: "just got out of the shower and all i can think about is you babe",
  price: 15,
  locked_text: false,
  notes: "Send after warm-up",
  media: [
    { id: 101, type: "photo", files: { full: { url: "https://cdn.example/101.jpg" }, thumb: { url: "https://cdn.example/101-t.jpg" } } },
    { id: 102, type: "video", files: { full: { url: "https://cdn.example/102.mp4" }, preview: { url: "https://cdn.example/102-p.jpg" } } },
  ],
  script_id: "shower-seq",
  script_step: 1,
};

const SEQUENCES: SavedReplySequenceMeta[] = [
  { name: "shower-seq", position: 0, created_by: null, description: null, created_at: null, updated_at: null },
];

const ownerCache = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acct-1", platform: "onlyfans" }], active_account_id: null });
  return c;
};

const savedSize = { w: window.innerWidth, h: window.innerHeight };

beforeEach(() => {
  resetComposerHarness();
  routeRelay("/admin/saved-replies/sequences", () => ({ list: structuredClone(SEQUENCES) }));
  routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
  routeRelay("/admin/saved-replies", () => ({ list: structuredClone([MEDIA_REPLY]) }));
  routeRelay("/messages/templates", () => []);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Object.assign(window, { innerWidth: savedSize.w, innerHeight: savedSize.h });
});

describe("TemplatePicker with ScriptHoverPreview and ScriptMediaLightbox", () => {
  it("pressing a preview thumbnail (pointerdown + mousedown + click) opens the lightbox and keeps the picker open; backdrop press closes only the lightbox", async () => {
    Object.assign(window, { innerWidth: 1920, innerHeight: 1080 });
    const onPick = vi.fn();
    renderWithProviders(
      <TemplatePicker accountId="acct-1" onPick={onPick} onPickSend={vi.fn()} messagesPro />,
      ownerCache(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    const dialog = await screen.findByRole("dialog", { name: "Scripts" });
    const card = await waitFor(() => {
      const el = dialog.querySelector('[data-track="script-card"]') as HTMLButtonElement | null;
      expect(el).not.toBeNull();
      return el!;
    });

    vi.spyOn(card, "getBoundingClientRect").mockReturnValue({
      top: 200, bottom: 260, left: 661, right: 1511, width: 850, height: 60, x: 661, y: 200, toJSON: () => ({}),
    } as DOMRect);

    fireEvent.mouseEnter(card);
    const preview = screen.getByTestId("script-hover-preview");
    const thumb = within(preview).getByRole("button", { name: "Preview photo 1" });

    fireEvent.pointerDown(thumb);
    fireEvent.mouseDown(thumb);
    fireEvent.click(thumb);

    expect(screen.getByRole("dialog", { name: "Scripts" })).toBeInTheDocument();
    const lightbox = screen.getByTestId("script-media-lightbox");
    expect(lightbox).toBeInTheDocument();
    expect(onPick).not.toHaveBeenCalled();

    fireEvent.pointerDown(lightbox);
    fireEvent.mouseDown(lightbox);
    fireEvent.click(lightbox);

    expect(screen.queryByTestId("script-media-lightbox")).toBeNull();
    expect(screen.getByRole("dialog", { name: "Scripts" })).toBeInTheDocument();
  });

  it("renders no preview at 1280 when neither side has 320 px, and renders a narrow non-overlapping preview at 1536", async () => {
    Object.assign(window, { innerWidth: 1280, innerHeight: 720 });
    renderWithProviders(
      <TemplatePicker accountId="acct-1" onPick={vi.fn()} onPickSend={vi.fn()} messagesPro />,
      ownerCache(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    const dialog = await screen.findByRole("dialog", { name: "Scripts" });
    const card = await waitFor(() => {
      const el = dialog.querySelector('[data-track="script-card"]') as HTMLButtonElement | null;
      expect(el).not.toBeNull();
      return el!;
    });

    vi.spyOn(card, "getBoundingClientRect").mockReturnValue({
      top: 160, bottom: 220, left: 257, right: 1107, width: 850, height: 60, x: 257, y: 160, toJSON: () => ({}),
    } as DOMRect);

    fireEvent.mouseEnter(card);
    expect(screen.queryByTestId("script-hover-preview")).toBeNull();

    cleanup();
    Object.assign(window, { innerWidth: 1536, innerHeight: 864 });
    renderWithProviders(
      <TemplatePicker accountId="acct-1" onPick={vi.fn()} onPickSend={vi.fn()} messagesPro />,
      ownerCache(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    const dialog1536 = await screen.findByRole("dialog", { name: "Scripts" });
    const card1536 = await waitFor(() => {
      const el = dialog1536.querySelector('[data-track="script-card"]') as HTMLButtonElement | null;
      expect(el).not.toBeNull();
      return el!;
    });

    vi.spyOn(card1536, "getBoundingClientRect").mockReturnValue({
      top: 160, bottom: 220, left: 277, right: 1127, width: 850, height: 60, x: 277, y: 160, toJSON: () => ({}),
    } as DOMRect);

    fireEvent.mouseEnter(card1536);
    const preview = screen.getByTestId("script-hover-preview");
    expect(preview.style.left).toBe("1135px");
    expect(preview.style.maxWidth).toBe("393px");
  });

  it("registers portal ownership when coords transitions from null to non-null on a subsequent hover", async () => {
    Object.assign(window, { innerWidth: 1280, innerHeight: 720 });
    renderWithProviders(
      <TemplatePicker accountId="acct-1" onPick={vi.fn()} onPickSend={vi.fn()} messagesPro />,
      ownerCache(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    const dialog = await screen.findByRole("dialog", { name: "Scripts" });
    const card = await waitFor(() => {
      const el = dialog.querySelector('[data-track="script-card"]') as HTMLButtonElement | null;
      expect(el).not.toBeNull();
      return el!;
    });

    const rectSpy = vi.spyOn(card, "getBoundingClientRect").mockReturnValue({
      top: 160, bottom: 220, left: 257, right: 1107, width: 850, height: 60, x: 257, y: 160, toJSON: () => ({}),
    } as DOMRect);
    fireEvent.mouseEnter(card);
    expect(screen.queryByTestId("script-hover-preview")).toBeNull();

    Object.assign(window, { innerWidth: 1536, innerHeight: 864 });
    rectSpy.mockReturnValue({
      top: 160, bottom: 220, left: 277, right: 1127, width: 850, height: 60, x: 277, y: 160, toJSON: () => ({}),
    } as DOMRect);
    fireEvent.mouseEnter(card);

    const preview = screen.getByTestId("script-hover-preview");
    const thumb = within(preview).getByRole("button", { name: "Preview photo 1" });
    fireEvent.pointerDown(thumb);
    fireEvent.mouseDown(thumb);
    fireEvent.click(thumb);

    expect(screen.getByRole("dialog", { name: "Scripts" })).toBeInTheDocument();
    expect(screen.getByTestId("script-media-lightbox")).toBeInTheDocument();
  });

  it("hovering the same card again keeps the measured width on the preview", async () => {
    Object.assign(window, { innerWidth: 1920, innerHeight: 1080 });
    renderWithProviders(
      <TemplatePicker accountId="acct-1" onPick={vi.fn()} onPickSend={vi.fn()} messagesPro />,
      ownerCache(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
    const dialog = await screen.findByRole("dialog", { name: "Scripts" });
    const card = await waitFor(() => {
      const el = dialog.querySelector('[data-track="script-card"]') as HTMLButtonElement | null;
      expect(el).not.toBeNull();
      return el!;
    });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const width = this.dataset.testid === "script-hover-preview" ? 330 : 850;
      return { top: 200, bottom: 260, left: 1000, right: 1000 + width, width, height: 60, x: 1000, y: 200, toJSON: () => ({}) } as DOMRect;
    });

    fireEvent.mouseEnter(card);
    const preview = screen.getByTestId("script-hover-preview");
    expect(preview.style.maxWidth).toBe("330px");
    fireEvent.mouseEnter(card);
    expect(preview.style.maxWidth).toBe("330px");
  });
});
