import { useLayoutEffect } from "react";

const counts = new Map<string, number>();

export function useRootAttr(attr: string, active = true): void {
  useLayoutEffect(() => {
    if (!active || typeof document === "undefined") return;
    const n = counts.get(attr) ?? 0;
    counts.set(attr, n + 1);
    if (n === 0) document.documentElement.setAttribute(attr, "");
    return () => {
      const left = (counts.get(attr) ?? 1) - 1;
      if (left > 0) { counts.set(attr, left); return; }
      counts.delete(attr);
      document.documentElement.removeAttribute(attr);
    };
  }, [attr, active]);
}
