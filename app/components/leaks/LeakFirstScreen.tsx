"use client";

import { useState } from "react";
import { ChevronRight, Play, Search, Video } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfButton, IfCard } from "@/components/ui/infloww";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { cn } from "@/lib/utils";

import { Favicon } from "./LeakGoogleView";
import { isRevealed, type GoogleAction, type GoogleState } from "./leakGoogle";
import type { GoogleSearch } from "./LeakCreatorViews";
import {
  clock, DESK_SLOTS, HERO_MIN, heroTiles, legendPills, moreLabel, PHONE_SLOTS, topSites, type NumberLine,
} from "./leakHero";
import { DOT, ThumbImage, useThumb } from "./LeakPreviewTiles";
import { PREVIEW_LABEL, previewTiles, type Tile } from "./leakPreview";
import { loadedLeaks } from "./leakTable";
import { PILL_LABEL, viewerZone, type Leak } from "./leakView";
import { RemovalCta } from "./RemovalArea";
import { canOffer, type Removal, type RemovalOffer } from "./removalOffer";
import { offerPart, Player, useOfferRead, type OfferRead } from "./StartRemovalPopup";

export const FANS_SEE = "What fans see on Google";
export const TAP_HINT = "Tap a picture to unblur it";
export const VIDEO_TITLE = "How removal works";
const NARROW = "(max-width: 1279px)";

export function NumberLineView({ line }: { line: NumberLine }) {
  return (
    <p data-number-line className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1 text-[14px] text-fg-dim">
      <span className="text-[32px] font-semibold leading-none text-fg tabular-nums">{line.total}</span>
      <span>{line.total === "1" ? "Leak" : "Leaks"}</span>
      {line.fresh && (
        <span data-fresh title="First found today" className="self-center rounded-full bg-err px-2 py-0.5 text-[12px] font-semibold text-white">
          {line.fresh}
        </span>
      )}
      {line.live !== null && <span>· <span className="font-medium text-fg tabular-nums">{line.live}</span> live now</span>}
    </p>
  );
}

function MoreOver({ label, onMore, className }: { label: string; onMore: () => void; className: string }) {
  return (
    <button type="button" onClick={onMore}
      className={cn("absolute inset-0 grid place-items-center bg-black/55 text-[16px] font-semibold text-white hover:bg-black/65", className)}>
      {label}
    </button>
  );
}

function HeroTile({ tile, index, revealed, sfwOn, scopeAccountId, onFlip, phoneMore, deskMore, onMore }: {
  tile: Tile; index: number; revealed: boolean; sfwOn: boolean; scopeAccountId: string | null; onFlip: () => void;
  phoneMore: string | null; deskMore: string | null; onMore: () => void;
}) {
  const { view, admitted, loaded, fail } = useThumb(tile, sfwOn, revealed);
  return (
    <li data-hero-tile={tile.leakId} title={tile.title} aria-label={`${tile.site} · ${PILL_LABEL[tile.pill]} · ${PREVIEW_LABEL}`}
      className={cn("min-w-0", index >= PHONE_SLOTS && "max-md:hidden")}>
      <div className="relative aspect-[4/3] overflow-hidden rounded-[8px] bg-bg-elev-2">
        <ThumbImage tile={tile} view={view} admitted={admitted} scopeAccountId={scopeAccountId} onError={fail} onLoad={loaded} />
        {view.image && (
          <button type="button" aria-pressed={view.pressed} aria-label={`${view.label} preview: ${tile.title}`} onClick={onFlip}
            className="absolute inset-0 rounded-[8px] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent" />
        )}
        {index === PHONE_SLOTS - 1 && phoneMore && <MoreOver label={phoneMore} onMore={onMore} className="md:hidden" />}
        {index === DESK_SLOTS - 1 && deskMore && <MoreOver label={deskMore} onMore={onMore} className="max-md:hidden" />}
      </div>
      <div className="mt-1.5 flex min-w-0 items-center gap-1.5 text-[12px] text-fg-dim">
        <Favicon site={tile.site} />
        <span className="min-w-0 flex-1 truncate">{tile.site}</span>
        <span aria-hidden="true" className={cn("h-2 w-2 shrink-0 rounded-full", DOT[tile.pill])} />
      </div>
    </li>
  );
}

function FansSeeCard({ name, tiles, more, state, dispatch, sfwOn, scopeAccountId, onMore }: {
  name: string; tiles: Tile[]; more: boolean; state: GoogleState; dispatch: (a: GoogleAction) => void; sfwOn: boolean;
  scopeAccountId: string | null; onMore: () => void;
}) {
  const shown = heroTiles(tiles);
  const legend = legendPills(shown);
  const phoneMore = moreLabel(tiles.length, PHONE_SLOTS, more);
  const deskMore = moreLabel(tiles.length, DESK_SLOTS, more);
  return (
    <IfCard aria-label={FANS_SEE} title={FANS_SEE} className="min-w-0 max-md:px-4">
      <div className="mt-3 overflow-hidden rounded-[10px] border border-border">
        <div className="px-3 pt-3">
          <div className="flex h-10 min-w-0 items-center gap-2 rounded-full border border-border bg-bg px-4 text-[15px] text-fg">
            <span className="min-w-0 flex-1 truncate">{name}</span>
            <Search className="h-4 w-4 shrink-0 text-accent" aria-hidden />
          </div>
          <div aria-hidden="true" className="mt-1 flex gap-5 text-[13px] text-fg-dim">
            <span className="py-2">All</span>
            <span className="border-b-2 border-accent py-2 font-medium text-accent">Images</span>
            <span className="py-2">Videos</span>
          </div>
        </div>
        <div className="border-t border-border p-3">
          <ul aria-label={`${name} on Google Images`} className="grid grid-cols-3 gap-3 md:grid-cols-4">
            {shown.map((t, i) => (
              <HeroTile key={`${t.key}:${sfwOn}`} tile={t} index={i} revealed={isRevealed(state, t.key)} sfwOn={sfwOn} scopeAccountId={scopeAccountId}
                onFlip={() => dispatch({ type: "flip", key: t.key })} phoneMore={phoneMore} deskMore={deskMore} onMore={onMore} />
            ))}
          </ul>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-fg-dim">
            {legend.map((p) => (
              <span key={p} data-legend={p} className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className={cn("h-2 w-2 rounded-full", DOT[p])} />{PILL_LABEL[p]}
              </span>
            ))}
            {!sfwOn && <span className="text-muted md:ml-auto">{TAP_HINT}</span>}
          </div>
          <p className="mt-1 text-[11px] text-muted">{PREVIEW_LABEL}</p>
        </div>
      </div>
    </IfCard>
  );
}

function TopSites({ leaks, more }: { leaks: Leak[]; more: boolean }) {
  const { top, sites } = topSites(leaks);
  if (!top.length) return null;
  const max = top[0].n;
  return (
    <IfCard aria-label="Top sites" title="Top sites" className="min-w-0 max-md:px-4"
      extra={<span className="text-[13px] text-muted">Leaks per site · top {top.length} of {sites}{more ? "+" : ""}</span>}>
      <ol className="mt-3 flex flex-col gap-2.5">
        {top.map((s) => (
          <li key={s.site} data-site={s.site} className="grid grid-cols-[minmax(0,1fr)_minmax(64px,40%)_2rem] items-center gap-3 text-[14px] text-fg">
            <span className="flex min-w-0 items-center gap-2"><Favicon site={s.site} /><span className="truncate">{s.site}</span></span>
            <span aria-hidden="true" className="h-2 overflow-hidden rounded-full bg-bg-elev-2">
              <span className="block h-full rounded-full bg-err/70" style={{ width: `${(s.n / max) * 100}%` }} />
            </span>
            <span className="text-right tabular-nums">{s.n}</span>
          </li>
        ))}
      </ol>
    </IfCard>
  );
}

function VideoDock({ read, scopeAccountId, onOpen }: { read: OfferRead; scopeAccountId: string | null; onOpen: () => void }) {
  return (
    <aside aria-label={VIDEO_TITLE} className="rounded-[12px] bg-bg-elev-1 p-3">
      <Player scopeAccountId={scopeAccountId} video={read.video} scenes={read.scenes} offer={read.offer} overlay={false} />
      <p className="mt-2.5 text-[14px] font-medium text-fg">{VIDEO_TITLE}</p>
      {read.video && <p className="text-[13px] text-fg-dim tabular-nums">{clock(read.video.duration_s)}</p>}
      <IfButton variant="link" className="mt-1 px-0" aria-haspopup="dialog" onClick={onOpen}>
        <Video className="h-4 w-4" aria-hidden />Open larger
      </IfButton>
    </aside>
  );
}

function VideoRow({ read, scopeAccountId, onOpen }: { read: OfferRead; scopeAccountId: string | null; onOpen: () => void }) {
  const poster = read.video?.has_poster ? { backgroundImage: `url("${offerPart(scopeAccountId, "poster")}")` } : undefined;
  return (
    <button type="button" aria-haspopup="dialog" onClick={onOpen}
      className="flex w-full min-w-0 items-center gap-3 rounded-[12px] bg-bg-elev-1 p-2.5 text-left hover:bg-bg-elev-2">
      <span className="relative grid h-[54px] w-[96px] shrink-0 place-items-center overflow-hidden rounded-[6px] bg-black bg-cover bg-center" style={poster}>
        <Play className="h-5 w-5 text-white" aria-hidden />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[14px] font-medium text-fg">{VIDEO_TITLE}</span>
        {read.video && <span className="block text-[13px] text-fg-dim tabular-nums">{clock(read.video.duration_s)}</span>}
      </span>
      <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden />
    </button>
  );
}

export function LeakHero({ creatorId, scopeAccountId, name, previews, search, removal, offer, leaks, more, onMore }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  previews: boolean;
  search: GoogleSearch;
  removal: Removal | null;
  offer: RemovalOffer | null;
  leaks: Leak[] | null;
  more: boolean;
  onMore: () => void;
}) {
  const { google, sfwOn, state, dispatch } = search;
  const [open, setOpen] = useState(false);
  const narrow = useMediaQuery(NARROW);
  const offered = canOffer(removal, offer);
  const read = useOfferRead(creatorId, scopeAccountId, offered);
  const video = offered && read.data?.video ? read.data : null;
  const tiles = previews ? previewTiles(loadedLeaks(google.data?.pages) ?? [], creatorId, new Date(), viewerZone()) : [];
  const card = tiles.length >= HERO_MIN;
  const docked = !!video && !narrow;
  const sites = <TopSites leaks={leaks ?? []} more={more} />;
  return (
    <div data-hero className={cn("grid min-w-0 gap-4", docked && "grid-cols-[minmax(0,1fr)_280px]")}>
      <div className="min-w-0">
        {previews && google.isPending ? <TableSkeleton rows={3} />
          : card ? (
            <FansSeeCard name={name} tiles={tiles} more={google.hasNextPage} state={state} dispatch={dispatch} sfwOn={sfwOn}
              scopeAccountId={scopeAccountId} onMore={onMore} />
          ) : sites}
      </div>
      {docked && <div className="col-start-2 row-span-2 row-start-1 self-start"><VideoDock read={video} scopeAccountId={scopeAccountId} onOpen={() => setOpen(true)} /></div>}
      <RemovalCta creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} removal={removal} offer={offer} previews={previews}
        open={open} onOpen={setOpen} className="min-w-0" />
      {video && !docked && <VideoRow read={video} scopeAccountId={scopeAccountId} onOpen={() => setOpen(true)} />}
      {card && <div className="col-span-full min-w-0">{sites}</div>}
    </div>
  );
}
