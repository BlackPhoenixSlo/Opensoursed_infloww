"use client";


import { useEffect, useRef, useState } from "react";

import type { LiveMeter as Meter } from "@/lib/training";
import { cn } from "@/lib/utils";
import { BARS, barWord, MoodFace, moodOf } from "../meterWords";

function Bar({ label, value, prev, color, trainer }: { label: string; value: number; prev: number | undefined; color: string; trainer: boolean }) {
  const d = prev === undefined ? 0 : value - prev;
  const w = barWord(value);
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2">
        <span className="whitespace-nowrap text-[11px] font-semibold text-fg">{label}</span>
        {trainer ? (
          <span className="flex items-baseline gap-1.5 tabular-nums">
            <span className="text-[12px] font-bold text-fg">{value}</span>
            {Math.abs(d) >= 3 && <span className={cn("text-[11px] font-bold", d > 0 ? "text-ok" : "text-err")}>{d > 0 ? `+${d}` : d}</span>}
          </span>
        ) : (
          <span className={cn("text-[11px] font-semibold", w.tone)}>{w.word}</span>
        )}
      </div>
      <span className="h-2 w-full overflow-hidden rounded-full bg-[var(--inf-rule,var(--color-border))]" role="img"
        aria-label={`${label}: ${trainer ? `${value} of 100` : w.word}${Math.abs(d) >= 3 ? (d > 0 ? ", went up" : ", went down") : ""}`}>
        <span className="block h-full rounded-full transition-[width,background-color] duration-700 ease-[cubic-bezier(.2,.8,.2,1)]"
          style={{ width: `${Math.max(4, Math.min(100, value))}%`, backgroundColor: color }} />
      </span>
    </div>
  );
}

export function LiveMeter({ meter, trainer }: { meter: Meter; trainer: boolean }) {
  const prev = useRef<Meter | null>(null);
  const [last, setLast] = useState<Meter | null>(null);
  useEffect(() => {
    if (prev.current && prev.current.turn !== meter.turn) setLast(prev.current);
    prev.current = meter;
  }, [meter]);
  const before = last && last.turn !== meter.turn ? last : null;
  const m = moodOf(meter.mood);
  return (
    <section aria-label="His mood" className="border-b border-[var(--inf-rule,var(--color-border))] px-5 py-3 transition-colors duration-700"
      style={{ backgroundColor: m.soft }}>
      <div className="flex items-center gap-3">
        <span role="status" aria-live="polite"
          className="flex shrink-0 items-center gap-2 rounded-full py-1 pl-1 pr-3.5 text-[14px] font-bold text-white shadow-sm transition-colors duration-700"
          style={{ backgroundColor: m.color }}>
          <MoodFace mood={m.word} />
          {m.word.charAt(0).toUpperCase() + m.word.slice(1)}
        </span>
        <span className="min-w-0 flex-1 truncate text-[12px] text-fg-dim">{m.line}</span>
        {trainer && typeof meter.chance === "number" && (
          <span className="flex shrink-0 items-baseline gap-1.5" title="His chance of buying the next set you send">
            <span className="text-[18px] font-bold tabular-nums" style={{ color: m.color }}>{meter.chance}%</span>
            <span className="text-[11px] text-fg-dim">buys next set</span>
          </span>
        )}
      </div>
      <div className="mt-2.5 grid grid-cols-4 gap-x-6">
        {BARS.map((b) => (
          <Bar key={b.key} label={b.label} value={meter[b.key]} prev={before ? before[b.key] : undefined} color={m.color} trainer={trainer} />
        ))}
      </div>
    </section>
  );
}
