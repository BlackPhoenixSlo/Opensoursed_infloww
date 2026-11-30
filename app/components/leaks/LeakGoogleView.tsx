"use client";

import { useRef, type FormEvent } from "react";
import { Search, X } from "lucide-react";

import { cn } from "@/lib/utils";

import { RevealAll } from "./LeakPreviewTiles";
import { GOOGLE_TABS, leakLine, type GoogleAction, type GoogleState } from "./leakGoogle";
import { NO_PREVIEWS, type Tile } from "./leakPreview";
import { searchUrl } from "./leakSerp";
import { SerpAll, SerpImages, SerpVideos } from "./LeakSerpPanels";
import type { Leak } from "./leakView";

const GP_STYLE = `
.lt-gp{--gp-bg:#1f1f1f;--gp-fg:#e8eaed;--gp-dim:#bdc1c6;--gp-line:#3c4043;--gp-box:#303134;--gp-blue:#a8c7fa;font-family:Arial,Helvetica,sans-serif}
html[data-theme="light"] .lt-gp{--gp-bg:#fff;--gp-fg:#202124;--gp-dim:#4d5156;--gp-line:#dadce0;--gp-box:#f1f3f4;--gp-blue:#1a73e8}
`;

const WORDMARK: [string, string][] = [["G", "#4285f4"], ["o", "#ea4335"], ["o", "#fbbc05"], ["g", "#4285f4"], ["l", "#34a853"], ["e", "#ea4335"]];

function GoogleSearch({ state, dispatch }: { state: GoogleState; dispatch: (a: GoogleAction) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (state.query.trim()) window.open(searchUrl(state.query, state.tab), "_blank", "noopener,noreferrer");
  };
  return (
    <form role="search" onSubmit={submit} className="flex min-w-0 items-center gap-6 max-md:gap-3">
      <span aria-label="Google" role="img" className="shrink-0 select-none text-[25px] leading-none tracking-[-0.5px] max-md:text-[22px]">
        {WORDMARK.map(([c, color], i) => <span key={i} style={{ color }}>{c}</span>)}
      </span>
      <label className="flex h-11 min-w-0 max-w-[560px] flex-1 items-center rounded-[22px] border border-[var(--gp-line)] bg-[var(--gp-bg)] pl-5 pr-1 shadow-[0_1px_6px_rgb(32_33_36/18%)]">
        <input ref={input} value={state.query} onChange={(e) => dispatch({ type: "query", query: e.target.value })} aria-label="Search Google"
          className="min-w-0 flex-1 bg-transparent text-[16px] text-[var(--gp-fg)] outline-none" />
        {state.query && (
          <button type="button" aria-label="Clear search" onClick={() => { dispatch({ type: "query", query: "" }); input.current?.focus(); }}
            className="grid h-9 w-9 shrink-0 place-items-center border-r border-[var(--gp-line)] pr-1 text-[var(--gp-blue)] max-md:hidden">
            <X className="h-5 w-5" aria-hidden />
          </button>
        )}
        <button type="submit" aria-label="Search on Google" className="grid h-9 w-10 shrink-0 place-items-center text-[var(--gp-blue)]">
          <Search className="h-5 w-5" aria-hidden />
        </button>
      </label>
    </form>
  );
}

export function GoogleBody({ name, creatorId, tiles, leaks, more, now, tz, state, dispatch, sfwOn, scopeAccountId }: {
  name: string;
  creatorId: string;
  tiles: Tile[];
  leaks: Leak[];
  more: boolean;
  now: Date;
  tz: string;
  state: GoogleState;
  dispatch: (a: GoogleAction) => void;
  sfwOn: boolean;
  scopeAccountId: string | null;
}) {
  if (!tiles.length && !leaks.length) return more ? null : <p className="py-4 text-[14px] text-muted">{NO_PREVIEWS}</p>;
  const canReveal = !sfwOn && tiles.some((t) => t.thumb);
  const shared = { state, dispatch, sfwOn, scopeAccountId };
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
        <span className="inline-flex items-center gap-1.5 text-[13px] text-fg-dim">
          <span aria-hidden="true" className="h-3 w-3 rounded-[3px] border-2 border-err" />Leak
        </span>
        <span className="min-w-0 flex-1 text-[13px] text-muted max-md:order-last max-md:basis-full">{leakLine(tiles, more)}</span>
        {canReveal && <span className="ml-auto"><RevealAll on={state.all} onClick={() => dispatch({ type: "revealAll" })} /></span>}
      </div>
      <div className="lt-gp -mx-6 border-t border-[var(--gp-line)] bg-[var(--gp-bg)] px-6 pb-5 pt-5 text-[var(--gp-fg)] max-md:-mx-4 max-md:px-4">
        <style>{GP_STYLE}</style>
        <GoogleSearch state={state} dispatch={dispatch} />
        <div className="-mx-6 mt-4 flex items-center justify-between gap-3 border-b border-[var(--gp-line)] px-6 max-md:-mx-4 max-md:px-4">
          <div role="group" aria-label="Google results" className="flex gap-6">
            {GOOGLE_TABS.map((t) => {
              const on = state.tab === t.value;
              return (
                <button key={t.value} type="button" aria-pressed={on} onClick={() => dispatch({ type: "tab", tab: t.value })}
                  className={cn("h-10 border-b-[3px] text-[14px]", on ? "border-[var(--gp-blue)] font-bold text-[var(--gp-blue)]" : "border-transparent text-[var(--gp-dim)] hover:text-[var(--gp-fg)]")}>
                  {t.label}
                </button>
              );
            })}
          </div>
          <span className="mb-1.5 inline-flex h-[30px] shrink-0 items-center gap-2 rounded-[8px] border border-[var(--gp-line)] px-3 text-[13px] text-[var(--gp-fg)]">
            <span aria-hidden="true" className="h-2 w-2 rounded-full bg-[#ea4335]" />SafeSearch off
          </span>
        </div>
        {state.tab === "all" ? <SerpAll name={name} tiles={tiles} leaks={leaks} now={now} tz={tz} {...shared} />
          : state.tab === "images" ? <SerpImages name={name} tiles={tiles} more={more} {...shared} />
            : <SerpVideos name={name} leaks={leaks} creatorId={creatorId} now={now} tz={tz} {...shared} />}
      </div>
    </>
  );
}
