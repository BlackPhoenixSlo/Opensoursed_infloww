"use client";

import { useRef, useState, type FormEvent } from "react";
import { Eye, EyeOff, Search, X } from "lucide-react";

import { cn } from "@/lib/utils";

import { Pill } from "./LeakList";
import { Carousel, RevealAll, ThumbImage, useThumb } from "./LeakPreviewTiles";
import { favicon, GOOGLE_TABS, googleSearchUrl, isRevealed, leakLine, tabTiles, type GoogleAction, type GoogleState } from "./leakGoogle";
import { NO_PREVIEWS, PREVIEW_LABEL, type Tile } from "./leakPreview";

const GP_STYLE = `
.lt-gp{--gp-bg:#1f1f1f;--gp-fg:#e8eaed;--gp-dim:#bdc1c6;--gp-line:#3c4043;--gp-box:#303134;--gp-blue:#a8c7fa;font-family:Arial,Helvetica,sans-serif}
html[data-theme="light"] .lt-gp{--gp-bg:#fff;--gp-fg:#202124;--gp-dim:#4d5156;--gp-line:#dadce0;--gp-box:#f1f3f4;--gp-blue:#1a73e8}
`;

const WORDMARK: [string, string][] = [["G", "#4285f4"], ["o", "#ea4335"], ["o", "#fbbc05"], ["g", "#4285f4"], ["l", "#34a853"], ["e", "#ea4335"]];

export function Favicon({ site }: { site: string }) {
  const f = favicon(site);
  return (
    <span aria-hidden="true" className="grid h-4 w-4 shrink-0 place-items-center rounded-full text-[9px] font-bold text-white" style={{ background: f.color }}>
      {f.letter}
    </span>
  );
}

function ResultTile({ tile, revealed, sfwOn, scopeAccountId, onFlip }: {
  tile: Tile; revealed: boolean; sfwOn: boolean; scopeAccountId: string | null; onFlip: () => void;
}) {
  const { phase, view, admitted, loaded, fail } = useThumb(tile, sfwOn, revealed);
  const [ratio, setRatio] = useState(1);
  const button = useRef<HTMLButtonElement>(null);
  const link = useRef<HTMLAnchorElement>(null);
  const onError = () => {
    if (phase === "retry" && document.activeElement === button.current) link.current?.focus();
    fail();
  };
  return (
    <li data-tile={tile.leakId} aria-label={`${tile.title} · ${PREVIEW_LABEL}`} title={tile.seen}
      className="flex min-w-0 flex-col gap-1.5 max-md:basis-[calc(50%-6px)] md:[flex:var(--r)_1_calc(var(--r)*150px)] md:max-w-[calc(var(--r)*260px)]"
      style={{ ["--r" as string]: ratio }}>
      <div className="relative h-[150px] overflow-hidden rounded-[8px] bg-[var(--gp-box)] outline outline-2 outline-offset-2 outline-err/70 max-md:aspect-square max-md:h-auto">
        <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={onError}
          onLoad={(img) => {
            loaded(img);
            if (img.naturalHeight) setRatio(Math.min(2, Math.max(0.6, img.naturalWidth / img.naturalHeight)));
          }} />
        <span className="absolute left-2 top-2 rounded-full bg-white/90"><Pill pill={tile.pill} title={tile.pillTip} /></span>
        {view.image && (
          <button ref={button} type="button" aria-pressed={view.pressed} aria-label={`${view.label} preview: ${tile.title}`} onClick={onFlip}
            className="absolute bottom-2 right-2 inline-flex h-[26px] items-center gap-1.5 rounded-[13px] bg-black/60 px-2.5 text-[12px] text-white hover:bg-black/75">
            {view.pressed ? <EyeOff className="h-3.5 w-3.5" aria-hidden /> : <Eye className="h-3.5 w-3.5" aria-hidden />}
            {view.label}
          </button>
        )}
      </div>
      <a ref={link} href={tile.url} target="_blank" rel="noreferrer noopener" className="flex min-w-0 flex-col gap-0.5 hover:underline">
        <span className="flex min-w-0 items-center gap-1.5 text-[12px] text-[var(--gp-dim)]">
          <Favicon site={tile.site} /><span className="truncate">{tile.site}</span>
        </span>
        <span className="truncate text-[13px] text-[var(--gp-fg)]">{tile.title}</span>
      </a>
    </li>
  );
}

function GoogleSearch({ state, dispatch }: { state: GoogleState; dispatch: (a: GoogleAction) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (state.query.trim()) window.open(googleSearchUrl(state.query), "_blank", "noopener,noreferrer");
  };
  return (
    <form role="search" onSubmit={submit} className="flex min-w-0 items-center gap-6 max-md:gap-3">
      <span aria-label="Google" role="img" className="shrink-0 select-none text-[25px] leading-none tracking-[-0.5px] max-md:text-[22px]">
        {WORDMARK.map(([c, color], i) => <span key={i} style={{ color }}>{c}</span>)}
      </span>
      <label className="flex h-11 min-w-0 max-w-[560px] flex-1 items-center rounded-[22px] border border-[var(--gp-line)] bg-[var(--gp-bg)] pl-5 pr-1 shadow-[0_1px_6px_rgb(32_33_36/18%)]">
        <input ref={input} value={state.query} onChange={(e) => dispatch({ type: "query", query: e.target.value })} aria-label="Search Google Images"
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

export function GoogleBody({ name, tiles, more, state, dispatch, sfwOn, scopeAccountId }: {
  name: string;
  tiles: Tile[];
  more: boolean;
  state: GoogleState;
  dispatch: (a: GoogleAction) => void;
  sfwOn: boolean;
  scopeAccountId: string | null;
}) {
  if (!tiles.length) return more ? null : <p className="py-4 text-[14px] text-muted">{NO_PREVIEWS}</p>;
  const canReveal = !sfwOn && tiles.some((t) => t.thumb);
  const shown = tabTiles(tiles, state.tab);
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
        <span className="inline-flex items-center gap-1.5 text-[13px] text-fg-dim">
          <span aria-hidden="true" className="h-3 w-3 rounded-[3px] border-2 border-err" />Leak
        </span>
        <span className="min-w-0 flex-1 text-[13px] text-muted max-md:order-last max-md:basis-full">{leakLine(tiles, more)}</span>
        {canReveal && <span className="ml-auto"><RevealAll on={state.all} onClick={() => dispatch({ type: "revealAll" })} /></span>}
      </div>
      <div className="pb-4">
        <Carousel label={`${name} Google Images today`} tiles={tiles.map((t) => ({ ...t, creator: t.creator ?? name }))} sfwOn={sfwOn}
          scopeAccountId={scopeAccountId} revealedOf={(k) => isRevealed(state, k)} onFlip={(key) => dispatch({ type: "flip", key })}
          caption={`What Google Images shows for ${name} today`} />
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
        <p className="mt-3 text-[12px] text-[var(--gp-dim)]">{PREVIEW_LABEL}</p>
        {shown.length ? (
          <ul aria-label={`${name} Google previews`} className="mt-3 flex flex-wrap gap-x-3 gap-y-4 max-md:gap-x-3">
            {shown.map((t) => (
              <ResultTile key={`${t.key}:${sfwOn}`} tile={t} revealed={isRevealed(state, t.key)} sfwOn={sfwOn} scopeAccountId={scopeAccountId}
                onFlip={() => dispatch({ type: "flip", key: t.key })} />
            ))}
          </ul>
        ) : <p className="mt-4 text-[14px] text-[var(--gp-dim)]">No results in this tab.</p>}
      </div>
    </>
  );
}
