import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import { SchedulingCard } from "./SchedulingCard";

const UNSEND = "Auto-unsend after";

function setup(p: { value?: string; blocked?: string; canUnsend?: boolean; unsendAfterHours?: string } = {}) {
  const onChange = vi.fn();
  const onUnsend = vi.fn();
  const ui = (blocked = p.blocked) => (
    <SchedulingCard scope="acct1" value={p.value ?? ""} onChange={onChange} blocked={blocked} canUnsend={p.canUnsend}
      unsendAfterHours={p.unsendAfterHours ?? ""} onUnsendAfterHours={onUnsend} />
  );
  const { rerender } = render(ui());
  return { onChange, onUnsend, block: (why: string) => rerender(ui(why)) };
}

const mode = () => screen.getByLabelText("Schedule");
const choose = (label: "Immediately" | "Custom date") => {
  fireEvent.click(mode());
  fireEvent.click(screen.getByRole("option", { name: label }));
};
const dialog = () => screen.getByRole("dialog", { name: "Custom date" });

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date(2026, 11, 17, 2, 47)); });
afterEach(() => { cleanup(); vi.useRealTimers(); window.localStorage.clear(); });

describe("SchedulingCard", () => {
  it("defaults to Immediately with no date field and shows auto-unsend", () => {
    setup();
    expect(screen.getByText("Scheduling")).toBeInTheDocument();
    expect(mode()).toHaveTextContent("Immediately");
    expect(screen.queryByLabelText("Select date")).toBeNull();
    expect(screen.getByLabelText(UNSEND)).toBeInTheDocument();
  });

  it("Custom date opens the modal: tabs, calendar, past days off, today marked, hover date", () => {
    setup();
    choose("Custom date");
    const d = within(dialog());
    expect(d.getByRole("tab", { name: "December 17" })).toHaveAttribute("aria-selected", "true");
    expect(d.getByRole("tab", { name: "2:47 AM" })).toBeInTheDocument();
    expect(d.getByText("Dec 2026")).toBeInTheDocument();
    for (const w of ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]) expect(d.getByText(w)).toBeInTheDocument();
    expect(d.getByRole("button", { name: "2026-12-16" })).toBeDisabled();
    expect(d.getByRole("button", { name: "2026-12-17" })).toHaveAttribute("aria-current", "date");
    expect(d.getByRole("button", { name: "2026-12-18" })).toHaveAttribute("title", "2026-12-18");
    fireEvent.click(d.getByRole("button", { name: "Next month" }));
    expect(d.getByText("Jan 2027")).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Next year" }));
    expect(d.getByText("Jan 2028")).toBeInTheDocument();
    expect(screen.getByLabelText("Select date")).toHaveTextContent("Select date");
  });

  it("pick a day + time, Next writes the local schedule string", () => {
    const { onChange } = setup();
    choose("Custom date");
    const d = within(dialog());
    fireEvent.click(d.getByRole("button", { name: "2026-12-18" }));
    fireEvent.click(d.getByRole("tab", { name: "2:47 AM" }));
    fireEvent.click(d.getByRole("button", { name: "Hour 3" }));
    fireEvent.click(d.getByRole("button", { name: "Minute 05" }));
    fireEvent.click(d.getByRole("button", { name: "Meridiem PM" }));
    expect(d.getByRole("tab", { name: "3:05 PM" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(d.getByRole("button", { name: "Next" }));
    expect(onChange).toHaveBeenCalledWith("2026-12-18T15:05");
    expect(screen.queryByRole("dialog", { name: "Custom date" })).toBeNull();
  });

  it("Next stays off until the pick is in the future", () => {
    setup();
    choose("Custom date");
    expect(within(dialog()).getByRole("button", { name: "Next" })).toBeDisabled();
  });

  it("Cancel leaves the value unchanged and falls back to Immediately", () => {
    const { onChange } = setup();
    choose("Custom date");
    fireEvent.click(within(dialog()).getByRole("button", { name: "2026-12-18" }));
    fireEvent.click(within(dialog()).getByRole("button", { name: "Cancel" }));
    expect(onChange).not.toHaveBeenCalled();
    expect(mode()).toHaveTextContent("Immediately");
  });

  it("a set date shows in Select date, hides auto-unsend; Immediately clears it", () => {
    const { onChange } = setup({ value: "2026-12-18T15:05" });
    expect(mode()).toHaveTextContent("Custom date");
    expect(screen.getByLabelText("Select date")).toHaveTextContent("2026-12-18 3:05 PM");
    expect(screen.queryByLabelText(UNSEND)).toBeNull();
    choose("Immediately");
    expect(onChange).toHaveBeenCalledWith("");
  });

  it("Select date reopens the modal on the set date", () => {
    setup({ value: "2027-02-03T09:10" });
    fireEvent.click(screen.getByLabelText("Select date"));
    expect(within(dialog()).getByRole("tab", { name: "February 3" })).toBeInTheDocument();
    expect(within(dialog()).getByRole("tab", { name: "9:10 AM" })).toBeInTheDocument();
  });

  it("blocked grant: Custom date off with the reason; a pre-set date stays clearable", () => {
    const { onChange } = setup({ value: "2026-12-18T15:05", blocked: "No schedule grant" });
    expect(mode()).toBeDisabled();
    expect(mode().closest("[aria-disabled]")?.getAttribute("title")).toBe("No schedule grant");
    expect(screen.getByText("No schedule grant")).toBeInTheDocument();
    expect(screen.getByLabelText("Select date")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(onChange).toHaveBeenCalledWith("");
  });

  it("auto-unsend input reports typed hours", () => {
    const { onUnsend } = setup();
    fireEvent.change(screen.getByLabelText(UNSEND), { target: { value: "3h" } });
    expect(onUnsend).toHaveBeenCalledWith("3");
  });

  it("auto-unsend preset pills toggle hours and Clear resets", () => {
    const { onUnsend } = setup();
    expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();
    const six = screen.getByRole("button", { name: "6h" });
    expect(six).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(six);
    expect(onUnsend).toHaveBeenCalledWith("6");
    cleanup();
    const active = setup({ unsendAfterHours: "6" });
    const sixActive = screen.getByRole("button", { name: "6h" });
    expect(sixActive).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(sixActive);
    expect(active.onUnsend).toHaveBeenCalledWith("");
    active.onUnsend.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(active.onUnsend).toHaveBeenCalledWith("");
  });

  it("auto-unsend hides while the Custom date modal is open, and where the platform can't unsend", () => {
    setup();
    choose("Custom date");
    expect(screen.queryByLabelText(UNSEND)).toBeNull();
    cleanup();
    setup({ canUnsend: false });
    expect(screen.queryByLabelText(UNSEND)).toBeNull();
  });

  it("losing the schedule grant with the modal open: Next writes nothing", () => {
    const { onChange, block } = setup();
    choose("Custom date");
    fireEvent.click(within(dialog()).getByRole("button", { name: "2026-12-18" }));
    block("No schedule grant");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Next" }));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("Next re-checks the clock: a pick that went past while open is not written", () => {
    const { onChange } = setup();
    choose("Custom date");
    fireEvent.click(within(dialog()).getByRole("tab", { name: "2:47 AM" }));
    fireEvent.click(within(dialog()).getByRole("button", { name: "Minute 50" }));
    vi.setSystemTime(new Date(2026, 11, 17, 2, 51));
    fireEvent.click(within(dialog()).getByRole("button", { name: "Next" }));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("a predicted time already past once cut to the minute is not committed", () => {
    vi.setSystemTime(new Date(2026, 11, 17, 2, 47, 15));
    const last = new Date(2026, 11, 16, 2, 47).getTime();
    window.localStorage.setItem("chatterly:schedule:history:acct1",
      JSON.stringify([{ value: "2026-12-16T02:47", savedAt: last - (24 * 3600_000 + 30_000) }]));
    const { onChange } = setup();
    choose("Custom date");
    fireEvent.click(within(dialog()).getByTitle(/cadence/));
    expect(onChange).not.toHaveBeenCalled();
  });
});
