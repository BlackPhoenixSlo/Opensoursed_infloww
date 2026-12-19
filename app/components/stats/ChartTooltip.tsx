"use client";

import { type KeyboardEvent, type ReactNode, useCallback, useState } from "react";

export function clampTooltipPos({
  x, y, width, height, tipWidth = 220, tipHeight = 96, pad = 8, offset = 12,
}: {
  x: number; y: number; width: number; height: number;
  tipWidth?: number; tipHeight?: number; pad?: number; offset?: number;
}): { left: number; top: number } {
  const fitsRight = x + offset + tipWidth <= width - pad;
  const rawLeft = fitsRight ? x + offset : x - offset - tipWidth;
  const maxLeft = Math.max(0, width - tipWidth - pad);
  const minLeft = Math.min(pad, maxLeft);
  const left = Math.max(minLeft, Math.min(rawLeft, maxLeft));
  const maxTop = Math.max(0, height - tipHeight - pad);
  const minTop = Math.min(pad, maxTop);
  const top = Math.max(minTop, Math.min(y - 16, maxTop));
  return { left: Math.round(left), top: Math.round(top) };
}

export function useChartHover<T = number>() {
  const [active, setActive] = useState<T | null>(null);
  const clear = useCallback(() => setActive(null), []);
  const bind = useCallback(
    (id: T) => ({
      "data-chart-hover": "",
      tabIndex: 0,
      onMouseEnter: () => setActive(id),
      onFocus: () => setActive(id),
      onBlur: () => setActive(null),
      onClick: () => setActive((cur) => (cur === id ? null : id)),
      onKeyDown: (e: KeyboardEvent) => {
        if (e.key === "Escape") setActive(null);
      },
    }),
    [],
  );
  return {
    active,
    setActive,
    clear,
    containerProps: { onMouseLeave: clear },
    bind,
  };
}

export function ChartTooltip({
  x, y, width, height, tipWidth, tipHeight, children,
}: {
  x: number; y: number; width: number; height: number;
  tipWidth?: number; tipHeight?: number;
  children: ReactNode;
}) {
  const pos = clampTooltipPos({ x, y, width, height, tipWidth, tipHeight });
  return (
    <div
      role="tooltip"
      className="pointer-events-none absolute z-20 whitespace-pre-line rounded-md border border-border-light bg-[#303033]/95 px-3 py-2 text-[12px] leading-5 text-white shadow-lg"
      style={{ left: pos.left, top: pos.top, maxWidth: Math.max(120, width - 16) }}
    >
      {children}
    </div>
  );
}
