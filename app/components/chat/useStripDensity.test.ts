import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { createElement, useRef } from "react";

import { nextLevel, useStripDensity } from "./useStripDensity";

describe("nextLevel", () => {
  it.each([
    [0, false, false, 0],
    [0, true, false, 1],
    [1, true, false, 2],
    [2, true, false, 2],
    [2, false, true, 0],
    [1, true, true, 0],
  ])("level %i overflowing %s reset %s → %i", (level, over, reset, want) => {
    expect(nextLevel(level, over, reset)).toBe(want);
  });
});


afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("expands after its container widens and compacts after badge text changes", async () => {
  let resize: () => void = () => {};
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resize = callback; }
    observe() {}
    disconnect() {}
  });

  const densities: string[] = [];
  let width = 60;
  let naturalWidth = 100;
  function Strip({ badge }: { badge: string }) {
    const ref = useRef<HTMLDivElement | null>(null);
    const density = useStripDensity(ref);
    densities.push(density);
    return createElement("div", {
      role: "tablist",
      "data-density": density,
      ref: (node: HTMLDivElement | null) => {
        ref.current = node;
        if (!node) return;
        Object.defineProperties(node, {
          clientWidth: { configurable: true, get: () => width },
          scrollWidth: { configurable: true, get: () => node.dataset.density === "full" ? naturalWidth : 50 },
        });
      },
    }, createElement("span", null, badge));
  }

  const view = render(createElement(Strip, { badge: "9" }));
  const strip = screen.getByRole("tablist");
  expect(strip).toHaveAttribute("data-density", "icon");
  densities.length = 0;
  view.rerender(createElement(Strip, { badge: "8" }));
  await act(async () => {});
  expect(densities).toEqual(["icon"]);
  width = 110;
  act(() => resize());
  expect(strip).toHaveAttribute("data-density", "full");
  naturalWidth = 120;
  view.rerender(createElement(Strip, { badge: "100" }));
  act(() => resize());
  expect(strip).toHaveAttribute("data-density", "icon");
});
