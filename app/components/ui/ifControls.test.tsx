import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { IfInput } from "@/components/ui/ifControls";

afterEach(cleanup);

describe("IfInput", () => {
  it("renders a Clear search button when search, onClear, and non-empty value are set without changing height", () => {
    const onClear = vi.fn();
    const { container } = render(
      <IfInput search value="hello" onChange={() => {}} onClear={onClear} placeholder="Search" />,
    );
    expect(container.firstElementChild).toHaveClass("h-8");
    const btn = screen.getByRole("button", { name: "Clear search" });
    fireEvent.click(btn);
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("hides Clear search when value is empty or onClear is omitted", () => {
    const onClear = vi.fn();
    const { rerender, container } = render(
      <IfInput search value="" onChange={() => {}} onClear={onClear} placeholder="Search" />,
    );
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
    expect(container.querySelector("svg")).toBeInTheDocument();

    rerender(<IfInput search value="abc" onChange={() => {}} placeholder="Search" />);
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
    expect(container.querySelector("svg")).toBeInTheDocument();
  });

  it("hides Clear search when disabled or readOnly", () => {
    const onClear = vi.fn();
    const { rerender } = render(
      <IfInput search value="abc" onChange={() => {}} onClear={onClear} disabled />,
    );
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();

    rerender(<IfInput search value="abc" onChange={() => {}} onClear={onClear} readOnly />);
    expect(screen.queryByRole("button", { name: "Clear search" })).toBeNull();
  });

  it("supports md, lg, and xl heights", () => {
    const { container, rerender } = render(<IfInput search value="x" onChange={() => {}} onClear={() => {}} />);
    expect(container.firstElementChild).toHaveClass("h-8");

    rerender(<IfInput size="lg" search value="x" onChange={() => {}} onClear={() => {}} />);
    expect(container.firstElementChild).toHaveClass("h-9");

    rerender(<IfInput size="xl" search value="x" onChange={() => {}} onClear={() => {}} />);
    expect(container.firstElementChild).toHaveClass("h-10");
  });
});
