import { useLayoutEffect, useState, type RefObject } from "react";

export const DENSITIES = ["full", "icon", "tight"] as const;
export type Density = (typeof DENSITIES)[number];

export function nextLevel(level: number, overflowing: boolean, reset: boolean): number {
  if (reset) return 0;
  return overflowing && level < DENSITIES.length - 1 ? level + 1 : level;
}

export function useStripDensity(ref: RefObject<HTMLElement | null>): Density {
  const [level, setLevel] = useState(0);
  useLayoutEffect(() => {
    const strip = ref.current;
    if (!strip) return;
    const measure = () => [
      strip.clientWidth, strip.scrollWidth,
      ...Array.from(strip.children, (child) => child.getBoundingClientRect().width),
    ];
    let widths = measure();
    const update = (reset = false) => {
      const next = nextLevel(level, strip.scrollWidth > strip.clientWidth + 1, reset && level > 0);
      if (next !== level) setLevel(next);
    };
    update();

    const resize = new ResizeObserver(() => {
      const current = measure();
      if (current.length === widths.length && current.every((width, i) => width === widths[i])) return;
      widths = current;
      update(true);
    });
    const observe = () => {
      resize.disconnect();
      resize.observe(strip);
      for (const child of strip.children) resize.observe(child);
    };
    observe();

    const content = new MutationObserver(() => {
      observe();
      update(true);
    });
    content.observe(strip, { childList: true });

    return () => {
      resize.disconnect();
      content.disconnect();
    };
  }, [ref, level]);
  return DENSITIES[level];
}
