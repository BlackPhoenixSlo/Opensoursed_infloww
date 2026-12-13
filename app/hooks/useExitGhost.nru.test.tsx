import { cleanup, render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EXIT_GHOST } from "./layerMarks";
import { useExitGhost } from "./useExitGhost";

beforeEach(() => {
  window.matchMedia = vi.fn(() => ({ matches: false })) as unknown as typeof window.matchMedia;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function Layer({ open, keepMounted = false }: { open: boolean; keepMounted?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useExitGhost(open, ref);
  return (
    <div data-testid="host">
      <div data-testid="outside" />
      {(open || keepMounted) && (
        <div ref={ref} data-testid="layer">
          <div data-testid="inner-scroller">
            <span>row 1</span>
            <span>row 2</span>
          </div>
        </div>
      )}
    </div>
  );
}

describe("useExitGhost scoped scroll + read-before-insert (NRU)", () => {
  it("does not attach a document-level scroll listener or read scrollTop for outside scrollers", () => {
    const docAdd = vi.spyOn(document, "addEventListener");
    const { getByTestId } = render(<Layer open />);
    const scrollAdds = docAdd.mock.calls.filter(([type]) => type === "scroll");
    expect(scrollAdds).toHaveLength(0);

    const outside = getByTestId("outside");
    const readSpy = vi.spyOn(outside, "scrollTop", "get").mockReturnValue(120);
    outside.dispatchEvent(new Event("scroll"));
    expect(readSpy).not.toHaveBeenCalled();
  });

  it("avoids scrollTop layout reads during close and restores scrolled offset on ghost", () => {
    const { rerender, getByTestId } = render(<Layer open />);
    const inner = getByTestId("inner-scroller");
    inner.scrollTop = 95;
    inner.dispatchEvent(new Event("scroll"));

    let readsDuringClose = 0;
    const origDesc = Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop")!;
    vi.spyOn(Element.prototype, "scrollTop", "get").mockImplementation(function (this: Element) {
      readsDuringClose += 1;
      return origDesc.get!.call(this);
    });

    rerender(<Layer open={false} keepMounted />);
    expect(readsDuringClose).toBe(0);
    const ghost = document.querySelector(`.${EXIT_GHOST}`) as HTMLElement;
    expect(ghost).not.toBeNull();
    expect(origDesc.get!.call(ghost.querySelector('[data-testid="inner-scroller"]')!)).toBe(95);
  });
});
