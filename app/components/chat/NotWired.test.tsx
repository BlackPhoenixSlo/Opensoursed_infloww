import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NOTE_MS, NotWiredNote, useGreyTap } from "./NotWired";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function GreyButton({ label, reason, code }: { label: string; reason: string; code?: string }) {
  const tap = useGreyTap(reason, code);
  return (
    <span>
      <button type="button" aria-label={label} {...tap.props}>{label}</button>
      <NotWiredNote open={tap.open}>{reason}</NotWiredNote>
    </span>
  );
}

const notes = () => screen.queryAllByRole("status").map((n) => n.textContent);

describe("NotWired tap notes", () => {
  it("one note on screen: a tap elsewhere closes the last, and it closes itself after NOTE_MS", () => {
    vi.useFakeTimers();
    render(<>
      <GreyButton label="Pin" reason="Pinning is unavailable on this platform" />
      <GreyButton label="Like" reason="Liking is unavailable on this platform" />
    </>);
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    expect(notes()).toEqual(["Pinning is unavailable on this platform"]);
    fireEvent.click(screen.getByRole("button", { name: "Like" }));
    expect(notes()).toEqual(["Liking is unavailable on this platform"]);
    act(() => { vi.advanceTimersByTime(NOTE_MS - 1); });
    expect(notes()).toEqual(["Liking is unavailable on this platform"]);
    act(() => { vi.advanceTimersByTime(1); });
    expect(notes()).toEqual([]);
  });

  it("an unmounted note's owner frees the slot for the next tap", () => {
    const a = render(<GreyButton label="Pin" reason="Pinning unavailable" />);
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    a.unmount();
    render(<GreyButton label="Like" reason="Liking unavailable" />);
    expect(notes()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Like" }));
    expect(notes()).toEqual(["Liking unavailable"]);
  });

  it("titles with the plain sentence and keeps the code in data-oi-reason", () => {
    render(<GreyButton label="Search" reason="Search unavailable" code="cap:search" />);
    const b = screen.getByRole("button", { name: "Search" });
    expect(b).toHaveAttribute("aria-disabled", "true");
    expect(b).toHaveAttribute("title", "Search unavailable");
    expect(b).toHaveAttribute("data-oi-reason", "cap:search");
  });

  it("a note never runs wider than the viewport", () => {
    render(<GreyButton label="Pin" reason="Pinning unavailable" />);
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    expect(screen.getByRole("status").className).toContain("max-w-[calc(100vw-1rem)]");
  });
});
