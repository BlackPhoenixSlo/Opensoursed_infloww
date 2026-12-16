import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { type FanChatMediaItem } from "@/hooks/useFanChatMedia";
import { type PpvHistoryItem } from "@/hooks/useFanPpvHistory";
import { fmtSaleCardDate, ppvTimeline } from "./fanDrawerSales";
import { PpvSalesSection } from "./FanDrawerSalesView";

const local = (y: number, mo: number, d: number, h: number, mi: number) => new Date(y, mo, d, h, mi).toISOString();

describe("fmtSaleCardDate (Infloww Sales card date)", () => {
  it.each([
    [local(2026, 11, 16, 3, 15), "Dec. 16, 2026 at 3:15 AM"],
    [local(2026, 11, 14, 20, 43), "Dec. 14, 2026 at 8:43 PM"],
    [local(2026, 4, 1, 12, 0), "May 1, 2026 at 12:00 PM"],
    [local(2026, 8, 9, 0, 5), "Sep. 9, 2026 at 12:05 AM"],
    [null, "—"],
    ["not a date", "—"],
  ])("%s → %s", (iso, want) => {
    expect(fmtSaleCardDate(iso)).toBe(want);
  });
});

const photo = (id: number) => ({ id, type: "photo", files: { thumb: { url: `https://cdn/${id}.jpg` }, full: { url: `https://cdn/${id}-f.jpg` } } });
const msg = (id: number, over: Partial<FanChatMediaItem>): FanChatMediaItem => ({
  id, text: `<p>msg ${id}</p>`, price: 24, isFree: false, isOpened: false, isFromQueue: false,
  mediaCount: 3, createdAt: local(2026, 11, 16, 3, 15),
  media: [photo(id * 10 + 1), photo(id * 10 + 2), photo(id * 10 + 3)], ...over,
});
const LOCKED = msg(1, {});
const BOUGHT = msg(2, { price: 7, isOpened: true, createdAt: local(2026, 11, 14, 20, 21), media: [photo(21), photo(22)], mediaCount: 2 });
const SALE: PpvHistoryItem = {
  transaction_id: 9, message_id: 2, price_cents: 700, net_cents: 560, fee_cents: 140, vat_cents: null,
  purchased_at: local(2026, 11, 14, 20, 21), sent_at: null, sent_by_employee_id: null,
  employee_name: "Kay", employee_color: null,
};

function renderCards(items: FanChatMediaItem[], onComposeWith?: (t: unknown) => void, ledger: PpvHistoryItem[] = [SALE]) {
  return render(
    <PpvSalesSection
      points={ppvTimeline(items, items.filter((m) => m.isOpened), ledger, 2)}
      currency="USD" accountId="a1" fetching={false} updatedAt={0}
      canLoadMore={false} loadingMore={false} onLoadMore={() => {}} onOpenMedia={() => {}}
      onComposeWith={onComposeWith}
    />,
  );
}

describe("Sales PPV cards as Infloww", () => {
  const fetchSpy = vi.fn();
  beforeEach(() => { vi.stubGlobal("fetch", fetchSpy); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); fetchSpy.mockReset(); });

  it("pill colour + icon by bought, Infloww date above the card", () => {
    renderCards([LOCKED, BOUGHT], vi.fn());
    const [locked, bought] = screen.getAllByRole("article");
    const lockedPill = within(locked).getByText("24.00").closest("span")!.parentElement!;
    expect(lockedPill.className).toContain("inf-ppv-locked");
    expect(lockedPill.querySelector("svg.lucide-lock")).not.toBeNull();
    const boughtPill = within(bought).getByText("7.00").closest("span")!.parentElement!;
    expect(boughtPill.className).toContain("inf-ppv-bought");
    expect(boughtPill.querySelector("svg.lucide-circle-dollar-sign")).not.toBeNull();
    expect([within(lockedPill).getByText("Locked").className, within(boughtPill).getByText("Bought").className]).toEqual(["sr-only", "sr-only"]);
    expect(within(locked).getByText("Dec. 16, 2026 at 3:15 AM")).toBeTruthy();
    expect(within(bought).getByText("Dec. 14, 2026 at 8:21 PM")).toBeTruthy();
  });

  it("3-column grid, lock badge only on locked thumbs", () => {
    renderCards([LOCKED, BOUGHT], vi.fn());
    const [locked, bought] = screen.getAllByRole("article");
    expect(locked.querySelector(".grid-cols-3")).not.toBeNull();
    expect(within(locked).getAllByTitle("Click to preview")).toHaveLength(3);
    expect(within(locked).getAllByLabelText("Locked media")).toHaveLength(3);
    expect(within(bought).queryAllByLabelText("Locked media")).toHaveLength(0);
  });

  it("no net/employee/Locked/▾ in the header; Read more shows text and accounting", () => {
    renderCards([LOCKED, BOUGHT], vi.fn());
    const bought = screen.getAllByRole("article")[1];
    expect(screen.queryAllByText("Locked").filter((e) => e.className !== "sr-only")).toEqual([]);
    expect(screen.queryByText("▾")).toBeNull();
    expect(within(bought).queryByText(/net \$/)).toBeNull();
    expect(within(bought).queryByText("Kay", { exact: false })).toBeNull();
    expect(within(bought).queryByText("msg 2")).toBeNull();
    const more = within(bought).getByRole("button", { name: "Read more" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    expect(within(bought).getByText("msg 2")).toBeTruthy();
    expect(within(bought).getByText(/net \$5\.60/)).toBeTruthy();
    expect(within(bought).getByText(/Kay/)).toBeTruthy();
  });

  it("Copy as draft loads text, price and media into the composer and sends nothing", () => {
    const onComposeWith = vi.fn();
    renderCards([LOCKED, BOUGHT], onComposeWith);
    const locked = screen.getAllByRole("article")[0];
    fireEvent.click(within(locked).getByRole("button", { name: "Copy as draft" }));
    expect(onComposeWith).toHaveBeenCalledTimes(1);
    expect(onComposeWith.mock.calls[0][0]).toMatchObject({
      source: "of", text: "msg 1", displayText: "<p>msg 1</p>", price: 24, mediaCount: 3,
      media: [{ id: 11, type: "photo" }, { id: 12, type: "photo" }, { id: 13, type: "photo" }],
    });
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("no compose handler → no Copy as draft", () => {
    renderCards([LOCKED]);
    expect(screen.queryByRole("button", { name: "Copy as draft" })).toBeNull();
  });

  it("Show N more still works", () => {
    const many = [1, 3, 4, 5].map((id) => msg(id, { createdAt: local(2026, 11, id, 1, 0) }));
    renderCards(many, vi.fn(), []);
    expect(screen.getAllByRole("article")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Show 1 more" }));
    expect(screen.getAllByRole("article")).toHaveLength(4);
  });
});
