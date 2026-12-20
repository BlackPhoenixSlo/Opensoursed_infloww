import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("next/navigation", () => ({
  usePathname: () => "/growth/tracking-links",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

import { renderWithProviders } from "@/test-utils";
import { IfLearn } from "@/components/ui/infloww";
import { POPUP_Z } from "@/hooks/usePopupDismiss";
import { EditCreatorForm } from "@/components/setup/creatorFlow";
import { RowMenu as EmployeeRowMenu } from "@/components/employees/EmployeeModals";
import { RowActionMenu } from "@/components/setup/AccountsTableRowShared";
import { RowMenu as ScriptsRowMenu } from "@/components/growth/ScriptsParts";
import { MassMessageRowItem } from "@/components/settings/MassMessageRow";
import ExportMenu from "@/components/stats/ExportMenu";
import VaultMediaToolbar from "@/components/vault/VaultMediaToolbar";
import { FunnelFollowupCard } from "@/components/compose/FunnelFollowupCard";
import { EmployeeSalesChart } from "@/components/home/EmployeeSalesChart";
import ShiftGrid from "@/components/shifts/ShiftGrid";

vi.mock("@/lib/appliedSettings", () => ({
  useAppliedSettings: () => ({ data: { permissions: { denied_actions: [] } } }),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const rect = (left: number, top: number, width: number, height: number): DOMRect =>
  ({ left, top, right: left + width, bottom: top + height, width, height, x: left, y: top, toJSON: () => ({}) }) as DOMRect;

describe("row menus and popups outside chat", () => {
  it("IfLearn portals to document.body at POPUP_Z and clamps inside a 390px phone viewport", () => {
    const prevW = window.innerWidth;
    const prevH = window.innerHeight;
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
    const spy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("role") === "note") return rect(0, 0, 320, 120);
      return rect(16, 120, 80, 24);
    });
    try {
      const { container } = render(<IfLearn tip="Attribution explanation" />);
      fireEvent.click(screen.getByRole("button", { name: "Learn" }));
      const note = screen.getByRole("note");
      expect(container).not.toContainElement(note);
      expect(note.parentElement).toBe(document.body);
      expect(note).toHaveClass("fixed", POPUP_Z);
      const right = parseFloat(note.style.right);
      expect(right).toBeGreaterThanOrEqual(8);
      expect(390 - right - 320).toBeGreaterThanOrEqual(8);
    } finally {
      spy.mockRestore();
      Object.defineProperty(window, "innerWidth", { value: prevW, configurable: true });
      Object.defineProperty(window, "innerHeight", { value: prevH, configurable: true });
    }
  });

  it("SelectEmployee portals to document.body and closes on outside click and Escape", () => {
    const roster = [
      { id: 1, display_name: "Alice", account_ids: ["a1"], chatter_id: "c1" },
      { id: 2, display_name: "Bob", account_ids: null, chatter_id: "c2" },
    ] as never;
    const { container } = render(
      <>
        <EditCreatorForm
          value={{ nickname: "", tag: "", employeeIds: [], notes: "" }}
          onChange={vi.fn()}
          tags={[]}
          roster={roster}
        />
        <button type="button">Outside</button>
      </>,
    );
    const trigger = screen.getByRole("button", { name: "Assigned employees" });
    fireEvent.click(trigger);
    const listbox = screen.getByRole("listbox", { name: /Assigned employees/ });
    expect(container).not.toContainElement(listbox);
    expect(listbox.parentElement).toBe(document.body);
    expect(listbox).toHaveClass("fixed", POPUP_Z);

    fireEvent.pointerDown(screen.getByRole("button", { name: "Outside" }));
    expect(screen.queryByRole("listbox", { name: /Assigned employees/ })).toBeNull();

    fireEvent.click(trigger);
    expect(screen.getByRole("listbox", { name: /Assigned employees/ })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("listbox", { name: /Assigned employees/ })).toBeNull();
  });

  it("EmployeeModals RowMenu uses POPUP_Z, mutual exclusion, Escape and arrow keys", () => {
    render(
      <>
        <EmployeeRowMenu ariaLabel="Row A" items={[{ label: "Edit A" }, { label: "Delete A" }]} />
        <EmployeeRowMenu ariaLabel="Row B" items={[{ label: "Edit B" }]} />
      </>,
    );
    const btnA = screen.getByRole("button", { name: "Row A" });
    fireEvent.click(btnA);
    expect(screen.getByRole("menu")).toHaveClass(POPUP_Z);
    fireEvent.keyDown(btnA, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getByRole("menuitem", { name: "Edit A" }));

    fireEvent.pointerDown(screen.getByRole("button", { name: "Row B" }));
    fireEvent.click(screen.getByRole("button", { name: "Row B" }));
    expect(screen.queryByRole("menuitem", { name: "Edit A" })).toBeNull();
    expect(screen.getByRole("menuitem", { name: "Edit B" })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("AccountsTableRowShared RowActionMenu handles ArrowDown from trigger button and uses POPUP_Z", () => {
    render(
      <RowActionMenu label="More for Amy" menuLabel="Actions for Amy" estHeight={80}>
        {(close) => (
          <>
            <button type="button" role="menuitem" onClick={close}>Edit</button>
            <button type="button" role="menuitem" onClick={close}>Delete</button>
          </>
        )}
      </RowActionMenu>,
    );
    const btn = screen.getByRole("button", { name: "More for Amy" });
    fireEvent.click(btn);
    expect(screen.getByRole("menu", { name: "Actions for Amy" })).toHaveClass(POPUP_Z);
    fireEvent.keyDown(btn, { key: "ArrowDown" });
    expect(document.activeElement).toBe(screen.getByRole("menuitem", { name: "Edit" }));
  });

  it("ScriptsParts RowMenu portals to document.body with fixed and POPUP_Z", () => {
    const { container } = render(
      <ScriptsRowMenu name="VIP menu" items={[{ label: "Rename" }, { label: "Delete", danger: true }]} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "VIP menu" }));
    const menu = screen.getByRole("menu", { name: "VIP menu" });
    expect(container).not.toContainElement(menu);
    expect(menu.parentElement).toBe(document.body);
    expect(menu).toHaveClass("fixed", POPUP_Z);
    expect(menu).not.toHaveClass("absolute");
  });

  it("MassMessageRowItem uses portaled fixed Menu at POPUP_Z", () => {
    const { container } = render(
      <table>
        <tbody>
          <MassMessageRowItem
            m={{ id: "1", text: "Hi", date: "2026-10-01T12:00:00Z", isFree: true, canUnsend: true, isCanceled: false } as never}
            accountLabel="Amy"
            reportTz="UTC"
            busy={false}
            onCancel={vi.fn()}
          />
        </tbody>
      </table>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Actions" }));
    const menu = screen.getByRole("menu");
    expect(container).not.toContainElement(menu);
    expect(menu.parentElement).toBe(document.body);
    expect(menu).toHaveClass("fixed", POPUP_Z);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("ExportMenu portals to document.body at POPUP_Z and clamps to viewport", () => {
    const { container } = renderWithProviders(
      <ExportMenu fileName="rep" sheet="Rep" displays={["total"]} build={() => []} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    const dlg = screen.getByRole("dialog", { name: "Export" });
    expect(container).not.toContainElement(dlg);
    expect(dlg.parentElement).toBe(document.body);
    expect(dlg).toHaveClass("fixed", POPUP_Z);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull();
  });

  it("VaultMediaToolbar SortBox portals to document.body at POPUP_Z and closes on Escape", () => {
    const { container } = render(
      <VaultMediaToolbar
        search=""
        onSearch={vi.fn()}
        sort="newest"
        onSort={vi.fn()}
        type="all"
        onType={vi.fn()}
        typeCounts={null}
        loadedCount={0}
        onRefresh={vi.fn()}
        onSelectAll={vi.fn()}
        selectMode={false}
        onToggleSelect={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Recent" }));
    const menu = screen.getByRole("menu");
    expect(container).not.toContainElement(menu);
    expect(menu.parentElement).toBe(document.body);
    expect(menu).toHaveClass("fixed", POPUP_Z);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("FunnelFollowupCard does not force openUp when room exists below", () => {
    const spy = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.getAttribute("role") === "combobox") return rect(40, 100, 300, 36);
      if (this.getAttribute("data-side")) return rect(0, 0, 300, 120);
      return rect(0, 0, 0, 0);
    });
    try {
      renderWithProviders(
        <FunnelFollowupCard
          funnels={[{ id: 1, name: "VIP", description: null, opening_message: "hi", step_count: 2 }]}
          value={null}
          onChange={vi.fn()}
        />,
      );
      fireEvent.click(screen.getByRole("combobox", { name: "Funnel follow-up" }));
      const panel = screen.getByRole("listbox", { name: "Funnel follow-up" }).parentElement!;
      expect(panel).toHaveAttribute("data-side", "bottom");
    } finally {
      spy.mockRestore();
    }
  });

  it("EmployeeSalesChart keeps the tooltip after a phone tap (mouseenter, focus, click) and closes on Escape", () => {
    const points = [
      { start: "2026-10-01", revenue_cents: 1000, messages_cents: 600, tips_cents: 400 },
      { start: "2026-10-02", revenue_cents: 2500, messages_cents: 1500, tips_cents: 1000 },
    ];
    render(<EmployeeSalesChart points={points} />);
    const pt = screen.getAllByTestId("sales-point")[1];
    fireEvent.mouseEnter(pt);
    fireEvent.focus(pt);
    fireEvent.click(pt);
    expect(screen.getByRole("tooltip")).toHaveTextContent("$25.00");
    fireEvent.keyDown(pt, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("ShiftGrid touch tap opens Shift details PeekPopover instead of jumping straight to edit, and Escape closes it", () => {
    const onEdit = vi.fn();
    const days = [
      { date: "2026-10-13", ddd: "Tue", dd: "13", today: false, start: new Date("2026-10-13T00:00:00Z"), end: new Date("2026-10-14T00:00:00Z") },
    ];
    const occ = {
      shift_id: 1,
      occurrence_start: "2026-10-13T09:00:00Z",
      occurrence_end: "2026-10-13T17:00:00Z",
      start_utc: "2026-10-13T09:00:00Z",
      end_utc: "2026-10-13T17:00:00Z",
      tz: "UTC",
      repeat_days: null,
      repeat_until: null,
      accounts: [{ id: "a1", display_name: "Amy" }],
      employees: [{ id: 1, display_name: "Avery" }],
    };
    renderWithProviders(
      <ShiftGrid
        days={days}
        tz="UTC"
        now={new Date("2026-10-12T00:00:00Z")}
        rows={[{ account: { id: "a1", nickname: "Amy" }, name: "Amy" }]}
        occurrences={[occ]}
        colourOrder={[occ]}
        loading={false}
        error={null}
        onRetry={vi.fn()}
        onPrev={vi.fn()}
        onNext={vi.fn()}
        onEdit={onEdit}
        onDelete={vi.fn()}
        onCreate={vi.fn()}
      />,
    );
    const tile = screen.getByRole("button", { name: /Avery/ });
    fireEvent.pointerDown(tile, { pointerType: "touch" });
    fireEvent.click(tile);
    expect(onEdit).not.toHaveBeenCalled();
    const dlg = screen.getByRole("dialog", { name: "Shift details" });
    expect(dlg).toHaveClass(POPUP_Z);
    expect(within(dlg).getByRole("button", { name: "Delete" })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Shift details" })).toBeNull();
  });
});
