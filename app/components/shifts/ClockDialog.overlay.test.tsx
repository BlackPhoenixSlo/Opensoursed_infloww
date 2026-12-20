import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";
import ClockConfirmDialog from "./ClockConfirmDialog";
import ClockDialog from "./ClockDialog";

vi.mock("@/lib/shiftsClock", async (orig) => ({
  ...(await orig<typeof import("@/lib/shiftsClock")>()),
  useMyShifts: () => ({ data: { accounts: [], open_clocks: [] }, isLoading: false }),
  useClock: () => ({
    busy: false,
    error: null,
    clockInNow: vi.fn(),
    clockOutNow: vi.fn(),
  }),
}));

afterEach(cleanup);

describe("Clock Radix dialogs z-index", () => {
  it("ClockDialog uses z-50 overlay and z-[51] content", () => {
    renderWithProviders(<ClockDialog onClose={vi.fn()} />);
    const dialog = screen.getByRole("dialog", { name: "Clock in and out" });
    expect(dialog.className).toContain("z-[51]");
    const overlay = dialog.previousElementSibling as HTMLElement;
    expect(overlay.className).toContain("z-50");
  });

  it("ClockConfirmDialog uses z-50 overlay and z-[51] content", () => {
    render(<ClockConfirmDialog open clockedIn={false} onOpenChange={vi.fn()} onConfirm={vi.fn()} />);
    const dialog = screen.getByRole("dialog");
    expect(dialog.className).toContain("z-[51]");
    const overlay = dialog.previousElementSibling as HTMLElement;
    expect(overlay.className).toContain("z-50");
  });
});
