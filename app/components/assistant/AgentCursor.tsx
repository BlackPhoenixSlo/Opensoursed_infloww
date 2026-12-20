"use client";


import { cn } from "@/lib/utils";

export interface CursorState {
  x: number;
  y: number;
  label: string;
  clicks: number;
}

export function AgentCursor({ cursor }: { cursor: CursorState }) {
  return (
    <div
      data-agent-cursor
      aria-hidden
      className={cn(
        "pointer-events-none fixed left-0 top-0 z-[2100]",
        "transition-transform duration-300 ease-in-out motion-reduce:transition-none",
      )}
      style={{ transform: `translate(${Math.round(cursor.x)}px, ${Math.round(cursor.y)}px)` }}
    >
      {cursor.clicks > 0 && (
        <span
          key={cursor.clicks}
          className="absolute -left-3 -top-3 h-6 w-6 rounded-full bg-[#3563ff]/40 motion-safe:animate-ping [animation-iteration-count:1]"
        />
      )}
      <svg viewBox="0 0 24 24" className="relative h-6 w-6 drop-shadow-[0_2px_4px_rgba(0,0,0,0.45)]">
        <path d="M3 2l7.5 19 2.6-7.4L20.5 11z" fill="#111" stroke="#fff" strokeWidth="1.6" strokeLinejoin="round" />
      </svg>
      {cursor.label && (
        <span className="absolute left-5 top-5 whitespace-nowrap rounded-full border border-border bg-panel px-2.5 py-1 text-[12px] font-medium text-fg shadow-lg">
          {cursor.label}
        </span>
      )}
    </div>
  );
}
