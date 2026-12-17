import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

import { fieldAction, initMassForm, type MassForm } from "./massMessageReducer";
import { SendToFilter } from "./SendToFilter";

afterEach(cleanup);

const setup = (over: Partial<MassForm> = {}, onlineLabel: string | null = null) => {
  const dispatch = vi.fn();
  render(<SendToFilter form={{ ...initMassForm("acc1"), ...over }} dispatch={dispatch} onlineLabel={onlineLabel} />);
  return dispatch;
};

describe("SendToFilter", () => {
  it("renders the four rows, collapsed from its header", () => {
    setup();
    for (const t of ["Total spend (excl. 20% fee)", "Tipped over", "Subscribed over", "Online fans"]) {
      expect(screen.getByText(t)).toBeInTheDocument();
    }
    expect(screen.getAllByText("$ 0")).toHaveLength(2);
    expect(screen.getByText("0 months")).toBeInTheDocument();
    const header = screen.getByRole("button", { name: "Filter" });
    expect(header).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(header);
    expect(header).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Tipped over")).toBeNull();
  });

  it.each<[string, string, Partial<MassForm>, ReturnType<typeof fieldAction>]>([
    ["Increase Total spend (excl. 20% fee)", "+", {}, fieldAction("minTotalSpent", "1")],
    ["Increase Tipped over", "+", { minTipped: "4" }, fieldAction("minTipped", "5")],
    ["Decrease Tipped over", "-", { minTipped: "4" }, fieldAction("minTipped", "3")],
    ["Decrease Total spend (excl. 20% fee)", "-", { minTotalSpent: "1" }, fieldAction("minTotalSpent", "")],
    ["Increase Subscribed over", "+", { subscribedOverMonths: "2" }, fieldAction("subscribedOverMonths", "3")],
  ])("%s dispatches a field action", (label, _sign, over, want) => {
    const dispatch = setup(over);
    fireEvent.click(screen.getByRole("button", { name: label }));
    expect(dispatch).toHaveBeenCalledWith(want);
  });

  it("steppers floor at 0", () => {
    const dispatch = setup();
    fireEvent.click(screen.getByRole("button", { name: "Decrease Subscribed over" }));
    expect(dispatch).not.toHaveBeenCalled();
  });

  it("shows set values", () => {
    setup({ minTotalSpent: "50", subscribedOverMonths: "1" });
    expect(screen.getByText("$ 50")).toBeInTheDocument();
    expect(screen.getByText("1 month")).toBeInTheDocument();
  });

  it("Online fans checkbox dispatches onlineOnly", () => {
    const dispatch = setup();
    fireEvent.click(screen.getByRole("checkbox", { name: "Online fans" }));
    expect(dispatch).toHaveBeenCalledWith(fieldAction("onlineOnly", true));
  });

  it.each<[boolean, string | null, string | null]>([
    [true, "12+ online · updated 19 min ago", "12+ online · updated 19 min ago"],
    [true, null, null],
    [false, "12", null],
  ])("online=%s count=%s -> %s", (onlineOnly, count, want) => {
    setup({ onlineOnly }, count);
    if (want) expect(screen.getByText(want)).toBeInTheDocument();
    else expect(screen.queryByText(/online/)).toBeNull();
  });

  it.each<[string, Partial<MassForm>, boolean]>([
    ["no filters", {}, false],
    ["online only: no cap", { onlineOnly: true }, false],
    ["a spend threshold", { minTotalSpent: "5" }, true],
    ["expired over", { expiredOverDays: "30" }, true],
  ])("1,000-fan hint: %s -> %s", (_n, over, shown) => {
    setup(over);
    expect(!!screen.queryByText("Spend, tip and subscribed filters send to at most 1,000 fans per Creator")).toBe(shown);
  });

  it.each([true, false])("Expired over carries the ExtraTag only when labelExtras=%s", (labelExtras) => {
    render(<SendToFilter form={initMassForm("acc1")} dispatch={vi.fn()} onlineLabel={null} labelExtras={labelExtras} />);
    const input = screen.getByLabelText("Expired over N days");
    const row = input.closest(`[title="${EXTRA_LABEL}"]`);
    expect(row !== null).toBe(labelExtras);
    expect(screen.queryAllByTitle(EXTRA_LABEL)).toHaveLength(labelExtras ? 2 : 0);
  });

  it("Expired over: typing 1..5 dispatches 1.5", () => {
    const dispatch = setup();
    fireEvent.change(screen.getByLabelText("Expired over N days"), { target: { value: "1..5" } });
    expect(dispatch).toHaveBeenCalledWith(fieldAction("expiredOverDays", "1.5"));
  });
});
