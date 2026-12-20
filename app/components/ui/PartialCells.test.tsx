import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { PartialCells, retryFailed } from "./PartialCells";

describe("PartialCells", () => {
  it("shows the label and a Retry that calls onRetry", async () => {
    const onRetry = vi.fn();
    render(<PartialCells cells={["s03"]} onRetry={onRetry} />);
    expect(screen.getByRole("status")).toHaveTextContent("Partial data · s03 unavailable");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("no onRetry: label only, no button", () => {
    render(<PartialCells cells={["s03"]} />);
    expect(screen.getByRole("status")).toHaveTextContent("Partial data · s03 unavailable");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("retryFailed refetches only the reads that came back partial", () => {
    const a = { data: { failedCells: ["s03"] }, refetch: vi.fn() };
    const b = { data: {}, refetch: vi.fn() };
    const c = { data: undefined, refetch: vi.fn() };
    retryFailed(a, b, c)();
    expect([a.refetch, b.refetch, c.refetch].map((f) => f.mock.calls.length)).toEqual([1, 0, 0]);
  });

  it("no failed Cells: renders nothing, even with onRetry", () => {
    const { container } = render(<PartialCells cells={[]} onRetry={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });
});
