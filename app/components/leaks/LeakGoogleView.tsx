"use client";

import { useRef, type ComponentType, type FormEvent, type ReactNode } from "react";
import { Search, X } from "lucide-react";

import { EmptyState } from "@/components/ui/infloww";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { cn } from "@/lib/utils";

import { RevealAll } from "./LeakPreviewTiles";
import { GOOGLE_TABS, imageTiles, leakLine, tabCount, type GoogleAction, type GoogleState, type GoogleTab } from "./leakGoogle";
import { previewTiles } from "./leakPreview";
import { searchUrl, videoRows } from "./leakSerp";
import { SerpAll, SerpImages, SerpVideos } from "./LeakSerpPanels";
import { LeakPages } from "./LeakList";
import type { useGoogleLeaks, useRefreshCheck } from "./leakRead";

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

type PanelProps = {
  name: string; creatorId: string; now: Date; tz: string; scopeAccountId: string | null;
  state: GoogleState; dispatch: (a: GoogleAction) => void;
  google: ReturnType<typeof useGoogleLeaks>; watch: ReturnType<typeof useRefreshCheck>["watch"];
};

export function GoogleView(props: PanelProps) {
  const { state, dispatch } = props;
  const Panel = PANELS[state.tab];
  return (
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
      <Panel {...props} />
    </div>
  );
}

function GoogleResults({ state, dispatch, line, tiles, children }: Pick<PanelProps, "state" | "dispatch"> & {
  line: string; tiles: ReturnType<typeof previewTiles>; children: ReactNode;
}) {
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
        <span className="inline-flex items-center gap-1.5 text-[13px] text-fg-dim">
          <span aria-hidden="true" className="h-3 w-3 rounded-[3px] border-2 border-err" />Leak
        </span>
        <span className="min-w-0 flex-1 text-[13px] text-muted max-md:order-last max-md:basis-full">{line}</span>
        {tiles.some((t) => t.thumb) && <span className="ml-auto"><RevealAll on={state.all} onClick={() => dispatch({ type: "revealAll" })} /></span>}
      </div>
      {children}
    </>
  );
}

function ResultPages({ query, error, render }: React.ComponentProps<typeof LeakPages> & { error: string }) {
  if (query.isPending) return <div className="mt-3"><TableSkeleton rows={2} /></div>;
  if (!query.data) return <EmptyState kind="error" className="mt-12" text={error} onRetry={() => void query.refetch()} />;
  return <LeakPages query={query} render={render} />;
}

const countLine = (count: number, more: boolean) => `${tabCount(count, more)} ${count === 1 && !more ? "Leak" : "Leaks"}`;

function AllPanel({ name, creatorId, now, tz, watch, state, dispatch, scopeAccountId }: PanelProps) {
  const shared = { state, dispatch, scopeAccountId };
  return <ResultPages query={watch} error="Couldn't load the Leaks." render={(leaks, more) => {
    if (!leaks.length) return more ? null : <p className="py-4 text-[14px] text-muted">No Leaks for this Creator yet.</p>;
    const tiles = imageTiles(previewTiles(leaks, creatorId, now, tz));
    return (
      <GoogleResults {...shared} line={countLine(leaks.length, more)} tiles={tiles}>
        <SerpAll {...shared} name={name} tiles={tiles} leaks={leaks} now={now} tz={tz} />
      </GoogleResults>
    );
  }} />;
}

function ImagesPanel({ name, creatorId, now, tz, google, state, dispatch, scopeAccountId }: PanelProps) {
  const shared = { state, dispatch, scopeAccountId };
  return <ResultPages query={google} error="Couldn't load the Google previews." render={(leaks, more) => {
    const tiles = imageTiles(previewTiles(leaks, creatorId, now, tz));
    return (
      <GoogleResults {...shared} line={leakLine(tiles, more)} tiles={tiles}>
        <SerpImages {...shared} name={name} tiles={tiles} more={more} />
      </GoogleResults>
    );
  }} />;
}

function VideosPanel({ name, creatorId, now, tz, watch, state, dispatch, scopeAccountId }: PanelProps) {
  const shared = { state, dispatch, scopeAccountId };
  return <ResultPages query={watch} error="Couldn't load the Leaks." render={(leaks, more) => {
    const rows = videoRows(leaks);
    const tiles = previewTiles(rows, creatorId, now, tz);
    return (
      <GoogleResults {...shared} line={countLine(rows.length, more)} tiles={tiles}>
        <SerpVideos {...shared} name={name} rows={rows} tiles={tiles} more={more} now={now} tz={tz} />
      </GoogleResults>
    );
  }} />;
}

const PANELS: Record<GoogleTab, ComponentType<PanelProps>> = { all: AllPanel, images: ImagesPanel, videos: VideosPanel };
