import { type CSSProperties, useRef, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { useAnchoredPanel } from "@/hooks/useAnchoredPanel";

const CONTENT_H = 400;
const rect = (top: number, height: number): DOMRect =>
  ({ left: 20, top, right: 220, bottom: top + height, width: 200, height, x: 20, y: top, toJSON: () => ({}) }) as DOMRect;

function Harness({ seen }: { seen: CSSProperties[] }) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const style = useAnchoredPanel(open, setOpen, triggerRef, panelRef, "left", { width: 200, height: 240 });
  seen.push(style);
  return (
    <>
      <button ref={triggerRef} type="button" onClick={() => setOpen((o) => !o)}>toggle</button>
      {open && <div ref={panelRef} data-testid="panel" style={style} />}
    </>
  );
}

function setViewport(height: number) {
  Object.defineProperty(window, "innerWidth", { value: 1024, configurable: true });
  Object.defineProperty(window, "innerHeight", { value: height, configurable: true });
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("useAnchoredPanel", () => {
  it("a reopen after a capped open measures the full height again, and closing resets the style", () => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      if (this.dataset.testid !== "panel") return rect(20, 20);
      const cap = parseFloat(this.style.maxHeight);
      return rect(0, Number.isNaN(cap) ? CONTENT_H : Math.min(CONTENT_H, cap));
    });
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this.dataset.testid === "panel" ? CONTENT_H : 0;
    });
    const seen: CSSProperties[] = [];
    render(<Harness seen={seen} />);
    const toggle = screen.getByRole("button", { name: "toggle" });

    setViewport(300);
    fireEvent.click(toggle);
    expect(screen.getByTestId("panel").style.maxHeight).toBe("252px");

    fireEvent.click(toggle);
    expect(seen.at(-1)).toMatchObject({ visibility: "hidden" });
    expect(seen.at(-1)).not.toHaveProperty("maxHeight");

    setViewport(1000);
    fireEvent.click(toggle);
    expect(screen.getByTestId("panel").style.maxHeight).toBe(`${CONTENT_H}px`);
  });
});
