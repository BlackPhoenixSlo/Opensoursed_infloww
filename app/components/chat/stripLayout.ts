import { useLayoutEffect, useState, type RefObject } from "react";

export type Density = "full" | "short" | "tight";
export type StripLayout = { density: Density; rows: 1 | 2; columns: number };
/** auto: two rows only when one row would hide every name; owner turns Rows on → two rows whenever full names do not fit. */
export type RowsPref = "auto" | "one" | "two";

export const TAB_MAX_PX = 260;
export const ONE_ROW_MIN_PX = 132;
export const SHORT_NAME_MIN_PX = 96;

export const REJOIN_MARGIN_PX = 36;

/** One row un-stacks the header controls, which narrows the strip; `wasTwo` adds a margin before rejoining so the strip cannot flap. */
export function stripLayout(width: number, count: number, pref: RowsPref, wasTwo = false): StripLayout {
  if (width <= 0 || count === 0) return { density: "full", rows: 1, columns: Math.max(count, 1) };
  const base = pref === "two" ? ONE_ROW_MIN_PX : pref === "auto" ? SHORT_NAME_MIN_PX : 0;
  const splitBelow = base && wasTwo ? base + REJOIN_MARGIN_PX : base;
  const rows = count > 1 && width / count < splitBelow ? 2 : 1;
  const columns = Math.ceil(count / rows);
  const perTab = width / columns;
  return { density: perTab >= ONE_ROW_MIN_PX ? "full" : perTab >= SHORT_NAME_MIN_PX ? "short" : "tight", rows, columns };
}

export function useStripWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const strip = ref.current;
    if (!strip) return;
    const read = () => setWidth(strip.clientWidth);
    read();
    const resize = new ResizeObserver(read);
    resize.observe(strip);
    return () => resize.disconnect();
  }, [ref]);
  return width;
}
