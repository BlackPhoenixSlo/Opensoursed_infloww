import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import type { FanSentScript, SavedReply } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { fromLocal, type PickedTemplate } from "./pickedTemplate";
import { ScriptsPopover } from "./ScriptsPopover";
import { fanSentView, INITIAL, OVERLAY_Z, type PaneRow, type PopoverEntries } from "./scriptsPopoverState";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const EMPTY_ENTRIES: PopoverEntries = {
  tag: [{ id: "__all__", name: "All", count: 1, fixed: true }],
  sequence: [],
};

function makeRow(overrides?: Partial<SavedReply>): PaneRow {
  const reply: SavedReply = {
    id: 42,
    account_id: "acct-1",
    title: "Long VIP pitch",
    text: "Line one of a very long script.\nLine two.\nLine three with full details.",
    price: 25,
    locked_text: false,
    notes: "Send after tip",
    media: [
      { id: 101, type: "photo", files: { full: { url: "https://cdn.example/101.jpg" }, thumb: { url: "https://cdn.example/101-t.jpg" } } },
      { id: 102, type: "video", files: { full: { url: "https://cdn.example/102.mp4" }, preview: { url: "https://cdn.example/102-p.jpg" } } },
    ],
    script_id: null,
    script_step: null,
    ...overrides,
  };
  return { pick: fromLocal(reply), reply, sequence: null };
}

function renderPopover(opts?: {
  rows?: PaneRow[];
  phone?: boolean;
  sentRows?: FanSentScript[];
  byMedia?: Parameters<typeof fanSentView>[1];
  onItemClick?: (t: PickedTemplate) => void;
  onItemDoubleClick?: (t: PickedTemplate, timeStamp?: number) => void;
  onPick?: (t: PickedTemplate) => void;
}) {
  const rows = opts?.rows ?? [makeRow()];
  const onItemClick = opts?.onItemClick ?? vi.fn<(t: PickedTemplate) => void>();
  const onItemDoubleClick = opts?.onItemDoubleClick ?? vi.fn<(t: PickedTemplate, timeStamp?: number) => void>();
  const onPick = opts?.onPick ?? vi.fn<(t: PickedTemplate) => void>();
  renderWithProviders(
    <ScriptsPopover
      state={{ ...INITIAL, surface: "pill", expanded: true }}
      dispatch={vi.fn()}
      entries={EMPTY_ENTRIES}
      entry="__all__"
      rows={rows}
      phone={opts?.phone ?? false}
      accountId="acct-1"
      pinnedScriptId={null}
      slash={null}
      canSend
      loading={false}
      error={null}
      sent={fanSentView(opts?.sentRows, opts?.byMedia)}
      onItemClick={onItemClick}
      onItemDoubleClick={onItemDoubleClick}
      onPick={onPick}
      onPaneChange={vi.fn()}
      onManage={vi.fn()}
    />,
  );
  return { onItemClick, onItemDoubleClick, onPick };
}

describe("ScriptsPopover hover preview and media lightbox", () => {
  it("shows a portaled hover preview on desktop with scrollable text, price, notes, sent badge, and clickable thumbnails", () => {
    renderPopover({
      sentRows: [{
        id: 42,
        script_id: null,
        script_step: null,
        title: "Long VIP pitch",
        last_sent_at: "2026-12-19T20:00:00Z",
        sends: 1,
        price_cents: 2500,
        bought: true,
        bought_cents: 2500,
        match: "link",
      }],
    });
    const card = document.querySelector('[data-track="script-card"]') as HTMLButtonElement;
    expect(screen.queryByTestId("script-hover-preview")).toBeNull();

    fireEvent.mouseEnter(card);
    const preview = screen.getByTestId("script-hover-preview");
    expect(preview.parentElement).toBe(document.body);
    expect(preview).toHaveClass("max-w-[480px]", OVERLAY_Z.preview);
    expect(within(preview).getByTestId("script-preview-text")).toHaveClass("max-h-[140px]", "overflow-y-auto");
    expect(within(preview).getByText(/Line three with full details/)).toBeInTheDocument();
    expect(within(preview).getByLabelText("Price")).toHaveTextContent("$25");
    expect(within(preview).getByLabelText("Internal notes")).toHaveTextContent("Send after tip");
    expect(within(preview).getByText(/Bought \$25/)).toBeInTheDocument();
    expect(within(preview).getAllByRole("button", { name: /Preview/ })).toHaveLength(2);
  });

  it("opens on focus as well and stays hidden on phone", () => {
    renderPopover({ phone: false });
    const card = document.querySelector('[data-track="script-card"]') as HTMLButtonElement;
    fireEvent.focus(card);
    expect(screen.getByTestId("script-hover-preview")).toBeInTheDocument();
    cleanup();

    renderPopover({ phone: true });
    const mobileCard = document.querySelector('[data-track="script-card"]') as HTMLButtonElement;
    fireEvent.mouseEnter(mobileCard);
    expect(screen.queryByTestId("script-hover-preview")).toBeNull();
  });

  it("opens the media lightbox from a preview thumbnail without inserting the script and navigates between photo and video", () => {
    const { onItemClick } = renderPopover();
    const card = document.querySelector('[data-track="script-card"]') as HTMLButtonElement;
    fireEvent.mouseEnter(card);

    const preview = screen.getByTestId("script-hover-preview");
    fireEvent.click(within(preview).getByRole("button", { name: "Preview photo 1" }));
    expect(onItemClick).not.toHaveBeenCalled();

    const lightbox = screen.getByTestId("script-media-lightbox");
    expect(lightbox).toHaveAttribute("aria-modal", "true");
    expect(lightbox).toHaveClass(OVERLAY_Z.lightbox);
    expect(within(lightbox).getByText("1 / 2")).toBeInTheDocument();
    expect(lightbox.querySelector("img")).toBeInTheDocument();

    fireEvent.click(within(lightbox).getByRole("button", { name: "Next media" }));
    expect(within(lightbox).getByText("2 / 2")).toBeInTheDocument();
    expect(lightbox.querySelector("video")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "ArrowLeft" });
    expect(within(lightbox).getByText("1 / 2")).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("script-media-lightbox")).toBeNull();
  });

  it("opens the media lightbox from inline MediaStrip without inserting or double-click sending, and closes on backdrop or close button", () => {
    const { onItemClick, onItemDoubleClick } = renderPopover();
    const inlineTile = document.querySelector('[data-track="script-card"] [data-media-id="102"]') as HTMLElement;
    fireEvent.click(inlineTile);
    fireEvent.doubleClick(inlineTile);
    expect(onItemClick).not.toHaveBeenCalled();
    expect(onItemDoubleClick).not.toHaveBeenCalled();

    const lightbox = screen.getByTestId("script-media-lightbox");
    expect(within(lightbox).getByText("2 / 2")).toBeInTheDocument();

    fireEvent.click(lightbox);
    expect(screen.queryByTestId("script-media-lightbox")).toBeNull();

    fireEvent.click(inlineTile);
    const reopened = screen.getByTestId("script-media-lightbox");
    fireEvent.click(within(reopened).getByRole("button", { name: "Close media preview" }));
    expect(screen.queryByTestId("script-media-lightbox")).toBeNull();
  });

  it("preserves click-to-insert on the script card and Enter-to-pick in search", () => {
    const { onItemClick, onPick } = renderPopover();
    const card = document.querySelector('[data-track="script-card"]') as HTMLButtonElement;
    fireEvent.click(card);
    expect(onItemClick).toHaveBeenCalledTimes(1);

    const search = screen.getByRole("textbox", { name: "Search script names and text" });
    fireEvent.keyDown(search, { key: "Enter" });
    expect(onPick).toHaveBeenCalledTimes(1);
  });
});

describe("Scripts popover, what this fan already bought", () => {
  const entry = (was_purchased: boolean) => ({
    send_count: 1, last_sent_at: null, last_price_cents: 900, was_purchased, last_purchase_at: null, total_paid_cents: 0,
  });

  it("shows how many of the script's media are bought", () => {
    renderPopover({ byMedia: { 101: entry(true), 102: entry(false), 999: entry(true) } });
    expect(screen.getByText("Bought 1/2")).toBeInTheDocument();
  });

  it.each([["unknown", undefined], ["nothing bought", { 101: entry(false) }]])("shows no badge when %s", (_n, byMedia) => {
    renderPopover({ byMedia });
    expect(screen.queryByText(/^Bought/)).toBeNull();
  });
});
