"use client";

import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import { useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { Mail, Maximize2, Minimize2, Pause, Play, Volume2, VolumeX } from "lucide-react";

import { TableSkeleton } from "@/components/ui/Skeleton";
import { IfButton, IfModal, ifButtonClass } from "@/components/ui/infloww";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { relay, RelayError } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { clock } from "./leakHero";
import { leakKeys } from "./leakKeys";
import { useLeakPages } from "./leakRead";
import { loadedLeaks } from "./leakTable";
import { dayLabel, viewerZone, type LeakWatchRead } from "./leakView";
import { PopupOverlay } from "./PopupOverlayLayer";
import type { OfferVideo, Scenes } from "./popupOverlay";
import { PLAYER_START, playerReducer, playerView } from "./popupPlayer";
import { RemovalSlider, SiteBadge } from "./RemovalSlider";
import { captionGroups, captionView, introView, slug, takeMatches, type ScanReport } from "./videoStage";
import { Captions, Intro, useStageWidth } from "./VideoStageLayer";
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
  report: ScanReport | null;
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

const vttBand = (line: VTTCue["line"]) => (typeof line === "number" && line >= 0 && line < 50 ? "hi" : "lo");

export function Player({ scopeAccountId, video, scenes, offer, overlay = true, handle = "", report = null }: {
  scopeAccountId: string | null; video: OfferVideo | null; scenes: Scenes; offer: RemovalOffer; overlay?: boolean; handle?: string;
  report?: ScanReport | null;
}) {
  const [state, dispatch] = useReducer(playerReducer, PLAYER_START);
  const [full, setFull] = useState(false);
  const phone = useMediaQuery(PHONE);
  const reduced = useMediaQuery(REDUCED);
  const box = useRef<HTMLDivElement>(null);
  const el = useRef<HTMLVideoElement>(null);
  const track = useRef<HTMLTrackElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const stageW = useStageWidth(stage);
  const view = playerView(video, state);
  const cues = overlay && view.overlay ? video?.cues ?? null : null;
  const take = !!video && takeMatches(video.duration_s);
  const groups = useMemo(() => captionGroups(video?.duration_s ?? 0, state.captions, reduced), [video?.duration_s, state.captions, reduced]);

  useEffect(() => {
    const node = track.current;
    if (!node) return;
    if (node.track) node.track.mode = "hidden";
    const fail = () => dispatch({ type: "captions_failed" });
    const load = () => dispatch({
      type: "captions",
      cues: Array.from(node.track?.cues ?? [], (c) => ({
        start: c.startTime, end: c.endTime, text: (c as VTTCue).text ?? "", band: vttBand((c as VTTCue).line),
      })),
    });
    node.addEventListener("error", fail);
    node.addEventListener("load", load);
    if (node.readyState === 2) load();
    return () => {
      node.removeEventListener("error", fail);
      node.removeEventListener("load", load);
    };
  }, [view.player, take]);

  useEffect(() => {
    const sync = () => setFull(!!box.current && document.fullscreenElement === box.current);
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);

  if (!view.player || !video) return null;
  const sync = (e: React.SyntheticEvent<HTMLVideoElement>) => dispatch({ type: "time", t: e.currentTarget.currentTime });
  const toggle = () => {
    const v = el.current;
    if (!v) return;
    if (v.paused) void v.play().catch(() => {});
    else v.pause();
  };
  const mute = () => { if (el.current) el.current.muted = !el.current.muted; };
  const fullscreen = () => {
    const b = box.current, v = el.current as (HTMLVideoElement & { webkitEnterFullscreen?: () => void }) | null;
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
    else if (b?.requestFullscreen) void b.requestFullscreen().catch(() => {});
    else v?.webkitEnterFullscreen?.();
  };
  const caption = overlay ? captionView(groups, state.t, reduced) : null;
  const intro = cues && report ? introView(cues, state.t, report, reduced) : null;
  const duration = video.duration_s;
  return (
    <div data-section="video">
      <div ref={box} data-player className="overflow-hidden rounded-[8px] bg-black [&:fullscreen]:flex [&:fullscreen]:flex-col [&:fullscreen]:justify-center [&:fullscreen]:rounded-none">
        <div ref={stage} data-stage className="@container relative mx-auto w-full [:fullscreen_&]:w-[min(100%,calc((100dvh-56px)*16/9))]">
          <video
            ref={el}
            className="block aspect-video w-full cursor-pointer"
            src={offerPart(scopeAccountId, "video")}
            poster={view.poster ? offerPart(scopeAccountId, "poster") : undefined}
            playsInline
            preload="metadata"
            onClick={toggle}
            onError={() => dispatch({ type: "video_failed" })}
            onTimeUpdate={sync}
            onSeeked={sync}
            onPlay={() => dispatch({ type: "playing", playing: true })}
            onPause={() => dispatch({ type: "playing", playing: false })}
            onVolumeChange={(e) => dispatch({ type: "muted", muted: e.currentTarget.muted })}
          >
            {!take && <track ref={track} kind="captions" src={offerPart(scopeAccountId, "captions")} srcLang="en" label="English" />}
          </video>
          {caption && stageW >= 260 && <Captions view={caption} stageW={stageW} />}
          {intro && report && stageW >= 260 && <Intro view={intro} handle={slug(handle)} report={report} stageW={stageW} reduced={reduced} />}
          {cues && !phone && (
            <PopupOverlay cues={cues} scenes={scenes} offer={offer} t={state.t} phone={false} reduced={reduced} />
          )}
        </div>
        <div data-controls className="flex items-center gap-2 px-3 py-2 text-white">
          <button type="button" aria-label={state.playing ? "Pause" : "Play"} onClick={toggle}
            className="grid h-9 w-9 shrink-0 place-items-center rounded-[8px] hover:bg-white/10">
            {state.playing ? <Pause className="h-5 w-5" aria-hidden /> : <Play className="h-5 w-5" aria-hidden />}
          </button>
          <button type="button" aria-label={state.muted ? "Unmute" : "Mute"} aria-pressed={state.muted} onClick={mute}
            className={cn("grid h-9 w-9 shrink-0 place-items-center rounded-[8px]",
              state.muted ? "bg-[#ffd400] text-black hover:bg-[#ffe14d]" : "hover:bg-white/10")}>
            {state.muted ? <VolumeX className="h-5 w-5" aria-hidden /> : <Volume2 className="h-5 w-5" aria-hidden />}
          </button>
          <input type="range" aria-label="Seek" min={0} max={duration} step={0.1} value={Math.min(state.t, duration)}
            onChange={(e) => { if (el.current) el.current.currentTime = Number(e.currentTarget.value); }}
            className="h-1 min-w-0 flex-1 cursor-pointer accent-[#ffd400]" />
          <span className="shrink-0 text-[12px] tabular-nums text-white/80">{clock(state.t)} / {clock(duration)}</span>
          <button type="button" aria-label={full ? "Exit full screen" : "Full screen"} onClick={fullscreen}
            className="grid h-9 w-9 shrink-0 place-items-center rounded-[8px] hover:bg-white/10">
            {full ? <Minimize2 className="h-5 w-5" aria-hidden /> : <Maximize2 className="h-5 w-5" aria-hidden />}
          </button>
        </div>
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
  const watch = useQueryClient().getQueryData<InfiniteData<LeakWatchRead>>(leakKeys.watch(creatorId, scopeAccountId));
  const handle = watch?.pages[0]?.identity?.username || name;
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
      {read.data && <Player scopeAccountId={scopeAccountId} video={read.data.video} scenes={read.data.scenes} offer={read.data.offer} handle={handle} report={read.data.report} />}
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
