import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("@/lib/appliedSettings", () => ({ useWeekStart: () => "monday" }));

import { ChargebacksChart, EarningsHeatmap } from "@/components/home/CreatorPerfCharts";
import { Donut, TrendBars } from "@/components/home/ReportsCharts";
import { LineChart } from "@/components/stats/chart";
import { clampTooltipPos } from "@/components/stats/ChartTooltip";
import { EmployeeOverviewCharts } from "@/components/stats/EmployeeReportCharts";

describe("clampTooltipPos", () => {
  it("places tooltip to the right when space allows", () => {
    expect(clampTooltipPos({ x: 100, y: 120, width: 900, height: 300 })).toEqual({ left: 112, top: 104 });
  });

  it("flips tooltip to the left near the right edge", () => {
    expect(clampTooltipPos({ x: 850, y: 120, width: 900, height: 300 })).toEqual({ left: 618, top: 104 });
  });

  it("clamps top and bottom inside container bounds", () => {
    expect(clampTooltipPos({ x: 100, y: 4, width: 900, height: 300 }).top).toBe(8);
    expect(clampTooltipPos({ x: 100, y: 295, width: 900, height: 300 }).top).toBe(196);
  });

  it("never overflows a narrow container", () => {
    expect(clampTooltipPos({ x: 100, y: 50, width: 160, height: 60 })).toEqual({ left: 0, top: 0 });
  });
});

describe("Chart floating tooltips and hover highlights", () => {
  afterEach(cleanup);

  it("LineChart shows floating tooltip and vertical guide on hover, focus, tap, and dismisses on blur/Escape/leave", () => {
    const { container } = render(
      <LineChart
        labels={["Nov 4", "Nov 11", "Nov 18"]}
        message=""
        partial={[undefined, undefined, "1 of 7 days"]}
        lines={[{ name: "Tips", color: "#3467ff", values: [500, 600, 100] }]}
      />,
    );
    const targets = container.querySelectorAll("[data-testid='chart-hover']");
    expect(screen.queryByRole("tooltip")).toBeNull();

    fireEvent.mouseEnter(targets[2]);
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Nov 18 (1 of 7 days)");
    expect(tip.textContent).toContain("Tips: 100");
    expect(container.querySelector("[data-testid='chart-guide']")).not.toBeNull();

    fireEvent.mouseLeave(container.firstElementChild!);
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(container.querySelector("[data-testid='chart-guide']")).toBeNull();

    fireEvent.focus(targets[1]);
    expect(screen.getByRole("tooltip").textContent).toContain("Nov 11");
    fireEvent.keyDown(targets[1], { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();

    fireEvent.click(targets[0]);
    expect(screen.getByRole("tooltip").textContent).toContain("Nov 4");
    fireEvent.click(targets[0]);
    expect(screen.getByRole("tooltip").textContent).toContain("Nov 4");
    fireEvent.pointerDown(targets[1]);
    expect(screen.getByRole("tooltip").textContent).toContain("Nov 4");
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(container.querySelector("title")).toBeNull();
    expect(targets[2].getAttribute("aria-label")).toBe("Nov 18 (1 of 7 days)\nTips: 100");
  });

  it("a tap (mouseenter then click) and a click on a hovered point keep the tooltip open", () => {
    const { container } = render(
      <LineChart labels={["Nov 4", "Nov 11"]} message="" lines={[{ name: "Tips", color: "#3467ff", values: [500, 600] }]} />,
    );
    const targets = container.querySelectorAll("[data-testid='chart-hover']");
    fireEvent.mouseEnter(targets[1]);
    fireEvent.click(targets[1]);
    expect(screen.getByRole("tooltip").textContent).toContain("Nov 11");
  });

  it("TrendBars shows floating tooltip and hover highlight without native SVG title", () => {
    const { container } = render(
      <TrendBars
        message=""
        points={[
          { label: "Oct 1", value: 10000 },
          { label: "Oct 2", value: 15000 },
        ]}
      />,
    );
    expect(container.querySelector("title")).toBeNull();
    const targets = container.querySelectorAll("[data-testid='chart-hover']");
    fireEvent.mouseEnter(targets[1]);
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Oct 2");
    expect(tip.textContent).toContain("Earnings $150");
    expect(tip.textContent).toContain("Growth 50.00%");
    expect(container.querySelector("[data-testid='chart-guide']")).not.toBeNull();
  });

  it("Donut shows floating tooltip with slice label, amount, and percentage on hover and focus", () => {
    const { container } = render(
      <Donut
        perf
        slices={[
          { color: "#3467ff", cents: 30000, label: "Subscription" },
          { color: "#2ad4ac", cents: 10000, label: "Tips" },
        ]}
      />,
    );
    const slices = container.querySelectorAll("[data-testid='donut-slice']");
    expect(slices).toHaveLength(2);
    fireEvent.mouseEnter(slices[0]);
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Subscription");
    expect(tip.textContent).toContain("$300");
    expect(tip.textContent).toContain("75.00%");

    fireEvent.focus(slices[1]);
    expect(screen.getByRole("tooltip").textContent).toContain("Tips");
    expect(screen.getByRole("tooltip").textContent).toContain("25.00%");
  });

  it("EarningsHeatmap shows floating tooltip and cell outline on hover and tap", () => {
    const { container } = render(
      <EarningsHeatmap cells={[{ weekday: 1, hour: 21, value: 20000 }]} message="" />,
    );
    expect(container.querySelector("title")).toBeNull();
    const cell = screen.getByRole("img", { name: "Mon 9 PM: $200" });
    fireEvent.mouseEnter(cell);
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Mon 9 PM");
    expect(tip.textContent).toContain("Total sales $200");
    expect(cell.getAttribute("stroke")).toBe("var(--color-fg)");

    fireEvent.click(cell);
    expect(screen.getByRole("tooltip").textContent).toContain("Mon 9 PM");
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("ChargebacksChart shows floating tooltip and vertical guide on hover", () => {
    const { container } = render(
      <ChargebacksChart
        message=""
        points={[
          { label: "Oct 12", value: 2500 },
          { label: "Oct 13", value: 5000 },
        ]}
      />,
    );
    expect(container.querySelector("title")).toBeNull();
    const targets = container.querySelectorAll("[data-testid='chart-hover']");
    fireEvent.mouseEnter(targets[1]);
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Oct 13");
    expect(tip.textContent).toContain("Chargebacks $50");
    expect(container.querySelector("[data-testid='chart-guide']")).not.toBeNull();
  });

  it("EmployeeSalesBars shows floating tooltip and hover band on hover", () => {
    const { container } = render(
      <EmployeeOverviewCharts
        bucket="day"
        error={false}
        rows={[]}
        rowsPending={false}
        data={{
          bucket: "day",
          attribution_fallback: null,
          series: [
            { start: "2026-10-01", sales_cents: 12500, direct_messages_sent: 0, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 0 },
            { start: "2026-10-02", sales_cents: 25000, direct_messages_sent: 0, direct_ppvs_sent: 0, ppvs_unlocked: 0, fans_chatted: 0 },
          ],
          by_employee: {},
        }}
      />,
    );
    const targets = container.querySelectorAll("[data-testid='chart-hover']");
    fireEvent.mouseEnter(targets[1]);
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Oct 2");
    expect(tip.textContent).toContain("Employee sales: $250");
    expect(container.querySelector("[data-testid='chart-guide']")).not.toBeNull();
    expect(container.querySelector("title")).toBeNull();
    expect(targets[1].getAttribute("aria-label")).toBe("Oct 2: $250");
  });
});
