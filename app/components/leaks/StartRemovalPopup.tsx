"use client";

import { useEffect, useReducer, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { Mail } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfButton, IfModal, ifButtonClass } from "@/components/ui/infloww";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { relay, RelayError } from "@/lib/relay";

import { leakKeys } from "./leakKeys";
import { dayLabel, viewerZone } from "./leakView";
import { PopupOverlay } from "./PopupOverlayLayer";
import type { OfferVideo, Scenes } from "./popupOverlay";
import { PLAYER_START, playerReducer, playerView } from "./popupPlayer";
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

const part = (scopeAccountId: string | null, name: "video" | "poster" | "captions") =>
  `/admin/leaks/offer-video/${name}${scopeAccountId ? `?account_id=${encodeURIComponent(scopeAccountId)}` : ""}`;

function Player({ scopeAccountId, video, scenes, offer }: {
  scopeAccountId: string | null; video: OfferVideo | null; scenes: Scenes; offer: RemovalOffer;
}) {
  const [state, dispatch] = useReducer(playerReducer, PLAYER_START);
  const phone = useMediaQuery(PHONE);
  const reduced = useMediaQuery(REDUCED);
  const track = useRef<HTMLTrackElement>(null);
  const view = playerView(video, state);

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
          src={part(scopeAccountId, "video")}
          poster={view.poster ? part(scopeAccountId, "poster") : undefined}
          playsInline
          preload="metadata"
          controls
          onError={() => dispatch({ type: "video_failed" })}
          onTimeUpdate={sync}
          onSeeked={sync}
        >
          <track ref={track} kind="captions" default src={part(scopeAccountId, "captions")} srcLang="en" label="English" />
        </video>
        {view.overlay && video.cues && !phone && (
          <PopupOverlay cues={video.cues} scenes={scenes} offer={offer} t={state.t} phone={false} reduced={reduced} />
        )}
      </div>
      {view.overlay && video.cues && phone && (
        <PopupOverlay cues={video.cues} scenes={scenes} offer={offer} t={state.t} phone reduced={reduced} />
      )}
    </div>
  );
}

function Results({ read }: { read: OfferRead }) {
  const now = new Date();
  const checked = read.last_checked_at && dayLabel(read.last_checked_at, now, viewerZone());
  const found = read.counts && foundLine(read.counts);
  return (
    <section data-section="results" aria-label="Results" className="mt-4">
      <p className="text-[18px] text-fg">
        {found ? <><span className="font-semibold">{found[0]}</span>, {found[1]}</> : leadLine(read.offer)}
      </p>
      <p className="mt-2 text-[14px] text-fg-dim">{POPUP_BODY}</p>
      <p className="mt-2 text-[13px] text-muted">{checked ? `Last checked ${checked}` : "Not checked yet"}</p>
    </section>
  );
}

export function StartRemovalPopup({ creatorId, scopeAccountId, name, offer, onClose, onNotNow }: {
  creatorId: string;
  scopeAccountId: string | null;
  name: string;
  offer: RemovalOffer;
  onClose: () => void;
  onNotNow: () => void;
}) {
  const read = useQuery<OfferRead>({
    queryKey: leakKeys.offer(creatorId, scopeAccountId),
    queryFn: () => relay.get<OfferRead>(`/admin/leaks/watches/${creatorId}/offer`, { accountId: scopeAccountId }),
    gcTime: 0,
    staleTime: 0,
    retry: false,
  });
  const refused = read.error instanceof RelayError && read.error.status === 404;
  useEffect(() => {
    if (refused) onClose();
  }, [refused, onClose]);
  const shown = read.data?.offer ?? offer;
  const actions = (
    <div className="flex w-full flex-col items-start gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <a href={shown.contact_url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer"
          className={ifButtonClass("primary")}>
          <Mail className="h-4 w-4" aria-hidden />{MESSAGE_TEAM}
        </a>
        <IfButton onClick={onNotNow}>{NOT_NOW}</IfButton>
      </div>
      <p className="text-[13px] text-muted">{POPUP_HELP}</p>
    </div>
  );
  return (
    <IfModal title={popupTitle(name)} width={720} size="editor" onClose={onClose} footer={actions}>
      {read.data ? (
        <>
          <Player scopeAccountId={scopeAccountId} video={read.data.video} scenes={read.data.scenes} offer={read.data.offer} />
          <Results read={read.data} />
        </>
      ) : read.isPending ? (
        <TableSkeleton rows={3} />
      ) : (
        <p role="alert" className="text-[14px] text-muted">{"Couldn't load this Creator's results."}</p>
      )}
    </IfModal>
  );
}
