"use client";

import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Maximize2, Minimize2, Pause, Play, Volume2, VolumeX } from "lucide-react";

import { useMediaQuery } from "@/hooks/useMediaQuery";
import { relay, RelayError } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { leakKeys } from "./leakKeys";
import type { OfferVideo, Scenes } from "./popupOverlay";
import { PLAYER_START, playerReducer, playerView } from "./popupPlayer";
import type { FoundCounts, RemovalOffer } from "./removalOffer";
import { captionGroups, captionView, introView, slug, takeMatches, type ScanReport } from "./videoStage";
import { VideoScenes } from "./VideoScenesLayer";
import { Captions, Intro, useStageWidth } from "./VideoStageLayer";

export type OfferRead = {
  offer: RemovalOffer;
  preview_leak: unknown;
  video: OfferVideo | null;
  scenes: Scenes;
  last_checked_at: string | null;
  counts: FoundCounts | null;
  report: ScanReport | null;
};

const REDUCED = "(prefers-reduced-motion: reduce)";

const OFFER_FRESH_MS = 5 * 60_000;

export const offerPart = (scopeAccountId: string | null, name: "video" | "poster" | "captions") =>
  `/admin/leaks/offer-video/${name}${scopeAccountId ? `?account_id=${encodeURIComponent(scopeAccountId)}` : ""}`;

export function offerGate({ isFetchedAfterMount, isSuccess, error, verified }: {
  isFetchedAfterMount: boolean; isSuccess: boolean; error: unknown; verified: boolean;
}): "loading" | "ready" | "refused" | "failed" {
  if (!isFetchedAfterMount) return "loading";
  if (isSuccess) return "ready";
  if (error instanceof RelayError && error.status === 404) return "refused";
  return verified ? "ready" : "failed";
}

export function useOfferRead(creatorId: string, scopeAccountId: string | null,
  { enabled = true, popupId }: { enabled?: boolean; popupId?: string } = {},
) {
  const key = leakKeys.offer(creatorId, scopeAccountId);
  return useQuery<OfferRead>({
    queryKey: popupId ? [...key, "popup", popupId] : key,
    queryFn: () => relay.get<OfferRead>(`/admin/leaks/watches/${creatorId}/offer`, { accountId: scopeAccountId }),
    gcTime: popupId ? 0 : OFFER_FRESH_MS,
    staleTime: OFFER_FRESH_MS,
    retry: false,
    enabled,
  });
}

const vttBand = (line: VTTCue["line"]) => (typeof line === "number" && line >= 0 && line < 50 ? "hi" : "lo");

export function Player({ creatorId, scopeAccountId, video, scenes, overlay = true, paused = false, name = "", handle = "", report = null }: {
  creatorId: string; scopeAccountId: string | null; video: OfferVideo | null; scenes: Scenes; overlay?: boolean; paused?: boolean; name?: string; handle?: string;
  report?: ScanReport | null;
}) {
  const [state, dispatch] = useReducer(playerReducer, PLAYER_START);
  const ctx = { accountId: creatorId, scopeAccountId };
  const [full, setFull] = useState(false);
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
    if (!state.playing || !cues) return;
    let id = 0;
    const tick = () => {
      if (el.current) dispatch({ type: "time", t: el.current.currentTime });
      id = requestAnimationFrame(tick);
    };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [state.playing, cues]);

  useEffect(() => {
    const sync = () => setFull(!!box.current && document.fullscreenElement === box.current);
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);

  useEffect(() => {
    if (paused && el.current && !el.current.paused) el.current.pause();
  }, [paused]);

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
        <div ref={stage} data-stage className="@container relative mx-auto overflow-hidden w-full [:fullscreen_&]:w-[min(100%,calc((100dvh-56px)*16/9))]">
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
          {cues && (
            <VideoScenes ctx={ctx} cues={cues} t={state.t} stageW={stageW} name={name} handle={handle} scenes={scenes} report={report} reduced={reduced} />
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
    </div>
  );
}

export const clock = (s: number): string => {
  const t = Math.max(0, Math.round(s));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
};
