import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";

export const DENSITIES = ["full", "icon", "tight"] as const;
export type Density = (typeof DENSITIES)[number];

export function nextLevel(level: number, overflowing: boolean, reset: boolean): number {
  if (reset) return 0;
  return overflowing && level < DENSITIES.length - 1 ? level + 1 : level;
}

export function useStripDensity(ref: RefObject<HTMLElement | null>, signature: string): Density {
  const [level, setLevel] = useState(0);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const onResize = () => setWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const key = `${signature}|${width}`;
  const seen = useRef(key);
  useLayoutEffect(() => {
    const el = ref.current;
    const reset = seen.current !== key && level !== 0;
    seen.current = key;
    const next = nextLevel(level, !!el && el.scrollWidth > el.clientWidth + 1, reset);
    if (next !== level) setLevel(next);
  }, [ref, key, level]);
  return DENSITIES[level];
}
