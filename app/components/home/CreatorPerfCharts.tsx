"use client";


import { useId } from "react";

import { BlankChart, ChartAxes, ChartMessage, fmtUsd, niceMax, plotFrame, useChartWidth } from "@/components/stats/chart";
import { ChartTooltip, useChartHover } from "@/components/stats/ChartTooltip";
import { useWeekStart } from "@/lib/appliedSettings";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

export interface ChartPoint { label: string; value: number }

const BLUE = "#3467FF";
const PALE = "#EFF4FF";

function smoothPath(pts: [number, number][]): string {
  if (!pts.length) return "";
  let d = `M${pts[0][0].toFixed(2)},${pts[0][1].toFixed(2)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const [p0, p1, p2, p3] = [pts[i - 1] ?? pts[i], pts[i], pts[i + 1], pts[i + 2] ?? pts[i + 1]];
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    d += ` C${c1[0].toFixed(2)},${c1[1].toFixed(2)} ${c2[0].toFixed(2)},${c2[1].toFixed(2)} ${p2[0].toFixed(2)},${p2[1].toFixed(2)}`;
  }
  return d;
}

export interface HeatCell { weekday: number; hour: number; value: number }

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const HOURS = Array.from({ length: 24 }, (_, h) => `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`);

function heatColor(t: number): string {
  const [a, b] = [[0xef, 0xf4, 0xff], [0x34, 0x67, 0xff]];
  return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",")})`;
}

export function EarningsHeatmap({ cells, message, fmt = fmtUsd }: { cells: HeatCell[] | null; message: string; fmt?: (cents: number) => string }) {
  const [ref, W] = useChartWidth();
  const hover = useChartHover<string>();
  const weekStart = useWeekStart();
  const scaleId = `heat-${useId().replace(/[^\w-]/g, "")}`;
  const H = 500;
  const [L, R, T, B] = [48, W - 8, 8, H - 64];
  const days = weekStart === "sunday" ? [7, 1, 2, 3, 4, 5, 6] : [1, 2, 3, 4, 5, 6, 7];
  const at = new Map((cells ?? []).map((c) => [`${c.weekday} ${c.hour}`, c.value]));
  const max = Math.max(0, ...at.values());
  const [cw, ch] = [(R - L) / 24, (B - T) / 7];
  const stride = Math.max(1, Math.ceil(24 / Math.max(1, Math.floor((R - L) / 44))));
  const activeKey = cells ? hover.active : null;
  let activeInfo: { row: number; col: number; name: string; value: number } | null = null;
  if (activeKey) {
    const [rStr, cStr] = activeKey.split(":");
    const row = Number(rStr), col = Number(cStr);
    const d = days[row];
    if (d !== undefined && col >= 0 && col < 24) {
      activeInfo = { row, col, name: `${DAY_NAMES[d - 1]} ${HOURS[col]}`, value: at.get(`${d} ${col}`) ?? 0 };
    }
  }
  return (
    <div ref={ref} className="relative" {...hover.containerProps}>
      <ChartMessage message={cells ? "" : message} title={EXTRA_LABEL} />
      <svg width="100%" height={H} viewBox={`0 0 ${W} ${H}`} className="block" role="img" aria-label="Earnings heatmap chart">
        <g fontSize={12} style={{ fill: "var(--color-fg-dim)" }}>
          {days.map((d, row) => (
            <text key={d} x={L - 8} y={T + row * ch + ch / 2 + 4} textAnchor="end">{DAY_NAMES[d - 1]}</text>
          ))}
          {HOURS.map((h, i) => (i % stride ? null : (
            <text key={h} x={L + i * cw + cw / 2} y={B + 18} textAnchor="middle">{h}</text>
          )))}
        </g>
        {days.map((d, row) => HOURS.map((h, i) => {
          const v = at.get(`${d} ${i}`) ?? 0;
          const name = `${DAY_NAMES[d - 1]} ${h}`;
          const key = `${row}:${i}`;
          const box = { x: L + i * cw + 1, y: T + row * ch + 1, width: Math.max(0, cw - 2), height: Math.max(0, ch - 2) };
          if (!cells) return <rect key={name} {...box} fill={PALE} />;
          const isActive = activeKey === key;
          return (
            <rect
              key={name}
              {...box}
              fill={heatColor(max ? v / max : 0)}
              stroke={isActive ? "var(--color-fg)" : undefined}
              strokeWidth={isActive ? 1.5 : undefined}
              role="img"
              aria-label={`${name}: ${fmt(v)}`}
              className="outline-none"
              {...hover.bind(key)}
            />
          );
        }))}
        {cells && (
          <>
            <defs>
              <linearGradient id={scaleId}>
                <stop offset="0" stopColor={PALE} />
                <stop offset="1" stopColor={BLUE} />
              </linearGradient>
            </defs>
            <g fontSize={12} style={{ fill: "var(--color-fg-dim)" }}>
              <text x={(L + R) / 2 - 108} y={H - 12} textAnchor="end">{fmt(0)}</text>
              <rect x={(L + R) / 2 - 100} y={H - 24} width={200} height={14} rx={2} fill={`url(#${scaleId})`} />
              <text x={(L + R) / 2 + 108} y={H - 12}>{fmt(max)}</text>
            </g>
          </>
        )}
      </svg>
      {activeInfo && (
        <ChartTooltip
          x={L + activeInfo.col * cw + cw / 2}
          y={T + activeInfo.row * ch + ch / 2}
          width={W}
          height={H}
          tipWidth={180}
          tipHeight={64}
        >
          <div className="font-medium">{activeInfo.name}</div>
          <div>{`Total sales ${fmt(activeInfo.value)}`}</div>
        </ChartTooltip>
      )}
    </div>
  );
}

export function ChargebacksChart({ points, message, fmt = fmtUsd }: { points: ChartPoint[] | null; message: string; fmt?: (cents: number) => string }) {
  const [ref, W] = useChartWidth();
  const hover = useChartHover<number>();
  const H = 350;
  const f = plotFrame(W, H);
  const n = points?.length ?? 0;
  const max = niceMax(Math.max(1, ...(points ?? []).map((p) => p.value)), 4);
  const xAt = (i: number) => (n <= 1 ? (f.L + f.R) / 2 : f.L + (i / (n - 1)) * (f.R - f.L));
  const yAt = (v: number) => f.B - (v / max) * (f.B - f.T);
  const slot = (f.R - f.L) / Math.max(1, n - 1);
  const xy: [number, number][] = (points ?? []).map((p, i) => [xAt(i), yAt(p.value)]);
  const line = smoothPath(xy);
  const active = hover.active !== null && points && hover.active < n ? hover.active : null;
  return (
    <div ref={ref} className="relative" {...hover.containerProps}>
      <ChartMessage message={points ? "" : message} title={EXTRA_LABEL} />
      <svg width="100%" height={H} viewBox={`0 0 ${W} ${H}`} className="block" role="img" aria-label="Chargebacks chart">
        {!points ? <BlankChart W={W} H={H} /> : (
          <>
            <ChartAxes W={W} H={H} max={max} labels={points.map((p) => p.label)} xAt={xAt} fmt={fmt} />
            {n > 0 && <path d={`${line} L${xy[n - 1][0].toFixed(2)},${f.B} L${xy[0][0].toFixed(2)},${f.B} Z`} fill={PALE} />}
            {n > 0 && <path d={line} fill="none" stroke={BLUE} strokeWidth={5} strokeLinejoin="round" strokeLinecap="round" />}
            {active !== null && (
              <line
                data-testid="chart-guide"
                x1={xAt(active)}
                x2={xAt(active)}
                y1={f.T}
                y2={f.B}
                stroke={BLUE}
                strokeWidth={1}
                strokeDasharray="3 3"
                strokeOpacity={0.6}
                pointerEvents="none"
              />
            )}
            {points.map((p, i) => {
              const isActive = active === i;
              return (
                <g key={i}>
                  <rect
                    data-testid="chart-hover"
                    x={xAt(i) - slot / 2}
                    y={f.T}
                    width={Math.max(slot, 1)}
                    height={f.B - f.T}
                    fill="transparent"
                    aria-label={`${p.label}: ${fmt(p.value)}`}
                    className="outline-none"
                    {...hover.bind(i)}
                  />
                  <circle
                    cx={xAt(i)}
                    cy={yAt(p.value)}
                    r={isActive ? 5 : 6}
                    fill={isActive ? "white" : "transparent"}
                    stroke={isActive ? BLUE : undefined}
                    strokeWidth={isActive ? 2 : undefined}
                    role="img"
                    aria-label={`${p.label}: ${fmt(p.value)}`}
                    pointerEvents="none"
                  />
                </g>
              );
            })}
          </>
        )}
      </svg>
      {active !== null && points && (
        <ChartTooltip
          x={xAt(active)}
          y={yAt(points[active].value)}
          width={W}
          height={H}
          tipWidth={180}
          tipHeight={64}
        >
          <div className="font-medium">{points[active].label}</div>
          <div>{`Chargebacks ${fmt(points[active].value)}`}</div>
        </ChartTooltip>
      )}
    </div>
  );
}
