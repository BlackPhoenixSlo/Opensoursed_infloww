"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Mail } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfButton, IfModal, ifButtonClass } from "@/components/ui/infloww";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { relay, RelayError } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { leakKeys } from "./leakKeys";
import { useLeakPages } from "./leakRead";
import { loadedLeaks } from "./leakTable";
import { dayLabel, viewerZone, type LeakWatchRead } from "./leakView";
import { PopupOverlay } from "./PopupOverlayLayer";
import type { OfferVideo, Scenes } from "./popupOverlay";
import { PLAYER_START, playerReducer, playerView } from "./popupPlayer";
import { RemovalSlider, SiteBadge } from "./RemovalSlider";
import { asPreviewLeak, pickSliderLeaks } from "./removalCompare";
import { MockGone, MockLive } from "./SitePage";
import { buildMock, MOCK_NOTE } from "./siteMock";
import {
  foundLine, leadLine, MESSAGE_TEAM, NOT_NOW, POPUP_BODY, POPUP_HELP, popupTitle, type FoundCounts, type RemovalOffer,
} from "./removalOffer";

export type OfferRead = {
  offer: RemovalOffer;
  preview_leak: unknown;
  video: OfferVideo | null;
  scenes: Scenes;
  last_checked_at: string | null;
  counts: FoundCounts | null;
};

const PHONE = "(max-width: 639px)";
const REDUCED = "(prefers-reduced-motion: reduce)";

const OFFER_FRESH_MS = 5 * 60_000;

export const offerPart = (scopeAccountId: string | null, name: "video" | "poster" | "captions") =>
  `/admin/leaks/offer-video/${name}${scopeAccountId ? `?account_id=${encodeURIComponent(scopeAccountId)}` : ""}`;

export function useOfferRead(creatorId: string, scopeAccountId: string | null, enabled = true) {
  return useQuery<OfferRead>({
    queryKey: leakKeys.offer(creatorId, scopeAccountId),
    queryFn: () => relay.get<OfferRead>(`/admin/leaks/watches/${creatorId}/offer`, { accountId: scopeAccountId }),
    gcTime: 0,
    staleTime: OFFER_FRESH_MS,
    retry: false,
    enabled,
  });
}

export function Player({ scopeAccountId, video, scenes, offer, overlay = true }: {
  scopeAccountId: string | null; video: OfferVideo | null; scenes: Scenes; offer: RemovalOffer; overlay?: boolean;
}) {
  const [state, dispatch] = useReducer(playerReducer, PLAYER_START);
  const phone = useMediaQuery(PHONE);
  const reduced = useMediaQuery(REDUCED);
  const track = useRef<HTMLTrackElement>(null);
  const view = playerView(video, state);
  const cues = overlay && view.overlay ? video?.cues : null;

  useEffect(() => {
    const el = track.current;
    if (!el) return;
    const fail = () => dispatch({ type: "captions_failed" });
    el.addEventListener("error", fail);
    return () => el.removeEventListener("error", fail);
  }, [view.player]);

  if (!view.player || !video) return null;
  const sync = (e: React.SyntheticEvent<HTMLVideoElement>) => dispatch({ type: "time", t: e.currentTarget.currentTime });
  return (
    <div data-section="video">
      <div className="relative overflow-hidden rounded-[8px] bg-black">
        <video
          className="block aspect-video w-full"
          src={offerPart(scopeAccountId, "video")}
          poster={view.poster ? offerPart(scopeAccountId, "poster") : undefined}
          playsInline
          preload="metadata"
          controls
          onError={() => dispatch({ type: "video_failed" })}
          onTimeUpdate={sync}
          onSeeked={sync}
        >
          <track ref={track} kind="captions" default src={offerPart(scopeAccountId, "captions")} srcLang="en" label="English" />
        </video>
        {cues && !phone && (
          <PopupOverlay cues={cues} scenes={scenes} offer={offer} t={state.t} phone={false} reduced={reduced} />
        )}
      </div>
      {cues && phone && (
        <PopupOverlay cues={cues} scenes={scenes} offer={offer} t={state.t} phone reduced={reduced} />
      )}
    </div>
  );
}

function Results({ read }: { read: OfferRead }) {
  const now = new Date();
  const checked = read.last_checked_at && dayLabel(read.last_checked_at, now, viewerZone());
  const found = read.counts && foundLine(read.counts);
  return (
    <section data-section="results" aria-label="Results">
      <p className="text-[20px] text-fg">
        {found ? <><span className="font-semibold">{found[0]}</span>, {found[1]}</> : leadLine(read.offer)}
      </p>
      <p className="mt-2 text-[14px] text-fg-dim">{POPUP_BODY}</p>
      <p className="mt-2 text-[13px] text-muted">{checked ? `Last checked ${checked}` : "Not checked yet"}</p>
    </section>
  );
}

function TopLeak({ creatorId, scopeAccountId, previews, name, seed }: {
  creatorId: string; scopeAccountId: string | null; previews: boolean; name: string; seed: number;
}) {
  const google = useLeakPages<LeakWatchRead>(leakKeys.google(creatorId, scopeAccountId), `/admin/leaks/watches/${creatorId}?preview=1`, scopeAccountId, previews);
  const found = previews ? pickSliderLeaks(loadedLeaks(google.data?.pages) ?? [], null, Infinity) : [];
  const mock = buildMock({ seed, name, handle: google.data?.pages[0]?.identity?.username || null, leaks: found });
  const ctx = { accountId: creatorId, scopeAccountId };
  return (
    <section data-section="top-leak" data-mock={mock.site} aria-label="Top Leak, before and after" className="min-w-0">
      <div className="mb-2 flex min-w-0 items-center gap-2">
        <SiteBadge site={mock.host} />
        <span className="shrink-0 text-[14px] font-medium text-fg">Top Leak, before and after</span>
        <span className="ml-auto min-w-0 truncate text-[12px] text-muted">Example · {mock.host}</span>
      </div>
      <RemovalSlider variant="top" caption={MOCK_NOTE}
        layers={{ label: mock.host, live: <MockLive mock={mock} ctx={ctx} />, removed: <MockGone mock={mock} /> }} />
    </section>
  );
}

export function StartRemovalPopup({ creatorId, scopeAccountId, name, offer, previews = false, onClose, onNotNow }: {
  creatorId: string;
  scopeAccountId: string | null;
  previews?: boolean;
  name: string;
  offer: RemovalOffer;
  onClose: () => void;
  onNotNow: () => void;
}) {
  const read = useOfferRead(creatorId, scopeAccountId);
  const [seed] = useState(Math.random);
  const refused = read.error instanceof RelayError && read.error.status === 404;
  useEffect(() => {
    if (refused) onClose();
  }, [refused, onClose]);
  const shown = read.data?.offer ?? offer;
  const top = asPreviewLeak(read.data?.preview_leak);
  const phone = useMediaQuery(PHONE);
  const actions = (
    <div className="flex w-full flex-col items-start gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <a href={shown.contact_url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer"
          className={ifButtonClass("primary", "lg", "max-sm:h-11")}>
          <Mail className="h-4 w-4" aria-hidden />{MESSAGE_TEAM}
        </a>
        <IfButton size="lg" className="max-sm:h-11" onClick={onNotNow}>{NOT_NOW}</IfButton>
      </div>
      <p className="text-[12px] text-muted">{POPUP_HELP}</p>
    </div>
  );
  return (
    <IfModal title={popupTitle(name)} width={880} size="editor" onClose={onClose} footer={phone ? actions : undefined}>
      {read.data && <Player scopeAccountId={scopeAccountId} video={read.data.video} scenes={read.data.scenes} offer={read.data.offer} />}
      <div className={cn("mt-[18px] grid gap-[22px]", top && "md:grid-cols-[1.1fr_1fr]")}>
        {top && <TopLeak creatorId={creatorId} scopeAccountId={scopeAccountId} previews={previews} name={name} seed={seed} />}
        <div className="min-w-0">
          {read.data ? <Results read={read.data} />
            : read.isPending ? <TableSkeleton rows={3} />
            : <p role="alert" className="text-[14px] text-muted">{"Couldn't load this Creator's results."}</p>}
          {!phone && <div className="mt-4">{actions}</div>}
        </div>
      </div>
    </IfModal>
  );
}
