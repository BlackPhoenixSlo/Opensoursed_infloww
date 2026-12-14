"use client";


import Link from "next/link";
import { ArrowLeft, Check, Eye, Info } from "lucide-react";

import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

const RIGHT_ICON = cn(MP.chatHeader.iconButton, "grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1");
const OPEN_NEW = cn(MP.chatHeader.openNew, "inline-flex items-center whitespace-nowrap hover:bg-bg-elev-1 disabled:opacity-40 disabled:cursor-not-allowed");

function Divider() {
  return <span aria-hidden className={cn(MP.chatHeader.divider, "flex-none bg-border")} />;
}

export function PracticeHeader({ demo, fan, presence, typing, facts, open, canSkip, scoring, endDisabled, insightsOpen,
  onSkip, onEnd, onToggleInsights, watchingLive, applicant = false }: {
  demo?: string;
  fan: string;
  presence: { online: boolean; text: string };
  typing: boolean;
  facts: string[];
  open: boolean;
  canSkip: boolean;
  scoring: boolean;
  endDisabled: boolean;
  insightsOpen: boolean;
  onSkip: () => void;
  onEnd: () => void;
  onToggleInsights: () => void;
  applicant?: boolean;
  watchingLive?: boolean;
}) {
  return (
    <header className="bg-[var(--inf-pane,var(--color-panel))]">
      <div className={cn(MP.chatHeader.bar, "relative grid content-center items-center border-[var(--inf-rule,var(--color-border))]")}>
        {applicant ? <span aria-hidden className={cn(MP.chatHeader.backButton, "col-start-1 row-start-1 row-end-3")} /> : (
          <Link href="/training" aria-label="Back to Training" title="Back to Training"
            className={cn(MP.chatHeader.backButton, "col-start-1 row-start-1 row-end-3 grid place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}>
            <ArrowLeft aria-hidden className={MP.chatHeader.back} />
          </Link>
        )}
        <div className="col-start-2 col-end-4 row-start-1 row-end-3 grid grid-cols-subgrid grid-rows-subgrid min-w-0">
          <span className={cn(MP.chatHeader.nameRow, "col-start-1 col-end-3 row-start-1 flex items-center min-w-0")}>
            <h1 className={cn(MP.chatHeader.name, "min-w-0 truncate")}>{fan}</h1>
            {demo && (
              <span title={demo} aria-label={demo}
                className="ml-2 shrink-0 rounded-full bg-warn px-2 text-xs font-semibold uppercase tracking-wide text-black">
                Demo fan
              </span>
            )}
          </span>
          <span className={cn(MP.chatHeader.status, "col-start-1 row-start-2 flex items-center min-w-0 whitespace-nowrap text-[var(--inf-presence-text,var(--color-fg-dim))]")}>
            <span aria-hidden className={cn(MP.chatHeader.statusDot, "flex-none",
              presence.online ? "bg-[var(--inf-presence-online,var(--color-ok))]" : "bg-[var(--inf-offline,var(--color-fg-dim))]")} />
            {typing
              ? <span role="status" aria-label={`${fan} is typing…`} className="min-w-0 truncate">is typing…</span>
              : <span className="min-w-0 truncate">{presence.text}</span>}
          </span>
        </div>
        <div className={cn(MP.chatHeader.right, "col-start-4 row-start-1 md:row-end-3 justify-self-end flex flex-none items-center")}>
          {open ? (
            <>
              <button type="button" onClick={onSkip} disabled={!canSkip} title="Have him answer now"
                className={cn(OPEN_NEW, "text-fg-dim hover:text-fg")}>Skip Wait</button>
              {!applicant && (
                <button type="button" data-tour="end-score" onClick={onEnd} disabled={endDisabled} title="End the chat and see your score"
                  className={cn(OPEN_NEW, "text-[var(--inf-accent-text,var(--color-accent))]")}>
                  {scoring ? "Scoring…" : "End and Score"}
                </button>
              )}
            </>
          ) : watchingLive ? (
            <span className={cn(MP.chatHeader.openNew, "inline-flex items-center text-fg-dim")}>
              <Eye aria-hidden className={MP.chatHeader.openNewIcon} />Watching
            </span>
          ) : (
            <span className={cn(MP.chatHeader.openNew, "inline-flex items-center text-[var(--inf-presence-online,var(--color-ok))]")}>
              <Check aria-hidden className={MP.chatHeader.openNewIcon} />Scored
            </span>
          )}
          <button type="button" onClick={onToggleInsights} aria-expanded={insightsOpen} aria-label="Fan insights"
            title="Fan insights" className={RIGHT_ICON}>
            <Info aria-hidden className={MP.chatHeader.iconButtonIcon} />
          </button>
        </div>
        <div className={cn(MP.chatHeader.tools, "col-start-3 col-end-5 md:col-end-4 row-start-2 relative flex items-center whitespace-nowrap min-w-0 overflow-hidden")}>
          {facts.map((f) => (
            <span key={f} className="contents">
              <Divider />
              <span className={cn(MP.chatHeader.label, "flex-none text-fg-dim")}>{f}</span>
            </span>
          ))}
        </div>
      </div>
    </header>
  );
}
