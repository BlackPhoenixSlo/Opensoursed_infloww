"use client";

import { useRef, useState, type Ref } from "react";
import { Eye, EyeOff, Play } from "lucide-react";

import { useMediaQuery } from "@/hooks/useMediaQuery";
import { cn } from "@/lib/utils";

import { favicon, isRevealed, tabTiles, type GoogleAction, type GoogleState } from "./leakGoogle";
import { Pill } from "./LeakList";
import { previewTiles, tileLabel, tilesLabel, type Tile } from "./leakPreview";
import { Carousel, ThumbImage, useThumb, useVerdicts } from "./LeakPreviewTiles";
import { LAND, shownLine, uniqueBy, usePump } from "./leakPump";
import { crumbs, rowSnippet, serpRows, siteName, videoMeta, videoRows } from "./leakSerp";
import type { Leak } from "./leakView";

type Shared = { state: GoogleState; dispatch: (a: GoogleAction) => void; sfwOn: boolean; scopeAccountId: string | null };

export function Favicon({ site }: { site: string }) {
  const f = favicon(site);
  return (
    <span aria-hidden="true" className="grid h-4 w-4 shrink-0 place-items-center rounded-full text-[9px] font-bold text-white" style={{ background: f.color }}>
      {f.letter}
    </span>
  );
}

const ext = { target: "_blank", rel: "noopener noreferrer nofollow" } as const;

function FlipButton({ view, title, onFlip, className, ref }: {
  view: { pressed: boolean; label: string }; title: string; onFlip: () => void; className?: string; ref?: Ref<HTMLButtonElement>;
}) {
  return (
    <button ref={ref} type="button" aria-pressed={view.pressed} aria-label={`${view.label} preview: ${title}`} onClick={onFlip}
      className={cn("absolute inline-flex h-[26px] items-center gap-1.5 rounded-[13px] bg-black/60 px-2.5 text-[12px] text-white hover:bg-black/75", className)}>
      {view.pressed ? <EyeOff className="h-3.5 w-3.5" aria-hidden /> : <Eye className="h-3.5 w-3.5" aria-hidden />}
      {view.label}
    </button>
  );
}

function Cite({ site, url }: { site: string; url: string }) {
  return (
    <span className="flex min-w-0 items-center gap-3">
      <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-[var(--gp-box)]"><Favicon site={site} /></span>
      <span className="flex min-w-0 flex-col leading-tight">
        <span className="truncate text-[14px] text-[var(--gp-fg)]">{siteName(site)}</span>
        <span className="truncate text-[12px] text-[var(--gp-dim)]">{crumbs(url)}</span>
      </span>
    </span>
  );
}

export function SerpAll({ name, tiles, leaks, now, tz, state, dispatch, sfwOn, scopeAccountId }: Shared & {
  name: string; tiles: Tile[]; leaks: Leak[]; now: Date; tz: string;
}) {
  const verdict = useVerdicts();
  const photos = tabTiles(tiles, "images").filter((t) => verdict(t.key) !== "other");
  const rows = serpRows(leaks);
  return (
    <>
      {photos.length > 0 && (
        <section aria-label={`${name} images`} className="mt-4 border-b border-[var(--gp-line)] pb-4">
          <Carousel label={`${name} images`} caption={<span className="text-[18px] text-[var(--gp-fg)]">Images</span>}
            tiles={photos.map((t) => ({ ...t, creator: t.creator ?? name }))} sfwOn={sfwOn} scopeAccountId={scopeAccountId}
            revealedOf={(k) => isRevealed(state, k)} onFlip={(key) => dispatch({ type: "flip", key })} />
        </section>
      )}
      {rows.length ? (
        <ol aria-label={`${name} web results`} className="mt-5 flex max-w-[652px] flex-col gap-7">
          {rows.map((l) => (
            <li key={l.leak_id} data-serp-row={l.leak_id} className="min-w-0">
              <a href={l.url} {...ext} className="group block min-w-0">
                <Cite site={l.leak_site} url={l.url} />
                <span className="mt-1.5 block truncate text-[20px] leading-[26px] text-[var(--gp-blue)] group-hover:underline">{l.title || l.url}</span>
              </a>
              <p className="mt-1 flex min-w-0 items-center gap-2 text-[14px] text-[var(--gp-dim)]">
                <Pill pill={l.pill} /><span className="truncate">{rowSnippet(l, now, tz)}</span>
              </p>
            </li>
          ))}
        </ol>
      ) : <p className="mt-4 text-[14px] text-[var(--gp-dim)]">No web results for this Creator yet.</p>}
    </>
  );
}

function MasonryTile({ tile, revealed, sfwOn, scopeAccountId, onFlip }: {
  tile: Tile; revealed: boolean; sfwOn: boolean; scopeAccountId: string | null; onFlip: () => void;
}) {
  const { phase, view, admitted, loaded, fail } = useThumb(tile, sfwOn, revealed);
  const [ratio, setRatio] = useState(0.75);
  const button = useRef<HTMLButtonElement>(null);
  const link = useRef<HTMLAnchorElement>(null);
  const onError = () => {
    if (phase === "retry" && document.activeElement === button.current) link.current?.focus();
    fail();
  };
  return (
    <li data-tile={tile.leakId} aria-label={`${tile.title} · ${tileLabel(tile)}`} title={tile.seen} className={cn("mb-4 break-inside-avoid", LAND)}>
      <div className="relative overflow-hidden rounded-[12px] bg-[var(--gp-box)] outline outline-2 outline-offset-2 outline-err/70"
        style={{ aspectRatio: ratio }}>
        <a ref={link} href={tile.url} {...ext} aria-label={`Open ${tile.site}: ${tile.title}`} className="absolute inset-0 block">
          <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={onError}
            onLoad={(img) => {
              loaded(img);
              if (img.naturalHeight) setRatio(Math.min(1.8, Math.max(0.5, img.naturalWidth / img.naturalHeight)));
            }} />
        </a>
        <span className="pointer-events-none absolute left-2 top-2 rounded-full bg-white/90"><Pill pill={tile.pill} title={tile.pillTip} /></span>
        {view.image && <FlipButton ref={button} view={view} title={tile.title} onFlip={onFlip} className="bottom-2 right-2" />}
      </div>
      <a href={tile.url} {...ext} tabIndex={-1} className="mt-1.5 flex min-w-0 flex-col gap-0.5 hover:underline">
        <span className="truncate text-[13px] text-[var(--gp-fg)]">{tile.title}</span>
        <span className="flex min-w-0 items-center gap-1.5 text-[12px] text-[var(--gp-dim)]">
          <Favicon site={tile.site} /><span className="truncate">{tile.site}</span>
        </span>
      </a>
    </li>
  );
}

export function SerpImages({ name, tiles, more, state, dispatch, sfwOn, scopeAccountId }: Shared & { name: string; tiles: Tile[]; more: boolean }) {
  const photos = uniqueBy(tabTiles(tiles, "images"), (t) => t.key);
  const reduced = useMediaQuery("(prefers-reduced-motion: reduce)");
  const shown = usePump(photos.length, reduced);
  if (!photos.length) return more ? null : <p className="mt-4 text-[14px] text-[var(--gp-dim)]">No image results for this Creator yet.</p>;
  return (
    <>
      <p className="mt-3 flex gap-3 text-[12px] text-[var(--gp-dim)]">
        <span className="min-w-0 flex-1">{tilesLabel(photos)}</span>
        <span role="status" className="shrink-0 tabular-nums">{shownLine(shown)}</span>
      </p>
      <ul aria-label={`${name} Google previews`} className="mt-3 columns-2 gap-3 sm:columns-3 md:columns-4 xl:columns-5">
        {photos.slice(0, shown).map((t) => (
          <MasonryTile key={`${t.key}:${sfwOn}`} tile={t} revealed={isRevealed(state, t.key)} sfwOn={sfwOn} scopeAccountId={scopeAccountId}
            onFlip={() => dispatch({ type: "flip", key: t.key })} />
        ))}
      </ul>
    </>
  );
}

function VideoThumb({ tile, revealed, sfwOn, scopeAccountId, onFlip }: {
  tile: Tile; revealed: boolean; sfwOn: boolean; scopeAccountId: string | null; onFlip: () => void;
}) {
  const { view, admitted, loaded, fail } = useThumb(tile, sfwOn, revealed);
  return (
    <>
      <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={fail} onLoad={loaded} />
      {view.image && <FlipButton view={view} title={tile.title} onFlip={onFlip} className="bottom-1.5 left-1.5 z-10" />}
    </>
  );
}

export function SerpVideos({ name, leaks, creatorId, now, tz, state, dispatch, sfwOn, scopeAccountId }: Shared & {
  name: string; leaks: Leak[]; creatorId: string; now: Date; tz: string;
}) {
  const rows = videoRows(leaks);
  if (!rows.length) return <p className="mt-4 text-[14px] text-[var(--gp-dim)]">No video results for this Creator yet.</p>;
  return (
    <ol aria-label={`${name} video results`} className="mt-5 flex max-w-[760px] flex-col gap-6">
      {rows.map((l) => {
        const tile = previewTiles([l], creatorId, now, tz)[0];
        return (
          <li key={l.leak_id} data-serp-video={l.leak_id} className="min-w-0">
            <a href={l.url} {...ext} tabIndex={-1} className="block min-w-0"><Cite site={l.leak_site} url={l.url} /></a>
            <div className="mt-2 flex min-w-0 gap-4 max-sm:flex-col-reverse max-sm:gap-2">
              <div className="min-w-0 flex-1">
                <a href={l.url} {...ext} className="line-clamp-2 text-[20px] leading-[26px] text-[var(--gp-blue)] hover:underline">{l.title || l.url}</a>
                <p className="mt-1.5 flex min-w-0 items-center gap-2 text-[14px] text-[var(--gp-dim)]">
                  <Pill pill={l.pill} /><span className="truncate">{videoMeta(l, now, tz)}</span>
                </p>
              </div>
              <div className="relative h-[100px] w-[180px] shrink-0 overflow-hidden rounded-[12px] bg-[var(--gp-box)] outline outline-2 outline-offset-2 outline-err/70">
                <a href={l.url} {...ext} aria-label={`Play on ${l.leak_site}: ${l.title || l.url}`} className="absolute inset-0 block">
                  <span className="absolute inset-0 z-[1] grid place-items-center">
                    <span className="grid h-9 w-9 place-items-center rounded-full bg-black/60 text-white"><Play className="h-4 w-4 fill-current" aria-hidden /></span>
                  </span>
                </a>
                {tile && (
                  <VideoThumb key={`${tile.key}:${sfwOn}`} tile={tile} revealed={isRevealed(state, tile.key)} sfwOn={sfwOn}
                    scopeAccountId={scopeAccountId} onFlip={() => dispatch({ type: "flip", key: tile.key })} />
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
