import { useEffect, useState } from "react";

export const LAND = "motion-safe:animate-[leak-land_0.45s_cubic-bezier(.16,1,.3,1)_both]";

export const PUMP_MS = 250;
export const PUMP_FAST_MS = 45;
export const PUMP_BURST = 40;

export const pumpDelay = (left: number): number => (left > PUMP_BURST ? PUMP_FAST_MS : PUMP_MS);

export function uniqueBy<T>(items: T[], key: (t: T) => string): T[] {
  const seen = new Set<string>();
  return items.filter((t) => {
    const k = key(t);
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

export const shownLine = (n: number) => `${n} shown`;

export function usePump(total: number, reduced: boolean): number {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (reduced || shown >= total) return;
    const t = setTimeout(() => setShown((n) => Math.min(n + 1, total)), pumpDelay(total - shown));
    return () => clearTimeout(t);
  }, [shown, total, reduced]);
  return reduced ? total : Math.min(shown, total);
}
