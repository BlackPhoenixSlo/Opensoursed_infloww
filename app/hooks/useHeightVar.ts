import { useLayoutEffect, type RefObject } from "react";

export function useHeightVar(
  ref: RefObject<HTMLElement | null>,
  cssVar: string,
  targetRef?: RefObject<HTMLElement | null>,
  active = true,
): void {
  useLayoutEffect(() => {
    const el = ref.current;
    const target = targetRef ? targetRef.current : typeof document !== "undefined" ? document.documentElement : null;
    if (!active || !el || !target) return;
    const sync = () => {
      const h = Math.ceil(el.getBoundingClientRect().height);
      target.style.setProperty(cssVar, `${h}px`);
    };
    sync();
    if (typeof ResizeObserver === "undefined") {
      return () => { target.style.removeProperty(cssVar); };
    }
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => {
      ro.disconnect();
      target.style.removeProperty(cssVar);
    };
  }, [ref, cssVar, targetRef, active]);
}
