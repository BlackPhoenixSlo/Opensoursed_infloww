import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/components/stats/StatsReport", () => ({
  default: ({ view }: { view: string }) => <div data-testid="stats-report" data-view={view} />,
}));

import Page from "@/app/analytics/creator-reports/page";

describe("Analytics Creator reports page", () => {
  it("renders only the creator StatsReport; Left creators lives in its tab", () => {
    const { container } = render(<Page />);
    expect(screen.getByTestId("stats-report").getAttribute("data-view")).toBe("creator");
    expect(container.children).toHaveLength(1);
  });
});
