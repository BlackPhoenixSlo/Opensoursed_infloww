"use client";

import { useState } from "react";
import { ChevronRight, Play, Video } from "lucide-react";

import { IfButton, IfCard } from "@/components/ui/infloww";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { cn } from "@/lib/utils";

import { Favicon } from "./LeakGoogleView";
import { topSites, type NumberLine } from "./leakHero";
import type { Leak } from "./leakView";
import { RemovalCta } from "./RemovalArea";
import { canOffer, type Removal, type RemovalOffer } from "./removalOffer";
import { clock, offerPart, Player, useOfferRead, type OfferRead } from "./offerVideo";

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

function TopSites({ leaks, more }: { leaks: Leak[]; more: boolean }) {
  const { top, sites } = topSites(leaks);
  if (!top.length) return null;
  const max = top[0].n;
  return (
    <IfCard aria-label="Top sites" title="Top sites" className="min-w-0 max-md:px-4"
      extra={<span className="text-[13px] text-muted">{more ? "Leaks in loaded results" : "Leaks per site"} · top {top.length} of {sites}{more ? "+" : ""}</span>}>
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

function VideoDock({ read, scopeAccountId, open, onOpen }: { read: OfferRead; scopeAccountId: string | null; open: boolean; onOpen: () => void }) {
  return (
    <aside aria-label={VIDEO_TITLE} className="rounded-[12px] bg-bg-elev-1 p-3">
      <Player scopeAccountId={scopeAccountId} video={read.video} scenes={read.scenes} overlay={false} paused={open} />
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

export function LeakHero({ creatorId, scopeAccountId, name, previews, removal, offer, leaks, more }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  previews: boolean;
  removal: Removal | null;
  offer: RemovalOffer | null;
  leaks: Leak[] | null;
  more: boolean;
}) {
  const [open, setOpen] = useState(false);
  const narrow = useMediaQuery(NARROW);
  const offered = canOffer(removal, offer);
  const read = useOfferRead(creatorId, scopeAccountId, { enabled: offered });
  const video = offered && read.data?.video ? read.data : null;
  const docked = !!video && !narrow;
  return (
    <div data-hero className={cn("grid min-w-0 gap-4", docked && "grid-cols-[minmax(0,1fr)_280px]")}>
      {docked && <div className="col-start-2 row-span-2 row-start-1 self-start"><VideoDock open={open} read={video} scopeAccountId={scopeAccountId} onOpen={() => setOpen(true)} /></div>}
      <RemovalCta creatorId={creatorId} scopeAccountId={scopeAccountId} name={name} removal={removal} offer={offer} previews={previews}
        open={open} onOpen={setOpen} />
      {video && !docked && <VideoRow read={video} scopeAccountId={scopeAccountId} onOpen={() => setOpen(true)} />}
      <TopSites leaks={leaks ?? []} more={more} />
    </div>
  );
}
