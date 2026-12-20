"use client";

import { type KeyboardEvent, type ReactNode, useCallback, useEffect, useId, useState } from "react";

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

export function useChartHover(n: number) {
  const id = useId();
  const [picked, setPicked] = useState<number | null>(null);
  const active = picked !== null && picked < n ? picked : null;
  useEffect(() => {
    if (picked === null) return;
    const outside = (e: PointerEvent) => {
      if (!(e.target instanceof Element && e.target.closest(`[data-chart-hover="${id}"]`))) setPicked(null);
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [picked, id]);
  const bind = useCallback(
    (i: number) => ({
      "data-chart-hover": id,
      tabIndex: 0,
      onMouseEnter: () => setPicked(i),
      onFocus: () => setPicked(i),
      onBlur: () => setPicked(null),
      onClick: () => setPicked(i),
      onKeyDown: (e: KeyboardEvent) => {
        if (e.key === "Escape") setPicked(null);
      },
    }),
    [id],
  );
  return { active, containerProps: { onMouseLeave: () => setPicked(null) }, bind };
}

type HoverBind = ReturnType<ReturnType<typeof useChartHover>["bind"]>;

export function HoverSlot({ cx, slot, top, bottom, label, bind }: {
  cx: number; slot: number; top: number; bottom: number; label: string; bind: HoverBind;
}) {
  return (
    <rect data-testid="chart-hover" x={cx - slot / 2} y={top} width={Math.max(slot, 1)} height={bottom - top}
      fill="transparent" aria-label={label} className="outline-none" {...bind} />
  );
}

export function GuideBand({ cx, slot, top, bottom }: { cx: number; slot: number; top: number; bottom: number }) {
  return (
    <rect data-testid="chart-guide" x={cx - slot / 2} y={top} width={slot} height={bottom - top}
      fill="currentColor" opacity={0.06} pointerEvents="none" />
  );
}

export function GuideLine({ x, top, bottom }: { x: number; top: number; bottom: number }) {
  return (
    <line data-testid="chart-guide" x1={x} x2={x} y1={top} y2={bottom} strokeWidth={1} strokeDasharray="3 3"
      style={{ stroke: "var(--color-border-strong, var(--color-border))" }} pointerEvents="none" />
  );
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
