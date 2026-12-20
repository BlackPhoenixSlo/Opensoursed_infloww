import { afterEach, describe, expect, it, vi } from "vitest";
import { useRef } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { EmployeeSalesChart, labelled } from "@/components/home/EmployeeSalesChart";
import { usePopupDismiss } from "@/hooks/usePopupDismiss";

function OpenPopup({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  usePopupDismiss(ref, true, onClose);
  return <div ref={ref}>open</div>;
}

describe("labelled", () => {
  it.each([
    ["phone, 30 days: the last day, then every 10th back", 30, 220, [9, 19, 29]],
    ["desktop, 30 days: every 3rd back from the last", 30, 837, [2, 5, 8, 11, 14, 17, 20, 23, 26, 29]],
    ["7 days with room: every day", 7, 837, [0, 1, 2, 3, 4, 5, 6]],
    ["one day", 1, 220, [0]],
    ["none", 0, 220, []],
  ] as const)("%s", (_name, n, w, want) => expect(labelled(n, w)).toEqual(want));
});

describe("EmployeeSalesChart", () => {
  afterEach(cleanup);
  it("names the last day, end-anchored at the chart's edge", () => {
    const points = Array.from({ length: 30 }, (_, i) => ({
      start: new Date(Date.UTC(2026, 9, 20 + i)).toISOString().slice(0, 10),
      revenue_cents: 100 * i, messages_cents: 0, tips_cents: 0,
    }));
    const { container } = render(<EmployeeSalesChart points={points} />);
    const xs = Array.from(container.querySelectorAll("text")).filter((t) => /^(Oct|Nov) /.test(t.textContent ?? ""));
    expect(xs.at(-1)?.textContent).toBe("Nov 18");
    expect(xs.at(-1)?.getAttribute("text-anchor")).toBe("end");
  });

  it("formats points with cached Intl formatters instead of per-point toLocaleString", () => {
    const points = Array.from({ length: 30 }, (_, i) => ({
      start: new Date(Date.UTC(2026, 9, 20 + i)).toISOString().slice(0, 10),
      revenue_cents: 100 * (i + 1), messages_cents: 50 * i, tips_cents: 25 * i,
    }));
    const dtf = vi.spyOn(Intl, "DateTimeFormat");
    const nf = vi.spyOn(Intl, "NumberFormat");
    const toLocD = vi.spyOn(Date.prototype, "toLocaleDateString");
    const toLocN = vi.spyOn(Number.prototype, "toLocaleString");
    try {
      render(<EmployeeSalesChart points={points} />);
      expect(dtf).not.toHaveBeenCalled();
      expect(nf).not.toHaveBeenCalled();
      expect(toLocD).not.toHaveBeenCalled();
      expect(toLocN).not.toHaveBeenCalled();
    } finally {
      dtf.mockRestore();
      nf.mockRestore();
      toLocD.mockRestore();
      toLocN.mockRestore();
    }
  });

  it("hovering a point leaves another open popup open", () => {
    const onClose = vi.fn();
    const points = [
      { start: "2026-10-01", revenue_cents: 1000, messages_cents: 600, tips_cents: 400 },
      { start: "2026-10-02", revenue_cents: 2500, messages_cents: 1500, tips_cents: 1000 },
    ];
    render(<><OpenPopup onClose={onClose} /><EmployeeSalesChart points={points} /></>);
    fireEvent.mouseEnter(screen.getAllByTestId("sales-point")[0]);
    expect(screen.getByRole("tooltip")).toHaveTextContent("$10.00");
    expect(onClose).not.toHaveBeenCalled();
  });
});
