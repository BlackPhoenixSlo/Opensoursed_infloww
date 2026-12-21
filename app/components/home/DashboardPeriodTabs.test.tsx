import { describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";

vi.mock("@/lib/appliedSettings", () => ({ useAppliedSettings: () => ({ isPending: false, data: { preferences: {} } }) }));

import { DashboardPeriodProvider, DashboardPeriodTabs } from "@/components/home/DashboardHeader";
import { renderWithProviders } from "@/test-utils";

describe("DashboardPeriodTabs", () => {
  it("on a phone the period labels may wrap inside their segment instead of running past the control's edge", () => {
    renderWithProviders(<DashboardPeriodProvider><DashboardPeriodTabs /></DashboardPeriodProvider>);
    const group = screen.getByRole("radiogroup", { name: "Period" });
    expect(within(group).getAllByRole("radio").length).toBeGreaterThanOrEqual(5);
    for (const cls of ["max-md:*:whitespace-normal", "max-md:*:h-auto"]) expect(group.className).toContain(cls);
  });
});
